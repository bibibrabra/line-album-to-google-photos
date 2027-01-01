#!/usr/bin/env python3
"""Batch upload exported LINE albums to Google Photos."""
from __future__ import annotations

import argparse
import csv
import fcntl
import hashlib
import io
import json
import logging
import os
import re
import signal
import sys
import tempfile
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

API = "https://photoslibrary.googleapis.com/v1"
SCOPE = "https://www.googleapis.com/auth/photoslibrary.appendonly"
SCOPES = [SCOPE]
BATCH_SIZE = 50
DAILY_LIMIT = 10000
TOKEN_TTL = 23 * 60 * 60  # Google upload tokens last one day.
MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".heic": "image/heic",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
}
LOG = logging.getLogger("line_to_gphotos")


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def sort_key(s: str):
    parts = tuple((0, int(p)) if p.isdigit() else (1, p.casefold())
                  for p in re.split(r"(\d+)", nfc(s)))
    return parts, s


def chunks(items, size: int = BATCH_SIZE):
    if size < 1 or size > BATCH_SIZE:
        raise ValueError("Batch size must be between 1 and 50")
    for i in range(0, len(items), size):
        yield items[i:i + size]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def atomic_write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        try:
            dfd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class ToolError(Exception):
    pass


class StopRun(ToolError):
    pass


class QuotaExceeded(StopRun):
    pass


class AuthError(StopRun):
    pass


class APIError(ToolError):
    def __init__(self, message, status=None, ambiguous=False):
        super().__init__(message)
        self.status = status
        self.ambiguous = ambiguous


@dataclass
class Item:
    path: Path
    sha: str


@dataclass
class Album:
    key: str
    title: str
    path: Path
    files: list = field(default_factory=list)
    items: list = field(default_factory=list)


@dataclass
class Summary:
    albums_created: int = 0
    uploaded: int = 0
    skipped: int = 0
    failed: int = 0
    added_existing: int = 0


def scan(root: Path, order: str = "name", failures=None):
    """Return albums and skipped paths. Relative folder paths identify albums."""
    albums = []
    skipped = []
    errors = [] if failures is None else failures

    def onerror(err):
        errors.append((str(root), str(err.filename or root), "scan", str(err)))

    for current, dirs, names in os.walk(root, topdown=True, onerror=onerror, followlinks=False):
        folder = Path(current)
        kept = []
        for d in sorted(dirs, key=sort_key):
            p = folder / d
            if d.startswith(".") or p.is_symlink():
                skipped.append(p)
                LOG.info("Skipping hidden folder or symlink: %s", p)
            else:
                kept.append(d)
        dirs[:] = kept
        media = []
        for name in sorted(names, key=sort_key):
            p = folder / name
            if name == "_album_title.txt":
                continue
            if p.is_symlink() or name.startswith(".") or p.suffix.lower() not in MIME:
                skipped.append(p)
                LOG.info("Skipping unsupported file: %s", p)
                continue
            if folder == root:
                skipped.append(p)
                LOG.warning("Skipping file in the export root; put media in an album folder: %s", p)
                continue
            media.append(p)

        if not media:
            continue
        parts = [nfc(p) for p in folder.relative_to(root).parts]
        if order == "mtime":
            def mkey(p):
                try:
                    return (p.stat().st_mtime_ns, sort_key(p.name))
                except OSError:
                    return (0, sort_key(p.name))
            media.sort(key=mkey)
        else:
            media.sort(key=lambda p: (sort_key(p.name)[0], _mtime(p), p.name))
        title = " - ".join(parts)
        title_file = folder / "_album_title.txt"
        if title_file.is_file():
            custom = title_file.read_text(encoding="utf-8").strip()
            if custom:
                title = custom
        albums.append(Album("/".join(parts), title, folder, media))
    keys = [a.key for a in albums]
    if len(keys) != len(set(keys)):
        raise ToolError("Two folders have the same name after Unicode normalization. Rename one of them.")
    return albums, skipped


