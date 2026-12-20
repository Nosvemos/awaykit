"""ATF files that claim more than they hold, or hold something else than they say.

Every one of them has to end in an AtfError, soon and without the memory the
file asks for: a texture can come from anywhere.
"""
import lzma
import struct

import imagecodecs
import numpy as np
import pytest

from awd2gltf import atf
from awd2gltf.atf import dds, decoder
from awd2gltf.errors import AtfError
from tests import builders as synth

RED, BLUE, BLACK = 0xF800, 0x001F, 0x0000
MIB = 1 << 20


def _header(fmt: int, log_width: int, log_height: int, mips: int = 1) -> bytes:
    return b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 0, 0, 0]) + bytes([fmt, log_width, log_height, mips])


def _block(data: bytes) -> bytes:
    return len(data).to_bytes(4, "big") + data


def _picture(width: int, height: int, colour=(200, 30, 90)) -> bytes:
    return imagecodecs.jpegxr_encode(np.full((height, width, 3), colour, np.uint8), level=1.0)


def _claiming(picture: bytes, width: int, height: int) -> bytes:
    """A JPEG-XR picture whose own header gives another size than it has."""
    out = bytearray(picture)
    start = decoder._jxr_tags(picture)[0xBCC0][0]
    assert out[start + 10] & 0x80                     # sizes of 16 bits
    struct.pack_into(">HH", out, start + 12, width - 1, height - 1)
    return bytes(out)


# --- sizes in the header -----------------------------------------------------

def test_the_largest_size_is_4096():
    head = decoder.read_header(_header(2, 12, 12))
    assert (head.width, head.height) == (4096, 4096)


@pytest.mark.parametrize("sizes", [(13, 4), (4, 13), (33, 33), (30, 2), (255, 255)])
@pytest.mark.parametrize("fmt", [0, 2, 3, 5])
def test_sizes_beyond_the_format_are_refused(fmt, sizes):
    raw = _header(fmt, *sizes) + _block(_picture(16, 16)) * 4
    for read in (atf.read_header, atf.info, atf.decode, atf.to_image, dds.to_dds):
        with pytest.raises(AtfError, match="at most 4096 pixels a side"):
            read(raw)
    old = b"ATF" + bytes([0, 0, 0, fmt, *sizes, 1]) + bytes(8)
    with pytest.raises(AtfError, match="at most 4096"):
        atf.decode(old)


# --- LZMA --------------------------------------------------------------------

def _lzma_block(data: bytes, stated: int, used: int = MIB) -> bytes:
    """An LZMA block made with a dictionary of ``used`` bytes that names one of ``stated``."""
    filters = [{"id": lzma.FILTER_LZMA1, "dict_size": used, "lc": 3, "lp": 0, "pb": 2}]
    return bytes([0x5D]) + struct.pack("<I", stated) + lzma.compress(
        data, format=lzma.FORMAT_RAW, filters=filters)


@pytest.mark.parametrize("stated", [MIB, 0x40000000, 0xC0000000, 0xFFFFFFFF])
def test_the_dictionary_is_no_larger_than_what_is_read(monkeypatch, stated):
    """The file names the size of the LZMA dictionary, up to 4 GB of memory."""
    asked = []
    real = lzma.LZMADecompressor

    def watched(format, filters):
        asked.append(filters[0]["dict_size"])
        return real(format=format, filters=filters)
    monkeypatch.setattr(decoder.lzma, "LZMADecompressor", watched)
    # the second half repeats the first: the stream reaches 150,000 bytes back
    half = np.random.default_rng(1).integers(0, 256, 150_000, dtype=np.uint8).tobytes()
    block = _lzma_block(half * 2, stated)
    assert len(block) < 160_000
    assert decoder._lzma_raw(block, 300_016) == half * 2
    assert decoder._lzma_raw(block, 300_000) == half * 2
    assert decoder._lzma_raw(block, 1000) == half[:1000]
    assert asked == [min(stated, 300_016), min(stated, 300_000), 4096]


