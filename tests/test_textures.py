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
