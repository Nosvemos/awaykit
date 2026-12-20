"""Finding, loading and preparing the textures of a model.

AWD files can link textures explicitly (BitmapTexture blocks referenced by a
material), but most exports ship them as loose files next to the model. For a
model ``ship.awd`` this module looks for::

    ship_<channel>[_<size>].<ext>     e.g. ship_diffuse_512.atf, ship_normal.png
    ship.<ext>                        a single file is used as the diffuse map

where ``<ext>`` is ``atf``, ``png``, ``jpg`` or ``jpeg`` and ``<channel>`` is
one of the names in :data:`CHANNEL_NAMES`. When a channel exists in several
sizes the largest image wins.
"""
from __future__ import annotations

import io
import os
import re
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from . import atf
from .errors import AtfError, OptionError
from .pictures import png_bytes  # noqa: F401  (kept here for the code that imports it from us)

#: Recognised file-name suffixes per texture channel.
CHANNEL_NAMES: dict[str, tuple[str, ...]] = {
    "diffuse": ("diffuse", "albedo", "basecolor", "color", "diff"),
    "normal": ("normal", "normals", "nrm"),
    "specular": ("specular", "spec"),
    "emissive": ("glow", "emissive", "emission"),
    "ambient": ("ao", "ambient", "occlusion"),
    "alpha": ("alpha", "opacity", "mask"),
    "metallic": ("metalness", "metallic"),
    "roughness": ("roughness",),
}
CHANNELS = tuple(CHANNEL_NAMES)
IMAGE_EXTENSIONS = (".atf", ".png", ".jpg", ".jpeg")

_ALIAS_TO_CHANNEL = {alias: ch for ch, aliases in CHANNEL_NAMES.items() for alias in aliases}
_PATTERN = re.compile(
    r"^(?P<stem>.+?)_(?P<alias>" + "|".join(sorted(_ALIAS_TO_CHANNEL, key=len, reverse=True))
    + r")(?:_(?P<size>\d+))?\.(?P<ext>atf|png|jpe?g)$", re.IGNORECASE)


@dataclass(frozen=True)
class TextureSource:
    """Where a texture comes from: a file, or bytes embedded in the AWD file."""

    path: Path | None = None
    data: bytes | None = None
    label: str = ""

    def __str__(self) -> str:
        return str(self.path) if self.path else (self.label or "<embedded>")


def parse_channel(name: str) -> str:
    """Map a user-supplied channel name (or alias such as ``glow``) to a channel."""
    key = name.strip().lower()
    if key in CHANNEL_NAMES:
        return key
    if key in _ALIAS_TO_CHANNEL:
        return _ALIAS_TO_CHANNEL[key]
    raise OptionError(f"unknown texture channel '{name}' (choose from {', '.join(CHANNELS)})")


def _files(directory: Path) -> tuple[str, ...]:
    # Not cached: a folder's modified time is not a safe cache key, because
    # Windows can report a stale one and a newly added texture would be missed.
    try:
        return tuple(os.listdir(directory))
    except OSError:
        return ()


def image_size(path: Path) -> tuple[int, int]:
    """Pixel size of an image file without decoding it (0x0 if unreadable)."""
    try:
        if path.suffix.lower() == ".atf":
            with open(path, "rb") as f:
                head = f.read(16)
            meta = atf.info(head)
            return meta["width"], meta["height"]
        with Image.open(path) as img:
            return img.size
    except (OSError, AtfError, ValueError, IndexError):
        return 0, 0


def _preference(path: Path) -> tuple[int, bool]:
    """Largest pixel area first; on a tie, the name without a size suffix."""
    width, height = image_size(path)
    match = _PATTERN.match(path.name)
    return width * height, bool(match) and match.group("size") is None


def find_textures(stem: str, directories: list[Path]) -> dict[str, Path]:
    """Texture files for a model named ``stem``, by channel.

    The first directory that holds any match for a channel wins; within it the
    largest image is chosen. When no channel file exists at all, a single
    ``<stem>.<ext>`` file becomes the diffuse map.
    """
    found: dict[str, Path] = {}
    wanted = stem.lower()
    for directory in directories:
        candidates: dict[str, list[Path]] = {}
        for name in _files(directory):
            match = _PATTERN.match(name)
            if match and match.group("stem").lower() == wanted:
                channel = _ALIAS_TO_CHANNEL[match.group("alias").lower()]
                candidates.setdefault(channel, []).append(directory / name)
        for channel, paths in candidates.items():
            if channel in found:
                continue
            found[channel] = max(paths, key=_preference)
    if not found:
        for directory in directories:
            for name in _files(directory):
                base, ext = os.path.splitext(name)
                if base.lower() == wanted and ext.lower() in IMAGE_EXTENSIONS:
                    return {"diffuse": directory / name}
    return {channel: found[channel] for channel in CHANNELS if channel in found}


