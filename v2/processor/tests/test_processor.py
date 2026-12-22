import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from botocore.exceptions import ClientError
from PIL import Image, ImageCms

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "v2/processor/app"), str(ROOT / "v2/admin/app")]
import gallery
import images

images.LOGO = ROOT / "assets/images/logo.png"
import main as processor

ORIENTATION, GPS = 0x0112, 0x8825


def photo(size=(3000, 4000), color=(200, 80, 60), kind="JPEG", **options):
    output = io.BytesIO()
    Image.new("RGB", size, color).save(output, kind, **options)
    return output.getvalue()


def opened(data):
    return Image.open(io.BytesIO(data))


class ImageTest(unittest.TestCase):
    def test_size_and_thumbnail(self):
        full, thumb, width, height = images.process(photo())
        self.assertEqual((width, height), (1536, 2048))
        self.assertEqual(opened(full).size, (1536, 2048))
        self.assertEqual(opened(thumb).size, (400, 533))

    def test_small_photos_are_not_enlarged(self):
        self.assertEqual(images.process(photo((800, 600)))[2:], (800, 600))

    def test_rotation_is_applied_and_metadata_removed(self):
        exif = Image.Exif()
        exif[ORIENTATION] = 6
        exif.get_ifd(GPS)[1] = "N"
        full, _, width, height = images.process(photo((4000, 3000), exif=exif))
        self.assertEqual((width, height), (1536, 2048))
        self.assertFalse(dict(opened(full).getexif()))

    def test_watermark_is_bottom_right(self):
        full = opened(images.process(photo((1600, 1200), (255, 255, 255)))[0]).convert("L")
        self.assertLess(full.crop((1340, 1050, 1580, 1180)).getextrema()[0], 128)
        self.assertGreater(full.crop((0, 0, 1000, 1000)).getextrema()[0], 250)

    def test_heic(self):
        self.assertEqual(images.process(photo((3000, 4000), kind="HEIF"))[2:], (1536, 2048))

    def test_wide_colours_are_converted(self):
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        with mock.patch.object(ImageCms, "profileToProfile", wraps=ImageCms.profileToProfile) as convert:
            full = images.process(photo((800, 600), icc_profile=profile))[0]
        convert.assert_called_once()
        red, green, blue = opened(full).getpixel((100, 100))
        self.assertTrue(abs(red - 200) < 6 and abs(green - 80) < 6 and abs(blue - 60) < 6)

    def test_unreadable_files(self):
        for data in (b"", b"no photo", photo()[:2000], b"<svg xmlns='http://www.w3.org/2000/svg'/>"):
            with self.subTest(data[:10]), self.assertRaises(images.UnreadableImage):
                images.process(data)

    def test_absurdly_large_images_are_refused(self):
        with mock.patch.object(Image, "MAX_IMAGE_PIXELS", 1000), self.assertRaises(images.UnreadableImage):
            images.process(photo())


class FakeS3:
    """Keeps objects in memory and honours IfMatch, like S3."""

    def __init__(self, galleries):
        self.objects, self.version, self.before_write = {}, 0, None
        self.put_object("b", gallery.GALLERY_KEY, json.dumps({"version": 1, "galleries": galleries}))

    def get_object(self, Bucket, Key):
        body, etag = self.objects[Key]
        return {"Body": io.BytesIO(body), "ETag": etag}

    def put_object(self, Bucket, Key, Body, IfMatch=None, **options):
        if IfMatch and self.before_write:
            change, self.before_write = self.before_write, None
            change()
        if IfMatch and self.objects[Key][1] != IfMatch:
            raise ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
        self.version += 1
        self.objects[Key] = (Body.encode() if isinstance(Body, str) else Body, str(self.version))

    def ids(self, name):
        return [p["id"] for p in json.loads(self.objects[gallery.GALLERY_KEY][0])["galleries"][name]]

    def upload(self, name, photo_id, data=None):
        key = f"uploads/{name}/{photo_id}"
        self.put_object("b", key, data or photo((400, 300)))
        with mock.patch("builtins.print"), mock.patch("time.sleep"):
            processor.process_upload(self, "b", key)


A, B, C = (f"u20261222T101500123-00{i}-aaaaaaaa" for i in range(3))


class GalleryTest(unittest.TestCase):
    def setUp(self):
        old = [{"id": "slide0002-x"}, {"id": "slide0001-x"}]
        self.s3 = FakeS3({"witteklei": old, "process": old[::-1]})

    def test_order_does_not_depend_on_processing_order(self):
        for photo_id in (B, C, A):
            self.s3.upload("witteklei", photo_id)
            self.s3.upload("process", photo_id)
        self.assertEqual(self.s3.ids("witteklei"), [C, B, A, "slide0002-x", "slide0001-x"])
        self.assertEqual(self.s3.ids("process"), ["slide0001-x", "slide0002-x", A, B, C])

    def test_simultaneous_change_is_not_lost(self):
        self.s3.before_write = lambda: self.s3.upload("witteklei", A)
        self.s3.upload("witteklei", B)
        self.assertEqual(self.s3.ids("witteklei")[:2], [B, A])

    def test_repeated_event_adds_the_photo_once(self):
        self.s3.upload("witteklei", A)
        self.s3.upload("witteklei", A)
        self.assertEqual(self.s3.ids("witteklei").count(A), 1)

    def test_status_and_files(self):
        self.s3.upload("witteklei", A)
        self.s3.upload("witteklei", B, b"no photo")
        status = lambda i: json.loads(self.s3.objects[f"status/{i}.json"][0])
        self.assertEqual(status(A), {"state": "done"})
        self.assertEqual(status(B), {"state": "failed", "error": "unreadable"})
        self.assertIn(f"public/photos/witteklei/{A}.jpg", self.s3.objects)
        self.assertNotIn(B, self.s3.ids("witteklei"))

    def test_other_keys_are_ignored(self):
        with mock.patch("builtins.print"):
            processor.process_upload(self.s3, "b", "uploads/witteklei/../../public/gallery.json")


if __name__ == "__main__":
    unittest.main()
