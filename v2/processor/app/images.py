"""Turn an uploaded photo into the version for the website and its thumbnail."""
import io
from pathlib import Path

import pillow_heif
from PIL import Image, ImageCms, ImageOps

pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = 60_000_000  # Pillow refuses images above twice this size

LOGO = Path(__file__).resolve().parent / "logo.png"
MAX_SIDE = 2048
THUMB_WIDTH = 400
# Same watermark as add-slides.sh
LOGO_WIDTH_RATIO = 0.15
LOGO_PADDING = 20


class UnreadableImage(Exception):
    pass


def _to_srgb(image):
    """Phones often save in a wider colour space, which looks dull without conversion."""
    profile = image.info.get("icc_profile")
    if profile and image.mode == "RGB":
        try:
            source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
            return ImageCms.profileToProfile(image, source, ImageCms.createProfile("sRGB"))
        except ImageCms.PyCMSError:
            pass  # damaged profile: keep the colours as they are
    return image.convert("RGB")


def _add_watermark(image):
    with Image.open(LOGO) as source:
        logo = source.convert("RGBA")
    width = max(60, int(image.width * LOGO_WIDTH_RATIO))
    logo = logo.resize((width, int(logo.height * width / logo.width)), Image.Resampling.LANCZOS)
    position = (image.width - logo.width - LOGO_PADDING, image.height - logo.height - LOGO_PADDING)
    image.paste(logo, position, logo)


def _jpeg(image, quality):
    # A new file without the original metadata, so without the GPS location.
    output = io.BytesIO()
    clean = Image.new("RGB", image.size)
    clean.paste(image)
    clean.save(output, "JPEG", quality=quality, optimize=True, progressive=True)
    return output.getvalue()


def process(data):
    """Return (photo, thumbnail, width, height), both as JPEG data."""
    try:
        with Image.open(io.BytesIO(data)) as source:
            image = ImageOps.exif_transpose(source)
            image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
            image = _to_srgb(image)
    except (OSError, ValueError, SyntaxError, RuntimeError, EOFError, Image.DecompressionBombError) as error:
        raise UnreadableImage(repr(error)) from error

    _add_watermark(image)
    thumb_height = max(1, round(image.height * THUMB_WIDTH / image.width))
    thumb = image.resize((THUMB_WIDTH, thumb_height), Image.Resampling.LANCZOS)
    return _jpeg(image, 90), _jpeg(thumb, 80), image.width, image.height
