"""ATF decoder tests: header parsing, DXT1 reconstruction, full round-trip."""
import numpy as np
import pytest

from awd2gltf import atf as atf_api
from awd2gltf.atf import blocks, decoder
from awd2gltf.atf.decoder import (
    _decode_dxt5_raw,
    _lzma_raw,
    decode,
    read_header,
)
from awd2gltf.errors import AtfError
from tests import builders as synth

RED565, BLUE565, WHITE565, BLACK565 = 0xF800, 0x001F, 0xFFFF, 0x0000
ROWS = bytes([0b00000000, 0b01010101, 0b10101010, 0b11111111])     # a row for each choice


def _packed_dxt1(ends, choices: bytes, width: int = 4, height: int = 4, fmt: int = 2) -> bytes:
    """A packed DXT1 file of one level: the 5-6-5 colours of its blocks, the
    first ones above the second ones, and four bytes of choices a block."""
    dxt = [synth.lzma_raw_block(choices), synth.jxr_packed(np.asarray(ends), 565)]
    return synth.atf_blocks_file(fmt, width, height, [dxt + [b""] * 6])


def test_parse_header_new_format():
    # new header: data[6]==0xFF -> fields at offset 12
    d = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 1, 0, 0]) + bytes([2, 9, 9, 10])
    head = read_header(d)
    assert (head.format, head.width, head.height, head.mips, head.offset) == \
        (2, 512, 512, 10, 16)
    assert (head.version, head.prefix, head.cube, head.faces) == (2, 4, False, 1)


def test_parse_header_old_format():
    d = b"ATF" + bytes([2, 8, 8, 1])  # old: fields at offset 6 -> here offset 3..
    # craft so data[6] != 0xFF -> base 6
    d = b"ATF" + bytes([0, 0, 0, 2, 7, 7, 1])
    head = read_header(d)
    assert (head.format, head.width, head.height, head.mips, head.offset) == \
        (2, 128, 128, 1, 10)
    assert (head.version, head.prefix) == (0, 3)


def test_parse_header_bad_signature():
    with pytest.raises(AtfError):
        read_header(b"XYZ" + b"\x00" * 16)


def test_decode_dxt5_raw_block():
    # one 4x4 block: alpha all 255 (a0=255,a1=0,idx 0), colour all red (c0=red565,idx 0)
    blk = bytes([255, 0, 0, 0, 0, 0, 0, 0,  0x00, 0xF8, 0, 0, 0, 0, 0, 0])
    rgba = _decode_dxt5_raw(blk, 4, 4)
    assert rgba.shape == (4, 4, 4)
    assert tuple(rgba[0, 0]) == (255, 0, 0, 255)
    assert (rgba[..., 3] == 255).all()


def test_decode_rejects_unsupported_format():
    d = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 1, 0, 0]) + bytes([6, 3, 3, 1])
    with pytest.raises(AtfError, match="unsupported ATF format 6"):
        decode(d)


def test_decode_rejects_a_file_without_data():
    d = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 1, 0, 0]) + bytes([3, 3, 3, 1])
    with pytest.raises(AtfError, match="no image data"):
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
    with pytest.raises(AtfError, match="no image data"):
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
    with pytest.raises(AtfError, match="colour index stream too short"):
        decode(synth.atf_file(4, 4, endpoints, b"\x00\x00"))


def test_decode_dxt1_multi_block_layout():
    # 8x4 image: 2 blocks; distinct colour0 per block, all selectors 0
    endpoints = np.array([[[10, 20, 30], [25, 50, 0]],
                          [[0, 0, 0], [0, 0, 0]]])                  # (2*bh, bw, 3), 5-6-5 bits
    rgba = decode(_packed_dxt1(endpoints, bytes(8), 8, 4))
    assert (rgba[:, :4] == (82, 80, 246, 255)).all()                # 10/31, 20/63, 30/31 of 255
    assert (rgba[:, 4:] == (205, 202, 0, 255)).all()