def test_a_small_dictionary_is_left_as_the_file_has_it():
    data = bytes(range(256)) * 64
    assert decoder._lzma_raw(_lzma_block(data, 4096, used=4096), len(data) + 16) == data


def test_a_file_with_a_huge_dictionary_decodes():
    ends = np.array([[[31, 0, 0]], [[0, 0, 31]]])
    files = [synth.atf_blocks_file(2, 4, 4, [[_lzma_block(bytes(4), stated),
                                              synth.jxr_packed(ends, 565)] + [b""] * 6])
             for stated in (1 << 16, 0xFFFFFFFF)]
    assert np.array_equal(atf.decode(files[0]), atf.decode(files[1]))
    assert (atf.decode(files[1]) == (255, 0, 0, 255)).all()
    assert dds.to_dds(files[0])[0] == dds.to_dds(files[1])[0]


def test_running_out_of_memory_in_lzma_is_reported(monkeypatch):
    def refuse(format, filters):
        raise MemoryError
    monkeypatch.setattr(decoder.lzma, "LZMADecompressor", refuse)
    with pytest.raises(AtfError, match="corrupt LZMA block: MemoryError"):
        decoder._lzma_raw(synth.lzma_raw_block(bytes(4)), 20)


def test_lzma_gives_no_more_than_the_level_needs(monkeypatch):
    """A few kilobytes can unpack to gigabytes; only what a level takes is read."""
    block = _lzma_block(bytes(8 * MIB), MIB)
    assert len(block) < 2000
    assert decoder._lzma_raw(block, 20) == bytes(20)
    raw = synth.atf_blocks_file(2, 4, 4, [[block, synth.jxr_packed(np.zeros((2, 1, 3), int), 565)]
                                          + [b""] * 6])
    assert atf.decode(raw).shape == (4, 4, 4)


# --- the size a JPEG-XR picture gives itself ---------------------------------

def test_the_size_of_a_picture_is_read_from_its_own_header():
    picture = _picture(24, 8)
    assert decoder._jxr_size(picture) == (24, 8)
    assert decoder._jxr_size(_claiming(picture, 20000, 3)) == (20000, 3)
    older = b"II\xbc\0" + picture[4:]                 # the first version of the container
    assert decoder._jxr_size(older) == (24, 8)
    assert np.array_equal(decoder._jxr_decode(older, 24, 8), decoder._jxr_decode(picture, 24, 8))
    for junk in (b"", b"II\xbc\x01", b"not a picture at all", picture[:60], b"II\xbc\x02" + picture[4:]):
        assert decoder._jxr_size(junk) is None


def test_a_picture_header_with_long_sizes():
    """Sizes take 32 bits each when a flag in the picture's header is clear."""
    entry = struct.pack("<HHII", 0xBCC0, 4, 1, 26)
    block = (b"II\xbc\x01" + struct.pack("<IH", 8, 1) + entry + bytes(4)
             + b"WMPHOTO\0" + bytes([0x11, 0x40, 0x00, 0x71]) + struct.pack(">II", 69999, 299))
    assert decoder._jxr_size(block) == (70000, 300)
    assert decoder._jxr_size(block[:-1]) is None


def test_where_the_picture_starts_is_read_as_the_library_reads_it():
    """Its 32 bits count whatever kind the entry says it is."""
    picture = bytearray(_picture(16, 16))
    entry = decoder._jxr_tags(bytes(picture))[0xBCC0][1] - 8
    struct.pack_into("<H", picture, entry + 2, 3)     # "16 bits"
    assert decoder._jxr_size(bytes(picture)) == (16, 16)
    start = struct.unpack_from("<I", picture, entry + 8)[0]
    struct.pack_into("<I", picture, entry + 8, start | 0x10000)
    assert decoder._jxr_size(bytes(picture)) is None


