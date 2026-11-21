"""Helpers that build synthetic AWD / ATF byte streams for tests, so the suite
runs without the (git-ignored) game assets."""
from __future__ import annotations

import lzma
import struct
import zlib

import numpy as np


# --- AWD --------------------------------------------------------------------

def _str16(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("<H", len(b)) + b


def _block(block_id: int, btype: int, data: bytes, flags: int = 0) -> bytes:
    return struct.pack("<I", block_id) + bytes([0, btype, flags]) + \
        struct.pack("<I", len(data)) + data


def _stream(stype: int, ftype: int, payload: bytes) -> bytes:
    return bytes([stype, ftype]) + struct.pack("<I", len(payload)) + payload


def geometry_block(block_id: int, name: str, positions, indices, uvs,
                   geom_prop_len: int = 0, pos_ftype: int = 7) -> bytes:
    streams = b""
    pos_fmt = "d" if pos_ftype == 8 else "f"
    streams += _stream(1, pos_ftype,
                       struct.pack(f"<{len(positions)}{pos_fmt}", *positions))
    streams += _stream(2, 5, struct.pack(f"<{len(indices)}H", *indices))
    if uvs:
        streams += _stream(3, 7, struct.pack(f"<{len(uvs)}f", *uvs))
    sub = struct.pack("<I", 0) + streams           # sub_prop_len + streams
    data = _str16(name) + struct.pack("<H", 1)     # name + num_subs
    # geometry-level property block (non-zero exercises the skip path)
    data += struct.pack("<I", geom_prop_len) + b"\x00" * geom_prop_len
    data += struct.pack("<I", len(sub)) + sub
    return _block(block_id, 1, data)


def material_block(block_id: int, name: str) -> bytes:
    data = _str16(name) + struct.pack("<H", 2) + struct.pack("<I", 0)
    return _block(block_id, 81, data)


def instance_block(block_id: int, name: str, matrix12, geom_id: int,
                   material_ids=(), matrix_f64: bool = False) -> bytes:
    """MeshInstance block; matrix_f64 sets block flag 0x01 and stores 12 doubles."""
    data = struct.pack("<I", 0)                         # parent
    data += struct.pack("<12d" if matrix_f64 else "<12f", *matrix12)
    data += _str16(name)
    data += struct.pack("<I", geom_id)
    data += struct.pack("<H", len(material_ids))
    for mid in material_ids:
        data += struct.pack("<I", mid)
    return _block(block_id, 23, data, flags=0x07 if matrix_f64 else 0)


def vertex_clip_block(block_id: int, name: str, frames) -> bytes:
    """A type-112 vertex clip: name, 4 pad bytes, frame count (u16 at +4), then
    each frame = u32 stream length (vc*12) + vc*3 float positions."""
    vc = len(frames[0]) // 3
    L = vc * 12
    data = _str16(name) + b"\x00\x00\x00\x00" + struct.pack("<H", len(frames))
    for fr in frames:
        data += struct.pack("<I", L) + struct.pack(f"<{vc * 3}f", *fr)
    return _block(block_id, 112, data)


def awd_file(blocks: bytes, magic4: bytes = b"AWDc", compression: int = 1) -> bytes:
    """Header + body; the u32 at +8 is the stored (possibly compressed) body length."""
    body = zlib.compress(blocks) if compression == 1 else blocks
    header = magic4 + bytes([1, 0, 0, compression]) + struct.pack("<I", len(body))
    return header + body


# --- ATF --------------------------------------------------------------------

def lzma_raw_block(data: bytes) -> bytes:
    """Mirror the ATF raw-LZMA framing the decoder expects: props + dict + stream."""
    lc, lp, pb = 3, 0, 2
    props = pb * 45 + lp * 9 + lc            # 0x5d
    dict_size = 1 << 16
    filt = [{"id": lzma.FILTER_LZMA1, "dict_size": dict_size,
             "lc": lc, "lp": lp, "pb": pb}]
    comp = lzma.compress(data, format=lzma.FORMAT_RAW, filters=filt)
    return bytes([props]) + struct.pack("<I", dict_size) + comp


def atf_file(width: int, height: int, endpoints: np.ndarray,
             index_bytes: bytes, trailing_padding: int = 0) -> bytes:
    """Build a minimal new-header ATF (format 2 / DXT1) with the two blocks.

    ``trailing_padding`` appends zero bytes after the index stream, as some
    game textures do.
    """
    import imagecodecs
    log_w = width.bit_length() - 1
    log_h = height.bit_length() - 1
    # "ATF" + 9-byte preamble (data[6]=0xFF marks new header) + format/w/h/mips at 12
    header = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 1, 0, 0]) + \
        bytes([2, log_w, log_h, 1])
    blk_idx = lzma_raw_block(index_bytes + bytes(trailing_padding))
    blk_ep = imagecodecs.jpegxr_encode(endpoints)
    body = struct.pack(">I", len(blk_idx)) + blk_idx + \
        struct.pack(">I", len(blk_ep)) + blk_ep
    return header + body


def atf_raw_file(fmt: int, width: int, height: int, payload: bytes,
                 new_header: bool = True) -> bytes:
    """ATF with one plain-DXT block (format 3 = DXT1, 5 = DXT5).

    New header: fields at offset 12, UI32 block length. Old header: fields at
    offset 6, UI24 block length.
    """
    fields = bytes([fmt, width.bit_length() - 1, height.bit_length() - 1, 1])
    if new_header:
        header = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 0, 0, 0]) + fields
        return header + struct.pack(">I", len(payload)) + payload
    header = b"ATF" + bytes([0, 0, 0]) + fields
    return header + len(payload).to_bytes(3, "big") + payload


def dxt1_block(c0: int, c1: int, selectors) -> bytes:
    """One BC1 block: two RGB565 endpoints + 16 2-bit selectors (row-major)."""
    bits = sum((s & 3) << (2 * i) for i, s in enumerate(selectors))
    return struct.pack("<HHI", c0, c1, bits)


def dxt5_block(a0: int, a1: int, alpha_sel, c0: int, c1: int, color_sel) -> bytes:
    """One BC3 block: BC4 alpha (2 endpoints + 16 3-bit selectors) + BC1 colour."""
    abits = sum((s & 7) << (3 * i) for i, s in enumerate(alpha_sel))
    return bytes([a0, a1]) + abits.to_bytes(6, "little") + dxt1_block(c0, c1, color_sel)