def test_decode_alpha_both_tables():
    # block 0: a0 > a1 (8-step), block 1: a0 <= a1 (6-step + 0/255)
    sel = list(range(8)) * 2
    data = (synth.dxt5_block(70, 0, sel, WHITE565, BLACK565, [0] * 16)
            + synth.dxt5_block(0, 100, sel, WHITE565, BLACK565, [0] * 16))
    a = _decode_dxt5_raw(data, 8, 4)[..., 3]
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
    with pytest.raises(AtfError, match="incomplete"):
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


# --- the other codecs: ETC1, ETC2, PVRTC -------------------------------------

# Blocks of every kind with what they decode to, checked against a reference
# decoder (texture2ddecoder) when the decoders were written.
ETC_SAMPLES = {
    "individual": ("e8cad43d564803ad", "ffddeef3d1e2ffddeee9c7d8f3d1e2ffddeeddbbccf3d1e2fffffb"
                                       "597b15597b15597b15000000fffffbb7d973b7d973"),
    "differential": ("d9d0a317a4e2dd36", "e0d8a7e6deade6deade6deadd6ce9dd6ce9de0d8a7dcd4a3ffffff"
                                         "cfbea597866dffffffffeed5cfbea5ffffff97866d"),
    "t": ("0c88b58a9cfb3b56", "bb5588a43e71d26c9fa43e71a43e71bb5588d26c9fd26c9fd26c9fa43e71"
                              "bb5588448888bb5588bb5588a43e71bb5588"),
    "h": ("930c23ca1b6a47d4", "25698b1f6385417496477a9c477a9c477a9c41749625698b1f6385417496"
                              "1f63851f6385477a9c1f6385477a9c25698b"),
    "planar": ("2e64f3035801c33d", "5d6459476143315e2d1a5b165451813e4e6a274b5411483e4b3ea8343b"
                                   "921e387c083565412bd02b28b91525a300228d"),
}


def _bytes(text: str) -> np.ndarray:
    return np.frombuffer(bytes.fromhex(text), np.uint8)


@pytest.mark.parametrize("mode", ETC_SAMPLES)
def test_etc2_block_modes(mode):
    block, texels = ETC_SAMPLES[mode]
    out = blocks.decode_etc(_bytes(block).reshape(1, 8), etc2=True)
    assert np.array_equal(out, _bytes(texels).reshape(1, 16, 3))


@pytest.mark.parametrize("mode", ["individual", "differential"])
def test_etc1_is_the_part_of_etc2_without_the_new_modes(mode):
    block, texels = ETC_SAMPLES[mode]
    out = blocks.decode_etc(_bytes(block).reshape(1, 8))
    assert np.array_equal(out, _bytes(texels).reshape(1, 16, 3))


def test_etc2_alpha_block():
    out = blocks.decode_eac(_bytes("462e7e2a2e784a2e").reshape(1, 8))
    assert np.array_equal(out[0], _bytes("34503450563e543e4c503e5036544c54"))


PVRTC_SAMPLE = ("7bca9f6a3f81e126dac3733cfa895ea3d82de818a41a4e332c9b5f91d7be3059"
                "5696c537bdbfbbb02545b76135581a4f4861b8ae9cb06d7dd552b0f553e4fe18")


def test_pvrtc_matches_the_reference_decoder():
    import hashlib
    rgba = blocks.decode_pvrtc(bytes.fromhex(PVRTC_SAMPLE), 16, 8)
    assert rgba.shape == (8, 16, 4)
    assert tuple(rgba[0, 0]) == (132, 202, 181, 148)
    assert tuple(rgba[7, 15]) == (139, 217, 223, 115)
    assert tuple(rgba[3, 9]) == (129, 114, 188, 197)
    assert hashlib.sha1(rgba.tobytes()).hexdigest() == "48cbbcbf0c48f4971f5e7f56dcc2c2c9a8455ad1"


