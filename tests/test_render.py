"""Tests for the stable-crop / coordinate-adjustment logic in do3d.render.

Imports do3d.render (which pulls in pipeline + PIL but NOT bpy), so it runs in CI.
"""
from PIL import Image

from do3d.render import stable_crop


def _frame(path, size=32, box=(8, 8, 20, 16)):
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    for y in range(box[1], box[3]):
        for x in range(box[0], box[2]):
            im.putpixel((x, y), (200, 200, 200, 255))
    im.save(path)


def _raw(tmp):
    names = ["m_1.png", "m_2.png"]
    for n in names:
        _frame(tmp / n)
    return {"resolution": 32, "frames": names,
            "points": {"engine_0": [[10, 10], [10, 10]],
                       "laserpoint_x": [[10, 10], None]}}


def test_stable_crop_top_left(tmp_path):
    coords, meta = stable_crop(str(tmp_path), _raw(tmp_path), 0, "TOP_LEFT")
    assert meta["crop"] == [8, 8, 20, 16]
    assert meta["size"] == [12, 8]
    # point at (10,10) -> relative to crop origin (8,8) = (2,2)
    assert coords["engine_0"] == [[2, 2], [2, 2]]
    # off-screen frame becomes the "OFF" sentinel
    assert coords["laserpoint_x"] == [[2, 2], "OFF"]
    # frames physically cropped
    assert Image.open(tmp_path / "m_1.png").size == (12, 8)


def test_stable_crop_bottom_left_flips_y(tmp_path):
    coords, _ = stable_crop(str(tmp_path), _raw(tmp_path), 0, "BOTTOM_LEFT")
    # crop height 8 -> y' = (8-1) - 2 = 5
    assert coords["engine_0"] == [[2, 5], [2, 5]]


def test_stable_crop_padding(tmp_path):
    _, meta = stable_crop(str(tmp_path), _raw(tmp_path), 3, "TOP_LEFT")
    # padding expands the crop but stays clamped within the 32px frame
    assert meta["crop"] == [5, 5, 23, 19]


def test_stable_crop_with_align_box(tmp_path):
    align_box = [6, 6, 22, 18]
    coords, meta = stable_crop(str(tmp_path), _raw(tmp_path), 0, "TOP_LEFT", align_box=align_box)
    assert meta["crop"] == align_box
    assert meta["size"] == [16, 12]
    assert coords["engine_0"] == [[4, 4], [4, 4]]
    assert Image.open(tmp_path / "m_1.png").size == (16, 12)


def test_render_args_overrides():
    import argparse
    from do3d.render import overrides_from_args, add_render_args
    parser = argparse.ArgumentParser()
    add_render_args(parser)
    args = parser.parse_args([
        "--no-rotation", "--anim-frame-start", "5", "--anim-frame-end", "15",
        "--sun-color", "#ffcc00", "--world-color", "#00ffcc",
        "--sun-energy", "2.5", "--world-strength", "1.2", "--quality", "high",
        "--profile", "darkorbit", "--cam-tilt", "135", "--cam-pan", "25",
        "--fov", "30", "--sun-tilt", "100", "--sun-pan", "35",
        "--light-quality", "high", "--hero-light", "--no-hdri", "--ortho"
    ])
    ov = overrides_from_args(args)
    assert ov["rotation"] is False
    assert ov["anim_frame_start"] == 5
    assert ov["anim_frame_end"] == 15
    assert ov["sun_color"] == "#ffcc00"
    assert ov["world_color"] == "#00ffcc"
    assert ov["sun_energy"] == 2.5
    assert ov["world_strength"] == 1.2
    assert ov["quality"] == "high"
    assert ov["profile"] == "darkorbit"
    assert ov["cam_tilt"] == 135
    assert ov["cam_pan"] == 25
    assert ov["cam_fov"] == 30
    assert ov["sun_tilt"] == 100
    assert ov["sun_pan"] == 35
    assert ov["light_quality"] == "high"
    assert ov["hero_light"] is True
    assert ov["use_hdri"] is False
    assert ov["cam_ortho"] is True


