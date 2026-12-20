"""Render options and the image post-processing around Blender.

The one test that starts Blender is skipped when Blender is not installed.
"""
import importlib.util
import json
import math
import sys
import types
from pathlib import Path

import pytest
from PIL import Image

from awd2gltf import animated, blender
from awd2gltf.errors import BlenderError, OptionError
from awd2gltf.render import (
    PRESETS,
    RenderOptions,
    check_sheet,
    clean_frames,
    crop_box,
    frame_name,
    points_json,
    render,
    write_sheet,
)
from tests.builders import quad_file


def test_presets_validate_and_accept_overrides():
    for name in PRESETS:
        RenderOptions.preset(name)
    options = RenderOptions.preset("away3d", frames=8, fov=None)
    assert options.shading == "away3d" and options.frames == 8 and options.fov == 30.0


@pytest.mark.parametrize("overrides", [
    {"shading": "toon"}, {"engine": "povray"}, {"frames": 0}, {"resolution": 8},
    {"fov": 0}, {"margin": 0}, {"padding": -1}, {"light_color": "red"},
    {"sheet_columns": 0}, {"degrees": math.inf}, {"origin": "centre"},
    {"animated": "mp4"}, {"fps": 0}, {"fps": 1000}, {"matte": "black"},
])
def test_invalid_options_are_rejected(overrides):
    with pytest.raises(OptionError):
        RenderOptions.preset("studio", **overrides)


def test_unknown_preset_and_option():
    with pytest.raises(OptionError, match="unknown preset"):
        RenderOptions.preset("noir")
    with pytest.raises(OptionError, match="unknown render option"):
        RenderOptions.preset("studio", bloom=True)


def _frame(path, box=None, size=16):
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    if box:
        image.paste((255, 255, 255, 255), box)
    image.save(path)
    return path


def test_crop_box_covers_every_frame_and_marker(tmp_path):
    frames = [_frame(tmp_path / "a.png", (4, 4, 6, 6)), _frame(tmp_path / "b.png", (8, 5, 10, 7))]
    assert crop_box(frames, {}, padding=0) == (4, 4, 10, 7)
    assert crop_box(frames, {}, padding=2) == (2, 2, 12, 9)
    assert crop_box(frames, {"gun": [None, [14.2, 1.5]]}, padding=0) == (4, 1, 16, 7)
    empty = [_frame(tmp_path / "c.png")]
    assert crop_box(empty, {}, padding=4) is None


def test_points_json_moves_markers_into_the_cropped_frame():
    raw = {"frames": [0, 1], "points": {"gun": [[10, 20], None]}}
    data = points_json(raw, (5, 5, 25, 35), (20, 30), "top-left")
    assert data["points"]["gun"] == [[5, 15], None]
    flipped = points_json(raw, (5, 5, 25, 35), (20, 30), "bottom-left")
    assert flipped["points"]["gun"][0] == [5, 14]


def test_write_sheet(tmp_path):
    frames = [_frame(tmp_path / frame_name("ship", i), (i, 0, i + 1, 1), size=4)
              for i in range(1, 6)]
    sheet = write_sheet(frames, tmp_path / "ship_sheet.png", columns=3)
    with Image.open(sheet) as image:
        assert image.size == (12, 8)
    index = json.loads((tmp_path / "ship_sheet.json").read_text())
    assert (index["columns"], index["rows"]) == (3, 2)
    assert index["frames"][4] == {"file": "ship_0005.png", "x": 4, "y": 4, "w": 4, "h": 4}


def test_a_sprite_sheet_too_large_to_put_together_is_refused(tmp_path, monkeypatch):
    check_sheet(64, (512, 512), 8)
    with pytest.raises(OptionError, match="would be 40960 x 40960"):
        check_sheet(100, (4096, 4096), 10)
    frames = [_frame(tmp_path / frame_name("ship", i), (i, 0, i + 1, 1), size=4)
              for i in range(1, 6)]
    monkeypatch.setattr(animated, "MAX_PIXELS", 12 * 8 - 1)
    with pytest.raises(OptionError, match="5 frames of 4 x 4 pixels would be 12 x 8"):
        write_sheet(frames, tmp_path / "ship_sheet.png", columns=3)
    assert not (tmp_path / "ship_sheet.png").exists()
    # more columns than there are frames make it no wider than the frames in one row
    check_sheet(5, (4, 4), 99)
    monkeypatch.setattr(animated, "MAX_PIXELS", 20 * 4 - 1)
    with pytest.raises(OptionError, match="would be 20 x 4"):
        check_sheet(5, (4, 4), 99)


