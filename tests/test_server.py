"""Tests for the web UI server: pure helpers plus a loopback HTTP instance (no assets)."""
import http.client
import json
import os
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

from do3d import config, server


def test_natural_sort_orders_frames_numerically():
    names = ["m_10.png", "m_2.png", "m_1.png"]
    assert sorted(names, key=lambda n: server._natural(n)) == \
        ["m_1.png", "m_2.png", "m_10.png"]


def test_rel_url_maps_under_out():
    p = os.path.join(config.OUT_DIR, "sibelon", "sprites", "sibelon_1.png")
    assert server._rel_url(p) == "/out/sibelon/sprites/sibelon_1.png"


def test_rel_url_percent_encodes_special_characters():
    p = os.path.join(config.OUT_DIR, "my ship", "a#1.png")
    assert server._rel_url(p) == "/out/my%20ship/a%231.png"


def test_api_list_unknown_kind_defaults_to_meshes(tmp_path, monkeypatch):
    # point the meshes dir at an empty tmp dir so this needs no real assets
    monkeypatch.setattr(config, "MESHES_DIR", str(tmp_path))
    out = server.api_list({"kind": ["meshes"]})
    assert out == {"kind": "meshes", "items": []}
    assert server.api_list({"kind": ["bogus"]}) == {"kind": "meshes", "items": []}


