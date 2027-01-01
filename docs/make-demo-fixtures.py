#!/usr/bin/env python3
"""Generate synthetic albums for the dry-run demo."""
import subprocess
from pathlib import Path
from PIL import Image

HOME = Path("/tmp/line-to-gphotos-demo")
MARKER = HOME / ".demo-fixtures"


def main():
    if HOME.is_symlink():
        raise SystemExit(f"Refusing to use a symlink: {HOME}")
    if HOME.exists() and not MARKER.is_file():
        raise SystemExit(f"Refusing to use an existing directory not created by this script: {HOME}")
    HOME.mkdir(mode=0o700, exist_ok=True)
    MARKER.touch()
    config = HOME / "line-to-gphotos"
    exports = config / "exports"
    albums = {
        "Weekend trip": 6,
        "Camp 2024": 4,
        "Team outing/Picnic": 3,
    }
    index = 0
    for album, count in albums.items():
        folder = exports / album
        folder.mkdir(parents=True, exist_ok=True)
        for n in range(1, count + 1):
            index += 1
            color = ((40 + index * 17) % 256, (120 + index * 11) % 256, (200 - index * 9) % 256)
            Image.new("RGB", (64, 64), color).save(folder / f"{n:03d}.jpg")
    (exports / "Camp 2024" / "_album_title.txt").write_text("Camp 2024 / Day 1 📷\n", encoding="utf-8")
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=blue:s=64x64:d=0.2",
        "-pix_fmt", "yuv420p", str(exports / "Weekend trip" / "007.mov"),
    ], check=True)


if __name__ == "__main__":
    main()
