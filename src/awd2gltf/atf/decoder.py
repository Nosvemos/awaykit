"""Decoder for ATF (Adobe Texture Format) textures, as used by Stage3D/Away3D.

The most common variant is format 2 ("compressed"), which on desktop stores a
DXT1 texture split into two length-prefixed blocks (big-endian UI32 length each):

    block 0 : raw LZMA stream -> DXT1 colour indices (4 bytes per 4x4 block)
    block 1 : JPEG-XR image   -> DXT1 colour endpoints, as 2 RGB pixels per block
              laid out as two stacked planes: top = colour0, bottom = colour1.

Adobe stores the endpoints lossily as full RGB888 (not RGB565), so we decode
straight to RGBA by interpolating the two endpoints per the 2-bit indices,
skipping the RGB565 round-trip for better quality.

Header: 'ATF', then either
    new (data[6] == 0xFF): u8 version at 7, u32 BE length at 8, and at offset 12
        format(u8; bit 7 = cubemap), width(log2 u8), height(log2 u8), mip count(u8);
        data blocks are prefixed with a UI32 big-endian length.
    old: UI24 length at 3 and the same four fields at offset 6; data blocks are
        prefixed with a UI24 big-endian length.
"""
from __future__ import annotations

import lzma
import struct
from collections.abc import Iterator
from itertools import islice

import imagecodecs
import numpy as np

from ..errors import AtfError

ATF_SIG = b"ATF"
_NEW_HEADER_LEN = 16
_OLD_HEADER_LEN = 10


def _parse_header(d: bytes) -> tuple[int, int, int, int, int]:
    """Return (format, width, height, mip count, data offset)."""
    if d[:3] != ATF_SIG:
        raise AtfError(f"not an ATF file (sig={d[:3]!r})")
    if len(d) < _OLD_HEADER_LEN:
        raise AtfError(f"truncated ATF header ({len(d)} bytes)")
    new = d[6] == 0xFF
    if new and len(d) < _NEW_HEADER_LEN:
        raise AtfError(f"truncated ATF header ({len(d)} bytes)")
    base = 12 if new else 6
    fmt = d[base] & 0x7F
    width = 1 << d[base + 1]
    height = 1 << d[base + 2]
    mips = d[base + 3]
    return fmt, width, height, mips, base + 4


FORMAT_NAMES = {0: "RGB", 1: "RGBA", 2: "DXT1 (compressed)", 3: "DXT1 (raw)",
                4: "DXT5 (compressed)", 5: "DXT5 (raw)"}


def info(raw: bytes) -> dict:
    """Header facts of an ATF file: format, size, mip count, cube map."""
    fmt, width, height, mips, _ = _parse_header(raw)
    base = 12 if _is_new_header(raw) else 6
    return {"format": FORMAT_NAMES.get(fmt, f"unknown ({fmt})"), "width": width,
            "height": height, "mipmaps": mips, "cubemap": bool(raw[base] & 0x80)}


def _is_new_header(d: bytes) -> bool:
    return d[6] == 0xFF


def _blocks(d: bytes, off: int, prefix: int = 4) -> Iterator[bytes]:
    """Yield each big-endian length-prefixed block payload (UI32, or UI24 if prefix=3)."""
    while off + prefix <= len(d):
        blen = int.from_bytes(d[off:off + prefix], "big")
        if blen == 0 or off + prefix + blen > len(d):
            break
        yield d[off + prefix:off + prefix + blen]
        off += prefix + blen


def _first_blocks(d: bytes, off: int, count: int, prefix: int = 4) -> list[bytes]:
    """The first `count` blocks only: later mips/platform blocks aren't decoded,
    so don't copy them out of the file."""
    return list(islice(_blocks(d, off, prefix), count))