def test_pvrtc_rejects_sizes_it_cannot_have():
    with pytest.raises(AtfError, match="power-of-two"):
        blocks.decode_pvrtc(bytes(64), 4, 4)
    with pytest.raises(AtfError, match="too short"):
        blocks.decode_pvrtc(bytes(8), 8, 8)


RED, GREY = (255, 0, 0), (136, 136, 136)


def test_raw_etc1_is_used_when_there_is_no_dxt():
    """Format 3 keeps DXT1, PVRTC and ETC1 side by side; a file made for one
    kind of device leaves the others empty."""
    block = synth.etc1_block(RED)
    rgba = decode(synth.atf_blocks_file(3, 8, 4, [[b"", b"", block * 2]]))
    assert rgba.shape == (4, 8, 4)
    assert (rgba == (255, 2, 2, 255)).all()          # the first brightness step is +2


def test_raw_etc1_keeps_its_alpha_as_a_second_picture():
    data = synth.etc1_block(RED) + synth.etc1_block(GREY)
    rgba = decode(synth.atf_blocks_file(5, 4, 4, [[b"", b"", data]]))
    assert (rgba == (255, 2, 2, 138)).all()


def test_raw_etc1_too_short():
    with pytest.raises(AtfError, match="ETC data too short"):
        decode(synth.atf_blocks_file(3, 8, 8, [[b"", b"", synth.etc1_block(RED)]]))


def test_raw_etc2_in_a_version_3_file():
    colour = synth.etc1_block(RED)
    rgba = decode(synth.atf_blocks_file(3, 4, 4, [[b"", b"", b"", colour]], version=3))
    assert (rgba == (255, 2, 2, 255)).all()
    # with alpha every colour block has an alpha block in front of it
    alpha = bytes.fromhex("462e7e2a2e784a2e")
    rgba = decode(synth.atf_blocks_file(5, 4, 4, [[b"", b"", b"", alpha + colour]], version=3))
    assert (rgba[..., :3] == (255, 2, 2)).all()
    assert list(rgba[0, :, 3]) == [0x34, 0x50, 0x34, 0x50]


def test_raw_pvrtc():
    block = synth.pvrtc_block((31, 0, 0))
    rgba = decode(synth.atf_blocks_file(3, 8, 8, [[b"", block * 4, b""]]))
    assert rgba.shape == (8, 8, 4)
    assert (rgba == (255, 0, 0, 255)).all()


def test_pvrtc_below_its_smallest_size():
    """PVRTC is never smaller than 8x8: a smaller picture is stored at 8x8."""
    block = synth.pvrtc_block((0, 31, 0))
    rgba = decode(synth.atf_blocks_file(3, 4, 4, [[b"", block * 4, b""]]))
    assert rgba.shape == (4, 4, 4)
    assert (rgba == (0, 255, 0, 255)).all()


