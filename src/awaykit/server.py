"""A small local web server for browsing, previewing and converting files.

``awaykit ui`` serves ``web/index.html`` and a JSON API over the files in one
folder (the *root*). Converted files go to an output folder, ``awaykit-out``
inside the root unless told otherwise, mirroring the root's folder layout.

Only the standard library is used. The server is meant for the local machine:
it rejects foreign ``Host`` headers (DNS rebinding), cross-origin writes and
any path outside the root and output folders. While it listens on the local
machine only, the page may also browse the machine's folders and open another
one as the root; a server bound to a network address keeps the folder it was
started with.

Blender work goes through the same server: turntable renders run as jobs the
page can follow and cancel, and a model can be opened in a Blender window.
"""
from __future__ import annotations

import contextlib
import dataclasses
import functools
import ipaddress
import json
import math
import mimetypes
import os
import re
import socket
import string
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import webbrowser
import zipfile
from collections import OrderedDict
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from PIL import Image

from . import __version__, blender
from . import textures as tex
from .build import ConvertOptions
from .convert import FORMATS
from .errors import AwaykitError, BlenderError, OptionError
from .files import input_files
from .jobs import RUNNING, Busy, Job, Jobs

WEB_DIR = Path(__file__).resolve().parent / "web"
#: what an ATF texture can be written as
TEXTURE_FORMATS = ("png", "webp", "jpeg", "tga", "dds")
MAX_BODY = 1 << 20
MAX_FILES = 500_000
MAX_ARCHIVE_FILES = 64
MAX_FOLDER_FILES = 20_000
FRAME_LINE = re.compile(r"\[awaykit\] frame (\d+)/(\d+)")
LISTING_TTL = 10.0
PREVIEW_CACHE_BYTES = 256 << 20
LISTED = {".awd": "model", ".atf": "texture", ".png": "texture", ".jpg": "texture",
          ".jpeg": "texture", ".awp": "effect", ".zip": "effect"}
KINDS = ("model", "texture", "effect")
EFFECT_SUFFIXES = (".awp", ".zip")
EFFECT_CACHE_BYTES = 64 << 20
#: the smallest and the largest edge of a thumbnail, and how many are kept in memory
THUMBNAIL_EDGES = (16, 256)
THUMBNAILS_KEPT = 2048
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv"}
PLACES = ("Desktop", "Documents", "Downloads")
OUT_PREFIX = "@out/"
ASSET_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
               ".woff2": "font/woff2", ".svg": "image/svg+xml", ".png": "image/png"}
FILE_TYPES = {".glb": "model/gltf-binary", ".png": "image/png", ".gif": "image/gif",
              ".webp": "image/webp", ".json": "application/json"}
#: What a file of the person's may be shown as inside the page's own address. Anything
#: else, a web page or an SVG drawing with a script in it above all, is only downloaded.
INLINE_TYPES = ("image/", "model/", "audio/", "video/")
INLINE_EXACT = ("application/json", "text/plain")
#: seconds a connection may stay silent before its thread is given up
SOCKET_TIMEOUT = 60


