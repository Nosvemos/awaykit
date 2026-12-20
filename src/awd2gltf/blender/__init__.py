"""Finding and running Blender (rendering and "open in Blender" need it).

The scripts in this package run *inside* Blender's own Python, so they import
nothing from awd2gltf; this module is the system-Python side. ``importer/`` is
the add-on that brings AWD files into Blender; ``extension.py`` installs it.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from ..errors import BlenderError

SCRIPTS = Path(__file__).resolve().parent
RENDER_SCRIPT = SCRIPTS / "render_turntable.py"
OPEN_SCRIPT = SCRIPTS / "open_model.py"
MODEL_SUFFIXES = (".glb", ".gltf")

_TAIL_LINES = 12


class Cancelled(Exception):
    """Raised when a running Blender job is cancelled."""


def _candidates() -> list[str]:
    """Common install locations, newest version first where the path has one."""
    found: list[str] = []
    if sys.platform == "win32":
        roots = [os.environ.get(v, "") for v in ("ProgramFiles", "ProgramFiles(x86)",
                                                  "LOCALAPPDATA")]
        for root in filter(None, roots):
            found += sorted(glob.glob(os.path.join(root, "Blender Foundation", "Blender*",
                                                   "blender.exe")), reverse=True)
            found.append(os.path.join(root, "Steam", "steamapps", "common", "Blender",
                                      "blender.exe"))
    elif sys.platform == "darwin":
        found += ["/Applications/Blender.app/Contents/MacOS/Blender",
                  os.path.expanduser("~/Applications/Blender.app/Contents/MacOS/Blender")]
    else:
        found += sorted(glob.glob("/opt/blender*/blender"), reverse=True)
        found += ["/snap/bin/blender", "/usr/bin/blender", "/usr/local/bin/blender",
                  os.path.expanduser("~/.steam/steam/steamapps/common/Blender/blender")]
    return found


def find_blender(explicit: str | os.PathLike | None = None) -> Path:
    """Locate the Blender executable.

    Order: ``explicit`` (a ``--blender`` option), the ``BLENDER`` environment
    variable, ``blender`` on ``PATH``, then common install locations.
    """
    for value, origin in ((explicit, "--blender"), (os.environ.get("BLENDER"), "BLENDER")):
        if value:
            path = Path(value).expanduser()
            if path.is_dir():
                for name in ("blender.exe", "blender", "Contents/MacOS/Blender"):
                    if (path / name).is_file():
                        return path / name
            if path.is_file():
                return path
            found = shutil.which(str(value))
            if found:
                return Path(found)
            raise BlenderError(f"Blender not found at {value} (from {origin})")
    found = shutil.which("blender")
    if found:
        return Path(found)
    for candidate in _candidates():
        if os.path.isfile(candidate):
            return Path(candidate)
    raise BlenderError("Blender not found: install Blender 4.2 or newer, or point the "
                       "BLENDER environment variable or --blender at its executable")


def blender_version(executable: str | os.PathLike) -> str | None:
    """The version string Blender reports, e.g. ``"4.2.3"``."""
    try:
        out = subprocess.run([str(executable), "--version"], check=False, capture_output=True,
                             stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                             errors="replace", timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        if line.startswith("Blender "):
            return line.split()[1]
    return None


def stop_process(process: subprocess.Popen, timeout: float = 3.0) -> None:
    """Stop a child process, killing it if it ignores the request."""
    if process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    except OSError:
        pass


def run_script(script: str | os.PathLike, args: list[str], *,
               blender: str | os.PathLike | None = None,
               progress: Callable[[str], None] | None = None,
               cancel: threading.Event | None = None) -> None:
    """Run a Python script in background Blender.

    Output lines go to ``progress`` (or straight to the console when it is
    ``None``). Setting ``cancel`` stops Blender and raises :class:`Cancelled`.
    A failure raises :class:`BlenderError` quoting Blender's last output.
    """
    exe = find_blender(blender)
    cmd = [str(exe), "--background", "--factory-startup", "--python-exit-code", "1",
           "--python", str(script), "--", *args]
    if cancel is not None and cancel.is_set():
        raise Cancelled("cancelled")
    try:
        # Never this program's own input: a server started by the desktop
        # application sits in a read of it, and on Windows a child that inherits
        # a pipe someone is reading stops at its first look at it.
        process = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1)
    except OSError as exc:
        raise BlenderError(f"cannot start Blender ({exe}): {exc.strerror or exc}") from exc

    tail: list[str] = []
    watcher = None
    if cancel is not None:
        def watch() -> None:
            while process.poll() is None:
                if cancel.wait(0.2):
                    stop_process(process)
                    return
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
    try:
        assert process.stdout is not None
        for line in process.stdout:
            line = line.rstrip()
            if not line:
                continue
            tail.append(line)
            del tail[:-_TAIL_LINES]
            if progress is not None:
                progress(line)
            else:
                print(line, flush=True)
        code = process.wait()
    finally:
        stop_process(process)
        if process.stdout:
            process.stdout.close()
    if cancel is not None and cancel.is_set():
        raise Cancelled("cancelled")
    if code:
        detail = "\n".join(tail[-_TAIL_LINES:])
        raise BlenderError(f"Blender exited with status {code}" +
                           (f"; last output:\n{detail}" if detail else ""))


def open_models(sources: list[str | os.PathLike], options=None, *,
                blender: str | os.PathLike | None = None) -> Path:
    """Open models in a Blender window, and return the Blender that was started.

    AWD files are converted (with ``options``, a ``ConvertOptions``) to GLB
    files in a temporary folder, which Blender removes once it has read them.
    GLB and glTF files are opened as they are. Blender is left running. If a
    model cannot be converted or Blender cannot be started, the temporary
    folder is removed and nothing is left behind.
    """
    from ..convert import convert

    exe = find_blender(blender)   # before converting: there is nothing to open them in
    work = Path(tempfile.mkdtemp(prefix="awd2gltf-"))
    try:
        files = []
        for source in map(Path, sources):
            if source.suffix.lower() in MODEL_SUFFIXES:
                files.append(source.resolve())
                continue
            target = work / f"{source.stem}.glb"
            if target in files:
                target = work / f"{source.stem}-{len(files)}.glb"
            convert(source, target, "glb", options)
            files.append(target)
        job = work / "job.json"
        job.write_text(json.dumps({"files": [str(f) for f in files], "work": str(work)}),
                       encoding="utf-8")
        start_detached([str(exe), "--python", str(OPEN_SCRIPT), "--", str(job)])
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)    # Blender never got to remove it
        raise
    return exe


def start_detached(cmd: list[str]) -> None:
    """Start a program that keeps running after this one ends."""
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
             "stderr": subprocess.DEVNULL, "close_fds": True}
    if sys.platform == "win32":
        quiet["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | \
            getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
        quiet["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **quiet)
    except OSError as exc:
        raise BlenderError(f"cannot start Blender ({cmd[0]}): {exc.strerror or exc}") from exc