def test_a_container_with_an_entry_twice_is_not_read():
    picture = bytearray(_picture(16, 16))
    at = struct.unpack_from("<I", picture, 4)[0]
    first = bytes(picture[at + 2:at + 14])
    assert decoder._jxr_tags(bytes(picture))
    picture[at + 14:at + 26] = first                  # the second entry becomes the first again
    assert decoder._jxr_tags(bytes(picture)) == {}
    with pytest.raises(AtfError, match="no picture header"):
        decoder._jxr_decode(bytes(picture), 16, 16)


@pytest.mark.parametrize("claimed", [(20000, 20000), (65536, 65536), (16, 17), (32, 16)])
def test_a_picture_that_claims_another_size_is_not_decoded(monkeypatch, claimed):
    """A picture of 20000 x 20000 in a file of 200 bytes took gigabytes to find out."""
    def never(*args, **kwargs):
        raise AssertionError("the picture was decoded")
    raw = _header(0, 4, 4) + _block(_claiming(_picture(16, 16), *claimed))
    assert len(raw) < 400
    monkeypatch.setattr(decoder.imagecodecs, "jpegxr_decode", never)
    with pytest.raises(AtfError, match=f"{claimed[0]}x{claimed[1]} where the mip level needs 16x16"):
        atf.decode(raw)
    with pytest.raises(AtfError, match="mip level 0: a JPEG-XR picture is"):
        dds.to_dds(raw)


def test_a_picture_of_another_size_than_the_header_says():
    """8 x 64 in the header over a picture of 16 x 16 came out as a DDS file
    with the header's size and the picture's bytes."""
    raw = _header(0, 3, 6) + _block(_picture(16, 16))
    for read in (atf.decode, atf.to_image, dds.to_dds):
        with pytest.raises(AtfError, match="16x16 where the mip level needs 8x64"):
            read(raw)
    assert atf.info(raw)["width"] == 8                # the header alone is still read
    good = _header(0, 3, 6) + _block(_picture(8, 64))
    assert atf.decode(good).shape == (64, 8, 4)
    assert len(dds.to_dds(good)[0]) == 128 + 8 * 64 * 4


def test_the_colours_of_a_packed_level_must_be_one_pixel_a_block():
    """For 16 x 8 pixels: 4 x 2 blocks, so 4 x 4 pixels, first colours above second ones."""
    choices = synth.lzma_raw_block(bytes(32))

    def file(fmt, width, height):
        colours = synth.jxr_packed(np.zeros((height, width, 3), int), 565)
        alpha = [synth.lzma_raw_block(bytes(48)),
                 imagecodecs.jpegxr_encode(np.zeros((4, 4), np.uint8))]
        level = (alpha if fmt == 4 else []) + [choices, colours]
        return synth.atf_blocks_file(fmt, 16, 8, [level + [b""] * 6])
    for fmt in (2, 4):
        assert atf.decode(file(fmt, 4, 4)).shape == (8, 16, 4)
        for width, height in ((4, 2), (2, 4), (4, 8), (8, 4), (16, 8)):
            with pytest.raises(AtfError, match=f"{width}x{height} where the mip level needs 4x4"):
                atf.decode(file(fmt, width, height))
            with pytest.raises(AtfError, match="mip level 0: a JPEG-XR picture"):
                dds.to_dds(file(fmt, width, height))


def test_the_alpha_of_a_packed_level_must_be_one_pixel_a_block():
    colours = [synth.lzma_raw_block(bytes(4)), synth.jxr_packed(np.zeros((2, 1, 3), int), 565)]
    for size, fits in (((2, 1), True), ((2, 2), False), ((4, 1), False)):
        alpha = [synth.lzma_raw_block(bytes(6)),
                 imagecodecs.jpegxr_encode(np.full(size, 77, np.uint8), level=1.0)]
        raw = synth.atf_blocks_file(4, 4, 4, [alpha + colours + [b""] * 6])
        if fits:
            assert (atf.decode(raw)[..., 3] == 77).all()
        else:
            with pytest.raises(AtfError, match="where the mip level needs 1x2"):
                atf.decode(raw)