def _mtime(p: Path):
    try:
        return p.stat().st_mtime_ns
    except OSError:
        return 0


class State:
    def __init__(self, path: Path, now=time.time):
        self.path = Path(path)
        self.now = now
        self.data = {
            "version": 1,
            "albums": {},
            "files": {},
            "album_files": {},
            "pending": {},
            "uncertain_albums": {},
            "quota": {"day": "", "requests": 0, "blocked": False},
        }
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict) or loaded.get("version") != 1:
                    raise ValueError("unknown format version")
                for k in ("albums", "files", "album_files", "pending", "uncertain_albums", "quota"):
                    if not isinstance(loaded.get(k), dict):
                        raise ValueError("missing or invalid field: " + k)
                for v in loaded["album_files"].values():
                    if not isinstance(v, dict):
                        raise ValueError("invalid album_files format")
                for v in loaded["pending"].values():
                    if not isinstance(v, dict):
                        raise ValueError("invalid pending format")
                q = loaded["quota"]
                if not isinstance(q.get("requests"), int):
                    raise ValueError("invalid quota format")
                self.data = loaded
            except (OSError, ValueError) as e:
                raise ToolError(
                    f"Could not read {self.path}: {e}. "
                    "The tool stopped to avoid creating duplicate albums; restore this file from a backup."
                ) from e

    def save(self):
        atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2))

    def record(self, album: str, sha: str, media_id: str, save=True):
        self.data["files"][sha] = media_id
        self.data["album_files"].setdefault(album, {})[sha] = media_id
        self.drop_pending(album, sha)
        if save:
            self.save()

    def drop_pending(self, album: str, sha: str):
        p = self.data["pending"].get(album)
        if p is not None:
            p.pop(sha, None)
            if not p:
                self.data["pending"].pop(album, None)

    def pending_token(self, album: str, sha: str):
        p = self.data["pending"].get(album, {}).get(sha)
        if p and 0 <= self.now() - p.get("created", 0) < TOKEN_TTL:
            return p.get("token")
        return None

    def quota(self):
        # Google Cloud daily quotas generally reset at midnight Pacific Time.
        day = datetime.fromtimestamp(self.now(), ZoneInfo("America/Los_Angeles")).date().isoformat()
        q = self.data["quota"]
        if q.get("day") != day:
            q = {"day": day, "requests": 0, "blocked": False}
            self.data["quota"] = q
        return q

    def remaining(self):
        q = self.quota()
        if q.get("blocked"):
            return 0
        return max(0, DAILY_LIMIT - q["requests"])

    def consume(self, reserve=0):
        if self.remaining() <= reserve:
            raise QuotaExceeded("Daily API request quota has been reached.")
        self.quota()["requests"] += 1
        self.save()

    def block_quota(self):
        self.quota()["blocked"] = True
        self.save()


