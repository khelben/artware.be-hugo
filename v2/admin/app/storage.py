"""The photo bucket, as far as the admin app may use it."""
import json
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

import gallery

MAX_BYTES = 40 * 1024 * 1024
LINK_SECONDS = 3600
PHOTO_ID = re.compile(r"[A-Za-z0-9-]{1,80}")
UPLOAD_ID = re.compile(r"u[0-9T]+-[0-9]{3}-[0-9a-f]+")


def new_ids(count):
    """Ids that sort by upload time, and within one batch by the chosen order."""
    now = time.time()
    moment = time.strftime("%Y%m%dT%H%M%S", time.gmtime(now)) + f"{int(now * 1000) % 1000:03}"
    return [f"u{moment}-{index:03}-{secrets.token_hex(4)}" for index in range(count)]


class Storage:
    def __init__(self, bucket, region, distribution_id, session=boto3):
        self.bucket = bucket
        self.distribution_id = distribution_id
        self.cloudfront = session.client("cloudfront", region_name="us-east-1")
        self.url = f"https://{bucket}.s3.{region}.amazonaws.com"
        # The regional address matters: the global one redirects, which browsers block for uploads.
        self.s3 = session.client(
            "s3", region_name=region, endpoint_url=f"https://s3.{region}.amazonaws.com",
            config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
        )

    def galleries(self):
        return gallery.read(self.s3, self.bucket)

    def create_uploads(self, name, count):
        """Links that each accept one photo of limited size, for a limited time."""
        uploads = []
        for photo_id in new_ids(count):
            post = self.s3.generate_presigned_post(
                self.bucket, f"uploads/{name}/{photo_id}",
                Conditions=[["content-length-range", 1, MAX_BYTES]], ExpiresIn=LINK_SECONDS,
            )
            uploads.append({"id": photo_id, "url": post["url"], "fields": post["fields"]})
        return uploads

    def _status(self, photo_id):
        try:
            result = self.s3.get_object(Bucket=self.bucket, Key=f"status/{photo_id}.json")
            return json.loads(result["Body"].read())
        except ClientError as error:
            if error.response["Error"]["Code"] == "NoSuchKey":
                return {"state": "processing"}
            raise

    def statuses(self, photo_ids):
        with ThreadPoolExecutor(10) as pool:
            return dict(zip(photo_ids, pool.map(self._status, photo_ids)))

    # Deleted photos move to deleted/, which is private; S3 removes them after 90 days.
    # Files are always copied before gallery.json changes and removed after it, so an
    # interrupted action never leaves a gallery with a missing photo.

    def _copy(self, source, target):
        self.s3.copy_object(
            Bucket=self.bucket, Key=target, CopySource={"Bucket": self.bucket, "Key": source}
        )

    def _forget(self, *keys):
        for key in keys:
            self.s3.delete_object(Bucket=self.bucket, Key=key)

    def delete(self, name, photo_id, user):
        photos = self.galleries()[name]
        photo = next((p for p in photos if p["id"] == photo_id), None)
        if photo:
            folder = f"deleted/{name}/{photo_id}"
            self._copy(f"public/{photo['src']}", f"{folder}/photo.jpg")
            self._copy(f"public/{photo['thumb']}", f"{folder}/thumb.jpg")
            record = {
                "photo": photo, "deleted": int(time.time()), "by": user,
                "order": [p["id"] for p in photos],
            }
            self.s3.put_object(
                Bucket=self.bucket, Key=f"{folder}/record.json",
                Body=json.dumps(record).encode(), ContentType="application/json",
            )
        galleries = gallery.update(
            self.s3, self.bucket, name, lambda photos: gallery.remove(photos, photo_id)
        )
        if photo:
            self._forget(f"public/{photo['src']}", f"public/{photo['thumb']}")
            self._clear_cache(photo)
        return galleries

    def _clear_cache(self, photo):
        """Otherwise CloudFront keeps serving the photo to anyone who has its address."""
        paths = [f"/{photo['src']}", f"/{photo['thumb']}"]
        try:
            self.cloudfront.create_invalidation(
                DistributionId=self.distribution_id,
                InvalidationBatch={
                    "Paths": {"Quantity": len(paths), "Items": paths},
                    "CallerReference": secrets.token_hex(16),
                },
            )
        except (BotoCoreError, ClientError) as error:
            print(f"Could not clear the cache for {paths}: {error!r}")

    def _record(self, name, photo_id):
        try:
            result = self.s3.get_object(Bucket=self.bucket, Key=f"deleted/{name}/{photo_id}/record.json")
            return json.loads(result["Body"].read())
        except ClientError as error:
            if error.response["Error"]["Code"] == "NoSuchKey":
                return None
            raise

    def restore(self, name, photo_id):
        """Return all galleries, or None if the photo is no longer there."""
        record = self._record(name, photo_id)
        if not record:
            galleries = self.galleries()
            return galleries if any(p["id"] == photo_id for p in galleries[name]) else None
        photo, folder = record["photo"], f"deleted/{name}/{photo_id}"
        self._copy(f"{folder}/photo.jpg", f"public/{photo['src']}")
        self._copy(f"{folder}/thumb.jpg", f"public/{photo['thumb']}")
        galleries = gallery.update(
            self.s3, self.bucket, name,
            lambda photos: gallery.restore(name, photos, photo, record.get("order", [])),
        )
        self._forget(*(f"{folder}/{file}" for file in ("record.json", "photo.jpg", "thumb.jpg")))
        return galleries

    def reorder(self, name, ids):
        return gallery.update(
            self.s3, self.bucket, name, lambda photos: gallery.reorder(name, photos, ids)
        )

    def deleted(self, name):
        """The deleted photos of one gallery, last deleted first."""
        pages = self.s3.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=f"deleted/{name}/", Delimiter="/"
        )
        ids = [p["Prefix"].split("/")[2] for page in pages for p in page.get("CommonPrefixes", [])]
        present = {p["id"] for p in self.galleries()[name]}
        with ThreadPoolExecutor(10) as pool:
            records = pool.map(lambda photo_id: self._record(name, photo_id), ids)
            found = [(i, r) for i, r in zip(ids, records) if r and i not in present]
        found.sort(key=lambda item: item[1]["deleted"], reverse=True)
        return [{
            "id": photo_id,
            "deleted": record["deleted"],
            "thumb": self.s3.generate_presigned_url(
                "get_object", ExpiresIn=LINK_SECONDS,
                Params={"Bucket": self.bucket, "Key": f"deleted/{name}/{photo_id}/thumb.jpg"},
            ),
        } for photo_id, record in found]
