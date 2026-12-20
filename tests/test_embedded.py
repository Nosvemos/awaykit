"""The server as a desktop application hosts it: no folder at first, and tied to its host."""
import http.client
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from awd2gltf import blender
from awd2gltf import server as server_module
from awd2gltf.errors import BlenderError
from awd2gltf.jobs import CANCELLED, RUNNING
from awd2gltf.server import App, make_server
from tests.test_server import call

SRC = str(Path(__file__).resolve().parents[1] / "src")


@pytest.fixture
def empty_server():
    httpd = make_server(App(None), "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def test_a_server_can_start_with_no_folder(empty_server, workspace):
    status, state = call(empty_server, "GET", "/api/state")
    assert status == 200
    assert state["root"] is None
    assert state["output"] is None
    assert state["switchable"] is True

    status, listing = call(empty_server, "GET", "/api/files")
    assert (status, listing["files"], listing["total"]) == (200, [], 0)

    for path in ("/api/info?path=models/quad.awd", "/api/file?path=@out/quad.glb"):
        status, answer = call(empty_server, "GET", path)
        assert status == 409
        assert answer["error"] == "no folder is open"

    status, here = call(empty_server, "GET", "/api/browse")
    assert status == 200
    assert Path(here["path"]) == Path.home()

    status, opened = call(empty_server, "POST", "/api/open", {"path": str(workspace)})
    assert status == 200
    assert Path(opened["root"]) == workspace
    assert Path(opened["output"]) == workspace / "awd2gltf-out"
    status, listing = call(empty_server, "GET", "/api/files?kind=model")
    assert [f["path"] for f in listing["files"]] == ["models/broken.awd", "models/quad.awd"]


def test_errors_read_well_without_a_folder(empty_server):
    status, answer = call(empty_server, "POST", "/api/open", {"path": "relative/folder"})
    assert status == 400
    assert "full path" in answer["error"]


def test_reveal_shows_a_file_in_the_file_manager(server, workspace, monkeypatch):
    shown = []
    monkeypatch.setattr(server_module, "show_in_file_manager", shown.append)
    status, answer = call(server, "POST", "/api/reveal", {"path": "models/quad.awd"})
    assert status == 200
    assert shown == [workspace / "models" / "quad.awd"]
    assert Path(answer["path"]) == workspace / "models" / "quad.awd"

    call(server, "POST", "/api/convert", {"path": "models/quad.awd"})
    status, _ = call(server, "POST", "/api/reveal", {"path": "@out/models"})
    assert status == 200
    assert shown[-1] == workspace / "awd2gltf-out" / "models"


def test_reveal_refuses_what_it_should_not_show(server, workspace, monkeypatch):
    monkeypatch.setattr(server_module, "show_in_file_manager", lambda path: None)
    assert call(server, "POST", "/api/reveal", {"path": "models/none.awd"})[0] == 404
    assert call(server, "POST", "/api/reveal", {"path": "../secret.txt"})[0] == 403
    assert call(server, "POST", "/api/reveal", {})[0] == 400

    def broken(path):
        raise OSError(2, "No such program")

    monkeypatch.setattr(server_module, "show_in_file_manager", broken)
    status, answer = call(server, "POST", "/api/reveal", {"path": "models/quad.awd"})
    assert status == 400
    assert answer["error"] == "cannot open the file manager: No such program"


def test_reveal_is_for_the_servers_own_machine(workspace):
    app = App(workspace, switchable=False)
    with pytest.raises(server_module.RequestError) as caught:
        app.reveal("models/quad.awd")
    assert caught.value.status == 403
    assert "the file manager opens on the machine" in str(caught.value)


@pytest.mark.parametrize("platform, file_command, folder_command", [
    ("win32", 'explorer /select,"{file}"', None),
    ("darwin", ["open", "-R", "{file}"], ["open", "{folder}"]),
    ("linux", ["xdg-open", "{folder}"], ["xdg-open", "{folder}"]),
])
def test_file_manager_commands(tmp_path, monkeypatch, platform, file_command, folder_command):
    file = tmp_path / "ship.glb"
    file.write_bytes(b"glTF")
    started = []
    monkeypatch.setattr(server_module.sys, "platform", platform)
    monkeypatch.setattr(server_module.subprocess, "Popen",
                        lambda cmd, **kwargs: started.append(cmd))
    monkeypatch.setattr(server_module.os, "startfile", started.append, raising=False)

    def filled(command):
        if isinstance(command, str):
            return command.format(file=file, folder=tmp_path)
        return [part.format(file=file, folder=tmp_path) for part in command]

    server_module.show_in_file_manager(file)
    assert started == [filled(file_command)]
    server_module.show_in_file_manager(tmp_path)
    assert started[1] == (tmp_path if folder_command is None else filled(folder_command))


def test_closing_the_app_stops_a_render(server, fake_blender):
    fake_blender.hold = True
    status, job = call(server, "POST", "/api/render",
                       {"path": "models/quad.awd", "render": {"frames": 4, "resolution": 32}})
    assert (status, job["state"]) == (200, RUNNING)
    app = server.RequestHandlerClass.app
    app.close()
    assert app.jobs.get(job["id"]).state == CANCELLED


def start(args):
    return subprocess.Popen(
        [sys.executable, "-m", "awd2gltf", "ui", *args, "--embedded", "--port", "0"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env={**os.environ, "PYTHONPATH": SRC})


def get(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    conn.request("GET", path)
    response = conn.getresponse()
    data = json.loads(response.read())
    conn.close()
    return response.status, data


def test_embedded_server_announces_itself_and_stops_with_its_host():
    process = start([])
    try:
        hello = json.loads(process.stdout.readline())
        assert set(hello) == {"awd2gltf", "url", "port"}
        assert hello["url"] == f"http://127.0.0.1:{hello['port']}/"
        status, state = get(hello["port"], "/api/state")
        assert status == 200
        assert state["root"] is None

        process.stdin.close()            # the host went away
        assert process.wait(timeout=20) == 0
        assert process.stdout.read() == b""
    finally:
        if process.poll() is None:
            process.kill()
        process.stdout.close()
        process.stderr.close()


def test_embedded_server_shows_a_file_in_its_folder(workspace):
    process = start([str(workspace / "models" / "quad.awd")])
    try:
        hello = json.loads(process.stdout.readline())
        assert hello["url"].endswith("/#quad.awd")
        status, state = get(hello["port"], "/api/state")
        assert Path(state["root"]) == workspace / "models"
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
        process.stdout.close()
        process.stderr.close()


def post(port, path, body):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    conn.request("POST", path, body=json.dumps(body).encode(),
                 headers={"Content-Type": "application/json"})
    response = conn.getresponse()
    data = json.loads(response.read())
    conn.close()
    return response.status, data


@pytest.mark.slow
def test_embedded_server_renders_with_blender(workspace):
    """Blender must not be handed the pipe the server watches its host through.

    The server sits in a read of that pipe for as long as it runs. On Windows a
    program that inherits the pipe stops at its first look at it, so Blender
    never got as far as the script.
    """
    try:
        blender.find_blender()
    except BlenderError:
        pytest.skip("Blender is not installed")
    process = start([str(workspace)])
    try:
        port = json.loads(process.stdout.readline())["port"]
        status, job = post(port, "/api/render", {
            "path": "models/quad.awd", "render": {"frames": 2, "resolution": 32, "samples": 1}})
        assert status == 200
        waited = time.monotonic() + 120
        while job["state"] == RUNNING and time.monotonic() < waited:
            time.sleep(0.5)
            status, job = get(port, f"/api/job?id={job['id']}")
        assert (job["state"], job["error"]) == ("done", None), job["message"]
        assert len(job["result"]["frames"]) == 2
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
        process.stdout.close()
        process.stderr.close()


def test_ui_names_a_missing_folder(tmp_path, capsys):
    from awd2gltf.cli import main

    assert main(["ui", str(tmp_path / "nowhere"), "--no-browser"]) != 0
    assert "no such folder" in capsys.readouterr().err


def test_serve_prints_where_it_listens(monkeypatch, capsys, workspace):
    """The plain command still says what it serves, and stops on Ctrl+C."""
    def interrupted(self):
        raise KeyboardInterrupt

    monkeypatch.setattr(server_module.ThreadingHTTPServer, "serve_forever", interrupted)
    server_module.serve(port=0, root=None, open_browser=False)
    out = capsys.readouterr().out
    assert "serving no folder yet" in out
    assert "stopped" in out

    server_module.serve(port=0, root=workspace / "models" / "quad.awd", open_browser=False)
    out = capsys.readouterr().out
    assert f"serving {workspace / 'models'}" in out
    assert "/#quad.awd" in out
