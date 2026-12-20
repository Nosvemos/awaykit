"""ATF decoder tests: header parsing, DXT1 reconstruction, full round-trip."""
import numpy as np
import pytest

from awd2gltf.atf.decoder import (
    _decode_alpha,
    _decode_dxt1,
    _decode_dxt5_raw,
    _lzma_raw,
    _parse_header,
    decode,
)
from awd2gltf.errors import AtfError
from tests import builders as synth


def test_parse_header_new_format():
    # new header: data[6]==0xFF -> fields at offset 12
    d = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 1, 0, 0]) + bytes([2, 9, 9, 10])
    fmt, w, h, mips, off = _parse_header(d)
    assert (fmt, w, h, mips, off) == (2, 512, 512, 10, 16)


def test_parse_header_old_format():
    d = b"ATF" + bytes([2, 8, 8, 1])  # old: fields at offset 6 -> here offset 3..
    # craft so data[6] != 0xFF -> base 6
    d = b"ATF" + bytes([0, 0, 0, 2, 7, 7, 1])
    fmt, w, h, mips, off = _parse_header(d)
    assert (fmt, w, h, mips, off) == (2, 128, 128, 1, 10)


def test_parse_header_bad_signature():
    with pytest.raises(AtfError):
        _parse_header(b"XYZ" + b"\x00" * 16)


def test_decode_dxt1_palette():
    # one 4x4 block; c0 / c1 plus the two interpolated palette entries
    c0, c1 = (40, 40, 40), (160, 160, 160)
    endpoints = np.array([[c0], [c1]], dtype=np.uint8)  # (2, 1, 3)
    # each row's byte selects pixels 0,1,2,3 -> palette idx 0,1,2,3
    row = 0b11_10_01_00  # 0xE4
    index_bytes = bytes([row, row, row, row])
    rgb = _decode_dxt1(endpoints, index_bytes, 4, 4)
    assert rgb.shape == (4, 4, 3)
    assert tuple(rgb[0, 0]) == c0
    assert tuple(rgb[0, 1]) == c1
    assert tuple(rgb[0, 2]) == (80, 80, 80)    # (2*c0+c1)/3
    assert tuple(rgb[0, 3]) == (120, 120, 120)  # (c0+2*c1)/3


def test_decode_dxt5_raw_block():
    # one 4x4 block: alpha all 255 (a0=255,a1=0,idx 0), colour all red (c0=red565,idx 0)
    blk = bytes([255, 0, 0, 0, 0, 0, 0, 0,  0x00, 0xF8, 0, 0, 0, 0, 0, 0])
    rgba = _decode_dxt5_raw(blk, 4, 4)
    assert rgba.shape == (4, 4, 4)
    assert tuple(rgba[0, 0]) == (255, 0, 0, 255)
    assert (rgba[..., 3] == 255).all()


def test_decode_rejects_unsupported_format():
    # format 3 is not handled (only 0/1/2/4)
    d = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 1, 0, 0]) + bytes([3, 3, 3, 1])
    with pytest.raises(AtfError):
        decode(d)


def test_decode_raw_rgb_format0():
    pytest.importorskip("imagecodecs")
    import struct

    import imagecodecs
    rgb = np.zeros((8, 8, 3), np.uint8)
    rgb[..., 0] = 200  # solid red-ish
    blk = imagecodecs.jpegxr_encode(rgb)
    header = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 1, 0, 0]) + bytes([0, 3, 3, 1])
    atf = header + struct.pack(">I", len(blk)) + blk
    rgba = decode(atf)
    assert rgba.shape == (8, 8, 4)
    assert (rgba[..., 3] == 255).all()           # format 0 -> opaque
    assert np.allclose(rgba[..., 0], 200, atol=12)


RED565, BLUE565, WHITE565, BLACK565 = 0xF800, 0x001F, 0xFFFF, 0x0000


def test_decode_raw_dxt5_new_header_uses_ui32_length():
    """Format 5 with the new header has a UI32 block length. It used to be read as
    UI24 (256 instead of 65536 bytes) -> IndexError on every such fx texture."""
    w, h = 8, 4                                     # two blocks side by side
    left = synth.dxt5_block(255, 0, [0] * 16, RED565, BLACK565, [0] * 16)
    right = synth.dxt5_block(255, 0, [1] * 16, BLUE565, BLACK565, [0] * 16)
    rgba = decode(synth.atf_raw_file(5, w, h, left + right))
    assert rgba.shape == (4, 8, 4)
    assert (rgba[:, :4] == (255, 0, 0, 255)).all()
    assert (rgba[:, 4:] == (0, 0, 255, 0)).all()    # alpha selector 1 -> a1 = 0


