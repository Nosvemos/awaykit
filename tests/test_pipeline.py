"""Tests for texture resolution / detection (no decoding, no Blender)."""
from do3d import config, pipeline


def test_safe_output_name_sanitizes_user_basename():
    assert config.safe_output_name("../Fancy Name.glb", "ship") == "Fancy_Name"
    assert config.safe_output_name("", "ship") == "ship"


def test_resolve_atf(tmp_path):
    (tmp_path / "foo.atf").write_bytes(b"x")
    d = [str(tmp_path)]
    assert pipeline._resolve_atf("foo", d) == str(tmp_path / "foo.atf")
    assert pipeline._resolve_atf("foo.atf", d) == str(tmp_path / "foo.atf")  # ext tolerated
    assert pipeline._resolve_atf("missing", d) is None


def test_asset_names_reject_paths(tmp_path):
    import pytest

    d = [str(tmp_path)]
    for bad in ("../foo", "sub/foo", "sub\\foo", "C:foo", "foo\0", ".."):
        with pytest.raises(ValueError, match="texture diffuse"):
            pipeline._resolve_atf(bad, d, "texture diffuse")
        with pytest.raises(ValueError, match="mesh"):
            pipeline.build_inputs(bad)
        with pytest.raises(ValueError, match="overlay"):
            pipeline.build_inputs("cubikon", overlay=bad)
        with pytest.raises(ValueError, match="overlay"):
            pipeline.build_scene_json("cubikon", str(tmp_path), str(tmp_path),
                                      str(tmp_path), str(tmp_path), overlay=bad)


def test_find_texture_prefers_higher_resolution(tmp_path):
    (tmp_path / "ship_diffuse_256.atf").write_bytes(b"x")
    (tmp_path / "ship_diffuse_512.atf").write_bytes(b"x")
    assert pipeline._find_texture(str(tmp_path), "ship", "diffuse").endswith("_512.atf")


def test_detect_textures(tmp_path):
    (tmp_path / "ship_diffuse_512.atf").write_bytes(b"x")
    (tmp_path / "ship_normal_256.atf").write_bytes(b"x")
    assert pipeline.detect_textures("ship", str(tmp_path)) == {
        "diffuse": "ship_diffuse_512", "normal": "ship_normal_256"}


def test_build_scene_with_overlay(tmp_path):
    from tests import synth
    import json
    # Create main awd
    main_geom = synth.geometry_block(3, "main_geom", [1.0, 2.0, 3.0], [0, 0, 0], [])
    main_inst = synth.instance_block(4, "main_inst", [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0], 3)
    main_awd = synth.awd_file(main_geom + main_inst)
    (tmp_path / "main.awd").write_bytes(main_awd)

    # Create overlay awd
    over_geom = synth.geometry_block(3, "over_geom", [4.0, 5.0, 6.0], [0, 0, 0], [])
    over_inst = synth.instance_block(4, "over_inst", [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0], 3)
    over_awd = synth.awd_file(over_geom + over_inst)
    (tmp_path / "over.awd").write_bytes(over_awd)

    # Call build_scene_json
    json_path = pipeline.build_scene_json(
        "main", str(tmp_path), str(tmp_path), str(tmp_path), str(tmp_path),
        overlay="over"
    )

    with open(json_path) as f:
        data = json.load(f)

    # Verify both instances exist
    names = [obj["name"] for obj in data["objects"]]
    assert "main_inst" in names
    assert "over_inst" in names


