"""Loading particle effects from files and archives, and rendering them to frames."""
import io
import zipfile

import pytest
from PIL import Image

from awd2gltf import particles
from awd2gltf.errors import AwpError
from awd2gltf.particles import awp
from tests.builders import effect_json


def _png(color) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGBA", (8, 8), color).save(buffer, "PNG")
    return buffer.getvalue()


def _zip(path, files: dict[str, bytes | str]):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return path


def test_loads_validates_the_document():
    assert awp.loads(effect_json(), "spark").name == "spark"
    with pytest.raises(AwpError, match="invalid JSON"):
        awp.loads("{nope", "bad")
    with pytest.raises(AwpError, match="animationDatas"):
        awp.loads('{"layers": []}', "bad")


def test_open_loose_effect_finds_texture_next_to_it(tmp_path):
    (tmp_path / "boom.awp").write_text(effect_json("textures/spark.png"))
    (tmp_path / "spark.png").write_bytes(_png((255, 0, 0, 255)))
    source = particles.open_effect(tmp_path / "boom.awp")
    assert source.effect.name == "boom" and source.archive is None
    assert source.find_texture("textures/spark.png").getpixel((0, 0)) == (255, 0, 0, 255)
    assert source.find_texture("missing.png") is None


def test_open_archive_and_texture_inside_it(tmp_path):
    archive = _zip(tmp_path / "boom.zip", {"boom.awp": effect_json("spark.atf"),
                                           "img/spark.png": _png((0, 255, 0, 255))})
    assert particles.list_effects(archive) == ["boom.awp"]
    source = particles.open_effect(archive)
    # the URL says .atf, the archive holds a .png of the same name
    assert source.find_texture("spark.atf").getpixel((0, 0)) == (0, 255, 0, 255)


def test_archive_with_several_effects(tmp_path):
    archive = _zip(tmp_path / "pack.zip", {"a.awp": effect_json(), "fx/b.awp": effect_json()})
    with pytest.raises(AwpError, match="holds 2 effects"):
        particles.open_effect(archive)
    assert particles.open_effect(archive, "b").effect.name == "b"
    assert particles.open_effect(archive, "fx/b.awp").effect.name == "b"
    with pytest.raises(AwpError, match="no effect named 'c'"):
        particles.open_effect(archive, "c")


def test_archive_errors(tmp_path):
    empty = _zip(tmp_path / "empty.zip", {"readme.txt": "hi"})
    with pytest.raises(AwpError, match=r"no \.awp file"):
        particles.open_effect(empty)
    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not a zip")
    with pytest.raises(AwpError, match="not a readable zip"):
        particles.list_effects(broken)


def test_render_writes_frames_sheet_and_crops(tmp_path):
    archive = _zip(tmp_path / "boom.zip", {"boom.awp": effect_json(),
                                           "spark.png": _png((255, 200, 0, 255))})
    out = tmp_path / "frames"
    (out).mkdir()
    (out / "boom_0099.png").write_bytes(b"stale")
    result = particles.render(archive, out, frames=4, resolution=64, crop=True,
                              sheet_columns=2)
    assert [p.name for p in result.frames] == [f"boom_{i:04d}.png" for i in range(1, 5)]
    assert not (out / "boom_0099.png").exists()
    assert result.warnings == []
    assert result.sheet == out / "boom_sheet.png"
    with Image.open(result.frames[0]) as frame:
        assert frame.size == result.size
    assert result.size[0] <= 64 and result.size[1] <= 64


def test_render_reports_missing_textures(tmp_path):
    (tmp_path / "lonely.awp").write_text(effect_json("gone.png"))
    result = particles.render(tmp_path / "lonely.awp", tmp_path / "out", frames=1,
                              resolution=32)
    assert result.warnings == ["texture not found: gone.png"]
