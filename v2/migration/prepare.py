#!/usr/bin/env python3
"""Prepare the existing gallery photos for S3, in v2/migration/out/ (nothing is uploaded).

Photos are copied unchanged because they already carry the watermark. File names
contain a content hash, so they can be cached forever and are never reused.
"""
import hashlib
import json
import shutil
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "assets/images/gallery"
OUT = HERE / "out"
THUMB_WIDTH = 400

# Same display order as layouts/index.html: clay galleries show the newest photo first.
NEWEST_FIRST = {
    "process": False,
    "witteklei": True,
    "grijzeklei": True,
    "zwarteklei": True,
    "rodeklei": True,
}


def prepare(gallery, source):
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:12]
    photo_id = f"{source.stem}-{digest}"
    src = f"photos/{gallery}/{photo_id}.jpg"
    thumb = f"thumbs/{gallery}/{photo_id}.jpg"
    for path in (src, thumb):
        (OUT / path).parent.mkdir(parents=True, exist_ok=True)

    shutil.copyfile(source, OUT / src)
    with Image.open(source) as img:
        width, height = img.size
        size = (THUMB_WIDTH, round(height * THUMB_WIDTH / width))
        img.convert("RGB").resize(size, Image.Resampling.LANCZOS).save(
            OUT / thumb, "JPEG", quality=80, optimize=True
        )
    return {"id": photo_id, "src": src, "thumb": thumb, "width": width, "height": height}


def main():
    found = {p.name for p in SOURCE.iterdir() if p.is_dir()}
    if found != set(NEWEST_FIRST):
        raise SystemExit(f"Unexpected gallery folders: {found ^ set(NEWEST_FIRST)}")

    shutil.rmtree(OUT, ignore_errors=True)
    galleries = {}
    for name, newest_first in NEWEST_FIRST.items():
        files = sorted((SOURCE / name).glob("slide*.jpg"), reverse=newest_first)
        galleries[name] = [prepare(name, f) for f in files]
        print(f"{name}: {len(files)} photos")

    (OUT / "gallery.json").write_text(json.dumps({"version": 1, "galleries": galleries}, indent=1))
    print(f"Total: {sum(map(len, galleries.values()))} photos in {OUT}")


if __name__ == "__main__":
    main()