def test_convert_uses_custom_output_name(tmp_path, monkeypatch):
    from tests import synth
    import json
    import os

    awd = synth.awd_file(
        synth.geometry_block(1, "main_geom", [1.0, 2.0, 3.0], [0, 0, 0], [])
        + synth.instance_block(2, "main_inst",
                               [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0], 1)
    )
    (tmp_path / "main.awd").write_bytes(awd)
    out_dir = tmp_path / "out"
    monkeypatch.setattr(config, "MESHES_DIR", str(tmp_path))
    monkeypatch.setattr(config, "TEXTURES_DIR", str(tmp_path))
    monkeypatch.setattr(config, "OUT_DIR", str(out_dir))

    glb = pipeline.convert("main", run=False, output_name="renamed.glb")

    assert glb == os.path.join(str(out_dir), "renamed", "model", "renamed.glb")
    scene_json = out_dir / "renamed" / "work" / "renamed.scene.json"
    with open(scene_json) as f:
        data = json.load(f)
    assert data["name"] == "renamed"
    assert data["source"] == "main"


def test_convert_with_hidden_objects(tmp_path, monkeypatch):
    from tests import synth
    import json

    awd = synth.awd_file(
        synth.geometry_block(1, "main_geom", [1.0, 2.0, 3.0], [0, 0, 0], [])
        + synth.instance_block(2, "visible_inst", [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0], 1)
        + synth.instance_block(3, "hidden_inst", [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0], 1)
    )
    (tmp_path / "main.awd").write_bytes(awd)
    out_dir = tmp_path / "out"
    monkeypatch.setattr(config, "MESHES_DIR", str(tmp_path))
    monkeypatch.setattr(config, "TEXTURES_DIR", str(tmp_path))
    monkeypatch.setattr(config, "OUT_DIR", str(out_dir))

    pipeline.convert("main", run=False, hide_objects=["hidden_inst"])
    scene_json = out_dir / "main" / "work" / "main.scene.json"
    with open(scene_json) as f:
        data = json.load(f)

    visible_obj = next(o for o in data["objects"] if o["name"] == "visible_inst")
    hidden_obj = next(o for o in data["objects"] if o["name"] == "hidden_inst")
    assert visible_obj["hide"] is False
    assert hidden_obj["hide"] is True


# --- subprocess handling ---------------------------------------------------

def _py(code):
    import sys
    return [sys.executable, "-c", code]


def test_run_cmd_failure_reports_program_and_last_output():
    import subprocess
    import pytest
    lines = []
    code = "import sys\nfor i in range(20): print('line', i)\nprint('fatal: boom')\nsys.exit(3)"
    with pytest.raises(pipeline.ProcessFailedError) as info:
        pipeline.run_cmd(_py(code), progress=lines.append)
    err = info.value
    assert isinstance(err, subprocess.CalledProcessError)  # callers may catch the base
    assert err.returncode == 3
    assert "exited with status 3" in str(err) and "fatal: boom" in str(err)
    # only a short tail is kept, the full log went to progress
    assert "line 0" not in str(err) and lines[0] == "line 0"


def test_run_cmd_without_progress_raises_process_failed():
    import pytest
    with pytest.raises(pipeline.ProcessFailedError) as info:
        pipeline.run_cmd(_py("import sys; sys.exit(2)"))
    assert info.value.returncode == 2


def test_run_cmd_decodes_utf8_output_regardless_of_locale():
    lines = []
    code = ("import sys; sys.stdout.buffer.write("
            "'gemi \\u011f\\u00fc\\u015f \\u2713\\n'.encode('utf-8'))")
    pipeline.run_cmd(_py(code), progress=lines.append)
    assert lines == ["gemi ğüş ✓"]


def test_run_cmd_missing_executable_has_clear_message(tmp_path):
    import pytest
    missing = str(tmp_path / "no such dir" / "blender.exe")
    with pytest.raises(FileNotFoundError, match="executable not found"):
        pipeline.run_cmd([missing, "--version"], progress=lambda _line: None)


def test_run_cmd_cancel_stops_and_reaps_process():
    import threading
    from concurrent.futures import CancelledError
    import pytest
    cancel = threading.Event()
    procs = []
    code = "import time\nfor i in range(200):\n print(i, flush=True)\n time.sleep(0.05)"
    with pytest.raises(CancelledError):
        pipeline.run_cmd(_py(code), progress=lambda _line: cancel.set(),
                         cancel_event=cancel, process_callback=procs.append)
    assert procs[0] is not None and procs[0].poll() is not None
    assert procs[-1] is None  # callback cleared after the run


