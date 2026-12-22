"""Process each photo that lands in uploads/ and add it to its gallery."""
import json
import os
import re

import boto3

import gallery
import images

UPLOAD_KEY = re.compile(r"uploads/([a-z]+)/(u[0-9T]+-[0-9]{3}-[0-9a-f]+)")
PHOTO_CACHE = "public, max-age=31536000, immutable"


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
    name, photo_id = match.groups()

    data = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    try:
        photo, thumb, width, height = images.process(data)
    except images.UnreadableImage as error:
        print(f"Unreadable {key}: {error}")
        set_status(s3, bucket, photo_id, state="failed", error="unreadable")
        return

    src = f"photos/{name}/{photo_id}.jpg"
    thumb_src = f"thumbs/{name}/{photo_id}.jpg"
    for path, body in ((src, photo), (thumb_src, thumb)):
        s3.put_object(
            Bucket=bucket, Key=f"public/{path}", Body=body,
            ContentType="image/jpeg", CacheControl=PHOTO_CACHE,
        )
    entry = {"id": photo_id, "src": src, "thumb": thumb_src, "width": width, "height": height}
    gallery.update(s3, bucket, name, lambda photos: gallery.insert(name, photos, entry))
    set_status(s3, bucket, photo_id, state="done")
    print(f"Added {src} ({width}x{height})")


_s3 = None


def handler(event, context):
    """Unexpected errors are not caught, so that AWS tries the photo again."""
    global _s3
    _s3 = _s3 or boto3.client("s3")
    process_upload(_s3, os.environ["BUCKET"], event["detail"]["object"]["key"])
