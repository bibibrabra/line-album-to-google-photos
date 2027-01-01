# Changelog

## v0.1.0 — 2027-01-01

First public release of the LINE album backup CLI.

- Upload multiple exported LINE album folders to Google Photos in a single run, keeping album names.
- Request only the `photoslibrary.appendonly` OAuth scope.
- Resume interrupted runs from `state.json`, skip files already uploaded, and reuse identical media across albums.
- Override an album title with `_album_title.txt` when the folder name cannot keep slashes or emoji.
- Dry-run preview, daily API quota tracking, and a `failures.csv` retry log.