class Auth:
    def __init__(self, config: Path, state: State, sleep=time.sleep):
        self.config = Path(config)
        self.client_path = self.config / "client_secret.json"
        self.token_path = self.config / "token.json"
        self.state = state
        self.sleep = sleep
        self.creds = None

    def client(self):
        if not self.client_path.is_file():
            raise AuthError(
                f"Authorization file not found: {self.client_path}. "
                "Save the Google Cloud Desktop OAuth client JSON at this path."
            )
        try:
            data = json.loads(self.client_path.read_text(encoding="utf-8"))
            client = data["installed"]
            if not client.get("client_id"):
                raise ValueError("missing client_id")
            return client
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            raise AuthError(f"{self.client_path} is not a valid Desktop OAuth client file.") from e

    def save(self):
        atomic_write(self.token_path, self.creds.to_json())

    def validate(self):
        c = self.creds
        granted = getattr(c, "granted_scopes", None)
        if isinstance(granted, str):
            granted = granted.split()
        scopes = getattr(c, "scopes", None)
        if isinstance(scopes, str):
            scopes = scopes.split()
        if set(scopes or []) != set(SCOPES) or (granted is not None and set(granted) != set(SCOPES)):
            raise AuthError(
                "Google authorization scopes do not match the required set. "
                "Re-authorize and grant only the append-only Photos permission."
            )
        if not c.token:
            raise AuthError("Google did not return an access token.")

    def login(self):
        from google_auth_oauthlib.flow import InstalledAppFlow
        client = self.client()
        print(
            "A browser window will open. Sign in with the Google account that should receive the photos, "
            "and allow this tool to add items to Google Photos.",
            flush=True,
        )
        try:
            flow = InstalledAppFlow.from_client_secrets_file(str(self.client_path), scopes=SCOPES)
            self.creds = flow.run_local_server(
                host="localhost", port=0, access_type="offline", prompt="consent",
                success_message="Authorization complete. You can close this window and return to the terminal.",
            )
            self.validate()
        except AuthError:
            raise
        except Exception as e:
            raise AuthError(
                f"Google authorization did not finish ({type(e).__name__}). Run the tool again and complete authorization."
            ) from e
        bound = self.state.data.get("client_id")
        if bound and bound != client["client_id"]:
            raise AuthError(
                "This OAuth client is different from the one used for earlier uploads. Use the original client_secret.json."
            )
        self.state.data["client_id"] = client["client_id"]
        self.state.save()
        self.save()

    def access_token(self):
        from google.auth.exceptions import RefreshError, TransportError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        client = self.client()
        bound = self.state.data.get("client_id")
        if bound and bound != client["client_id"]:
            raise AuthError(
                "This OAuth client is different from the one used for earlier uploads. Use the original client_secret.json."
            )

        if self.creds is None and self.token_path.exists():
            try:
                info = json.loads(self.token_path.read_text(encoding="utf-8"))
                scopes = info.get("scopes") or []
                if isinstance(scopes, str):
                    scopes = scopes.split()
                if set(scopes) != set(SCOPES) or info.get("client_id") != client["client_id"]:
                    raise ValueError("scope or client mismatch")
                self.creds = Credentials.from_authorized_user_info(info, scopes=SCOPES)
            except (OSError, ValueError, TypeError, AttributeError):
                LOG.warning("Saved authorization could not be used; signing in again.")
                self.creds = None

        if self.creds is None:
            self.login()
        elif not self.creds.valid:
            if not self.creds.refresh_token:
                self.login()
            else:
                for attempt in range(4):
                    try:
                        self.creds.refresh(Request())
                        self.save()
                        break
                    except RefreshError as e:
                        if getattr(e, "retryable", False) or getattr(e, "_retryable", False):
                            if attempt < 3:
                                self.sleep(2 ** (attempt + 1))
                                continue
                            raise AuthError("Google authorization is temporarily unavailable. Try again later.") from e
                        print(
                            "Google authorization expired or was revoked "
                            "(Testing-mode tokens expire after 7 days). Opening the browser to sign in again.",
                            flush=True,
                        )
                        self.login()
                        break
                    except TransportError as e:
                        if attempt < 3:
                            self.sleep(2 ** (attempt + 1))
                            continue
                        raise AuthError(
                            "Could not reach Google authorization. Check the network and run the tool again."
                        ) from e
        if not bound:
            self.state.data["client_id"] = client["client_id"]
            self.state.save()
        return self.creds.token

    def reauthorize(self):
        print("Google rejected the current authorization. Opening the browser to sign in again.", flush=True)
        self.login()
        return self.creds.token


def is_daily_quota(status: int, text: str) -> bool:
    if status not in (403, 429):
        return False
    t = text.lower()
    markers = (
        "per day", "perday", "daily", "dailylimitexceeded",
        "quota exceeded for quota metric", "quota exceeded for project",
        "project has exceeded", "exceeded your quota",
    )
    if any(m in t for m in markers):
        if ("per minute" in t or "perminute" in t or "per second" in t) and not any(
            m in t for m in ("per day", "perday", "daily")
        ):
            return False
        return True
    return False


