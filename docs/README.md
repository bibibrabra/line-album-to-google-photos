# Docs

The homepage of the [product website](https://bibibrabra.github.io/line-album-to-google-photos/) is [index.html](index.html).

## Demo

[`demo.gif`](demo.gif) shows a dry run with synthetic sample albums. The terminal lists the album folders, reads a custom album title, and runs `line-to-gphotos --dry-run`. The images and video are generated locally. The demo uses a separate temporary home directory and does not sign in, upload files, or change your own albums or state.

[`demo-product.mp4`](demo-product.mp4) is a 28-second product-intro animation (recorded at 42 seconds and sped up 1.5×) for people who do not use the terminal. [`demo-product.gif`](demo-product.gif) is the smaller inline version used in the README. It shows a mock chat-app album screen for a made-up group, "Family Group", with four sample albums: Weekend Trip, Camping, Birthday Party, and Beach Day. The `line-to-gphotos` tool card in the middle walks through export, preview, upload, and done, and the mock photo-library screen on the right ends up with the same albums and names. A second run shows that nothing is duplicated. The album covers are AI-generated scenery with no people. The screens are illustrations, not the real LINE or Google Photos interfaces, and no logos are used.

## Regenerate the terminal GIF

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

## Regenerate the product demo

The source is [`demo-product/index.html`](demo-product/index.html), and the album covers are in [`demo-product/assets/`](demo-product/assets/). [`demo-product/record.mjs`](demo-product/record.mjs) opens the page in headless Chrome through Playwright, renders 42 seconds at 1280×720 and 30 fps. The published `docs/demo-product.mp4` is then sped up 1.5× to 28 seconds with `ffmpeg -filter:v "setpts=PTS/1.5"`, and `docs/demo-product.gif` is a 960×540, 12 fps conversion of it.

Install Node.js, Playwright, Google Chrome, and `ffmpeg`. The fonts used are Inter, Noto Sans CJK TC, Noto Color Emoji, and JetBrains Mono. From the repository root:

```bash
npm install playwright
npx playwright install chrome
node docs/demo-product/record.mjs
```

If Chrome is installed separately, set `DEMO_CHROME_CHANNEL` to the Playwright channel name. The animation is driven by `window.render(time)`, so each frame is deterministic. To change the album names, counts, or covers, edit the `ALBUMS` list in `index.html`.