def test_too_many_pixels_for_one_picture_are_refused_with_the_other_options():
    large = {"frames": 2000, "resolution": 4096, "crop": False}
    RenderOptions.preset("studio", **large)               # the frames alone have no limit
    for extra in ({"animated": "gif"}, {"sheet_columns": 10}):
        with pytest.raises(OptionError, match="2000 frames of 4096 x 4096 pixels"):
            RenderOptions.preset("studio", **large, **extra)
        # cropped frames are smaller: how much smaller is not known before they are drawn
        RenderOptions.preset("studio", **{**large, "crop": True}, **extra)
        RenderOptions.preset("studio", frames=36, resolution=512, crop=False, **extra)


def test_clean_frames_only_removes_that_render(tmp_path):
    names = ["ship_0001.png", "ship_0002.png", "ship_sheet.png", "ship_points.json",
             "ship_anim.gif", "ship_anim.png", "ship_anim.webp",
             "shipyard_0001.png", "ship_notes.txt"]
    for name in names:
        (tmp_path / name).write_bytes(b"")
    clean_frames(tmp_path, "ship")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ship_notes.txt", "shipyard_0001.png"]


def test_find_blender_reports_a_bad_path(tmp_path, monkeypatch):
    with pytest.raises(BlenderError, match="not found"):
        blender.find_blender(tmp_path / "no-blender-here")
    monkeypatch.setenv("BLENDER", str(tmp_path / "missing"))
    with pytest.raises(BlenderError, match="from BLENDER"):
        blender.find_blender()


def test_render_rejects_glb_with_away3d_shading(tmp_path):
    glb = tmp_path / "x.glb"
    glb.write_bytes(b"glTF")
    with pytest.raises(OptionError, match="away3d shading"):
        render(glb, tmp_path / "out", RenderOptions.preset("away3d"))


# --- the camera of the script that runs in Blender ------------------------------

class _Vector(tuple):
    """As much of Blender's ``mathutils.Vector`` as placing the camera uses."""

    def __new__(cls, values):
        return super().__new__(cls, (float(v) for v in values))

    length = property(lambda self: math.sqrt(sum(v * v for v in self)))

    def __add__(self, other):
        return _Vector(a + b for a, b in zip(self, other, strict=True))

    def __sub__(self, other):
        return _Vector(a - b for a, b in zip(self, other, strict=True))

    def __mul__(self, number):
        return _Vector(a * number for a in self)

    def to_track_quat(self, forward, up):
        return types.SimpleNamespace(to_euler=lambda: (0.0, 0.0, 0.0))


class _Lens:
    """A camera as Blender keeps it: a lens and a sensor, which the angle is worked out from.

    Setting ``angle`` sets the lens for the side of the sensor that is fitted
    at that moment, as Blender does.
    """

    def __init__(self):
        self.sensor_fit, self.sensor_width, self.sensor_height, self.lens = "AUTO", 36.0, 24.0, 50.0

    def _sensor(self):
        return self.sensor_height if self.sensor_fit == "VERTICAL" else self.sensor_width

    @property
    def angle(self):
        return 2.0 * math.atan(self._sensor() / (2.0 * self.lens))

    @angle.setter
    def angle(self, value):
        self.lens = self._sensor() / (2.0 * math.tan(value / 2.0))