def retry_after(headers):
    value = headers.get("Retry-After") if headers else None
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except (ValueError, TypeError):
        try:
            return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            return None


def error_text(resp) -> str:
    try:
        data = resp.json()
        err = data.get("error", data)
        if isinstance(err, dict):
            return str(err.get("message") or err)[:500]
        return str(err)[:500]
    except (ValueError, AttributeError):
        return (resp.text or "")[:500]


class PhotosClient:
    def __init__(self, auth, state: State, session=None, sleep=time.sleep, max_attempts=5):
        self.auth = auth
        self.state = state
        self.session = session or requests.Session()
        self.sleep = sleep
        self.max_attempts = max_attempts

    def post(self, endpoint, *, payload=None, file: Item = None, reserve=0, album_creation=False):
        reauthorized = False
        attempt = 0
        while True:
            if self.state.remaining() <= reserve:
                raise QuotaExceeded("Daily API request quota has been reached.")
            token = self.auth.access_token()
            headers = {"Authorization": "Bearer " + token}
            self.state.consume(reserve)
            try:
                if file is not None:
                    with file.path.open("rb") as f:
                        headers.update({
                            "Content-Type": "application/octet-stream",
                            "Content-Length": str(os.fstat(f.fileno()).st_size),
                            "X-Goog-Upload-Protocol": "raw",
                            "X-Goog-Upload-Content-Type": MIME[file.path.suffix.lower()],
                            "X-Goog-Upload-File-Name": quote(nfc(file.path.name), safe=""),
                        })
                        resp = self.session.post(
                            API + endpoint, headers=headers, data=f,
                            timeout=(30, 600), allow_redirects=False,
                        )
                else:
                    resp = self.session.post(
                        API + endpoint, headers=headers, json=payload,
                        timeout=(30, 120), allow_redirects=False,
                    )
            except requests.RequestException as e:
                if album_creation:
                    raise APIError(
                        f"Connection dropped while creating the album; Google may or may not have created it: {type(e).__name__}",
                        ambiguous=True,
                    ) from e
                if attempt + 1 >= self.max_attempts:
                    raise APIError(f"Connection failed: {type(e).__name__}", ambiguous=True) from e
                delay = min(60, 2 ** (attempt + 1))
                LOG.warning("Connection failed; retrying in %s seconds.", delay)
                self.sleep(delay)
                attempt += 1
                continue
            except OSError as e:
                raise APIError(f"Could not read file: {e}") from e

            status = resp.status_code
            if 200 <= status < 300:
                return resp
            text = resp.text or ""
            if is_daily_quota(status, text):
                self.state.block_quota()
                raise QuotaExceeded("Google reported that today's API quota is exhausted: " + error_text(resp))
            if status == 401:
                if reauthorized:
                    raise AuthError("Google still rejected access after re-authorization. Upload stopped.")
                reauthorized = True
                self.auth.reauthorize()
                continue
            if status == 429 or 500 <= status <= 599:
                if album_creation and 500 <= status <= 599:
                    raise APIError(
                        f"Google returned HTTP {status} while creating the album. "
                        "The tool cannot tell whether the album exists, so it will not retry.",
                        status=status, ambiguous=True,
                    )
                if attempt + 1 >= self.max_attempts:
                    if status == 429:
                        self.state.block_quota()
                        raise QuotaExceeded("Google kept rate-limiting requests; the quota may be exhausted.")
                    raise APIError(f"HTTP {status}: {error_text(resp)}", status=status, ambiguous=True)
                delay = min(300, (30 if status == 429 else 2) * (2 ** attempt))
                hinted = retry_after(resp.headers)
                if hinted is not None:
                    if hinted > 900:
                        if status == 429:
                            self.state.block_quota()
                            raise QuotaExceeded("Google asked to retry after a long delay.")
                        raise APIError(f"HTTP {status}: Google asked to retry later.", status=status)
                    delay = max(delay, hinted)
                LOG.warning("HTTP %s; retrying in %.0f seconds.", status, delay)
                self.sleep(delay)
                attempt += 1
                continue
            if status == 403 and re.search(r"storage|quota.*storage", text, re.I):
                raise StopRun("Google refused the write. Check Google account storage: " + error_text(resp))
            raise APIError(f"HTTP {status}: {error_text(resp)}", status=status)

    @staticmethod
    def json(resp, ambiguous=False):
        try:
            data = resp.json()
            if not isinstance(data, dict):
                raise ValueError("not an object")
            return data
        except ValueError as e:
            raise APIError("Google returned a response that could not be parsed.", ambiguous=ambiguous) from e

    def create_album(self, title: str) -> str:
        resp = self.post("/albums", payload={"album": {"title": title}}, album_creation=True)
        album_id = self.json(resp, ambiguous=True).get("id")
        if not album_id:
            raise APIError("Google created an album but the response had no album ID.", ambiguous=True)
        return album_id

    def upload(self, item: Item) -> str:
        token = self.post("/uploads", file=item, reserve=1).text.strip()
        if not token:
            raise APIError("Google did not return an upload token.")
        return token

    def batch_create(self, album_id: str, batch: list):
        if not 1 <= len(batch) <= BATCH_SIZE:
            raise ValueError("Each batch must contain 1 to 50 files")
        payload = {
            "albumId": album_id,
            "albumPosition": {"position": "LAST_IN_ALBUM"},
            "newMediaItems": [
                {"simpleMediaItem": {"fileName": nfc(item.path.name), "uploadToken": token}}
                for item, token in batch
            ],
        }
        results = self.json(self.post("/mediaItems:batchCreate", payload=payload)).get("newMediaItemResults")
        if not isinstance(results, list):
            raise APIError("Google returned an unexpected media-create response.", ambiguous=True)
        by_token = {}
        for r in results:
            if isinstance(r, dict) and "uploadToken" in r:
                by_token[r["uploadToken"]] = r
        mapped = []
        for i, (_, token) in enumerate(batch):
            r = by_token.get(token)
            if r is None and len(results) == len(batch):
                candidate = results[i]
                if isinstance(candidate, dict) and not candidate.get("uploadToken"):
                    r = candidate
            mapped.append(r or {"status": {"code": 13, "message": "Response is missing a result for this file"}})
        return mapped

    def add_existing(self, album_id: str, media_ids: list):
        if not 1 <= len(media_ids) <= BATCH_SIZE:
            raise ValueError("Each batch must contain 1 to 50 files")
        self.post(
            "/albums/" + quote(album_id, safe="") + ":batchAddMediaItems",
            payload={"mediaItemIds": media_ids},
        )


