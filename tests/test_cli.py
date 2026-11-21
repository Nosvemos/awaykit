"""Tests for the unified CLI argument parser and override mapping."""
import pytest

from do3d import render as render_mod
from do3d.cli import build_parser


def test_subcommand_dispatch():
    ap = build_parser()
    a = ap.parse_args(["info", "sibelon"])
    assert a.command == "info" and a.mesh == "sibelon" and a.func.__name__ == "cmd_info"
    a = ap.parse_args(["convert", "x", "--fx", "--gltf", "--no-blender"])
    assert a.fx and a.gltf and a.no_blender
    a = ap.parse_args(["convert", "x", "--effect-preset", "frost"])
    assert a.effect_preset == "frost"
    a = ap.parse_args(["convert", "x", "--overlay", "addon", "--output-name", "renamed"])
    assert a.overlay == "addon" and a.output_name == "renamed"
    a = ap.parse_args(["list"])
    assert a.what == "all"
    a = ap.parse_args(["fx", "explosion0", "--frames", "12", "--export-name", "boom"])
    assert a.name == "explosion0" and a.frames == 12 and a.output_name == "boom"
    a = ap.parse_args(["render", "m", "--overlay", "addon", "--output-name", "shot"])
    assert a.overlay == "addon" and a.output_name == "shot"
    a = ap.parse_args(["render", "m", "--effect-preset", "legend"])
    assert a.effect_preset == "legend"
    a = ap.parse_args(["ui", "--port", "9001", "--no-browser"])
    assert a.command == "ui" and a.port == 9001 and a.no_browser


def test_command_required():
    with pytest.raises(SystemExit):
        build_parser().parse_args([])


def test_render_overrides_mapping():
    ap = build_parser()
    a = ap.parse_args(["render", "m", "--frames", "8", "--persp",
                       "--no-crop", "--mode", "item", "--hdri", "city.exr",
                       "--profile", "darkorbit", "--camera-model", "orbit",
                       "--light-model", "blender", "--sun-pan", "35"])
    ov = render_mod.overrides_from_args(a)
    assert ov["frames"] == 8
    assert ov["cam_ortho"] is False
    assert ov["stable_crop"] is False
    assert ov["mode"] == "item"
    assert ov["world_hdri"] == "city.exr"
    assert ov["use_hdri"] is True
    assert ov["profile"] == "darkorbit"
    assert ov["camera_model"] == "orbit"
    assert ov["light_model"] == "blender"
    assert ov["sun_pan"] == 35


def test_render_overrides_only_set_flags():
    ap = build_parser()
    a = ap.parse_args(["render", "m"])
    ov = render_mod.overrides_from_args(a)
    assert a.effect_preset == "auto"
    assert ov == {}  # nothing overridden -> all defaults apply


def test_new_log_lines_follows_sliding_server_window():
    from do3d.cli import _new_log_lines
    assert _new_log_lines([], ["a", "b"]) == ["a", "b"]
    assert _new_log_lines(["a", "b"], ["a", "b", "c"]) == ["c"]
    # the server trimmed "a" and appended a repeated "b": it must still print
    assert _new_log_lines(["a", "b", "c"], ["b", "c", "b"]) == ["b"]
    assert _new_log_lines(["a", "b"], ["x", "y"]) == ["x", "y"]


def test_queue_client_normalizes_and_validates_server_url():
    from do3d.queue_client import QueueClient, QueueClientError
    assert QueueClient("127.0.0.1:8766/").server == "http://127.0.0.1:8766"
    assert QueueClient("localhost:9000").server == "http://localhost:9000"
    assert QueueClient("https://host:1/").server == "https://host:1"
    with pytest.raises(QueueClientError, match="invalid queue server URL"):
        QueueClient("ftp://host:1")


def test_queue_client_rejects_non_object_json(monkeypatch):
    import io
    from do3d import queue_client
    from do3d.queue_client import QueueClient, QueueClientError

    class FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(queue_client, "urlopen",
                        lambda request, timeout: FakeResponse(b"[1, 2]"))
    with pytest.raises(QueueClientError, match="unexpected response"):
        QueueClient().jobs()


def test_main_reports_process_failure_without_traceback(monkeypatch, capsys):
    from do3d import cli, pipeline

    def failing(_args):
        raise pipeline.ProcessFailedError(1, ["C:/Blender Foundation/blender.exe", "-b"])
    monkeypatch.setattr(cli, "cmd_info", failing)
    with pytest.raises(SystemExit) as info:
        cli.main(["info", "x"])
    assert info.value.code == 1
    assert "blender.exe exited with status 1" in capsys.readouterr().err


def test_stems_handles_glob_characters_in_directory(tmp_path):
    from do3d.cli import _stems
    directory = tmp_path / "assets[2024]"
    directory.mkdir()
    (directory / "ship.awd").write_bytes(b"")
    assert _stems(str(directory), "*.awd") == ["ship"]
