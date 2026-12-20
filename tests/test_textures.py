"""Finding texture files by name and repacking them for glTF."""
import os

import numpy as np
import pytest
from PIL import Image

from awd2gltf import textures as tex
from awd2gltf.errors import AtfError, OptionError


def _image(path, size=(4, 4), color=(255, 255, 255)):
    Image.new("RGB", size, color).save(path)
    return path


@pytest.mark.parametrize(("name", "channel"), [
    ("diffuse", "diffuse"), ("Albedo", "diffuse"), ("glow", "emissive"),
    ("nrm", "normal"), ("ao", "ambient"), ("opacity", "alpha"),
])
def test_parse_channel(name, channel):
    assert tex.parse_channel(name) == channel


def test_parse_channel_rejects_unknown_names():
    with pytest.raises(OptionError, match="unknown texture channel"):
        tex.parse_channel("sparkle")


def test_find_textures_by_channel_and_size(tmp_path):
    _image(tmp_path / "ship_diffuse_256.png", (256, 256))
    _image(tmp_path / "ship_diffuse_512.png", (512, 512))
    _image(tmp_path / "ship_normal.jpg")
    _image(tmp_path / "ship_glow.png")
    _image(tmp_path / "shipyard_diffuse.png")
    found = tex.find_textures("ship", [tmp_path])
    assert {k: v.name for k, v in found.items()} == {
        "diffuse": "ship_diffuse_512.png", "normal": "ship_normal.jpg",
        "emissive": "ship_glow.png"}


def test_first_folder_wins_and_single_file_fallback(tmp_path):
    near, far = tmp_path / "near", tmp_path / "far"
    near.mkdir()
    far.mkdir()
    _image(near / "ship_diffuse.png")
    _image(far / "ship_diffuse.png", (64, 64))
    _image(far / "ship_normal.png")
    found = tex.find_textures("ship", [near, far])
    assert found["diffuse"].parent == near and found["normal"].parent == far

    _image(far / "crate.png")
    assert tex.find_textures("crate", [near, far]) == {"diffuse": far / "crate.png"}
    assert tex.find_textures("nothing", [near, far]) == {}



