"""Writing output files: whole or not at all, and never over an input."""
from __future__ import annotations

import os
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path


def write_atomic(path: str | os.PathLike, data: bytes | str) -> None:
    """Write ``data`` to ``path`` so that a reader sees the old file or the new one.

    The bytes go to a temporary file in the same folder, which then takes the
    place of ``path``. The temporary file has a name of its own, so two
    writers of one path do not trip over each other, and it is removed when
    the write fails.
    """
    path = Path(path)
    if isinstance(data, str):
        data = data.encode("utf-8")
    handle, temp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(data)
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def same_file_key(path: str | os.PathLike) -> str:
    """A key equal for two paths that name one file, whatever their case.

    Windows and macOS do not tell ``Ship.png`` from ``ship.png``; treating
    such names as one everywhere keeps a set of files the same on every system.
    """
    return os.path.abspath(os.fspath(path)).casefold()


class FileNames:
    """Hands out file names in one folder: each once, and never an input file.

    A model's pictures are named after the model and its materials, which is
    also how the pictures a model is read from are named. Without this a
    conversion written beside its source could replace ``ship_normal.png``
    with its own copy of it, and two materials of one name would share a file.
    """

    def __init__(self, folder: Path, inputs: Iterable[str | os.PathLike] = ()):
        self.folder = folder
        self._taken = {same_file_key(p) for p in inputs}

    def claim(self, stem: str, suffix: str) -> str:
        """``stem + suffix``, or the first of ``stem_2``, ``stem_3``... that is free."""
        name, number = f"{stem}{suffix}", 2
        while same_file_key(self.folder / name) in self._taken:
            name = f"{stem}_{number}{suffix}"
            number += 1
        self._taken.add(same_file_key(self.folder / name))
        return name


def distinct_stems(inputs: Iterable[Path], target: Callable[[Path, str], Path],
                   more: Callable[[Path, str], Iterable[Path]] | None = None) -> dict[Path, str]:
    """A name for each input so that no two are written to one place.

    ``target(path, stem)`` is where ``path`` would be written under the name
    ``stem``, and ``more(path, stem)`` the other files it would write there.
    Each input keeps its own name unless an earlier one has taken one of its
    places; then it becomes ``name_2``, ``name_3``...
    """
    def places(path: Path, stem: str) -> set[str]:
        files = [target(path, stem), *(more(path, stem) if more else ())]
        return {same_file_key(file) for file in files}

    taken: set[str] = set()
    stems: dict[Path, str] = {}
    for path in inputs:
        stem, number = path.stem, 2
        while places(path, stem) & taken:
            stem = f"{path.stem}_{number}"
            number += 1
        taken |= places(path, stem)
        stems[path] = stem
    return stems


def input_files(model) -> list[str]:
    """The files a model was read from: itself and its pictures."""
    files = [str(model.source)] if getattr(model, "source", None) else []
    for material in model.materials:
        files += [source for source in material.sources.values() if source]
    files += model.inputs
    return files