def test_write_json_atomic_replaces_and_cleans_up(tmp_path):
    import json
    import pytest
    path = tmp_path / "data.json"
    pipeline.write_json_atomic(str(path), {"a": 1})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    with pytest.raises(TypeError):
        pipeline.write_json_atomic(str(path), {"bad": object()})
    # the previous file survives a failed write and no temp files are left
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["data.json"]


def test_convert_drops_stale_build_stamp_when_blender_fails(tmp_path, monkeypatch):
    import json
    import os
    import pytest
    out_dir = tmp_path / "out"
    monkeypatch.setattr(config, "MESHES_DIR", str(tmp_path))
    monkeypatch.setattr(config, "TEXTURES_DIR", str(tmp_path))
    monkeypatch.setattr(config, "OUT_DIR", str(out_dir))

    def fake_scene(mesh_name, meshes_dir, textures_dir, model_out, work, **kwargs):
        os.makedirs(work, exist_ok=True)
        path = os.path.join(work, f"{mesh_name}.scene.json")
        pipeline.write_json_atomic(path, {"bounds_radius": 1.0})
        return path

    def failing_blender(*args, **kwargs):
        raise pipeline.ProcessFailedError(1, ["blender"])

    monkeypatch.setattr(pipeline, "build_scene_json", fake_scene)
    monkeypatch.setattr(pipeline, "run_blender", failing_blender)
    (tmp_path / "main.awd").write_bytes(b"AWD")
    stamp = out_dir / "main" / "work" / "main_build.json"
    stamp.parent.mkdir(parents=True)
    stamp.write_text(json.dumps({"version": config.MODEL_BUILD_VERSION}), encoding="utf-8")

    with pytest.raises(pipeline.ProcessFailedError):
        pipeline.convert("main")
    assert not stamp.exists()


def test_scene_bounds_radius_applies_matrix_and_ignores_partial_triple():
    # scale 2 + translation (100, 0, 0): local x in [-1, 1] -> world [98, 102]
    matrix = [2, 0, 0, 100, 0, 2, 0, 0, 0, 0, 2, 0, 0, 0, 0, 1]
    objects = [{"name": "body", "matrix": matrix,
                "positions": [-1, 0, 0, 1, 0, 0, 999]}]
    assert abs(pipeline._scene_bounds_radius(objects) - 2.0) < 1e-9
    assert isinstance(pipeline._scene_bounds_radius(objects), float)
    assert pipeline._scene_bounds_radius([]) == 0.


# --- packed .blend provenance ---------------------------------------------

def _fake_blender(calls):
    """run_blender/run_cmd stand-ins that create the files Blender would write."""
    import json

    def run_blender(scene_json, out_glb, *args, **kwargs):
        with open(out_glb, "wb") as f:
            f.write(b"glb")

    def run_cmd(cmd, *args, **kwargs):
        with open(cmd[cmd.index("--") + 3], encoding="utf-8") as f:
            cfg = json.load(f)
        calls.append(cfg.get("blend_path"))
        if cfg.get("blend_path"):
            with open(cfg["blend_path"], "wb") as f:
                f.write(b"blend")
    return run_blender, run_cmd


