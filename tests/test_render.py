"""Render options and the image post-processing around Blender.

The one test that starts Blender is skipped when Blender is not installed.
"""
import json
import math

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