def _lzma_raw(block: bytes, max_out: int) -> bytes:
    """Decode an ATF raw-LZMA block: 1 prop byte + 4-byte dict size + stream."""
    if len(block) < 5:
        raise AtfError(f"LZMA block too short ({len(block)} bytes)")
    props = block[0]
    if props >= 9 * 5 * 5:
        raise AtfError(f"invalid LZMA properties byte 0x{props:02x}")
    dict_size = struct.unpack_from("<I", block, 1)[0]
    filt = [{"id": lzma.FILTER_LZMA1, "dict_size": dict_size,
             "lc": (props % 45) % 9, "lp": (props % 45) // 9, "pb": props // 45}]
    try:
        dec = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filt)
        return dec.decompress(block[5:], max_out)
    except (lzma.LZMAError, ValueError) as exc:
        raise AtfError(f"corrupt LZMA block: {exc}") from exc


def _jxr_decode(block: bytes) -> np.ndarray:
    try:
        return imagecodecs.jpegxr_decode(block)
    except Exception as exc:  # imagecodecs raises its own JpegxrError hierarchy
        raise AtfError(f"corrupt JPEG-XR block: {exc}") from exc


def _block_grid(width: int, height: int) -> tuple[int, int]:
    """Number of 4x4 blocks across/down; sub-4 mip sizes still occupy one block."""
    return max(1, (width + 3) // 4), max(1, (height + 3) // 4)


def _blocks_to_image(px: np.ndarray, width: int, height: int) -> np.ndarray:
    """(bh, bw, 16[, C]) per-block texels (row-major in block) -> (H, W[, C]) image."""
    bh, bw = px.shape[:2]
    tail = px.shape[3:]
    img = px.reshape((bh, bw, 4, 4) + tail).swapaxes(1, 2)
    return img.reshape((bh * 4, bw * 4) + tail)[:height, :width]


def _check_endpoints(ep: np.ndarray, bw: int, bh: int, what: str) -> None:
    if ep.shape[0] < 2 * bh or ep.shape[1] < bw:
        raise AtfError(f"{what} endpoint image {ep.shape[1]}x{ep.shape[0]} too small "
                       f"for {bw}x{bh} blocks (need {bw}x{2 * bh})")


def _decode_dxt1(endpoints: np.ndarray, index_bytes: bytes,
                 width: int, height: int) -> np.ndarray:
    """Rebuild an RGB image from DXT1 endpoint planes + colour indices.

    endpoints : (2*bh, bw, 3) uint8 — stacked colour0 / colour1 planes.
    index_bytes: bw*bh*4 bytes — 4 bytes per block, one per pixel row, 2 bits/pixel.
    """
    bw, bh = _block_grid(width, height)
    _check_endpoints(endpoints, bw, bh, "colour")
    if len(index_bytes) < bw * bh * 4:
        raise AtfError(f"colour index stream too short ({len(index_bytes)} bytes, "
                       f"need {bw * bh * 4})")
    c0 = endpoints[:bh, :bw].astype(np.int32)       # (bh, bw, 3)
    c1 = endpoints[bh:2 * bh, :bw].astype(np.int32)
    # palette per block: [c0, c1, (2c0+c1)/3, (c0+2c1)/3]
    pal = np.stack([c0, c1, (2 * c0 + c1) // 3, (c0 + 2 * c1) // 3], axis=2)  # (bh,bw,4,3)

    idx = np.frombuffer(index_bytes, np.uint8, count=bw * bh * 4).reshape(bh, bw, 4)
    sel = (idx[..., None] >> np.array([0, 2, 4, 6], np.uint8)) & 3   # (bh,bw,4rows,4cols)
    sel = sel.reshape(bh, bw, 16)                                    # row-major in block

    px = np.take_along_axis(pal, sel[..., None], axis=2)   # (bh, bw, 16, 3)
    return _blocks_to_image(px, width, height).astype(np.uint8)


def _color_endpoints(jxr_block: bytes) -> np.ndarray:
    ep = _jxr_decode(jxr_block)
    if ep.ndim == 2:
        ep = np.repeat(ep[..., None], 3, axis=2)
    return ep[..., :3]


def _strip_index(raw_bytes: bytes, n: int) -> bytes:
    """Return the n-byte LZMA index stream.

    Some streams decompress to a few extra bytes; across the game's textures
    those are always trailing zero padding, never a leading flag byte, so the
    payload always starts at byte 0.
    """
    return raw_bytes[:n]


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


def _decode_alpha(alpha_ep: np.ndarray, index_bytes: bytes,
                  width: int, height: int) -> np.ndarray:
    """BC4-style alpha: 2 endpoints/block + 3-bit indices (6 bytes/block)."""
    bw, bh = _block_grid(width, height)
    if alpha_ep.ndim == 3:
        alpha_ep = alpha_ep[..., 0]
    _check_endpoints(alpha_ep, bw, bh, "alpha")
    if len(index_bytes) < bw * bh * 6:
        raise AtfError(f"alpha index stream too short ({len(index_bytes)} bytes, "
                       f"need {bw * bh * 6})")
    a0 = alpha_ep[:bh, :bw].astype(np.int32)          # (bh, bw)
    a1 = alpha_ep[bh:2 * bh, :bw].astype(np.int32)

    raw = np.frombuffer(index_bytes, np.uint8, count=bw * bh * 6).reshape(bh, bw, 6)
    sel = _alpha_selectors(raw)                        # (bh, bw, 16)
    px = np.take_along_axis(_alpha_palette(a0, a1), sel, axis=2)   # (bh, bw, 16)
    return _blocks_to_image(px, width, height).astype(np.uint8)


def _rgb565_planes(c: np.ndarray) -> np.ndarray:
    """uint16 RGB565 array -> (..., 3) int32 RGB888 (x*255//max expansion)."""
    c = c.astype(np.int32)
    return np.stack([((c >> 11) & 31) * 255 // 31,
                     ((c >> 5) & 63) * 255 // 63,
                     (c & 31) * 255 // 31], axis=-1)


def _bc1_colors(blk: np.ndarray, punchthrough: bool) -> np.ndarray:
    """(N, 8) uint8 BC1 colour blocks -> (N, 16, 4) int32 RGBA texels.

    With `punchthrough` (plain DXT1) blocks whose colour0 <= colour1 use the
    3-colour + transparent-black palette; BC2/BC3 colour blocks never do.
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
    sel = ((bits[:, None] >> np.arange(0, 32, 2, dtype=np.uint32)) & 3).astype(np.int64)
    return np.take_along_axis(pal, sel[..., None], axis=1)            # (N, 16, 4)


def _raw_blocks(data: bytes, width: int, height: int, block_size: int) -> np.ndarray:
    bw, bh = _block_grid(width, height)
    need = bw * bh * block_size
    if len(data) < need:
        raise AtfError(f"raw block data too short ({len(data)} bytes, need {need} "
                       f"for {width}x{height})")
    return np.frombuffer(data, np.uint8, count=need).reshape(bw * bh, block_size)


def _decode_dxt1_raw(data: bytes, width: int, height: int) -> np.ndarray:
    """Standard DXT1/BC1 decode (8 bytes per 4x4 block) -> RGBA."""
    bw, bh = _block_grid(width, height)
    px = _bc1_colors(_raw_blocks(data, width, height, 8), punchthrough=True)
    return _blocks_to_image(px.reshape(bh, bw, 16, 4), width, height).astype(np.uint8)


def _decode_dxt5_raw(data: bytes, width: int, height: int) -> np.ndarray:
    """Standard (interleaved) DXT5/BC3 decode: 16 bytes per 4x4 block -> RGBA."""
    bw, bh = _block_grid(width, height)
    blk = _raw_blocks(data, width, height, 16)
    a0 = blk[:, 0].astype(np.int32)
    a1 = blk[:, 1].astype(np.int32)
    alpha = np.take_along_axis(_alpha_palette(a0, a1), _alpha_selectors(blk[:, 2:8]), axis=1)
    px = _bc1_colors(blk[:, 8:16], punchthrough=False)
    px[..., 3] = alpha
    return _blocks_to_image(px.reshape(bh, bw, 16, 4), width, height).astype(np.uint8)


def decode(raw: bytes) -> np.ndarray:
    """Decode ATF bytes into an (H, W, 4) RGBA uint8 array (mip 0).

    format 0/1 = raw RGB/RGBA (JPEG-XR per mip).
    format 2 = DXT1 (2 blocks: colour indices + endpoints).
    format 3 = raw DXT1 (first block is plain BC1 data).
    format 4 = DXT5 (4 blocks: alpha/colour indices + endpoints).
    format 5 = raw DXT5 (first block is plain BC3 data).

    Raises AtfError for non-ATF, unsupported or malformed input.
    """
    fmt, width, height, mips, off = _parse_header(raw)
    prefix = 4 if _is_new_header(raw) else 3

    if fmt in (3, 5):
        first = _first_blocks(raw, off, 1, prefix)
        if not first:
            raise AtfError(f"format {fmt} has no data block")
        if fmt == 3:
            return _decode_dxt1_raw(first[0], width, height)
        return _decode_dxt5_raw(first[0], width, height)

    blocks = _first_blocks(raw, off, 4, prefix)
    bw, bh = _block_grid(width, height)
    n = bw * bh

    if fmt in (0, 1):
        # raw RGB(888) / RGBA(8888): each block is one mip stored as JPEG-XR
        if not blocks:
            raise AtfError("format 0/1 has no image block")
        img = _jxr_decode(blocks[0])
        if img.ndim == 2:
            img = np.repeat(img[..., None], 3, axis=2)
        if fmt == 1 and img.shape[2] >= 4:
            return np.dstack([img[..., :3], img[..., 3]])
        rgb = img[..., :3]
        alpha = np.full(rgb.shape[:2], 255, np.uint8)
        return np.dstack([rgb, alpha])

    if fmt == 2:
        if len(blocks) < 2:
            raise AtfError(f"expected 2 blocks, got {len(blocks)}")
        rgb = _decode_dxt1(_color_endpoints(blocks[1]),
                           _strip_index(_lzma_raw(blocks[0], n * 4 + 16), n * 4),
                           width, height)
        alpha = np.full((height, width), 255, np.uint8)
    elif fmt == 4:
        if len(blocks) < 4:
            raise AtfError(f"expected 4 blocks for DXT5, got {len(blocks)}")
        rgb = _decode_dxt1(_color_endpoints(blocks[3]),
                           _strip_index(_lzma_raw(blocks[2], n * 4 + 16), n * 4),
                           width, height)
        alpha = _decode_alpha(_jxr_decode(blocks[1]),
                              _strip_index(_lzma_raw(blocks[0], n * 6 + 16), n * 6),
                              width, height)
    else:
        raise AtfError(f"unsupported ATF format {fmt} (supported: 0-5)")

    return np.dstack([rgb, alpha])


def is_atf(raw: bytes) -> bool:
    return raw[:3] == ATF_SIG


def decode_file(path) -> np.ndarray:
    """Read and decode an .atf file from disk (see :func:`decode`)."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as exc:
        raise AtfError(f"cannot read {path}: {exc.strerror or exc}") from exc
    try:
        return decode(raw)
    except AtfError as exc:
        raise AtfError(f"{path}: {exc}") from exc


def to_image(raw: bytes):
    """Decode ATF bytes into a Pillow RGBA image."""
    from PIL import Image
    return Image.fromarray(decode(raw), "RGBA")


def atf_to_png(in_path, out_path) -> tuple[int, int]:
    """Decode an ATF file and write it as a PNG. Returns ``(width, height)``."""
    from PIL import Image
    rgba = decode_file(in_path)
    Image.fromarray(rgba, "RGBA").save(out_path)
    return rgba.shape[1], rgba.shape[0]
