"""The web UI server: path safety, request checks and conversions over real HTTP."""
import http.client
import io
import json
import os
import struct
import time
import zipfile
from pathlib import Path
from urllib.parse import quote

import pytest
from PIL import Image

from awaykit.errors import OptionError
from awaykit.server import App, RequestError, _preview_params, serve
from tests.builders import quad_file


def call(server, method, path, body=None, headers=None, raw=False):
    host, port = server.server_address[:2]
    conn = http.client.HTTPConnection(host, port, timeout=30)
    data = None if body is None else json.dumps(body).encode()
    sent = {"Host": f"127.0.0.1:{port}"}
    if data is not None:
        sent["Content-Type"] = "application/json"
    sent.update(headers or {})
    conn.request(method, path, body=data, headers=sent)
    response = conn.getresponse()
    payload = response.read()
    conn.close()
    if raw:
        return response, payload
    is_json = response.getheader("Content-Type", "").startswith("application/json")
    return response.status, json.loads(payload) if is_json else payload


def glb_json(data: bytes) -> dict:
    size = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20:20 + size])


def convert(server, path, **params):
    return call(server, "POST", "/api/convert", {"path": path, **params})


# --- App ----------------------------------------------------------------------

def test_resolve_stays_inside_the_served_folders(workspace):
    app = App(workspace)
    assert app.resolve("models/quad.awd") == (workspace / "models" / "quad.awd").resolve()
    assert app.resolve("@out/quad/quad.glb").parent.parent == app.output
    for bad in ("../secret.txt", "@out/../../secret.txt", "", "a\0b"):
        with pytest.raises(RequestError):
            app.resolve(bad)


def test_ref_is_none_outside_the_served_folders(workspace, tmp_path):
    app = App(workspace)
    assert app.ref(workspace / "models" / "quad.awd") == "models/quad.awd"
    assert app.ref(app.output / "models" / "quad.glb") == "@out/models/quad.glb"
    assert app.ref(tmp_path / "secret.txt") is None


def test_files_lists_models_and_textures_with_counts(workspace):
    app = App(workspace)
    listing = app.files("model")
    assert [f["path"] for f in listing["files"]] == ["models/broken.awd", "models/quad.awd"]
    assert listing["counts"] == {"model": 2, "texture": 2, "effect": 0, "atf": 1}
    textures = app.files("texture")
    assert {f["path"] for f in textures["files"]} == {"models/quad_diffuse.png", "textures/panel.atf"}
    assert app.files("model", "QUAD")["total"] == 1
    assert app.files("model", "nothing matches")["files"] == []
    assert app.files("model", limit=1)["total"] == 2


def test_converted_files_are_not_listed_as_sources(workspace):
    app = App(workspace)
    app.convert(workspace / "textures" / "panel.atf", {})
    assert (app.output / "textures" / "panel.png").is_file()
    assert all("awaykit-out" not in f["path"] for f in app.files()["files"])


def test_target_mirrors_the_source_folder(workspace, tmp_path):
    app = App(workspace)
    source = workspace / "models" / "quad.awd"
    assert app.target(source, "glb") == app.output / "models" / "quad.glb"
    assert app.target(source, "gltf") == app.output / "models" / "quad" / "quad.gltf"
    assert app.target(source, "obj") == app.output / "models" / "quad" / "quad.obj"
    assert app.target(tmp_path / "elsewhere.awd", "glb") == app.output / "elsewhere.glb"


def test_preview_is_cached_until_the_file_changes(workspace):
    app = App(workspace)
    source = workspace / "models" / "quad.awd"
    first = app.preview(source)
    assert first[:4] == b"glTF"
    assert app.preview(source) is first
    source.write_bytes(quad_file("a_longer_name"))
    assert app.preview(source) is not first