def test_convert_skips_scene_only_pass_when_blend_is_current(tmp_path, monkeypatch):
    from tests import synth

    awd = synth.awd_file(
        synth.geometry_block(1, "main_geom", [1.0, 2.0, 3.0], [0, 0, 0], [])
        + synth.instance_block(2, "main_inst", [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0], 1))
    (tmp_path / "main.awd").write_bytes(awd)
    out_dir = tmp_path / "out"
    monkeypatch.setattr(config, "MESHES_DIR", str(tmp_path))
    monkeypatch.setattr(config, "TEXTURES_DIR", str(tmp_path))
    monkeypatch.setattr(config, "OUT_DIR", str(out_dir))
    calls = []
    run_blender, run_cmd = _fake_blender(calls)
    monkeypatch.setattr(pipeline, "run_blender", run_blender)
    monkeypatch.setattr(pipeline, "run_cmd", run_cmd)
    blend = out_dir / "main" / "model" / "main.blend"

    pipeline.convert("main")
    assert calls == [str(blend)]
    pipeline.convert("main")                       # same inputs: no Blender launch
    assert calls == [str(blend)]
    blend.unlink()                                 # missing file: saved again
    pipeline.convert("main")
    assert calls == [str(blend)] * 2
    pipeline.convert("main", effect_style="source")  # different scene: saved again
    assert calls == [str(blend)] * 3


def test_blend_fingerprint_ignores_post_blender_settings(tmp_path):
    glb = tmp_path / "m.glb"
    glb.write_bytes(b"one")
    cfg = {"resolution": 256, "crop_padding": 4, "stable_crop": True}
    base = pipeline.blend_fingerprint(cfg, str(glb))
    assert pipeline.blend_fingerprint({**cfg, "crop_padding": 9, "frame_start": 0,
                                       "blend_path": "x"}, str(glb)) == base
    assert pipeline.blend_fingerprint({**cfg, "resolution": 512}, str(glb)) != base
    glb.write_bytes(b"two")
    assert pipeline.blend_fingerprint(cfg, str(glb)) != base


def test_convert_rejects_bad_texture_override_before_blender(tmp_path, monkeypatch):
    """A missing --texture override fails before Blender, leaving the previous
    GLB, .blend and their stamps untouched."""
    import os
    import pytest
    from do3d.errors import UserError
    out_dir = tmp_path / "out"
    monkeypatch.setattr(config, "MESHES_DIR", str(tmp_path))
    monkeypatch.setattr(config, "TEXTURES_DIR", str(tmp_path))
    monkeypatch.setattr(config, "FX_DIR", str(tmp_path / "fx"))
    monkeypatch.setattr(config, "OUT_DIR", str(out_dir))
    (tmp_path / "main.awd").write_bytes(b"AWD")
    calls = []
    monkeypatch.setattr(pipeline, "run_blender", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(pipeline, "run_cmd", lambda *a, **k: calls.append(a))
    model = out_dir / "main" / "model"
    work = out_dir / "main" / "work"
    model.mkdir(parents=True)
    work.mkdir(parents=True)
    (model / "main.glb").write_bytes(b"good glb")
    (work / "main_build.json").write_text("{}", encoding="utf-8")

    with pytest.raises(UserError, match="Missing diffuse ATF: nope"):
        pipeline.convert("main", textures={"diffuse": "nope"})
    assert calls == []
    assert (model / "main.glb").read_bytes() == b"good glb"
    assert (work / "main_build.json").read_text(encoding="utf-8") == "{}"
    assert not os.path.exists(work / "main_blend.json")


def test_decode_textures_raises_for_unresolvable_override(tmp_path):
    import pytest
    from do3d.errors import UserError
    with pytest.raises(UserError, match="Missing glow ATF: nope"):
        pipeline.decode_textures("main", str(tmp_path), str(tmp_path / "model"),
                                 overrides={"glow": "nope"})


def test_convert_missing_mesh_is_a_user_error(tmp_path, monkeypatch):
    import os
    import pytest
    from do3d.errors import UserError
    monkeypatch.setattr(config, "MESHES_DIR", str(tmp_path))
    monkeypatch.setattr(config, "OUT_DIR", str(tmp_path / "out"))
    expected = os.path.join(str(tmp_path), "nosuchmesh.awd")
    with pytest.raises(UserError) as info:
        pipeline.convert("nosuchmesh")
    assert str(info.value) == f"not found: {expected}"
    assert not os.path.exists(tmp_path / "out" / "nosuchmesh")