@pytest.fixture
def turntable(monkeypatch):
    scene = types.SimpleNamespace(
        camera=None, collection=types.SimpleNamespace(
            objects=types.SimpleNamespace(link=lambda ob: None)))
    fake = types.SimpleNamespace(
        context=types.SimpleNamespace(scene=scene),
        data=types.SimpleNamespace(
            cameras=types.SimpleNamespace(new=lambda name: _Lens()),
            objects=types.SimpleNamespace(
                new=lambda name, data: types.SimpleNamespace(data=data, location=None,
                                                             rotation_euler=None))))
    monkeypatch.setitem(sys.modules, "bpy", fake)
    monkeypatch.setitem(sys.modules, "bpy_extras", types.SimpleNamespace())
    monkeypatch.setitem(sys.modules, "bpy_extras.object_utils",
                        types.SimpleNamespace(world_to_camera_view=None))
    monkeypatch.setitem(sys.modules, "mathutils", types.SimpleNamespace(Vector=_Vector))
    path = Path(blender.__file__).parent / "render_turntable.py"
    spec = importlib.util.spec_from_file_location("awd2gltf_turntable_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _camera_job(**values):
    return {"camera_elevation": 30.0, "camera_azimuth": -90.0, "margin": 1.1,
            "orthographic": False, "fov": 35.0, "distance": None, **values}


def test_the_camera_gets_the_field_of_view_that_was_asked_for(turntable):
    camera = turntable.setup_camera(_camera_job(), _Vector((0, 0, 0)), 2.0)
    assert camera.data.sensor_fit == "VERTICAL" and camera.data.type == "PERSP"
    # top to bottom of the frame, which is the side the frames are fitted to
    assert math.degrees(camera.data.angle) == pytest.approx(35.0)
    # so the sphere around the model, 2 units across... fits with the margin around it
    distance = camera.location.length
    assert distance == pytest.approx(2.0 * 1.1 / math.sin(math.radians(17.5)))
    seen = math.asin(2.0 / distance)                      # half of what the sphere takes up
    assert math.tan(seen) / math.tan(math.radians(17.5)) == pytest.approx(0.901, abs=0.001)
    wide = turntable.setup_camera(_camera_job(fov=90.0, margin=1.0), _Vector((1, 2, 3)), 1.0)
    assert math.degrees(wide.data.angle) == pytest.approx(90.0)
    assert (wide.location - _Vector((1, 2, 3))).length == pytest.approx(1.5)   # never too near


def test_an_orthographic_camera_and_a_distance_of_ones_own(turntable):
    flat = turntable.setup_camera(_camera_job(orthographic=True), _Vector((0, 0, 0)), 2.0)
    assert flat.data.type == "ORTHO" and flat.data.sensor_fit == "VERTICAL"
    assert flat.data.ortho_scale == pytest.approx(4.4) and flat.location.length == 8.0
    fixed = turntable.setup_camera(_camera_job(distance=50.0), _Vector((0, 0, 0)), 2.0)
    assert fixed.location.length == pytest.approx(50.0)
    assert math.degrees(fixed.data.angle) == pytest.approx(35.0)


def _blender_or_skip():
    try:
        return blender.find_blender()
    except BlenderError:
        pytest.skip("Blender is not installed")


@pytest.mark.slow
def test_render_turntable_with_blender(tmp_path):
    _blender_or_skip()
    source = tmp_path / "quad.awd"
    source.write_bytes(quad_file(animated=True))
    options = RenderOptions.preset("studio", frames=3, resolution=64, samples=1,
                                   animation="idle", sheet_columns=3, animated="apng", fps=6)
    result = render(source, tmp_path / "out", options)
    assert [p.name for p in result.frames] == [frame_name("quad", i) for i in (1, 2, 3)]
    assert result.sheet is not None and result.sheet.is_file()
    assert result.animated == tmp_path / "out" / "quad_anim.png"
    with Image.open(result.animated) as moving:
        assert moving.n_frames == 3 and moving.size == result.size
    boxes = []
    for frame in result.frames:
        with Image.open(frame) as image:
            assert image.mode == "RGBA"
            boxes.append(image.getbbox())
    # the quad is one-sided, so it may face away from the camera in a frame
    assert any(boxes)


@pytest.mark.slow
def test_blender_frames_a_sphere_as_the_options_say(tmp_path):
    """The camera Blender ends up with has the angle asked for, and the margin is what is left."""
    _blender_or_skip()
    script = tmp_path / "sphere.py"
    script.write_text(
        "import math, sys\n"
        "import bpy\n"
        "from mathutils import Vector\n"
        "folder, out = sys.argv[sys.argv.index('--') + 1:]\n"
        "sys.path.insert(0, folder)\n"
        "import render_turntable as rt\n"
        "for ob in list(bpy.data.objects):\n"
        "    bpy.data.objects.remove(ob)\n"
        "bpy.ops.mesh.primitive_uv_sphere_add(radius=1.0, segments=64, ring_count=32)\n"
        "job = {'camera_elevation': 20.0, 'camera_azimuth': 30.0, 'margin': 1.1,\n"
        "       'orthographic': False, 'fov': 35.0, 'distance': None}\n"
        "cam = rt.setup_camera(job, Vector((0.0, 0.0, 0.0)), 1.0)\n"
        "render = bpy.context.scene.render\n"
        "render.resolution_x = render.resolution_y = 256\n"
        "render.resolution_percentage = 100\n"
        "render.film_transparent = True\n"
        "render.engine = 'BLENDER_WORKBENCH'\n"
        "render.image_settings.file_format = 'PNG'\n"
        "render.image_settings.color_mode = 'RGBA'\n"
        "render.filepath = out\n"
        "bpy.ops.render.render(write_still=True)\n"
        "print('CAMERA %.2f' % math.degrees(cam.data.angle_y), flush=True)\n",
        encoding="utf-8")
    lines = []
    picture = tmp_path / "sphere.png"
    blender.run_script(script, [str(Path(blender.__file__).parent), str(picture)],
                       progress=lines.append)
    assert "CAMERA 35.00" in lines, lines[-5:]
    with Image.open(picture) as image:
        left, top, right, bottom = image.getchannel("A").point(
            lambda a: 255 if a > 127 else 0).getbbox()
    # a sphere 1.1 times its radius from the edge of a 35 degree view takes up 90% of it
    assert (right - left) / 256 == pytest.approx(0.90, abs=0.02)
    assert (bottom - top) / 256 == pytest.approx(0.90, abs=0.02)