def _wait_status(jid, statuses, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = server.api_job({"id": [jid]})["status"]
        if status in statuses:
            return status
        time.sleep(0.01)
    return server.api_job({"id": [jid]})["status"]


def test_jobs_are_queued_serially():
    gate = threading.Event()
    seen = []

    def first(_progress):
        seen.append("first")
        gate.wait(2)
        return {"ok": 1}

    def second(_progress):
        seen.append("second")
        return {"ok": 2}

    jid1 = server._start_job(first)
    jid2 = server._start_job(second)

    for _ in range(100):
        if server.api_job({"id": [jid1]})["status"] == "running":
            break
        time.sleep(0.01)

    queued = server.api_job({"id": [jid2]})
    assert queued["status"] == "queued"
    assert queued["queue_position"] >= 1
    assert seen == ["first"]

    gate.set()
    for _ in range(100):
        if server.api_job({"id": [jid2]})["status"] == "done":
            break
        time.sleep(0.01)

    assert server.api_job({"id": [jid1]})["status"] == "done"
    assert server.api_job({"id": [jid2]})["result"] == {"ok": 2}
    assert seen == ["first", "second"]


def test_worker_survives_a_failing_output_rollback(monkeypatch):
    def broken_restore(_job):
        raise RuntimeError("rollback exploded")

    monkeypatch.setattr(server, "_restore_output_update", broken_restore)

    def fails(_progress):
        raise ValueError("render failed")

    bad = server._start_job(fails)
    assert _wait_status(bad, {"error"}) == "error"
    assert server.api_job({"id": [bad]})["error"] == "render failed"
    good = server._start_job(lambda _progress: {"ok": True})
    assert _wait_status(good, {"done"}) == "done"


def test_finished_history_is_bounded(monkeypatch):
    monkeypatch.setattr(server, "_HISTORY_LIMIT", 3)
    ids = [server._start_job(lambda _p: {"ok": True}) for _ in range(5)]
    for jid in ids:
        _wait_status(jid, {"done"})
    server._start_job(lambda _p: {"ok": True})
    finished = [j for j in server._JOBS.values() if j["status"] in server._FINISHED]
    assert len(finished) <= 4
    assert ids[0] not in server._JOBS


def test_cancel_reports_unknown_and_finished_jobs():
    assert server.api_cancel_job("no-such-job")["status"] == "unknown"
    jid = server._start_job(lambda _p: {"ok": True})
    _wait_status(jid, {"done"})
    result = server.api_cancel_job(jid)
    assert result == {"ok": False, "status": "done", "error": "job is already done"}


def test_shutdown_cancels_running_and_queued_jobs(monkeypatch):
    stopped = []
    monkeypatch.setattr(server.pipeline, "stop_process", stopped.append)
    started = threading.Event()

    def long_running(control):
        control.set_process("fake-process")
        started.set()
        control.cancel_event.wait(3)
        control.check_cancelled()
        return {"ok": True}

    running = server._start_job(long_running)
    assert started.wait(3)
    queued = server._start_job(lambda _p: {"ok": True})
    try:
        server._shutdown_jobs(timeout=3)
        assert server.api_job({"id": [running]})["status"] == "cancelled"
        assert server.api_job({"id": [queued]})["status"] == "cancelled"
        assert stopped == ["fake-process"]
    finally:
        server._QUEUE_PAUSED[0] = False
        server._QUEUE_WAKE.set()


# --- request validation ------------------------------------------------------

@pytest.mark.parametrize("field,value", [
    ("name", "../meshes/x"), ("name", "..\\x"), ("name", "C:secret"),
    ("name", ".."), ("name", ""), ("name", 5), ("overlay", "../../etc/passwd"),
    ("world_hdri", "../../x.exr"), ("crop_align", "C:\\Users\\meta.json"),
    ("textures", {"diffuse": "../secret"}), ("textures", {"bogus": "x"}),
    ("textures", "diffuse"), ("hide_objects", "main"), ("profile_overrides", []),
    ("design", 3),
])
def test_render_body_rejects_unsafe_fields(field, value):
    body = {"name": "sibelon", field: value}
    with pytest.raises(server.RequestError) as exc:
        server._validate_job_body("/api/render", body)
    assert exc.value.status == 400


def test_render_body_accepts_ui_payload_and_cli_crop_paths():
    body = {"name": "sibelon", "fx": False, "design": "", "effect_preset": "auto",
            "textures": {"diffuse": "sibelon_diffuse_512.atf", "glow": "none"},
            "clip": "", "hide_objects": ["engine_1"], "world_hdri": "studio.exr",
            "crop_align": "aegis_full", "profile_overrides": {"cam_fov": 30}}
    server._validate_job_body("/api/render", body)
    server._validate_job_body("/api/render", dict(body, crop_align="C:\\ref\\meta.json"),
                              allow_local_paths=True)


@pytest.mark.parametrize("body", [
    {"name": "boom", "frames": "lots"}, {"name": "boom", "frames": 0},
    {"name": "boom", "resolution": 99999}, {"name": "../boom"},
])
def test_fx_body_rejects_invalid_options(body):
    with pytest.raises(server.RequestError):
        server._validate_job_body("/api/fx", body)


def test_api_info_requires_safe_name():
    for q in ({}, {"name": ["../../x"]}):
        with pytest.raises(server.RequestError) as exc:
            server.api_info(q)
        assert exc.value.status == 400


def test_out_file_stays_under_out_dir(tmp_path, monkeypatch):
    out = tmp_path / "out"
    (out / "m").mkdir(parents=True)
    (out / "m" / "a b.png").write_bytes(b"x")
    monkeypatch.setattr(config, "OUT_DIR", str(out))
    assert server._out_file("/out/m/a%20b.png") == os.path.realpath(out / "m" / "a b.png")
    for bad in ("/out/../secret", "/out/m/../../secret", "/out/%2e%2e/secret",
                "/out/m%5c..%5c..%5csecret", "/out/C:/Windows/win.ini",
                "/out//etc/passwd", "/out/", "/out/m/%ff"):
        assert server._out_file(bad) is None, bad


@pytest.mark.parametrize("host,allowed", [
    ("127.0.0.1:8765", True), ("localhost:8765", True), ("[::1]:8765", True),
    ("LOCALHOST", True), ("evil.example:8765", False), ("evil.com@127.0.0.1", False),
    ("", False),
])
def test_host_check_blocks_dns_rebinding(host, allowed):
    assert server._host_allowed(host) is allowed


# --- HTTP surface ------------------------------------------------------------

@pytest.fixture
def http_server(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    (tmp_path / "secret.txt").write_text("top secret")
    monkeypatch.setattr(config, "OUT_DIR", str(out))
    servers = []

    def start(handler=server.Handler):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        servers.append(httpd)
        return httpd.server_address[1]

    yield start
    for httpd in servers:
        httpd.shutdown()
        httpd.server_close()


def _request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        conn.close()


def _post(port, path, payload, headers=None):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return _request(port, "POST", path, data,
                    {"Content-Type": "application/json", **(headers or {})})


def test_http_out_serves_files_but_blocks_traversal(http_server, tmp_path):
    port = http_server()
    frame = tmp_path / "out" / "ship" / "sprites"
    frame.mkdir(parents=True)
    (frame / "ship 1.png").write_bytes(b"\x89PNG")
    status, headers, data = _request(port, "GET", "/out/ship/sprites/ship%201.png")
    assert (status, data) == (200, b"\x89PNG")
    assert headers["Content-Type"] == "image/png"
    assert headers["Cache-Control"] == "no-cache"
    for path in ("/out/../secret.txt", "/out/%2e%2e/secret.txt",
                 "/out/..%5csecret.txt", "/out/ship"):
        status, _, data = _request(port, "GET", path)
        assert status == 404, path
        assert b"top secret" not in data


def test_http_api_and_page_headers(http_server, monkeypatch):
    monkeypatch.setattr(config, "TEXTURES_DIR", os.devnull)
    monkeypatch.setattr(config, "FX_DIR", os.devnull)
    port = http_server()
    status, headers, data = _request(port, "GET", "/api/textures")
    assert status == 200 and json.loads(data) == {"items": []}
    assert headers["Cache-Control"] == "no-store"
    status, headers, data = _request(port, "GET", "/")
    assert status == 200 and data.startswith(b"<!DOCTYPE html>")
    assert headers["Content-Type"].startswith("text/html")
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]


def test_http_rejects_foreign_host_header(http_server):
    port = http_server()
    status, _, data = _request(port, "GET", "/api/jobs", headers={"Host": "attacker.example"})
    assert status == 403 and "host" in json.loads(data)["error"]


def test_http_post_rejects_cross_site_requests(http_server):
    port = http_server()
    status, _, _ = _post(port, "/api/jobs/clear", {},
                         {"Origin": "http://attacker.example"})
    assert status == 403
    status, _, _ = _request(port, "POST", "/api/jobs/clear", b"{}",
                            {"Content-Type": "text/plain"})
    assert status == 415
    status, _, _ = _post(port, "/api/jobs/clear", {},
                         {"Origin": f"http://127.0.0.1:{port}"})
    assert status == 200


def test_http_post_body_errors_return_json(http_server):
    port = http_server()
    cases = [(b"{not json", 400), (b"[1, 2]", 400), (b'{"id": NaN}', 400)]
    for payload, expected in cases:
        status, headers, data = _post(port, "/api/job/cancel", payload)
        assert status == expected, payload
        assert "error" in json.loads(data)
    status, _, data = _request(port, "POST", "/api/job/cancel", b"",
                               {"Content-Type": "application/json",
                                "Content-Length": str(server.MAX_BODY_BYTES + 1)})
    assert status == 413


def test_http_job_submission_validates_before_queueing(http_server, monkeypatch):
    calls = []
    monkeypatch.setattr(server, "api_render", lambda *a, **k: calls.append(a) or {})
    port = http_server()
    before = len(server._JOBS)
    status, _, data = _post(port, "/api/render", {"name": "../../etc/passwd"})
    assert status == 400 and "name" in json.loads(data)["error"]
    status, _, _ = _post(port, "/api/render",
                         {"name": "ship", "textures": {"diffuse": "..\\..\\x"}})
    assert status == 400
    assert len(server._JOBS) == before and calls == []


def test_http_job_submission_runs_valid_job(http_server, monkeypatch):
    monkeypatch.setattr(server, "api_render",
                        lambda body, progress=None, control=None: {"ok": True,
                                                                    "name": body["name"]})
    port = http_server()
    status, _, data = _post(port, "/api/render", {"name": "ship", "output_name": "ship v2"})
    assert status == 200
    reply = json.loads(data)
    assert reply["output_name"] == "ship_v2"
    assert _wait_status(reply["job"], {"done"}) == "done"
    status, _, data = _post(port, "/api/job/cancel", {"id": reply["job"]})
    assert status == 409
    status, _, _ = _post(port, "/api/job/cancel", {"id": "does-not-exist"})
    assert status == 404


def test_http_info_errors_map_to_client_statuses(http_server, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "MESHES_DIR", str(tmp_path))
    port = http_server()
    assert _request(port, "GET", "/api/info")[0] == 400
    assert _request(port, "GET", "/api/info?name=..%2F..%2Fx")[0] == 400
    assert _request(port, "GET", "/api/info?name=missing")[0] == 404
    (tmp_path / "stub.awd").write_bytes(b"//Generated by Prefab3D 2.143\n")
    status, _headers, data = _request(port, "GET", "/api/info?name=stub")
    assert status == 400 and b"Prefab3D text export" in data


def test_http_unexpected_errors_return_json_500(http_server, monkeypatch, capsys):
    def boom(_q):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(server, "api_textures", boom)
    port = http_server()
    status, headers, data = _request(port, "GET", "/api/textures")
    assert status == 500
    assert json.loads(data) == {"error": "disk on fire"}
    assert "Traceback" not in data.decode()


def test_queue_handler_exposes_only_queue_routes(http_server):
    port = http_server(server.QueueHandler)
    assert _request(port, "GET", "/")[0] == 404
    assert _request(port, "GET", "/api/list")[0] == 404
    assert _request(port, "GET", "/api/jobs")[0] == 200


def test_second_server_on_same_port_fails_clearly():
    from do3d.errors import UserError
    first = server.make_server("127.0.0.1", 0, server.Handler)
    try:
        port = first.server_address[1]
        with pytest.raises(UserError, match=f"port {port} .*already in use"):
            server.make_server("127.0.0.1", port, server.QueueHandler)
    finally:
        first.server_close()


# --- queued mesh jobs keep unrelated outputs and their own caches ------------

def _run_job(endpoint, body, timeout=10.0):
    fn = server.api_convert if endpoint == "/api/convert" else server.api_render
    jid = server._start_job(lambda control: fn(body, control, control=control),
                            endpoint=endpoint, body=body)
    status = _wait_status(jid, {"done", "error", "cancelled"}, timeout)
    return status, server.api_job({"id": [jid]})


def _no_backups_left(out):
    return not [p for p in os.listdir(out) if p.startswith(".darkorbit-output-backup-")]


@pytest.fixture
def mesh_out(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(config, "OUT_DIR", str(out))
    monkeypatch.setattr(config, "MESHES_DIR", str(tmp_path / "meshes"))
    monkeypatch.setattr(config, "TEXTURES_DIR", str(tmp_path / "textures"))
    return out


def _fake_build(calls):
    """Stand-in for pipeline.convert that writes a GLB and a valid build stamp."""
    from do3d import pipeline

    def fake_convert(mesh, fx=False, textures=None, clip=None, overlay=None,
                     output_name=None, hide_objects=None, design=None, **_kwargs):
        calls.append(mesh)
        export = output_name or mesh
        model = config.model_dir(export, config.OUT_DIR)
        work = config.work_dir(export, config.OUT_DIR)
        os.makedirs(model, exist_ok=True)
        os.makedirs(work, exist_ok=True)
        glb = os.path.join(model, f"{export}.glb")
        with open(glb, "wb") as f:
            f.write(b"new glb")
        stamp = {"version": config.MODEL_BUILD_VERSION,
                 **pipeline.build_inputs(mesh, fx=fx, textures=textures, clip=clip,
                                         overlay=overlay, hide_objects=hide_objects,
                                         output_name=export, design=design)}
        with open(os.path.join(work, f"{export}_build.json"), "w") as f:
            json.dump(stamp, f)
        return glb
    return fake_convert


def _fake_blender_render(cmd, *args, **kwargs):
    sprites = cmd[-2]
    export = os.path.basename(os.path.dirname(sprites))
    with open(os.path.join(sprites, f"{export}_render_raw.json"), "w") as f:
        json.dump({"resolution": 32, "frames": [], "points": {}}, f)


def test_queued_convert_keeps_existing_sprites(mesh_out, monkeypatch):
    sprites = mesh_out / "ship" / "sprites"
    sprites.mkdir(parents=True)
    (sprites / "ship_1.png").write_bytes(b"frame")
    (sprites / "ship_Coords.json").write_text("{}")
    monkeypatch.setattr(server.pipeline, "convert", _fake_build([]))
    status, job = _run_job("/api/convert", {"name": "ship"})
    assert status == "done", job
    assert (sprites / "ship_1.png").read_bytes() == b"frame"
    assert (sprites / "ship_Coords.json").exists()
    assert (mesh_out / "ship" / "model" / "ship.glb").read_bytes() == b"new glb"
    assert _no_backups_left(mesh_out)


def test_failed_queued_job_restores_only_what_it_touched(mesh_out, monkeypatch):
    ship = mesh_out / "ship"
    for sub in ("model", "sprites", "work"):
        (ship / sub).mkdir(parents=True)
    (ship / "model" / "ship.glb").write_bytes(b"old glb")
    (ship / "model" / "ship.gltf").write_text("old gltf")
    (ship / "sprites" / "ship_1.png").write_bytes(b"old frame")

    def failing_render(name, overrides, **kwargs):
        (ship / "model" / "ship.glb").write_bytes(b"half-written")
        (ship / "sprites" / "ship_1.png").unlink()
        (ship / "sprites" / "ship_2.png").write_bytes(b"partial")
        (ship / "work" / "new").mkdir()
        (ship / "work" / "new" / "tmp.json").write_text("{}")
        raise RuntimeError("blender crashed")
    monkeypatch.setattr(server.render_mod, "render", failing_render)
    status, job = _run_job("/api/render", {"name": "ship"})
    assert status == "error" and job["error"] == "blender crashed"
    assert (ship / "model" / "ship.glb").read_bytes() == b"old glb"
    assert (ship / "model" / "ship.gltf").read_text() == "old gltf"
    assert (ship / "sprites" / "ship_1.png").read_bytes() == b"old frame"
    assert not (ship / "sprites" / "ship_2.png").exists()
    assert not (ship / "work" / "new").exists()
    assert _no_backups_left(mesh_out)


def test_failed_first_queued_job_removes_its_new_output_folder(mesh_out, monkeypatch):
    def failing_convert(name, **kwargs):
        os.makedirs(config.model_dir(name, config.OUT_DIR))
        raise RuntimeError("boom")
    monkeypatch.setattr(server.pipeline, "convert", failing_convert)
    status, _job = _run_job("/api/convert", {"name": "ship"})
    assert status == "error"
    assert not (mesh_out / "ship").exists()


def test_queued_render_can_crop_align_to_itself(mesh_out, monkeypatch):
    monkeypatch.setattr(server.render_mod, "convert", _fake_build([]))
    monkeypatch.setattr(server.render_mod, "run_cmd", _fake_blender_render)
    status, job = _run_job("/api/render", {"name": "ship"})
    assert status == "done", job
    assert (mesh_out / "ship" / "work" / "ship_meta.json").exists()
    status, job = _run_job("/api/render", {"name": "ship", "crop_align": "ship"})
    assert status == "done", job


def test_queued_renders_reuse_the_glb(mesh_out, monkeypatch):
    builds = []
    monkeypatch.setattr(server.render_mod, "convert", _fake_build(builds))
    monkeypatch.setattr(server.render_mod, "run_cmd", _fake_blender_render)
    status, job = _run_job("/api/render", {"name": "ship"})
    assert status == "done", job
    gltf = mesh_out / "ship" / "model" / "ship.gltf"     # from an earlier convert --gltf
    gltf.write_text("{}")
    status, job = _run_job("/api/render", {"name": "ship"})
    assert status == "done", job
    assert builds == ["ship"]
    assert gltf.exists()


def test_api_list_hides_prefab3d_stubs_and_handles_brackets(tmp_path, monkeypatch):
    meshes = tmp_path / "meshes[1]"
    meshes.mkdir()
    (meshes / "ship.awd").write_bytes(b"AWD\x01")
    (meshes / "stub.awd").write_bytes(b"//Generated by Prefab3D 2.143\n")
    monkeypatch.setattr(config, "MESHES_DIR", str(meshes))
    assert server.api_list({"kind": ["meshes"]})["items"] == ["ship"]


def test_frame_urls_match_only_this_export_in_bracketed_path(tmp_path, monkeypatch):
    out = tmp_path / "out[1]"
    sprites = out / "fx" / "effects" / "boom" / "sprites"
    sprites.mkdir(parents=True)
    for name in ("boom_10.png", "boom_2.png", "boom_big_1.png", "boom_1.png.tmp"):
        (sprites / name).write_bytes(b"")
    monkeypatch.setattr(config, "OUT_DIR", str(out))
    urls = server._frame_urls(str(sprites), "boom")
    assert [u.rsplit("/", 1)[-1] for u in urls] == ["boom_2.png", "boom_10.png"]