class RequestError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class App:
    """State shared by every request: the folders and two small caches."""

    def __init__(self, root: Path | None, output: Path | None = None,
                 texture_dirs: list[Path] | None = None, *, switchable: bool = True,
                 blender_exe: str | None = None):
        #: the shown folder; ``None`` until the page opens one (the desktop application
        #: starts that way)
        self.root = root.resolve() if root is not None else None
        self.fixed_output = output is not None
        self.output = (output or self.root / "awaykit-out").resolve() \
            if output is not None or self.root is not None else None
        self.texture_dirs = [d.resolve() for d in texture_dirs or ()]
        #: whether the page may browse folders and open another one as the root
        self.switchable = switchable
        self.lock = threading.Lock()
        self.preview_lock = threading.Lock()
        self._listing: tuple[float, list[dict]] | None = None
        #: a preview, the files read for it and what those looked like then
        self._previews: OrderedDict[tuple, tuple[bytes, list[str], tuple]] = OrderedDict()
        #: conversions under way: the folder is not switched under them
        self._active = 0
        self._effects: OrderedDict[tuple, dict] = OrderedDict()
        #: small pictures of textures for the file list, by path, date, size and edge
        self._thumbnails: OrderedDict[tuple, bytes] = OrderedDict()
        #: whether an archive holds an effect, by its path, with the file's size and date
        self._archives: dict[str, tuple[tuple[int, int], bool]] = {}
        #: the Blender to use, or ``None`` to look for one
        self.blender_exe = blender_exe
        self._blender: dict | None = None
        self.jobs = Jobs()

    # paths ------------------------------------------------------------------
    def resolve(self, ref: str) -> Path:
        """A client path (relative to the root, or ``@out/...``) as a checked file path."""
        if not isinstance(ref, str) or not ref or "\0" in ref:
            raise RequestError(400, "missing path")
        base, rel = (self.output, ref[len(OUT_PREFIX):]) if ref.startswith(OUT_PREFIX) \
            else (self.root, ref)
        if base is None:
            raise RequestError(409, "no folder is open")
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
        if self.output is not None and (path == self.output or self.output in path.parents):
            return OUT_PREFIX + path.relative_to(self.output).as_posix()
        if self.root is not None and self.root in path.parents:
            return path.relative_to(self.root).as_posix()
        return None

    def texture(self, ref: str) -> Path:
        """An image file chosen for a texture channel.

        A path inside the served folders, or any image on the machine while
        the page may open folders anyway.
        """
        if not isinstance(ref, str) or not ref or "\0" in ref:
            raise RequestError(400, "missing texture path")
        path = Path(ref) if self.switchable and Path(ref).is_absolute() else self.resolve(ref)
        if path.suffix.lower() not in tex.IMAGE_EXTENSIONS:
            raise OptionError(f"not an image file: {ref}")
        if not path.is_file():
            raise RequestError(404, f"no such file: {ref}")
        return path

    def state(self) -> dict:
        return {"version": __version__,
                "root": None if self.root is None else str(self.root),
                "output": None if self.output is None else str(self.output),
                "home": str(Path.home()),
                "formats": list(FORMATS), "channels": list(tex.CHANNELS),
                "texture_formats": list(TEXTURE_FORMATS),
                "switchable": self.switchable}

    # folders ----------------------------------------------------------------
    def _need_switchable(self) -> None:
        if not self.switchable:
            raise RequestError(403, "this server shows one folder only")

    def browse(self, path: str = "") -> dict:
        """The folders inside ``path`` (the root when empty), for the folder picker."""
        self._need_switchable()
        folder = _folder(path) if path else self.root or Path.home()
        folders: list[dict] = []
        models = 0
        try:
            with os.scandir(folder) as entries:
                for entry in sorted(entries, key=lambda e: e.name.lower()):
                    try:
                        is_dir = entry.is_dir()
                    except OSError:
                        continue
                    if not is_dir:
                        models += entry.name.lower().endswith(".awd")
                    elif not entry.name.startswith((".", "$")) and entry.name not in SKIP_DIRS:
                        folders.append({"name": entry.name, "path": entry.path})
        except OSError as exc:
            raise RequestError(403, f"cannot read {folder}: {exc.strerror or exc}") from None
        parent = folder.parent
        return {"path": str(folder), "name": folder.name or str(folder),
                "parent": None if parent == folder else str(parent),
                "folders": folders, "models": models, "places": _places()}

    def open(self, path: str) -> dict:
        """Serve another folder. A file opens its folder and is named in ``select``."""
        self._need_switchable()
        if not isinstance(path, str) or not path or "\0" in path:
            raise RequestError(400, "missing path")
        if self.jobs.running():
            raise RequestError(409, "a render is running; wait for it or cancel it first")
        target = Path(path).expanduser()
        if not target.is_absolute():
            raise RequestError(400, "give the full path of a folder")
        select = None
        if target.is_file():
            select, target = target.name, target.parent
        root = _folder(str(target))
        with self.lock:
            if self._active:
                # its files would land in the new folder, named after the old one
                raise RequestError(409, "a conversion is running; wait for it to finish first")
            self.root = root
            if not self.fixed_output:
                self.output = root / "awaykit-out"
            self._listing = None
            self._archives.clear()
        with self.preview_lock:
            self._previews.clear()
            self._effects.clear()
        return {**self.state(), "select": select}

    @contextlib.contextmanager
    def working(self):
        """While this is open the shown folder stays: :meth:`open` refuses to switch it."""
        with self.lock:
            self._active += 1
        try:
            yield
        finally:
            with self.lock:
                self._active -= 1

    def search_dirs(self, source: Path) -> list[Path]:
        dirs = [*self.texture_dirs]
        for candidate in (self.root / "textures", self.root) if self.root is not None else ():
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
            root = self.root
        if root is None:
            return []
        out: list[dict] = []
        stack = [(str(root), "")]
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
                suffix = os.path.splitext(entry.name)[1].lower()
                kind = LISTED.get(suffix)
                if kind is None:
                    continue
                try:
                    stat = entry.stat()
                except OSError:
                    continue
                if suffix == ".zip" and not self._holds_effect(entry.path, stat):
                    continue             # an archive of something else
                out.append({"path": rel + entry.name, "kind": kind, "size": stat.st_size})
            stack.extend(reversed(subdirs))
        with self.lock:
            if root == self.root:   # the folder may have been switched meanwhile
                self._listing = (time.monotonic(), out)
        return out

    def _holds_effect(self, path: str, stat: os.stat_result) -> bool:
        """Whether a zip archive has an ``.awp`` file in it; remembered while it is unchanged."""
        key = (stat.st_size, stat.st_mtime_ns)
        known = self._archives.get(path)
        if known is None or known[0] != key:
            try:
                with zipfile.ZipFile(path) as archive:
                    found = any(name.lower().endswith(".awp") for name in archive.namelist())
            except (OSError, zipfile.BadZipFile):
                found = False
            known = self._archives[path] = (key, found)
        return known[1]

    def files(self, kind: str = "", query: str = "", limit: int = 500, offset: int = 0,
              refresh: bool = False) -> dict:
        """Listed files of one kind whose path contains every word of ``query``.

        ``offset`` leaves out that many of them, to read a long list a part at a
        time. ``refresh`` reads the folder again rather than answer from the
        cache. ``counts`` is of the files the query matches, ``all`` of every
        listed file.
        """
        def count(files: list[dict]) -> dict:
            counts = {name: sum(f["kind"] == name for f in files) for name in KINDS}
            counts["atf"] = sum(f["path"].lower().endswith(".atf") for f in files)
            return counts

        if refresh:
            with self.lock:
                self._listing = None
        listed = self._walk()
        words = query.lower().split()
        found = [f for f in listed if all(w in f["path"].lower() for w in words)]
        matches = [f for f in found if not kind or f["kind"] == kind]
        counts = count(found)
        return {"files": matches[offset:offset + limit], "total": len(matches),
                "counts": counts, "all": count(listed) if words else counts}

    # work -------------------------------------------------------------------
    def info(self, source: Path, effect: str = "") -> dict:
        """``awaykit info`` of a file, with texture paths the page can load.

        ``effect`` names one of the effects of an archive that holds several.
        """
        from .describe import describe, describe_effect

        if source.suffix.lower() in EFFECT_SUFFIXES:
            info = describe_effect(source, self._effect(source, effect),
                                   self.search_dirs(source))
        else:
            info = describe(source, self.search_dirs(source))
        if info.get("type") == "awd":
            info["textures"] = [
                {"channel": channel, "name": Path(path).name, "path": self.ref(Path(path))}
                for channel, path in info["textures"].items()]
        info["file"] = self.ref(source)
        info["bytes"] = source.stat().st_size
        return info

    def thumbnail(self, source: Path, edge: int = 64) -> bytes:
        """A texture as a PNG no larger than ``edge`` pixels, kept while the file is unchanged."""
        if source.suffix.lower() not in tex.IMAGE_EXTENSIONS:
            raise OptionError(f"not a picture: {source.name}")
        edge = min(max(edge, THUMBNAIL_EDGES[0]), THUMBNAIL_EDGES[1])
        stat = source.stat()
        key = (str(source), stat.st_mtime_ns, stat.st_size, edge)
        with self.lock:
            kept = self._thumbnails.get(key)
            if kept is not None:
                self._thumbnails.move_to_end(key)
                return kept
        image = tex.load(tex.TextureSource(path=source))
        if image.mode not in ("RGB", "RGBA", "L", "LA"):
            image = image.convert("RGBA")
        # Shrinking only: a picture smaller than the edge is sent as it is.
        image.thumbnail((edge, edge), Image.Resampling.BILINEAR)
        buffer = BytesIO()
        image.save(buffer, "PNG")
        data = buffer.getvalue()
        with self.lock:
            self._thumbnails[key] = data
            while len(self._thumbnails) > THUMBNAILS_KEPT:
                self._thumbnails.popitem(last=False)
        return data

    def preview(self, source: Path, params: dict | None = None) -> bytes:
        """A GLB of ``source`` for the 3D viewer, kept in memory while it is unchanged.

        ``params`` are conversion options as in a convert request, so the viewer
        shows the model the way it would be exported.
        """
        from .awd import read
        from .build import build_model
        from .gltf import write_glb

        options = _options(params or {}, self.search_dirs(source), self.texture)
        stat = source.stat()
        chosen = tuple(sorted((channel, str(path), path.stat().st_mtime_ns if path else 0)
                              for channel, path in options.texture_overrides.items()))
        # A texture found by its name is part of the picture too: one that appears in a
        # searched folder, or changes after it was read, makes the kept preview old.
        key = (str(source), stat.st_mtime_ns, stat.st_size, chosen,
               tuple(getattr(options, name) for name in PREVIEW_OPTIONS),
               _pictures_stamp([source.parent, *options.texture_dirs]))
        with self.preview_lock:
            kept = self._previews.get(key)
            if kept is not None and _stamps(kept[1]) == kept[2]:
                self._previews.move_to_end(key)
                return kept[0]
            model = build_model(read(source), source, options)
            used = [name for name in input_files(model) if Path(name) != source]
            with tempfile.TemporaryDirectory(prefix="awaykit-") as tmp:
                data = write_glb(model, Path(tmp) / "preview.glb")[0].read_bytes()
            self._previews[key] = (data, used, _stamps(used))
            self._previews.move_to_end(key)
            while len(self._previews) > 1 and \
                    sum(len(kept[0]) for kept in self._previews.values()) > PREVIEW_CACHE_BYTES:
                self._previews.popitem(last=False)
            return data

    def _effect(self, source: Path, wanted: object = "") -> str | None:
        """The effect of an archive to use: the one asked for, or one the page can start with.

        An archive with several effects and none named like itself has no
        effect of its own; the page shows its first one until another is picked.
        """
        from . import particles

        if wanted:
            if not isinstance(wanted, str):
                raise OptionError("effect must be the name of an effect in the archive")
            return wanted
        if source.suffix.lower() != ".zip":
            return None
        members = particles.list_effects(source)
        stems = {os.path.splitext(m.replace("\\", "/").rsplit("/", 1)[-1])[0].casefold()
                 for m in members}
        if len(members) > 1 and source.stem.casefold() not in stems:
            return members[0]
        return None

    def effect_preview(self, source: Path, params: dict) -> dict:
        """The frames of an effect as one picture, for the page to play.

        The frames are small and laid out in a grid, row after row; the answer
        says how many there are, their size and how the grid is made.
        """
        from . import particles
        from .pictures import png_bytes

        if source.suffix.lower() not in EFFECT_SUFFIXES:
            raise OptionError("only particle effects have frames to play")
        frames = _whole(params, "frames", 32, 1, 120)
        resolution = _whole(params, "resolution", 256, 32, 512)
        margin = _number(params, "margin", 1.2)
        duration, elevation = _effect_view(params, frames, resolution, margin)
        member = self._effect(source, params.get("effect", ""))
        stat = source.stat()
        dirs = self.search_dirs(source)
        key = (str(source), stat.st_mtime_ns, stat.st_size, member, frames, resolution, margin,
               duration, elevation, _pictures_stamp([source.parent, *dirs]))
        with self.preview_lock:
            if key in self._effects:
                self._effects.move_to_end(key)
                return self._effects[key]
        opened = particles.open_effect(source, member, dirs)
        drawing = particles.Drawing(opened.effect, opened.find_texture, frames, resolution,
                                    margin, duration=duration, elevation=elevation)
        columns = math.ceil(math.sqrt(frames))
        sheet = Image.new("RGBA", (columns * resolution, math.ceil(frames / columns) * resolution))
        for index, image in enumerate(drawing):         # one frame at a time, as they are drawn
            sheet.paste(image, (index % columns * resolution, index // columns * resolution))
        answer = {"frames": frames, "size": resolution, "columns": columns,
                  "duration": drawing.duration,
                  "warnings": particles.warnings_of(opened, drawing, duration),
                  "sheet": png_bytes(sheet)}
        with self.preview_lock:
            self._effects[key] = answer
            while len(self._effects) > 1 and \
                    sum(len(kept["sheet"]) for kept in self._effects.values()) > EFFECT_CACHE_BYTES:
                self._effects.popitem(last=False)
        return answer

    def render_effect(self, source: Path, params: dict) -> Job:
        """Start drawing the frames of a particle effect as a job. No Blender is needed."""
        from . import particles

        if source.suffix.lower() not in EFFECT_SUFFIXES:
            raise OptionError("only particle effects are drawn here: models render with Blender")
        frames = _whole(params, "frames", 30, 1, 1000)
        resolution = _whole(params, "resolution", 256, 16, 4096)
        margin = _number(params, "margin", 1.2)
        duration, elevation = _effect_view(params, frames, resolution, margin)
        padding = _whole(params, "padding", 4, 0, 4096)
        columns = _whole(params, "sheet_columns", 0, 0, 1000)
        crop = bool(params.get("crop", False))
        moving = _animated(params)
        member = self._effect(source, params.get("effect", ""))
        dirs = self.search_dirs(source)
        name = particles.open_effect(source, member, dirs).effect.name    # fail now, not later
        folder = self.target(source, "glb").parent
        if source.suffix.lower() == ".zip" and len(particles.list_effects(source)) > 1:
            folder /= source.stem      # the effects of a pack stay clear of others of the same name
        folder /= f"{name}_frames"

        def work(job: Job) -> dict:
            def progress(done: int, total: int) -> None:
                job.done, job.total = done, total
                job.message = f"frame {done} of {total}"

            job.message = "simulating the particles"
            result = particles.render(source, folder, frames=frames, resolution=resolution,
                                      margin=margin, effect=member, texture_dirs=dirs, name=name,
                                      crop=crop, padding=padding, sheet_columns=columns or None,
                                      duration=duration, elevation=elevation,
                                      cancel=job.cancel, progress=progress, **moving)
            job.warnings += result.warnings
            job.done = job.total = len(result.frames)
            return {"folder": str(folder), "ref": self.ref(folder), "name": name,
                    "frames": [self.ref(f) for f in result.frames], "size": list(result.size),
                    "points": None, "sheet": self.ref(result.sheet) if result.sheet else None,
                    "animated": self.ref(result.animated) if result.animated else None,
                    "fps": result.fps, "blend": None}

        try:
            # The same kind as a Blender render: one set of frames is made at a time.
            return self.jobs.start("render", self.ref(source) or source.name, work, total=frames)
        except Busy:
            raise RequestError(409, "a render is already running") from None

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
        """Convert a model (GLB, glTF, OBJ) or an ATF texture (a picture) into the output folder."""
        suffix = source.suffix.lower()
        fmt = params.get("format") or ("png" if suffix == ".atf" else "glb")
        if suffix == ".atf":
            if fmt == "jpg":
                fmt = "jpeg"
            if fmt not in TEXTURE_FORMATS:
                raise OptionError(f"ATF textures convert to {', '.join(TEXTURE_FORMATS)}")
            from . import atf, pictures

            quality = params.get("quality", 90)
            pictures.check_quality(quality)
            target = self.target(source, "dds" if fmt == "dds" else pictures.suffix(fmt)[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            if fmt == "dds":      # the file's own blocks and mip levels; a cube map stays one file
                return self._result([target], atf.atf_to_dds(source, target), [])
            with open(source, "rb") as f:
                head = atf.read_header(f.read(16))
            if head.cube:
                # Six pictures, one for each face, in a folder of the cube map's own:
                # beside the others, sky_negx.png would also be what sky_negx.atf writes.
                folder = target.parent / source.stem
                folder.mkdir(parents=True, exist_ok=True)
                faces = atf.atf_to_face_images(source, folder, None, fmt, quality)
                return self._result(faces, {"width": head.width, "height": head.height,
                                            "faces": len(faces)}, [])
            width, height = atf.atf_to_image(source, target, None, fmt, quality)
            return self._result([target], {"width": width, "height": height}, [])
        if suffix != ".awd":
            raise OptionError(f"cannot convert {source.suffix or 'this'} files")
        if fmt not in FORMATS:
            raise OptionError(f"format must be one of {', '.join(FORMATS)}")
        from .convert import convert

        options = _options(params, self.search_dirs(source), self.texture)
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

    def archive_folder(self, ref: str) -> tuple[str, bytes]:
        """A zip of every file directly inside a folder of results."""
        folder = self.resolve(ref)
        if not ref.startswith(OUT_PREFIX) or not folder.is_dir():
            raise RequestError(404, f"no such folder of results: {ref}")
        paths = sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith("."))
        if not 0 < len(paths) <= MAX_FOLDER_FILES:
            raise RequestError(400, "the folder is empty or holds too many files")
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:   # PNGs are packed
            for path in paths:
                archive.write(path, path.name)
        return f"{folder.name}.zip", buffer.getvalue()

    # Blender ----------------------------------------------------------------
    def blender_state(self, refresh: bool = False) -> dict:
        """Whether Blender is there, what the add-on's state is and the render presets."""
        from .blender import extension
        from .render import ENGINES, PRESETS, SHADINGS, RenderOptions

        with self.lock:
            found = None if refresh else self._blender
        if found is None:
            try:
                exe = blender.find_blender(self.blender_exe)
                found = {"found": True, "path": str(exe),
                         "version": blender.blender_version(exe), "error": None}
            except BlenderError as exc:
                found = {"found": False, "path": None, "version": None, "error": str(exc)}
            with self.lock:
                self._blender = found
        return {**found, "addon": extension.installed(found["version"]),
                "local": self.switchable, "shadings": list(SHADINGS), "engines": list(ENGINES),
                "presets": {name: dataclasses.asdict(RenderOptions.preset(name))
                            for name in PRESETS}}

    def _need_local(self, what: str = "Blender") -> None:
        if not self.switchable:
            raise RequestError(403, f"{what} opens on the machine the server runs on; "
                                    "this server is used from another one")

    def reveal(self, ref: str) -> dict:
        """Show a file or a folder of the served folders in the system's file manager."""
        self._need_local("the file manager")
        path = self.resolve(ref)
        if not path.exists():
            raise RequestError(404, f"no such file or folder: {ref}")
        try:
            show_in_file_manager(path)
        except OSError as exc:
            raise OptionError(f"cannot open the file manager: {exc.strerror or exc}") from exc
        return {"path": str(path)}

    def open_in_blender(self, source: Path, params: dict) -> dict:
        """Open a model in a Blender window, converted with the request's options."""
        self._need_local()
        if source.suffix.lower() not in (".awd", *blender.MODEL_SUFFIXES):
            raise OptionError("only models open in Blender")
        options = _options(params, self.search_dirs(source), self.texture)
        exe = blender.open_models([source], options, blender=self.blender_exe)
        return {"blender": str(exe)}

    def install_addon(self) -> dict:
        """Install the AWD import add-on into Blender."""
        from .blender import extension

        self._need_local()
        used = extension.install(self.blender_exe)
        return {**used, "addon": True}

    def render(self, source: Path, params: dict) -> Job:
        """Start a turntable render of a model as a job."""
        from .render import render

        if source.suffix.lower() != ".awd":
            raise OptionError("only models can be rendered")
        options = _render_options(params)
        convert = _options(params, self.search_dirs(source), self.texture)
        exe = blender.find_blender(self.blender_exe)   # fail now, not inside the job
        folder = self.target(source, "glb").parent / f"{source.stem}_render"

        def work(job: Job) -> dict:
            def progress(line: str) -> None:
                frame = FRAME_LINE.match(line)
                if frame:
                    job.done, job.total = int(frame[1]), int(frame[2])
                    job.message = f"frame {frame[1]} of {frame[2]}"
                elif line.startswith("[awaykit] "):
                    job.warnings.append(line[len("[awaykit] "):])

            job.message = "starting Blender"
            result = render(source, folder, options, convert, blender_exe=exe,
                            progress=progress, cancel=job.cancel)
            job.warnings += result.warnings
            job.done = job.total = len(result.frames)

            def ref(path: Path | None) -> str | None:
                return self.ref(path) if path else None

            return {"folder": str(folder), "ref": self.ref(folder), "name": source.stem,
                    "frames": [self.ref(f) for f in result.frames], "size": list(result.size),
                    "points": ref(result.points), "sheet": ref(result.sheet),
                    "animated": ref(result.animated), "fps": result.fps,
                    "blend": ref(result.blend)}

        try:
            return self.jobs.start("render", self.ref(source) or source.name, work,
                                   total=options.frames)
        except Busy:
            raise RequestError(409, "a render is already running") from None

    def job(self, job_id: str) -> Job:
        job = self.jobs.get(job_id) if isinstance(job_id, str) else None
        if job is None:
            raise RequestError(404, "no such job")
        return job

    def cancel(self, job_id: str) -> dict:
        job = self.job(job_id)
        if job.state == RUNNING:
            job.cancel.set()
            job.message = "stopping"
        return job.public()

    def close(self, patience: float = 5.0) -> None:
        """Stop the running jobs and give them a moment: a render must not outlive the server."""
        for job in self.jobs.all():
            if job.state == RUNNING:
                job.cancel.set()
        deadline = time.monotonic() + patience
        while self.jobs.running() and time.monotonic() < deadline:
            time.sleep(0.05)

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

def _stamps(paths: list[str]) -> tuple:
    """The date and size of each file, to tell later whether one has changed."""
    out = []
    for path in paths:
        try:
            stat = os.stat(path)
            out.append((stat.st_mtime_ns, stat.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def _pictures_stamp(folders: list[Path]) -> int:
    """A number that changes when a picture right inside one of ``folders`` does.

    Added, removed, renamed or written again: each gives another number.
    """
    seen = []
    for folder in dict.fromkeys(str(f) for f in folders):
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if os.path.splitext(entry.name)[1].lower() not in tex.IMAGE_EXTENSIONS:
                        continue
                    try:
                        stat = entry.stat()
                    except OSError:
                        continue
                    seen.append((entry.path, stat.st_mtime_ns, stat.st_size))
        except OSError:
            continue
    return hash(tuple(sorted(seen)))


def _disposition(name: str) -> str:
    """A ``Content-Disposition`` header that offers a file under ``name``.

    A header holds Latin-1 only, so a name beyond ASCII goes in twice: once
    with its other letters replaced, once in full the way RFC 5987 writes it.
    """
    name = "".join(c for c in name if c.isprintable()).replace("\\", "_").replace('"', "_")
    name = name or "download"
    plain = "".join(c if c.isascii() else "_" for c in name)
    value = f'attachment; filename="{plain}"'
    if plain != name:
        value += f"; filename*=UTF-8''{quote(name, safe='')}"
    return value


def _folder(path: str) -> Path:
    """An existing folder named by its full path."""
    folder = Path(path).expanduser()
    if "\0" in path or not folder.is_absolute():
        raise RequestError(400, "give the full path of a folder")
    if not folder.is_dir():
        raise RequestError(404, f"no such folder: {path}")
    return folder.resolve()


def _places() -> list[dict]:
    """Starting points for the folder picker: the home folders and the drives."""
    home = Path.home()
    places = [{"name": "Home", "path": str(home)}]
    places += [{"name": name, "path": str(home / name)} for name in PLACES
               if (home / name).is_dir()]
    if os.name == "nt":
        drives = os.listdrives() if hasattr(os, "listdrives") else \
            [f"{letter}:\\" for letter in string.ascii_uppercase
             if os.path.isdir(f"{letter}:\\")]
        places += [{"name": drive.rstrip("\\"), "path": drive} for drive in drives]
    else:
        places.append({"name": "/", "path": "/"})
    return places


def _number(params: dict, key: str, default: float) -> float:
    """A number of a request, which may have come as text in a URL."""
    value = params.get(key, default)
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            value = None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise OptionError(f"{key} must be a number")
    return float(value)


def _whole(params: dict, key: str, default: int, low: int, high: int) -> int:
    value = _number(params, key, default)
    if int(value) != value or not low <= value <= high:
        raise OptionError(f"{key} must be a whole number from {low} to {high}")
    return int(value)


def _effect_view(params: dict, frames: int, resolution: int,
                 margin: float) -> tuple[float | None, float]:
    """How many seconds of an effect a request draws (None: all of it), and from how high."""
    from .particles.simulate import ELEVATION, check_options

    duration = None if params.get("duration") in (None, "") else _number(params, "duration", 0.0)
    elevation = _number(params, "elevation", ELEVATION)
    check_options(frames, resolution, margin, duration, elevation)
    return duration, elevation


def _animated(params: dict) -> dict:
    """What a request says of the animated picture of an effect's frames."""
    from . import animated

    fmt, fps, matte = params.get("animated"), params.get("fps"), params.get("matte")
    loop = params.get("loop", True)
    if fmt is not None and not isinstance(fmt, str):
        raise OptionError("animated must be gif, apng or webp")
    if not isinstance(loop, bool):
        raise OptionError("loop must be true or false")
    if fmt is not None:
        animated.check(fmt)
    animated.check("gif", fps, matte)
    return {"animated": fmt, "fps": fps, "loop": loop, "matte": matte}


def _options(params: dict, texture_dirs: list[Path],
             texture: Callable[[str], Path] = Path) -> ConvertOptions:
    """The conversion options of a request body, checked for type.

    ``texture`` turns the path a client names for a texture channel into a file.
    """

    def names(key: str) -> tuple[str, ...]:
        value = params.get(key) or []
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise OptionError(f"{key} must be a list of names")
        return tuple(value)

    def number(key: str, default: float, kind: type = float):
        value = params.get(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(value):
            raise OptionError(f"{key} must be a number")
        return kind(value)

    origin = params.get("origin", "keep")
    if not isinstance(origin, str):
        raise OptionError("origin must be text")
    chosen = params.get("texture_overrides") or {}
    if not isinstance(chosen, dict) or \
            not all(v is None or isinstance(v, str) for v in chosen.values()):
        raise OptionError("texture_overrides must map a channel to a file, or to null")
    return ConvertOptions(
        texture_dirs=texture_dirs,
        texture_overrides={tex.parse_channel(channel): None if ref is None else texture(ref)
                           for channel, ref in chosen.items()},
        find_textures=bool(params.get("textures", True)),
        markers=names("markers"),
        exclude=names("exclude"),
        clips=names("clips"),
        animations=bool(params.get("animations", True)),
        skip_nodes=names("skip_nodes"),
        scale=number("scale", 1.0),
        origin=origin,
        recompute_normals=bool(params.get("recompute_normals", False)),
        double_sided=bool(params.get("double_sided", False)),
        unlit=bool(params.get("unlit", False)),
        max_texture_size=number("max_texture_size", 0, int),
        texture_format=str(params.get("texture_format") or "png"),
        texture_quality=number("texture_quality", 90, int),
    )


def _render_options(params: dict):
    """The render options of a request: a ``preset`` and the ``render`` values over it."""
    from .render import RenderOptions

    preset = params.get("preset", "studio")
    chosen = params.get("render") or {}
    if not isinstance(preset, str):
        raise OptionError("preset must be text")
    if not isinstance(chosen, dict):
        raise OptionError("render must hold the render options")
    specs = {spec.name: str(spec.type) for spec in dataclasses.fields(RenderOptions)}
    unknown = sorted(set(chosen) - set(specs))
    if unknown:
        raise OptionError(f"unknown render option(s): {', '.join(unknown)}")
    values: dict = {}
    for name, value in chosen.items():
        kind = specs[name]
        if value is None and "None" in kind:
            values[name] = "" if name == "hdri" else None
        elif kind.startswith("tuple"):
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise OptionError(f"{name} must be a list of names")
            values[name] = tuple(value)
        elif kind.startswith("bool"):
            if not isinstance(value, bool):
                raise OptionError(f"{name} must be true or false")
            values[name] = value
        elif kind.startswith("str"):
            if not isinstance(value, str):
                raise OptionError(f"{name} must be text")
            values[name] = value
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or \
                (kind.startswith("int") and int(value) != value):
            raise OptionError(f"{name} must be a {'whole ' if kind.startswith('int') else ''}"
                              "number")
        else:
            values[name] = int(value) if kind.startswith("int") else float(value)
    hdri = values.get("hdri")
    if hdri and any(mark in hdri for mark in "/\\"):
        raise OptionError("hdri must be the name of one of Blender's studio lights")
    options = RenderOptions.preset(preset, **values)
    if options.hdri == "":
        options.hdri = None
    return options


#: The options a preview request may carry, by their ConvertOptions names.
PREVIEW_OPTIONS = ("find_textures", "markers", "exclude", "scale", "origin",
                   "recompute_normals", "double_sided", "unlit", "max_texture_size")
#: How a preview URL names a texture channel: ``tex.diffuse=<file>``, empty to drop it.
TEXTURE_PARAM = "tex."


def _preview_params(query: dict[str, str], lists: dict[str, list[str]] | None = None) -> dict:
    """The options in a preview URL, as the body of a convert request would give them.

    ``lists`` holds every value of the parameters that repeat (``marker``, ``exclude``).
    """
    params: dict = {}
    for key, name in (("marker", "markers"), ("exclude", "exclude")):
        values = [v for v in (lists or {}).get(key, []) if v]
        if values:
            params[name] = values
    chosen = {key[len(TEXTURE_PARAM):]: value or None
              for key, value in query.items() if key.startswith(TEXTURE_PARAM)}
    if chosen:
        params["texture_overrides"] = chosen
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


@functools.lru_cache(maxsize=1)
def _own_names() -> frozenset[str]:
    """What this machine is called on its network."""
    name = socket.gethostname().lower()
    return frozenset({name, f"{name}.local"} if name else ())


def _everywhere(bound: str) -> bool:
    """Whether a server bound to ``bound`` listens on every address of the machine."""
    try:
        return ipaddress.ip_address(bound).is_unspecified
    except ValueError:
        return False


def _host_allowed(host: str, bound: str) -> bool:
    """Whether a request's ``Host`` is a name this server answers to.

    A page elsewhere can point a name of its own at this machine and so read
    the answers; a name that is this machine's, or its address written out,
    cannot be made to do that.
    """
    name = host.rsplit(":", 1)[0] if not host.startswith("[") else host[1:host.find("]")]
    name = name.lower()
    if name in ("localhost", bound.lower()) or name.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return _everywhere(bound) and name in _own_names()
    return address.is_loopback or _everywhere(bound)


def _local_only(host: str) -> bool:
    """Whether a server bound to ``host`` can be reached from this machine only."""
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Handler(BaseHTTPRequestHandler):
    server_version = f"awaykit/{__version__}"
    app: App  # set on the subclass made by make_server
    timeout = SOCKET_TIMEOUT    # a request that stops half way does not keep its thread

    def log_message(self, fmt, *args):  # quiet: the page shows what happened
        pass

    # responses --------------------------------------------------------------
    def _send(self, status: int, body, content_type: str = "application/json",
              download: str | None = None, headers: dict[str, str] | None = None) -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        if "Cache-Control" not in (headers or {}):
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if download:
            self.send_header("Content-Disposition", _disposition(download))
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (ConnectionError, TimeoutError):
                pass

    def _send_path(self, path: Path, content_type: str | None = None,
                   download: bool = False, own: bool = False) -> None:
        """Send a file. ``own`` marks one of the person's files, not a part of the page."""
        if not path.is_file():
            raise RequestError(404, "not found")
        # The types of what a render leaves are fixed: the system's table can be wrong.
        ctype = content_type or FILE_TYPES.get(path.suffix.lower()) or \
            mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        headers = None
        if own:
            # Shown at this address a web page among the files could call the server as
            # the page itself does. Such a file is only ever downloaded, and whatever is
            # shown runs no script.
            headers = {"Content-Security-Policy": "sandbox; default-src 'none'"}
            kind = ctype.split(";", 1)[0].strip().lower()
            if kind == "image/svg+xml" or not (kind.startswith(INLINE_TYPES)
                                               or kind in INLINE_EXACT):
                ctype, download = "application/octet-stream", True
        self._send(200, path.read_bytes(), ctype, path.name if download else None, headers)

    def _fail(self, exc: BaseException) -> None:
        if isinstance(exc, RequestError):
            return self._send(exc.status, {"error": str(exc)})
        if isinstance(exc, (OptionError, AwaykitError)):
            # Paths read better relative to the folder the page is showing.
            text = str(exc)
            if self.app.root is not None:
                text = text.replace(f"{self.app.root}{os.sep}", "")
            return self._send(400, {"error": text})
        traceback.print_exc()
        self._send(500, {"error": f"internal error: {exc!r}"})

    # request checks ---------------------------------------------------------
    def _check(self) -> None:
        host = self.headers.get("Host")
        if host is None or not _host_allowed(host, self.server.server_address[0]):
            raise RequestError(403, "request host is not allowed")
        # A page of another site may not use the person's browser to read their files or
        # to have this machine look a folder up: the browser says where a request is from.
        calls = self.command == "POST" or urlsplit(self.path).path.startswith("/api/")
        origin = self.headers.get("Origin")
        if calls and origin is not None and urlsplit(origin).netloc.lower() != host.lower():
            raise RequestError(403, "cross-origin requests are not allowed")
        if calls and (self.headers.get("Sec-Fetch-Site") or "same-origin").lower() \
                not in ("same-origin", "none"):
            raise RequestError(403, "cross-origin requests are not allowed")
        if self.command != "POST":
            return
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":   # forces a CORS preflight for foreign pages
            raise RequestError(415, "Content-Type must be application/json")

    def _drain(self) -> None:
        """Take a refused request's body off the line before the answer goes out.

        Closing a connection with unread data on it resets it, and the browser
        then shows a broken connection where it should show the answer.
        """
        if self._taken:
            return
        self._taken = True
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if 0 < length <= MAX_BODY:
                self.rfile.read(length)
        except (ValueError, OSError):
            pass

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise RequestError(400, "invalid Content-Length") from None
        if not 0 <= length <= MAX_BODY:
            raise RequestError(413, "request body too large")
        self._taken = True
        try:
            raw = self.rfile.read(length)
        except (TimeoutError, OSError):
            raise RequestError(408, "the request body did not arrive") from None
        if len(raw) < length:
            raise RequestError(400, "the request body is shorter than its Content-Length")

        def no_number(name: str) -> float:      # NaN and Infinity are not JSON
            raise ValueError(name)
        try:
            body = json.loads(raw or b"{}", parse_constant=no_number)
        except (ValueError, RecursionError):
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
            lists = parse_qs(url.query, keep_blank_values=True)
            query = {k: v[-1] for k, v in lists.items()}
            route = url.path
            app = self.app
            download = query.get("download") == "1"
            if route in ("/", "/index.html"):
                return self._send_path(WEB_DIR / "index.html", "text/html; charset=utf-8")
            if route.startswith("/assets/"):
                return self._asset(route[len("/assets/"):])
            if route == "/api/state":
                return self._send(200, app.state())
            if route == "/api/browse":
                return self._send(200, app.browse(query.get("path", "")))
            if route == "/api/files":
                try:
                    limit = min(max(int(query.get("limit") or 500), 1), 5000)
                    offset = max(int(query.get("offset") or 0), 0)
                except ValueError:
                    raise RequestError(400, "limit and offset must be numbers") from None
                return self._send(200, app.files(query.get("kind", ""), query.get("q", ""), limit,
                                                 offset, query.get("refresh") == "1"))
            if route == "/api/info":
                return self._send(200, app.info(app.source(query.get("path", "")),
                                                query.get("effect", "")))
            if route == "/api/effect":
                answer = app.effect_preview(app.source(query.get("path", "")), query)
                return self._send(200, answer["sheet"], "image/png", headers={
                    "X-Effect": json.dumps({k: v for k, v in answer.items() if k != "sheet"})})
            if route == "/api/file":
                return self._send_path(app.resolve(query.get("path", "")), download=download,
                                       own=True)
            if route == "/api/image":
                return self._image(app.source(query.get("path", "")), download)
            if route == "/api/thumbnail":
                try:
                    edge = int(query.get("size") or 64)
                except ValueError:
                    raise RequestError(400, "size must be a number") from None
                # The page puts the file's size in the address, so a changed file is asked
                # for anew and the browser may keep this answer.
                return self._send(200, app.thumbnail(app.source(query.get("path", "")), edge),
                                  "image/png", headers={"Cache-Control": "private, max-age=600"})
            if route == "/api/preview":
                path = app.source(query.get("path", ""))
                if path.suffix.lower() != ".awd":
                    return self._send_path(path, own=True)
                return self._send(200, app.preview(path, _preview_params(query, lists)),
                                  "model/gltf-binary")
            if route == "/api/archive":
                name, data = app.archive_folder(query["folder"]) if "folder" in query \
                    else app.archive(lists.get("path", []))
                return self._send(200, data, "application/zip", name)
            if route == "/api/blender":
                return self._send(200, app.blender_state(query.get("refresh") == "1"))
            if route == "/api/jobs":
                return self._send(200, {"jobs": [job.public() for job in app.jobs.all()]})
            if route == "/api/job":
                return self._send(200, app.job(query.get("id", "")).public())
            raise RequestError(404, "not found")
        except Exception as exc:
            self._fail(exc)

    def do_POST(self):
        self._taken = False
        try:
            self._check()
            body = self._body()
            route = urlsplit(self.path).path
            app = self.app
            if route == "/api/convert":
                with app.working():
                    return self._send(200, app.convert(app.source(body.get("path", "")), body))
            if route == "/api/open":
                return self._send(200, app.open(body.get("path", "")))
            if route == "/api/render":
                return self._send(200, app.render(app.source(body.get("path", "")),
                                                  body).public())
            if route == "/api/effect/render":
                return self._send(200, app.render_effect(app.source(body.get("path", "")),
                                                         body).public())
            if route == "/api/job/cancel":
                return self._send(200, app.cancel(body.get("id", "")))
            if route == "/api/blender/open":
                return self._send(200, app.open_in_blender(app.source(body.get("path", "")),
                                                           body))
            if route == "/api/blender/addon":
                return self._send(200, app.install_addon())
            if route == "/api/reveal":
                return self._send(200, app.reveal(body.get("path", "")))
            raise RequestError(404, "not found")
        except Exception as exc:
            self._drain()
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
            return self._send_path(path, download=download, own=True)
        image = tex.load(tex.TextureSource(path=path))
        buffer = BytesIO()
        image.save(buffer, "PNG")
        self._send(200, buffer.getvalue(), "image/png",
                   f"{path.stem}.png" if download else None)


def make_server(app: App, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": app})
    # an address with a colon in it is an IPv6 one, which needs a socket of its own kind
    kind = type("Server", (ThreadingHTTPServer,), {
        "address_family": socket.AF_INET6 if ":" in host else socket.AF_INET,
        "daemon_threads": True})
    return kind((host, port), handler)


def show_in_file_manager(path: Path) -> None:
    """Open the system's file manager on a folder, or on a file's folder with the file marked."""
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
             "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        if path.is_dir():
            os.startfile(path)
        else:   # Explorer wants the quotes inside its own argument
            subprocess.Popen(f'explorer /select,"{path}"', **quiet)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)] if path.is_dir() else ["open", "-R", str(path)],
                         **quiet)
    else:
        subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)], **quiet)


def _stop_when_stdin_closes(server: ThreadingHTTPServer) -> None:
    """Stop the server once the program that started it goes away, however it ends."""
    def watch() -> None:
        try:
            while sys.stdin.buffer.read(4096):
                pass
        except (OSError, ValueError):
            pass
        server.shutdown()

    if sys.stdin is not None:
        threading.Thread(target=watch, daemon=True, name="awaykit-stdin").start()


def serve(host: str = "127.0.0.1", port: int = 8765, root: Path | None = Path("."),
          output: Path | None = None, texture_dirs: list[Path] | None = None,
          open_browser: bool = True, blender_exe: str | None = None,
          embedded: bool = False) -> None:
    """Serve the page until interrupted.

    ``root`` is the folder to show, a file to show in its folder, or ``None`` to
    start with no folder open. ``embedded`` is for a program that hosts the
    page, such as the desktop application: no browser is opened, the only
    output is one JSON line with the address, and the server stops when its
    standard input closes.
    """
    select = None
    if root is not None:
        root = Path(root)
        if root.is_file():
            select, root = root.name, root.parent
        elif not root.is_dir():
            raise OptionError(f"no such folder: {root}")
    app = App(root, output, texture_dirs, switchable=_local_only(host),
              blender_exe=blender_exe)
    try:
        server = make_server(app, host, port)
    except OSError as exc:
        raise OptionError(f"cannot listen on {host}:{port}: {exc.strerror or exc}") from exc
    name = host if embedded else "localhost" \
        if host in ("127.0.0.1", "::1") or _everywhere(host) else host
    name = f"[{name}]" if ":" in name else name
    url = f"http://{name}:{server.server_port}/" + (f"#{quote(select)}" if select else "")
    if embedded:
        print(json.dumps({"awaykit": __version__, "url": url, "port": server.server_port}),
              flush=True)
        _stop_when_stdin_closes(server)
    else:
        print(f"awaykit {__version__} serving {app.root or 'no folder yet'}")
        if app.output is not None:
            print(f"  converted files go to {app.output}")
        print(f"  open {url}  (Ctrl+C to stop)")
        if open_browser:
            threading.Timer(0.5, webbrowser.open, (url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        if not embedded:
            print("stopped")
    finally:
        app.close()
        server.server_close()