def test_render_preset_application(tmp_path, monkeypatch):
    import json
    import os
    from do3d import render as render_mod
    from do3d import config

    # Mock pipeline.convert and run_cmd to prevent actual Blender executions
    monkeypatch.setattr(render_mod, "convert", lambda *args, **kwargs: "/mocked.glb")
    monkeypatch.setattr(render_mod, "run_cmd", lambda *args, **kwargs: None)
    # Mock stable_crop to just return a dummy coordinate mapping
    monkeypatch.setattr(render_mod, "stable_crop", lambda *args, **kwargs: ({}, {}))

    # Point OUT_DIR to our isolated temp path
    monkeypatch.setattr(config, "OUT_DIR", str(tmp_path))

    # Create the sprites directory and place a dummy render_raw.json file there
    sprites = config.sprites_dir("dummy", str(tmp_path))
    os.makedirs(sprites, exist_ok=True)
    raw_path = os.path.join(sprites, "dummy_render_raw.json")
    with open(raw_path, "w") as f:
        json.dump({"resolution": 512, "frames": [], "points": {}}, f)

    # Call render with quality override
    render_mod.render("dummy", {"quality": "extra_low"})

    # Read generated render config file from work dir
    work_dir = config.work_dir("dummy", str(tmp_path))
    cfg_path = os.path.join(work_dir, "dummy_render_cfg.json")
    with open(cfg_path) as f:
        cfg = json.load(f)

    # Verify preset was correctly applied: extra_low has res=128, samples=16
    assert cfg["resolution"] == 128
    assert cfg["samples"] == 16
    assert cfg["quality"] == "extra_low"


def test_render_uses_custom_output_name(tmp_path, monkeypatch):
    import json
    import os
    from do3d import render as render_mod
    from do3d import config

    monkeypatch.setattr(render_mod, "convert", lambda *args, **kwargs: "/mocked.glb")
    monkeypatch.setattr(render_mod, "run_cmd", lambda *args, **kwargs: None)
    monkeypatch.setattr(render_mod, "stable_crop", lambda *args, **kwargs: ({}, {}))
    monkeypatch.setattr(config, "OUT_DIR", str(tmp_path))

    sprites = config.sprites_dir("renamed", str(tmp_path))
    os.makedirs(sprites, exist_ok=True)
    with open(os.path.join(sprites, "renamed_render_raw.json"), "w") as f:
        json.dump({"resolution": 128, "frames": [], "points": {}}, f)

    render_mod.render("dummy", {}, output_name="renamed.png")

    work_dir = config.work_dir("renamed", str(tmp_path))
    assert os.path.exists(os.path.join(work_dir, "renamed_render_cfg.json"))
    assert os.path.exists(os.path.join(work_dir, "renamed_meta.json"))


def test_render_resolves_crop_align(tmp_path, monkeypatch):
    import json
    import os
    from do3d import render as render_mod
    from do3d import config

    monkeypatch.setattr(render_mod, "convert", lambda *args, **kwargs: "/mocked.glb")
    monkeypatch.setattr(render_mod, "run_cmd", lambda *args, **kwargs: None)

    meta_dir = tmp_path / "ref_model" / "work"
    os.makedirs(meta_dir, exist_ok=True)
    with open(meta_dir / "ref_model_meta.json", "w") as f:
        json.dump({"crop": [5, 5, 20, 20]}, f)

    monkeypatch.setattr(config, "OUT_DIR", str(tmp_path))

    sprites = config.sprites_dir("dummy", str(tmp_path))
    os.makedirs(sprites, exist_ok=True)
    with open(os.path.join(sprites, "dummy_render_raw.json"), "w") as f:
        json.dump({"resolution": 32, "frames": [], "points": {}}, f)

    called_box = None
    def mock_stable_crop(out_dir, raw, padding, origin, align_box=None,
                         cancel_check=None):
        nonlocal called_box
        called_box = align_box
        return {}, {"crop": align_box or [0, 0, 32, 32], "size": [32, 32]}
    monkeypatch.setattr(render_mod, "stable_crop", mock_stable_crop)

    render_mod.render("dummy", {"crop_align": "ref_model"})
    assert called_box == [5, 5, 20, 20]


