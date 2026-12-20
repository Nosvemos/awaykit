"""Output files: written whole, named apart, and never over a file that was read."""
import json
import os
from pathlib import Path

import pytest
from PIL import Image

from awd2gltf import files
from awd2gltf.convert import convert
from awd2gltf.files import FileNames, distinct_stems, write_atomic
from tests.builders import QUAD_INDICES, QUAD_POSITIONS, QUAD_UVS, AwdBuilder


def textured(name: str = "ship", url: str = "ship_base_color.png") -> bytes:
    """A quad whose material is named like the model and reads its picture from ``url``."""
    awd = AwdBuilder()
    geo = awd.geometry(f"{name}_geom", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS)
    mat = awd.material(name, diffuse=awd.texture("skin", url=url))
    awd.mesh(name, geo, [mat])
    return awd.build()


def test_write_atomic_replaces_a_file_and_leaves_nothing_else(tmp_path):
    target = tmp_path / "a.txt"
    write_atomic(target, "first")
    write_atomic(target, b"second")
    assert target.read_bytes() == b"second"
    assert os.listdir(tmp_path) == ["a.txt"]


def test_write_atomic_keeps_the_old_file_when_the_write_fails(tmp_path, monkeypatch):
    target = tmp_path / "a.txt"
    target.write_text("kept")

    def refuse(src, dst):
        raise PermissionError("the file is open elsewhere")

    monkeypatch.setattr(files.os, "replace", refuse)
    with pytest.raises(PermissionError):
        write_atomic(target, "lost")
    assert target.read_text() == "kept"
    assert os.listdir(tmp_path) == ["a.txt"]      # the half-written copy is gone


def test_file_names_are_given_once_and_never_an_input(tmp_path):
    names = FileNames(tmp_path, [tmp_path / "Hull.PNG"])
    assert names.claim("hull", ".png") == "hull_2.png"      # the input, whatever its case
    assert names.claim("hull", ".png") == "hull_3.png"
    assert names.claim("wing", ".png") == "wing.png"
    assert names.claim("wing", ".png") == "wing_2.png"


def test_distinct_stems_keep_inputs_of_one_name_apart(tmp_path):
    inputs = [tmp_path / "a" / "ship.awd", tmp_path / "b" / "ship.awd",
              tmp_path / "c" / "ship_2.awd", tmp_path / "c" / "boat.awd"]
    stems = distinct_stems(inputs, lambda path, stem: tmp_path / "out" / f"{stem}.glb")
    assert list(stems.values()) == ["ship", "ship_2", "ship_2_2", "boat"]
    # beside their sources nothing meets, so nothing is renamed
    beside = distinct_stems(inputs, lambda path, stem: path.with_name(f"{stem}.glb"))
    assert list(beside.values()) == ["ship", "ship", "ship_2", "boat"]


@pytest.mark.parametrize("fmt", ["gltf", "obj"])
def test_a_source_picture_is_never_written_over(tmp_path, fmt):
    (tmp_path / "ship.awd").write_bytes(textured())
    picture = tmp_path / "ship_base_color.png"
    Image.new("RGB", (8, 8), (10, 200, 30)).save(picture)
    before = picture.read_bytes()
    result = convert(tmp_path / "ship.awd", tmp_path, fmt)     # beside the source
    assert picture.read_bytes() == before
    written = {path.name for path in result.files}
    assert "ship_base_color.png" not in written
    assert "ship_base_color_2.png" in written


def test_pictures_are_named_after_the_output_file(tmp_path):
    (tmp_path / "ship.awd").write_bytes(textured(url="skin.png"))
    Image.new("RGB", (4, 4), (10, 200, 30)).save(tmp_path / "skin.png")
    for stem in ("red", "blue"):                      # one model, twice into one folder
        convert(tmp_path / "ship.awd", tmp_path / "out" / f"{stem}.gltf", "gltf")
    names = sorted(path.name for path in (tmp_path / "out").iterdir())
    assert names == ["blue.bin", "blue.gltf", "blue_base_color.png",
                     "red.bin", "red.gltf", "red_base_color.png"]
    doc = json.loads((tmp_path / "out" / "red.gltf").read_text())
    assert [image["uri"] for image in doc["images"]] == ["red_base_color.png"]


def test_obj_faces_keep_their_texture_coordinates_after_a_mesh_without_any(tmp_path):
    awd = AwdBuilder()
    bare = awd.geometry("bare", QUAD_POSITIONS, QUAD_INDICES)            # no UVs
    mapped = awd.geometry("mapped", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS)
    awd.mesh("first", bare)
    awd.mesh("second", mapped)
    (tmp_path / "pair.awd").write_bytes(awd.build())
    convert(tmp_path / "pair.awd", tmp_path / "pair.obj", "obj")
    lines = Path(tmp_path / "pair.obj").read_text().splitlines()
    assert sum(line.startswith("vt ") for line in lines) == 4
    used = {int(corner.split("/")[1]) for line in lines if line.startswith("f ")
            for corner in line.split()[1:] if corner.split("/")[1]}
    assert used == {1, 2, 3, 4}       # the second mesh's corners, counted from its own first
