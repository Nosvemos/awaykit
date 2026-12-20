"""The Blender add-on that imports AWD files: packing and installing it.

The add-on (``importer/``) runs inside Blender and calls the awd2gltf command
to do the conversion. :func:`build` packs it as a Blender extension with the
command of this installation written inside, and :func:`install` hands that
file to Blender's own extension installer.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from .. import __version__
from .. import blender as host
from ..errors import BlenderError

SOURCE = Path(__file__).resolve().parent / "importer"
ADDON_ID = "awd2gltf_importer"
#: the extension repository Blender installs local files into
REPOSITORY = "user_default"
#: the add-on's own modules, packed as they are
MODULES = ("__init__.py", "finish.py")


def command() -> list[str]:
    """How to run this installation of awd2gltf from another program."""
    if getattr(sys, "frozen", False):   # a packed application is the command itself
        return [sys.executable]
    return [sys.executable, "-m", "awd2gltf"]


def recorded() -> dict:
    """What the add-on needs to call back into this installation."""
    data: dict = {"command": command()}
    if not getattr(sys, "frozen", False):
        # where this Python finds the package, for a checkout that is not installed
        data["pythonpath"] = str(Path(__file__).resolve().parents[2])
    return data


def build(target: str | os.PathLike) -> Path:
    """Write the add-on as an extension ``.zip`` that Blender can install."""
    target = Path(target)
    if target.suffix.lower() != ".zip":   # a folder: name the file ourselves
        target = target / f"{ADDON_ID}-{__version__}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    manifest = (SOURCE / "blender_manifest.toml").read_text(encoding="utf-8")
    manifest = manifest.replace('version = "0.0.0"', f'version = "{__version__}"', 1)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in MODULES:
            archive.writestr(name, (SOURCE / name).read_bytes())
        archive.writestr("blender_manifest.toml", manifest)
        archive.writestr("command.json", json.dumps(recorded(), indent=1))
    return target


def user_folder(version: str) -> Path:
    """Where Blender keeps the user's files for a version such as ``"4.2.3"``."""
    series = ".".join(version.split(".")[:2])
    override = os.environ.get("BLENDER_USER_RESOURCES")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return base / "Blender Foundation" / "Blender" / series
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Blender" / series
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "blender" / series


def installed(version: str | None) -> bool:
    """Whether the add-on is in the user's extensions of that Blender version."""
    if not version:
        return False
    folder = user_folder(version) / "extensions" / REPOSITORY / ADDON_ID
    return (folder / "__init__.py").is_file()


def install(blender: str | os.PathLike | None = None) -> dict:
    """Install the add-on into Blender and turn it on.

    Returns the Blender that was used: ``{"blender": path, "version": text}``.
    """
    exe = host.find_blender(blender)
    with tempfile.TemporaryDirectory(prefix="awd2gltf-") as work:
        package = build(Path(work))
        cmd = [str(exe), "--command", "extension", "install-file", "--repo", REPOSITORY,
               "--enable", str(package)]
        try:
            done = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, text=True,
                                  encoding="utf-8", errors="replace", timeout=300, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            raise BlenderError(f"cannot start Blender ({exe}): {exc}") from exc
    version = host.blender_version(exe)
    if done.returncode or not installed(version):
        lines = [line for line in (done.stdout + done.stderr).splitlines() if line.strip()]
        detail = "\n".join(lines[-6:])
        raise BlenderError("Blender could not install the add-on" +
                           (f"; its last output:\n{detail}" if detail else "") +
                           "\nBlender 4.2 or newer is needed")
    return {"blender": str(exe), "version": version}


__all__ = ["ADDON_ID", "build", "command", "install", "installed", "user_folder"]
