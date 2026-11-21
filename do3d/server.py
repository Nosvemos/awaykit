"""Tiny local web UI for the toolkit — Python stdlib only (no web framework).

Serves a single static page (do3d/web/index.html) plus a small JSON API that drives
the existing pipeline / render / fx functions and exposes the output files so the
browser can preview sprite turntables and download the glb.

    python -m do3d ui            # then open http://127.0.0.1:8765
"""
from __future__ import annotations

import email.utils
import errno
import hashlib
import ipaddress
import json
import os
import queue
import shutil
import socket
import stat
import sys
import tempfile
import threading
import time
import traceback
import webbrowser
from concurrent.futures import CancelledError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse, urlsplit

from do3d import config, fx_render, pipeline
from do3d import render as render_mod
from do3d.awd import parse_file
from do3d.errors import UserError
from do3d.outputs import awd_stems, frame_files, frame_pattern, natural_key, stems

if os.name == "nt":
    import msvcrt
else:
    import fcntl

WEB_DIR = config.WEB_DIR  # ships inside the package (do3d/web/index.html)
MAX_BODY_BYTES = 1 << 20          # job bodies are a few KB of options
_FINISHED = frozenset({"done", "error", "cancelled"})
_HISTORY_LIMIT = 200              # finished job records kept in memory
_CONTENT_TYPES = {
    "html": "text/html; charset=utf-8", "png": "image/png", "jpg": "image/jpeg",
    "jpeg": "image/jpeg", "webp": "image/webp", "json": "application/json",
    "zip": "application/zip", "glb": "model/gltf-binary", "gltf": "model/gltf+json",
    "bin": "application/octet-stream", "obj": "text/plain; charset=utf-8",
    "mtl": "text/plain; charset=utf-8", "txt": "text/plain; charset=utf-8",
}
_PAGE_CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
             "script-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; "
             "form-action 'none'; frame-ancestors 'none'")


class RequestError(Exception):
    """A client error that maps to an HTTP status and a JSON error message."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


_natural = natural_key


def _rel_url(abs_path):
    """Map an absolute path under OUT_DIR to a /out/... URL."""
    rel = os.path.relpath(abs_path, config.OUT_DIR).replace(os.sep, "/")
    return "/out/" + quote(rel, safe="/")


def _out_file(url_path: str) -> str | None:
    """Resolve a /out/... URL path to a file under OUT_DIR, or None if it escapes."""
    try:
        rel = unquote(url_path[len("/out/"):], errors="strict")
    except UnicodeDecodeError:
        return None
    parts = rel.split("/")
    if not rel or "\\" in rel or any(
            part in {"", ".", ".."} or ":" in part or "\0" in part for part in parts):
        return None
    base = os.path.realpath(config.OUT_DIR)
    target = os.path.realpath(os.path.join(base, *parts))
    try:
        inside = os.path.normcase(os.path.commonpath([base, target])) == \
            os.path.normcase(base)
    except ValueError:   # different drives on Windows
        return None
    return target if inside and target != base else None


def _check_name(value, field: str, required: bool = False) -> None:
    """Reject anything but a plain file basename for asset-like request fields."""
    if value is None or value == "":
        if required:
            raise RequestError(400, f"{field} is required")
        return
    if not isinstance(value, str):
        raise RequestError(400, f"{field} must be a string")
    if (len(value) > 255 or value in {".", ".."} or value != value.strip()
            or any(ch in value for ch in "/\\:") or any(ord(ch) < 32 for ch in value)):
        raise RequestError(400, f"{field} must be a plain file name")


def _validate_job_body(endpoint: str, body: dict, allow_local_paths: bool = False) -> None:
    """Check request fields that become file paths before a job is queued."""
    _check_name(body.get("name"), "name", required=True)
    for field in ("output_name", "design", "clip", "effect_preset", "effect_style"):
        value = body.get(field)
        if value is not None and not isinstance(value, str):
            raise RequestError(400, f"{field} must be a string")
    if endpoint == "/api/fx":
        try:
            frames = int(body.get("frames", 30))
            resolution = int(body.get("resolution", 256))
            margin = float(body.get("margin", 1.2))
        except (TypeError, ValueError, OverflowError):
            raise RequestError(400, "frames, resolution and margin must be numbers") from None
        try:
            fx_render.validate_options(frames, resolution, margin)
        except ValueError as e:
            raise RequestError(400, str(e)) from None
        return
    _check_name(body.get("overlay"), "overlay")
    textures = body.get("textures")
    if textures not in (None, ""):
        if not isinstance(textures, dict):
            raise RequestError(400, "textures must be an object of channel: ATF name")
        for channel, value in textures.items():
            if channel not in config.CHANNELS:
                raise RequestError(400, f"unknown texture channel '{channel}'")
            _check_name(value, f"textures.{channel}")
    hidden = body.get("hide_objects")
    if hidden is not None and (not isinstance(hidden, list)
                               or not all(isinstance(h, str) for h in hidden)):
        raise RequestError(400, "hide_objects must be a list of object names")
    if endpoint == "/api/render":
        _check_name(body.get("world_hdri"), "world_hdri")
        overrides = body.get("profile_overrides")
        if overrides is not None and not isinstance(overrides, dict):
            raise RequestError(400, "profile_overrides must be an object")
        # crop_align also accepts a metadata file path; only the CLI queue
        # (whose caller already has local file access) may use that form.
        if not allow_local_paths:
            _check_name(body.get("crop_align"), "crop_align")


def _host_allowed(host_header: str, server_name: str = "") -> bool:
    """Reject DNS-rebinding requests: only loopback/IP literals or this machine's name."""
    if "@" in host_header:
        return False
    try:
        hostname = urlsplit("//" + host_header).hostname
    except ValueError:
        return False
    if not hostname:
        return False
    hostname = hostname.rstrip(".")
    if hostname == "localhost" or hostname.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        pass
    allowed = {socket.gethostname().lower()}
    if server_name:
        allowed.add(server_name.lower())
    return hostname in allowed