class Runner:
    def __init__(self, state: State, client_factory=None, sleep=time.sleep):
        self.state = state
        self.client_factory = client_factory
        self.client = None
        self.sleep = sleep
        self.summary = Summary()
        self.failures = []
        self.albums = []

    def fail(self, album: str, path, stage: str, error):
        self.failures.append((album, str(path), stage, str(error)))
        self.summary.failed += 1
        LOG.error("Failed [%s] %s: %s", stage, path, error)

    def prepare(self, root: Path, order="name"):
        errors = []
        self.albums, skipped = scan(root, order, errors)
        self.summary.skipped += len(skipped)
        for e in errors:
            self.fail(*e)
        for album in self.albums:
            seen = set()
            existing = self.state.data["album_files"].get(album.key, {})
            for p in album.files:
                try:
                    size = p.stat().st_size
                    mime = MIME[p.suffix.lower()]
                    limit = (20 * 1024 if mime.startswith("video/") else 200) * 1024 * 1024
                    if size == 0:
                        raise ValueError("File is empty")
                    if size > limit:
                        raise ValueError("File exceeds the Google Photos size limit (photos 200 MB, videos 20 GB)")
                    sha = sha256_file(p)
                except (OSError, ValueError) as e:
                    self.fail(album.title, p, "read", e)
                    continue
                if sha in existing or sha in seen:
                    self.summary.skipped += 1
                    LOG.info("Skipping already uploaded or duplicate content: %s", p)
                    continue
                seen.add(sha)
                album.items.append(Item(p, sha))

    def dry_run(self):
        print("Dry run: no login, upload, or state writes.")
        known = set(self.state.data["files"])
        for a in self.albums:
            existing = sum(1 for i in a.items if i.sha in known)
            known.update(i.sha for i in a.items)
            status = "existing album" if a.key in self.state.data["albums"] else "new album"
            print(
                f"- {a.title}: {len(a.files)} media files, {len(a.items) - existing} to upload, "
                f"{existing} existing items to add ({status})"
            )
            for i in a.items:
                LOG.debug("  %s", i.path)
        print(
            f"{len(self.albums)} albums, "
            f"{sum(len(a.files) for a in self.albums)} supported media files."
        )

    def ensure_client(self):
        if self.client is None:
            self.client = self.client_factory()
        return self.client

    def get_album(self, a: Album):
        albums = self.state.data["albums"]
        if a.key in albums:
            return albums[a.key]
        if a.key in self.state.data["uncertain_albums"]:
            raise APIError(
                "The last attempt to create this album had an unknown result. Check Google Photos first; "
                f"if the album is not there, clear the block with --reset-uncertain-album. Folder: {a.key}"
            )
        if len(a.title) > 500:
            raise APIError("Album title is longer than 500 characters.")
        needs_upload = any(
            i.sha not in self.state.data["files"] and not self.state.pending_token(a.key, i.sha)
            for i in a.items[:1]
        )
        needed = 3 if needs_upload else 2
        if self.state.remaining() < needed:
            raise QuotaExceeded("Not enough remaining API quota to create the album and add media.")
        client = self.ensure_client()
        # Persist intent before sending: a crash after the server creates the album
        # must not silently create another album on restart.
        client.auth.access_token()
        self.state.data["uncertain_albums"][a.key] = a.title
        self.state.save()
        try:
            album_id = client.create_album(a.title)
        except (QuotaExceeded, AuthError):
            self.state.data["uncertain_albums"].pop(a.key, None)
            self.state.save()
            raise
        except APIError as e:
            if not e.ambiguous:
                self.state.data["uncertain_albums"].pop(a.key, None)
                self.state.save()
            raise
        albums[a.key] = album_id
        self.state.data["uncertain_albums"].pop(a.key, None)
        self.state.save()
        self.summary.albums_created += 1
        return album_id

    def run(self):
        total = len(self.albums)
        for n, a in enumerate(self.albums, 1):
            print(f"[{n}/{total}] {a.title}: {len(a.files)} media files, {len(a.items)} to process", flush=True)
            if not a.items:
                print("  Nothing new to add.", flush=True)
                continue
            try:
                album_id = self.get_album(a)
            except StopRun:
                raise
            except APIError as e:
                for item in a.items:
                    self.fail(a.title, item.path, "album", e)
                continue

            # Preserve local ordering by grouping consecutive files of the same operation.
            groups = []
            for item in a.items:
                kind = "existing" if item.sha in self.state.data["files"] else "new"
                if groups and groups[-1][0] == kind:
                    groups[-1][1].append(item)
                else:
                    groups.append((kind, [item]))
            for kind, items in groups:
                for batch in chunks(items):
                    if kind == "existing":
                        self.process_existing(a, album_id, batch)
                    else:
                        self.process_new(a, album_id, batch)
                    done = sum(1 for i in a.items if i.sha in self.state.data["album_files"].get(a.key, {}))
                    print(f"  Completed {done}/{len(a.items)} this run", flush=True)

    def process_existing(self, a: Album, album_id: str, batch: list):
        ids = [self.state.data["files"][i.sha] for i in batch]
        try:
            self.ensure_client().add_existing(album_id, ids)
        except StopRun:
            raise
        except APIError as e:
            for i in batch:
                self.fail(a.title, i.path, "add-existing", e)
            return
        for i, media_id in zip(batch, ids):
            self.state.record(a.key, i.sha, media_id, save=False)
            self.summary.skipped += 1
            self.summary.added_existing += 1
        self.state.save()

    def process_new(self, a: Album, album_id: str, batch: list):
        client = self.ensure_client()
        uploaded = []
        stop = None
        for item in batch:
            try:
                try:
                    current = sha256_file(item.path)
                except OSError as e:
                    self.fail(a.title, item.path, "read", e)
                    continue
                if current != item.sha:
                    self.fail(a.title, item.path, "read", "File changed after the scan; run the tool again")
                    continue
                token = self.state.pending_token(a.key, item.sha)
                if not token:
                    token = client.upload(item)
                    self.state.data["pending"].setdefault(a.key, {})[item.sha] = {
                        "token": token, "created": self.state.now(),
                    }
                    self.state.save()
                uploaded.append((item, token))
            except StopRun as e:
                stop = e
                break
            except APIError as e:
                self.fail(a.title, item.path, "upload", e)

        if uploaded:
            # Flush already uploaded bytes before stopping for a local quota reserve.
            if stop is None or isinstance(stop, QuotaExceeded):
                if self.state.remaining() > 0:
                    self.commit(a, album_id, uploaded)
                elif stop is None:
                    stop = QuotaExceeded("Daily API request quota has been reached.")
        if stop is not None:
            raise stop

    def commit(self, a: Album, album_id: str, batch: list):
        current = list(batch)
        for attempt in range(4):
            try:
                results = self.ensure_client().batch_create(album_id, current)
            except StopRun:
                raise
            except APIError as e:
                for item, _ in current:
                    # A rejected request may contain an expired/invalid token.
                    # Forget tokens so the next run uploads fresh bytes.
                    if e.status in (400, 404):
                        self.state.drop_pending(a.key, item.sha)
                    self.fail(a.title, item.path, "create", e)
                self.state.save()
                return

            retry = []
            quota = False
            for (item, token), result in zip(current, results):
                status = result.get("status") or {}
                code = status.get("code", 0) or 0
                media_id = (result.get("mediaItem") or {}).get("id")
                if code == 0 and media_id:
                    self.state.record(a.key, item.sha, media_id, save=False)
                    self.summary.uploaded += 1
                    continue
                message = status.get("message") or "Google did not return a media ID"
                if code == 8 and is_daily_quota(429, message):
                    quota = True
                    continue
                if code in (4, 8, 13, 14) and attempt < 3:
                    retry.append((item, token))
                    continue
                if code == 8:
                    quota = True
                    continue
                self.fail(a.title, item.path, "create", f"Google error {code}: {message}")
                # Retry later with fresh bytes if the individual item was rejected.
                self.state.drop_pending(a.key, item.sha)
            self.state.save()
            if quota:
                self.state.block_quota()
                raise QuotaExceeded("Google reported insufficient quota; some files were not added to the album.")
            if not retry:
                return
            exhausted = any(
                (r.get("status") or {}).get("code", 0) == 8 for r in results
            )
            delay = min(300, (30 if exhausted else 2) * (2 ** attempt))
            LOG.warning("%d files failed to join the album; retrying in %d seconds.", len(retry), delay)
            self.sleep(delay)
            current = retry

    def unprocessed(self):
        # Files not completed and not recorded as failures during this run.
        failed_paths = {f[1] for f in self.failures}
        count = 0
        for a in self.albums:
            done = self.state.data["album_files"].get(a.key, {})
            for i in a.items:
                if i.sha not in done and str(i.path) not in failed_paths:
                    count += 1
        return count