def test_a_texture_added_later_is_found_even_if_the_folder_time_stays(tmp_path):
    """Windows can report a folder's old modified time after a file is added."""
    assert tex.find_textures("crate", [tmp_path]) == {}
    before = os.stat(tmp_path)
    _image(tmp_path / "crate.png")
    os.utime(tmp_path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert tex.find_textures("crate", [tmp_path]) == {"diffuse": tmp_path / "crate.png"}

def test_resolve_url(tmp_path):
    (tmp_path / "skins").mkdir()
    _image(tmp_path / "skins" / "hull.png")
    _image(tmp_path / "deck.png")
    assert tex.resolve_url("skins/hull.png", [tmp_path]) == tmp_path / "skins" / "hull.png"
    assert tex.resolve_url("C:\\art\\deck.png?v=2", [tmp_path]) == tmp_path / "deck.png"
    # a different extension still finds the image
    assert tex.resolve_url("deck.atf", [tmp_path]) == tmp_path / "deck.png"
    assert tex.resolve_url("gone.png", [tmp_path]) is None


def test_resolve_url_stays_inside_the_folders(tmp_path):
    """A model names its textures; it does not get to name any file of the computer."""
    folder = tmp_path / "models"
    folder.mkdir()
    Image.new("RGB", (2, 2)).save(tmp_path / "secret.png")
    Image.new("RGB", (2, 2)).save(folder / "hull.png")
    outside = str(tmp_path / "secret.png")
    assert tex.resolve_url("../secret.png", [folder]) is None
    assert tex.resolve_url("skins/../../secret.png", [folder]) is None
    assert tex.resolve_url(outside, [folder]) is None
    assert tex.resolve_url(outside.replace("\\", "/"), [folder]) is None
    assert tex.resolve_url("//server/share/secret.png", [folder]) is None
    assert tex.resolve_url("file:///" + outside.replace("\\", "/"), [folder]) is None
    # the file name of such an address still finds a texture of the folder
    assert tex.resolve_url("../art/hull.png", [folder]) == folder / "hull.png"
    assert tex.resolve_url("D:hull.png", [folder]) == folder / "hull.png"


def test_roughness_from_gloss():
    assert tex.roughness_from_gloss(0.0) == pytest.approx(1.0)
    assert tex.roughness_from_gloss(1.0, 50.0) == pytest.approx(np.sqrt(2 / 52))
    assert tex.roughness_from_gloss(1.0, 200.0) < tex.roughness_from_gloss(1.0, 50.0)


def test_specular_to_pbr_packs_roughness_and_strength():
    spec = Image.new("RGB", (2, 2), (200, 255, 0))
    out = np.asarray(tex.specular_to_pbr(spec, gloss=50.0))
    assert out[0, 0, 0] == 0 and out[0, 0, 2] == 0
    assert out[0, 0, 1] == round(np.sqrt(2 / 52) * 255)
    assert out[0, 0, 3] == 200


def test_with_alpha_and_transparency():
    mask = Image.new("RGB", (2, 2), (255, 255, 255))
    assert not tex.has_transparency(tex.with_alpha(None, mask))
    mask.putpixel((0, 0), (0, 0, 0))
    merged = tex.with_alpha(Image.new("RGB", (4, 4), (10, 20, 30)), mask)
    assert merged.size == (4, 4) and tex.has_transparency(merged)


def test_load_reports_unreadable_images(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    with pytest.raises(AtfError, match="not a supported image"):
        tex.load(tex.TextureSource(path=bad))


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    import zlib
    return len(data).to_bytes(4, "big") + kind + data + zlib.crc32(kind + data).to_bytes(4, "big")


def _png_parts(size=(64, 64)) -> tuple[bytes, bytes, bytes]:
    """A PNG file taken apart: what is before its picture data, that data, and its end."""
    import io
    out = io.BytesIO()
    Image.effect_noise(size, 60).save(out, "PNG")
    data = out.getvalue()
    start = data.index(b"IDAT") - 4
    length = int.from_bytes(data[start:start + 4], "big")
    return data[:start], data[start + 8:start + 8 + length], data[start + 12 + length:]


def test_load_reports_a_png_that_breaks_off_inside_its_picture():
    """Pillow reads the picture data when the pixels are asked for, and what is
    wrong there is a SyntaxError, not an OSError."""
    head, picture, _ = _png_parts()
    half = len(picture) // 2
    broken = head + _png_chunk(b"IDAT", picture[:half]) + _png_chunk(b"\x81" * 4, picture[half:])
    with pytest.raises(AtfError, match="not a supported image"):
        tex.load(tex.TextureSource(data=broken))


def test_load_reports_a_png_with_a_short_header():
    broken = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", bytes(4)) + _png_chunk(b"IEND", b"")
    with pytest.raises(AtfError, match="not a supported image"):
        tex.load(tex.TextureSource(data=broken))


def test_load_reports_a_picture_too_large_to_load():
    """A few bytes can claim a picture of gigabytes: Pillow refuses those."""
    import struct
    header = struct.pack(">IIBBBBB", 60000, 60000, 8, 2, 0, 0, 0)
    huge = (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", header) + _png_chunk(b"IDAT", b"")
            + _png_chunk(b"IEND", b""))
    with pytest.raises(AtfError, match="too large to load"):
        tex.load(tex.TextureSource(data=huge))


@pytest.mark.parametrize("error", [SyntaxError("broken PNG file"), ValueError("Truncated IHDR"),
                                   EOFError(), OSError("cannot identify image file")])
def test_load_turns_what_pillow_raises_into_its_own_error(monkeypatch, tmp_path, error):
    def refuse(*args, **kwargs):
        raise error
    monkeypatch.setattr(tex.Image, "open", refuse)
    with pytest.raises(AtfError, match=r"skin\.png: not a supported image \(.+\)"):
        tex.load(tex.TextureSource(path=_image(tmp_path / "skin.png")))


def test_load_reports_atf_files_it_cannot_decode():
    """Whatever is wrong with an ATF file comes out as the package's error."""
    import imagecodecs
    deep = imagecodecs.jpegxr_encode(np.full((8, 8, 3), 40000, np.uint16))
    header = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 0, 0, 0]) + bytes([0, 3, 3, 1])
    with pytest.raises(AtfError, match="8 bits a channel"):
        tex.load(tex.TextureSource(data=header + len(deep).to_bytes(4, "big") + deep))
