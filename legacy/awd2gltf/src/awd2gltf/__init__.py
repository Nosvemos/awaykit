"""The former name of awaykit.

Everything here is awaykit's: ``awd2gltf.convert`` is the module
``awaykit.convert``, the same object, and so on for every module. Only
:mod:`awd2gltf.errors` is a module of its own, to keep the name the base
error had.
"""
from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import sys
import warnings

import awaykit

__version__ = awaykit.__version__

MOVED = (
    "awd2gltf is called awaykit now, and this package only passes on to it. "
    "Install awaykit, and write awaykit where you wrote awd2gltf."
)

# The modules this package has itself. Every other name is one of awaykit's.
OWN = frozenset({"errors", "__main__"})


class _PassOn(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Gives ``awd2gltf.name`` as the module ``awaykit.name``."""

    def __init__(self) -> None:
        self._specs: dict[str, object] = {}

    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith(__name__ + "."):
            return None
        rest = fullname[len(__name__) + 1:]
        if rest in OWN:
            return None
        try:
            there = importlib.util.find_spec(f"awaykit.{rest}")
        except (ImportError, ValueError):
            return None
        if there is None:
            return None
        return importlib.util.spec_from_loader(fullname, self)

    def create_module(self, spec):
        module = importlib.import_module("awaykit" + spec.name[len(__name__):])
        # The import system writes the spec it asked for over the module's
        # own. exec_module puts the module's own back.
        self._specs[spec.name] = module.__spec__
        return module

    def exec_module(self, module) -> None:
        module.__spec__ = self._specs.pop(module.__spec__.name)


# First in the list: awaykit's folders are where the import system would look
# for these names next, and it would load each file a second time from there.
sys.meta_path.insert(0, _PassOn())

warnings.warn(MOVED, FutureWarning, stacklevel=2)


def main(argv: list[str] | None = None) -> int:
    """The ``awd2gltf`` command: awaykit's."""
    from awaykit.cli import main as run

    return run(argv)
