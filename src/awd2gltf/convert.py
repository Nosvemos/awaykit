"""The conversion API: AWD file in, glTF/GLB/OBJ file out.

>>> from awd2gltf import convert
>>> result = convert.convert("ship.awd", "out/")          # out/ship.glb
>>> result = convert.convert("ship.awd", "ship.obj")      # format from the suffix
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import awd
from .build import ConvertOptions, Model, build_model
from .errors import OptionError

FORMATS = ("glb", "gltf", "obj")


@dataclass
class ConvertResult:
    source: Path
    output: Path
    format: str
    model: Model
    #: every file written, the main output first
    files: list[Path] = field(default_factory=list)

    @property
    def warnings(self) -> list[str]:
        return self.model.warnings

    def summary(self) -> dict:
        """A JSON-friendly description of what was converted."""
        meshes = [self.model.meshes[n.mesh] for n in self.model.nodes if n.mesh is not None]
        bounds = self.model.bounds()
        return {
            "source": str(self.source),
            "output": str(self.output),
            "format": self.format,
            "nodes": len(self.model.nodes),
            "meshes": len(meshes),
            "vertices": sum(len(p.positions) for m in meshes for p in m.primitives),
            "triangles": sum(len(p.indices) // 3 for m in meshes for p in m.primitives),
            "materials": len(self.model.materials),
            "textures": sorted({s for m in self.model.materials for s in m.sources.values()}),
            "animations": [a.name for a in self.model.animations],
            "markers": self.model.markers,
            "bounds": None if bounds is None else [bounds[0].tolist(), bounds[1].tolist()],
            "warnings": list(self.warnings),
        }


def output_path(source: str | os.PathLike, output: str | os.PathLike | None,
                fmt: str | None) -> tuple[Path, str]:
    """Where a conversion writes, and in which format.

    ``output`` may be a file (its suffix picks the format unless ``fmt`` is
    given), an existing directory or one ending in a path separator, or
    ``None`` for "next to the source file".
    """
    source = Path(source)
    if fmt is not None:
        fmt = fmt.lower().lstrip(".")
        if fmt not in FORMATS:
            raise OptionError(f"unknown format '{fmt}' (choose from {', '.join(FORMATS)})")
    if output is None:
        fmt = fmt or "glb"
        return source.with_suffix(f".{fmt}"), fmt
    text = os.fspath(output)
    out = Path(output)
    suffix = out.suffix.lower().lstrip(".")
    if out.is_dir() or text.endswith(("/", "\\")) or suffix not in FORMATS:
        fmt = fmt or "glb"
        return out / f"{source.stem}.{fmt}", fmt
    if fmt is not None and fmt != suffix:
        raise OptionError(f"output '{out.name}' does not match format '{fmt}'")
    return out, suffix


def convert(source: str | os.PathLike, output: str | os.PathLike | None = None,
            fmt: str | None = None, options: ConvertOptions | None = None) -> ConvertResult:
    """Convert one AWD file and return what was written."""
    source = Path(source)
    target, fmt = output_path(source, output, fmt)
    scene = awd.read(source)
    model = build_model(scene, source, options)
    return write(model, target, fmt, source)


def write(model: Model, target: Path, fmt: str, source: Path | None = None) -> ConvertResult:
    """Write an already-built model."""
    if fmt == "glb":
        from .gltf import write_glb as writer
    elif fmt == "gltf":
        from .gltf import write_gltf as writer
    else:
        from .obj import write_obj as writer
    files = writer(model, target)
    return ConvertResult(source=source or Path(model.source), output=target, format=fmt,
                         model=model, files=files)


def expand_inputs(paths: list[str | os.PathLike], recursive: bool = False) -> list[Path]:
    """Expand directories into the ``.awd`` files they contain, keeping order."""
    out: list[Path] = []
    for item in paths:
        path = Path(item)
        if path.is_dir():
            pattern = "**/*.awd" if recursive else "*.awd"
            out += sorted(p for p in path.glob(pattern) if p.is_file())
        else:
            out.append(path)
    seen: set[Path] = set()
    return [p for p in out if not (p.resolve() in seen or seen.add(p.resolve()))]
