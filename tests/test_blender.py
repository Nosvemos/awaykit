"""Blender from the web interface and the command line: state, render jobs, the add-on.

Blender itself is replaced by ``fake_blender`` (see conftest.py), except in the
one test marked ``slow``.
"""
import io
import json
import math
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from awd2gltf import blender
from awd2gltf.blender import extension
from awd2gltf.cli import main
from awd2gltf.errors import Awd2GltfError, BlenderError, OptionError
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
    shutil.rmtree(job["work"])      # Blender would have done this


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
    shutil.rmtree(job["work"])


def test_open_models_takes_paths_as_text(tmp_path, fake_blender):
    glb = tmp_path / "ship.glb"
    glb.write_bytes(b"glTF")
    (tmp_path / "quad.awd").write_bytes(quad_file())
    blender.open_models([str(glb), str(tmp_path / "quad.awd")])
    job = json.loads(Path(fake_blender.started[0][-1]).read_text(encoding="utf-8"))
    assert [Path(f).name for f in job["files"]] == ["ship.glb", "quad.glb"]
    assert Path(job["files"][1]).is_file()
    shutil.rmtree(job["work"])


def test_open_models_leaves_no_folder_behind_when_it_fails(tmp_path, fake_blender, monkeypatch):
    import tempfile

    made = []
    real = tempfile.mkdtemp

    def mkdtemp(*args, **kwargs):
        made.append(Path(real(*args, dir=tmp_path, **kwargs)))
        return str(made[-1])

    monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
    (tmp_path / "quad.awd").write_bytes(quad_file())
    (tmp_path / "broken.awd").write_bytes(b"this is no model")
    # the second model cannot be converted: the first one's GLB goes with the folder
    with pytest.raises(Awd2GltfError):
        blender.open_models([tmp_path / "quad.awd", tmp_path / "broken.awd"])
    assert len(made) == 1 and not made[0].exists()
    assert fake_blender.started == []

    def refuse(cmd):
        raise BlenderError("cannot start Blender")

    monkeypatch.setattr(blender, "start_detached", refuse)
    with pytest.raises(BlenderError, match="cannot start Blender"):
        blender.open_models([str(tmp_path / "quad.awd")])
    assert len(made) == 2 and not made[1].exists()


def test_start_detached_reports_a_missing_program(tmp_path):
    with pytest.raises(BlenderError, match="cannot start Blender"):
        blender.start_detached([str(tmp_path / "no-such-blender"), "--version"])


# --- the add-on ---------------------------------------------------------------

def test_addon_package_holds_the_command_of_this_installation(tmp_path):
    package = extension.build(tmp_path / "packages")
    assert package.name == f"{extension.ADDON_ID}-{__import__('awd2gltf').__version__}.zip"
    with zipfile.ZipFile(package) as archive:
        assert sorted(archive.namelist()) == ["__init__.py", "blender_manifest.toml",
                                              "command.json", "finish.py"]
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
    shutil.rmtree(job["work"])

    monkeypatch.setenv("BLENDER_USER_RESOURCES", str(tmp_path / "user"))
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "Blender     4.2.0" in out and "Add-on      not installed" in out