def _reject_json_constant(name):
    raise ValueError(f"invalid JSON number {name}")


def _frame_urls(sprites_dir, name):
    return [_rel_url(p) for p in frame_files(sprites_dir, name)]


# --- API handlers (return python objects, serialised as JSON) ---------------

def api_list(q):
    kind = q.get("kind", ["meshes"])[0]
    groups = {
        "meshes": (config.MESHES_DIR, "*.awd"),
        "fx": (config.FX_DIR, "*.awd"),
        "effects": (config.FX_DIR, "*.zip"),
    }
    if kind not in groups:
        kind = "meshes"
    directory, pattern = groups[kind]
    if pattern == "*.awd":
        # Prefab3D text stubs share the .awd extension but cannot be parsed.
        items, _stubs = awd_stems(directory)
    else:
        items = stems(directory, pattern)
    return {"kind": kind, "items": items}


def api_info(q):
    name = q.get("name", [""])[0]
    _check_name(name, "name", required=True)
    fx = q.get("fx", ["0"])[0] == "1"
    src = config.FX_DIR if fx else config.MESHES_DIR
    scene = parse_file(os.path.join(src, f"{name}.awd"))
    tex_dir = config.FX_DIR if fx else config.TEXTURES_DIR
    objects = []
    for inst in scene.instances:
        geo = scene.geometry_for(inst)
        objects.append({"name": inst.name, "point": inst.is_point,
                        "verts": geo.vertex_count if geo else 0,
                        "tris": geo.triangle_count if geo else 0})
    return {"name": name, "objects": objects,
            "designs": {} if fx else config.designs_for(name),
            "default_appearance": config.appearance_ui_defaults(),
            "effect_presets": {
                key: {"label": preset["label"],
                      "appearance": config.appearance_ui_defaults(preset)}
                for key, preset in config.MESH_EFFECT_PRESETS.items()
            },
            "clips": [c.name for c in scene.clips],
            "textures": pipeline.detect_textures(name, tex_dir,
                                                  single_atf_fallback=fx),
            "channels": list(config.CHANNELS)}


def api_textures(q):
    """All available ATF basenames (textures/ + fx/), for the manual picker."""
    names = set()
    for d in (config.TEXTURES_DIR, config.FX_DIR):
        names.update(stems(d, "*.atf"))
    return {"items": sorted(names)}


def api_convert(body, progress=None, control=None):
    name = body["name"]
    fx = bool(body.get("fx"))
    export_name = config.safe_output_name(body.get("output_name"), name)
    glb = pipeline.convert(name, appearance_overrides={k:body[k] for k in config.APPEARANCE_KEYS if k in body},
                           effect_style=body.get("effect_style") or "softened",
                           effect_preset=body.get("effect_preset") or "auto",
                           gltf=bool(body.get("gltf")),
                           obj=bool(body.get("obj")), run=bool(body.get("run", True)), fx=fx,
                           textures=body.get("textures") or None,
                           design=body.get("design") or None,
                           clip=body.get("clip") or None,
                           overlay=body.get("overlay") or None,
                           output_name=export_name,
                           hide_objects=body.get("hide_objects") or None,
                           progress=progress,
                           cancel_event=control.cancel_event if control else None,
                           process_callback=control.set_process if control else None)
    scene = os.path.join(config.work_dir(export_name, _mesh_output_base(fx)),
                         f"{export_name}.scene.json")
    return {"ok": True,
            "glb": _rel_url(glb) if os.path.exists(glb) else None,
            "blend": _rel_url(glb[:-4] + ".blend") if os.path.exists(glb[:-4] + ".blend") else None,
            "scene": _rel_url(scene) if os.path.exists(scene) else None}


