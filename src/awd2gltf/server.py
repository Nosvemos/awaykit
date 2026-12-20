"""A small local web server for browsing, previewing and converting files.

``awd2gltf ui`` serves ``web/index.html`` and a JSON API over the files in one
folder (the *root*). Converted files go to an output folder, ``awd2gltf-out``
inside the root unless told otherwise, mirroring the root's folder layout.

Only the standard library is used. The server is meant for the local machine:
it rejects foreign ``Host`` headers (DNS rebinding), cross-origin writes and
any path outside the root and output folders.
"""
from __future__ import annotations

import ipaddress
import json
import mimetypes
import os
import tempfile
import threading
import time
import traceback
import webbrowser
import zipfile
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import __version__
from . import textures as tex
from .build import ConvertOptions
from .convert import FORMATS
from .errors import Awd2GltfError, OptionError

WEB_DIR = Path(__file__).resolve().parent / "web"
MAX_BODY = 1 << 20
MAX_FILES = 500_000
MAX_ARCHIVE_FILES = 64
LISTING_TTL = 10.0
PREVIEW_CACHE_BYTES = 256 << 20
LISTED = {".awd": "model", ".atf": "texture", ".png": "texture", ".jpg": "texture",
          ".jpeg": "texture"}
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv"}
OUT_PREFIX = "@out/"
ASSET_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
               ".woff2": "font/woff2", ".svg": "image/svg+xml", ".png": "image/png"}