def test_cli_ui_passes_the_blender_option(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr("awd2gltf.server.serve", lambda **kwargs: seen.update(kwargs))
    assert main(["ui", str(tmp_path), "--blender", "/apps/blender", "--no-browser"]) == 0
    assert seen["blender_exe"] == "/apps/blender" and seen["open_browser"] is False


# --- when the add-on shows Blender's file browser --------------------------------

@pytest.fixture
def importer(monkeypatch):
    """The add-on, loaded with as much of Blender as its import operator touches."""
    import importlib.util
    import types

    def prop(*args, **kwargs):
        return None

    class Browser:
        """Blender's ``ImportHelper``: started as it is, it shows the file browser."""

        def invoke(self, context, event):
            return {"RUNNING_MODAL"}

    kinds = types.SimpleNamespace(**{kind: type(kind, (), {}) for kind in (
        "Operator", "AddonPreferences", "FileHandler", "OperatorFileListElement")})
    props = types.SimpleNamespace(BoolProperty=prop, CollectionProperty=prop,
                                  FloatProperty=prop, StringProperty=prop)
    monkeypatch.setitem(sys.modules, "bpy", types.SimpleNamespace(types=kinds, props=props))
    monkeypatch.setitem(sys.modules, "bpy.props", props)
    monkeypatch.setitem(sys.modules, "bpy_extras", types.SimpleNamespace())
    monkeypatch.setitem(sys.modules, "bpy_extras.io_utils",
                        types.SimpleNamespace(ImportHelper=Browser))
    monkeypatch.setitem(sys.modules, "mathutils", types.SimpleNamespace(Vector=_Vector))
    name = "awd2gltf_importer_under_test"
    folder = Path(extension.__file__).parent / "importer"
    spec = importlib.util.spec_from_file_location(name, folder / "__init__.py",
                                                  submodule_search_locations=[str(folder)])
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setitem(sys.modules, name + ".finish", None)     # taken out again afterwards
    del sys.modules[name + ".finish"]
    spec.loader.exec_module(module)
    return module


def _import_operator(importer, *, filepath="", directory="", files=(), given=()):
    """The operator as Blender hands it to ``invoke``; ``given`` are the properties it set."""
    import types

    operator = importer.IMPORT_SCENE_OT_awd()
    operator.filepath, operator.directory = str(filepath), str(directory)
    operator.files = [types.SimpleNamespace(name=name) for name in files]
    operator.properties = types.SimpleNamespace(is_property_set=lambda name: name in given)
    operator.ran = []
    operator.execute = lambda context: operator.ran.append(operator.sources()) or {"FINISHED"}
    return operator


def test_the_import_menu_shows_the_file_browser_every_time(importer, tmp_path):
    model = tmp_path / "ship.awd"
    model.write_bytes(quad_file())
    # File > Import a second time: Blender has filled in the path of the import before,
    # which does not count as given
    again = _import_operator(importer, filepath=model)
    assert again.invoke(None, None) == {"RUNNING_MODAL"} and again.ran == []
    fresh = _import_operator(importer)
    assert fresh.invoke(None, None) == {"RUNNING_MODAL"} and fresh.ran == []
    # a path that was given but names nothing asks as well
    lost = _import_operator(importer, filepath=tmp_path / "gone.awd", given={"filepath"})
    assert lost.invoke(None, None) == {"RUNNING_MODAL"} and lost.ran == []


def test_dropped_and_named_files_are_imported_without_the_file_browser(importer, tmp_path):
    for name in ("ship.awd", "base.AWD", "notes.txt"):
        (tmp_path / name).write_bytes(quad_file())
    # dropped on the window: Blender gives the folder and the names (and the first path)
    dropped = _import_operator(importer, filepath=tmp_path / "ship.awd", directory=tmp_path,
                               files=("ship.awd", "base.AWD", "notes.txt", ""),
                               given={"filepath", "directory", "files"})
    assert dropped.invoke(None, None) == {"FINISHED"}
    assert dropped.ran == [[str(tmp_path / "ship.awd"), str(tmp_path / "base.AWD")]]
    # named by a script
    named = _import_operator(importer, filepath=tmp_path / "ship.awd", given={"filepath"})
    assert named.invoke(None, None) == {"FINISHED"}
    assert named.ran == [[str(tmp_path / "ship.awd")]]
    # the file browser's own choice comes to execute the same way
    chosen = _import_operator(importer, filepath=tmp_path / "ship.awd")
    assert chosen.sources() == [str(tmp_path / "ship.awd")]
    assert _import_operator(importer, filepath=tmp_path / "notes.txt").sources() == []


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
        "import bpy, os, sys\n"
        "result = bpy.ops.import_scene.awd(filepath=sys.argv[-1])\n"
        "print('RESULT', sorted(result), sorted(o.name for o in bpy.data.objects "
        "if o.type == 'MESH' and o.name != 'Cube'))\n"
        # started as a drop or a script starts it: with a file, so without the file browser
        "named = bpy.ops.import_scene.awd('INVOKE_DEFAULT', filepath=sys.argv[-1])\n"
        "dropped = bpy.ops.import_scene.awd('INVOKE_DEFAULT', "
        "directory=os.path.dirname(sys.argv[-1]), "
        "files=[{'name': os.path.basename(sys.argv[-1])}])\n"
        "print('INVOKED', sorted(named), sorted(dropped), sum(1 for o in bpy.data.objects "
        "if o.type == 'MESH' and o.name.startswith('quad')))\n", encoding="utf-8")
    done = subprocess.run([str(exe), "--background", "--python", str(script), "--", str(source)],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300,
                          check=False)
    assert "RESULT ['FINISHED'] ['quad']" in done.stdout, done.stdout[-2000:] + done.stderr[-2000:]
    assert "INVOKED ['FINISHED'] ['FINISHED'] 3" in done.stdout, done.stdout[-2000:]


