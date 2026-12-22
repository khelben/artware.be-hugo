"""Changes to gallery.json. Shared: v2/processor/build.sh copies this file into its Lambda."""
import json
import random
import time

from botocore.exceptions import ClientError

GALLERY_KEY = "public/gallery.json"
GALLERY_CACHE = "public, max-age=10"
OLDEST_FIRST = {"process"}  # the clay galleries show the newest photo first


def insert(name, photos, photo):
    """Put a photo in its place in a gallery.

    Ids sort by age: the original photos ("slide0001-…") come before uploads
    ("u20261222T…"). So the order does not depend on which photo of a batch is ready
    first, and a restored photo returns to its old position.
    """
    if any(other["id"] == photo["id"] for other in photos):
        return photos
    if name in OLDEST_FIRST:
        after = (i for i, other in enumerate(photos) if other["id"] > photo["id"])
    else:
        after = (i for i, other in enumerate(photos) if other["id"] < photo["id"])
    position = next(after, len(photos))
    return photos[:position] + [photo] + photos[position:]


def remove(photos, photo_id):
    return [photo for photo in photos if photo["id"] != photo_id]


def read(s3, bucket):
    return json.loads(s3.get_object(Bucket=bucket, Key=GALLERY_KEY)["Body"].read())["galleries"]


def update(s3, bucket, name, change, attempts=12):
    """Apply change(photos) to one gallery and return all galleries.

    Only writes if nobody else changed the file since reading it; otherwise tries again.
    """
    for attempt in range(attempts):
        current = s3.get_object(Bucket=bucket, Key=GALLERY_KEY)
        content = json.loads(current["Body"].read())
        photos = content["galleries"][name]
        changed = change(photos)
        if changed == photos:
            return content["galleries"]
        content["galleries"][name] = changed
        try:
            s3.put_object(
                Bucket=bucket, Key=GALLERY_KEY, Body=json.dumps(content, indent=1).encode(),
                ContentType="application/json", CacheControl=GALLERY_CACHE, IfMatch=current["ETag"],
            )
            return content["galleries"]
        except ClientError as error:
            if error.response["Error"]["Code"] not in ("PreconditionFailed", "ConditionalRequestConflict"):
                raise
            time.sleep(random.uniform(0.05, 0.2) * (attempt + 1))
    raise RuntimeError("gallery.json kept changing")
