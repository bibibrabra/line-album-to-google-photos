# LINE albums → Google Photos

Batch-upload exported LINE albums to Google Photos, keeping album names. The CLI is append-only, resumable, and skips files that were already uploaded.

LINE has no album export API. LINE Premium backup also excludes albums, and album videos can disappear if Premium lapses. This tool takes folders you already saved from the LINE desktop app and copies them into Google Photos.

## Features

- One folder per album; nested folders become titles such as `Team outing - Picnic`
- Optional `_album_title.txt` overrides the Google Photos title (useful for slashes or emoji)
- OAuth scope limited to `photoslibrary.appendonly`
- `state.json` resume, SHA-256 dedupe, and reuse of identical media across albums
- Dry-run preview with no login and no writes
- Daily API quota tracking, retries, and `failures.csv`
- Original-quality upload of `jpg`, `jpeg`, `png`, `heic`, `gif`, `webp`, `mp4`, and `mov`

## How it works

```mermaid
flowchart LR
  A[LINE desktop export] --> B[One folder per album]
  B --> C[Scan and hash files]
  C --> D{Dry run?}
  D -->|yes| E[Print album counts]
  D -->|no| F[OAuth append-only]
  F --> G[Create album]
  G --> H[Upload bytes]
  H --> I[batchCreate into album]
  I --> J[Write state.json]
```

1. Scan the export root. Hidden files, symlinks, and unsupported types are skipped.
2. Hash each media file. Files already recorded for that album are skipped.
3. Create a Google Photos album, or reuse the album ID stored in `state.json`.
4. Upload new bytes, then add items to the album in batches of 50.
5. If the same bytes already exist in another album, add the existing media item instead of uploading again.

## Google Cloud setup

You need a Google account and a free Google Cloud project. Billing is not required for this API usage.