@pytest.mark.parametrize(("codec", "alpha", "needs"), [
    ("ETC1", False, "4x4"), ("ETC1", True, "4x8"), ("PVRTC", False, "4x4"), ("PVRTC", True, "4x4")])
def test_the_colours_of_packed_etc1_and_pvrtc_are_checked(codec, alpha, needs):
    """ETC1 with alpha is two pictures, so its colours are twice as many rows."""
    width, height = (int(side) for side in needs.split("x"))
    count = width * height // 2

    def file(colours):
        parts = [synth.lzma_raw_block(bytes(count)), synth.lzma_raw_block(bytes(count * 4)),
                 synth.jxr_packed(colours, 555)]
        before = [b""] * ((4 if alpha else 2) + (3 if codec == "ETC1" else 0))
        return synth.atf_blocks_file(4 if alpha else 2, 16, 8, [before + parts + [b""] * 3])
    assert atf.decode(file(np.zeros((height, width, 3), int))).shape == (8, 16, 4)
    with pytest.raises(AtfError, match=f"4x2 where the mip level needs {needs}"):
        atf.decode(file(np.zeros((2, 4, 3), int)))
    with pytest.raises(AtfError, match=f"6x8 where the mip level needs {needs}"):
        atf.decode(file(np.zeros((8, 6, 3), int)))


def test_a_level_under_8_pixels_keeps_pvrtc_colours_for_8():
    parts = [synth.lzma_raw_block(bytes(4)), synth.lzma_raw_block(bytes(16)),
             synth.jxr_packed(np.zeros((4, 2, 3), int), 555)]
    raw = synth.atf_blocks_file(2, 2, 2, [[b""] * 2 + parts + [b""] * 3])
    assert atf.decode(raw).shape == (2, 2, 4)


# --- pictures that are not 8 bits a channel -----------------------------------

@pytest.mark.parametrize("kind", [np.uint16, np.float32, np.float16])
def test_deep_pictures_are_refused(kind):
    """JPEG-XR also holds 16-bit and floating-point pictures; ATF does not, and
    they used to leave the decoder as arrays nothing else could take."""
    deep = imagecodecs.jpegxr_encode(np.ones((16, 16, 3), kind))
    assert imagecodecs.jpegxr_decode(deep).dtype == kind
    plain = _header(0, 4, 4) + _block(deep)
    for read in (atf.decode, atf.to_image, dds.to_dds):
        with pytest.raises(AtfError, match=f"{np.dtype(kind).name} values"):
            read(plain)
    with pytest.raises(AtfError, match="8 bits a channel"):
        atf.decode(_header(1, 4, 4) + _block(imagecodecs.jpegxr_encode(np.ones((16, 16, 4), kind))))
    colours = imagecodecs.jpegxr_encode(np.ones((2, 1, 3), kind))
    choices = synth.lzma_raw_block(bytes(4))
    with pytest.raises(AtfError, match="8 bits a channel"):                 # packed DXT1
        atf.decode(synth.atf_blocks_file(2, 4, 4, [[choices, colours] + [b""] * 6]))
    etc1 = [synth.lzma_raw_block(bytes(1)), choices, colours]
    with pytest.raises(AtfError, match="8 bits a channel"):                 # packed ETC1
        atf.decode(synth.atf_blocks_file(2, 4, 4, [[b""] * 5 + etc1]))


def test_a_picture_of_bits_is_refused():
    bits = imagecodecs.jpegxr_encode(np.ones((16, 16), bool))
    with pytest.raises(AtfError, match="bool values"):
        atf.decode(_header(0, 4, 4) + _block(bits))


def test_a_grey_picture_is_still_read():
    grey = imagecodecs.jpegxr_encode(np.full((16, 16), 90, np.uint8), level=1.0)
    assert (atf.decode(_header(0, 4, 4) + _block(grey)) == (90, 90, 90, 255)).all()