def resolve_url(url: str, directories: list[Path]) -> Path | None:
    """Find the file an AWD texture block's URL points at.

    The URL is tried relative to each directory first, then by its bare file
    name, and finally with any image extension (``ship.jpg`` matches
    ``ship.atf``). Only files inside the directories are found: a file names
    its textures, it does not get to name any file of the computer, so an
    address with a drive, a leading slash or ``..`` counts by its file name
    alone.
    """
    clean = url.replace("\\", "/").split("?")[0]
    base = clean.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    stem = os.path.splitext(base)[0].lower()
    inside = not clean.startswith("/") and ":" not in clean and ".." not in clean.split("/")
    for directory in directories:
        for rel in ((clean, base) if inside else (base,)):
            candidate = directory / rel
            if rel and candidate.is_file():
                return candidate
    for directory in directories:
        for name in _files(directory):
            b, ext = os.path.splitext(name)
            if b.lower() == stem and ext.lower() in IMAGE_EXTENSIONS:
                return directory / name
    return None


# What Pillow raises for a file it cannot read. Most of it is OSError, but a
# damaged file can also get as far as a SyntaxError ("broken PNG file"), a
# ValueError ("Truncated IHDR chunk") and the errors of reading past its end.
_IMAGE_ERRORS = (OSError, SyntaxError, ValueError, TypeError, EOFError, IndexError,
                 OverflowError, MemoryError, struct.error)


def load(source: TextureSource) -> Image.Image:
    """Decode a texture (ATF, PNG, JPEG, ...) into an RGBA image."""
    try:
        if source.path is not None:
            raw = source.path.read_bytes()
        else:
            raw = source.data or b""
    except OSError as exc:
        raise AtfError(f"cannot read texture {source}: {exc.strerror or exc}") from exc
    if atf.is_atf(raw):
        try:
            return atf.to_image(raw)
        except AtfError as exc:
            raise AtfError(f"{source}: {exc}") from exc
    try:
        with Image.open(io.BytesIO(raw)) as img:
            return img.convert("RGBA")
    except Image.DecompressionBombError as exc:
        raise AtfError(f"{source}: the image is too large to load ({exc})") from exc
    except _IMAGE_ERRORS as exc:
        raise AtfError(f"{source}: not a supported image ({str(exc) or type(exc).__name__})") from exc


def _resized(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    return image if image.size == size else image.resize(size, Image.Resampling.BILINEAR)


def roughness_from_gloss(gloss: np.ndarray | float, scale: float = 1.0):
    """Approximate glTF roughness for an Away3D (Blinn-Phong) gloss exponent."""
    return np.sqrt(2.0 / (np.asarray(gloss, dtype=np.float64) * scale + 2.0))


def specular_to_pbr(specular: Image.Image, gloss: float = 50.0) -> Image.Image:
    """Repack an Away3D specular map for glTF.

    Away3D keeps specular strength in red and glossiness (scaled by the
    material's gloss) in green. The result holds roughness in green, as glTF's
    metallic-roughness texture expects, and strength in alpha, as
    ``KHR_materials_specular`` expects; red and blue (metalness) are zero.
    """
    rgba = np.asarray(specular.convert("RGBA"), dtype=np.float64)
    roughness = roughness_from_gloss(rgba[..., 1] / 255.0, gloss) * 255.0
    out = np.zeros(rgba.shape, dtype=np.uint8)
    out[..., 1] = np.clip(np.rint(roughness), 0, 255)
    out[..., 3] = rgba[..., 0].astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def metallic_roughness(metallic: Image.Image | None,
                       roughness: Image.Image | None) -> Image.Image:
    """Pack separate metalness/roughness maps into one glTF texture (B, G)."""
    ref = metallic or roughness
    assert ref is not None
    size = ref.size
    out = np.zeros((size[1], size[0], 3), dtype=np.uint8)
    out[..., 0] = 255
    if roughness is not None:
        out[..., 1] = np.asarray(_resized(roughness, size).convert("L"))
    else:
        out[..., 1] = 255
    if metallic is not None:
        out[..., 2] = np.asarray(_resized(metallic, size).convert("L"))
    return Image.fromarray(out, "RGB")


def with_alpha(color: Image.Image | None, mask: Image.Image) -> Image.Image:
    """Put a mask's red channel into a colour image's alpha channel."""
    if color is None:
        color = Image.new("RGBA", mask.size, (255, 255, 255, 255))
    color = color.convert("RGBA")
    alpha = _resized(mask, color.size).getchannel("R")
    color.putalpha(alpha)
    return color


def has_transparency(image: Image.Image) -> bool:
    if image.mode != "RGBA":
        return False
    lo, _hi = image.getchannel("A").getextrema()
    return lo < 255