def test_decode_raw_dxt5_old_header_uses_ui24_length():
    blk = synth.dxt5_block(255, 0, [0] * 16, RED565, BLACK565, [0] * 16)
    rgba = decode(synth.atf_raw_file(5, 4, 4, blk, new_header=False))
    assert (rgba == (255, 0, 0, 255)).all()


def test_decode_raw_dxt5_block_layout_and_interpolation():
    # 4x8: two blocks stacked vertically; selectors vary per texel
    alpha_sel = list(range(8)) * 2
    color_sel = [0, 1, 2, 3] * 4
    top = synth.dxt5_block(70, 0, alpha_sel, WHITE565, BLACK565, color_sel)
    bottom = synth.dxt5_block(0, 100, alpha_sel, WHITE565, BLACK565, color_sel)
    rgba = _decode_dxt5_raw(top + bottom, 4, 8)
    assert rgba.shape == (8, 4, 4)
    # a0 > a1 -> 8-step table; a0 <= a1 -> 6-step table + 0/255
    assert list(rgba[0, :, 3]) == [70, 0, 60, 50]
    assert list(rgba[1, :, 3]) == [40, 30, 20, 10]
    assert list(rgba[4, :, 3]) == [0, 100, 20, 40]
    assert list(rgba[5, :, 3]) == [60, 80, 0, 255]
    # colour: c0, c1, (2c0+c1)/3, (c0+2c1)/3 (BC3 never uses the 3-colour mode)
    assert [tuple(rgba[0, x, :3]) for x in range(4)] == \
        [(255, 255, 255), (0, 0, 0), (170, 170, 170), (85, 85, 85)]


def test_decode_raw_dxt1_format3():
    """Format 3 (raw DXT1) used to be rejected as unsupported (fx/ring008.atf)."""
    four = synth.dxt1_block(WHITE565, BLACK565, [0, 1, 2, 3] * 4)          # c0 > c1
    three = synth.dxt1_block(BLACK565, WHITE565, [0, 1, 2, 3] * 4)         # c0 <= c1
    rgba = decode(synth.atf_raw_file(3, 8, 4, four + three))
    assert rgba.shape == (4, 8, 4)
    assert [tuple(rgba[0, x]) for x in range(4)] == \
        [(255, 255, 255, 255), (0, 0, 0, 255), (170, 170, 170, 255), (85, 85, 85, 255)]
    # 3-colour mode: index 2 = midpoint, index 3 = transparent black
    assert [tuple(rgba[0, x]) for x in range(4, 8)] == \
        [(0, 0, 0, 255), (255, 255, 255, 255), (127, 127, 127, 255), (0, 0, 0, 0)]


def test_decode_raw_dxt_below_block_size():
    """Mips smaller than 4x4 still occupy one block and are cropped."""
    blk = synth.dxt1_block(RED565, BLACK565, [0] * 16)
    rgba = decode(synth.atf_raw_file(3, 2, 2, blk))
    assert rgba.shape == (2, 2, 4)
    assert (rgba == (255, 0, 0, 255)).all()


def test_decode_raw_truncated_payload():
    blk = synth.dxt5_block(255, 0, [0] * 16, RED565, BLACK565, [0] * 16)
    with pytest.raises(AtfError, match="too short"):
        decode(synth.atf_raw_file(5, 8, 8, blk))      # needs 4 blocks, has 1


def test_decode_raw_missing_block():
    header_only = synth.atf_raw_file(5, 4, 4, b"")[:16]
    with pytest.raises(AtfError, match="no data block"):
        decode(header_only)


@pytest.mark.parametrize("data", [b"ATF", b"ATF\x00\x00\x00\xff\x02\x00"])
def test_truncated_header(data):
    with pytest.raises(AtfError, match="truncated"):
        decode(data)


def test_lzma_block_errors():
    with pytest.raises(AtfError, match="too short"):
        _lzma_raw(b"\x5d\x00", 16)
    with pytest.raises(AtfError, match="properties"):
        _lzma_raw(bytes([225]) + b"\x00" * 10, 16)
    with pytest.raises(AtfError, match="corrupt LZMA"):
        _lzma_raw(bytes([0x5D]) + (1 << 16).to_bytes(4, "little") + b"\xff" * 32, 64)


def test_decode_dxt1_short_index_stream():
    endpoints = np.zeros((2, 1, 3), np.uint8)
    with pytest.raises(AtfError, match="index stream too short"):
        _decode_dxt1(endpoints, b"\x00\x00", 4, 4)


def test_decode_dxt1_small_endpoint_image():
    with pytest.raises(AtfError, match="endpoint image"):
        _decode_dxt1(np.zeros((1, 1, 3), np.uint8), bytes(4), 4, 4)