def test_render_scales_crop_align_resolutions(tmp_path, monkeypatch):
    import json
    import os
    from do3d import render as render_mod
    from do3d import config

    monkeypatch.setattr(render_mod, "convert", lambda *args, **kwargs: "/mocked.glb")
    monkeypatch.setattr(render_mod, "run_cmd", lambda *args, **kwargs: None)

    meta_dir = tmp_path / "ref_model" / "work"
    os.makedirs(meta_dir, exist_ok=True)
    # reference has resolution 512, crop [100, 100, 400, 400]
    with open(meta_dir / "ref_model_meta.json", "w") as f:
        json.dump({"crop": [100, 100, 400, 400]}, f)
    with open(meta_dir / "ref_model_render_cfg.json", "w") as f:
        json.dump({"resolution": 512}, f)

    monkeypatch.setattr(config, "OUT_DIR", str(tmp_path))

    sprites = config.sprites_dir("dummy", str(tmp_path))
    os.makedirs(sprites, exist_ok=True)
    with open(os.path.join(sprites, "dummy_render_raw.json"), "w") as f:
        json.dump({"resolution": 256, "frames": [], "points": {}}, f)

    called_box = None
    def mock_stable_crop(out_dir, raw, padding, origin, align_box=None,
                         cancel_check=None):
        nonlocal called_box
        called_box = align_box
        return {}, {"crop": align_box or [0, 0, 256, 256], "size": [256, 256]}
    monkeypatch.setattr(render_mod, "stable_crop", mock_stable_crop)

    # current resolution is 256 (scale 0.5)
    render_mod.render("dummy", {"crop_align": "ref_model", "resolution": 256})
    # [100, 100, 400, 400] * 0.5 = [50, 50, 200, 200]
    assert called_box == [50, 50, 200, 200]


def _mock_blender_free(monkeypatch, render_mod, calls=None):
    def fake_convert(*args, **kwargs):
        if calls is not None:
            calls.append(args)
        return "/mocked.glb"
    monkeypatch.setattr(render_mod, "convert", fake_convert)
    monkeypatch.setattr(render_mod, "run_cmd", lambda *args, **kwargs: None)


def _write_raw(sprites, name, raw):
    import json
    import os
    os.makedirs(sprites, exist_ok=True)
    with open(os.path.join(sprites, f"{name}_render_raw.json"), "w") as f:
        json.dump(raw, f)


def test_stable_crop_keeps_point_pixel_inside_crop(tmp_path):
    raw = _raw(tmp_path)
    # point outside the alpha bbox (x 8..20) on the right; bbox edges are exclusive
    raw["points"] = {"engine_0": [[24.6, 10], [24.6, 10]]}
    coords, meta = stable_crop(str(tmp_path), raw, 0, "TOP_LEFT")
    assert meta["crop"] == [8, 8, 26, 16]
    x = coords["engine_0"][0][0]
    assert 0 <= x < meta["size"][0]


def test_render_no_crop_honours_bottom_left_origin(tmp_path, monkeypatch):
    import json
    import os
    from do3d import render as render_mod
    from do3d import config

    _mock_blender_free(monkeypatch, render_mod)
    monkeypatch.setattr(config, "OUT_DIR", str(tmp_path))
    sprites = config.sprites_dir("dummy", str(tmp_path))
    _write_raw(sprites, "dummy", {"resolution": 32, "frames": [],
                                  "points": {"engine_0": [[3, 4], None]}})

    render_mod.render("dummy", {"stable_crop": False, "coord_origin": "BOTTOM_LEFT"})

    with open(os.path.join(sprites, "dummy_Coords.json")) as f:
        coords = json.load(f)
    assert coords == {"engine_0": [[3, 27], "OFF"]}
    assert not os.path.exists(os.path.join(sprites, "dummy_render_raw.json"))


