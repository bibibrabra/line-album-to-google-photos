import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import requests
import line_to_gphotos as lt
from line_to_gphotos import cli as cli


def response(status=200, data=None, text=None, headers=None):
    r = requests.Response()
    r.status_code = status
    r._content = (text if text is not None else json.dumps(data if data is not None else {})).encode()
    r.headers.update(headers or {})
    r.encoding = "utf-8"
    return r


class FakePhotos:
    def __init__(self):
        self.calls = []
        self.tokens = {}
        self.albums = {}
        self.media = {}
        self.queue = {}
        self.partial = {}

    def post(self, url, **kw):
        endpoint = url[len(lt.API):]
        if endpoint == "/uploads":
            payload = kw["data"].read()
            assert int(kw["headers"]["Content-Length"]) == len(payload)
        else:
            payload = kw["json"]
        self.calls.append((endpoint, payload, dict(kw["headers"])))
        for key, values in self.queue.items():
            if (endpoint == key or (key.endswith("*") and endpoint.startswith(key[:-1]))) and values:
                value = values.pop(0)
                if isinstance(value, BaseException):
                    raise value
                if value is not None:
                    return value
        if endpoint == "/albums":
            aid = "album-" + str(len(self.albums) + 1)
            self.albums[aid] = {"title": payload["album"]["title"], "items": []}
            return response(data={"id": aid, "title": payload["album"]["title"]})
        if endpoint == "/uploads":
            token = "upload-" + str(len(self.tokens) + 1)
            self.tokens[token] = payload
            return response(text=token)
        if endpoint == "/mediaItems:batchCreate":
            assert len(payload["newMediaItems"]) <= 50
            results = []
            for new in payload["newMediaItems"]:
                token = new["simpleMediaItem"]["uploadToken"]
                content = self.tokens[token]
                if content in self.partial:
                    results.append({"uploadToken": token, "status": self.partial.pop(content)})
                    continue
                mid = "media-" + hashlib.sha256(content).hexdigest()[:12]
                self.media[mid] = content
                self.albums[payload["albumId"]]["items"].append(mid)
                results.append({"uploadToken": token, "status": {}, "mediaItem": {"id": mid}})
            return response(data={"newMediaItemResults": results})
        if endpoint.startswith("/albums/") and endpoint.endswith(":batchAddMediaItems"):
            aid = endpoint[len("/albums/"):-len(":batchAddMediaItems")]
            assert len(payload["mediaItemIds"]) <= 50
            self.albums[aid]["items"].extend(payload["mediaItemIds"])
            return response(data={})
        raise AssertionError(endpoint)

    def selected(self, endpoint):
        return [c for c in self.calls if c[0] == endpoint]


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.config = self.home / "line-to-gphotos"
        self.root = self.config / "exports"
        self.root.mkdir(parents=True)
        self.fake = FakePhotos()
        self.sleeps = []
        self.now = 1800000000.0
        self.auth = Mock()
        self.auth.access_token.return_value = "access"
        self.network = patch("requests.sessions.Session.request", side_effect=AssertionError("Real network is forbidden"))
        self.network.start()
        self.logging = patch.object(cli.LOG, "disabled", True)
        self.logging.start()

    def tearDown(self):
        self.network.stop()
        self.logging.stop()
        self.tmp.cleanup()

    def add(self, name, content=None):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(name.encode() if content is None else content)
        return p

    def state(self):
        return lt.State(self.config / "state.json", now=lambda: self.now)

    def runner(self, order="name"):
        state = self.state()
        r = lt.Runner(state, lambda: lt.PhotosClient(self.auth, state, self.fake, self.sleeps.append),
                      sleep=self.sleeps.append)
        r.prepare(self.root, order)
        return r

    def run_tool(self, order="name"):
        r = self.runner(order)
        with contextlib.redirect_stdout(io.StringIO()):
            r.run()
        return r

    def test_chunking(self):
        self.assertEqual([len(c) for c in lt.chunks(list(range(101)))], [50, 50, 1])
        self.assertEqual(list(lt.chunks([])), [])
        with self.assertRaises(ValueError):
            list(lt.chunks([1], 51))

    def test_scan_titles_sorting_and_unsupported(self):
        for name in ["Weekend trip/10.jpg", "Weekend trip/2.JPG", "Weekend trip/1.mov", "Team outing/Picnic/a.heic",
                     "Team outing/Picnic/notes.txt", "Team outing/Picnic/.DS_Store", "Weekend trip/.hidden.jpg"]:
            self.add(name)
        (self.root / "Empty folder").mkdir()
        r = self.runner()
        self.assertEqual({a.title for a in r.albums}, {"Weekend trip", "Team outing - Picnic"})
        travel = next(a for a in r.albums if a.title == "Weekend trip")
        self.assertEqual([p.name for p in travel.files], ["1.mov", "2.JPG", "10.jpg"])
        self.assertEqual(r.summary.skipped, 3)
        for i, name in enumerate(["10.jpg", "2.JPG", "1.mov"]):
            os.utime(self.root / "Weekend trip" / name, (1000 + i, 1000 + i))
        r = self.runner("mtime")
        travel = next(a for a in r.albums if a.title == "Weekend trip")
        self.assertEqual([p.name for p in travel.files], ["10.jpg", "2.JPG", "1.mov"])

    def test_album_title_override_keeps_slash_and_emoji(self):
        self.add("Camp 2024/001.jpg")
        (self.root / "Camp 2024" / "_album_title.txt").write_text("Camp 2024 / Day 1 📷\n", encoding="utf-8")
        r = self.runner()
        self.assertEqual([a.title for a in r.albums], ["Camp 2024 / Day 1 📷"])
        self.assertEqual(r.albums[0].key, "Camp 2024")
        self.assertEqual(r.summary.skipped, 0)

    def test_upload_batches_headers_and_rerun(self):
        for i in range(101):
            self.add(f"Team outing/Weekend trip/{i:03d}.jpg")
        r = self.run_tool()
        self.assertEqual((r.summary.albums_created, r.summary.uploaded, r.summary.failed), (1, 101, 0))
        batches = self.fake.selected("/mediaItems:batchCreate")
        self.assertEqual([len(c[1]["newMediaItems"]) for c in batches], [50, 50, 1])
        self.assertTrue(all(c[1]["albumId"] == "album-1" for c in batches))
        self.assertEqual(self.fake.albums["album-1"]["title"], "Team outing - Weekend trip")
        h = self.fake.selected("/uploads")[0][2]
        self.assertEqual(h["X-Goog-Upload-Protocol"], "raw")
        self.assertEqual(h["X-Goog-Upload-Content-Type"], "image/jpeg")
        self.assertEqual(unquote(h["X-Goog-Upload-File-Name"]), "000.jpg")
        state = self.state().data
        self.assertEqual(state["albums"], {"Team outing/Weekend trip": "album-1"})
        self.assertEqual(len(state["files"]), 101)
        self.assertEqual(state["pending"], {})
        sha = hashlib.sha256("Team outing/Weekend trip/000.jpg".encode()).hexdigest()
        self.assertIn(sha, state["files"])

        before = len(self.fake.calls)
        again = self.run_tool()
        self.assertEqual(len(self.fake.calls), before)
        self.assertEqual(again.summary.skipped, 101)

        self.add("Team outing/Weekend trip/new-photo.HEIC")
        added = self.run_tool()
        self.assertEqual(added.summary.albums_created, 0)
        self.assertEqual(added.summary.uploaded, 1)
        self.assertEqual(len(self.fake.selected("/albums")), 1)
        upload = self.fake.selected("/uploads")[-1]
        self.assertEqual(upload[2]["X-Goog-Upload-Content-Type"], "image/heic")
        self.assertEqual(unquote(upload[2]["X-Goog-Upload-File-Name"]), "new-photo.HEIC")
        self.assertEqual(os.stat(self.config / "state.json").st_mode & 0o777, 0o600)

    def test_dedupe_within_and_across_albums(self):
        self.add("A/1.jpg", b"same")
        self.add("A/2.png", b"same")
        self.add("B/1.jpg", b"same")
        r = self.run_tool()
        self.assertEqual(r.summary.uploaded, 1)
        self.assertEqual(r.summary.skipped, 2)
        self.assertEqual(r.summary.added_existing, 1)
        self.assertEqual(len(self.fake.selected("/uploads")), 1)
        self.assertEqual(len(self.fake.albums["album-1"]["items"]), 1)
        self.assertEqual(self.fake.albums["album-1"]["items"], self.fake.albums["album-2"]["items"])
        before = len(self.fake.calls)
        self.run_tool()
        self.assertEqual(len(self.fake.calls), before)

    def test_cross_album_preserves_order_and_changed_content(self):
        self.add("A/1.jpg", b"shared")
        self.run_tool()
        self.add("B/1.jpg", b"first")
        self.add("B/2.jpg", b"shared")
        self.add("B/3.jpg", b"last")
        self.run_tool()
        contents = [self.fake.media[m] for m in self.fake.albums["album-2"]["items"]]
        self.assertEqual(contents, [b"first", b"shared", b"last"])
        self.add("A/1.jpg", b"changed")
        r = self.run_tool()
        self.assertEqual(r.summary.uploaded, 1)

    def test_interrupt_resumes_without_reuploading(self):
        for i in range(53):
            self.add(f"A/{i:02d}.jpg")
        original = self.fake.post
        count = {"uploads": 0}

        def interrupted(url, **kw):
            if url.endswith("/uploads"):
                count["uploads"] += 1
                if count["uploads"] == 53:
                    raise KeyboardInterrupt()
            return original(url, **kw)

        with patch.object(self.fake, "post", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                self.run_tool()
        state = self.state().data
        self.assertEqual(len(state["files"]), 50)
        self.assertEqual(len(state["pending"]["A"]), 2)
        r = self.run_tool()
        self.assertEqual(r.summary.uploaded, 3)
        self.assertEqual(len(self.fake.selected("/uploads")), 53)
        self.assertEqual(len(self.fake.selected("/albums")), 1)
        self.assertEqual(len(self.fake.albums["album-1"]["items"]), 53)

    def test_expired_pending_token_reuploads(self):
        self.add("A/1.jpg")
        self.fake.queue["/mediaItems:batchCreate"] = [KeyboardInterrupt()]
        with self.assertRaises(KeyboardInterrupt):
            self.run_tool()
        self.now += 24 * 3600
        r = self.run_tool()
        self.assertEqual(r.summary.uploaded, 1)
        self.assertEqual(len(self.fake.selected("/uploads")), 2)

    def test_retry_backoff(self):
        self.add("A/1.jpg")
        self.fake.queue["/uploads"] = [
            response(429, {"error": {"message": "Too many requests"}}, headers={"Retry-After": "45"}),
            response(500, {"error": {"message": "Internal"}}),
            response(503, {"error": {"message": "Unavailable"}}),
        ]
        r = self.run_tool()
        self.assertEqual(self.sleeps, [45, 4, 8])
        self.assertEqual(r.summary.uploaded, 1)
        self.assertEqual(self.state().data["quota"]["requests"], 6)

    def test_partial_failure_only_retries_failed_items(self):
        self.add("A/1.jpg", b"ok")
        self.add("A/2.jpg", b"retry")
        self.add("A/3.jpg", b"bad")
        self.fake.partial = {
            b"retry": {"code": 13, "message": "Internal error"},
            b"bad": {"code": 3, "message": "Invalid image"},
        }
        r = self.run_tool()
        self.assertEqual((r.summary.uploaded, r.summary.failed), (2, 1))
        batches = self.fake.selected("/mediaItems:batchCreate")
        self.assertEqual([len(b[1]["newMediaItems"]) for b in batches], [3, 1])
        self.add_check = self.run_tool()
        self.assertEqual(self.add_check.summary.uploaded, 1)
        self.assertEqual(self.add_check.summary.skipped, 2)

    def test_local_quota_flushes_pending_and_resumes_next_day(self):
        for i in range(4):
            self.add(f"A/{i}.jpg")
        state = self.state()
        state.quota()["requests"] = lt.DAILY_LIMIT - 4
        state.save()
        with self.assertRaises(lt.QuotaExceeded):
            self.run_tool()
        state = self.state()
        self.assertEqual(state.data["quota"]["requests"], lt.DAILY_LIMIT)
        self.assertEqual(len(state.data["files"]), 2)  # album + 2 uploads + batchCreate
        with self.assertRaises(lt.QuotaExceeded):
            self.run_tool()
        self.assertEqual(len(self.fake.calls), 4)
        self.now += 24 * 3600
        r = self.run_tool()
        self.assertEqual(r.summary.uploaded, 2)
        self.assertEqual(len(self.fake.selected("/albums")), 1)

    def test_server_daily_quota_stops_immediately(self):
        self.add("A/1.jpg")
        self.add("B/1.jpg")
        self.fake.queue["/uploads"] = [
            response(429, {"error": {"message": "Quota exceeded for quota metric 'Requests' and limit 'Requests per day'"}})
        ]
        with self.assertRaises(lt.QuotaExceeded):
            self.run_tool()
        self.assertEqual(self.sleeps, [])
        self.assertEqual(len(self.fake.selected("/albums")), 1)
        self.assertTrue(self.state().data["quota"]["blocked"])

    def test_persistent_429_stops(self):
        self.add("A/1.jpg")
        self.fake.queue["/uploads"] = [response(429, {"error": {"message": "rate limit"}}) for _ in range(5)]
        with self.assertRaises(lt.QuotaExceeded):
            self.run_tool()
        self.assertEqual(self.sleeps, [30, 60, 120, 240])

    def test_exhausted_server_errors_recorded(self):
        self.add("A/1.jpg")
        self.fake.queue["/uploads"] = [response(500, text="error") for _ in range(5)]
        r = self.run_tool()
        self.assertEqual(r.summary.failed, 1)
        self.assertEqual(r.summary.uploaded, 0)
        self.assertEqual(self.run_tool().summary.uploaded, 1)

    def test_ambiguous_album_creation_prevents_duplicates(self):
        self.add("A/1.jpg")
        self.fake.queue["/albums"] = [response(500, text="error")]
        r = self.run_tool()
        self.assertEqual(r.summary.failed, 1)
        self.assertIn("A", self.state().data["uncertain_albums"])
        self.run_tool()
        self.assertEqual(len(self.fake.selected("/albums")), 1)

    def test_album_creation_retries_rate_limit(self):
        self.add("A/1.jpg")
        self.fake.queue["/albums"] = [response(429, text="rate limit")]
        r = self.run_tool()
        self.assertEqual(r.summary.albums_created, 1)

    def test_401_reauthorizes_once(self):
        self.add("A/1.jpg")
        self.fake.queue["/uploads"] = [response(401, text="expired")]
        r = self.run_tool()
        self.auth.reauthorize.assert_called_once()
        self.assertEqual(r.summary.uploaded, 1)

    def test_corrupt_state_is_not_overwritten(self):
        p = self.config / "state.json"
        p.write_text("{broken")
        with self.assertRaises(lt.ToolError):
            self.state()
        self.assertEqual(p.read_text(), "{broken")

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(Path, "home", return_value=self.home), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = lt.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_cli_dry_run_has_no_writes_or_auth(self):
        self.add("A/1.jpg")
        before = sorted(str(p) for p in self.home.rglob("*"))
        with patch.object(lt.Auth, "access_token", side_effect=AssertionError("auth called")):
            code, out, _ = self.cli("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("A: 1 media files", out)
        self.assertEqual(before, sorted(str(p) for p in self.home.rglob("*")))

    def test_cli_failure_csv_and_quota_message(self):
        self.add("A/empty.jpg", b"")
        code, out, _ = self.cli()
        self.assertEqual(code, 1)
        import csv
        with (self.config / "failures.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["stage"], "read")
        (self.root / "A/empty.jpg").unlink()
        self.add("A/1.jpg")
        state = self.state()
        state = lt.State(self.config / "state.json")
        state.quota()["requests"] = lt.DAILY_LIMIT
        state.save()
        code, out, _ = self.cli()
        self.assertEqual(code, 3)
        self.assertIn("tomorrow", out)
        with (self.config / "failures.csv").open(encoding="utf-8-sig", newline="") as f:
            self.assertEqual(list(csv.DictReader(f)), [])


class AuthTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timedelta, timezone
        from google.oauth2.credentials import Credentials
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Path(self.tmp.name)
        (self.config / "client_secret.json").write_text(json.dumps({"installed": {
            "client_id": "client", "client_secret": "secret",
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }}))
        self.state = lt.State(self.config / "state.json")
        self.auth = lt.Auth(self.config, self.state, sleep=lambda _: None)
        self.old = Credentials(
            token="old", refresh_token="refresh", token_uri="https://oauth2.googleapis.com/token",
            client_id="client", client_secret="secret", scopes=lt.SCOPES,
            expiry=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1),
        )
        self.new = Credentials(
            token="new", refresh_token="new-refresh", token_uri="https://oauth2.googleapis.com/token",
            client_id="client", client_secret="secret", scopes=lt.SCOPES,
            expiry=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1),
        )
        self.network = patch("requests.sessions.Session.request", side_effect=AssertionError("Real network is forbidden"))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.tmp.cleanup()

    def test_first_login_and_cache(self):
        with patch("google_auth_oauthlib.flow.InstalledAppFlow.from_client_secrets_file") as factory, \
             contextlib.redirect_stdout(io.StringIO()):
            factory.return_value.run_local_server.return_value = self.new
            self.assertEqual(self.auth.access_token(), "new")
            self.assertEqual(factory.call_args.kwargs["scopes"], [lt.SCOPE])
            cached = lt.Auth(self.config, self.state)
            self.assertEqual(cached.access_token(), "new")
            factory.assert_called_once()
        self.assertEqual(os.stat(self.config / "token.json").st_mode & 0o777, 0o600)

    def test_refresh(self):
        lt.atomic_write(self.config / "token.json", self.old.to_json())
        def refresh(creds, request):
            creds.token = "refreshed"
            creds.expiry = self.new.expiry
        with patch("google.oauth2.credentials.Credentials.refresh", autospec=True, side_effect=refresh), \
             patch.object(self.auth, "login") as login:
            self.assertEqual(self.auth.access_token(), "refreshed")
            login.assert_not_called()
        self.assertEqual(json.loads((self.config / "token.json").read_text())["token"], "refreshed")

    def test_expired_refresh_token_relogs_in(self):
        from google.auth.exceptions import RefreshError
        lt.atomic_write(self.config / "token.json", self.old.to_json())
        with patch("google.oauth2.credentials.Credentials.refresh", side_effect=RefreshError("invalid_grant")), \
             patch("google_auth_oauthlib.flow.InstalledAppFlow.from_client_secrets_file") as factory, \
             contextlib.redirect_stdout(io.StringIO()):
            factory.return_value.run_local_server.return_value = self.new
            self.assertEqual(self.auth.access_token(), "new")
        self.assertEqual(json.loads((self.config / "token.json").read_text())["token"], "new")

    def test_network_error_does_not_relogin(self):
        from google.auth.exceptions import TransportError
        lt.atomic_write(self.config / "token.json", self.old.to_json())
        with patch("google.oauth2.credentials.Credentials.refresh", side_effect=TransportError("offline")), \
             patch.object(self.auth, "login") as login:
            with self.assertRaises(lt.AuthError):
                self.auth.access_token()
            login.assert_not_called()

    def test_broader_cached_scope_requires_login(self):
        info = json.loads(self.new.to_json())
        info["scopes"] = [lt.SCOPE, "https://www.googleapis.com/auth/photoslibrary.readonly"]
        (self.config / "token.json").write_text(json.dumps(info))
        with patch("google_auth_oauthlib.flow.InstalledAppFlow.from_client_secrets_file") as factory, \
             contextlib.redirect_stdout(io.StringIO()):
            factory.return_value.run_local_server.return_value = self.new
            self.assertEqual(self.auth.access_token(), "new")
            factory.assert_called_once()


if __name__ == "__main__":
    unittest.main()