@pytest.mark.parametrize("size", [(4, 4), (2, 2), (1, 1), (4, 16)])
def test_small_pvrtc_is_the_corner_of_its_picture(size):
    """A level under 8 pixels is the top left of the 8x8 picture, not a smaller copy of it."""
    width, height = size
    wide, high = max(8, width), max(8, height)
    data = _opaque(np.random.default_rng(23).integers(0, 256, (wide * high // 16, 8),
                                                      dtype=np.uint8))
    data[:, 4] &= 0xFE          # no punched holes: every pixel a blend of two colours
    whole = blocks.decode_pvrtc(data.tobytes(), wide, high)
    if width * height > 1:      # every other pixel would be another picture
        assert not np.array_equal(whole[:height, :width],
                                  whole[::high // height, ::wide // width])
    rgba = decode(synth.atf_blocks_file(3, width, height, [[b"", data.tobytes(), b""]]))
    assert np.array_equal(rgba, whole[:height, :width])


# --- block colours as 16-bit JPEG-XR pictures --------------------------------

@pytest.mark.parametrize("bits", [555, 565])
@pytest.mark.parametrize("width", [1, 2, 3, 4])
def test_packed_colour_pictures_of_any_width(bits, width):
    """A 16-bit picture an odd number of pixels wide: the JPEG-XR library alone
    returns whatever was in memory for every row but its first."""
    limit = (32, 64 if bits == 565 else 32, 32)
    picture = np.random.default_rng(width).integers(0, limit, (4, width, 3))
    block = synth.jxr_packed(picture, bits)
    assert (decoder._jxr_widened(block) is not None) == (width % 2 == 1)
    shifts = (3, 2 if bits == 565 else 3, 3)
    for _ in range(3):
        assert np.array_equal(decoder._jxr_decode(block, width, 4) >> shifts, picture)


def test_other_pictures_are_read_as_they_are():
    import imagecodecs
    picture = np.random.default_rng(3).integers(0, 256, (4, 1, 3), dtype=np.uint8)
    block = imagecodecs.jpegxr_encode(picture)
    assert decoder._jxr_widened(block) is None
    assert decoder._jxr_widened(b"not a picture") is None
    assert decoder._jxr_widened(b"II\xbc\x01" + bytes(3)) is None
    assert np.array_equal(decoder._jxr_decode(block, 1, 4), picture)


def test_a_picture_cut_from_a_larger_one_is_left_alone():
    block = bytearray(synth.jxr_packed(np.zeros((2, 1, 3), int), 555))
    start = decoder._jxr_tags(bytes(block))[0xBCC0][0]
    block[start + 10] |= 0x20
    assert decoder._jxr_widened(bytes(block)) is None


def test_packed_dxt_colours_reach_full_white():
    """DXT colours are a 5-6-5 picture: its brightest value is white, not 248."""
    rgba = decode(_packed_dxt1([[[31, 63, 31]], [[0, 0, 0]]], ROWS))
    assert rgba[:, 0].tolist() == [[255, 255, 255, 255], [0, 0, 0, 255],
                                   [170, 170, 170, 255], [85, 85, 85, 255]]


def test_packed_dxt1_block_with_three_colours():
    """A block whose first colour is not the larger one has three colours: the
    third is half way between the two. The fourth, transparent black in DXT1,
    is black: the format has no alpha."""
    rgba = decode(_packed_dxt1([[[0, 0, 0]], [[31, 63, 31]]], ROWS))
    assert rgba[:, 0].tolist() == [[0, 0, 0, 255], [255, 255, 255, 255],
                                   [127, 127, 127, 255], [0, 0, 0, 255]]
    # the same block stored plain reads the same, but for showing the fourth colour through
    plain = decode(synth.atf_raw_file(3, 4, 4, synth.dxt1_block(
        BLACK565, WHITE565, [0] * 4 + [1] * 4 + [2] * 4 + [3] * 4)))
    assert np.array_equal(plain[..., :3], rgba[..., :3])
    assert plain[:, 0, 3].tolist() == [255, 255, 255, 0]


def test_packed_dxt1_colours_are_compared_as_16_bit_values():
    """Red is the highest bits: a little of it outweighs all the green and blue."""
    red, cyan = [1, 0, 0], [0, 63, 31]
    four = decode(_packed_dxt1([[red], [cyan]], ROWS))             # 0x0800 > 0x07FF
    three = decode(_packed_dxt1([[cyan], [red]], ROWS))
    assert four[:, 0, :3].tolist() == [[8, 0, 0], [0, 255, 255], [5, 85, 85], [2, 170, 170]]
    assert three[:, 0, :3].tolist() == [[0, 255, 255], [8, 0, 0], [4, 127, 127], [0, 0, 0]]


def test_packed_dxt1_block_of_one_colour():
    """Two colours the same are not "larger": three choices give that colour."""
    rgba = decode(_packed_dxt1([[[9, 9, 9]], [[9, 9, 9]]], ROWS))
    assert rgba[:, 0, :3].tolist() == [[74, 36, 74]] * 3 + [[0, 0, 0]]
    assert (rgba[..., 3] == 255).all()


def test_lossy_packed_dxt1_has_three_colour_blocks_too():
    ends = [[[0, 0, 0]], [[31, 63, 31]]]
    assert np.array_equal(decode(_packed_dxt1(ends, ROWS, fmt=12)), decode(_packed_dxt1(ends, ROWS)))


@pytest.mark.parametrize("fmt", [4, 13])
def test_packed_dxt5_colours_always_have_four(fmt):
    """The colour half of a DXT5 block has four colours whatever their order."""
    import imagecodecs
    alpha = [synth.lzma_raw_block(bytes(6)),
             imagecodecs.jpegxr_encode(np.array([[200], [10]], np.uint8), level=1.0)]
    colour = [synth.lzma_raw_block(ROWS), synth.jxr_packed(np.array([[[0, 0, 0]], [[31, 63, 31]]]),
                                                           565)]
    rgba = decode(synth.atf_blocks_file(fmt, 4, 4, [alpha + colour + [b""] * 6]))
    assert rgba[:, 0].tolist() == [[0, 0, 0, 200], [255, 255, 255, 200],
                                   [85, 85, 85, 200], [170, 170, 170, 200]]


def test_smallest_levels_of_a_packed_file():
    """The colours of a level one block wide are a picture one pixel wide."""
    data = _legal_etc1(np.random.default_rng(29), 1)
    etc1 = [synth.lzma_raw_block(data[:, 3].tobytes()), synth.lzma_raw_block(data[:, 4:].tobytes()),
            synth.jxr_packed(_etc1_colour_picture(data, 1), 555)]
    raw = synth.atf_blocks_file(2, 4, 4, [[b""] * 5 + etc1])
    for _ in range(3):
        assert np.array_equal(decode(raw), decoder._decode_etc(data, 4, 4, False))


def _legal_etc1(rng, count: int) -> np.ndarray:
    """Random ETC1 blocks, without the ones whose second colour is out of range."""
    data = rng.integers(0, 256, (count, 8), dtype=np.uint8)
    rgb = data[:, :3].astype(int)
    second = (rgb >> 3) + (rgb & 7) - ((rgb & 4) << 1)
    data[((second < 0) | (second > 31)).any(axis=1), 3] &= 0xFD
    return data


def _etc1_colour_picture(data: np.ndarray, across: int) -> np.ndarray:
    """The picture of block colours ATF keeps: first colours above second ones."""
    rgb = data[:, :3].astype(int)
    differential = (data[:, 3:4] & 2) != 0
    delta = (rgb & 7) - ((rgb & 4) << 1)
    widen = lambda four: four << 1 | four >> 3                       # noqa: E731
    first = np.where(differential, rgb >> 3, widen(rgb >> 4))
    second = np.where(differential, (rgb >> 3) + delta, widen(rgb & 15))
    return np.concatenate([first.reshape(-1, across, 3), second.reshape(-1, across, 3)])


def test_split_etc1_goes_back_together():
    data = _legal_etc1(np.random.default_rng(3), 12)
    joined = blocks.join_etc1(data[:, 3].tobytes(), data[:, 4:].tobytes(),
                              _etc1_colour_picture(data, 4), 12)
    assert np.array_equal(joined, data)


def test_split_etc1_checks_its_parts():
    picture = np.zeros((2, 1, 3), np.int32)
    with pytest.raises(AtfError, match="too short"):
        blocks.join_etc1(b"", bytes(4), picture, 1)
    with pytest.raises(AtfError, match="too small"):
        blocks.join_etc1(bytes(2), bytes(8), picture, 2)


@pytest.mark.parametrize("alpha", [False, True])
def test_packed_etc1_file(monkeypatch, alpha):
    """Formats 2 and 4 pack ETC1 as LZMA + LZMA + a JPEG-XR picture of colours."""
    width, height = 16, 8
    count = 8 * (2 if alpha else 1)
    data = _legal_etc1(np.random.default_rng(5), count)
    picture = (_etc1_colour_picture(data, 4) << 3).astype(np.uint8)
    monkeypatch.setattr(decoder, "_jxr_decode", lambda block, *size: picture)
    etc1 = [synth.lzma_raw_block(data[:, 3].tobytes()),
            synth.lzma_raw_block(data[:, 4:].tobytes()), b"colours"]
    empty = [b""] * ((4 if alpha else 2) + 3)
    raw = synth.atf_blocks_file(4 if alpha else 2, width, height, [empty + etc1])
    assert atf_api.info(raw)["codecs"] == ["ETC1"]
    expected = decoder._decode_etc(data, width, height, alpha)
    assert np.array_equal(decode(raw), expected)
    assert expected.shape == (height, width, 4)
    assert (expected[..., 3] == 255).all() != alpha


def _pvrtc_parts(data: np.ndarray, across: int, down: int, alpha: bool = True):
    """Split PVRTC blocks the way ATF stores them.

    Adobe's encoder keeps a flag for each colour being opaque only in a
    texture with alpha; without it, the one flag left says how a block blends.
    """
    words = data.view("<u2").reshape(-1, 4).astype(int)
    one, two = words[:, 2], words[:, 3]
    flags = one & 1
    if alpha:
        flags = flags | (one >> 15) << 1 | (two >> 15) << 2
    picture = np.zeros((down * 2, across, 3), np.int32)
    for y in range(down):
        for x in range(across):
            at = int(blocks._morton(np.array(x), np.array(y), across, down))
            picture[y, x] = (one[at] >> 10 & 31, one[at] >> 5 & 31, one[at] & 31)
            picture[down + y, x] = (two[at] >> 10 & 31, two[at] >> 5 & 31, two[at] & 31)
    return flags.astype(np.uint8).tobytes(), data[:, :4].tobytes(), picture


@pytest.mark.parametrize("size", [(4, 2), (2, 4), (2, 2)])
def test_split_pvrtc_goes_back_together(size):
    across, down = size
    data = np.random.default_rng(11).integers(0, 256, (across * down, 8), dtype=np.uint8)
    joined = blocks.join_pvrtc(*_pvrtc_parts(data, across, down), across, down)
    assert joined == data.tobytes()


def _opaque(data: np.ndarray) -> np.ndarray:
    """The same PVRTC blocks with both colours of each marked opaque."""
    data = data.copy()
    data[:, 5] |= 0x80
    data[:, 7] |= 0x80
    return data


@pytest.mark.parametrize("size", [(4, 2), (2, 4), (2, 2)])
def test_split_pvrtc_without_alpha_has_opaque_colours(size):
    """A texture without alpha does not store which colours are opaque: all are."""
    across, down = size
    data = _opaque(np.random.default_rng(17).integers(0, 256, (across * down, 8),
                                                      dtype=np.uint8))
    parts = _pvrtc_parts(data, across, down, alpha=False)
    assert max(parts[0]) <= 1
    assert blocks.join_pvrtc(*parts, across, down, alpha=False) == data.tobytes()
    # read as a texture with alpha, the missing flags would make every colour see-through
    assert blocks.join_pvrtc(*parts, across, down) != data.tobytes()


def test_split_pvrtc_checks_its_parts():
    picture = np.zeros((4, 2, 3), np.int32)
    with pytest.raises(AtfError, match="too short"):
        blocks.join_pvrtc(bytes(3), bytes(16), picture, 2, 2)
    with pytest.raises(AtfError, match="too small"):
        blocks.join_pvrtc(bytes(4), bytes(16), picture[:2], 2, 2)


def test_packed_pvrtc_file(monkeypatch):
    width, height = 16, 8
    data = np.random.default_rng(13).integers(0, 256, (8, 8), dtype=np.uint8)
    flags, blend, picture = _pvrtc_parts(data, 4, 2)
    monkeypatch.setattr(decoder, "_jxr_decode",
                        lambda block, *size: (picture << 3).astype(np.uint8))
    pvrtc = [synth.lzma_raw_block(flags), synth.lzma_raw_block(blend), b"colours"]
    raw = synth.atf_blocks_file(4, width, height, [[b""] * 4 + pvrtc + [b""] * 3])
    assert atf_api.info(raw)["codecs"] == ["PVRTC"]
    assert np.array_equal(decode(raw), blocks.decode_pvrtc(data.tobytes(), width, height))


def test_packed_pvrtc_file_without_alpha(monkeypatch):
    width, height = 16, 8
    data = _opaque(np.random.default_rng(19).integers(0, 256, (8, 8), dtype=np.uint8))
    flags, blend, picture = _pvrtc_parts(data, 4, 2, alpha=False)
    monkeypatch.setattr(decoder, "_jxr_decode",
                        lambda block, *size: (picture << 3).astype(np.uint8))
    pvrtc = [synth.lzma_raw_block(flags), synth.lzma_raw_block(blend), b"colours"]
    raw = synth.atf_blocks_file(2, width, height, [[b""] * 2 + pvrtc + [b""] * 3])
    assert atf_api.info(raw)["codecs"] == ["PVRTC"]
    expected = blocks.decode_pvrtc(data.tobytes(), width, height)
    expected[..., 3] = 255       # a texture without alpha shows no punched holes either
    assert np.array_equal(decode(raw), expected)


def test_packed_parts_too_short(monkeypatch):
    monkeypatch.setattr(decoder, "_jxr_decode",
                        lambda block, *size: np.zeros((2, 1, 3), np.uint8))
    etc1 = [synth.lzma_raw_block(b""), synth.lzma_raw_block(bytes(4)), b"colours"]
    with pytest.raises(AtfError, match="ETC1 data too short"):
        decode(synth.atf_blocks_file(2, 4, 4, [[b""] * 5 + etc1]))


def test_packed_etc2_is_reported():
    level = [b""] * 8 + [b"x", b"y", b"z"]
    with pytest.raises(AtfError, match="ETC2 in its packed form"):
        decode(synth.atf_blocks_file(2, 4, 4, [level], version=3))


def test_lossy_formats_read_like_the_others():
    """Formats 12 and 13 are 2 and 4 made with a lossy encoder."""
    data = synth.atf_file(8, 8, np.full((4, 2, 3), 90, np.uint8), bytes(16))
    lossy = bytearray(data)
    lossy[12] = 12
    assert np.array_equal(decode(bytes(lossy)), decode(data))
    assert atf_api.info(bytes(lossy))["format"] == "compressed (lossy)"


# --- mip levels and cube maps ------------------------------------------------

def _solid(colour565: int, blocks_across: int = 1, blocks_down: int = 1) -> bytes:
    return synth.dxt1_block(colour565, BLACK565, [0] * 16) * (blocks_across * blocks_down)


def test_mip_levels_can_be_chosen():
    raw = synth.atf_blocks_file(3, 8, 8, [[_solid(RED565, 2, 2), b"", b""],
                                          [_solid(BLUE565), b"", b""]])
    assert decode(raw).shape == (8, 8, 4)
    small = decode(raw, mip=1)
    assert small.shape == (4, 4, 4) and (small == (0, 0, 255, 255)).all()
    with pytest.raises(AtfError, match="no mip level 2"):
        decode(raw, mip=2)


def test_empty_first_levels_are_stepped_over():
    """A file made for streaming leaves its largest levels empty."""
    raw = synth.atf_blocks_file(3, 8, 8, [[b"", b"", b""], [_solid(BLUE565), b"", b""]])
    assert decode(raw).shape == (4, 4, 4)
    with pytest.raises(AtfError, match="mip level 0 holds no image data"):
        decode(raw, mip=0)


def test_version_3_levels_are_counted_from_the_file():
    raw = synth.atf_blocks_file(3, 8, 8, [[b"", b"", b"", synth.etc1_block(RED) * 4],
                                          [_solid(BLUE565), b"", b"", b""]], version=3)
    assert (decode(raw, mip=1) == (0, 0, 255, 255)).all()
    assert atf_api.info(raw)["codecs"] == ["ETC2"]


def test_info_names_the_codecs():
    raw = synth.atf_blocks_file(3, 8, 8, [[_solid(RED565, 2, 2), synth.pvrtc_block((0, 0, 0)) * 4,
                                           synth.etc1_block(RED) * 4]])
    info = atf_api.info(raw)
    assert info["codecs"] == ["DXT1", "PVRTC", "ETC1"]
    assert info["format"] == "compressed (raw)" and info["version"] == 2
    assert atf_api.info(raw[:16])["codecs"] == []        # the header alone cannot tell
    plain = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 0, 0, 0]) + bytes([1, 3, 3, 1])
    assert atf_api.info(plain)["codecs"] == ["JPEG-XR"]
    unknown = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 0, 0, 0]) + bytes([9, 3, 3, 1])
    assert atf_api.info(unknown)["codecs"] == []