# --- DDS files from damaged ATF files ------------------------------------------

def _packed_chain(spoil: int | None = None, fmt: int = 2) -> bytes:
    """A packed file of 16, 8 and 4 pixels, with the choices of one level damaged."""
    levels = []
    for level, side in enumerate((4, 2, 1)):
        choices = synth.lzma_raw_block(bytes(side * side * 4))
        if level == spoil:
            choices = b"\xff" + choices[1:]             # no such LZMA properties
        colours = synth.jxr_packed(np.full((2 * side, side, 3), 9 + level), 565)
        alpha = [synth.lzma_raw_block(bytes(side * side * 6)),
                 imagecodecs.jpegxr_encode(np.full((2 * side, side), 99, np.uint8))]
        levels.append((alpha if fmt == 4 else []) + [choices, colours] + [b""] * 6)
    return synth.atf_blocks_file(fmt, 16, 16, levels)


@pytest.mark.parametrize("fmt", [2, 4])
def test_dds_does_not_drop_a_level_it_cannot_read(fmt):
    """A file with its fourth level damaged came out with three, and no word of it."""
    assert dds.to_dds(_packed_chain(fmt=fmt))[1]["levels"] == 3
    for spoiled in (1, 2):
        raw = _packed_chain(spoiled, fmt)
        with pytest.raises(AtfError, match=f"^mip level {spoiled}: invalid LZMA properties"):
            dds.to_dds(raw)
        assert atf.decode(raw).shape == (16, 16, 4)         # the largest level is whole
        assert dds.to_dds(raw, mip=0)[1] == {"width": 16, "height": 16, "levels": 1,
                                             "encoding": "DXT5" if fmt == 4 else "DXT1"}
        with pytest.raises(AtfError, match=f"^mip level {spoiled}: invalid LZMA"):
            dds.to_dds(raw, mip=spoiled)


def test_dds_reports_what_is_wrong_with_the_first_level():
    """It used to say the file held no image data."""
    raw = _packed_chain(0)
    with pytest.raises(AtfError, match=r"^mip level 0: invalid LZMA properties byte 0xff"):
        dds.to_dds(raw)
    with pytest.raises(AtfError, match=r"^invalid LZMA properties"):
        atf.decode(raw)


def test_dds_of_pixels_does_not_drop_a_level_either():
    good = _header(0, 3, 3, 2) + _block(_picture(8, 8)) + _block(_picture(4, 4))
    assert dds.to_dds(good)[1] == {"width": 8, "height": 8, "levels": 2, "encoding": "BGRA"}
    small = _picture(4, 4)
    # cut off inside its own header, wherever this version of the library puts that
    cut = small[:decoder._jxr_tags(small)[0xBCC0][0] + 12]
    for broken in (b"II\xbc\x01 junk", _picture(8, 8), cut):
        raw = _header(0, 3, 3, 2) + _block(_picture(8, 8)) + _block(broken)
        with pytest.raises(AtfError, match=r"^mip level 1: .*JPEG-XR"):
            dds.to_dds(raw)
        assert dds.to_dds(raw, mip=0)[1]["levels"] == 1


def test_a_picture_the_library_cannot_read_is_an_atf_error(monkeypatch):
    """Whatever the JPEG-XR library raises comes out as the error of the file."""
    def refuse(data, *args, **kwargs):
        raise RuntimeError("WMP_errFail")

    monkeypatch.setattr(decoder.imagecodecs, "jpegxr_decode", refuse)
    raw = _header(0, 3, 3, 1) + _block(_picture(8, 8))
    with pytest.raises(AtfError, match=r"^corrupt JPEG-XR block: WMP_errFail$"):
        atf.decode(raw)
    with pytest.raises(AtfError, match=r"^mip level 0: corrupt JPEG-XR block"):
        dds.to_dds(raw)


