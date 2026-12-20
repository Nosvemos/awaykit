"""Loading particle effects from files and archives, and rendering them to frames."""
import io
import struct
import threading
import zipfile
import zlib

import numpy as np
import pytest
from PIL import Image

from awd2gltf import animated, particles
from awd2gltf.errors import AwpError, OptionError
from awd2gltf.particles import awp
from tests.builders import effect_document, effect_json, effect_layer, one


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


def test_render_writes_an_animated_picture(tmp_path):
    (tmp_path / "boom.awp").write_text(effect_json(velocity=(90, 0, 0)))
    out = tmp_path / "frames"
    result = particles.render(tmp_path / "boom.awp", out, frames=4, resolution=32,
                              animated="gif", matte="#000000")
    assert result.animated == out / "boom_anim.gif" and result.fps == 4.0
    with Image.open(result.animated) as image:
        assert image.n_frames == 4 and image.size == result.size
        # The effect lasts one second, so its four frames take a quarter of one each.
        assert image.info["duration"] == 250 and image.info["loop"] == 0
    # Another format the next time: the picture of the run before is not left behind.
    result = particles.render(tmp_path / "boom.awp", out, frames=2, resolution=32,
                              animated="webp", fps=20, loop=False)
    assert result.animated == out / "boom_anim.webp" and not (out / "boom_anim.gif").exists()
    with Image.open(result.animated) as image:
        assert image.n_frames == 2 and image.info["loop"] == 1
    assert particles.render(tmp_path / "boom.awp", out, frames=2, resolution=32).animated is None
    assert not (out / "boom_anim.webp").exists()


@pytest.mark.parametrize("options", [{"animated": "avi"}, {"fps": 0}, {"matte": "dark"}])
def test_render_refuses_a_bad_animated_picture_before_drawing(tmp_path, options):
    (tmp_path / "boom.awp").write_text(effect_json())
    with pytest.raises(OptionError):
        particles.render(tmp_path / "boom.awp", tmp_path / "out", frames=2, resolution=32,
                         **{"animated": "gif", **options})
    assert not (tmp_path / "out").exists()


def test_the_speed_of_an_effect():
    assert particles.own_speed(2.0, 30) == 15.0
    assert particles.own_speed(0.0, 30) == 12.0           # an effect with no length
    assert particles.own_speed(0.001, 30) == 100.0 and particles.own_speed(9000, 1) == 0.1


def test_render_reports_missing_textures(tmp_path):
    (tmp_path / "lonely.awp").write_text(effect_json("gone.png"))
    result = particles.render(tmp_path / "lonely.awp", tmp_path / "out", frames=1,
                              resolution=32)
    assert result.warnings == ["texture not found: gone.png"]


# --- picking an effect in an archive ---------------------------------------------

def test_an_effect_is_picked_by_its_whole_name_in_the_archive(tmp_path):
    archive = _zip(tmp_path / "pack.zip", {"a/fire.awp": effect_json(count=1),
                                           "b/fire.awp": effect_json(count=7),
                                           "smoke.awp": effect_json(count=2)})
    for member, count in (("a/fire.awp", 1), ("b/fire.awp", 7), ("b\\fire.awp", 7)):
        source = particles.open_effect(archive, member)
        assert source.member == member.replace("\\", "/")
        assert (source.effect.name, source.effect.layers[0].num) == ("fire", count)
    # a name two folders share does not pick the first of them
    with pytest.raises(AwpError, match="2 effects are named 'fire'; give the folder too"):
        particles.open_effect(archive, "fire")
    with pytest.raises(AwpError, match="2 effects are named 'b/fire'"):
        particles.open_effect(archive, "b/fire")
    assert particles.open_effect(archive, "Smoke").member == "smoke.awp"


def test_without_a_name_the_effect_named_like_the_archive_is_used(tmp_path):
    files = {"a.awp": effect_json(count=1), "fx/Pack.awp": effect_json(count=5)}
    source = particles.open_effect(_zip(tmp_path / "pack.zip", files))
    assert (source.member, source.effect.layers[0].num) == ("fx/Pack.awp", 5)
    # none is named like it: the first is not taken for it
    with pytest.raises(AwpError, match=r"holds 2 effects; pick one with --effect"):
        particles.open_effect(_zip(tmp_path / "other.zip", files))
    only = particles.open_effect(_zip(tmp_path / "one.zip", {"fx/b.awp": effect_json()}))
    assert only.member == "fx/b.awp"


# --- files that are damaged -------------------------------------------------------