def test_decode_dxt1_multi_block_layout():
    # 8x4 image: 2 blocks; distinct colour0 per block, all selectors 0
    endpoints = np.array([[[10, 20, 30], [200, 100, 0]],
                          [[0, 0, 0], [0, 0, 0]]], np.uint8)        # (2*bh, bw, 3)
    rgb = _decode_dxt1(endpoints, bytes(8), 8, 4)
    assert (rgb[:, :4] == (10, 20, 30)).all()
    assert (rgb[:, 4:] == (200, 100, 0)).all()


def test_decode_alpha_both_tables():
    # block 0: a0 > a1 (8-step), block 1: a0 <= a1 (6-step + 0/255)
    alpha_ep = np.array([[70, 0], [0, 100]], np.uint8)              # (2*bh, bw)
    sel = list(range(8)) * 2
    bits = sum(s << (3 * i) for i, s in enumerate(sel)).to_bytes(6, "little")
    a = _decode_alpha(alpha_ep, bits + bits, 8, 4)
    assert a.shape == (4, 8)
    assert list(a[0, :4]) == [70, 0, 60, 50] and list(a[1, :4]) == [40, 30, 20, 10]
    assert list(a[0, 4:]) == [0, 100, 20, 40] and list(a[1, 4:]) == [60, 80, 0, 255]


def test_decode_corrupt_jpegxr_block():
    pytest.importorskip("imagecodecs")
    import struct
    junk = b"\x00" * 32
    header = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 1, 0, 0]) + bytes([0, 3, 3, 1])
    with pytest.raises(AtfError, match="JPEG-XR"):
        decode(header + struct.pack(">I", len(junk)) + junk)


def test_decode_format2_missing_blocks():
    import struct
    header = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 1, 0, 0]) + bytes([2, 2, 2, 1])
    blk = synth.lzma_raw_block(bytes(4))
    with pytest.raises(AtfError, match="expected 2 blocks"):
        decode(header + struct.pack(">I", len(blk)) + blk)


def test_atf_to_png_roundtrip(tmp_path):
    from PIL import Image

    from awd2gltf.atf import atf_to_png
    blk = synth.dxt1_block(RED565, BLACK565, [0] * 16)
    src = tmp_path / "t.atf"
    src.write_bytes(synth.atf_raw_file(3, 4, 4, blk))
    out = tmp_path / "t.png"
    assert atf_to_png(str(src), str(out)) == (4, 4)
    with Image.open(out) as img:
        assert img.mode == "RGBA" and img.getpixel((0, 0)) == (255, 0, 0, 255)


def test_full_roundtrip():
    pytest.importorskip("imagecodecs")
    w = h = 8
    bw, bh = w // 4, h // 4         # 2x2 blocks
    # endpoints: top plane = color0, bottom plane = color1
    c0 = np.array([200, 100, 50], np.uint8)
    endpoints = np.zeros((2 * bh, bw, 3), np.uint8)
    endpoints[:bh] = c0
    endpoints[bh:] = (20, 220, 120)
    index_bytes = bytes(bw * bh * 4)        # all zero -> every pixel = color0
    atf = synth.atf_file(w, h, endpoints, index_bytes)

    rgba = decode(atf)
    assert rgba.shape == (h, w, 4)
    assert (rgba[..., 3] == 255).all()       # opaque alpha
    # all-zero indices -> color0 everywhere (JXR is near-lossless here)
    assert np.allclose(rgba[..., :3], c0, atol=12)


def test_strip_index_keeps_leading_byte_and_drops_trailing_padding():
    from awd2gltf.atf.decoder import _strip_index
    assert _strip_index(b"\x55\x01\x02\x03\x00\x00", 4) == b"\x55\x01\x02\x03"
    assert _strip_index(b"\x55\x01", 4) == b"\x55\x01"


def test_full_roundtrip_with_trailing_index_padding():
    """Extra LZMA output bytes are trailing zero padding, not a leading flag."""
    pytest.importorskip("imagecodecs")
    w = h = 8
    bw, bh = w // 4, h // 4
    endpoints = np.zeros((2 * bh, bw, 3), np.uint8)
    endpoints[:bh] = (200, 100, 50)        # colour0
    endpoints[bh:] = (20, 220, 120)        # colour1
    # block 0 row 0 selects colour1 (0b01010101); everything else colour0.
    index_bytes = bytes([0x55]) + bytes(bw * bh * 4 - 1)
    rgba = decode(synth.atf_file(w, h, endpoints, index_bytes, trailing_padding=2))
    assert np.allclose(rgba[0, :4, :3], (20, 220, 120), atol=12)
    assert np.allclose(rgba[1, :4, :3], (200, 100, 50), atol=12)
    assert np.allclose(rgba[0, 4:, :3], (200, 100, 50), atol=12)
