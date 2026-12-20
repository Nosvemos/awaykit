"""The web UI server against other sites' pages, odd requests and files that change."""
import http.client
import socket
import threading
from urllib.parse import quote

import pytest
from PIL import Image

from awd2gltf.server import (
    App,
    RequestError,
    _disposition,
    _host_allowed,
    _own_names,
    make_server,
)
from tests.builders import quad_file
from tests.test_server import call


def get(server, path, **headers):
    response, payload = call(server, "GET", path, headers=headers, raw=True)
    return response, payload


# --- requests another site's page makes through the person's browser ----------------

@pytest.mark.parametrize("path", ["/api/state", "/api/browse?path=C%3A%5C", "/api/blender?refresh=1",
                                  "/api/file?path=notes.txt", "/api/files"])
def test_another_sites_page_cannot_call_the_server(server, path):
    for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
                    {"Origin": "https://evil.example"}):
        response, _ = get(server, path, **headers)
        assert response.status == 403, (path, headers)
    assert get(server, "/api/state", **{"Sec-Fetch-Site": "same-origin"})[0].status == 200
    assert get(server, "/api/state", **{"Sec-Fetch-Site": "none"})[0].status == 200


def test_a_link_from_another_site_still_opens_the_page(server):
    response, payload = get(server, "/", **{"Sec-Fetch-Site": "cross-site"})
    assert response.status == 200 and b"<!doctype html" in payload.lower()


def test_a_web_page_among_the_files_is_downloaded_never_shown(server, workspace):
    (workspace / "page.html").write_text("<script>fetch('/api/state')</script>")
    (workspace / "drawing.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    for name in ("page.html", "drawing.svg"):
        response, _ = get(server, f"/api/file?path={name}")
        assert response.status == 200
        assert response.getheader("Content-Type") == "application/octet-stream"
        assert response.getheader("Content-Disposition").startswith("attachment")
        assert "sandbox" in response.getheader("Content-Security-Policy")
    response, _ = get(server, "/api/file?path=models/quad_diffuse.png")
    assert response.getheader("Content-Type") == "image/png"
    assert response.getheader("Content-Disposition") is None
    assert "sandbox" in response.getheader("Content-Security-Policy")
    # the page itself must run its script
    assert get(server, "/")[0].getheader("Content-Security-Policy") is None


def test_download_names_beyond_latin_1(server, workspace):
    Image.new("RGB", (2, 2)).save(workspace / "gemi_şablon.png")
    response, payload = get(server, "/api/file?download=1&path=" + quote("gemi_şablon.png"))
    assert response.status == 200 and payload[:4] == b"\x89PNG"
    header = response.getheader("Content-Disposition")
    assert 'filename="gemi__ablon.png"' in header
    assert "filename*=UTF-8''gemi_%C5%9Fablon.png" in header
    assert _disposition('a"b\\c\r\nd.png') == 'attachment; filename="a_b_cd.png"'
    assert _disposition("\x00") == 'attachment; filename="download"'


# --- which names the server answers to ------------------------------------------------

def test_host_names_the_server_answers_to():
    assert _host_allowed("localhost:8765", "127.0.0.1")
    assert _host_allowed("[::1]:8765", "::1")
    assert not _host_allowed("evil.example:8765", "127.0.0.1")
    assert not _host_allowed("192.168.1.5:8765", "127.0.0.1")
    # listening on every address: reached by any of them, and by the machine's own name
    assert _host_allowed("192.168.1.5:8765", "0.0.0.0")
    assert _host_allowed("[fe80::1]:8765", "::")
    assert not _host_allowed("evil.example:8765", "0.0.0.0")
    for name in _own_names():
        assert _host_allowed(f"{name}:8765", "0.0.0.0")
        assert not _host_allowed(f"{name}:8765", "127.0.0.1")


def test_serves_on_an_ipv6_address(workspace):
    if not socket.has_ipv6:
        pytest.skip("no IPv6 here")
    try:
        httpd = make_server(App(workspace), "::1", 0)
    except OSError:
        pytest.skip("no IPv6 loopback here")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("::1", httpd.server_address[1], timeout=30)
        conn.request("GET", "/api/state", headers={"Host": f"[::1]:{httpd.server_address[1]}"})
        assert conn.getresponse().status == 200
        conn.close()
    finally:
        httpd.shutdown()
        httpd.server_close()


# --- requests that are not what they say -----------------------------------------------

def post_raw(server, body: bytes, length: int | None = None) -> int:
    host, port = server.server_address[:2]
    conn = http.client.HTTPConnection(host, port, timeout=30)
    conn.putrequest("POST", "/api/convert")
    conn.putheader("Host", f"127.0.0.1:{port}")
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Content-Length", str(len(body) if length is None else length))
    conn.endheaders(body)
    status = conn.getresponse().status
    conn.close()
    return status


@pytest.mark.parametrize("body", [
    b'{"path": "models/quad.awd", "scale": NaN}',
    b'{"path": "models/quad.awd", "max_texture_size": Infinity}',
    b'{"path": "models/quad.awd", "max_texture_size": 1e999}',
    b"[" * 100_000,
], ids=["nan", "infinity", "too large a number", "nested too deep"])
def test_numbers_and_bodies_that_are_not_json_are_bad_requests(server, body):
    assert post_raw(server, body) == 400


def test_a_body_that_never_arrives_frees_its_thread(server):
    server.RequestHandlerClass.timeout = 0.3
    assert post_raw(server, b'{"path": ', length=500) == 408


def test_a_preview_number_that_is_none_is_a_bad_request(server):
    for query in ("scale=inf", "scale=nan", "max_texture_size=1e999"):
        assert get(server, f"/api/preview?path=models/quad.awd&{query}")[0].status == 400


def test_a_file_named_like_a_picture_that_is_none(server, workspace):
    (workspace / "textures" / "fake.png").write_text("not a picture")
    response, payload = get(server, "/api/info?path=textures/fake.png")
    assert response.status == 400 and b"not a picture" in payload


# --- the folders -------------------------------------------------------------------------

def test_an_output_folder_without_a_shown_folder(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "quad.awd").write_bytes(quad_file())
    app = App(None, output=out)
    assert app.info(app.source("@out/quad.awd"))["type"] == "awd"
    assert app.files()["files"] == []


def test_the_folder_is_not_switched_under_a_conversion(workspace, tmp_path):
    app = App(workspace)
    with app.working():
        with pytest.raises(RequestError) as refused:
            app.open(str(tmp_path))
        assert refused.value.status == 409
    assert app.open(str(tmp_path))["root"] == str(tmp_path.resolve())


# --- previews of files that change ----------------------------------------------------------

def test_a_preview_follows_a_texture_found_by_its_name(workspace):
    app = App(workspace)
    quad = workspace / "models" / "quad.awd"
    first = app.preview(quad)
    assert app.preview(quad) is first                      # kept while nothing changes
    Image.new("RGB", (16, 16), (0, 0, 255)).save(workspace / "models" / "quad_diffuse.png")
    second = app.preview(quad)
    assert second != first
    (workspace / "models" / "quad_diffuse.png").unlink()
    third = app.preview(quad)
    assert third != second and len(third) < len(second)
    assert app.preview(quad) is third