class RequestError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class App:
    """State shared by every request: the folders and two small caches."""

    def __init__(self, root: Path, output: Path | None = None,
                 texture_dirs: list[Path] | None = None):
        self.root = root.resolve()
        self.output = (output or self.root / "awd2gltf-out").resolve()
        self.texture_dirs = [d.resolve() for d in texture_dirs or ()]
        self.lock = threading.Lock()
        self.preview_lock = threading.Lock()
        self._listing: tuple[float, list[dict]] | None = None
        self._previews: OrderedDict[tuple, bytes] = OrderedDict()

    # paths ------------------------------------------------------------------
    def resolve(self, ref: str) -> Path:
        """A client path (relative to the root, or ``@out/...``) as a checked file path."""
        if not isinstance(ref, str) or not ref or "\0" in ref:
            raise RequestError(400, "missing path")
        base, rel = (self.output, ref[len(OUT_PREFIX):]) if ref.startswith(OUT_PREFIX) \
            else (self.root, ref)
        path = (base / rel).resolve()
        if path != base and base not in path.parents:
            raise RequestError(403, "path is outside the served folders")
        return path

    def source(self, ref: str) -> Path:
        """Like :meth:`resolve`, for a file that must exist."""
        path = self.resolve(ref)
        if not path.is_file():
            raise RequestError(404, f"no such file: {ref}")
        return path

    def ref(self, path: Path) -> str | None:
        """The client path of a file, or ``None`` when it is outside both folders."""
        path = path.resolve()
        if path == self.output or self.output in path.parents:
            return OUT_PREFIX + path.relative_to(self.output).as_posix()
        if self.root in path.parents:
            return path.relative_to(self.root).as_posix()
        return None

    def search_dirs(self, source: Path) -> list[Path]:
        dirs = [*self.texture_dirs]
        for candidate in (self.root / "textures", self.root):
            if candidate.is_dir() and candidate not in dirs and candidate != source.parent:
                dirs.append(candidate)
        return dirs

    # listing ----------------------------------------------------------------
    def _walk(self) -> list[dict]:
        """Every listed file, cached for a few seconds (folders can be huge)."""
        now = time.monotonic()
        with self.lock:
            if self._listing is not None and now - self._listing[0] < LISTING_TTL:
                return self._listing[1]
        out: list[dict] = []
        stack = [(str(self.root), "")]
        while stack and len(out) < MAX_FILES:
            folder, rel = stack.pop()
            try:
                with os.scandir(folder) as entries:
                    items = sorted(entries, key=lambda e: e.name.lower())
            except OSError:
                continue
            subdirs = []
            for entry in items:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name in SKIP_DIRS or entry.name.startswith(".") \
                            or Path(entry.path) == self.output:   # results are not sources
                        continue
                    subdirs.append((entry.path, f"{rel}{entry.name}/"))
                    continue
                kind = LISTED.get(os.path.splitext(entry.name)[1].lower())
                if kind is None:
                    continue
                try:
                    size = entry.stat().st_size
                except OSError:
                    continue
                out.append({"path": rel + entry.name, "kind": kind, "size": size})
            stack.extend(reversed(subdirs))
        with self.lock:
            self._listing = (time.monotonic(), out)
        return out

    def files(self, kind: str = "", query: str = "", limit: int = 500) -> dict:
        """Listed files of one kind whose path contains every word of ``query``."""
        words = query.lower().split()
        found = [f for f in self._walk() if all(w in f["path"].lower() for w in words)]
        counts = {name: sum(f["kind"] == name for f in found) for name in ("model", "texture")}
        counts["atf"] = sum(f["path"].lower().endswith(".atf") for f in found)
        matches = [f for f in found if not kind or f["kind"] == kind]
        return {"files": matches[:limit], "total": len(matches), "counts": counts}

    # work -------------------------------------------------------------------
    def info(self, source: Path) -> dict:
        """``awd2gltf info`` of a file, with texture paths the page can load."""
        from .describe import describe

        info = describe(source, self.search_dirs(source))
        if info.get("type") == "awd":
            info["textures"] = [
                {"channel": channel, "name": Path(path).name, "path": self.ref(Path(path))}
                for channel, path in info["textures"].items()]
        info["file"] = self.ref(source)
        info["bytes"] = source.stat().st_size
        return info

    def preview(self, source: Path, params: dict | None = None) -> bytes:
        """A GLB of ``source`` for the 3D viewer, kept in memory while it is unchanged.

        ``params`` are conversion options as in a convert request, so the viewer
        shows the model the way it would be exported.
        """
        from .awd import read
        from .build import build_model
        from .gltf import write_glb

        options = _options(params or {}, self.search_dirs(source))
        stat = source.stat()
        key = (str(source), stat.st_mtime_ns, stat.st_size,
               tuple(getattr(options, name) for name in PREVIEW_OPTIONS))
        with self.preview_lock:
            if key in self._previews:
                self._previews.move_to_end(key)
                return self._previews[key]
            model = build_model(read(source), source, options)
            with tempfile.TemporaryDirectory(prefix="awd2gltf-") as tmp:
                data = write_glb(model, Path(tmp) / "preview.glb")[0].read_bytes()
            self._previews[key] = data
            while len(self._previews) > 1 and \
                    sum(map(len, self._previews.values())) > PREVIEW_CACHE_BYTES:
                self._previews.popitem(last=False)
            return data

    def target(self, source: Path, fmt: str) -> Path:
        """Where a conversion is written: the source's place in the root, under the output.

        One-file results (GLB, PNG) sit beside each other; glTF and OBJ write
        several files, so each model gets a folder of its own.
        """
        folder = self.output
        if self.root in source.parents:
            folder = self.output / source.parent.relative_to(self.root)
        if fmt in ("gltf", "obj"):
            folder = folder / source.stem
        return folder / f"{source.stem}.{fmt}"

    def convert(self, source: Path, params: dict) -> dict:
        """Convert a model (GLB, glTF, OBJ) or an ATF texture (PNG) into the output folder."""
        suffix = source.suffix.lower()
        fmt = params.get("format") or ("png" if suffix == ".atf" else "glb")
        if suffix == ".atf":
            if fmt != "png":
                raise OptionError("ATF textures convert to png")
            from .atf import atf_to_png

            target = self.target(source, "png")
            target.parent.mkdir(parents=True, exist_ok=True)
            width, height = atf_to_png(source, target)
            return self._result([target], {"width": width, "height": height}, [])
        if suffix != ".awd":
            raise OptionError(f"cannot convert {source.suffix or 'this'} files")
        if fmt not in FORMATS:
            raise OptionError(f"format must be one of {', '.join(FORMATS)}")
        from .convert import convert

        options = _options(params, self.search_dirs(source))
        result = convert(source, self.target(source, fmt), fmt, options)
        summary = result.summary()
        facts = {key: summary[key] for key in ("meshes", "vertices", "triangles", "materials")}
        facts["textures"] = len(summary["textures"])
        facts["animations"] = summary["animations"]
        return self._result(result.files, facts, result.warnings)

    def _result(self, files: list[Path], summary: dict, warnings: list[str]) -> dict:
        return {"files": [{"path": self.ref(f), "name": f.name, "size": f.stat().st_size}
                          for f in files],
                "folder": str(files[0].parent), "summary": summary, "warnings": list(warnings)}

    def archive(self, refs: list[str]) -> tuple[str, bytes]:
        """A zip of converted files, for results that are more than one file."""
        if not 0 < len(refs) <= MAX_ARCHIVE_FILES:
            raise RequestError(400, f"name 1 to {MAX_ARCHIVE_FILES} files")
        paths = [self.source(ref) for ref in refs]
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in {p.name: p for p in paths}.values():   # one entry per file name
                archive.write(path, path.name)
        return f"{paths[0].stem}.zip", buffer.getvalue()


