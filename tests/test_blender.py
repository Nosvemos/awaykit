"""Blender from the web interface and the command line: state, render jobs, the add-on.

Blender itself is replaced by ``fake_blender`` (see conftest.py), except in the
one test marked ``slow``.
"""
import io
import json
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from awd2gltf import blender
from awd2gltf.blender import extension
from awd2gltf.cli import main
from awd2gltf.errors import BlenderError, OptionError
from awd2gltf.jobs import CANCELLED, DONE, FAILED, RUNNING, Busy, Jobs
from awd2gltf.server import App, RequestError, _render_options
from tests.builders import quad_file
from tests.test_server import call


def wait_for(server, job_id, timeout=20.0):
    """Ask for a job until it is no longer running."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status, job = call(server, "GET", f"/api/job?id={job_id}")
        assert status == 200
        if job["state"] != RUNNING:
            return job
        time.sleep(0.02)
    raise AssertionError("the job did not finish")


# --- state --------------------------------------------------------------------

def test_blender_state_when_found(server, fake_blender, monkeypatch):
    monkeypatch.setattr(extension, "installed", lambda version: version == "4.2.0")
    status, state = call(server, "GET", "/api/blender")
    assert status == 200
    assert state["found"] is True
    assert state["path"] == str(fake_blender.path)
    assert state["version"] == "4.2.0"
    assert state["addon"] is True and state["local"] is True
    assert set(state["presets"]) == {"studio", "unlit", "away3d"}
    assert state["presets"]["away3d"]["shading"] == "away3d"
    assert "eevee" in state["engines"] and "studio" in state["shadings"]


def test_blender_state_when_missing_is_cached_until_refreshed(server, monkeypatch):
    def missing(explicit=None):
        raise BlenderError("Blender not found: install it")

    monkeypatch.setattr(blender, "find_blender", missing)
    state = call(server, "GET", "/api/blender")[1]
    assert state["found"] is False and state["addon"] is False
    assert "not found" in state["error"]

    monkeypatch.setattr(blender, "find_blender", lambda explicit=None: Path("blender"))
    monkeypatch.setattr(blender, "blender_version", lambda exe: None)
    assert call(server, "GET", "/api/blender")[1]["found"] is False
    assert call(server, "GET", "/api/blender?refresh=1")[1]["found"] is True


# --- render jobs --------------------------------------------------------------

def test_render_job_writes_frames_into_the_output_folder(server, workspace, fake_blender):
    body = {"path": "models/quad.awd", "preset": "unlit",
            "render": {"frames": 3, "resolution": 32, "sheet_columns": 2, "hdri": None}}
    status, job = call(server, "POST", "/api/render", body)
    assert status == 200
    assert job["kind"] == "render" and job["path"] == "models/quad.awd" and job["total"] == 3

    job = wait_for(server, job["id"])
    assert job["state"] == DONE, job
    assert (job["done"], job["total"]) == (3, 3)
    result = job["result"]
    assert result["ref"] == "@out/models/quad_render"
    assert result["frames"] == [f"@out/models/quad_render/quad_000{i}.png" for i in (1, 2, 3)]
    assert result["size"] == [24, 20]            # cropped to the drawn box plus padding
    assert result["sheet"] == "@out/models/quad_render/quad_sheet.png"
    assert result["points"] is None and result["blend"] is None
    assert "view transform 'Filmic' unavailable" in job["warnings"]
    folder = workspace / "awd2gltf-out" / "models" / "quad_render"
    assert result["folder"] == str(folder)
    assert not list(folder.glob(".*"))           # Blender's frame list is cleaned up

    status, png = call(server, "GET", "/api/file?path=" + result["frames"][0])
    assert status == 200 and Image.open(io.BytesIO(png)).size == (24, 20)

    response, data = call(server, "GET", "/api/archive?folder=" + result["ref"], raw=True)
    assert response.status == 200
    assert 'filename="quad_render.zip"' in response.getheader("Content-Disposition")
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert names == ["quad_0001.png", "quad_0002.png", "quad_0003.png", "quad_sheet.json",
                     "quad_sheet.png"]

    listed = call(server, "GET", "/api/jobs")[1]["jobs"]
    assert [j["id"] for j in listed] == [job["id"]]


def test_render_job_can_be_cancelled(server, workspace, fake_blender):
    fake_blender.hold = True
    job = call(server, "POST", "/api/render", {"path": "models/quad.awd",
                                               "render": {"frames": 2, "resolution": 32}})[1]
    assert job["state"] == RUNNING

    # one render at a time, and the folder cannot change under it
    status, data = call(server, "POST", "/api/render", {"path": "models/quad.awd"})
    assert status == 409 and "already running" in data["error"]
    status, data = call(server, "POST", "/api/open", {"path": str(workspace / "models")})
    assert status == 409 and "render is running" in data["error"]

    status, stopping = call(server, "POST", "/api/job/cancel", {"id": job["id"]})
    assert status == 200 and stopping["message"] == "stopping"
    job = wait_for(server, job["id"])
    assert job["state"] == CANCELLED and job["result"] is None and job["error"] is None
    assert not list((workspace / "awd2gltf-out" / "models" / "quad_render").glob("*.png"))

    # cancelling again changes nothing; the next render may start
    assert call(server, "POST", "/api/job/cancel", {"id": job["id"]})[1]["state"] == CANCELLED
    fake_blender.hold = False
    again = call(server, "POST", "/api/render", {"path": "models/quad.awd",
                                                 "render": {"frames": 1, "resolution": 32}})[1]
    assert wait_for(server, again["id"])["state"] == DONE


def test_render_job_reports_a_failure(server, fake_blender, monkeypatch):
    def broken(script, args, **kwargs):
        raise BlenderError("Blender exited with status 1")

    monkeypatch.setattr(blender, "run_script", broken)
    job = call(server, "POST", "/api/render", {"path": "models/quad.awd"})[1]
    job = wait_for(server, job["id"])
    assert job["state"] == FAILED and "status 1" in job["error"]


@pytest.mark.parametrize(("body", "message"), [
    ({"path": "textures/panel.atf"}, "only models"),
    ({"path": "models/quad.awd", "preset": 5}, "preset must be text"),
    ({"path": "models/quad.awd", "preset": "moody"}, "unknown preset"),
    ({"path": "models/quad.awd", "render": [1]}, "render must hold"),
    ({"path": "models/quad.awd", "render": {"colour": 1}}, "unknown render option(s): colour"),
    ({"path": "models/quad.awd", "render": {"frames": "many"}}, "frames must be a whole number"),
    ({"path": "models/quad.awd", "render": {"frames": 2.5}}, "frames must be a whole number"),
    ({"path": "models/quad.awd", "render": {"frames": 0}}, "frames must be between"),
    ({"path": "models/quad.awd", "render": {"fov": True}}, "fov must be a number"),
    ({"path": "models/quad.awd", "render": {"crop": 1}}, "crop must be true or false"),
    ({"path": "models/quad.awd", "render": {"engine": 3}}, "engine must be text"),
    ({"path": "models/quad.awd", "render": {"hide": "a"}}, "hide must be a list"),
    ({"path": "models/quad.awd", "render": {"hdri": "C:/sky.exr"}}, "studio lights"),
    ({"path": "models/quad.awd", "scale": "big"}, "scale must be a number"),
])
def test_render_requests_that_are_refused(server, fake_blender, body, message):
    status, data = call(server, "POST", "/api/render", body)
    assert status == 400 and message in data["error"]


def test_render_needs_blender_and_an_existing_file(server, monkeypatch):
    def missing(explicit=None):
        raise BlenderError("Blender not found")

    monkeypatch.setattr(blender, "find_blender", missing)
    status, data = call(server, "POST", "/api/render", {"path": "models/quad.awd"})
    assert status == 400 and "Blender not found" in data["error"]
    assert call(server, "POST", "/api/render", {"path": "models/none.awd"})[0] == 404


def test_render_options_from_a_request():
    options = _render_options({"preset": "away3d", "render": {
        "frames": 8, "fov": 40, "hide": ["shadow"], "hdri": None, "distance": None,
        "animation": "idle", "orthographic": True}})
    assert (options.frames, options.fov, options.hide) == (8, 40.0, ("shadow",))
    assert options.hdri is None and options.distance is None
    assert options.shading == "away3d" and options.animation == "idle" and options.orthographic
    assert _render_options({}).shading == "studio"
    assert _render_options({"render": {"hdri": "city.exr"}}).hdri == "city.exr"


def test_unknown_jobs(server):
    assert call(server, "GET", "/api/job?id=nope")[0] == 404
    assert call(server, "GET", "/api/job")[0] == 404
    assert call(server, "POST", "/api/job/cancel", {"id": 7})[0] == 404
    assert call(server, "GET", "/api/jobs")[1] == {"jobs": []}


def test_archive_of_a_folder_is_for_results_only(server, workspace):
    assert call(server, "GET", "/api/archive?folder=models")[0] == 404
    assert call(server, "GET", "/api/archive?folder=@out/none")[0] == 404
    (workspace / "awd2gltf-out" / "empty").mkdir(parents=True)
    assert call(server, "GET", "/api/archive?folder=@out/empty")[0] == 400
    assert call(server, "GET", "/api/archive?folder=@out/../..")[0] == 403


# --- jobs ---------------------------------------------------------------------

def test_jobs_run_one_of_a_kind_and_keep_only_the_latest():
    jobs = Jobs()
    gate = __import__("threading").Event()
    first = jobs.start("render", "a.awd", lambda job: gate.wait(5) and {"ok": True})
    with pytest.raises(Busy):
        jobs.start("render", "b.awd", lambda job: {})
    other = jobs.start("pack", "c.awd", lambda job: {})       # another kind may run beside it
    assert jobs.running()
    gate.set()
    for job in (first, other):
        deadline = time.monotonic() + 5
        while job.state == RUNNING and time.monotonic() < deadline:
            time.sleep(0.01)
    assert first.state == DONE and first.result == {"ok": True}
    assert first.public()["seconds"] is not None
    assert not jobs.running()

    def crash(job):
        raise RuntimeError("boom")

    def refuse(job):
        raise OptionError("no such clip")

    for index in range(30):
        job = jobs.start("render", f"{index}.awd", refuse if index % 2 else crash)
        while job.state == RUNNING:
            time.sleep(0.005)
        assert job.state == FAILED
        assert job.error == ("no such clip" if index % 2 else "internal error: RuntimeError('boom')")
    assert len(jobs.all()) <= 21
    assert jobs.get(first.id) is None and jobs.get(job.id) is job


# --- open in Blender ----------------------------------------------------------

def test_open_in_blender_converts_to_a_temporary_glb(server, fake_blender):
    status, data = call(server, "POST", "/api/blender/open",
                        {"path": "models/quad.awd", "scale": 2})
    assert status == 200 and data["blender"] == str(fake_blender.path)
    (cmd,) = fake_blender.started
    assert cmd[:3] == [str(fake_blender.path), "--python", str(blender.OPEN_SCRIPT)]
    job = json.loads(Path(cmd[-1]).read_text(encoding="utf-8"))
    (glb,) = map(Path, job["files"])
    assert glb.name == "quad.glb" and glb.read_bytes()[:4] == b"glTF"
    assert glb.parent == Path(job["work"]) and glb.parent.name.startswith("awd2gltf-")
    __import__("shutil").rmtree(job["work"])      # Blender would have done this


def test_open_in_blender_refusals(server, workspace, fake_blender, monkeypatch):
    status, data = call(server, "POST", "/api/blender/open", {"path": "textures/panel.atf"})
    assert status == 400 and "only models" in data["error"]
    assert call(server, "POST", "/api/blender/open", {"path": "models/none.awd"})[0] == 404
    status, data = call(server, "POST", "/api/blender/open", {"path": "models/broken.awd"})
    assert status == 400 and not fake_blender.started

    remote = App(workspace, switchable=False)
    with pytest.raises(RequestError, match="machine the server runs on") as refused:
        remote.open_in_blender(workspace / "models" / "quad.awd", {})
    assert refused.value.status == 403
    with pytest.raises(RequestError):
        remote.install_addon()


def test_open_models_passes_glb_files_through(tmp_path, fake_blender):
    glb = tmp_path / "ship.glb"
    glb.write_bytes(b"glTF")
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "quad.awd").write_bytes(quad_file())
    blender.open_models([glb, tmp_path / "a" / "quad.awd", tmp_path / "b" / "quad.awd"])
    job = json.loads(Path(fake_blender.started[0][-1]).read_text(encoding="utf-8"))
    names = [Path(f).name for f in job["files"]]
    assert names == ["ship.glb", "quad.glb", "quad-2.glb"]     # same names do not collide
    assert Path(job["files"][0]) == glb.resolve()
    __import__("shutil").rmtree(job["work"])


def test_start_detached_reports_a_missing_program(tmp_path):
    with pytest.raises(BlenderError, match="cannot start Blender"):
        blender.start_detached([str(tmp_path / "no-such-blender"), "--version"])


# --- the add-on ---------------------------------------------------------------

def test_addon_package_holds_the_command_of_this_installation(tmp_path):
    package = extension.build(tmp_path / "packages")
    assert package.name == f"{extension.ADDON_ID}-{__import__('awd2gltf').__version__}.zip"
    with zipfile.ZipFile(package) as archive:
        assert sorted(archive.namelist()) == ["__init__.py", "blender_manifest.toml",
                                              "command.json"]
        recorded = json.loads(archive.read("command.json"))
        manifest = archive.read("blender_manifest.toml").decode()
        source = archive.read("__init__.py").decode()
    assert recorded["command"] == [sys.executable, "-m", "awd2gltf"]
    assert (Path(recorded["pythonpath"]) / "awd2gltf" / "__init__.py").is_file()
    assert f'version = "{__import__("awd2gltf").__version__}"' in manifest
    assert 'id = "awd2gltf_importer"' in manifest
    assert 'bl_idname = "import_scene.awd"' in source
    compile(source, "importer/__init__.py", "exec")            # it is at least valid Python
    assert extension.build(tmp_path / "named.zip") == tmp_path / "named.zip"


def test_addon_command_of_a_packed_application(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert extension.command() == [sys.executable]
    assert "pythonpath" not in extension.recorded()


@pytest.mark.parametrize(("platform", "env", "expected"), [
    ("win32", {"APPDATA": "/roaming"}, "/roaming/Blender Foundation/Blender/4.2"),
    ("darwin", {}, "~/Library/Application Support/Blender/4.2"),
    ("linux", {"XDG_CONFIG_HOME": "/cfg"}, "/cfg/blender/4.2"),
    ("linux", {"BLENDER_USER_RESOURCES": "/portable"}, "/portable"),
])
def test_blender_user_folder(monkeypatch, platform, env, expected):
    monkeypatch.setattr(sys, "platform", platform)
    for name in ("APPDATA", "XDG_CONFIG_HOME", "BLENDER_USER_RESOURCES"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert extension.user_folder("4.2.3") == Path(expected).expanduser()


def test_addon_install_runs_blenders_own_installer(tmp_path, monkeypatch, fake_blender):
    monkeypatch.setenv("BLENDER_USER_RESOURCES", str(tmp_path / "user"))
    assert not extension.installed("4.2.0") and not extension.installed(None)
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        with zipfile.ZipFile(cmd[-1]) as archive:               # what Blender would do
            archive.extractall(tmp_path / "user" / "extensions" / "user_default"
                               / extension.ADDON_ID)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    assert extension.install() == {"blender": str(fake_blender.path), "version": "4.2.0"}
    assert calls[0][:7] == [str(fake_blender.path), "--command", "extension", "install-file",
                            "--repo", "user_default", "--enable"]
    assert extension.installed("4.2.0")


def test_addon_install_failures(tmp_path, monkeypatch, fake_blender):
    monkeypatch.setenv("BLENDER_USER_RESOURCES", str(tmp_path / "user"))
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kwargs: subprocess.CompletedProcess(
        cmd, 1, "unknown command: extension\n", ""))
    with pytest.raises(BlenderError, match="unknown command: extension"):
        extension.install()

    def broken(cmd, **kwargs):
        raise OSError("access denied")

    monkeypatch.setattr(subprocess, "run", broken)
    with pytest.raises(BlenderError, match="cannot start Blender"):
        extension.install()


def test_addon_install_from_the_page(server, fake_blender, monkeypatch):
    monkeypatch.setattr(extension, "install",
                        lambda exe=None: {"blender": "blender", "version": "4.2.0"})
    status, data = call(server, "POST", "/api/blender/addon", {})
    assert status == 200 and data == {"blender": "blender", "version": "4.2.0", "addon": True}


# --- command line -------------------------------------------------------------

def test_cli_addon_zip_and_install(tmp_path, monkeypatch, capsys):
    assert main(["addon", "zip", "-o", str(tmp_path)]) == 0
    assert list(tmp_path.glob("awd2gltf_importer-*.zip"))
    assert "Install from Disk" in capsys.readouterr().out

    monkeypatch.setattr(extension, "install",
                        lambda exe=None: {"blender": "/apps/blender", "version": "4.2.0"})
    assert main(["addon", "install"]) == 0
    out = capsys.readouterr().out
    assert "Blender 4.2.0 (/apps/blender)" in out and "File > Import" in out


def test_cli_open_and_doctor(tmp_path, fake_blender, monkeypatch, capsys):
    (tmp_path / "quad.awd").write_bytes(quad_file())
    assert main(["open", str(tmp_path / "quad.awd"), "--scale", "2"]) == 0
    assert "opened 1 model in" in capsys.readouterr().out
    job = json.loads(Path(fake_blender.started[0][-1]).read_text(encoding="utf-8"))
    __import__("shutil").rmtree(job["work"])

    monkeypatch.setenv("BLENDER_USER_RESOURCES", str(tmp_path / "user"))
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "Blender     4.2.0" in out and "Add-on      not installed" in out


def test_cli_ui_passes_the_blender_option(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr("awd2gltf.server.serve", lambda **kwargs: seen.update(kwargs))
    assert main(["ui", str(tmp_path), "--blender", "/apps/blender", "--no-browser"]) == 0
    assert seen["blender_exe"] == "/apps/blender" and seen["open_browser"] is False


# --- the real thing -----------------------------------------------------------

@pytest.mark.slow
def test_addon_imports_an_awd_file_in_blender(tmp_path, monkeypatch):
    try:
        exe = blender.find_blender()
    except BlenderError:
        pytest.skip("Blender is not installed")
    monkeypatch.setenv("BLENDER_USER_RESOURCES", str(tmp_path / "user"))
    try:
        extension.install(exe)
    except BlenderError as exc:
        pytest.skip(f"this Blender cannot install extensions: {exc}")
    source = tmp_path / "quad.awd"
    source.write_bytes(quad_file(animated=True))
    script = tmp_path / "check.py"
    script.write_text(
        "import bpy, sys\n"
        "result = bpy.ops.import_scene.awd(filepath=sys.argv[-1])\n"
        "print('RESULT', sorted(result), sorted(o.name for o in bpy.data.objects "
        "if o.type == 'MESH' and o.name != 'Cube'))\n", encoding="utf-8")
    done = subprocess.run([str(exe), "--background", "--python", str(script), "--", str(source)],
                          capture_output=True, text=True, timeout=300, check=False)
    assert "RESULT ['FINISHED'] ['quad']" in done.stdout, done.stdout[-2000:] + done.stderr[-2000:]
