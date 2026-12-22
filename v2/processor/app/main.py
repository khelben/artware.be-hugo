"""Process each photo that lands in uploads/ and add it to its gallery."""
import json
import os
import random
import re
import time

import boto3
from botocore.exceptions import ClientError

import images

GALLERY_KEY = "public/gallery.json"
UPLOAD_KEY = re.compile(r"uploads/([a-z]+)/(u[0-9T]+-[0-9]{3}-[0-9a-f]+)")
OLDEST_FIRST = {"process"}  # the clay galleries show the newest photo first
PHOTO_CACHE = "public, max-age=31536000, immutable"
GALLERY_CACHE = "public, max-age=10"


def insert(photos, photo, oldest_first):
    """Add a photo in upload order, whatever order a batch finishes processing in.

    Upload ids start with "u" and sort by time; the original photos ("slide…") are older.
    """
    def is_newer(other):
        return other["id"].startswith("u") and other["id"] > photo["id"]

    if oldest_first:
        position = next((i for i, other in enumerate(photos) if is_newer(other)), len(photos))
    else:
        position = next((i for i, other in enumerate(photos) if not is_newer(other)), len(photos))
    return photos[:position] + [photo] + photos[position:]


def add_to_gallery(s3, bucket, gallery, photo, attempts=12):
    """Only write if nobody else changed the file since reading it; otherwise try again."""
    for attempt in range(attempts):
        current = s3.get_object(Bucket=bucket, Key=GALLERY_KEY)
        content = json.loads(current["Body"].read())
        photos = content["galleries"][gallery]
        if any(other["id"] == photo["id"] for other in photos):
            return
        content["galleries"][gallery] = insert(photos, photo, gallery in OLDEST_FIRST)
        try:
            s3.put_object(
                Bucket=bucket, Key=GALLERY_KEY, Body=json.dumps(content, indent=1).encode(),
                ContentType="application/json", CacheControl=GALLERY_CACHE, IfMatch=current["ETag"],
            )
            return
        except ClientError as error:
            if error.response["Error"]["Code"] not in ("PreconditionFailed", "ConditionalRequestConflict"):
                raise
            time.sleep(random.uniform(0.05, 0.2) * (attempt + 1))
    raise RuntimeError("gallery.json kept changing")


def set_status(s3, bucket, photo_id, **status):
    s3.put_object(
        Bucket=bucket, Key=f"status/{photo_id}.json",
        Body=json.dumps(status).encode(), ContentType="application/json",
    )


def process_upload(s3, bucket, key):
    match = UPLOAD_KEY.fullmatch(key)
    if not match:
        print(f"Ignored {key}")
        return
    gallery, photo_id = match.groups()

    data = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    try:
        photo, thumb, width, height = images.process(data)
    except images.UnreadableImage as error:
        print(f"Unreadable {key}: {error}")
        set_status(s3, bucket, photo_id, state="failed", error="unreadable")
        return

    src = f"photos/{gallery}/{photo_id}.jpg"
    thumb_src = f"thumbs/{gallery}/{photo_id}.jpg"
    for path, body in ((src, photo), (thumb_src, thumb)):
        s3.put_object(
            Bucket=bucket, Key=f"public/{path}", Body=body,
            ContentType="image/jpeg", CacheControl=PHOTO_CACHE,
        )
    add_to_gallery(s3, bucket, gallery, {
        "id": photo_id, "src": src, "thumb": thumb_src, "width": width, "height": height,
    })
    set_status(s3, bucket, photo_id, state="done")
    print(f"Added {src} ({width}x{height})")


_s3 = None


def handler(event, context):
    """Unexpected errors are not caught, so that AWS tries the photo again."""
    global _s3
    _s3 = _s3 or boto3.client("s3")
    process_upload(_s3, os.environ["BUCKET"], event["detail"]["object"]["key"])
