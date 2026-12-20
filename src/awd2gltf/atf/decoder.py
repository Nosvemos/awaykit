"""Decoder for ATF (Adobe Texture Format) textures, as used by Stage3D/Away3D.

An ATF file holds one picture (or the six faces of a cube map) at several mip
levels, and each level up to four times over, once for every family of
graphics hardware: DXT, PVRTC, ETC1 and, from version 3, ETC2. The decoder
uses whichever of them a file carries.

Header: 'ATF', then either
    new (data[6] == 0xFF): u8 version at 7, u32 BE length at 8, and at offset 12
        format(u8; bit 7 = cube map), width(log2 u8), height(log2 u8), mip count(u8);
        data blocks are prefixed with a UI32 big-endian length.
    old: UI24 length at 3 and the same four fields at offset 6; data blocks are
        prefixed with a UI24 big-endian length.

After the header come the faces, each with all its mip levels, largest first.
A level is a fixed number of length-prefixed blocks; a codec the file was not
made for leaves its blocks empty. By format:

    0, 1    one JPEG-XR picture (RGB, RGBA)
    3, 5    the plain blocks of DXT1/DXT5, PVRTC, ETC1 (and ETC2)
    2, 12   DXT1 as LZMA + JPEG-XR, then PVRTC and ETC1 (and ETC2) as
            LZMA + LZMA + JPEG-XR
    4, 13   DXT5 as two LZMA + JPEG-XR pairs (alpha, colour), then the others

The "LZMA + JPEG-XR" forms split every block in two: the per-pixel choices are
packed with LZMA and the block colours are kept as a small picture, one pixel
for a block: 5-6-5 bits for DXT, 5-5-5 for the others. The DXT colours keep
their order, which says whether a DXT1 block has four colours or three.

A file is not trusted for the sizes it gives: a side is at most 4096 pixels,
a JPEG-XR picture has to be the size its level needs, and an LZMA stream gets
no more dictionary than that level can fill. Whatever is wrong with a file
comes out as an AtfError.
"""
from __future__ import annotations

import lzma
import struct
from dataclasses import dataclass

import imagecodecs
import numpy as np

from ..errors import AtfError
from . import blocks as mobile

ATF_SIG = b"ATF"
_NEW_HEADER_LEN = 16
_OLD_HEADER_LEN = 10

_MAX_LOG2 = 12                  # 4096 pixels a side: the largest texture an ATF file holds
_PLAIN = (0, 1)                 # one JPEG-XR picture a level
_RAW = (3, 5)                   # plain blocks of every codec
_ALPHA = (1, 4, 5, 13)          # formats with an alpha channel

FORMAT_NAMES = {0: "RGB", 1: "RGBA", 2: "compressed", 3: "compressed (raw)",
                4: "compressed with alpha", 5: "compressed with alpha (raw)",
                12: "compressed (lossy)", 13: "compressed with alpha (lossy)"}

#: the faces of a cube map, in the order an ATF file stores them
FACES = ("negx", "posx", "negy", "posy", "negz", "posz")


@dataclass(frozen=True)
class Header:
    """The fixed fields at the start of an ATF file."""
    format: int
    width: int
    height: int
    mips: int
    cube: bool = False
    version: int = 0
    offset: int = _OLD_HEADER_LEN       # where the data blocks start
    prefix: int = 3                     # bytes of a block's length

    @property
    def faces(self) -> int:
        return 6 if self.cube else 1

    @property
    def alpha(self) -> bool:
        return self.format in _ALPHA

    @property
    def level_blocks(self) -> int:
        """How many blocks one mip level takes."""
        etc2 = self.version >= 3
        if self.format in _PLAIN:
            return 1
        if self.format in _RAW:
            return 4 if etc2 else 3
        return (10 if self.alpha else 8) + (3 if etc2 else 0)


def read_header(d: bytes) -> Header:
    if d[:3] != ATF_SIG:
        raise AtfError(f"not an ATF file (sig={d[:3]!r})")
    if len(d) < _OLD_HEADER_LEN:
        raise AtfError(f"truncated ATF header ({len(d)} bytes)")
    new = d[6] == 0xFF
    if new and len(d) < _NEW_HEADER_LEN:
        raise AtfError(f"truncated ATF header ({len(d)} bytes)")
    base = 12 if new else 6
    # The sizes are powers of two. Everything read later is sized from them, so
    # a file that claims more than the format allows is turned away here.
    if d[base + 1] > _MAX_LOG2 or d[base + 2] > _MAX_LOG2:
        raise AtfError(f"the header gives a size of 2^{d[base + 1]} x 2^{d[base + 2]} pixels; "
                       f"an ATF texture is at most {1 << _MAX_LOG2} pixels a side")
    return Header(format=d[base] & 0x7F, width=1 << d[base + 1], height=1 << d[base + 2],
                  mips=d[base + 3], cube=bool(d[base] & 0x80), version=d[7] if new else 0,
                  offset=base + 4, prefix=4 if new else 3)