def _damaged(path, member: str):
    """Spoil the bytes of one stored member of an archive, so that its checksum is wrong."""
    with zipfile.ZipFile(path) as zf:
        info = zf.getinfo(member)
    raw = bytearray(path.read_bytes())
    name_length, extra_length = struct.unpack_from("<HH", raw, info.header_offset + 26)
    start = info.header_offset + 30 + name_length + extra_length
    raw[start + info.file_size // 2] ^= 0xFF
    path.write_bytes(bytes(raw))


def _huge_png(width: int, height: int) -> bytes:
    """A PNG that only says how large it is: nothing of it is ever decoded."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IEND", b"")


def test_a_damaged_effect_in_an_archive_is_an_effect_error(tmp_path):
    archive = _zip(tmp_path / "boom.zip", {"boom.awp": effect_json()})
    _damaged(archive, "boom.awp")
    with pytest.raises(AwpError):
        particles.open_effect(archive)
    with pytest.raises(AwpError):
        particles.render(archive, tmp_path / "out", frames=1, resolution=32)
    assert not (tmp_path / "out").exists()


def test_an_effect_file_that_is_not_one_is_an_effect_error(tmp_path):
    for name, content in (("empty.awp", b""), ("picture.awp", _png((1, 2, 3, 255))),
                          ("list.awp", b"[1, 2]"), ("half.awp", b'{"animationDatas": [{')):
        (tmp_path / name).write_bytes(content)
        with pytest.raises(AwpError):
            particles.render(tmp_path / name, tmp_path / "out", frames=1, resolution=32)
    with pytest.raises(AwpError):
        particles.open_effect(tmp_path / "nowhere.awp")
    assert not (tmp_path / "out").exists()


def test_a_texture_that_cannot_be_read_is_a_warning_and_a_soft_dot(tmp_path):
    archive = _zip(tmp_path / "boom.zip", {"boom.awp": effect_json(),
                                           "spark.png": _png((255, 0, 0, 255))})
    _damaged(archive, "spark.png")
    result = particles.render(archive, tmp_path / "zip", frames=2, resolution=32)
    assert len(result.frames) == 2
    assert len(result.warnings) == 1
    assert result.warnings[0].startswith("texture cannot be read: spark.png (spark.png: ")

    (tmp_path / "boom.awp").write_text(effect_json(lifetime=5.0))
    (tmp_path / "spark.png").write_bytes(b"this is no picture")
    result = particles.render(tmp_path / "boom.awp", tmp_path / "loose", frames=1,
                              resolution=32, elevation=0.0)
    assert result.warnings[0].startswith("texture cannot be read: spark.png (")
    with Image.open(result.frames[0]) as frame:           # the stand-in is drawn white
        pixels = np.asarray(frame.convert("RGBA"))
    assert pixels[:, :, 3].max() > 0
    assert (pixels[pixels[:, :, 3] > 0][:, :3] == 255).all()


def test_a_texture_too_large_to_hold_is_not_decoded(tmp_path, monkeypatch):
    (tmp_path / "boom.awp").write_text(effect_json())
    # far too large for anything: only its first bytes are read to find that out
    (tmp_path / "spark.png").write_bytes(_huge_png(20000, 20000))
    source = particles.open_effect(tmp_path / "boom.awp")
    assert source.find_texture("spark.png") is None
    assert "spark.png" in source.unreadable
    result = particles.render(tmp_path / "boom.awp", tmp_path / "out", frames=1, resolution=32)
    assert result.warnings[0].startswith("texture cannot be read: spark.png (")
    # and one that is only larger than is asked for here
    (tmp_path / "spark.png").write_bytes(_png((0, 0, 255, 255)))
    monkeypatch.setattr(particles, "MAX_TEXTURE_PIXELS", 63)
    source = particles.open_effect(tmp_path / "boom.awp")
    assert source.find_texture("spark.png") is None
    assert "8 x 8 pixels is too large" in source.unreadable["spark.png"]
    monkeypatch.setattr(particles, "MAX_TEXTURE_PIXELS", 64)
    assert source.find_texture("spark.png").size == (8, 8) and source.unreadable == {}


# --- options are checked before anything is written -------------------------------

@pytest.mark.parametrize("options", [
    {"crop": True, "padding": -300}, {"padding": 1.5}, {"padding": "4"}, {"frames": 0},
    {"frames": 5000}, {"resolution": 2}, {"margin": 0}, {"sheet_columns": 0},
    {"sheet_columns": 2.5}, {"duration": 0}, {"duration": -2}, {"elevation": 120}])
def test_render_refuses_an_option_that_cannot_be_used_before_writing(tmp_path, options):
    (tmp_path / "boom.awp").write_text(effect_json())
    out = tmp_path / "out"
    out.mkdir()
    (out / "boom_0001.png").write_bytes(b"from the run before")
    with pytest.raises(OptionError):
        particles.render(tmp_path / "boom.awp", out, **{"frames": 2, "resolution": 32,
                                                        **options})
    assert [p.name for p in out.iterdir()] == ["boom_0001.png"]      # nothing was touched
    assert (out / "boom_0001.png").read_bytes() == b"from the run before"


def test_render_refuses_more_pixels_than_one_picture_can_hold(tmp_path, monkeypatch):
    (tmp_path / "boom.awp").write_text(effect_json())
    (tmp_path / "spark.png").write_bytes(_png((255, 255, 255, 255)))
    monkeypatch.setattr(animated, "MAX_PIXELS", 4 * 32 * 32)
    for options in ({"animated": "gif"}, {"sheet_columns": 2}):
        with pytest.raises(OptionError, match="5 frames of 32 x 32 pixels"):
            particles.render(tmp_path / "boom.awp", tmp_path / "out", frames=5, resolution=32,
                             **options)
    assert not (tmp_path / "out").exists()
    # as many as fit are fine, and the frames alone have no such limit
    result = particles.render(tmp_path / "boom.awp", tmp_path / "out", frames=4, resolution=32,
                              animated="gif", sheet_columns=2)
    assert result.animated.is_file() and result.sheet.is_file() and result.warnings == []
    assert len(particles.render(tmp_path / "boom.awp", tmp_path / "out", frames=5,
                                resolution=32).frames) == 5


def test_cropped_frames_that_are_still_too_many_leave_the_frames_and_say_so(tmp_path,
                                                                             monkeypatch):
    (tmp_path / "boom.awp").write_text(effect_json())
    (tmp_path / "spark.png").write_bytes(_png((255, 255, 255, 255)))
    monkeypatch.setattr(animated, "MAX_PIXELS", 16)
    result = particles.render(tmp_path / "boom.awp", tmp_path / "out", frames=3, resolution=32,
                              crop=True, animated="gif", sheet_columns=3)
    assert len(result.frames) == 3 and all(p.is_file() for p in result.frames)
    assert result.animated is None and result.sheet is None
    assert [w.split(":")[0] for w in result.warnings] == ["no sprite sheet was written",
                                                          "no animated picture was written"]


# --- frames are written as they are drawn ------------------------------------------

def test_render_writes_each_frame_as_it_is_drawn(tmp_path):
    (tmp_path / "boom.awp").write_text(effect_json())
    out = tmp_path / "out"
    written = []
    result = particles.render(
        tmp_path / "boom.awp", out, frames=4, resolution=32,
        progress=lambda done, total: written.append((done, len(list(out.glob("boom_*.png"))))))
    assert written == [(1, 1), (2, 2), (3, 3), (4, 4)]
    assert len(result.frames) == 4


def test_a_render_that_is_stopped_leaves_no_frames(tmp_path):
    from awd2gltf.blender import Cancelled

    (tmp_path / "boom.awp").write_text(effect_json())
    out = tmp_path / "out"
    stop = threading.Event()

    def progress(done, total):
        if done == 2:
            stop.set()

    with pytest.raises(Cancelled):
        particles.render(tmp_path / "boom.awp", out, frames=5, resolution=32, cancel=stop,
                         progress=progress)
    assert list(out.iterdir()) == []


# --- how long an effect is drawn for ------------------------------------------------

def _lasting(seconds: float, end: float | None = None) -> str:
    time = {"usesDuration": True, "startTime": one(0.0), "duration": one(seconds)}
    return effect_document(effect_layer("sparks", time=time), end=end)


def test_an_effect_without_an_end_is_drawn_for_as_long_as_its_layers_last(tmp_path):
    (tmp_path / "fx.awp").write_text(_lasting(4.0))
    (tmp_path / "spark.png").write_bytes(_png((255, 255, 255, 255)))
    source = particles.open_effect(tmp_path / "fx.awp")
    assert (source.effect.duration, source.effect.duration_from) == (4.0, "layers")
    result = particles.render(tmp_path / "fx.awp", tmp_path / "out", frames=8, resolution=32)
    assert result.fps == 2.0 and result.warnings == []    # eight frames over four seconds
    # the first seconds of it alone
    result = particles.render(tmp_path / "fx.awp", tmp_path / "out", frames=8, resolution=32,
                              duration=1.0)
    assert result.fps == 8.0


def test_a_very_long_effect_is_drawn_whole_and_says_how_long_it_is(tmp_path):
    (tmp_path / "fx.awp").write_text(_lasting(90.0))
    (tmp_path / "spark.png").write_bytes(_png((255, 255, 255, 255)))
    result = particles.render(tmp_path / "fx.awp", tmp_path / "out", frames=3, resolution=32)
    assert result.warnings == ["the effect names no end; its layers make it 90 seconds long "
                               "(set a duration to draw less of it)"]
    # nothing is said when the length was asked for, or when the effect names its end
    assert particles.render(tmp_path / "fx.awp", tmp_path / "out", frames=3, resolution=32,
                            duration=2.0).warnings == []
    (tmp_path / "fx.awp").write_text(_lasting(90.0, end=60.0))
    assert particles.render(tmp_path / "fx.awp", tmp_path / "out", frames=3,
                            resolution=32).warnings == []


# --- meshes that stand in for a plane -----------------------------------------------

RING_OBJ = "# a flat ring\nv -50 0 -30\nv 50 0 -30\nv 50 0 20\nv -50 0 20\nf 1 2 3 4\n"


def _mesh_effect(url: str = "models/Ring.awd") -> str:
    return effect_document(effect_layer(
        "ring", shape={"id": "ExternalShapeSubParser", "data": {"url": url}}), end=1.0)


def test_the_mesh_of_a_shape_is_found_next_to_the_effect_and_in_its_archive(tmp_path):
    (tmp_path / "fx.awp").write_text(_mesh_effect())
    (tmp_path / "spark.png").write_bytes(_png((255, 255, 255, 255)))
    source = particles.open_effect(tmp_path / "fx.awp")
    assert source.find_shape("models/Ring.awd") is None
    assert source.effect.find_shape == source.find_shape
    result = particles.render(tmp_path / "fx.awp", tmp_path / "out", frames=1, resolution=32)
    assert result.warnings == ["layer 'ring': the mesh models/Ring.awd was not found; each "
                               "particle is drawn as a flat 10 x 10 sprite"]

    (tmp_path / "ring.obj").write_text(RING_OBJ)
    # an OBJ file is read as Away3D reads it, with its z turned round
    assert source.find_shape("models/Ring.awd") == ((-50.0, 0.0, -20.0), (50.0, 0.0, 30.0))
    result = particles.render(tmp_path / "fx.awp", tmp_path / "out", frames=1, resolution=64)
    assert result.warnings == ["layer 'ring': the mesh models/Ring.awd is drawn as a flat "
                               "sprite of its size, not as a mesh"]
    with Image.open(result.frames[0]) as frame:           # a wide sprite, not a square
        left, top, right, bottom = frame.getbbox()
    assert right - left > 1.5 * (bottom - top)

    archive = _zip(tmp_path / "pack.zip", {"fx.awp": _mesh_effect(), "meshes/ring.obj": RING_OBJ,
                                           "spark.png": _png((255, 255, 255, 255))})
    assert particles.open_effect(archive).find_shape("models/Ring.awd") == (
        (-50.0, 0.0, -20.0), (50.0, 0.0, 30.0))


def test_a_mesh_in_an_awd_file_gives_its_size(tmp_path):
    from tests.builders import quad_file

    (tmp_path / "fx.awp").write_text(_mesh_effect("quad.awd"))
    (tmp_path / "quad.awd").write_bytes(quad_file())
    low, high = particles.open_effect(tmp_path / "fx.awp").find_shape("quad.awd")
    assert all(a <= b for a, b in zip(low, high)) and high[0] > low[0]


def test_a_mesh_that_cannot_be_read_counts_as_not_found(tmp_path):
    (tmp_path / "fx.awp").write_text(_mesh_effect())
    (tmp_path / "ring.awd").write_bytes(b"not an awd file at all")
    assert particles.open_effect(tmp_path / "fx.awp").find_shape("models/Ring.awd") is None
    (tmp_path / "ring.obj").write_text("v 1 2\nv one two three\n")
    assert particles.open_effect(tmp_path / "fx.awp").find_shape("models/Ring.awd") is None
    result = particles.render(tmp_path / "fx.awp", tmp_path / "out", frames=1, resolution=32)
    assert any("was not found" in warning for warning in result.warnings)


def test_the_view_of_a_render_can_be_chosen(tmp_path):
    # a square lying on the ground: whole from above, half as high at 30 degrees
    flat = effect_document(effect_layer("floor", rotation=(90, 0, 0)), end=1.0)
    (tmp_path / "fx.awp").write_text(flat)
    (tmp_path / "spark.png").write_bytes(_png((255, 255, 255, 255)))

    def height(**options):
        result = particles.render(tmp_path / "fx.awp", tmp_path / "out", frames=1,
                                  resolution=64, margin=1.0, **options)
        with Image.open(result.frames[0]) as frame:
            box = frame.getbbox()
        return 0 if box is None else box[3] - box[1]

    assert height(elevation=90.0) == 64
    assert height(elevation=30.0) == 32
    assert 44 <= height() <= 46                           # 45 degrees unless told otherwise
    assert height(elevation=0.0) == 0                     # from the front it is edge-on