# --- the step that runs after Blender's own glTF import -----------------------

class _Vector(tuple):
    """As much of Blender's ``mathutils.Vector`` as the finishing step uses."""

    def __new__(cls, values):
        return super().__new__(cls, (float(v) for v in values))

    x = property(lambda self: self[0])
    length = property(lambda self: sum(v * v for v in self) ** 0.5)

    def __add__(self, other):
        return _Vector(a + b for a, b in zip(self, other, strict=True))

    def __sub__(self, other):
        return _Vector(a - b for a, b in zip(self, other, strict=True))

    def __truediv__(self, number):
        return _Vector(a / number for a in self)


class _Place:
    """A world matrix that only moves."""

    def __init__(self, at):
        self.translation = _Vector(at)

    def __matmul__(self, point):
        return self.translation + point


class _Object(dict):
    """A Blender object: its custom properties are read like a dict's."""

    def __init__(self, kind, at=(0, 0, 0), data=None, **props):
        super().__init__(props)
        self.type, self.matrix_world, self.data = kind, _Place(at), data
        self.bound_box = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]


class _Data(dict):
    def __init__(self, kind="", **props):
        super().__init__(props)
        self.type = kind


@pytest.fixture
def finish_step(monkeypatch):
    import importlib.util
    import types
    monkeypatch.setitem(sys.modules, "mathutils", types.SimpleNamespace(Vector=_Vector))
    path = Path(extension.__file__).parent / "importer" / "finish.py"
    spec = importlib.util.spec_from_file_location("awd2gltf_finish_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_light_strengths_match_what_blender_measures(finish_step):
    """In Blender a sun of 1 W/m2 lights a white surface to 1/pi, and a point
    light of P watts at distance d to P / (4 pi2 d2)."""
    strength = finish_step.light_strength
    assert strength("SUN", 1.5) / math.pi == pytest.approx(1.5)
    assert strength("POINT", 2.0, distance=3.0) / (4 * math.pi ** 2 * 3.0 ** 2) == pytest.approx(2.0)
    # past its radius a light is matched at the radius, where it starts to fade
    assert strength("POINT", 1.0, distance=500.0, radius=200.0) == \
        pytest.approx(strength("POINT", 1.0, distance=200.0))
    assert strength("POINT", 1.0, distance=50.0, radius=200.0) == \
        pytest.approx(strength("POINT", 1.0, distance=50.0))
    assert strength("POINT", 1.0) > 0                      # never dark, never dividing by zero


def test_finish_sets_up_lights_and_the_active_camera(finish_step):
    sun = _Object("LIGHT", data=_Data("SUN"),
                  awd2gltf_light={"diffuse": 1.5, "specular": 0.75, "castsShadows": True})
    lamp = _Object("LIGHT", at=(0, 0, 4), data=_Data("POINT"),
                   awd2gltf_light={"diffuse": 2.0, "radius": 3.0})
    spot = _Object("LIGHT", data=_Data("SPOT", energy=7.0), awd2gltf_light={"diffuse": 1.0})
    foreign = _Object("LIGHT", data=_Data("SUN", energy=3.0))      # not from an AWD file
    old = _Object("LIGHT", data=_Data("SUN", energy=3.0), awd2gltf_light={"specular": 1.0})
    dark = _Object("LIGHT", data=_Data("SUN"), awd2gltf_light={"diffuse": 0.0})
    mesh = _Object("MESH", at=(0, 0, 0))
    idle = _Object("CAMERA", data=_Data())
    active = _Object("CAMERA", data=_Data(awd2gltf_active=True))
    scene = type("Scene", (), {"camera": None})()
    finish_step.finish(scene, [sun, lamp, spot, foreign, old, dark, mesh, idle, active])
    assert sun.data.energy == pytest.approx(1.5 * math.pi)
    assert sun.data.specular_factor == pytest.approx(0.5) and sun.data.use_shadow is True
    # four away from the middle of the model, but at full strength only up to three
    assert lamp.data.energy == pytest.approx(2.0 * 4 * math.pi ** 2 * 3.0 ** 2)
    assert lamp.data.specular_factor == pytest.approx(1.0) and lamp.data.use_shadow is False
    assert (spot.data["energy"], foreign.data["energy"], old.data["energy"]) == (7.0, 3.0, 3.0)
    assert dark.data.energy == 0.0 and dark.data.specular_factor == 0.0
    assert scene.camera is active

    other = _Object("CAMERA", data=_Data(awd2gltf_active=True))
    finish_step.finish(scene, [other])                     # the scene keeps the camera it has
    assert scene.camera is active
    finish_step.finish(scene, [other], take_camera=True)
    assert scene.camera is other


def test_a_light_without_a_model_is_matched_at_its_radius(finish_step):
    lamp = _Object("LIGHT", data=_Data("POINT"), awd2gltf_light={"diffuse": 1.0, "radius": 5.0})
    bare = _Object("LIGHT", data=_Data("POINT"), awd2gltf_light={"diffuse": 1.0})
    assert finish_step.centre_of([lamp, bare]) is None
    finish_step.finish(type("Scene", (), {"camera": None})(), [lamp, bare])
    assert lamp.data.energy == pytest.approx(4 * math.pi ** 2 * 25.0)
    assert bare.data.energy == pytest.approx(4 * math.pi ** 2)


@pytest.mark.slow
def test_addon_sets_up_the_lights_of_an_awd_file_in_blender(tmp_path, monkeypatch):
    import struct

    from tests.builders import QUAD_INDICES, QUAD_POSITIONS, QUAD_UVS, AwdBuilder
    try:
        exe = blender.find_blender()
    except BlenderError:
        pytest.skip("Blender is not installed")
    monkeypatch.setenv("BLENDER_USER_RESOURCES", str(tmp_path / "user"))
    try:
        extension.install(exe)
    except BlenderError as exc:
        pytest.skip(f"this Blender cannot install extensions: {exc}")
    builder = AwdBuilder()
    builder.light("sun", kind=2, props={5: struct.pack("<f", 1.5)})
    builder.camera("main", active=True)
    builder.sky_box("heaven", builder.cube_texture("sky", images=[_png(f) for f in _sky_faces()]))
    builder.mesh("quad", builder.geometry("quad", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS))
    source = tmp_path / "scene.awd"
    source.write_bytes(builder.build())
    script = tmp_path / "check.py"
    script.write_text(
        "import bpy, sys\n"
        "result = bpy.ops.import_scene.awd(filepath=sys.argv[-1])\n"
        "sun = bpy.data.objects['sun']\n"
        "print('RESULT', sorted(result), sun.data.type, round(sun.data.energy, 3),\n"
        "      bpy.data.objects['main'].type)\n"
        "world = bpy.context.scene.world\n"
        "sky = [node.image for node in world.node_tree.nodes if node.type == 'TEX_ENVIRONMENT'][0]\n"
        "top = sky.pixels[(sky.size[1] - 1) * sky.size[0] * 4]\n"
        "print('SKY', world.name, tuple(sky.size), round(top * 255), sky.packed_file is not None,\n"
        "      [image.name for image in bpy.data.images if 'face' in image.name])\n",
        encoding="utf-8")
    done = subprocess.run([str(exe), "--background", "--python", str(script), "--", str(source)],
                          capture_output=True, text=True, timeout=300, check=False,
                          stdin=subprocess.DEVNULL)
    assert "RESULT ['FINISHED'] SUN 4.712 CAMERA" in done.stdout, \
        done.stdout[-2000:] + done.stderr[-2000:]
    # the top of the sky is Away3D's +Y face, whose red is 100
    assert "SKY heaven (64, 32) 100 True []" in done.stdout, done.stdout[-2000:]


# --- the sky box as Blender's world -----------------------------------------

def _sky_faces(size=16):
    """Six faces that say which face, row and column every pixel is."""
    rows, cols = np.mgrid[0:size, 0:size]
    return [np.dstack([np.full_like(rows, 40 * face + 20), rows * 15, cols * 15]).astype(np.uint8)
            for face in range(6)]


def _png(pixels) -> bytes:
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, "PNG")
    return out.getvalue()