def api_render(body, progress=None, control=None):
    name = body["name"]
    fx = bool(body.get("fx"))
    export_name = config.safe_output_name(body.get("output_name"), name)
    ov = {k: v for k, v in body.items()
          if k in config.RENDER_DEFAULTS and v not in (None, "")}
    # Profile-controlled browser fields are defaults, not user overrides.
    # Only fields the user edited after selecting a preset are sent in this
    # explicit map; this also keeps older open UI tabs from masking the preset.
    for key in config.PROFILE_OVERRIDE_KEYS:
        ov.pop(key, None)
    profile_overrides = body.get("profile_overrides")
    if isinstance(profile_overrides, dict):
        for key, value in profile_overrides.items():
            if key in config.PROFILE_OVERRIDE_KEYS and value is not None:
                ov[key] = value
    sprites = render_mod.render(name, ov, fx=fx, textures=body.get("textures") or None,
                                design=body.get("design") or None,
                                effect_preset=body.get("effect_preset") or "auto",
                                appearance_overrides={
                                    key: body[key] for key in config.APPEARANCE_KEYS
                                    if key in body
                                },
                                clip=body.get("clip") or None,
                                overlay=body.get("overlay") or None,
                                output_name=export_name, progress=progress,
                                cancel_event=control.cancel_event if control else None,
                                process_callback=control.set_process if control else None,
                                cancel_check=control.check_cancelled if control else None)
    base = config.FX_OUT if fx else config.OUT_DIR
    coords = os.path.join(sprites, f"{export_name}_Coords.json")
    glb = os.path.join(config.model_dir(export_name, base), f"{export_name}.glb")
    return {"ok": True, "frames": _frame_urls(sprites, export_name),
            "coords": _rel_url(coords) if os.path.exists(coords) else None,
            "glb": _rel_url(glb) if os.path.exists(glb) else None,
            "blend": _rel_url(glb[:-4] + ".blend") if os.path.exists(glb[:-4] + ".blend") else None}


def api_fx(body, progress=None, control=None):
    name = body["name"]
    if progress:
        progress("simulating particles...")
    warnings = []
    sprites = fx_render.render(name, int(body.get("frames", 30)),
                               int(body.get("resolution", 256)),
                               float(body.get("margin", 1.2)),
                               output_name=body.get("output_name") or None,
                               warnings=warnings,
                               cancel_check=control.check_cancelled if control else None)
    export_name = config.safe_output_name(body.get("output_name"), name)
    archive = fx_render.frames_archive_path(sprites, export_name)
    return {"ok": True, "frames": _frame_urls(sprites, export_name),
            "archive": _rel_url(archive), "warnings": warnings}


# --- background jobs (so long Blender runs stream progress, don't block) -----

_JOBS: dict = {}
_LOCK = threading.Lock()
_SEQ = [0]
_QUEUE = queue.Queue()
_QUEUE_WAKE = threading.Event()
_QUEUE_PAUSED = [False]
_WORKER_STARTED = [False]
_RESERVED_OUTPUTS: dict[str, dict] = {}


def _try_output_lock(key: str):
    """Reserve an output basename across independent web and CLI workers."""
    lock_dir = os.path.join(tempfile.gettempdir(), "darkorbit-3d-tool-queue-locks")
    os.makedirs(lock_dir, exist_ok=True)
    lock_name = hashlib.sha256(key.encode("utf-8")).hexdigest() + ".lock"
    handle = open(os.path.join(lock_dir, lock_name), "a+b")  # noqa: SIM115 - held open by the caller as the lock
    try:
        if os.fstat(handle.fileno()).st_size == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                handle.close()
                return None
        else:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                handle.close()
                return None
        return handle
    except BaseException:
        if not handle.closed:
            handle.close()
        raise


class JobControl:
    """Progress and cancellation hooks shared by one queued operation."""

    def __init__(self, jid: str, job: dict):
        self.jid = jid
        self.job = job
        self.cancel_event = job["cancel_event"]

    def __call__(self, line: str):
        with _LOCK:
            if self.job["status"] in {"done", "error", "cancelled"}:
                return
            self.job["log"].append(str(line))
            del self.job["log"][:-200]

    def check_cancelled(self):
        if self.cancel_event.is_set():
            raise CancelledError("job cancelled")

    def set_process(self, process):
        with _LOCK:
            self.job["process"] = process
            cancel = self.cancel_event.is_set()
        if process is not None and cancel:
            pipeline.stop_process(process)


def _remove_queued_job_locked(jid: str) -> bool:
    """Remove a queued item and keep Queue's unfinished-task accounting valid."""
    with _QUEUE.mutex:
        for item in list(_QUEUE.queue):
            if item[0] != jid:
                continue
            _QUEUE.queue.remove(item)
            _QUEUE.unfinished_tasks -= 1
            if _QUEUE.unfinished_tasks == 0:
                _QUEUE.all_tasks_done.notify_all()
            _QUEUE.not_full.notify()
            return True
    return False


def _mesh_output_base(fx: bool) -> str:
    return config.FX_OUT if fx else config.OUT_DIR


def _reserve_output_locked(jid: str, endpoint: str, body: dict) -> tuple[str, str, dict]:
    asset = str(body.get("name") or "asset")
    requested = config.safe_output_name(body.get("output_name"), asset)
    is_effect = endpoint == "/api/fx"
    fx = bool(body.get("fx"))
    if is_effect:
        fx_render._archive_name(asset)
        sprites_dir = config.effect_sprites_dir(asset)
        base = config.FX_EFFECTS_OUT
        reservation_prefix = os.path.realpath(sprites_dir).casefold()
    else:
        base = _mesh_output_base(fx)
        sprites_dir = ""
        reservation_prefix = os.path.realpath(base).casefold()

    export_name = requested
    key = f"{reservation_prefix}|{export_name.casefold()}"
    reservation = _RESERVED_OUTPUTS.get(key)
    if reservation is None:
        reservation_handle = _try_output_lock(key)
        if reservation_handle is None:
            raise OSError(
                f"Export '{export_name}' is currently in use by another queue. "
                "Wait for that job to finish, then submit this export again.")
        reservation = {"jobs": set(), "handle": reservation_handle}
        _RESERVED_OUTPUTS[key] = reservation
    reservation["jobs"].add(jid)
    body["output_name"] = export_name
    if is_effect:
        cleanup = {"kind": "effect", "base": base, "directory": sprites_dir,
                   "export_name": export_name}
    else:
        cleanup = {"kind": "files", "base": base,
                   "path": config.mesh_dir(export_name, base),
                   "subdirs": list(_JOB_OUTPUT_SUBDIRS[endpoint])}
    return export_name, key, cleanup