def write_failures(path: Path, failures):
    out = io.StringIO(newline="")
    w = csv.writer(out)
    w.writerow(["album", "file", "stage", "error"])
    for row in failures:
        safe = []
        for value in row:
            value = str(value)
            if value.startswith(("=", "+", "-", "@", "\t", "\r")):
                value = "'" + value
            safe.append(value)
        w.writerow(safe)
    atomic_write(path, "\ufeff" + out.getvalue())


def print_summary(r: Runner, dry=False):
    s = r.summary
    print("\nDry-run summary:" if dry else "\nRun summary:")
    print(f"Albums created: {s.albums_created}")
    print(f"Uploaded: {s.uploaded}")
    print(f"Skipped: {s.skipped}")
    if s.added_existing:
        print(f"  Of those, {s.added_existing} were existing media items added to another album without re-uploading.")
    print(f"Failed: {s.failed}")
    remaining = r.unprocessed()
    if remaining:
        print(("Pending: " if dry else "Not yet processed: ") + str(remaining))


@contextmanager
def run_lock(config: Path):
    config.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(config / ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ToolError("Another backup is already running. Wait for it to finish.")
        yield
    finally:
        os.close(fd)


def execute(args, config: Path):
    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        raise ToolError(f"Export folder not found: {root}")
    state = State(config / "state.json")

    if args.link_album or args.reset_uncertain_album:
        if args.dry_run:
            raise ToolError("Dry run cannot change upload state.")
        if args.link_album:
            folder, album_id = args.link_album
            key = "/".join(nfc(p) for p in Path(folder).parts)
            state.data["albums"][key] = album_id
        else:
            key = "/".join(nfc(p) for p in Path(args.reset_uncertain_album).parts)
            if key not in state.data["uncertain_albums"]:
                raise ToolError(f"This folder has no uncertain album-creation record: {key}")
        state.data["uncertain_albums"].pop(key, None)
        state.save()
        print(f"Updated state: {key}")
        return 0

    auth = Auth(config, state)
    runner = Runner(state, lambda: PhotosClient(auth, state))
    code = 0
    try:
        runner.prepare(root, args.sort)
        if args.dry_run:
            runner.dry_run()
        else:
            runner.run()
    except QuotaExceeded as e:
        print(f"\n{e}\nProgress has been saved. Run the same command tomorrow; the tool will resume from this point.")
        code = 3
    except AuthError as e:
        print(f"\n{e}", file=sys.stderr)
        code = 2
    except StopRun as e:
        print(f"\n{e}\nCurrent progress has been kept.", file=sys.stderr)
        code = 2
    except KeyboardInterrupt:
        print("\nInterrupted. Completed uploads and pending items are kept; run the tool again to continue.")
        code = 130
    finally:
        print_summary(runner, args.dry_run)
        if not args.dry_run:
            path = config / "failures.csv"
            write_failures(path, runner.failures)
            print(f"Failure log: {path}")
    if code == 0 and runner.summary.failed:
        code = 1
    return code


def default_config() -> Path:
    return Path.home() / "line-to-gphotos"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Batch-upload exported LINE albums to Google Photos")
    parser.add_argument(
        "root", nargs="?", default=str(default_config() / "exports"),
        help="Album export root (default: ~/line-to-gphotos/exports)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview only; do not sign in or upload")
    parser.add_argument(
        "--sort", choices=("name", "mtime"), default="name",
        help="Sort order: name uses natural filename order (default); mtime uploads oldest first",
    )
    recovery = parser.add_mutually_exclusive_group()
    recovery.add_argument(
        "--link-album", nargs=2, metavar=("FOLDER", "ALBUM_ID"),
        help="Map a relative folder path to a Google Photos album ID previously created by this tool",
    )
    recovery.add_argument(
        "--reset-uncertain-album", metavar="FOLDER",
        help="After confirming the album is missing in Google Photos, allow the next run to create it again",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Show detailed messages")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s: %(message)s")
    config = default_config()

    def terminate(signum, frame):
        raise KeyboardInterrupt()

    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        if args.dry_run:
            return execute(args, config)
        if not Path(args.root).expanduser().is_dir():
            raise ToolError(f"Export folder not found: {Path(args.root).expanduser()}")
        with run_lock(config):
            return execute(args, config)
    except ToolError as e:
        print(str(e), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    finally:
        signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    sys.exit(main())