def _spans(d: bytes, head: Header) -> list[tuple[int, int]]:
    """Start and length of every data block. A block may be empty."""
    spans = []
    at = head.offset
    while at + head.prefix <= len(d):
        length = int.from_bytes(d[at:at + head.prefix], "big")
        at += head.prefix
        if at + length > len(d):
            break
        spans.append((at, length))
        at += length
    return spans


def _levels(d: bytes, head: Header) -> list[list[tuple[int, int]]]:
    """The block spans of every mip level, face after face."""
    spans = _spans(d, head)
    size = head.level_blocks
    count = head.faces * head.mips
    # version 3 files are rare and their layout less certain: trust the file
    if head.version >= 3 and count and len(spans) % count == 0 and len(spans) >= count:
        size = len(spans) // count
    return [spans[i:i + size] for i in range(0, len(spans), size)]


def _level_blocks(d: bytes, head: Header, levels: list[list[tuple[int, int]]], face: int,
                  level: int) -> list[bytes]:
    """The blocks of one mip level of one face: none where the file has no data for it."""
    index = face * head.mips + level
    spans = levels[index] if index < len(levels) else []
    if not any(length for _, length in spans):
        return []
    return [d[start:start + length] for start, length in spans]


def _level(d: bytes, head: Header, face: int, mip: int | None) -> tuple[list[bytes], int]:
    """The blocks of one mip level of one face, and which level it is.

    Without ``mip`` it is the largest level the file has data for: a file can
    leave its first levels empty, to be streamed in later.
    """
    levels = _levels(d, head)
    wanted = range(head.mips) if mip is None else [mip]
    if mip is not None and not 0 <= mip < max(1, head.mips):
        raise AtfError(f"no mip level {mip} (the file has {head.mips})")
    for level in wanted:
        blocks = _level_blocks(d, head, levels, face, level)
        if blocks:
            return blocks, level
    if mip is None:
        raise AtfError("the file holds no image data")
    raise AtfError(f"mip level {mip} holds no image data")


def info(raw: bytes) -> dict:
    """Header facts of an ATF file: format, size, mip count, cube map, codecs.

    The codecs can only be told from the whole file; the header alone is
    enough for the rest.
    """
    head = read_header(raw)
    return {"format": FORMAT_NAMES.get(head.format, f"unknown ({head.format})"),
            "width": head.width, "height": head.height, "mipmaps": head.mips,
            "cubemap": head.cube, "version": head.version, "codecs": _codecs(raw, head)}


def _parts(head: Header, level: list[bytes]) -> dict[str, list[bytes]]:
    """The blocks of a level by codec, empty ones included."""
    level = level + [b""] * 16
    dxt = "DXT5" if head.alpha else "DXT1"
    if head.format in _RAW:
        return {dxt: level[0:1], "PVRTC": level[1:2], "ETC1": level[2:3], "ETC2": level[3:4]}
    first = 4 if head.alpha else 2
    return {dxt: level[:first], "PVRTC": level[first:first + 3],
            "ETC1": level[first + 3:first + 6], "ETC2": level[first + 6:first + 9]}


def _codecs(raw: bytes, head: Header) -> list[str]:
    if head.format not in FORMAT_NAMES:
        return []
    if head.format in _PLAIN:
        return ["JPEG-XR"]
    try:
        level, _ = _level(raw, head, 0, None)
    except AtfError:
        return []
    return [name for name, parts in _parts(head, level).items() if all(parts)]