def _sky_scene(tmp_path, form="glb"):
    from awd2gltf.convert import convert
    from tests.builders import QUAD_INDICES, QUAD_POSITIONS, QUAD_UVS, AwdBuilder
    builder = AwdBuilder()
    builder.sky_box("heaven", builder.cube_texture("sky", images=[_png(f) for f in _sky_faces()]))
    builder.mesh("quad", builder.geometry("quad", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS))
    (tmp_path / "scene.awd").write_bytes(builder.build())
    target = tmp_path / form / f"scene.{form}"
    convert(tmp_path / "scene.awd", target, form)
    return target


def _away3d_lookup(faces, x, y, z):
    """What a cube map shows in a direction: the rule of Stage3D, Direct3D and OpenGL."""
    size = faces[0].shape[0]
    longest = max(abs(x), abs(y), abs(z))
    if longest == abs(x):
        face, right, down = (0, -z, -y) if x > 0 else (1, z, -y)
    elif longest == abs(y):
        face, right, down = (2, x, z) if y > 0 else (3, x, -z)
    else:
        face, right, down = (4, x, -y) if z > 0 else (5, -x, -y)
    col = min(size - 1, int((right / longest + 1) / 2 * size))
    row = min(size - 1, int((down / longest + 1) / 2 * size))
    return faces[face][row, col]