def test_render_rejects_bad_settings_before_building(tmp_path, monkeypatch):
    import pytest
    from do3d import render as render_mod
    from do3d import config

    calls = []
    _mock_blender_free(monkeypatch, render_mod, calls)
    monkeypatch.setattr(config, "OUT_DIR", str(tmp_path))
    for bad, field in (({"frames": 0}, "frames"), ({"frames": 2.5}, "frames"),
                       ({"resolution": "big"}, "resolution"),
                       ({"samples": True}, "samples"),
                       ({"cam_fov": float("nan")}, "cam_fov"),
                       ({"crop_padding": -1}, "crop_padding"),
                       ({"coord_origin": "CENTER"}, "coord_origin"),
                       ({"world_hdri": "../../x.exr"}, "world_hdri"),
                       ({"world_hdri": "C:x.exr"}, "world_hdri")):
        with pytest.raises(ValueError, match=field):
            render_mod.render("dummy", bad)
    assert calls == []  # nothing expensive ran


def test_render_accepts_integral_float_settings(tmp_path, monkeypatch):
    import json
    import os
    from do3d import render as render_mod
    from do3d import config

    _mock_blender_free(monkeypatch, render_mod)
    monkeypatch.setattr(config, "OUT_DIR", str(tmp_path))
    _write_raw(config.sprites_dir("dummy", str(tmp_path)), "dummy",
               {"resolution": 64, "frames": [], "points": {}})
    render_mod.render("dummy", {"frames": 8.0, "resolution": 64})
    cfg_path = os.path.join(config.work_dir("dummy", str(tmp_path)), "dummy_render_cfg.json")
    with open(cfg_path) as f:
        cfg = json.load(f)
    assert cfg["frames"] == 8 and isinstance(cfg["frames"], int)


