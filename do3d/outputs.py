"""Shared helpers for listing source assets and matching generated files.

The CLI, the web server and the renderers all list asset stems and match
``<export>_<n>.png`` sprite frames; keeping one implementation stops them from
drifting apart (glob metacharacters in paths, ``boom`` matching ``boom_big_1``).
"""
from __future__ import annotations

import glob
import os
import re

_NUM = re.compile(r"(\d+)")
# Windows treats differently-cased names as the same file; elsewhere they are
# distinct exports and must not match each other.
_NAME_FLAGS = re.IGNORECASE if os.name == "nt" else 0


def natural_key(name: str) -> list:
    """Sort key that orders ``x_2`` before ``x_10``."""
    return [int(t) if t.isdigit() else t for t in _NUM.split(name)]


def stems(directory: str, pattern: str) -> list[str]:
    """Sorted basenames without extension of files matching ``pattern``.

    ``directory`` is escaped, so a path containing ``[`` still matches.
    """
    return [os.path.splitext(os.path.basename(p))[0]
            for p in sorted(glob.glob(os.path.join(glob.escape(directory), pattern)))]


def awd_stems(directory: str) -> tuple[list[str], list[str]]:
    """Return ``(usable, prefab3d_stubs)`` stems of the ``*.awd`` files.

    Prefab3D text exports carry the .awd extension but cannot be parsed; a
    4-byte header sniff keeps them out of mesh listings and ``--all`` runs.
    """
    from do3d.awd.parser import is_prefab3d_file
    usable, stubs = [], []
    for stem in stems(directory, "*.awd"):
        is_stub = is_prefab3d_file(os.path.join(directory, f"{stem}.awd"))
        (stubs if is_stub else usable).append(stem)
    return usable, stubs


def frame_pattern(export_name: str) -> re.Pattern:
    """``^<export_name>_<digits>.png$`` (not ``<export_name>_other_<n>.png``)."""
    return re.compile(rf"^{re.escape(export_name)}_[0-9]+\.png$", _NAME_FLAGS)


def frame_names(directory: str, export_name: str) -> list[str]:
    """Naturally sorted frame basenames of ``export_name`` in ``directory``."""
    if not os.path.isdir(directory):
        return []
    pattern = frame_pattern(export_name)
    return sorted((name for name in os.listdir(directory) if pattern.fullmatch(name)),
                  key=natural_key)


def frame_files(directory: str, export_name: str) -> list[str]:
    """Like :func:`frame_names` but returns full paths."""
    return [os.path.join(directory, name) for name in frame_names(directory, export_name)]
