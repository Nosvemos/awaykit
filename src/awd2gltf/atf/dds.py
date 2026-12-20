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


def _colour_blocks(endpoints: np.ndarray, index_bytes: bytes, bw: int, bh: int,
                   alone: bool) -> np.ndarray:
    """The 8-byte colour part of every DXT block: two 5-6-5 colours and 32 choice bits.

    ``alone`` is DXT1, where the order of the two colours has a meaning: a
    block whose first colour is not the larger one has three colours and a
    transparent one. ATF never means that (the colour picture is lossy and
    cannot keep an order), so such a block has its colours swapped and its
    choices turned to match.
    """
    d._check_endpoints(endpoints, bw, bh, "colour")
    if len(index_bytes) < bw * bh * 4:
        raise AtfError(f"colour index stream too short ({len(index_bytes)} bytes, "
                       f"need {bw * bh * 4})")
    ep = endpoints.astype(np.uint16)
    packed = (ep[..., 0] >> 3 << 11) | (ep[..., 1] >> 2 << 5) | (ep[..., 2] >> 3)
    first, second = packed[:bh, :bw].reshape(-1), packed[bh:2 * bh, :bw].reshape(-1)
    choices = np.frombuffer(index_bytes, np.uint8, count=bw * bh * 4).reshape(-1, 4)
    choices = choices.view("<u4").reshape(-1).copy()
    if alone:
        swap = first < second
        first, second = np.where(swap, second, first), np.where(swap, first, second)
        # 0 <-> 1 and 2 <-> 3: the lowest bit of every choice
        choices[swap] ^= 0x55555555
        choices[first == second] = 0            # both colours the same: any choice is that colour
    out = np.empty((bw * bh, 8), np.uint8)
    out[:, 0:2] = first.astype("<u2").view(np.uint8).reshape(-1, 2)
    out[:, 2:4] = second.astype("<u2").view(np.uint8).reshape(-1, 2)
    out[:, 4:8] = choices.astype("<u4").view(np.uint8).reshape(-1, 4)
    return out


def _alpha_blocks(endpoints: np.ndarray, index_bytes: bytes, bw: int, bh: int) -> np.ndarray:
    """The 8-byte alpha part of every DXT5 block: two values and 48 choice bits."""
    if endpoints.ndim == 3:
        endpoints = endpoints[..., 0]
    d._check_endpoints(endpoints, bw, bh, "alpha")
    if len(index_bytes) < bw * bh * 6:
        raise AtfError(f"alpha index stream too short ({len(index_bytes)} bytes, "
                       f"need {bw * bh * 6})")
    out = np.empty((bw * bh, 8), np.uint8)
    out[:, 0] = endpoints[:bh, :bw].reshape(-1)
    out[:, 1] = endpoints[bh:2 * bh, :bw].reshape(-1)
    out[:, 2:8] = np.frombuffer(index_bytes, np.uint8, count=bw * bh * 6).reshape(-1, 6)
    return out


def _dxt_level(head: d.Header, level: list[bytes], width: int, height: int) -> bytes | None:
    """The DXT blocks of one mip level, or ``None`` if the level has none."""
    parts = d._parts(head, level)["DXT5" if head.alpha else "DXT1"]
    bw, bh = d._block_grid(width, height)
    count = bw * bh
    if head.format in d._RAW:
        need = count * (16 if head.alpha else 8)
        return parts[0][:need] if len(parts[0]) >= need else None
    if not all(parts):
        return None
    colours = _colour_blocks(d._color_endpoints(parts[-1]).astype(np.uint8),
                             d._lzma_raw(parts[-2], count * 4 + 16), bw, bh, not head.alpha)
    if not head.alpha:
        return colours.tobytes()
    alpha = _alpha_blocks(d._jxr_decode(parts[1]), d._lzma_raw(parts[0], count * 6 + 16), bw, bh)
    return np.hstack([alpha, colours]).tobytes()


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
    has data for; with it, that level alone. A cube map becomes a DDS cube map.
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

    def size(level: int) -> tuple[int, int]:
        return max(1, head.width >> level), max(1, head.height >> level)

    def blocks(face: int, level: int) -> bytes | None:
        if head.format in d._PLAIN:
            return None
        try:
            return _dxt_level(head, d._level(raw, head, face, level)[0], *size(level))
        except AtfError:
            return None

    def pixels(face: int, level: int) -> bytes | None:
        try:
            rgba = d._decode_face(raw, head, face, level)
        except AtfError:
            return None
        return np.ascontiguousarray(rgba[..., [2, 1, 0, 3]]).tobytes()

    packed = all(blocks(face, first) is not None for face in order)
    read = blocks if packed else pixels
    faces: list[list[bytes]] = [[] for _ in order]
    for level in wanted:
        data = [read(face, level) for face in order]
        if any(item is None for item in data):      # a level is missing: the chain ends here
            break
        for chain, item in zip(faces, data):
            chain.append(item)
    if not faces[0]:
        raise AtfError("the file holds no image data" if mip is None
                       else f"mip level {mip} holds no image data")
    width, height = size(first)
    encoding = ("DXT5" if head.alpha else "DXT1") if packed else "BGRA"
    header = _header(width, height, len(faces[0]), head.cube, encoding.encode() if packed else None,
                     len(faces[0][0]) if packed else width * 4)
    return header + b"".join(b"".join(chain) for chain in faces), {
        "width": width, "height": height, "levels": len(faces[0]), "encoding": encoding}