# --- HTTP -------------------------------------------------------------------

def _options(params: dict, texture_dirs: list[Path]) -> ConvertOptions:
    """The conversion options of a request body, checked for type."""

    def names(key: str) -> tuple[str, ...]:
        value = params.get(key) or []
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise OptionError(f"{key} must be a list of names")
        return tuple(value)

    def number(key: str, default: float, kind: type = float):
        value = params.get(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise OptionError(f"{key} must be a number")
        return kind(value)

    origin = params.get("origin", "keep")
    if not isinstance(origin, str):
        raise OptionError("origin must be text")
    return ConvertOptions(
        texture_dirs=texture_dirs,
        find_textures=bool(params.get("textures", True)),
        clips=names("clips"),
        animations=bool(params.get("animations", True)),
        skip_nodes=names("skip_nodes"),
        scale=number("scale", 1.0),
        origin=origin,
        recompute_normals=bool(params.get("recompute_normals", False)),
        double_sided=bool(params.get("double_sided", False)),
        unlit=bool(params.get("unlit", False)),
        max_texture_size=number("max_texture_size", 0, int),
    )


#: The options a preview request may carry, by their ConvertOptions names.
PREVIEW_OPTIONS = ("find_textures", "scale", "origin", "recompute_normals", "double_sided",
                   "unlit", "max_texture_size")


def _preview_params(query: dict[str, str]) -> dict:
    """The options in a preview URL, as the body of a convert request would give them."""
    params: dict = {}
    for key in ("textures", "recompute_normals", "double_sided", "unlit"):
        if key in query:
            params[key] = query[key] not in ("", "0", "false")
    for key, kind in (("scale", float), ("max_texture_size", int)):
        if key in query:
            try:
                params[key] = kind(query[key])
            except ValueError:
                raise OptionError(f"{key} must be a number") from None
    if "origin" in query:
        params["origin"] = query["origin"]
    return params


def _host_allowed(host: str, bound: str) -> bool:
    name = host.rsplit(":", 1)[0] if not host.startswith("[") else host[1:host.find("]")]
    name = name.lower()
    if name in ("localhost", bound.lower()) or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback or name == bound
    except ValueError:
        return False


class Handler(BaseHTTPRequestHandler):
    server_version = f"awd2gltf/{__version__}"
    app: App  # set on the subclass made by make_server

    def log_message(self, fmt, *args):  # quiet: the page shows what happened
        pass

    # responses --------------------------------------------------------------
    def _send(self, status: int, body, content_type: str = "application/json",
              download: str | None = None) -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if download:
            safe = download.replace("\\", "_").replace('"', "_")
            self.send_header("Content-Disposition", f'attachment; filename="{safe}"')
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except ConnectionError:
                pass

    def _send_path(self, path: Path, content_type: str | None = None,
                   download: bool = False) -> None:
        if not path.is_file():
            raise RequestError(404, "not found")
        ctype = content_type or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix.lower() == ".glb":
            ctype = "model/gltf-binary"
        self._send(200, path.read_bytes(), ctype, path.name if download else None)

    def _fail(self, exc: BaseException) -> None:
        if isinstance(exc, RequestError):
            return self._send(exc.status, {"error": str(exc)})
        if isinstance(exc, (OptionError, Awd2GltfError)):
            # Paths read better relative to the folder the page is showing.
            return self._send(400, {"error": str(exc).replace(f"{self.app.root}{os.sep}", "")})
        traceback.print_exc()
        self._send(500, {"error": f"internal error: {exc!r}"})

    # request checks ---------------------------------------------------------
    def _check(self) -> None:
        host = self.headers.get("Host")
        if host is None or not _host_allowed(host, self.server.server_address[0]):
            raise RequestError(403, "request host is not allowed")
        if self.command != "POST":
            return
        origin = self.headers.get("Origin")
        if origin is not None and urlsplit(origin).netloc.lower() != host.lower():
            raise RequestError(403, "cross-origin requests are not allowed")
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":   # forces a CORS preflight for foreign pages
            raise RequestError(415, "Content-Type must be application/json")

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise RequestError(400, "invalid Content-Length") from None
        if not 0 <= length <= MAX_BODY:
            raise RequestError(413, "request body too large")
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            raise RequestError(400, "invalid JSON") from None
        if not isinstance(body, dict):
            raise RequestError(400, "JSON body must be an object")
        return body

    # routes -----------------------------------------------------------------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            self._check()
            url = urlsplit(self.path)
            lists = parse_qs(url.query)
            query = {k: v[-1] for k, v in lists.items()}
            route = url.path
            app = self.app
            download = query.get("download") == "1"
            if route in ("/", "/index.html"):
                return self._send_path(WEB_DIR / "index.html", "text/html; charset=utf-8")
            if route.startswith("/assets/"):
                return self._asset(route[len("/assets/"):])
            if route == "/api/state":
                return self._send(200, {"version": __version__, "root": str(app.root),
                                        "output": str(app.output), "formats": list(FORMATS)})
            if route == "/api/files":
                try:
                    limit = min(max(int(query.get("limit", 500)), 1), 5000)
                except ValueError:
                    raise RequestError(400, "limit must be a number") from None
                return self._send(200, app.files(query.get("kind", ""), query.get("q", ""), limit))
            if route == "/api/info":
                return self._send(200, app.info(app.source(query.get("path", ""))))
            if route == "/api/file":
                return self._send_path(app.resolve(query.get("path", "")), download=download)
            if route == "/api/image":
                return self._image(app.source(query.get("path", "")), download)
            if route == "/api/preview":
                path = app.source(query.get("path", ""))
                if path.suffix.lower() != ".awd":
                    return self._send_path(path)
                return self._send(200, app.preview(path, _preview_params(query)),
                                  "model/gltf-binary")
            if route == "/api/archive":
                name, data = app.archive(lists.get("path", []))
                return self._send(200, data, "application/zip", name)
            raise RequestError(404, "not found")
        except Exception as exc:
            self._fail(exc)

    def do_POST(self):
        try:
            self._check()
            body = self._body()
            if urlsplit(self.path).path != "/api/convert":
                raise RequestError(404, "not found")
            app = self.app
            result = app.convert(app.source(body.get("path", "")), body)
            return self._send(200, result)
        except Exception as exc:
            self._fail(exc)

    # helpers ----------------------------------------------------------------
    def _asset(self, name: str) -> None:
        """A file of the built page. Types are fixed: the system's table can be wrong."""
        ctype = ASSET_TYPES.get(Path(name).suffix.lower())
        if ctype is None or "/" in name or "\\" in name or name.startswith("."):
            raise RequestError(404, "not found")
        self._send_path(WEB_DIR / "assets" / name, ctype)

    def _image(self, path: Path, download: bool) -> None:
        """Any texture (ATF included) as PNG, for the browser."""
        if path.suffix.lower() in (".png", ".jpg", ".jpeg"):
            return self._send_path(path, download=download)
        image = tex.load(tex.TextureSource(path=path))
        buffer = BytesIO()
        image.save(buffer, "PNG")
        self._send(200, buffer.getvalue(), "image/png",
                   f"{path.stem}.png" if download else None)


def make_server(app: App, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": app})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def serve(host: str = "127.0.0.1", port: int = 8765, root: Path = Path("."),
          output: Path | None = None, texture_dirs: list[Path] | None = None,
          open_browser: bool = True) -> None:
    root = Path(root)
    if not root.is_dir():
        raise OptionError(f"no such folder: {root}")
    app = App(root, output, texture_dirs)
    try:
        server = make_server(app, host, port)
    except OSError as exc:
        raise OptionError(f"cannot listen on {host}:{port}: {exc.strerror or exc}") from exc
    url = f"http://{'localhost' if host in ('127.0.0.1', '::1') else host}:{server.server_port}/"
    print(f"awd2gltf {__version__} serving {app.root}")
    print(f"  converted files go to {app.output}")
    print(f"  open {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, (url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
    finally:
        server.server_close()
