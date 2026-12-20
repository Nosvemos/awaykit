"""The command line, called in-process through ``main``."""
import json
import subprocess
import sys

import pytest
from PIL import Image

from awd2gltf import __version__
from awd2gltf.cli import main
from tests.builders import arm_file, atf_raw_file, dxt1_block, effect_json, quad_file, text_file


@pytest.fixture
def workdir(tmp_path):
    (tmp_path / "quad.awd").write_bytes(quad_file(animated=True))
    (tmp_path / "flat.awd").write_bytes(quad_file("flat"))
    return tmp_path


def test_version(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_module_entry_point():
    out = subprocess.run([sys.executable, "-m", "awd2gltf", "--help"], capture_output=True,
                         text=True, check=True, env={"PYTHONPATH": "src", **_env()}).stdout
    for command in ("convert", "render", "particles", "textures", "info", "ui", "doctor"):
        assert command in out


def _env():
    import os
    return {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}


def test_convert_one_file(workdir, capsys):
    assert main(["convert", str(workdir / "quad.awd")]) == 0
    assert (workdir / "quad.glb").is_file()
    assert "quad.glb" in capsys.readouterr().out


def test_convert_folder_to_obj_as_json(workdir, capsys):
    out = workdir / "out"
    assert main(["convert", str(workdir), "-o", str(out), "-f", "obj", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert {r["format"] for r in payload["results"]} == {"obj"}
    assert payload["failures"] == []
    assert sorted(p.name for p in out.glob("*.obj")) == ["flat.obj", "quad.obj"]


def test_convert_options_reach_the_model(workdir, capsys):
    assert main(["convert", str(workdir / "quad.awd"), "--no-animations", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["animations"] == []


def test_convert_shaping_options(workdir, capsys):
    out = workdir / "shaped.gltf"
    assert main(["convert", str(workdir / "quad.awd"), "-o", str(out), "--scale", "2",
                 "--origin", "base", "--recompute-normals", "--double-sided", "--unlit",
                 "--max-texture-size", "256"]) == 0
    capsys.readouterr()
    document = json.loads(out.read_text())
    assert document["extensionsUsed"] == ["KHR_materials_unlit"]
    assert document["materials"][0]["doubleSided"] is True
    position = document["accessors"][document["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
    assert position["max"][:2] == [2, 2]
    # the model stands on the origin: its lower left corner is half a width to the left
    assert document["nodes"][0]["matrix"][12:14] == [-1, 0]


@pytest.mark.parametrize(("argv", "message"), [
    (["--scale", "0"], "scale must be a number above 0"),
    (["--max-texture-size", "-4"], "max texture size cannot be negative"),
])
def test_options_out_of_range_are_usage_errors(workdir, capsys, argv, message):
    # said once, before any file is read, however many inputs there are
    assert main(["convert", str(workdir), *argv]) == 2
    assert capsys.readouterr().err.strip() == f"error: {message}"


def test_convert_keeps_going_after_a_bad_file(workdir, capsys):
    (workdir / "bad.awd").write_bytes(b"AWD but not really")
    assert main(["convert", str(workdir), "-o", str(workdir / "out")]) == 1
    captured = capsys.readouterr()
    assert "bad.awd" in captured.err
    assert "2 done, 1 failed" in captured.out


@pytest.mark.parametrize("argv", [
    ["convert", "x.awd", "--texture", "diffuse"],
    ["convert", "x.awd", "--texture", "sparkle=a.png"],
    ["info", "does-not-exist.awd"],
    ["render", "x.awd", "--frames", "0"],
])
def test_usage_errors_exit_with_2(argv, capsys):
    assert main(argv) == 2
    assert capsys.readouterr().err.startswith("error:")


@pytest.mark.parametrize("argv", [[], ["--origin", "bottom-left"]])
def test_render_origin_is_not_the_model_origin(argv):
    """``render --origin`` picks a corner for the marker coordinates."""
    from awd2gltf.cli import _convert_options, build_parser

    args = build_parser().parse_args(["render", "model.awd", *argv])
    assert _convert_options(args).origin == "keep"
    args = build_parser().parse_args(["convert", "model.awd", "--origin", "base"])
    assert _convert_options(args).origin == "base"


def test_info_shows_skeletons(tmp_path, capsys):
    (tmp_path / "arm.awd").write_bytes(arm_file())
    assert main(["info", str(tmp_path / "arm.awd")]) == 0
    out = capsys.readouterr().out
    assert "skeleton rig: 2 joints" in out and "skinned" in out
    assert "wave: skeleton, 3 frames, 0.30s" in out


def test_converts_text_files(tmp_path, capsys):
    (tmp_path / "old.awd").write_bytes(text_file())
    assert main(["convert", str(tmp_path / "old.awd")]) == 0
    assert (tmp_path / "old.glb").is_file()


def test_info_text_and_json(workdir, capsys):
    assert main(["info", str(workdir / "quad.awd")]) == 0
    text = capsys.readouterr().out
    assert "4 vertices, 2 triangles" in text and "idle: vertex, 3 frames" in text
    assert main(["info", str(workdir / "quad.awd"), "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["type"] == "awd" and info["version"] == "2.1"
    assert info["animations"][0]["frames"] == 3


def test_textures_command(tmp_path, capsys):
    (tmp_path / "red.atf").write_bytes(atf_raw_file(3, 4, 4, dxt1_block(0xF800, 0, [0] * 16)))
    assert main(["textures", str(tmp_path), "-o", str(tmp_path / "png")]) == 0
    assert (tmp_path / "png" / "red.png").is_file()


def test_particles_command(tmp_path, capsys):
    (tmp_path / "boom.awp").write_text(effect_json(velocity=(90, 0, 0)))
    out = tmp_path / "frames"
    assert main(["particles", str(tmp_path / "boom.awp"), "-o", str(out), "--frames", "2",
                 "--resolution", "32", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["frames"] == 2 and payload["animated"] is None
    assert (out / "boom_0001.png").is_file()
    assert main(["particles", str(tmp_path / "boom.awp"), "-o", str(out), "--frames", "3",
                 "--resolution", "32", "--animated", "apng", "--fps", "15", "--no-loop",
                 "--matte", "#101010", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["animated"] == str(out / "boom_anim.png")
    with Image.open(out / "boom_anim.png") as moving:
        assert moving.n_frames == 3 and moving.info["loop"] == 1
    assert main(["particles", str(tmp_path / "boom.awp"), "--animated", "gif", "--fps", "0"]) == 2
    assert capsys.readouterr().err.startswith("error: fps")


def test_particles_command_draws_a_part_from_another_height(tmp_path, capsys):
    (tmp_path / "boom.awp").write_text(effect_json(velocity=(90, 0, 0)))
    out = tmp_path / "frames"
    base = ["particles", str(tmp_path / "boom.awp"), "-o", str(out), "--frames", "4",
            "--resolution", "32", "--animated", "apng", "--json"]
    assert main(base) == 0
    capsys.readouterr()
    front = (out / "boom_0004.png").read_bytes()
    with Image.open(out / "boom_anim.png") as moving:
        whole = moving.info["duration"]
    assert main([*base, "--duration", "0.25", "--elevation", "0"]) == 0
    capsys.readouterr()
    assert (out / "boom_0004.png").read_bytes() != front
    with Image.open(out / "boom_anim.png") as moving:
        assert moving.info["duration"] < whole          # a quarter of a second in four frames
    for wrong in (["--duration", "0"], ["--duration", "nan"], ["--elevation", "91"]):
        with pytest.raises(SystemExit):
            main([*base, *wrong])
        assert "is not a number from" in capsys.readouterr().err


def test_render_takes_the_animated_options():
    from awd2gltf.cli import _render_options, build_parser

    options = _render_options(build_parser().parse_args(["render", "model.awd"]))
    assert options.animated is None and options.fps == 12.0 and options.loop
    options = _render_options(build_parser().parse_args([
        "render", "model.awd", "--animated", "webp", "--fps", "24", "--no-loop",
        "--matte", "#ffffff"]))
    assert (options.animated, options.fps, options.loop, options.matte) == \
        ("webp", 24.0, False, "#ffffff")
    with pytest.raises(SystemExit):
        build_parser().parse_args(["render", "model.awd", "--animated", "mp4"])


def test_doctor_runs(capsys):
    assert main(["doctor"]) in (0, 1)
    assert "awd2gltf" in capsys.readouterr().out


@pytest.mark.parametrize(("value", "expected"), [
    ("none", None), ("NONE", None), ("city.exr", "city.exr"), ("sky.exr", "<file>"),
])
def test_render_hdri_option(tmp_path, monkeypatch, value, expected):
    from awd2gltf.cli import _render_options, build_parser

    monkeypatch.chdir(tmp_path)
    (tmp_path / "sky.exr").write_bytes(b"x")
    args = build_parser().parse_args(["render", "model.awd", "--hdri", value])
    hdri = _render_options(args).hdri
    if expected == "<file>":   # a local file is passed to Blender as an absolute path
        assert hdri == str((tmp_path / "sky.exr").resolve())
    else:
        assert hdri == expected   # otherwise a Blender studio light name


def test_info_names_the_particle_nodes_it_does_not_simulate(tmp_path, capsys):
    effect = json.loads(effect_json())
    effect["animationDatas"][0]["data"]["nodes"].append(
        {"id": "ParticleWarpNodeSubParser", "data": {}})
    (tmp_path / "boom.awp").write_text(json.dumps(effect))
    assert main(["info", str(tmp_path / "boom.awp")]) == 0
    assert "      not simulated: ParticleWarpNodeSubParser" in capsys.readouterr().out
    (tmp_path / "plain.awp").write_text(effect_json())
    assert main(["info", str(tmp_path / "plain.awp")]) == 0
    assert "not simulated" not in capsys.readouterr().out


def test_textures_command_takes_cube_maps_and_mip_levels(tmp_path, capsys):
    from PIL import Image

    from tests.builders import atf_blocks_file
    red, blue = dxt1_block(0xF800, 0, [0] * 16), dxt1_block(0x001F, 0, [0] * 16)
    faces = [[red, b"", b""]] * 6
    (tmp_path / "sky.atf").write_bytes(atf_blocks_file(3, 4, 4, faces, cube=True))
    (tmp_path / "wall.atf").write_bytes(
        atf_blocks_file(3, 8, 8, [[red * 4, b"", b""], [blue, b"", b""]]))
    out = tmp_path / "png"
    assert main(["textures", str(tmp_path / "sky.atf"), "-o", str(out), "--json"]) == 0
    item = json.loads(capsys.readouterr().out)
    assert [name.rsplit("_", 1)[-1] for name in item["faces"]] == [
        f"{face}.png" for face in ("negx", "posx", "negy", "posy", "negz", "posz")]
    assert (out / "sky_posz.png").is_file() and not (out / "sky.png").exists()
    assert main(["textures", str(tmp_path / "sky.atf"), "-o", str(out), "--cross"]) == 0
    assert "(16x12)" in capsys.readouterr().out
    assert main(["textures", str(tmp_path / "wall.atf"), "-o", str(out), "--mip", "1"]) == 0
    with Image.open(out / "wall.png") as image:
        assert image.size == (4, 4) and image.getpixel((0, 0))[:3] == (0, 0, 255)
    assert main(["textures", str(tmp_path / "wall.atf"), "-o", str(out), "--mip", "5"]) == 1
    assert "no mip level 5" in capsys.readouterr().err


# --- inputs of one name, numbers out of range, failures in a batch ---------------

def test_inputs_of_one_name_are_all_kept_in_one_output_folder(tmp_path, capsys):
    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "ship.awd").write_bytes(quad_file("ship"))
    out = tmp_path / "out"
    assert main(["convert", "-r", str(tmp_path / "a"), str(tmp_path / "b"), "-o", str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["ship.glb", "ship_2.glb"]
    assert "ship_2" in capsys.readouterr().err


def test_textures_of_one_name_are_all_kept(tmp_path, capsys):
    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "panel.atf").write_bytes(
            atf_raw_file(3, 4, 4, dxt1_block(0xF800, 0x001F, [0] * 16)))
    out = tmp_path / "out"
    assert main(["textures", "-r", str(tmp_path / "a"), str(tmp_path / "b"),
                 "-o", str(out), "-q"]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["panel.png", "panel_2.png"]


def test_an_effect_and_an_archive_of_one_name_draw_into_two_folders(tmp_path, capsys):
    import zipfile

    (tmp_path / "spark.awp").write_text(effect_json())
    with zipfile.ZipFile(tmp_path / "spark.zip", "w") as archive:
        archive.writestr("spark.awp", effect_json())
    assert main(["particles", str(tmp_path), "--frames", "2", "--resolution", "16", "-q"]) == 0
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_dir()) == \
        ["spark_2_frames", "spark_frames"]


@pytest.mark.parametrize("arguments", [
    ["particles", "x.awp", "--frames", "0"],
    ["particles", "x.awp", "--frames", "100000"],
    ["particles", "x.awp", "--resolution", "8"],
    ["particles", "x.awp", "--margin", "nan"],
    ["particles", "x.awp", "--margin", "inf"],
    ["particles", "x.awp", "--padding", "-1"],
    ["particles", "x.awp", "--sheet-columns", "0"],
    ["textures", "x.atf", "--mip", "-1"],
    ["ui", "--port", "70000"],
    ["ui", "--port", "many"],
])
def test_numbers_out_of_range_are_usage_errors(arguments, capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(arguments)
    assert exit_info.value.code == 2
    assert "error" in capsys.readouterr().err


def test_effect_names_an_effect_of_an_archive_only(tmp_path, capsys):
    (tmp_path / "boom.awp").write_text(effect_json())
    assert main(["particles", str(tmp_path / "boom.awp"), "--effect", "other"]) == 2
    assert ".zip" in capsys.readouterr().err


def test_open_needs_a_model(tmp_path, capsys):
    assert main(["open", str(tmp_path)]) == 2
    assert "no input files" in capsys.readouterr().err


def test_info_as_json_reports_a_failure_as_json(tmp_path, capsys):
    (tmp_path / "bad.awd").write_bytes(b"not a model at all")
    assert main(["info", str(tmp_path / "bad.awd"), "--json"]) == 1
    answer = json.loads(capsys.readouterr().out)
    assert "not an AWD file" in answer["error"]


def test_an_output_that_cannot_be_written_fails_that_file_only(workdir, capsys):
    (workdir / "taken").write_text("a file where the output folder should be")
    assert main(["convert", str(workdir), "-o", str(workdir / "taken"), "--json"]) == 1
    answer = json.loads(capsys.readouterr().out)
    assert answer["results"] == [] and len(answer["failures"]) == 2
    assert all(failure["error"] for failure in answer["failures"])


def test_textures_command_keeps_cube_faces_apart_from_other_inputs(tmp_path, capsys):
    """`sky.atf` writes `sky_negx.png`; so would a texture that is called `sky_negx.atf`."""
    from PIL import Image

    from tests.builders import atf_blocks_file
    red, blue = dxt1_block(0xF800, 0, [0] * 16), dxt1_block(0x001F, 0, [0] * 16)
    for folder, colour in (("a", red), ("b", blue)):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "sky.atf").write_bytes(
            atf_blocks_file(3, 4, 4, [[colour, b"", b""]] * 6, cube=True))
    (tmp_path / "sky_negx.atf").write_bytes(atf_blocks_file(3, 4, 4, [[blue, b"", b""]]))
    out = tmp_path / "out"
    inputs = [str(tmp_path / "a" / "sky.atf"), str(tmp_path / "sky_negx.atf"),
              str(tmp_path / "b" / "sky.atf")]
    assert main(["textures", *inputs, "-o", str(out)]) == 0
    printed = capsys.readouterr()
    assert printed.err.count("so this one becomes") == 2

    def colour(name: str) -> tuple:
        with Image.open(out / name) as image:
            return image.getpixel((0, 0))[:3]

    # the first cube map keeps its names, the plain texture and the second cube map move
    assert colour("sky_negx.png") == (255, 0, 0)
    assert colour("sky_negx_2.png") == (0, 0, 255)
    assert colour("sky_2_negx.png") == (0, 0, 255)
    assert len(list(out.iterdir())) == 13