1. Open [Google Cloud Console](https://console.cloud.google.com/) and create a project.
2. Enable the **Photos Library API** for that project.
3. Configure the OAuth consent screen:
   - User type: External
   - Publishing status: **Testing**
   - Add your Google account as a **test user**
4. Create an OAuth client of type **Desktop app**.
5. Download the JSON and save it as `~/line-to-gphotos/client_secret.json`.

While the consent screen stays in Testing, refresh tokens expire after **7 days**. The next run opens the browser again. Sign in with the same Google account; upload progress in `state.json` is unchanged.

## Install

Python 3.9 or newer is required. The tool uses `fcntl` locks, so macOS and Linux are supported.

```bash
git clone https://github.com/bibibrabra/line-album-to-google-photos.git
cd line-album-to-google-photos
bash setup.sh
```

`setup.sh` creates `.venv`, installs the package, and creates `~/line-to-gphotos/exports`.

## Folder layout

Export each LINE album into its own folder. Do not put media files in the export root.

```text
~/line-to-gphotos/exports/
├── Weekend trip/                 → Google Photos album "Weekend trip"
│   ├── 001.jpg
│   └── 002.mov
├── Team outing/
│   └── Picnic/                   → Google Photos album "Team outing - Picnic"
│       └── 001.heic
└── Camp 2024/
    ├── _album_title.txt          → title override: "Camp 2024 / Day 1 📷"
    └── 001.jpg
```

If a parent folder also contains media, those files become a separate album. `_album_title.txt` is read as UTF-8; the first non-empty line is the album title.

Default sort is natural filename order, then modification time. Use `--sort mtime` to upload oldest files first.

## Usage

Put the Desktop OAuth JSON at `~/line-to-gphotos/client_secret.json`, then preview:

```bash
.venv/bin/line-to-gphotos --dry-run
```

Upload:

```bash
.venv/bin/line-to-gphotos
```

The first real run opens a browser. Sign in with the Google account that should store the photos and grant only the append-only permission. Tokens are saved to `~/line-to-gphotos/token.json`.

You can point at another export folder:

```bash
.venv/bin/line-to-gphotos ~/Desktop/LINE-export --dry-run
```

### Resume

Run the same command again. Already uploaded files are skipped. New files are added to the original album. After Ctrl-C, run the command again to continue. Bytes that were uploaded but not yet added to an album are reused for 23 hours.

Keep a backup of `~/line-to-gphotos/state.json`. Deleting it, or renaming a folder that was already uploaded, can create duplicate albums.

Failed files are listed in `~/line-to-gphotos/failures.csv`. Fix the files and run the tool again.

If album creation ends with an unknown result, the tool will not create that album again. Check Google Photos. If the album is missing:

```bash
.venv/bin/line-to-gphotos --reset-uncertain-album "Team outing/Picnic"
```

## Security and privacy

- The tool requests only `https://www.googleapis.com/auth/photoslibrary.appendonly`. It can add media to albums it created; it cannot list or download your library.
- `client_secret.json`, `token.json`, and `state.json` stay on your machine under `~/line-to-gphotos/`. Do not commit or share them.
- Local files are never deleted or modified.
- No billing account is required for this Google Cloud setup.

## Limitations

- Exporting albums from the LINE desktop app is manual. Menu labels differ by LINE version; confirm the download count after each album.
- The Photos Library API allows 10,000 requests per project per day. When the quota is exhausted, the tool stops and keeps progress. Run it again the next day. The local counter resets at midnight Pacific Time.
- Photos count against the destination Google account's storage quota.
- Windows is not supported.

## Demo

<table>
  <tr>
    <th>For developers: dry-run in the terminal</th>
    <th>For everyone: what it does</th>
  </tr>
  <tr>
    <td><img src="docs/demo.gif" alt="Dry-run demo in the terminal"></td>
    <td><a href="https://bibibrabra.github.io/line-album-to-google-photos/"><img src="docs/demo-product.gif" alt="Product demo: sample LINE albums copied into a photo library with the same names"></a></td>
  </tr>
</table>

The terminal demo is a dry run with sample albums; it does not sign in or upload anything. The product demo shows sample albums from a made-up group being copied into matching albums in a photo library. [View the product website](https://bibibrabra.github.io/line-album-to-google-photos/) · [Watch the 28-second product video](docs/demo-product.mp4).

Sample dry-run with fake album names:

```text
$ line-to-gphotos --dry-run
Dry run: no login, upload, or state writes.
- Camp 2024 / Day 1 📷: 4 media files, 4 to upload, 0 existing items to add (new album)
- Team outing - Picnic: 8 media files, 8 to upload, 0 existing items to add (new album)
- Weekend trip: 12 media files, 12 to upload, 0 existing items to add (new album)
3 albums, 24 supported media files.

Dry-run summary:
Albums created: 0
Uploaded: 0
Skipped: 0
Failed: 0
Pending: 24
```

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Tests mock HTTP and do not call Google APIs.

## License

MIT. See [LICENSE](LICENSE).

---

## 繁體中文（台灣）

這個工具會把從 LINE 匯出的相簿，依資料夾名稱批次上傳到 Google 相簿。LINE 沒有相簿匯出 API；LINE Premium 備份也不包含相簿，Premium 到期後相簿影片可能被刪除。請先在電腦版 LINE 手動把照片和影片存下來，再交給這個工具。

### 功能

- 一本相簿對應一個資料夾；巢狀資料夾會變成「Team outing - Picnic」這類名稱
- 資料夾內可放 `_album_title.txt` 覆寫相簿名稱，用來保留斜線或 emoji
- 只要求 `photoslibrary.appendonly` 權限
- 以 `state.json` 續傳、用 SHA-256 略過已上傳檔案，相同內容跨相簿時不重複上傳
- `--dry-run` 只預覽，不登入、不上傳、不寫入紀錄

### Google Cloud 設定

1. 建立 Google Cloud 專案（不需要啟用帳單）。
2. 啟用 **Photos Library API**。
3. OAuth 同意畫面設為 **Testing**，並把你的 Google 帳號加為測試使用者。
4. 建立類型為「桌面應用程式」的 OAuth 用戶端，將 JSON 存成 `~/line-to-gphotos/client_secret.json`。

測試模式下 refresh token 會在 **7 天**後失效。下次執行會重新開啟瀏覽器；請使用同一個 Google 帳號，上傳進度不受影響。

### 安裝與資料夾

需要 Python 3.9 以上，支援 macOS 與 Linux。

```bash
git clone https://github.com/bibibrabra/line-album-to-google-photos.git
cd line-album-to-google-photos
bash setup.sh
```

```text
~/line-to-gphotos/exports/
├── Weekend trip/
│   ├── 001.jpg
│   └── 002.mov
└── Camp 2024/
    ├── _album_title.txt
    └── 001.jpg
```

請勿把照片直接放在 `exports` 根目錄。

### 使用方式

```bash
.venv/bin/line-to-gphotos --dry-run
.venv/bin/line-to-gphotos
```

第一次正式執行會開啟瀏覽器。授權存在 `~/line-to-gphotos/token.json`，請勿分享 `token.json` 或 `client_secret.json`。再次執行相同指令即可續傳。請保留 `state.json`。

從 LINE 電腦版匯出仍需手動操作。Photos Library API 每個專案每天最多 10,000 次請求，額度用完後隔天再執行即可。

### 示範

<table>
  <tr>
    <th>開發者：終端機預覽過程</th>
    <th>一般使用者：看效果</th>
  </tr>
  <tr>
    <td><img src="docs/demo.gif" alt="終端機預覽示範"></td>
    <td><a href="https://bibibrabra.github.io/line-album-to-google-photos/"><img src="docs/demo-product.gif" alt="產品介紹動畫：範例 LINE 相簿以相同名稱複製到雲端相簿"></a></td>
  </tr>
</table>

終端機示範以範例相簿執行預覽模式（不登入、不上傳）。產品動畫示範把虛構群組的範例相簿，以相同名稱複製到雲端相簿。[前往產品介紹網站](https://bibibrabra.github.io/line-album-to-google-photos/) · [觀看 28 秒產品影片](docs/demo-product.mp4)。
