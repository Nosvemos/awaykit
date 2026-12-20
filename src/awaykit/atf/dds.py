"""ATF textures as DDS files.

An ATF file that holds DXT blocks goes into the DDS file as it is: the blocks
are not decoded and encoded again, so nothing is lost and every mip level
comes along. The packed formats keep the parts of a block apart (colours in a
JPEG-XR picture, choices in an LZMA stream); they are put back together as the
8 or 16 bytes a graphics card takes. A file without DXT blocks (plain RGB and
RGBA, or only ETC and PVRTC) is decoded and written as 32-bit pixels.

DDS header: https://learn.microsoft.com/windows/win32/direct3ddds/dds-header
"""
from __future__ import annotations

import struct

import numpy as np

from ..errors import AtfError
from . import decoder as d

_MAGIC = b"DDS "
_CAPS, _HEIGHT, _WIDTH, _PITCH, _PIXELFORMAT = 0x1, 0x2, 0x4, 0x8, 0x1000
_MIPMAPCOUNT, _LINEARSIZE = 0x20000, 0x80000
_FOURCC, _RGB, _ALPHAPIXELS = 0x4, 0x40, 0x1
_COMPLEX, _TEXTURE, _MIPMAP = 0x8, 0x1000, 0x400000
_CUBEMAP_ALL = 0x200 | 0xFC00
#: the order a DDS file keeps the faces of a cube map in
_FACE_ORDER = ("posx", "negx", "posy", "negy", "posz", "negz")


def _has_dxt(head: d.Header, level: list[bytes]) -> bool:
    """Whether a mip level holds DXT blocks."""
    if head.format in d._PLAIN:
        return False
    parts = d._parts(head, level)["DXT5" if head.alpha else "DXT1"]
    return bool(parts[0]) if head.format in d._RAW else all(parts)


def _dxt_level(head: d.Header, level: list[bytes], width: int, height: int) -> bytes:
    """The DXT blocks of one mip level, as they go into the file.

    Plain blocks are the file's own bytes. The packed formats keep the parts
    of a block apart; `decoder._packed_dxt` puts them back together, and the
    same blocks are what the decoder reads its pixels from.
    """
    parts = d._parts(head, level)["DXT5" if head.alpha else "DXT1"]
    if not _has_dxt(head, level):
        if any(parts):
            raise AtfError("the mip level is incomplete: some of its blocks are missing")
        raise AtfError("the level has no DXT blocks, unlike the first one")
    if head.format in d._RAW:
        return d._raw_blocks(parts[0], width, height, 16 if head.alpha else 8).tobytes()
    return d._packed_dxt(head, parts, width, height).tobytes()


def _pixel_level(head: d.Header, level: list[bytes], width: int, height: int) -> bytes:
    """One mip level decoded: the blue, green, red and alpha of every pixel."""
    rgba = d._decode_level(head, level, width, height)
    return np.ascontiguousarray(rgba[..., [2, 1, 0, 3]]).tobytes()


def _header(width: int, height: int, levels: int, cube: bool, fourcc: bytes | None,
            size: int) -> bytes:
    flags = _CAPS | _HEIGHT | _WIDTH | _PIXELFORMAT | (_LINEARSIZE if fourcc else _PITCH)
    caps = _TEXTURE
    if levels > 1:
        flags |= _MIPMAPCOUNT
        caps |= _MIPMAP | _COMPLEX
    if cube:
        caps |= _COMPLEX
    if fourcc:
        pixels = struct.pack("<II4s5I", 32, _FOURCC, fourcc, 0, 0, 0, 0, 0)
    else:           # blue, green, red, alpha: the order every DDS reader knows
        pixels = struct.pack("<II4s5I", 32, _RGB | _ALPHAPIXELS, b"\0" * 4, 32,
                             0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    return (_MAGIC + struct.pack("<7I44x", 124, flags, height, width, size, 0, levels)
            + pixels + struct.pack("<4I4x", caps, _CUBEMAP_ALL if cube else 0, 0, 0))


def to_dds(raw: bytes, mip: int | None = None) -> tuple[bytes, dict]:
    """An ATF file as the bytes of a DDS file, and what went into it.

    Without ``mip`` the file gets every mip level from the largest one the ATF
    has data for, down to the last one before a level it leaves empty; with
    it, that level alone. A cube map becomes a DDS cube map. A level that
    cannot be read, or that the file ends before, raises AtfError: a damaged
    file is never written with fewer levels and nothing to say so.
    The second value says the ``width`` and ``height`` of the first level, the
    number of ``levels`` and the ``encoding``: ``DXT1``, ``DXT5`` or ``BGRA``.
    """
    head = d.read_header(raw)
    if head.format not in d.FORMAT_NAMES:
        raise AtfError(f"unsupported ATF format {head.format} "
                       f"(supported: {', '.join(map(str, d.FORMAT_NAMES))})")
    _, first = d._level(raw, head, 0, mip)
    wanted = [first] if mip is not None else range(first, max(1, head.mips))
    order = [d.FACES.index(name) for name in _FACE_ORDER] if head.cube else [0]
    levels = d._levels(raw, head)

    def size(level: int) -> tuple[int, int]:
        return max(1, head.width >> level), max(1, head.height >> level)

    def blocks(face: int, level: int) -> list[bytes]:
        return d._level_blocks(raw, head, levels, face, level)

    # the first level says what the file is written as: its DXT blocks, or pixels
    packed = all(_has_dxt(head, blocks(face, first)) for face in order)
    read = _dxt_level if packed else _pixel_level
    faces: list[list[bytes]] = [[] for _ in order]
    def where(face: int, level: int) -> str:
        return f"mip level {level}" + (f" of face {d.FACES[face]}" if head.cube else "")

    for level in wanted:
        found = [blocks(face, level) for face in order]
        if not all(found):
            # A level the file leaves empty ends the chain. One the file stops
            # short of does not: every file has the blocks of all its levels,
            # empty or not, so this one was cut off.
            for face in order:
                if face * head.mips + level >= len(levels):
                    raise AtfError(f"the file ends before {where(face, level)}")
            break
        for chain, face, data in zip(faces, order, found):
            # A level that has data and cannot be read is an error as well:
            # the file would come out with fewer levels than it has and
            # nothing to say so.
            try:
                chain.append(read(head, data, *size(level)))
            except AtfError as exc:
                raise AtfError(f"{where(face, level)}: {exc}") from exc
    if not faces[0]:
        raise AtfError("the file holds no image data" if mip is None
                       else f"mip level {mip} holds no image data")
    width, height = size(first)
    encoding = ("DXT5" if head.alpha else "DXT1") if packed else "BGRA"
    header = _header(width, height, len(faces[0]), head.cube, encoding.encode() if packed else None,
                     len(faces[0][0]) if packed else width * 4)
    return header + b"".join(b"".join(chain) for chain in faces), {
        "width": width, "height": height, "levels": len(faces[0]), "encoding": encoding}