def test_render_missing_crop_align_reference_fails_early(tmp_path, monkeypatch):
    import pytest
    from do3d import render as render_mod
    from do3d import config

    calls = []
    _mock_blender_free(monkeypatch, render_mod, calls)
    monkeypatch.setattr(config, "OUT_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="crop_align"):
        render_mod.render("dummy", {"crop_align": "nowhere"})
    assert calls == []


def test_render_self_crop_align_scales_from_previous_run(tmp_path, monkeypatch):
    import json
    import os
    from do3d import render as render_mod
    from do3d import config

    _mock_blender_free(monkeypatch, render_mod)
    monkeypatch.setattr(config, "OUT_DIR", str(tmp_path))
    work = config.work_dir("dummy", str(tmp_path))
    os.makedirs(work)
    # previous run of the same export at 64px
    with open(os.path.join(work, "dummy_meta.json"), "w") as f:
        json.dump({"crop": [10, 10, 30, 30]}, f)
    with open(os.path.join(work, "dummy_render_cfg.json"), "w") as f:
        json.dump({"resolution": 64}, f)
    _write_raw(config.sprites_dir("dummy", str(tmp_path)), "dummy",
               {"resolution": 32, "frames": [], "points": {}})

    seen = {}

    def fake_crop(out_dir, raw, padding, origin, align_box=None, cancel_check=None):
        seen["box"] = align_box
        return {}, {"crop": align_box, "size": [10, 10]}
    monkeypatch.setattr(render_mod, "stable_crop", fake_crop)

    render_mod.render("dummy", {"crop_align": "dummy", "resolution": 32})
    assert seen["box"] == [5, 5, 15, 15]


def test_render_clears_old_frames_in_bracketed_path(tmp_path, monkeypatch):
    import os
    from do3d import render as render_mod
    from do3d import config

    _mock_blender_free(monkeypatch, render_mod)
    out = tmp_path / "out[1]"
    monkeypatch.setattr(config, "OUT_DIR", str(out))
    sprites = config.sprites_dir("dummy", str(out))
    _write_raw(sprites, "dummy", {"resolution": 32, "frames": [], "points": {}})
    stale = os.path.join(sprites, "dummy_99.png")
    Image.new("RGBA", (2, 2)).save(stale)

    render_mod.render("dummy", {})
    assert not os.path.exists(stale)


def test_render_saves_blend_only_when_scene_inputs_change(tmp_path, monkeypatch):
    import json
    import os
    from do3d import render as render_mod
    from do3d import config

    monkeypatch.setattr(render_mod, "convert", lambda *args, **kwargs: "/mocked.glb")
    monkeypatch.setattr(config, "OUT_DIR", str(tmp_path))
    sprites = config.sprites_dir("dummy", str(tmp_path))
    blend = os.path.join(config.model_dir("dummy", str(tmp_path)), "dummy.blend")
    saved = []

    def fake_blender(cmd, *args, **kwargs):
        with open(cmd[-1], encoding="utf-8") as f:
            cfg = json.load(f)
        saved.append(cfg.get("blend_path"))
        if cfg.get("blend_path"):
            os.makedirs(os.path.dirname(cfg["blend_path"]), exist_ok=True)
            with open(cfg["blend_path"], "wb") as f:
                f.write(b"blend")
        _write_raw(sprites, "dummy", {"resolution": 32, "frames": [], "points": {}})
    monkeypatch.setattr(render_mod, "run_cmd", fake_blender)

    render_mod.render("dummy", {"stable_crop": False})
    render_mod.render("dummy", {"stable_crop": False})           # unchanged scene
    render_mod.render("dummy", {"stable_crop": False, "crop_padding": 9})  # post-only
    render_mod.render("dummy", {"stable_crop": False, "resolution": 128})  # new scene
    assert saved == [blend, None, None, blend]


def test_identical_render_with_hide_objects_reuses_glb(tmp_path, monkeypatch):
    """Per-run build options are recorded in the build stamp; a repeat with
    the same options must not rebuild the GLB, a changed option must."""
    import json
    import os
    from do3d import render as render_mod
    from do3d import config, pipeline

    monkeypatch.setattr(config, "OUT_DIR", str(tmp_path))
    built = []

    def fake_convert(mesh, fx=False, textures=None, clip=None, overlay=None,
                     output_name=None, hide_objects=None, design=None, **_kwargs):
        built.append(list(hide_objects or []))
        model = config.model_dir(output_name, str(tmp_path))
        work = config.work_dir(output_name, str(tmp_path))
        os.makedirs(model, exist_ok=True)
        os.makedirs(work, exist_ok=True)
        glb = os.path.join(model, f"{output_name}.glb")
        with open(glb, "wb") as f:
            f.write(b"glb")
        stamp = {"version": config.MODEL_BUILD_VERSION,
                 **pipeline.build_inputs(mesh, fx=fx, textures=textures, clip=clip,
                                         overlay=overlay, hide_objects=hide_objects,
                                         output_name=output_name, design=design)}
        with open(os.path.join(work, f"{output_name}_build.json"), "w") as f:
            json.dump(stamp, f)
        return glb

    sprites = config.sprites_dir("dummy", str(tmp_path))
    monkeypatch.setattr(render_mod, "convert", fake_convert)
    monkeypatch.setattr(render_mod, "run_cmd", lambda *a, **k: _write_raw(
        sprites, "dummy", {"resolution": 32, "frames": [], "points": {}}))

    render_mod.render("dummy", {"stable_crop": False, "hide_objects": ["engine_0"]})
    render_mod.render("dummy", {"stable_crop": False, "hide_objects": ["engine_0"]})
    assert built == [["engine_0"]]
    render_mod.render("dummy", {"stable_crop": False, "hide_objects": ["engine_1"]})
    assert built == [["engine_0"], ["engine_1"]]
