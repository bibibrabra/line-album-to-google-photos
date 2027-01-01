#!/usr/bin/env node
// Render docs/demo-product/index.html frame by frame and encode the product demo.
// Usage, from the repository root:
//   node docs/demo-product/record.mjs
import { chromium } from "playwright";
import { spawn } from "node:child_process";
import { mkdir, rm } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const docs = path.resolve(here, "..");
const html = path.join(here, "index.html");
const framesDir = path.join(here, ".frames");
const fps = 30;
const duration = 42;
const frames = Math.round(duration * fps);

function run(cmd, args) {
  return new Promise((resolve, reject) => {
    const p = spawn(cmd, args, { stdio: "inherit" });
    p.on("exit", (code) => code === 0 ? resolve() : reject(new Error(cmd + " exited " + code)));
  });
}

await rm(framesDir, { recursive: true, force: true });
await mkdir(framesDir, { recursive: true });

const browser = await chromium.launch({
  channel: process.env.DEMO_CHROME_CHANNEL || "chrome",
  headless: true,
});
const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: 1 });
await page.goto(pathToFileURL(html).href);
await page.evaluate(() => document.fonts.ready);
await page.evaluate(() => Promise.all([...document.images].map((img) => img.decode())));

for (let i = 0; i < frames; i++) {
  const t = i / fps;
  await page.evaluate((time) => window.render(time), t);
  const name = String(i).padStart(4, "0") + ".png";
  await page.screenshot({ path: path.join(framesDir, name), type: "png" });
}
await browser.close();

const mp4 = path.join(docs, "demo-product.mp4");
await run("ffmpeg", [
  "-y", "-framerate", String(fps), "-i", path.join(framesDir, "%04d.png"),
  "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-preset", "slow",
  "-movflags", "+faststart", mp4,
]);

const gif = path.join(docs, "demo-product.gif");
const palette = path.join(here, ".palette.png");
await run("ffmpeg", [
  "-y", "-i", mp4,
  "-vf", "fps=12,scale=960:-1:flags=lanczos,palettegen=max_colors=128:stats_mode=diff",
  palette,
]);
await run("ffmpeg", [
  "-y", "-i", mp4, "-i", palette,
  "-lavfi", "fps=12,scale=960:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle",
  "-loop", "0", gif,
]);

await rm(framesDir, { recursive: true, force: true });
await rm(palette, { force: true });
console.log("wrote", mp4, "and", gif);
