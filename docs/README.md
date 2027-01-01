# Docs

## Demo

[`demo.gif`](demo.gif) shows a dry run with synthetic sample albums. The terminal lists the album folders, reads a custom album title, and runs `line-to-gphotos --dry-run`. The images and video are generated locally. The demo uses a separate temporary home directory and does not sign in, upload files, or change your own albums or state.

## Regenerate the GIF

Install [VHS](https://github.com/charmbracelet/vhs), `ffmpeg`, and `ttyd`, and make sure the Inconsolata font is available. From the repository root:

```bash
python3 -m venv .venv
.venv/bin/pip install -e . pillow
.venv/bin/python docs/make-demo-fixtures.py
vhs docs/demo.tape
```

`docs/make-demo-fixtures.py` creates the sample albums in `/tmp/line-to-gphotos-demo/line-to-gphotos/exports`. The tape sets `HOME` to that temporary directory before recording starts, uses a neutral `$ ` prompt, and writes `docs/demo.gif`. Do not create `/tmp/line-to-gphotos-demo` yourself; the fixture script refuses to use an existing directory it did not create.

Remove the temporary sample data when you no longer need it:

```bash
rm -rf /tmp/line-to-gphotos-demo
```