def test_dds_of_plain_blocks_reports_a_level_that_is_too_short():
    red = synth.dxt1_block(RED, BLACK, [0] * 16)
    raw = synth.atf_blocks_file(3, 8, 8, [[red * 4, b"", b""], [red[:5], b"", b""]])
    with pytest.raises(AtfError, match=r"^mip level 1: raw block data too short"):
        dds.to_dds(raw)
    short = synth.atf_blocks_file(3, 8, 8, [[red * 3, b"", b""]])
    with pytest.raises(AtfError, match=r"^mip level 0: raw block data too short"):
        dds.to_dds(short)
    # DXT blocks in the first level and only ETC1 in the next: not a chain of DXT
    mixed = synth.atf_blocks_file(3, 8, 8, [[red * 4, b"", b""],
                                            [b"", b"", synth.etc1_block((255, 0, 0))]])
    with pytest.raises(AtfError, match=r"^mip level 1: the level has no DXT blocks"):
        dds.to_dds(mixed)


def test_dds_names_the_face_of_a_cube_map(tmp_path):
    red = synth.dxt1_block(RED, BLACK, [0] * 16)
    levels = [[red, b"", b""] for _ in atf.FACES]
    levels[atf.FACES.index("posy")] = [red[:3], b"", b""]
    raw = synth.atf_blocks_file(3, 4, 4, levels, cube=True)
    with pytest.raises(AtfError, match=r"^mip level 0 of face posy: raw block data too short"):
        dds.to_dds(raw)
    source = tmp_path / "sky.atf"
    source.write_bytes(raw)
    with pytest.raises(AtfError, match=r"sky\.atf: mip level 0 of face posy"):
        atf.atf_to_dds(source, tmp_path / "sky.dds")
    assert not (tmp_path / "sky.dds").exists()


def test_a_level_without_data_still_ends_the_chain():
    """Files made for streaming leave levels out; that is not damage."""
    red = synth.dxt1_block(RED, BLACK, [0] * 16)
    raw = synth.atf_blocks_file(3, 16, 16, [[red * 16, b"", b""], [red * 4, b"", b""],
                                            [b"", b"", b""], [red, b"", b""]])
    assert dds.to_dds(raw)[1]["levels"] == 2


def test_dds_of_a_file_that_was_cut_off():
    """What is left of the last level is not a level: the file is not written without it."""
    raw = _packed_chain()
    # Where the blocks of each level are: how long a packed picture is differs
    # from one version of the JPEG-XR library to the next.
    head = atf.read_header(raw)
    levels = decoder._levels(raw, head)
    assert dds.to_dds(raw[:-10])[0] == dds.to_dds(raw)[0]      # only empty blocks are gone
    choices, colours = levels[2][0], levels[2][1]
    part = raw[:colours[0] + colours[1] // 2]                   # half of the last level's colours
    assert choices[1] and colours[1] > 1
    with pytest.raises(AtfError, match=r"^mip level 2: the mip level is incomplete"):
        dds.to_dds(part)
    assert dds.to_dds(part, mip=1)[1]["levels"] == 1
    none = raw[:levels[1][0][0] - head.prefix]                  # nothing of two levels is left
    with pytest.raises(AtfError, match=r"^the file ends before mip level 1$"):
        dds.to_dds(none)
    assert dds.to_dds(none, mip=0)[1]["levels"] == 1
    assert atf.decode(none).shape == (16, 16, 4)


def test_dds_of_a_cube_map_that_was_cut_off():
    red = synth.dxt1_block(RED, BLACK, [0] * 16)
    raw = synth.atf_blocks_file(3, 4, 4, [[red, b"", b""] for _ in atf.FACES], cube=True)
    assert dds.to_dds(raw)[1]["levels"] == 1
    with pytest.raises(AtfError, match=r"^the file ends before mip level 0 of face posz$"):
        dds.to_dds(raw[:-30])
