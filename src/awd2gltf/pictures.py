"""Writing pictures in the image formats awd2gltf offers: PNG, WebP, JPEG and TGA."""
from __future__ import annotations

import io

from PIL import Image

from .errors import OptionError

#: the image formats a picture can be written in, by name: Pillow's name and the suffix
FORMATS = {"png": ("PNG", ".png"), "webp": ("WEBP", ".webp"), "jpeg": ("JPEG", ".jpg"),
           "tga": ("TGA", ".tga")}
#: the formats the textures of a model can be stored in, and their media types
MODEL_FORMATS = {"png": "image/png", "webp": "image/webp", "jpeg": "image/jpeg"}


def format_of(name: str) -> str:
    """The key of :data:`FORMATS` for a name or a file suffix (``jpg``, ``.JPG``)."""
    key = str(name).lower().lstrip(".")
    key = "jpeg" if key == "jpg" else key
    if key not in FORMATS:
        raise OptionError(f"unknown image format '{name}' (choose from {', '.join(FORMATS)})")
    return key


def suffix(fmt: str) -> str:
    """The file suffix of a format, with its dot."""
    return FORMATS[format_of(fmt)][1]


def check_quality(quality: int) -> int:
    if isinstance(quality, bool) or not isinstance(quality, int) or not 1 <= quality <= 100:
        raise OptionError("quality must be a whole number from 1 to 100")
    return quality


def has_alpha(image: Image.Image) -> bool:
    """Whether any pixel of the image is not opaque."""
    return image.mode in ("RGBA", "LA") and image.getchannel("A").getextrema()[0] < 255


def png_bytes(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=False)
    return buf.getvalue()


def encode(image: Image.Image, fmt: str = "png", quality: int = 90,
           keep_alpha: bool = False) -> tuple[bytes, str]:
    """An image as the bytes of a file, and the format it was written in.

    ``quality`` (1-100) is for WebP and JPEG; 100 makes WebP lossless. JPEG
    has no alpha channel: the alpha of a picture is dropped, or with
    ``keep_alpha`` a picture that has transparent pixels is written as PNG
    instead. The second value says which format it was.
    """
    fmt = format_of(fmt)
    check_quality(quality)
    if fmt == "jpeg" and keep_alpha and has_alpha(image):
        fmt = "png"
    if fmt == "png":
        return png_bytes(image), fmt
    buf = io.BytesIO()
    if fmt == "jpeg":
        image.convert("RGB").save(buf, format="JPEG", quality=quality)
    elif fmt == "webp":
        from PIL import features
        if not features.check("webp"):
            raise OptionError("this installation of Pillow cannot write WebP")
        image.save(buf, format="WEBP", quality=quality, lossless=quality == 100, exact=True)
    else:
        image.save(buf, format=FORMATS[fmt][0])
    return buf.getvalue(), fmt
