"""Sprite frames as one animated picture: GIF, APNG or WebP.

``write()`` takes the PNG frames a render left and plays them in a single
file, beside the frames::

    out/ship_anim.gif     256 colours, a pixel is either clear or solid
    out/ship_anim.png     APNG: a PNG file that moves, full colour and alpha
    out/ship_anim.webp    animated WebP, the smallest of the three
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from PIL import Image

from .errors import OptionError
from .pictures import check_quality

#: the animated formats by name, and the suffix of the file each is written to
FORMATS = {"gif": ".gif", "apng": ".png", "webp": ".webp"}
#: the slowest and the fastest an animated picture can play, in frames a second
SLOWEST, FASTEST = 0.1, 100.0

#: the most pixels of frames that are held at once: an animated picture, or a sprite
#: sheet, is put together in memory (268 million pixels are a gigabyte)
MAX_PIXELS = 1 << 28

_HEX = re.compile(r"^#?[0-9a-fA-F]{6}$")
_CLEAR = 255                       # the palette entry a GIF keeps for clear pixels


def format_of(name: str) -> str:
    """The key of :data:`FORMATS` for a name, whatever its case."""
    key = str(name).lower().lstrip(".")
    if key not in FORMATS:
        raise OptionError(f"unknown animated format '{name}' (choose from {', '.join(FORMATS)})")
    return key


def file_name(name: str, fmt: str) -> str:
    """What the animated picture of the frames called ``name`` is called."""
    return f"{name}_anim{FORMATS[format_of(fmt)]}"


def check(fmt: str, fps: float | None = None, matte: str | None = None) -> str:
    """Refuse a format, speed or matte colour that cannot be used; give the format's key."""
    key = format_of(fmt)
    if fps is not None and (isinstance(fps, bool) or not isinstance(fps, (int, float))
                            or not math.isfinite(fps) or not SLOWEST <= fps <= FASTEST):
        raise OptionError(f"fps must be a number from {SLOWEST:g} to {FASTEST:g}")
    if matte is not None and not (isinstance(matte, str) and _HEX.match(matte)):
        raise OptionError("matte must be a hex colour like #000000")
    return key


def check_size(count: int, size: tuple[int, int]) -> None:
    """Refuse ``count`` frames of ``size`` when they are more than can be held at once."""
    if count * size[0] * size[1] > MAX_PIXELS:
        raise OptionError(
            f"{count} frames of {size[0]} x {size[1]} pixels are too many for one animated "
            f"picture (at most {MAX_PIXELS // 1_000_000} million pixels in all): use fewer or "
            "smaller frames")


def durations(count: int, fps: float, unit: int = 1) -> list[int]:
    """How long each of ``count`` frames is shown, in milliseconds.

    A frame time is rarely a whole number of milliseconds, and a GIF counts
    in hundredths of a second (``unit=10``). The rounding is spread over the
    frames, so the whole run keeps its length: 30 frames a second in a GIF
    come out as 30, 30 and 40 ms in turn. A GIF frame is shown for 20 ms at
    least, as browsers slow down anything quicker.
    """
    step = 1000.0 / fps / unit
    least = 2 if unit == 10 else 1
    return [max(least, round((i + 1) * step) - round(i * step)) * unit for i in range(count)]


def _rgb(colour: str) -> tuple[int, int, int]:
    value = colour.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _on_matte(image: Image.Image, matte: str | None) -> Image.Image:
    rgba = image.convert("RGBA")
    if matte is None:
        return rgba
    solid = Image.new("RGBA", rgba.size, (*_rgb(matte), 255))
    solid.alpha_composite(rgba)
    return solid.convert("RGB")


def _gif_frame(image: Image.Image) -> Image.Image:
    """A frame in the 256 colours of a GIF; the last one stands for clear pixels."""
    if image.mode == "RGB":
        return image.quantize(256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    alpha = image.getchannel("A")
    frame = image.convert("RGB").quantize(_CLEAR, method=Image.Quantize.MEDIANCUT,
                                          dither=Image.Dither.NONE)
    palette = (frame.getpalette() or [])[:_CLEAR * 3]
    frame.putpalette(palette + [0] * (256 * 3 - len(palette)))
    frame.paste(_CLEAR, mask=alpha.point(lambda a: 255 if a < 128 else 0))
    frame.info["transparency"] = _CLEAR
    return frame


def _frames(paths: list[Path], fmt: str, matte: str | None) -> list[Image.Image]:
    # A list, not a generator: Pillow walks the frames of a PNG twice.
    pictures = []
    for path in paths:
        with Image.open(path) as image:
            frame = _on_matte(image, matte)
        pictures.append(_gif_frame(frame) if fmt == "gif" else frame)
    return pictures


def write(frames: list[Path], path: str | Path, fmt: str | None = None, *, fps: float = 12.0,
          loop: bool = True, matte: str | None = None, quality: int = 90) -> Path:
    """Write ``frames`` (picture files of one size) to ``path`` as one animated picture.

    ``fmt`` is ``gif``, ``apng`` or ``webp``; left out, the suffix of ``path``
    says which (``.png`` and ``.apng`` both mean APNG). ``fps`` is how many
    frames play a second, and ``loop`` whether it starts again at the end.
    ``matte`` is a colour (``#rrggbb``) put behind the frames; without one
    they stay transparent, which a GIF can only do pixel by pixel: one that
    is less than half solid is left clear. ``quality`` (1-100) is for WebP,
    and 100 makes it lossless.
    """
    path = Path(path)
    if fmt is None:
        fmt = "apng" if path.suffix.lower() == ".png" else path.suffix
    fmt = check(fmt, fps, matte)
    check_quality(quality)
    if not frames:
        raise OptionError("there are no frames to animate")
    if fmt == "webp":
        from PIL import features
        if not features.check("webp"):
            raise OptionError("this installation of Pillow cannot write WebP")

    with Image.open(frames[0]) as picture:
        check_size(len(frames), picture.size)

    first, *rest = _frames(list(frames), fmt, matte)
    times = durations(len(frames), fps, 10 if fmt == "gif" else 1)
    options: dict = {"save_all": True, "append_images": rest, "duration": times}
    if fmt == "gif":
        # Every frame is the whole picture, so the one before it is cleared away first.
        options.update(format="GIF", disposal=2, optimize=False)
        if loop:
            options["loop"] = 0          # a GIF with no loop count plays once
        if "transparency" in first.info:
            options["transparency"] = _CLEAR
    elif fmt == "apng":
        options.update(format="PNG", loop=0 if loop else 1, disposal=0, blend=0)
    else:
        options.update(format="WEBP", loop=0 if loop else 1, quality=quality,
                       lossless=quality == 100, exact=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    try:
        first.save(temp, **options)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return path


__all__ = ["FORMATS", "MAX_PIXELS", "check", "check_size", "durations", "file_name", "format_of",
           "write"]