def test_preview_is_built_with_the_export_options(workspace):
    app = App(workspace)
    source = workspace / "models" / "quad.awd"
    plain = app.preview(source)
    scaled = app.preview(source, {"scale": 2, "unlit": True})
    assert scaled is not plain
    assert app.preview(source, {"scale": 2, "unlit": True}) is scaled
    assert app.preview(source, {}) is plain
    # options the preview does not show (clips, hidden objects) share one build
    assert app.preview(source, {"animations": False, "skip_nodes": ["quad"]}) is plain

    document = glb_json(scaled)
    assert document["extensionsUsed"] == ["KHR_materials_unlit"]
    position = document["accessors"][document["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
    assert position["max"][:2] == [2, 2]


def test_preview_params_read_a_query_like_a_request_body():
    assert _preview_params({"path": "a.awd"}) == {}
    assert _preview_params({
        "textures": "0", "recompute_normals": "", "double_sided": "false", "unlit": "1",
        "scale": "0.5", "max_texture_size": "512", "origin": "base",
    }) == {
        "textures": False, "recompute_normals": False, "double_sided": False, "unlit": True,
        "scale": 0.5, "max_texture_size": 512, "origin": "base",
    }
    for query in ({"scale": "big"}, {"max_texture_size": "1.5"}):
        with pytest.raises(OptionError, match="must be a number"):
            _preview_params(query)


# --- HTTP: reading -----------------------------------------------------------

def test_index_and_state(server, workspace):
    status, page = call(server, "GET", "/")
    assert status == 200 and b"<title>awaykit</title>" in page
    status, state = call(server, "GET", "/api/state")
    assert status == 200
    assert state["root"] == str(workspace.resolve())
    assert state["output"] == str((workspace / "awaykit-out").resolve())
    assert state["formats"] == ["glb", "gltf", "obj"]
    assert state["home"] == str(Path.home())


def test_page_assets(server):
    _, page = call(server, "GET", "/")
    assert b"assets/app.js" in page and b"assets/index.css" in page
    for name, ctype in (("app.js", "text/javascript; charset=utf-8"),
                        ("index.css", "text/css; charset=utf-8"),
                        ("favicon.svg", "image/svg+xml")):
        response, body = call(server, "GET", f"/assets/{name}", raw=True)
        assert response.status == 200 and body
        assert response.getheader("Content-Type") == ctype
    # the page asks for nothing from another host
    _, script = call(server, "GET", "/assets/app.js")
    assert b"cdn.jsdelivr.net" not in script and b"unpkg.com" not in script


@pytest.mark.parametrize("name", [
    "missing.js",
    "..%2Findex.html",
    "..%2F..%2Fserver.py",
    "..%5Cindex.html",
    "sub/app.js",
    ".hidden.js",
    "app.exe",
    "",
])
def test_assets_serve_only_the_files_of_the_page(server, name):
    assert call(server, "GET", f"/assets/{name}")[0] == 404


def test_files_endpoint(server):
    status, data = call(server, "GET", "/api/files?kind=model&q=quad")
    assert status == 200 and [f["path"] for f in data["files"]] == ["models/quad.awd"]
    status, data = call(server, "GET", "/api/files")
    assert status == 200 and data["total"] == 4
    assert {f["kind"] for f in data["files"]} == {"model", "texture"}
    assert call(server, "GET", "/api/files?limit=many")[0] == 400
    assert call(server, "GET", "/api/files?limit=many")[0] == 400


def test_files_are_read_a_part_at_a_time(workspace):
    app = App(workspace)
    every = [f["path"] for f in app.files()["files"]]
    assert len(every) == 4
    parts = [app.files(limit=3, offset=at) for at in (0, 3, 6)]
    assert [f["path"] for part in parts for f in part["files"]] == every
    assert [len(part["files"]) for part in parts] == [3, 1, 0]
    assert all(part["total"] == 4 for part in parts)
    assert [f["path"] for f in app.files("model", limit=1, offset=1)["files"]] == ["models/quad.awd"]


def test_files_endpoint_takes_an_offset(server):
    every = call(server, "GET", "/api/files")[1]["files"]
    status, data = call(server, "GET", "/api/files?limit=2&offset=2")
    assert status == 200 and data["files"] == every[2:] and data["total"] == 4
    assert call(server, "GET", "/api/files?offset=-5")[1]["files"] == every
    assert call(server, "GET", "/api/files?offset=99")[1]["files"] == []
    assert call(server, "GET", "/api/files?offset=far")[0] == 400


def test_files_count_the_whole_folder_whatever_the_search(server):
    whole = {"model": 2, "texture": 2, "effect": 0, "atf": 1}
    data = call(server, "GET", "/api/files?kind=model&q=quad")[1]
    assert data["counts"] == {"model": 1, "texture": 1, "effect": 0, "atf": 0}
    assert data["all"] == whole
    data = call(server, "GET", "/api/files?q=nothing+matches")[1]
    assert data["total"] == 0 and sum(data["counts"].values()) == 0
    assert data["all"] == whole
    data = call(server, "GET", "/api/files")[1]
    assert data["all"] == data["counts"] == whole


def test_files_are_read_again_when_asked(server, workspace):
    assert call(server, "GET", "/api/files?kind=model")[1]["total"] == 2
    (workspace / "models" / "late.awd").write_bytes(quad_file())
    # The listing is kept for a few seconds: a plain request still answers from it.
    assert call(server, "GET", "/api/files?kind=model")[1]["total"] == 2
    data = call(server, "GET", "/api/files?kind=model&refresh=1")[1]
    assert data["total"] == 3 and data["all"]["model"] == 3
    assert "models/late.awd" in [f["path"] for f in data["files"]]
    assert call(server, "GET", "/api/files?kind=model")[1]["total"] == 3


def test_info_names_the_textures_it_found(server):
    status, info = call(server, "GET", "/api/info?path=models/quad.awd")
    assert status == 200
    assert info["file"] == "models/quad.awd" and info["bytes"] > 0
    assert info["textures"] == [
        {"channel": "diffuse", "name": "quad_diffuse.png", "path": "models/quad_diffuse.png"}]
    assert [clip["name"] for clip in info["animations"]] == ["idle"]


def test_info_of_a_texture(server):
    status, info = call(server, "GET", "/api/info?path=textures/panel.atf")
    assert status == 200 and (info["width"], info["height"]) == (4, 4)


def test_unreadable_file_is_a_400_with_a_relative_path(server, workspace):
    status, data = call(server, "GET", "/api/info?path=models/broken.awd")
    assert status == 400
    assert "broken.awd" in data["error"] and str(workspace.resolve()) not in data["error"]


def test_preview_is_a_glb(server):
    response, body = call(server, "GET", "/api/preview?path=models/quad.awd", raw=True)
    assert response.status == 200
    assert response.getheader("Content-Type") == "model/gltf-binary" and body[:4] == b"glTF"


def test_preview_takes_the_export_options(server):
    response, body = call(
        server, "GET", "/api/preview?path=models/quad.awd&scale=2&origin=base&unlit=1", raw=True)
    assert response.status == 200
    document = glb_json(body)
    assert document["extensionsUsed"] == ["KHR_materials_unlit"]
    assert document["nodes"][0]["matrix"][12:14] == [-1, 0]


@pytest.mark.parametrize("query", [
    "scale=big", "scale=0", "max_texture_size=1.5", "max_texture_size=-1", "origin=left",
])
def test_preview_refuses_bad_options(server, query):
    status, result = call(server, "GET", f"/api/preview?path=models/quad.awd&{query}")
    assert status == 400 and result["error"]


def test_image_serves_atf_as_png(server):
    response, body = call(server, "GET", "/api/image?path=textures/panel.atf&download=1", raw=True)
    assert response.status == 200 and response.getheader("Content-Type") == "image/png"
    assert 'filename="panel.png"' in response.getheader("Content-Disposition")
    assert Image.open(io.BytesIO(body)).size == (4, 4)
    response, body = call(server, "GET", "/api/image?path=models/quad_diffuse.png", raw=True)
    assert response.status == 200 and body[:4] == b"\x89PNG"


def test_thumbnail_is_a_small_png_of_a_texture(server, workspace):
    Image.new("RGB", (200, 100), "#3060c0").save(workspace / "textures" / "wide.png")
    response, body = call(server, "GET", "/api/thumbnail?path=textures/wide.png&size=40", raw=True)
    assert response.status == 200 and response.getheader("Content-Type") == "image/png"
    assert "max-age" in response.getheader("Cache-Control")
    assert Image.open(io.BytesIO(body)).size == (40, 20)
    # an ATF is decoded for it, and a picture smaller than the edge is not blown up
    response, body = call(server, "GET", "/api/thumbnail?path=textures/panel.atf", raw=True)
    assert Image.open(io.BytesIO(body)).size == (4, 4)
    # the edge stays within sensible limits
    response, body = call(server, "GET", "/api/thumbnail?path=textures/wide.png&size=9", raw=True)
    assert Image.open(io.BytesIO(body)).size == (16, 8)


def test_thumbnail_is_kept_until_the_file_changes(workspace):
    app = App(workspace)
    picture = workspace / "textures" / "wide.png"
    Image.new("RGB", (64, 64), "red").save(picture)
    first = app.thumbnail(picture, 32)
    assert app.thumbnail(picture, 32) is first
    Image.new("RGB", (128, 64), "blue").save(picture)
    os.utime(picture, ns=(1, 1))
    again = app.thumbnail(picture, 32)
    assert again is not first and Image.open(io.BytesIO(again)).size == (32, 16)


@pytest.mark.parametrize(("path", "status"), [
    ("/api/thumbnail?path=models/quad.awd", 400),
    ("/api/thumbnail?path=textures/panel.atf&size=big", 400),
    ("/api/thumbnail?path=textures/missing.png", 404),
    ("/api/info?path=models/missing.awd", 404),
    ("/api/info", 400),
    ("/api/file?path=../secret.txt", 403),
    ("/api/image?path=@out/../../secret.txt", 403),
    ("/api/preview?path=models/missing.awd", 404),
    ("/api/nothing", 404),
])
def test_bad_requests(server, path, status):
    assert call(server, "GET", path)[0] == status


# --- HTTP: converting --------------------------------------------------------

def test_convert_to_glb(server, workspace):
    status, result = convert(server, "models/quad.awd")
    assert status == 200
    assert result["files"][0]["path"] == "@out/models/quad.glb"
    assert result["folder"] == str((workspace / "awaykit-out" / "models").resolve())
    assert result["summary"]["vertices"] == 4 and result["summary"]["animations"] == ["idle"]
    response, body = call(server, "GET", "/api/file?download=1&path=" + quote("@out/models/quad.glb"),
                          raw=True)
    assert response.status == 200 and body[:4] == b"glTF"
    assert 'filename="quad.glb"' in response.getheader("Content-Disposition")


def test_convert_to_gltf_and_download_as_zip(server):
    status, result = convert(server, "models/quad.awd", format="gltf")
    assert status == 200
    names = [f["name"] for f in result["files"]]
    assert names[0] == "quad.gltf" and "quad.bin" in names
    assert all(f["path"].startswith("@out/models/quad/") for f in result["files"])
    query = "&".join("path=" + quote(f["path"]) for f in result["files"])
    response, body = call(server, "GET", "/api/archive?" + query, raw=True)
    assert response.status == 200 and response.getheader("Content-Type") == "application/zip"
    assert 'filename="quad.zip"' in response.getheader("Content-Disposition")
    assert sorted(zipfile.ZipFile(io.BytesIO(body)).namelist()) == sorted(names)


def test_convert_to_obj(server, workspace):
    status, result = convert(server, "models/quad.awd", format="obj")
    assert status == 200
    assert {f["name"] for f in result["files"]} >= {"quad.obj", "quad.mtl"}
    assert (workspace / "awaykit-out" / "models" / "quad" / "quad.obj").is_file()


def test_convert_without_animations(server, workspace):
    status, result = convert(server, "models/quad.awd", format="gltf", animations=False)
    assert status == 200 and result["summary"]["animations"] == []
    document = json.loads((workspace / "awaykit-out" / "models" / "quad" / "quad.gltf").read_text())
    assert "animations" not in document


def test_convert_with_shaping_options(server, workspace):
    status, result = convert(server, "models/quad.awd", format="gltf", scale=2, origin="base",
                             recompute_normals=True, double_sided=True, unlit=True,
                             max_texture_size=2, skip_nodes=[])
    assert status == 200
    folder = workspace / "awaykit-out" / "models" / "quad"
    document = json.loads((folder / "quad.gltf").read_text())
    assert document["extensionsUsed"] == ["KHR_materials_unlit"]
    assert document["materials"][0]["doubleSided"] is True
    assert document["nodes"][0]["matrix"][12:14] == [-1, 0]
    [texture] = folder.glob("*.png")
    assert Image.open(texture).size == (2, 2)


def test_convert_can_leave_objects_out(server):
    status, result = convert(server, "models/quad.awd", skip_nodes=["quad"])
    assert status == 200 and result["summary"]["vertices"] == 0


def test_convert_atf_to_png(server, workspace):
    status, result = convert(server, "textures/panel.atf")
    assert status == 200
    assert result["files"][0]["path"] == "@out/textures/panel.png"
    assert result["summary"] == {"width": 4, "height": 4}
    assert Image.open(workspace / "awaykit-out" / "textures" / "panel.png").size == (4, 4)


@pytest.mark.parametrize(("body", "status"), [
    ({"path": "models/quad.awd", "format": "fbx"}, 400),
    ({"path": "models/quad.awd", "clips": "idle"}, 400),
    ({"path": "models/quad.awd", "skip_nodes": "quad"}, 400),
    ({"path": "models/quad.awd", "skip_nodes": [1]}, 400),
    ({"path": "models/quad.awd", "scale": "big"}, 400),
    ({"path": "models/quad.awd", "scale": True}, 400),
    ({"path": "models/quad.awd", "scale": 0}, 400),
    ({"path": "models/quad.awd", "origin": 3}, 400),
    ({"path": "models/quad.awd", "origin": "left"}, 400),
    ({"path": "models/quad.awd", "max_texture_size": "small"}, 400),
    ({"path": "models/quad.awd", "max_texture_size": -1}, 400),
    ({"path": "textures/panel.atf", "format": "glb"}, 400),
    ({"path": "models/quad_diffuse.png"}, 400),
    ({"path": "models/broken.awd"}, 400),
    ({"path": "models/missing.awd"}, 404),
    ({"path": "../secret.txt"}, 403),
    ({}, 400),
])
def test_convert_rejects_bad_requests(server, body, status):
    result = call(server, "POST", "/api/convert", body)
    assert result[0] == status and result[1]["error"]


def test_archive_needs_existing_files(server):
    assert call(server, "GET", "/api/archive")[0] == 400
    assert call(server, "GET", "/api/archive?path=" + quote("@out/nothing.glb"))[0] == 404
    assert call(server, "GET", "/api/archive?path=../secret.txt")[0] == 403


# --- HTTP: request checks ----------------------------------------------------

def test_foreign_host_header_is_refused(server):
    assert call(server, "GET", "/api/state", headers={"Host": "evil.example"})[0] == 403
    assert call(server, "GET", "/api/state", headers={"Host": "localhost:1"})[0] == 200


def test_cross_origin_post_is_refused(server):
    body = {"path": "models/quad.awd"}
    status, data = call(server, "POST", "/api/convert", body, {"Origin": "http://evil.example"})
    assert status == 403 and "cross-origin" in data["error"]
    port = server.server_address[1]
    same = {"Origin": f"http://127.0.0.1:{port}"}
    assert call(server, "POST", "/api/convert", body, same)[0] == 200


def test_post_must_be_json(server):
    headers = {"Content-Type": "text/plain"}
    assert call(server, "POST", "/api/convert", {"path": "models/quad.awd"}, headers)[0] == 415
    host, port = server.server_address[:2]
    conn = http.client.HTTPConnection(host, port, timeout=30)
    conn.request("POST", "/api/convert", body=b"[1, 2]",
                 headers={"Content-Type": "application/json"})
    assert conn.getresponse().status == 400
    conn.close()


def test_post_to_an_unknown_route(server):
    assert call(server, "POST", "/api/jobs", {"path": "models/quad.awd"})[0] == 404


def test_serve_needs_an_existing_folder(tmp_path):
    with pytest.raises(OptionError, match="no such folder"):
        serve(root=tmp_path / "missing", open_browser=False)


# --- opening another folder ----------------------------------------------------

def test_state_names_the_channels_and_whether_folders_can_be_opened(server, workspace):
    status, state = call(server, "GET", "/api/state")
    assert status == 200 and state["switchable"] is True
    assert state["channels"][0] == "diffuse" and "normal" in state["channels"]
    assert App(workspace, switchable=False).state()["switchable"] is False


def test_browse_lists_the_folders_of_a_folder(server, workspace):
    (workspace / ".hidden").mkdir()
    (workspace / "node_modules").mkdir()
    status, here = call(server, "GET", "/api/browse")
    assert status == 200
    assert here["path"] == str(workspace.resolve()) and here["name"] == "assets"
    assert here["parent"] == str(workspace.resolve().parent)
    assert [f["name"] for f in here["folders"]] == ["models", "textures"]
    assert here["models"] == 0
    assert here["places"][0]["name"] == "Home"

    status, models = call(server, "GET", "/api/browse?path=" + quote(here["folders"][0]["path"]))
    assert status == 200 and models["models"] == 2 and models["folders"] == []


@pytest.mark.parametrize("path, status", [
    ("models", 400),                       # not absolute
    ("{root}/nowhere", 404),
    ("{root}/notes.txt", 404),             # a file, not a folder
])
def test_browse_refuses_what_is_not_a_folder(server, workspace, path, status):
    path = path.format(root=workspace.as_posix())
    assert call(server, "GET", "/api/browse?path=" + quote(path))[0] == status


def test_open_shows_another_folder(server, workspace, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "ship.awd").write_bytes(quad_file("ship"))
    assert call(server, "GET", "/api/preview?path=models/quad.awd")[0] == 200

    status, state = call(server, "POST", "/api/open", {"path": str(other)})
    assert status == 200 and state["select"] is None
    assert state["root"] == str(other.resolve())
    assert state["output"] == str(other.resolve() / "awaykit-out")
    status, listing = call(server, "GET", "/api/files?kind=model")
    assert [f["path"] for f in listing["files"]] == ["ship.awd"]
    assert call(server, "GET", "/api/preview?path=models/quad.awd")[0] == 404

    status, result = convert(server, "ship.awd")
    assert status == 200 and (other / "awaykit-out" / "ship.glb").is_file()


def test_open_a_file_opens_its_folder_and_names_the_file(server, workspace, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "ship.awd").write_bytes(quad_file("ship"))
    status, state = call(server, "POST", "/api/open", {"path": str(other / "ship.awd")})
    assert status == 200 and state["root"] == str(other.resolve()) and state["select"] == "ship.awd"


def test_open_keeps_an_output_folder_given_at_the_start(workspace, tmp_path):
    out = tmp_path / "out"
    app = App(workspace, out)
    app.open(str(workspace / "models"))
    assert app.root == (workspace / "models").resolve() and app.output == out.resolve()


@pytest.mark.parametrize("body, status", [
    ({}, 400),
    ({"path": 3}, 400),
    ({"path": "models"}, 400),
    ({"path": "{root}/nowhere"}, 404),
])
def test_open_rejects_bad_requests(server, workspace, body, status):
    body = {k: v.format(root=workspace.as_posix()) if isinstance(v, str) else v for k, v in body.items()}
    assert call(server, "POST", "/api/open", body)[0] == status


def test_a_server_others_can_reach_shows_one_folder_only(workspace, tmp_path):
    app = App(workspace, switchable=False)
    for action in (lambda: app.browse(""), lambda: app.open(str(tmp_path))):
        with pytest.raises(RequestError) as refused:
            action()
        assert refused.value.status == 403
    with pytest.raises(RequestError):
        app.texture(str(tmp_path / "secret.txt"))


# --- textures chosen by hand, markers and objects left out ------------------------

def test_convert_with_a_chosen_texture(server, workspace, tmp_path):
    Image.new("RGB", (8, 8), (10, 200, 10)).save(workspace / "textures" / "green.png")
    status, result = convert(server, "models/quad.awd", format="gltf",
                             texture_overrides={"diffuse": "textures/green.png"})
    assert status == 200
    folder = workspace / "awaykit-out" / "models" / "quad"
    [texture] = folder.glob("*.png")
    assert Image.open(texture).size == (8, 8)

    # a file anywhere on the machine, while the page may open any folder
    Image.new("RGB", (16, 16), (10, 10, 200)).save(tmp_path / "blue.png")
    status, result = convert(server, "models/quad.awd", format="gltf",
                             texture_overrides={"color": str(tmp_path / "blue.png")})
    assert status == 200 and Image.open(texture).size == (16, 16)

    status, result = convert(server, "models/quad.awd", texture_overrides={"diffuse": None})
    assert status == 200 and result["summary"]["textures"] == 0


@pytest.mark.parametrize("chosen, status", [
    ("diffuse", 400),
    ({"diffuse": 3}, 400),
    ({"shine": "textures/panel.atf"}, 400),
    ({"diffuse": "textures/nothing.png"}, 404),
    ({"diffuse": "notes.txt"}, 400),
])
def test_convert_rejects_bad_texture_choices(server, chosen, status):
    assert convert(server, "models/quad.awd", texture_overrides=chosen)[0] == status


def test_preview_takes_chosen_textures_markers_and_exclusions(server, workspace):
    def preview(query=""):
        status, data = call(server, "GET", "/api/preview?path=models/quad.awd" + query)
        assert status == 200
        return glb_json(data)

    assert len(preview().get("images", [])) == 1
    assert "images" not in preview("&tex.diffuse=")
    assert len(preview("&tex.diffuse=textures/panel.atf")["images"]) == 1
    assert call(server, "GET", "/api/preview?path=models/quad.awd&tex.shine=x.png")[0] == 400

    marked = preview("&marker=qu")
    [node] = [n for n in marked["nodes"] if n.get("name") == "quad"]
    assert "mesh" not in node and node["extras"] == {"marker": True}
    assert "meshes" not in preview("&exclude=qu*&exclude=other")


def test_preview_params_read_repeated_names_and_texture_choices():
    assert _preview_params({"tex.diffuse": "a.png", "tex.normal": ""},
                           {"marker": ["gun_", ""], "exclude": ["*_shadow", "hull"]}) == {
        "markers": ["gun_"], "exclude": ["*_shadow", "hull"],
        "texture_overrides": {"diffuse": "a.png", "normal": None},
    }


def test_a_chosen_texture_that_changes_makes_a_new_preview(workspace):
    app = App(workspace)
    source = workspace / "models" / "quad.awd"
    chosen = {"texture_overrides": {"diffuse": "textures/panel.atf"}}
    first = app.preview(source, chosen)
    assert app.preview(source, chosen) is first and app.preview(source) is not first


def test_convert_a_cube_map_writes_its_six_faces(server, workspace):
    from tests.builders import atf_blocks_file, dxt1_block
    face = [dxt1_block(0xF800, 0x001F, [0] * 16), b"", b""]
    (workspace / "textures" / "sky.atf").write_bytes(
        atf_blocks_file(3, 4, 4, [face] * 6, cube=True))
    status, result = convert(server, "textures/sky.atf")
    assert status == 200
    assert result["summary"] == {"width": 4, "height": 4, "faces": 6}
    assert [item["path"] for item in result["files"]] == [
        f"@out/textures/sky/sky_{name}.png" for name in ("negx", "posx", "negy", "posy",
                                                         "negz", "posz")]
    out = workspace / "awaykit-out" / "textures"
    assert Image.open(out / "sky" / "sky_posy.png").size == (4, 4)
    # A texture named like one of the faces is another file, not that face.
    (workspace / "textures" / "sky_posy.atf").write_bytes(
        atf_blocks_file(3, 8, 8, [[dxt1_block(0x07E0, 0x001F, [0] * 16) * 4, b"", b"", b""]]))
    status, result = convert(server, "textures/sky_posy.atf")
    assert status == 200 and result["files"][0]["path"] == "@out/textures/sky_posy.png"
    assert Image.open(out / "sky_posy.png").size == (8, 8)
    assert Image.open(out / "sky" / "sky_posy.png").size == (4, 4)


def test_convert_atf_to_other_formats(server, workspace):
    out = workspace / "awaykit-out" / "textures"
    for fmt, name in (("webp", "panel.webp"), ("jpg", "panel.jpg"), ("tga", "panel.tga")):
        status, result = convert(server, "textures/panel.atf", format=fmt, quality=80)
        assert status == 200 and result["files"][0]["path"] == f"@out/textures/{name}"
        assert Image.open(out / name).size == (4, 4)
    status, result = convert(server, "textures/panel.atf", format="dds")
    assert status == 200 and result["files"][0]["name"] == "panel.dds"
    assert result["summary"]["levels"] == 1 and result["summary"]["encoding"] in ("DXT1", "DXT5")
    assert (out / "panel.dds").read_bytes()[:4] == b"DDS "
    assert convert(server, "textures/panel.atf", format="glb")[0] == 400
    assert convert(server, "textures/panel.atf", format="webp", quality=0)[0] == 400
    assert call(server, "GET", "/api/state")[1]["texture_formats"] == [
        "png", "webp", "jpeg", "tga", "dds"]


def test_convert_takes_a_texture_format(server, workspace):
    status, result = convert(server, "models/quad.awd", texture_format="webp", texture_quality=70)
    assert status == 200
    assert convert(server, "models/quad.awd", texture_format="gif")[0] == 400
    assert convert(server, "models/quad.awd", texture_quality="high")[0] == 400
    assert convert(server, "models/quad.awd", format="obj", texture_format="webp")[0] == 400


# --- particle effects ----------------------------------------------------------

def _effects(workspace):
    """A loose effect, an archive of one with its texture, one of two, and a plain archive."""
    from tests.builders import effect_json

    def archive(name, files):
        with zipfile.ZipFile(workspace / "fx" / name, "w") as zf:
            for member, data in files.items():
                zf.writestr(member, data)

    spark = io.BytesIO()
    Image.new("RGBA", (8, 8), (255, 200, 40, 255)).save(spark, "PNG")
    (workspace / "fx").mkdir()
    (workspace / "fx" / "lonely.awp").write_text(effect_json("gone.png"))
    archive("boom.zip", {"boom.awp": effect_json("spark.png", velocity=(90, 0, 0)),
                         "spark.png": spark.getvalue()})
    archive("pack.zip", {"a.awp": effect_json(), "more/b.awp": effect_json()})
    archive("photos.zip", {"readme.txt": "no effect in here"})
    (workspace / "fx" / "torn.zip").write_bytes(b"PK not an archive")


def _finished(server, job):
    for _ in range(200):
        job = call(server, "GET", f"/api/job?id={job['id']}")[1]
        if job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("the job did not end")


def test_effects_are_listed(server, workspace):
    _effects(workspace)
    listing = call(server, "GET", "/api/files?kind=effect")[1]
    assert [f["path"] for f in listing["files"]] == ["fx/boom.zip", "fx/lonely.awp", "fx/pack.zip"]
    assert listing["counts"]["effect"] == 3
    # An archive that gets an effect later is seen again.
    with zipfile.ZipFile(workspace / "fx" / "photos.zip", "a") as zf:
        zf.writestr("late.awp", "{}")
    server.RequestHandlerClass.app._listing = None
    assert call(server, "GET", "/api/files?kind=effect")[1]["total"] == 4


def test_info_of_an_effect(server, workspace):
    _effects(workspace)
    info = call(server, "GET", "/api/info?path=fx/boom.zip")[1]
    assert info["type"] == "effect" and info["effect"] == "boom.awp" and info["duration"] > 0
    assert info["layers"][0]["found"] is True and info["file"] == "fx/boom.zip"
    assert call(server, "GET", "/api/info?path=fx/lonely.awp")[1]["layers"][0]["found"] is False
    # Of several effects the first is shown until another is asked for.
    pack = call(server, "GET", "/api/info?path=fx/pack.zip")[1]
    assert pack["effects"] == ["a.awp", "more/b.awp"] and pack["effect"] == "a.awp"
    assert call(server, "GET", "/api/info?path=fx/pack.zip&effect=more/b.awp")[1]["name"] == "b"
    assert call(server, "GET", "/api/info?path=fx/pack.zip&effect=c")[0] == 400


def test_effect_preview_is_one_picture_of_its_frames(server, workspace):
    _effects(workspace)
    response, body = call(server, "GET", "/api/effect?path=fx/boom.zip&frames=5&resolution=32",
                          raw=True)
    facts = json.loads(response.getheader("X-Effect"))
    assert response.status == 200 and response.getheader("Content-Type") == "image/png"
    assert facts == {"frames": 5, "size": 32, "columns": 3, "duration": facts["duration"],
                     "warnings": []}
    sheet = Image.open(io.BytesIO(body))
    assert sheet.size == (96, 64) and sheet.getbbox() is not None
    assert sheet.crop((64, 32, 96, 64)).getbbox() is None       # the sixth place is empty
    again = call(server, "GET", "/api/effect?path=fx/boom.zip&frames=5&resolution=32", raw=True)
    assert again[1] == body
    response, _ = call(server, "GET", "/api/effect?path=fx/lonely.awp&frames=2&resolution=32",
                       raw=True)
    assert json.loads(response.getheader("X-Effect"))["warnings"] == ["texture not found: gone.png"]
    for query in ("path=fx/boom.zip&frames=0", "path=fx/boom.zip&frames=many",
                  "path=fx/boom.zip&resolution=4096", "path=fx/boom.zip&margin=nan",
                  "path=fx/boom.zip&duration=0", "path=fx/boom.zip&duration=long",
                  "path=fx/boom.zip&elevation=120", "path=models/quad.awd"):
        assert call(server, "GET", f"/api/effect?{query}")[0] == 400, query


def test_effect_preview_of_a_part_and_from_another_height(server, workspace):
    """The length and the camera a render takes are the preview's too."""
    _effects(workspace)
    base = "/api/effect?path=fx/boom.zip&frames=4&resolution=32"
    whole, plain = call(server, "GET", base, raw=True)
    part, short = call(server, "GET", base + "&duration=0.25", raw=True)
    assert json.loads(part.getheader("X-Effect"))["duration"] == 0.25
    assert json.loads(whole.getheader("X-Effect"))["duration"] != 0.25 and short != plain
    above, top = call(server, "GET", base + "&elevation=90", raw=True)
    assert above.status == 200 and top != plain
    assert call(server, "GET", base + "&duration=&elevation=45", raw=True)[1] == plain


def test_effect_frames_are_drawn_as_a_job(server, workspace):
    _effects(workspace)
    status, job = call(server, "POST", "/api/effect/render", {
        "path": "fx/boom.zip", "frames": 4, "resolution": 48, "sheet_columns": 2, "crop": True})
    assert status == 200 and job["kind"] == "render" and job["path"] == "fx/boom.zip"
    job = _finished(server, job)
    assert job["state"] == "done" and job["done"] == job["total"] == 4, job
    result = job["result"]
    out = workspace / "awaykit-out" / "fx" / "boom_frames"
    assert result["ref"] == "@out/fx/boom_frames" and result["name"] == "boom"
    assert result["frames"][0] == "@out/fx/boom_frames/boom_0001.png" and len(result["frames"]) == 4
    assert result["sheet"] == "@out/fx/boom_frames/boom_sheet.png" and (out / "boom_sheet.png").is_file()
    assert result["size"] == list(Image.open(out / "boom_0001.png").size)
    assert result["size"][0] <= 48 and result["points"] is None and result["blend"] is None
    assert result["animated"] is None and result["fps"] == 4.0     # one second, four frames
    # The frames as one animated picture too, which the page can then show.
    job = _finished(server, call(server, "POST", "/api/effect/render", {
        "path": "fx/boom.zip", "frames": 3, "resolution": 32, "animated": "webp", "fps": 15,
        "loop": False, "matte": "#000000"})[1])
    assert job["result"]["animated"] == "@out/fx/boom_frames/boom_anim.webp"
    assert job["result"]["fps"] == 15
    with Image.open(out / "boom_anim.webp") as moving:
        assert moving.n_frames == 3 and moving.info["loop"] == 1
    response, _ = call(server, "GET", "/api/file?path=@out/fx/boom_frames/boom_anim.webp",
                       raw=True)
    assert response.status == 200 and response.getheader("Content-Type") == "image/webp"
    # One effect of an archive that holds several, with a texture that is missing.
    job = _finished(server, call(server, "POST", "/api/effect/render", {
        "path": "fx/pack.zip", "effect": "more/b.awp", "frames": 1, "resolution": 32})[1])
    assert job["result"]["name"] == "b" and job["result"]["sheet"] is None
    # The effects of a pack get a folder of the pack's, clear of others named the same.
    assert job["result"]["ref"] == "@out/fx/pack/b_frames"
    assert (workspace / "awaykit-out" / "fx" / "pack" / "b_frames" / "b_0001.png").is_file()
    job = _finished(server, call(server, "POST", "/api/effect/render", {
        "path": "fx/lonely.awp", "frames": 1, "resolution": 32})[1])
    assert job["warnings"] == ["texture not found: gone.png"]
    # Half a second of it, seen from above: an animated picture as long as that.
    job = _finished(server, call(server, "POST", "/api/effect/render", {
        "path": "fx/boom.zip", "frames": 4, "resolution": 32, "duration": 0.5,
        "elevation": 90})[1])
    assert job["state"] == "done" and job["result"]["fps"] == 8.0, job


def test_effect_render_refuses(server, workspace):
    _effects(workspace)
    for body in ({"path": "models/quad.awd"}, {"path": "fx/boom.zip", "frames": 0},
                 {"path": "fx/boom.zip", "resolution": 8}, {"path": "fx/boom.zip", "frames": 2.5},
                 {"path": "fx/boom.zip", "effect": 3}, {"path": "fx/boom.zip", "effect": "nope"},
                 {"path": "fx/boom.zip", "padding": -1}, {"path": "fx/boom.zip", "margin": "wide"},
                 {"path": "fx/boom.zip", "duration": 0}, {"path": "fx/boom.zip", "duration": "all"},
                 {"path": "fx/boom.zip", "elevation": 91}, {"path": "fx/boom.zip", "elevation": True},
                 {"path": "fx/boom.zip", "animated": "mp4"}, {"path": "fx/boom.zip", "animated": 1},
                 {"path": "fx/boom.zip", "fps": 0}, {"path": "fx/boom.zip", "fps": "quick"},
                 {"path": "fx/boom.zip", "loop": "yes"}, {"path": "fx/boom.zip", "matte": "red"}):
        assert call(server, "POST", "/api/effect/render", body)[0] == 400, body
    assert call(server, "POST", "/api/effect/render", {"path": "fx/none.awp"})[0] == 404