def _lzma_raw(block: bytes, max_out: int) -> bytes:
    """Decode an ATF raw-LZMA block: 1 prop byte + 4-byte dict size + stream.

    No more than ``max_out`` bytes are read out of it.
    """
    if len(block) < 5:
        raise AtfError(f"LZMA block too short ({len(block)} bytes)")
    props = block[0]
    if props >= 9 * 5 * 5:
        raise AtfError(f"invalid LZMA properties byte 0x{props:02x}")
    # The decoder sets aside as much memory as the dictionary size says, and
    # the file says it: up to 4 GB. A stream cannot reach back further than
    # the bytes it has given, so what is read out is all the dictionary it needs.
    dict_size = min(struct.unpack_from("<I", block, 1)[0], max(max_out, 4096))
    filt = [{"id": lzma.FILTER_LZMA1, "dict_size": dict_size,
             "lc": (props % 45) % 9, "lp": (props % 45) // 9, "pb": props // 45}]
    try:
        dec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filt)
        return dec.decompress(block[5:], max_out)
    except (lzma.LZMAError, ValueError, MemoryError) as exc:
        raise AtfError(f"corrupt LZMA block: {str(exc) or type(exc).__name__}") from exc


# The two JPEG-XR pixel formats that pack a pixel into 16 bits: 5 bits a channel,
# and 5, 6 and 5. ATF keeps block colours in them.
_JXR_555 = bytes.fromhex("24c3dd6f034efe4bb1853d77768dc909")
_JXR_565 = bytes.fromhex("24c3dd6f034efe4bb1853d77768dc90a")
_JXR_FORMAT, _JXR_WIDTH, _JXR_IMAGE = 0xBC01, 0xBC80, 0xBCC0


def _jxr_tags(block: bytes) -> dict[int, tuple[int, int]]:
    """The entries of a JPEG-XR container: tag -> (its value, where that is written).

    Nothing comes back for a container that cannot be read, or that has an
    entry twice: which of the two counts is then anyone's guess.
    """
    if block[:3] != b"II\xbc" or block[3:4] not in (b"\0", b"\x01"):
        return {}
    tags = {}
    try:
        at = struct.unpack_from("<I", block, 4)[0]
        count = struct.unpack_from("<H", block, at)[0]
        for entry in range(at + 2, at + 2 + 12 * count, 12):
            tag, kind, _, value = struct.unpack_from("<HHII", block, entry)
            if tag in tags:
                return {}
            # a 16-bit value may have anything after it; where the picture
            # starts is read as 32 bits whatever its kind, as the library does
            tags[tag] = (value & 0xFFFF if kind == 3 and tag != _JXR_IMAGE else value, entry + 8)
    except struct.error:
        return {}
    return tags


def _jxr_size(block: bytes) -> tuple[int, int] | None:
    """Width and height of a JPEG-XR picture, or ``None`` if it has no readable header.

    They are read from the picture itself, not from the container around it:
    the container repeats them, but the JPEG-XR library goes by the picture's
    own header and makes an array of that size whatever else the file says.
    """
    start = _jxr_tags(block).get(_JXR_IMAGE, (0, 0))[0]
    if not start or block[start:start + 8] != b"WMPHOTO\0" or len(block) < start + 20:
        return None
    size = ">HH" if block[start + 10] & 0x80 else ">II"
    width, height = struct.unpack_from(size, block, start + 12)
    return width + 1, height + 1


def _jxr_format(block: bytes) -> bytes:
    """The pixel format a JPEG-XR container names, as its 16 bytes."""
    at = _jxr_tags(block).get(_JXR_FORMAT, (0, 0))[0]
    return block[at:at + 16] if at else b""


def _jxr_widened(block: bytes) -> bytes | None:
    """The same picture declared one pixel wider, where it takes that to read it.

    The JPEG-XR library leaves every row but the first undefined when a
    picture packs its pixels into 16 bits and is an odd number of them wide:
    the block colours of a mip level one block wide. A picture is stored in
    16x16 macroblocks whatever its size, so the next column is there to be
    read, and `_jxr_decode` drops it again.
    """
    if _jxr_format(block) not in (_JXR_555, _JXR_565):
        return None
    tags = _jxr_tags(block)
    width, where = tags.get(_JXR_WIDTH, (0, 0))
    start = tags.get(_JXR_IMAGE, (0, 0))[0]
    if width % 2 == 0 or block[start:start + 8] != b"WMPHOTO\0" or len(block) < start + 16:
        return None
    flags = block[start + 10]
    if flags & 0x20:             # a picture cut out of a larger one: left as it is
        return None
    size = ">H" if flags & 0x80 else ">I"
    if struct.unpack_from(size, block, start + 12)[0] != width - 1:
        return None
    out = bytearray(block)
    struct.pack_into(size, out, start + 12, width)
    struct.pack_into("<I", out, where, width + 1)
    return bytes(out)


def _jxr_decode(block: bytes, width: int, height: int) -> np.ndarray:
    """A JPEG-XR picture of 8 bits a channel that must be ``width`` x ``height``.

    The size is checked before anything is decoded: the picture states its own,
    and a file could have a few bytes ask for gigabytes of memory, or put a
    picture of another size where the header promised this one. It comes back
    as (height, width) for a grey picture and (height, width, 3 or more) otherwise.
    """
    size = _jxr_size(block)
    if size is None:
        raise AtfError("corrupt JPEG-XR block: no picture header")
    if size != (width, height):
        raise AtfError(f"a JPEG-XR picture is {size[0]}x{size[1]} where the mip level "
                       f"needs {width}x{height}")
    wider = _jxr_widened(block)
    try:
        if wider is not None:
            image = imagecodecs.jpegxr_decode(wider)[:, :-1]
        else:
            image = imagecodecs.jpegxr_decode(block)
    except Exception as exc:  # imagecodecs raises its own JpegxrError hierarchy
        raise AtfError(f"corrupt JPEG-XR block: {exc}") from exc
    if image.dtype != np.uint8:
        # ATF only has pictures of 8 bits a channel (or 16 bits a pixel, which
        # come back as 8 a channel); JPEG-XR itself can also hold 16-bit and
        # floating-point ones
        raise AtfError(f"a JPEG-XR picture has {image.dtype} values; ATF pictures have "
                       "8 bits a channel")
    if image.shape[:2] != (height, width) or image.ndim not in (2, 3) \
            or (image.ndim == 3 and image.shape[2] < 3):
        shape = "x".join(map(str, image.shape))
        raise AtfError(f"a JPEG-XR picture decoded to {shape} values where the mip level "
                       f"needs {height}x{width} pixels")
    return image


def _block_grid(width: int, height: int) -> tuple[int, int]:
    """Number of 4x4 blocks across/down; sub-4 mip sizes still occupy one block."""
    return max(1, (width + 3) // 4), max(1, (height + 3) // 4)


def _blocks_to_image(px: np.ndarray, width: int, height: int) -> np.ndarray:
    """(bh, bw, 16[, C]) per-block texels (row-major in block) -> (H, W[, C]) image."""
    bh, bw = px.shape[:2]
    tail = px.shape[3:]
    img = px.reshape((bh, bw, 4, 4) + tail).swapaxes(1, 2)
    return img.reshape((bh * 4, bw * 4) + tail)[:height, :width]


def _dxt_colours(jxr_block: bytes, bw: int, bh: int) -> np.ndarray:
    """The two colours of every DXT block, as the 16-bit 5-6-5 values a block holds.

    They come back as (2 * bh, bw): the first colours above the second ones.
    The picture is a 5-6-5 one, which the JPEG-XR library hands over with its
    values shifted up to 8 bits, so shifting them down again gives exactly
    what was stored. A picture of another kind is cut down to the same bits: a
    DXT block has no room for more.
    """
    ep = _jxr_decode(jxr_block, bw, 2 * bh)
    if ep.ndim == 2:
        ep = np.repeat(ep[..., None], 3, axis=2)
    ep = ep.astype(np.uint16)
    return (ep[..., 0] >> 3) << 11 | (ep[..., 1] >> 2) << 5 | ep[..., 2] >> 3


def _strip_index(raw_bytes: bytes, n: int) -> bytes:
    """Return the n-byte LZMA index stream.

    Some streams decompress to a few extra bytes; across the game's textures
    those are always trailing zero padding, never a leading flag byte, so the
    payload always starts at byte 0.
    """
    return raw_bytes[:n]


def _choices(block: bytes, count: int, what: str) -> np.ndarray:
    """The ``count`` bytes of per-pixel choices an LZMA block unpacks to."""
    data = _strip_index(_lzma_raw(block, count + 16), count)
    if len(data) < count:
        raise AtfError(f"{what} index stream too short ({len(data)} bytes, need {count})")
    return np.frombuffer(data, np.uint8)


def _packed_dxt(head: Header, dxt: list[bytes], width: int, height: int) -> np.ndarray:
    """The DXT blocks of a packed level, put back together as a graphics card takes them.

    One row for a block: 8 bytes of DXT1 (two 5-6-5 colours and 32 choice
    bits), or 16 of DXT5 (two alpha values and 48 choice bits, then the same
    8 bytes of colour). Nothing is changed on the way: the order of the two
    colours is the file's, and in DXT1 it has a meaning (see `_bc1_colors`).
    """
    bw, bh = _block_grid(width, height)
    count = bw * bh
    out = np.empty((count, 16 if head.alpha else 8), np.uint8)
    colours = _dxt_colours(dxt[-1], bw, bh).astype("<u2")
    out[:, -8:-4] = np.stack([colours[:bh].reshape(-1), colours[bh:].reshape(-1)],
                             axis=1).view(np.uint8)
    out[:, -4:] = _choices(dxt[-2], count * 4, "colour").reshape(count, 4)
    if head.alpha:
        ends = _jxr_decode(dxt[1], bw, 2 * bh)
        if ends.ndim == 3:
            ends = ends[..., 0]
        out[:, 0] = ends[:bh].reshape(-1)
        out[:, 1] = ends[bh:].reshape(-1)
        out[:, 2:8] = _choices(dxt[0], count * 6, "alpha").reshape(count, 6)
    return out


def _alpha_palette(a0: np.ndarray, a1: np.ndarray) -> np.ndarray:
    """BC4 8-entry palette per block (last axis) from int32 endpoint arrays."""
    hi = np.stack([a0, a1,
                   (6 * a0 + a1) // 7, (5 * a0 + 2 * a1) // 7, (4 * a0 + 3 * a1) // 7,
                   (3 * a0 + 4 * a1) // 7, (2 * a0 + 5 * a1) // 7, (a0 + 6 * a1) // 7],
                  axis=-1)
    z = np.zeros_like(a0)
    lo = np.stack([a0, a1, (4 * a0 + a1) // 5, (3 * a0 + 2 * a1) // 5,
                   (2 * a0 + 3 * a1) // 5, (a0 + 4 * a1) // 5, z, z + 255], axis=-1)
    return np.where((a0 > a1)[..., None], hi, lo)


def _alpha_selectors(index6: np.ndarray) -> np.ndarray:
    """(..., 6) uint8 packed 3-bit indices (little-endian 48-bit) -> (..., 16) int64."""
    val = np.zeros(index6.shape[:-1], np.uint64)
    for k in range(6):
        val |= index6[..., k].astype(np.uint64) << np.uint64(8 * k)
    shifts = np.arange(0, 48, 3, dtype=np.uint64)
    return ((val[..., None] >> shifts) & np.uint64(7)).astype(np.int64)


def _rgb565_planes(c: np.ndarray) -> np.ndarray:
    """uint16 RGB565 array -> (..., 3) int32 RGB888 (x*255//max expansion)."""
    c = c.astype(np.int32)
    return np.stack([((c >> 11) & 31) * 255 // 31,
                     ((c >> 5) & 63) * 255 // 63,
                     (c & 31) * 255 // 31], axis=-1)


def _bc1_colors(blk: np.ndarray, punchthrough: bool) -> np.ndarray:
    """(N, 8) uint8 BC1 colour blocks -> (N, 16, 4) uint8 RGBA texels.

    With `punchthrough` (DXT1) a block whose first colour is not the larger
    one, as 16-bit values, has three colours and not four: the third is half
    way between the two, and the fourth is black and transparent. BC2/BC3
    colour blocks always have four.
    """
    c0 = blk[:, 0].astype(np.uint16) | (blk[:, 1].astype(np.uint16) << 8)
    c1 = blk[:, 2].astype(np.uint16) | (blk[:, 3].astype(np.uint16) << 8)
    e0, e1 = _rgb565_planes(c0), _rgb565_planes(c1)                  # (N, 3)
    opaque = np.full(e0.shape[:1] + (1,), 255, np.int32)
    pal = np.stack([e0, e1, (2 * e0 + e1) // 3, (e0 + 2 * e1) // 3], axis=1)   # (N,4,3)
    pal = np.concatenate([pal, np.repeat(opaque[:, None], 4, axis=1)], axis=2)  # (N,4,4)
    if punchthrough:
        three = c0 <= c1
        pal[three, 2, :3] = (e0[three] + e1[three]) // 2
        pal[three, 3] = 0
    bits = (blk[:, 4].astype(np.uint32) | (blk[:, 5].astype(np.uint32) << 8)
            | (blk[:, 6].astype(np.uint32) << 16) | (blk[:, 7].astype(np.uint32) << 24))
    sel = ((bits[:, None] >> np.arange(0, 32, 2, dtype=np.uint32)) & 3).astype(np.intp)
    return np.take_along_axis(pal.astype(np.uint8), sel[..., None], axis=1)   # (N, 16, 4)


def _raw_blocks(data: bytes, width: int, height: int, block_size: int) -> np.ndarray:
    bw, bh = _block_grid(width, height)
    need = bw * bh * block_size
    if len(data) < need:
        raise AtfError(f"raw block data too short ({len(data)} bytes, need {need} "
                       f"for {width}x{height})")
    return np.frombuffer(data, np.uint8, count=need).reshape(bw * bh, block_size)


def _dxt1_pixels(blk: np.ndarray, width: int, height: int) -> np.ndarray:
    """(N, 8) DXT1/BC1 blocks -> RGBA."""
    bw, bh = _block_grid(width, height)
    px = _bc1_colors(blk, punchthrough=True)
    return np.ascontiguousarray(_blocks_to_image(px.reshape(bh, bw, 16, 4), width, height))


def _dxt5_pixels(blk: np.ndarray, width: int, height: int) -> np.ndarray:
    """(N, 16) DXT5/BC3 blocks, alpha before colour -> RGBA."""
    bw, bh = _block_grid(width, height)
    a0 = blk[:, 0].astype(np.int32)
    a1 = blk[:, 1].astype(np.int32)
    alpha = np.take_along_axis(_alpha_palette(a0, a1), _alpha_selectors(blk[:, 2:8]), axis=1)
    px = _bc1_colors(blk[:, 8:16], punchthrough=False)
    px[..., 3] = alpha
    return np.ascontiguousarray(_blocks_to_image(px.reshape(bh, bw, 16, 4), width, height))


def _decode_dxt1_raw(data: bytes, width: int, height: int) -> np.ndarray:
    """Standard DXT1/BC1 decode (8 bytes per 4x4 block) -> RGBA."""
    return _dxt1_pixels(_raw_blocks(data, width, height, 8), width, height)


def _five_bits(image: np.ndarray) -> np.ndarray:
    """The 5-bit values of a JPEG-XR picture that was stored as BGR555."""
    if image.ndim == 2:
        image = np.repeat(image[..., None], 3, axis=2)
    return (image[..., :3] >> 3).astype(np.int32)


def _split_parts(parts: list[bytes], across: int, down: int,
                 what: str) -> tuple[bytes, bytes, np.ndarray]:
    """Unpack the LZMA + LZMA + JPEG-XR form of an ETC1 or PVRTC level.

    The level has ``across`` x ``down`` blocks; its picture of colours is as
    wide and twice as high, the first colours above the second ones.
    """
    count = across * down
    flags = _lzma_raw(parts[0], count + 16)
    choices = _lzma_raw(parts[1], count * 4 + 16)
    if len(flags) < count or len(choices) < count * 4:
        raise AtfError(f"{what} data too short for {count} blocks")
    return flags, choices, _five_bits(_jxr_decode(parts[2], across, 2 * down))


def _opaque(rgb: np.ndarray) -> np.ndarray:
    return np.dstack([rgb[..., :3], np.full(rgb.shape[:2], 255, np.uint8)])


def _decode_etc(data: np.ndarray, width: int, height: int, alpha: bool,
                etc2: bool = False) -> np.ndarray:
    """ETC blocks -> RGBA.

    ETC1 has no alpha of its own: ATF keeps it as a second picture after the
    first, with the alpha as its brightness. ETC2 pairs every colour block
    with an alpha block before it.
    """
    bw, bh = _block_grid(width, height)
    count = bw * bh

    def picture(texels: np.ndarray) -> np.ndarray:
        return _blocks_to_image(texels.reshape((bh, bw) + texels.shape[1:]), width, height)

    if not alpha:
        return _opaque(picture(mobile.decode_etc(data[:count], etc2)))
    if etc2:
        pairs = data[:count * 2].reshape(count, 16)
        rgb = picture(mobile.decode_etc(pairs[:, 8:], etc2=True))
        return np.dstack([rgb, picture(mobile.decode_eac(pairs[:, :8]))])
    rgb = picture(mobile.decode_etc(data[:count]))
    return np.dstack([rgb, picture(mobile.decode_etc(data[count:count * 2]))[..., 1]])


def _etc_blocks(data: bytes, width: int, height: int, alpha: bool) -> np.ndarray:
    bw, bh = _block_grid(width, height)
    need = bw * bh * (16 if alpha else 8)
    if len(data) < need:
        raise AtfError(f"ETC data too short ({len(data)} bytes, need {need} "
                       f"for {width}x{height})")
    return np.frombuffer(data, np.uint8, count=need).reshape(-1, 8)


def _pvrtc_size(width: int, height: int) -> tuple[int, int]:
    """PVRTC pictures are never smaller than 8 pixels a side."""
    return max(8, width), max(8, height)


def _decode_pvrtc(data: bytes, width: int, height: int, alpha: bool) -> np.ndarray:
    """A PVRTC level; one under 8 pixels sits in the top left corner of its 8x8 picture."""
    wide, high = _pvrtc_size(width, height)
    rgba = mobile.decode_pvrtc(data, wide, high)[:height, :width]
    return rgba if alpha else _opaque(rgba)


def _decode_dxt5_raw(data: bytes, width: int, height: int) -> np.ndarray:
    """Standard (interleaved) DXT5/BC3 decode: 16 bytes per 4x4 block -> RGBA."""
    return _dxt5_pixels(_raw_blocks(data, width, height, 16), width, height)


def _decode_plain(block: bytes, alpha: bool, width: int, height: int) -> np.ndarray:
    """Formats 0 and 1: the level is one JPEG-XR picture."""
    if not block:
        raise AtfError("the mip level holds no image data")
    img = _jxr_decode(block, width, height)
    if img.ndim == 2:
        img = np.repeat(img[..., None], 3, axis=2)
    if alpha and img.shape[2] >= 4:
        return np.ascontiguousarray(img[..., :4])
    return _opaque(img)


def _decode_raw(head: Header, parts: dict[str, list[bytes]], width: int,
                height: int) -> np.ndarray:
    """Formats 3 and 5: the plain blocks of the first codec the level has."""
    dxt = parts["DXT5" if head.alpha else "DXT1"][0]
    if dxt:
        return (_decode_dxt5_raw if head.alpha else _decode_dxt1_raw)(dxt, width, height)
    if parts["ETC2"][0]:
        data = _etc_blocks(parts["ETC2"][0], width, height, head.alpha)
        return _decode_etc(data, width, height, head.alpha, etc2=True)
    if parts["ETC1"][0]:
        data = _etc_blocks(parts["ETC1"][0], width, height, head.alpha)
        return _decode_etc(data, width, height, head.alpha)
    if parts["PVRTC"][0]:
        return _decode_pvrtc(parts["PVRTC"][0], width, height, head.alpha)
    raise AtfError("the mip level holds no image data")


def _decode_split(head: Header, parts: dict[str, list[bytes]], width: int,
                  height: int) -> np.ndarray:
    """Formats 2, 4, 12 and 13: the first codec the level has, put back together."""
    bw, bh = _block_grid(width, height)
    dxt = parts["DXT5" if head.alpha else "DXT1"]
    if all(dxt):
        blocks = _packed_dxt(head, dxt, width, height)
        if head.alpha:
            return _dxt5_pixels(blocks, width, height)
        rgba = _dxt1_pixels(blocks, width, height)
        # These formats have no alpha. The fourth colour of a three-colour
        # block, transparent on a graphics card, is black here; the encoder
        # never uses it.
        rgba[..., 3] = 255
        return rgba
    if all(parts["ETC1"]):
        # with alpha there is a second picture, and its blocks follow the first one's
        down = bh * (2 if head.alpha else 1)
        data = mobile.join_etc1(*_split_parts(parts["ETC1"], bw, down, "ETC1"), bw * down)
        return _decode_etc(data, width, height, head.alpha)
    if all(parts["PVRTC"]):
        wide, high = _pvrtc_size(width, height)
        across, down = wide // 4, high // 4
        data = mobile.join_pvrtc(*_split_parts(parts["PVRTC"], across, down, "PVRTC"),
                                 across, down, head.alpha)
        return _decode_pvrtc(data, width, height, head.alpha)
    if any(parts["ETC2"]):
        raise AtfError("the file only holds ETC2 in its packed form, which is not supported "
                       "(plain ETC2 blocks, DXT, ETC1 and PVRTC are)")
    if any(any(blocks) for blocks in parts.values()):
        raise AtfError("the mip level is incomplete: some of its blocks are missing")
    raise AtfError("the mip level holds no image data")


def _decode_face(raw: bytes, head: Header, face: int, mip: int | None) -> np.ndarray:
    if head.format not in FORMAT_NAMES:
        raise AtfError(f"unsupported ATF format {head.format} "
                       f"(supported: {', '.join(map(str, FORMAT_NAMES))})")
    level, mip = _level(raw, head, face, mip)
    return _decode_level(head, level, max(1, head.width >> mip), max(1, head.height >> mip))


def _decode_level(head: Header, level: list[bytes], width: int, height: int) -> np.ndarray:
    """The blocks of one mip level as (height, width, 4) RGBA."""
    if head.format in _PLAIN:
        rgba = _decode_plain(level[0], head.alpha, width, height)
    elif head.format in _RAW:
        rgba = _decode_raw(head, _parts(head, level), width, height)
    else:
        rgba = _decode_split(head, _parts(head, level), width, height)
    if rgba.shape != (height, width, 4) or rgba.dtype != np.uint8:
        raise AtfError(f"the mip level decoded to {'x'.join(map(str, rgba.shape))} "
                       f"{rgba.dtype} values, not to {width}x{height} pixels")
    return rgba


def decode_faces(raw: bytes, mip: int | None = None) -> dict[str, np.ndarray]:
    """Decode the six faces of a cube map, by name (see :data:`FACES`).

    Raises AtfError if the file is not a cube map.
    """
    head = read_header(raw)
    if not head.cube:
        raise AtfError("not a cube map")
    return {name: _decode_face(raw, head, face, mip) for face, name in enumerate(FACES)}


def cross(faces: dict[str, np.ndarray]) -> np.ndarray:
    """Lay the six faces of a cube map out as one picture, an unfolded cube:

            posy
        negx posz posx negz
            negy
    """
    size = faces["posz"].shape[0]
    out = np.zeros((size * 3, size * 4, 4), np.uint8)
    places = {"posy": (0, 1), "negx": (1, 0), "posz": (1, 1), "posx": (1, 2),
              "negz": (1, 3), "negy": (2, 1)}
    for name, (row, column) in places.items():
        face = faces[name][:size, :size]
        out[row * size:row * size + face.shape[0],
            column * size:column * size + face.shape[1]] = face
    return out


def decode(raw: bytes, mip: int | None = None) -> np.ndarray:
    """Decode ATF bytes into an (H, W, 4) RGBA uint8 array.

    ``mip`` picks a mip level, 0 being the largest; without it the largest
    level the file has data for is decoded. A cube map comes back as one
    picture with its faces unfolded (see :func:`cross`); :func:`decode_faces`
    gives the faces one by one.

    Raises AtfError for non-ATF, unsupported or malformed input.
    """
    head = read_header(raw)
    if head.cube:
        return cross(decode_faces(raw, mip))
    return _decode_face(raw, head, 0, mip)


def is_atf(raw: bytes) -> bool:
    return raw[:3] == ATF_SIG


def _read(path) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError as exc:
        raise AtfError(f"cannot read {path}: {exc.strerror or exc}") from exc


def decode_file(path, mip: int | None = None) -> np.ndarray:
    """Read and decode an .atf file from disk (see :func:`decode`)."""
    try:
        return decode(_read(path), mip)
    except AtfError as exc:
        raise AtfError(f"{path}: {exc}") from exc


def to_image(raw: bytes, mip: int | None = None):
    """Decode ATF bytes into a Pillow RGBA image."""
    from PIL import Image
    return Image.fromarray(decode(raw, mip), "RGBA")


def _save(rgba: np.ndarray, path, fmt: str | None, quality: int) -> None:
    from pathlib import Path

    from PIL import Image

    from .. import pictures
    data, _ = pictures.encode(Image.fromarray(rgba, "RGBA"), fmt or Path(path).suffix, quality)
    Path(path).write_bytes(data)


def atf_to_image(in_path, out_path, mip: int | None = None, fmt: str | None = None,
                 quality: int = 90) -> tuple[int, int]:
    """Decode an ATF file and write it as a picture. Returns ``(width, height)``.

    The format is ``fmt`` (``png``, ``webp``, ``jpeg`` or ``tga``) or, without
    it, what the suffix of ``out_path`` says. ``quality`` is for WebP and JPEG;
    JPEG drops the alpha channel. A cube map is written as one picture with
    its faces unfolded. For DDS see :func:`atf_to_dds`.
    """
    rgba = decode_file(in_path, mip)
    _save(rgba, out_path, fmt, quality)
    return rgba.shape[1], rgba.shape[0]


def atf_to_png(in_path, out_path, mip: int | None = None) -> tuple[int, int]:
    """Decode an ATF file and write it as a PNG. Returns ``(width, height)``.

    A cube map is written as one picture with its faces unfolded.
    """
    return atf_to_image(in_path, out_path, mip, "png")


def atf_to_face_images(in_path, out_dir, mip: int | None = None, fmt: str = "png",
                       quality: int = 90, stem: str | None = None) -> list:
    """Write the six faces of a cube map as ``<name>_<face>.<suffix>`` in a folder.

    ``<name>`` is the name of the ATF file unless ``stem`` gives another one.
    Returns the paths written, in the order of :data:`FACES`.
    """
    from pathlib import Path

    from .. import pictures
    suffix = pictures.suffix(fmt)
    try:
        faces = decode_faces(_read(in_path), mip)
    except AtfError as exc:
        raise AtfError(f"{in_path}: {exc}") from exc
    written = []
    for name, rgba in faces.items():
        target = Path(out_dir) / f"{stem or Path(in_path).stem}_{name}{suffix}"
        _save(rgba, target, fmt, quality)
        written.append(target)
    return written


def atf_to_face_pngs(in_path, out_dir, mip: int | None = None) -> list:
    """Write the six faces of a cube map as ``<name>_<face>.png`` in a folder."""
    return atf_to_face_images(in_path, out_dir, mip)


def atf_to_dds(in_path, out_path, mip: int | None = None) -> dict:
    """Write an ATF file as a DDS file, with its mip levels; a cube map stays one.

    DXT blocks go into the file as they are, without being decoded; a file
    without them is written as 32-bit pixels. Returns the ``width`` and
    ``height`` of the first level, the number of ``levels`` and the
    ``encoding`` (``DXT1``, ``DXT5`` or ``BGRA``). A level that cannot be read
    is an AtfError and nothing is written. See :mod:`awd2gltf.atf.dds`.
    """
    from pathlib import Path

    from .dds import to_dds
    try:
        data, what = to_dds(_read(in_path), mip)
    except AtfError as exc:
        raise AtfError(f"{in_path}: {exc}") from exc
    Path(out_path).write_bytes(data)
    return what
