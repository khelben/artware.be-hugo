"""The photo bucket, as far as the admin app may use it."""
import json
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

MAX_BYTES = 40 * 1024 * 1024
LINK_SECONDS = 3600
UPLOAD_ID = re.compile(r"u[0-9T]+-[0-9]{3}-[0-9a-f]+")


def new_ids(count):
    """Ids that sort by upload time, and within one batch by the chosen order."""
    now = time.time()
    moment = time.strftime("%Y%m%dT%H%M%S", time.gmtime(now)) + f"{int(now * 1000) % 1000:03}"
    return [f"u{moment}-{index:03}-{secrets.token_hex(4)}" for index in range(count)]


class Storage:
    def __init__(self, bucket, region, session=boto3):
        self.bucket = bucket
        self.url = f"https://{bucket}.s3.{region}.amazonaws.com"
        # The regional address matters: the global one redirects, which browsers block for uploads.
        self.s3 = session.client(
            "s3", region_name=region, endpoint_url=f"https://s3.{region}.amazonaws.com",
            config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
        )

    def galleries(self):
        body = self.s3.get_object(Bucket=self.bucket, Key="public/gallery.json")["Body"].read()
        return json.loads(body)["galleries"]

    def create_uploads(self, gallery, count):
        """Links that each accept one photo of limited size, for a limited time."""
        uploads = []
        for photo_id in new_ids(count):
            post = self.s3.generate_presigned_post(
                self.bucket, f"uploads/{gallery}/{photo_id}",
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