#: Sub-folders of out/<export>/ a mesh job may write. A convert never touches
#: sprites/, so earlier sprites survive it; a render may rebuild the model.
_JOB_OUTPUT_SUBDIRS = {
    "/api/convert": ("model", "work"),
    "/api/render": ("model", "sprites", "work"),
}


def _remove_output_path(path: str) -> None:
    """Remove one output path without following a symlink at its root."""
    if os.path.islink(path) or os.path.isfile(path):
        os.remove(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


def _output_path(base: str, path: str) -> str:
    """Resolve an output path and ensure it stays beneath its configured base."""
    real_base = os.path.realpath(base)
    raw_path = os.path.abspath(path)
    if os.path.islink(raw_path):
        raise OSError(f"Refusing to replace symlink output: {raw_path}")
    real_path = os.path.realpath(raw_path)
    if not real_base or real_path == real_base or \
            os.path.commonpath([real_base, real_path]) != real_base:
        raise OSError(f"Output path is outside its configured folder: {raw_path}")
    return real_path


def _effect_output_names(directory: str, export_name: str) -> list[str]:
    if not os.path.isdir(directory):
        return []
    frames = frame_pattern(export_name)
    archive_names = {f"{export_name}_frames.zip".casefold(),
                     f"{export_name}_frames.zip.tmp".casefold()}
    return [filename for filename in os.listdir(directory)
            if frames.fullmatch(filename) or filename.casefold() in archive_names]


def _walk_output_files(target: str, subdirs) -> tuple[list[str], list[str]]:
    """Relative paths of the regular files and folders under ``target/<subdir>``.

    Symlinks are refused: rollback must never write through one.
    """
    files, dirs = [], []
    for sub in subdirs:
        root = os.path.join(target, sub)
        if os.path.islink(root):
            raise OSError(f"Refusing to back up symlink output: {root}")
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirs.append(os.path.relpath(dirpath, target))
            for name in dirnames + filenames:
                path = os.path.join(dirpath, name)
                if os.path.islink(path):
                    raise OSError(f"Refusing to back up symlink output: {path}")
            files.extend(os.path.relpath(os.path.join(dirpath, name), target)
                         for name in filenames)
    return files, dirs


def _file_state(path: str):
    try:
        info = os.stat(path)
    except OSError:
        return None
    return [info.st_size, info.st_mtime_ns]


def _begin_files_update(job: dict, base: str, spec: dict) -> None:
    """Copy the files a mesh job may overwrite so a failure can roll back.

    Files stay in place: the job reuses its own GLB/.blend/build stamp and the
    previous crop metadata, sprites are untouched by a convert, and nothing is
    renamed while another reader (e.g. the server streaming a GLB) holds it.
    """
    target = _output_path(base, spec["path"])
    backup = {"kind": "files", "directory": None, "target": target,
              "existed": os.path.isdir(target), "files": {}, "dirs": []}
    if backup["existed"]:
        files, dirs = _walk_output_files(target, spec["subdirs"])
        backup["dirs"] = dirs
        if files:
            backup["directory"] = tempfile.mkdtemp(
                prefix=".darkorbit-output-backup-", dir=base)
            try:
                for rel in files:
                    source = os.path.join(target, rel)
                    copy = os.path.join(backup["directory"], rel)
                    os.makedirs(os.path.dirname(copy), exist_ok=True)
                    shutil.copy2(source, copy)
                    backup["files"][rel] = _file_state(source)
            except BaseException:
                _remove_output_path(backup["directory"])
                raise
    job["_output_backup"] = backup
    job["_output_started"] = True


def _rollback_files_update(job: dict, spec: dict) -> int:
    """Undo a failed mesh job: drop files it created, restore those it changed."""
    backup = job["_output_backup"]
    target = _output_path(os.path.realpath(spec["base"]), spec["path"])
    if not backup["existed"]:
        if not os.path.lexists(target):
            return 0
        _remove_output_path(target)
        return 1
    files, dirs = _walk_output_files(target, spec["subdirs"])
    changed = 0
    for rel in files:
        if rel not in backup["files"]:
            os.remove(os.path.join(target, rel))
            changed += 1
    for rel, state in backup["files"].items():
        path = os.path.join(target, rel)
        if _file_state(path) != state:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            os.replace(os.path.join(backup["directory"], rel), path)
            changed += 1
    kept_dirs = set(backup["dirs"])
    for rel in sorted(dirs, key=len, reverse=True):
        if rel not in kept_dirs:
            try:
                os.rmdir(os.path.join(target, rel))
            except OSError as exc:
                if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                    raise
    return changed


def _begin_output_update(job: dict) -> None:
    """Prepare to roll back the files this job writes if it fails."""
    spec = job.get("cleanup") or {}
    base = os.path.realpath(spec.get("base", ""))
    os.makedirs(base, exist_ok=True)
    if spec.get("kind") == "files":
        _begin_files_update(job, base, spec)
        return

    if spec.get("kind") == "effect":
        directory = _output_path(base, spec["directory"])
        filenames = _effect_output_names(directory, spec["export_name"])
        if not filenames:
            job["_output_started"] = True
            return
        backup_dir = tempfile.mkdtemp(prefix=".darkorbit-output-backup-", dir=base)
        moved = []
        try:
            for filename in filenames:
                source = os.path.join(directory, filename)
                if os.path.islink(source) or not os.path.isfile(source):
                    raise OSError(f"Refusing to replace non-file effect output: {source}")
                os.replace(source, os.path.join(backup_dir, filename))
                moved.append(filename)
        except BaseException:
            os.makedirs(directory, exist_ok=True)
            for filename in moved:
                os.replace(os.path.join(backup_dir, filename),
                           os.path.join(directory, filename))
            _remove_output_path(backup_dir)
            raise
        job["_output_backup"] = {"kind": "effect", "directory": backup_dir,
                                 "target_directory": directory, "files": moved}
        job["_output_started"] = True
        return

    raise ValueError("unknown output reservation type")


def _restore_output_update(job: dict) -> tuple[int, bool]:
    """Discard failed partial output and restore the last successful export."""
    if not job.pop("_output_started", False):
        return 0, True
    spec = job.get("cleanup") or {}
    if spec.get("kind") == "files":
        try:
            removed = _rollback_files_update(job, spec)
        except (OSError, ValueError, KeyError):
            return -1, False
        return removed, _discard_output_backup(job)
    removed = _cleanup_job_outputs(job)
    if removed < 0:
        return removed, False
    backup = job.get("_output_backup")
    if not backup:
        return removed, True
    try:
        if backup["kind"] == "effect":
            target_directory = _output_path(job["cleanup"]["base"],
                                            backup["target_directory"])
            os.makedirs(target_directory, exist_ok=True)
            for filename in backup["files"]:
                os.replace(os.path.join(backup["directory"], filename),
                           os.path.join(target_directory, filename))
        _remove_output_path(backup["directory"])
        job.pop("_output_backup", None)
        return removed, True
    except (OSError, ValueError, KeyError):
        return removed, False


def _discard_output_backup(job: dict) -> bool:
    backup = job.get("_output_backup")
    if not backup:
        job.pop("_output_started", None)
        return True
    try:
        if backup.get("directory"):
            _remove_output_path(backup["directory"])
        job.pop("_output_backup", None)
        job.pop("_output_started", None)
        return True
    except OSError:
        return False


def _cleanup_job_outputs(job: dict) -> int:
    """Remove partial output at the canonical path reserved by this job."""
    spec = job.get("cleanup") or {}
    try:
        base = os.path.realpath(spec.get("base", ""))
        if spec.get("kind") == "effect":
            directory = _output_path(base, spec.get("directory", ""))
            removed = 0
            for filename in _effect_output_names(directory, spec["export_name"]):
                path = os.path.join(directory, filename)
                if os.path.isfile(path) and not os.path.islink(path):
                    os.remove(path)
                    removed += 1
            return removed
    except (OSError, ValueError, KeyError):
        return -1
    return 0


def _release_reservation_locked(job: dict):
    key = job.get("reservation_key")
    reservation = _RESERVED_OUTPUTS.get(key) if key else None
    if reservation:
        reservation["jobs"].discard(job.get("id"))
        if not reservation["jobs"]:
            _RESERVED_OUTPUTS.pop(key, None)
            handle = reservation.get("handle")
            if handle is not None:
                try:
                    handle.close()
                except OSError:
                    pass


def _job_worker():
    while True:
        item = None
        with _LOCK:
            if not _QUEUE_PAUSED[0]:
                try:
                    item = _QUEUE.get_nowait()
                except queue.Empty:
                    pass
            if item:
                jid, fn = item
                job = _JOBS.get(jid)
                if job and job["status"] == "queued":
                    job["status"] = "running"
                    job["started_at"] = time.time()
                    job["log"].append("started")
                else:
                    job = None
            else:
                job = None
        if item is None:
            _QUEUE_WAKE.wait(0.5)
            _QUEUE_WAKE.clear()
            continue
        if not job:
            _QUEUE.task_done()
            continue
        control = JobControl(jid, job)
        try:
            control.check_cancelled()
            if job.get("cleanup"):
                _begin_output_update(job)
            result = fn(control)
            control.check_cancelled()
            with _LOCK:
                if job["cancel_event"].is_set():
                    raise CancelledError("job cancelled")
                job["result"] = result
                job["status"] = "done"
            if not _discard_output_backup(job):
                with _LOCK:
                    job["log"].append("previous export backup could not be removed")
        except BaseException as e:   # incl. SystemExit, so failures never hang the job
            try:
                removed, restored = _restore_output_update(job)
            except Exception:   # never let rollback kill the only worker thread
                traceback.print_exc()
                removed, restored = -1, False
            if job["cancel_event"].is_set() or isinstance(e, CancelledError):
                with _LOCK:
                    job["result"] = None
                    job["status"] = "cancelled"
                    if not restored:
                        job["log"].append("cancelled - output rollback needs attention")
                    else:
                        job["log"].append(
                            f"cancelled - cleaned {removed} output item(s)" if removed
                            else "cancelled - partial outputs cleaned")
            else:
                with _LOCK:
                    job["error"] = str(e) or e.__class__.__name__
                    job["status"] = "error"
                    if not restored:
                        job["log"].append("failed - output rollback needs attention")
        finally:
            with _LOCK:
                job["process"] = None
                job["finished_at"] = time.time()
                _release_reservation_locked(job)
            _QUEUE.task_done()


def _ensure_worker_locked():
    if _WORKER_STARTED[0]:
        return
    threading.Thread(target=_job_worker, daemon=True).start()
    _WORKER_STARTED[0] = True


def _queue_positions() -> dict[str, int]:
    with _QUEUE.mutex:
        return {item[0]: index for index, item in enumerate(_QUEUE.queue, 1)}


def _queue_position(jid: str) -> int:
    return _queue_positions().get(jid, 0)


def _prune_history_locked(limit: int | None = None) -> None:
    """Bound memory in long-lived servers by dropping the oldest finished jobs."""
    limit = _HISTORY_LIMIT if limit is None else limit
    finished = [jid for jid, job in _JOBS.items() if job["status"] in _FINISHED]
    for jid in finished[:max(0, len(finished) - limit)]:
        del _JOBS[jid]


def _start_job(fn, endpoint=None, body=None):
    with _LOCK:
        _prune_history_locked()
        _SEQ[0] += 1
        jid = str(_SEQ[0])
        job = {"id": jid, "status": "queued", "log": ["queued"],
               "result": None, "error": None, "cancel_event": threading.Event(),
               "process": None,
               "created_at": time.time(), "started_at": None,
               "finished_at": None, "cleanup": None, "reservation_key": None,
               "job_type": endpoint or "job", "asset": "", "output_name": ""}
        if endpoint and body is not None:
            job["asset"] = str(body.get("name") or "asset")
            job["fx"] = bool(body.get("fx"))
            job["requested_output_name"] = config.safe_output_name(
                body.get("output_name"), job["asset"])
            output_name, reservation_key, cleanup = \
                _reserve_output_locked(jid, endpoint, body)
            job["output_name"] = output_name
            job["reservation_key"] = reservation_key
            job["cleanup"] = cleanup
        _JOBS[jid] = job
        _QUEUE.put((jid, fn))
        _QUEUE_WAKE.set()
        _ensure_worker_locked()
    return jid


def api_queue_control(action: str):
    if action not in {"pause", "resume"}:
        return {"ok": False, "error": "action must be pause or resume"}
    with _LOCK:
        _QUEUE_PAUSED[0] = action == "pause"
        _QUEUE_WAKE.set()
        running = sum(job["status"] in {"running", "cancelling"}
                      for job in _JOBS.values())
        queued = sum(job["status"] == "queued" for job in _JOBS.values())
        return {"ok": True, "paused": _QUEUE_PAUSED[0],
                "running": running, "queued": queued}


def api_job(q):
    jid = q.get("id", [""])[0]
    with _LOCK:
        job = _JOBS.get(jid)
        if not job:
            return {"status": "unknown"}
        result = {key: value for key, value in job.items()
                  if key not in {"cancel_event", "process", "cleanup", "reservation_key",
                                 "_output_backup", "_output_started"}}
        result["log"] = job["log"][-8:]
        result["cancelable"] = job["status"] in {"queued", "running"}
    result["queue_position"] = _queue_position(jid)
    return result


def api_jobs(_q=None):
    with _LOCK:
        paused = _QUEUE_PAUSED[0]
        jobs = list(_JOBS.values())
        views = []
        for job in jobs:
            result = job.get("result") or {}
            summary = {key: value for key, value in result.items() if key != "frames"}
            if result.get("frames") is not None:
                summary["frame_count"] = len(result["frames"])
                if result["frames"]:
                    summary["first_frame"] = result["frames"][0]
            views.append({
                "id": job["id"], "status": job["status"], "log": job["log"][-3:],
                "result": summary or None, "error": job["error"],
                "job_type": job["job_type"], "asset": job["asset"],
                "fx": job.get("fx", False), "output_name": job["output_name"],
                "requested_output_name": job.get("requested_output_name", ""),
                "created_at": job["created_at"], "started_at": job["started_at"],
                "finished_at": job["finished_at"],
                "cancelable": job["status"] in {"queued", "running"},
            })
    positions = _queue_positions()
    for view in views:
        view["queue_position"] = positions.get(view["id"], 0)
    active = [j for j in views if j["status"] in {"running", "cancelling"}]
    queued = sorted((j for j in views if j["status"] == "queued"),
                    key=lambda j: j["queue_position"])
    history = sorted((j for j in views if j["status"] in {"done", "error", "cancelled"}),
                     key=lambda j: int(j["id"]), reverse=True)[:12]
    return {"jobs": active + queued + history, "paused": paused,
            "counts": {"running": len(active), "queued": len(queued),
                       "finished": len(history)}}


def api_clear_history():
    """Remove finished job records while preserving active work and outputs."""
    finished_statuses = {"done", "error", "cancelled"}
    with _LOCK:
        finished_ids = [jid for jid, job in _JOBS.items()
                        if job["status"] in finished_statuses]
        for jid in finished_ids:
            del _JOBS[jid]
    return {"ok": True, "cleared": len(finished_ids)}


def api_cancel_job(jid: str):
    process = None
    queued_cancel = False
    with _LOCK:
        job = _JOBS.get(str(jid))
        if not job:
            return {"ok": False, "status": "unknown", "error": "job not found"}
        status = job["status"]
        if status == "queued":
            job["cancel_event"].set()
            _remove_queued_job_locked(str(jid))
            job["status"] = "cancelled"
            job["finished_at"] = time.time()
            job["log"].append("cancelled before start")
            queued_cancel = True
        elif status == "running":
            job["cancel_event"].set()
            job["status"] = "cancelling"
            job["log"].append("cancellation requested")
            process = job.get("process")
        elif status == "cancelling":
            return {"ok": True, "status": "cancelling"}
        else:
            return {"ok": False, "status": status,
                    "error": f"job is already {status}"}

    if process is not None:
        pipeline.stop_process(process)
    if queued_cancel:
        with _LOCK:
            job["log"].append("cancelled - no output was created")
            _release_reservation_locked(job)
    return {"ok": True, "status": "cancelling" if not queued_cancel else "cancelled"}


def _shutdown_jobs(timeout: float = 10.0) -> None:
    """Cancel outstanding work so no Blender child outlives the server process."""
    with _LOCK:
        _QUEUE_PAUSED[0] = True
        pending = [jid for jid, job in _JOBS.items() if job["status"] not in _FINISHED]
    for jid in pending:
        api_cancel_job(jid)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with _LOCK:
            if all(job["status"] in _FINISHED for job in _JOBS.values()):
                return
        time.sleep(0.05)


class Handler(BaseHTTPRequestHandler):
    server_version = "DarkOrbit3D"
    sys_version = ""
    timeout = 60                 # drop stalled connections instead of pinning a thread
    allow_local_paths = False    # see _validate_job_body (crop_align)

    def log_message(self, *a):
        pass  # quiet

    def _send(self, code, body, ctype="application/json", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(data)
        except ConnectionError:
            pass   # client went away; nothing left to report

    def _send_error(self, exc: BaseException) -> None:
        if isinstance(exc, RequestError):
            return self._send(exc.status, {"error": exc.message})
        if isinstance(exc, FileNotFoundError):
            return self._send(404, {"error": "not found"})
        if isinstance(exc, UserError):   # e.g. /api/info on a Prefab3D stub
            return self._send(400, {"error": str(exc)})
        # The handler silences request logging, so keep the cause on stderr.
        traceback.print_exc()
        self._send(500, {"error": str(exc) or exc.__class__.__name__})

    def _check_request(self) -> None:
        """Block DNS rebinding (Host) and cross-site requests (Origin / content type)."""
        host = self.headers.get("Host")
        if host is not None and not _host_allowed(
                host, getattr(self.server, "server_name", "") or ""):
            raise RequestError(403, "request host is not allowed")
        if self.command != "POST":
            return
        origin = self.headers.get("Origin")
        if origin is not None:
            parsed = urlsplit(origin)
            if parsed.scheme not in {"http", "https"} or \
                    parsed.netloc.lower() != (host or "").lower():
                raise RequestError(403, "cross-origin requests are not allowed")
        # Requiring JSON forces a CORS preflight (which is never granted) for
        # any cross-site browser request, so plain HTML forms cannot post here.
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            raise RequestError(415, "Content-Type must be application/json")

    def _read_json(self) -> dict:
        if self.headers.get("Transfer-Encoding"):
            raise RequestError(411, "a Content-Length request body is required")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise RequestError(400, "invalid Content-Length") from None
        if length < 0:
            raise RequestError(400, "invalid Content-Length")
        if length > MAX_BODY_BYTES:
            raise RequestError(413, "request body is too large")
        data = self.rfile.read(length) if length else b""
        if len(data) != length:
            raise RequestError(400, "incomplete request body")
        try:
            body = json.loads(data.decode("utf-8") or "{}",
                              parse_constant=_reject_json_constant)
        except (UnicodeDecodeError, ValueError) as e:
            raise RequestError(400, f"invalid JSON body: {e}") from None
        if not isinstance(body, dict):
            raise RequestError(400, "JSON body must be an object")
        return body

    def do_GET(self):
        try:
            self._check_request()
            u = urlparse(self.path)
            path, q = u.path, parse_qs(u.query)
            if path == "/" or path == "/index.html":
                return self._send_file(os.path.join(WEB_DIR, "index.html"), page=True)
            if path == "/api/list":
                return self._send(200, api_list(q))
            if path == "/api/info":
                return self._send(200, api_info(q))
            if path == "/api/textures":
                return self._send(200, api_textures(q))
            if path == "/api/job":
                return self._send(200, api_job(q))
            if path == "/api/jobs":
                return self._send(200, api_jobs(q))
            if path.startswith("/out/"):
                target = _out_file(path)
                if target is None:
                    return self._send(404, {"error": "not found"})
                return self._send_file(target)
            self._send(404, {"error": "not found"})
        except Exception as e:
            self._send_error(e)

    def do_POST(self):
        try:
            self._check_request()
            path = urlparse(self.path).path
            routes = {"/api/convert": api_convert, "/api/render": api_render,
                      "/api/fx": api_fx}
            if path not in routes and path not in {
                    "/api/queue/control", "/api/job/cancel", "/api/jobs/clear"}:
                return self._send(404, {"error": "not found"})
            body = self._read_json()
            if path == "/api/queue/control":
                result = api_queue_control(str(body.get("action") or ""))
                return self._send(200 if result["ok"] else 400, result)
            if path == "/api/job/cancel":
                result = api_cancel_job(str(body.get("id") or ""))
                code = 200 if result["ok"] else 404 if result["status"] == "unknown" else 409
                return self._send(code, result)
            if path == "/api/jobs/clear":
                return self._send(200, api_clear_history())
            fn = routes[path]
            _validate_job_body(path, body, self.allow_local_paths)
            # run as a background job and return its id; the UI polls /api/job
            try:
                jid = _start_job(lambda control: fn(body, control, control=control),
                                 endpoint=path, body=body)
            except (OSError, ValueError) as e:
                raise RequestError(400, str(e)) from None
            with _LOCK:
                output_name = _JOBS.get(jid, {}).get("output_name", "")
            self._send(200, {"job": jid, "output_name": output_name})
        except Exception as e:
            self._send_error(e)

    def _send_file(self, abs_path, page=False):
        try:
            handle = open(abs_path, "rb")  # noqa: SIM115 - entered as a context manager below, after the OSError check
        except OSError:   # missing, a directory (PermissionError on Windows), ...
            return self._send(404, {"error": "not found"})
        with handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                return self._send(404, {"error": "not found"})
            ext = abs_path.rsplit(".", 1)[-1].lower()
            ctype = _CONTENT_TYPES.get(ext, "application/octet-stream")
            last_modified = email.utils.formatdate(info.st_mtime, usegmt=True)
            since = self.headers.get("If-Modified-Since")
            if since:
                try:
                    since_ts = email.utils.parsedate_to_datetime(since).timestamp()
                except (TypeError, ValueError, IndexError, OverflowError):
                    since_ts = None
                if since_ts is not None and int(info.st_mtime) <= since_ts:
                    self.send_response(304)
                    self.send_header("Last-Modified", last_modified)
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(info.st_size))
            # Outputs are rewritten in place under stable names: always revalidate.
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Last-Modified", last_modified)
            self.send_header("X-Content-Type-Options", "nosniff")
            if page:
                self.send_header("Content-Security-Policy", _PAGE_CSP)
                self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            try:
                shutil.copyfileobj(handle, self.wfile, 256 * 1024)
            except ConnectionError:
                pass


class QueueHandler(Handler):
    """Queue-only HTTP surface for the standalone CLI worker process."""

    allow_local_paths = True

    def do_GET(self):
        path = urlparse(self.path).path
        if path not in {"/api/job", "/api/jobs"} and not path.startswith("/out/"):
            return self._send(404, {"error": "not found"})
        return super().do_GET()

    def do_POST(self):
        if urlparse(self.path).path not in {
                "/api/queue/control", "/api/job/cancel", "/api/jobs/clear",
                "/api/convert",
                "/api/render", "/api/fx"}:
            return self._send(404, {"error": "not found"})
        return super().do_POST()


def _warn_if_exposed(host: str) -> None:
    try:
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if not loopback:
        print(f"warning: listening on {host}; anyone who can reach this address can "
              "start renders and read the out/ folder", file=sys.stderr)


class LocalHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that refuses a port another process already uses.

    HTTPServer sets SO_REUSEADDR, which on Windows lets a second server bind
    the very same port silently (requests then go to either process). There
    the socket is made exclusive instead.
    """

    if os.name == "nt":
        allow_reuse_address = False

        def server_bind(self):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()


# EADDRINUSE, or on Windows WSAEADDRINUSE / WSAEACCES (port held exclusively).
_ADDRESS_IN_USE = {errno.EADDRINUSE, 10048, 10013}


def make_server(host: str, port: int, handler) -> LocalHTTPServer:
    """Bind ``handler`` on ``host:port``; a port in use is a clear user error."""
    try:
        return LocalHTTPServer((host, port), handler)
    except OSError as exc:
        codes = {exc.errno, getattr(exc, "winerror", None)}
        if codes & _ADDRESS_IN_USE:
            raise UserError(
                f"port {port} on {host} is already in use (is another `do3d ui` or "
                "`do3d queue serve` running?); stop it or pass --port") from exc
        raise


def _browser_host(host: str) -> str:
    return "127.0.0.1" if host in {"", "0.0.0.0", "::"} else host


def serve_queue(host="127.0.0.1", port=8766):
    """Run a headless queue instance for CLI jobs, separate from the web UI."""
    httpd = make_server(host, port, QueueHandler)
    url = f"http://{_browser_host(host)}:{port}"
    _warn_if_exposed(host)
    print(f"DarkOrbit 3D CLI queue -> {url}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nCLI queue stopped")
    finally:
        httpd.server_close()
        _shutdown_jobs()


def serve(host="127.0.0.1", port=8765, open_browser=True):
    httpd = make_server(host, port, Handler)
    url = f"http://{_browser_host(host)}:{port}"
    _warn_if_exposed(host)
    print(f"DarkOrbit 3D tool UI -> {url}  (Ctrl+C to stop)")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
        _shutdown_jobs()