@pytest.mark.parametrize("form", ["glb", "gltf"])
def test_sky_box_becomes_one_picture_of_the_sky(finish_step, tmp_path, form):
    """Every pixel of Blender's world shows what Away3D showed in that direction."""
    name, pictures = finish_step.sky_images(_sky_scene(tmp_path, form))
    assert name == "heaven" and len(pictures) == 6
    faces = [np.asarray(Image.open(io.BytesIO(data)).convert("RGB")) for data in pictures]
    sky = finish_step.sky_picture(faces, 64)
    assert sky.shape == (32, 64, 3)
    original = _sky_faces()
    same = 0
    for row in range(32):
        for col in range(64):
            across = (col + 0.5) / 64 * 2 * math.pi - math.pi
            up = math.pi / 2 - (row + 0.5) / 32 * math.pi
            # Blender: Z up, and the middle of the picture looks along -X
            east, north, top = (-math.cos(up) * math.cos(across), math.cos(up) * math.sin(across),
                                math.sin(up))
            # Away3D: Y up, Z forward where Blender has Y
            same += np.array_equal(sky[row, col], _away3d_lookup(original, east, top, north))
    assert same > 0.98 * 32 * 64                  # all but pixels on the edge of a face
    assert sky[0, 0, 0] == 40 * 2 + 20            # straight up is Away3D's +Y face
    assert sky[16, 32, 0] == 40 * 1 + 20          # the middle looks along -X


def test_files_without_a_sky_box(finish_step, tmp_path):
    plain = tmp_path / "plain.awd"
    plain.write_bytes(quad_file())
    assert main(["convert", str(plain), "-o", str(tmp_path / "plain.glb"), "-q"]) == 0
    assert finish_step.sky_images(tmp_path / "plain.glb") is None
    assert finish_step.sky_images(tmp_path / "missing.glb") is None
    (tmp_path / "broken.glb").write_bytes(b"glTF" + bytes(20))
    assert finish_step.sky_images(tmp_path / "broken.glb") is None
    scene = type("Scene", (), {"camera": None, "world": "kept"})()
    finish_step.finish(scene, [], sky=str(tmp_path / "plain.glb"))
    assert scene.world == "kept"


def test_sky_box_of_a_file_with_webp_textures(finish_step, tmp_path):
    from awd2gltf.build import ConvertOptions
    from awd2gltf.convert import convert
    source = _sky_scene(tmp_path).parent.parent / "scene.awd"
    convert(source, tmp_path / "small.glb", options=ConvertOptions(texture_format="webp"))
    name, pictures = finish_step.sky_images(tmp_path / "small.glb")
    assert name == "heaven" and all(data[8:12] == b"WEBP" for data in pictures)