CUBE_COLOURS = {"negx": RED565, "posx": BLUE565, "negy": WHITE565, "posy": 0x07E0,
                "negz": 0xFFE0, "posz": 0xF81F}


def _cube_file(mips: int = 1) -> bytes:
    levels = []
    for name in atf_api.FACES:
        levels += [[_solid(CUBE_COLOURS[name]), b"", b""]] * mips
    return synth.atf_blocks_file(3, 4, 4, levels, cube=True)


def test_cube_map_faces():
    raw = _cube_file(mips=2)
    assert atf_api.info(raw)["cubemap"] is True
    faces = atf_api.decode_faces(raw)
    assert list(faces) == ["negx", "posx", "negy", "posy", "negz", "posz"]
    assert (faces["negx"] == (255, 0, 0, 255)).all()
    assert (faces["posx"] == (0, 0, 255, 255)).all()
    assert (faces["posy"] == (0, 255, 0, 255)).all()
    assert atf_api.decode_faces(raw, mip=1)["posz"].shape == (2, 2, 4)
    with pytest.raises(AtfError, match="not a cube map"):
        atf_api.decode_faces(synth.atf_raw_file(3, 4, 4, _solid(RED565)))


def test_cube_map_decodes_to_an_unfolded_cube():
    rgba = decode(_cube_file())
    assert rgba.shape == (12, 16, 4)
    assert tuple(rgba[0, 4]) == (0, 255, 0, 255)         # posy on top
    assert tuple(rgba[4, 0]) == (255, 0, 0, 255)         # negx on the left
    assert tuple(rgba[4, 4]) == (255, 0, 255, 255)       # posz in the middle
    assert tuple(rgba[4, 8]) == (0, 0, 255, 255)         # posx
    assert tuple(rgba[4, 12]) == (255, 255, 0, 255)      # negz
    assert tuple(rgba[8, 4]) == (255, 255, 255, 255)     # negy below
    assert tuple(rgba[0, 0]) == (0, 0, 0, 0)             # the corners stay clear


def test_cube_map_faces_to_png(tmp_path):
    from PIL import Image
    source = tmp_path / "sky.atf"
    source.write_bytes(_cube_file())
    written = atf_api.atf_to_face_pngs(source, tmp_path)
    assert [p.name for p in written] == [f"sky_{name}.png" for name in atf_api.FACES]
    with Image.open(written[1]) as image:
        assert image.size == (4, 4) and image.getpixel((0, 0)) == (0, 0, 255, 255)
    plain = tmp_path / "plain.atf"
    plain.write_bytes(synth.atf_raw_file(3, 4, 4, _solid(RED565)))
    with pytest.raises(AtfError, match=r"plain\.atf: not a cube map"):
        atf_api.atf_to_face_pngs(plain, tmp_path)
    with pytest.raises(AtfError, match="cannot read"):
        atf_api.atf_to_face_pngs(tmp_path / "missing.atf", tmp_path)
