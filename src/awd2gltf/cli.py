"""The ``awd2gltf`` command line.

    awd2gltf convert   model.awd [more.awd | folder ...] [-o OUT] [-f glb|gltf|obj]
    awd2gltf render    model.awd [-o DIR] [--preset studio|unlit|away3d] [...]
    awd2gltf particles effect.awp | effects.zip [-o DIR] [--frames N] [...]
    awd2gltf textures  texture.atf [folder ...] [-o DIR]
    awd2gltf info      model.awd | texture.atf | effect.awp [--json]
    awd2gltf ui        [DIR] [--port 8765]
    awd2gltf open      model.awd [...]            open models in Blender
    awd2gltf addon     install | zip [-o FILE]    the Blender add-on that imports AWD
    awd2gltf doctor

Also available as ``python -m awd2gltf``.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from . import __version__
from . import textures as tex
from .build import ConvertOptions
from .errors import Awd2GltfError, OptionError
from .files import distinct_stems

EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2


# --- helpers ----------------------------------------------------------------

class _Console:
    """Plain or JSON output, with an optional quiet mode."""

    def __init__(self, quiet: bool = False, as_json: bool = False):
        self.quiet = quiet
        self.as_json = as_json

    def say(self, text: str = "") -> None:
        if not self.quiet and not self.as_json:
            print(text, flush=True)

    def warn(self, text: str) -> None:
        if not self.as_json:
            print(f"warning: {text}", file=sys.stderr, flush=True)

    def error(self, text: str) -> None:
        print(f"error: {text}", file=sys.stderr, flush=True)


def _whole(low: int, high: int | None = None) -> Callable[[str], int]:
    """An argument type: a whole number from ``low`` up, to ``high`` when given."""
    wanted = f"a whole number from {low} to {high}" if high is not None else \
        f"a whole number, {low} or more"

    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"'{text}' is not {wanted}") from None
        if value < low or (high is not None and value > high):
            raise argparse.ArgumentTypeError(f"{value} is not {wanted}")
        return value
    return parse


def _number(low: float, high: float) -> Callable[[str], float]:
    """An argument type: a number from ``low`` to ``high``, never NaN or infinity."""
    def parse(text: str) -> float:
        try:
            value = float(text)
        except ValueError:
            value = float("nan")
        if not low <= value <= high:        # false for NaN too
            raise argparse.ArgumentTypeError(
                f"'{text}' is not a number from {low:g} to {high:g}")
        return value
    return parse


def _renamed(console: _Console, path: Path, stem: str) -> None:
    """Say that an input is written under another name, and why."""
    if stem != path.stem:
        console.warn(f"{path}: another input is written as '{path.stem}' too, "
                     f"so this one becomes '{stem}'")


def _split(values: Iterable[str] | None) -> tuple[str, ...]:
    """Flatten repeated and comma separated option values."""
    out: list[str] = []
    for value in values or ():
        out += [part.strip() for part in value.split(",") if part.strip()]
    return tuple(out)


def _texture_overrides(values: Iterable[str] | None) -> dict[str, Path | None]:
    overrides: dict[str, Path | None] = {}
    for value in values or ():
        channel, sep, file = value.partition("=")
        if not sep or not file.strip():
            raise OptionError(f"--texture expects CHANNEL=FILE (or CHANNEL=none), got '{value}'")
        channel = tex.parse_channel(channel.strip())
        file = file.strip()
        if file.lower() == "none":
            overrides[channel] = None
            continue
        path = Path(file)
        if not path.is_file():
            raise OptionError(f"--texture {channel}: no such file: {path}")
        overrides[channel] = path
    return overrides


def _convert_options(args: argparse.Namespace) -> ConvertOptions:
    # ``render`` has an --origin of its own, for the marker coordinates
    origin = getattr(args, "origin", "keep") if args.command == "convert" else "keep"
    options = ConvertOptions(
        texture_dirs=[Path(d) for d in args.textures_dir or ()],
        texture_overrides=_texture_overrides(args.texture),
        find_textures=not args.no_texture_search,
        markers=_split(args.markers),
        exclude=_split(args.exclude),
        clips=_split(getattr(args, "clip", None)),
        animations=not getattr(args, "no_animations", False),
        scale=getattr(args, "scale", 1.0),
        origin=origin,
        recompute_normals=getattr(args, "recompute_normals", False),
        double_sided=getattr(args, "double_sided", False),
        unlit=getattr(args, "unlit", False),
        max_texture_size=getattr(args, "max_texture_size", 0),
        texture_format=getattr(args, "texture_format", "png"),
        texture_quality=getattr(args, "texture_quality", 90),
    )
    options.check()  # a bad value is a usage error, not one failure per file
    return options


def _run_batch(console: _Console, items: list[Path], action: Callable[[Path], dict | None],
               label: str) -> int:
    """Run ``action`` for every input; one failure does not stop the others."""
    if not items:
        raise OptionError("no input files")
    results, failures = [], []
    for item in items:
        try:
            result = action(item)
        except (Awd2GltfError, OSError) as exc:
            # a full disk or a folder that cannot be written fails this file
            # like a bad one does: the others still run and the report is whole
            text = str(exc) if isinstance(exc, Awd2GltfError) else \
                f"{item}: {exc.strerror or exc}" + (
                    f" ({exc.filename})" if exc.filename else "")
            failures.append({"source": str(item), "error": text})
            console.error(text)
            continue
        if result is not None:
            results.append(result)
    if console.as_json:
        payload = results[0] if len(items) == 1 and results else {
            "results": results, "failures": failures}
        print(json.dumps(payload, indent=2))
    elif len(items) > 1:
        console.say(f"{label}: {len(items) - len(failures)} done, {len(failures)} failed")
    return EXIT_FAILED if failures else EXIT_OK


def _seconds(start: float) -> str:
    return f"{time.perf_counter() - start:.1f}s"


# --- commands ---------------------------------------------------------------

def cmd_convert(args: argparse.Namespace) -> int:
    from .convert import convert, expand_inputs, output_path

    console = _Console(args.quiet, args.json)
    options = _convert_options(args)
    inputs = expand_inputs(args.inputs, args.recursive)
    output = args.output
    if len(inputs) > 1 and output and Path(output).suffix.lower() in (".glb", ".gltf", ".obj"):
        raise OptionError("several inputs need -o to be a folder, not a file")

    def target(path: Path, stem: str) -> Path:
        return output_path(path.with_name(stem + path.suffix), output, args.format)[0]

    # two inputs of one name, from two folders, are both kept in one output folder
    stems = distinct_stems(inputs, target)

    def one(path: Path) -> dict:
        start = time.perf_counter()
        _renamed(console, path, stems[path])
        result = convert(path, target(path, stems[path]) if stems[path] != path.stem else output,
                         args.format, options)
        summary = result.summary()
        for warning in result.warnings:
            console.warn(f"{path.name}: {warning}")
        console.say(f"{path} -> {result.output}  ({summary['vertices']} vertices, "
                    f"{len(summary['textures'])} textures, {len(summary['animations'])} "
                    f"animations, {_seconds(start)})")
        return {**summary, "files": [str(f) for f in result.files]}

    return _run_batch(console, inputs, one, "convert")


#: help text for every render option exposed as a flag
RENDER_HELP = {
    "shading": "studio (PBR, lit), unlit (texture colour only) or away3d (Away3D's own look)",
    "frames": "number of frames in the turntable",
    "degrees": "rotation covered by all frames (360 = full turn)",
    "start_angle": "model rotation in the first frame, degrees",
    "resolution": "frame width and height in pixels before cropping",
    "engine": "eevee, cycles or workbench",
    "samples": "render samples per pixel",
    "camera_elevation": "camera angle above the horizon, degrees",
    "camera_azimuth": "camera angle around the model, degrees (-90 looks at the front)",
    "fov": "perspective field of view, degrees",
    "orthographic": "orthographic instead of perspective camera",
    "margin": "framing margin around the model (>1 zooms out)",
    "distance": "fixed camera distance instead of fitting the model",
    "light_elevation": "key light angle above the horizon, degrees",
    "light_azimuth": "key light angle around the model, degrees",
    "light_color": "key light colour (#rrggbb)",
    "light_strength": "key light strength",
    "ambient_color": "ambient colour for away3d shading",
    "ambient_strength": "ambient strength for away3d shading",
    "specular_strength": "specular multiplier for away3d shading",
    "emission_strength": "glow map multiplier",
    "hdri": "environment light: a Blender studio light name, an .exr/.hdr file, or none",
    "world_strength": "environment light strength",
    "world_color": "environment tint (#rrggbb)",
    "view_transform": "colour management view transform (Standard, AgX, Filmic, Raw ...)",
    "animation": "animation clip to play across the frames",
    "crop": "crop all frames to the same tight box",
    "padding": "pixels kept around the cropped box",
    "origin": "corner the marker coordinates count from: top-left or bottom-left",
    "sheet_columns": "also write a sprite sheet with this many columns",
    "animated": "also write the frames as one animated picture: gif, apng or webp",
    "fps": "frames a second the animated picture plays at",
    "loop": "start the animated picture again at its end (--no-loop plays it once)",
    "matte": "colour behind the animated picture (#rrggbb); without one it stays clear",
    "blend": "also save the Blender scene as a .blend file",
    "hide": "hide objects whose name contains this text (repeatable)",
}


def _add_render_options(parser: argparse.ArgumentParser) -> None:
    from .animated import FORMATS
    from .render import ENGINES, ORIGINS, SHADINGS, RenderOptions

    choices = {"shading": SHADINGS, "engine": ENGINES, "origin": ORIGINS,
               "animated": tuple(FORMATS)}
    group = parser.add_argument_group(
        "render options", "Each defaults to the chosen preset's value.")
    for spec in dataclasses.fields(RenderOptions):
        flag = "--" + spec.name.replace("_", "-")
        kind = spec.type if isinstance(spec.type, str) else spec.type.__name__
        help_text = RENDER_HELP.get(spec.name)
        if kind == "bool":
            group.add_argument(flag, action=argparse.BooleanOptionalAction, default=None,
                               help=help_text)
        elif kind.startswith("tuple"):
            group.add_argument(flag, action="append", metavar="TEXT", help=help_text)
        else:
            number = int if kind.startswith("int") else float if kind.startswith("float") else str
            group.add_argument(flag, type=number, default=None, choices=choices.get(spec.name),
                               metavar=None if spec.name in choices else spec.name.split("_")[-1]
                               .upper(), help=help_text)


def _render_options(args: argparse.Namespace):
    from .render import RenderOptions

    overrides = {}
    for spec in dataclasses.fields(RenderOptions):
        value = getattr(args, spec.name, None)
        if value is None:
            continue
        if spec.name == "hide":
            value = _split(value)
        if spec.name == "hdri":
            # "none", a file path (made absolute for Blender) or a studio light name
            value = "" if value.lower() == "none" else \
                str(Path(value).resolve()) if Path(value).is_file() else value
        overrides[spec.name] = value
    options = RenderOptions.preset(args.preset, **overrides)
    if options.hdri == "":
        options.hdri = None
    return options


def _progress(console: _Console) -> Callable[[str], None]:
    def show(line: str) -> None:
        if line.startswith("[awd2gltf] frame "):
            if not console.quiet and not console.as_json:
                print("\r  " + line[len("[awd2gltf] "):], end="", flush=True)
        elif line.startswith("[awd2gltf] "):
            console.warn(line[len("[awd2gltf] "):])
    return show


def cmd_render(args: argparse.Namespace) -> int:
    from .convert import expand_inputs
    from .render import render

    console = _Console(args.quiet, args.json)
    options = _render_options(args)
    convert_options = _convert_options(args)
    inputs = expand_inputs(args.inputs, args.recursive)

    def folder(path: Path, stem: str) -> Path:
        if not args.output:
            return path.parent / f"{stem}_render"
        return Path(args.output) / stem if len(inputs) > 1 else Path(args.output)

    stems = distinct_stems(inputs, folder)

    def one(path: Path) -> dict:
        start = time.perf_counter()
        _renamed(console, path, stems[path])
        out_dir = folder(path, stems[path])
        console.say(f"{path} ({options.shading}, {options.frames} frames)")
        result = render(path, out_dir, options, convert_options, blender_exe=args.blender,
                        progress=_progress(console))
        if not console.quiet and not console.as_json:
            print("\r", end="")
        for warning in result.warnings:
            console.warn(f"{path.name}: {warning}")
        console.say(f"  -> {out_dir}  ({len(result.frames)} frames, "
                    f"{result.size[0]}x{result.size[1]}, {_seconds(start)})")
        return {"source": str(path), "output": str(out_dir), "frames": len(result.frames),
                "size": list(result.size),
                "points": str(result.points) if result.points else None,
                "sheet": str(result.sheet) if result.sheet else None,
                "animated": str(result.animated) if result.animated else None,
                "blend": str(result.blend) if result.blend else None,
                "warnings": result.warnings}

    return _run_batch(console, inputs, one, "render")


def cmd_particles(args: argparse.Namespace) -> int:
    from . import animated, particles

    console = _Console(args.quiet, args.json)
    animated.check("gif", args.fps, args.matte)      # wrong for every input, so said once
    inputs = _expand(args.inputs, (".awp", ".zip"), args.recursive)
    if args.effect and len(inputs) > 1:
        raise OptionError("--effect picks one effect from a single archive")
    if args.effect and inputs and inputs[0].suffix.lower() != ".zip":
        raise OptionError(f"--effect picks an effect from a .zip archive; "
                          f"{inputs[0].name} is one effect by itself")

    def folder(path: Path, stem: str) -> Path:
        if not args.output:
            return path.parent / f"{stem}_frames"
        return Path(args.output) / stem if len(inputs) > 1 else Path(args.output)

    # spark.awp and spark.zip in one folder would both draw into spark_frames
    stems = distinct_stems(inputs, folder)

    def one(path: Path) -> dict:
        start = time.perf_counter()
        _renamed(console, path, stems[path])
        out_dir = folder(path, stems[path])
        result = particles.render(
            path, out_dir, frames=args.frames, resolution=args.resolution, margin=args.margin,
            effect=args.effect, texture_dirs=[Path(d) for d in args.textures_dir or ()],
            duration=args.duration, elevation=args.elevation, crop=args.crop, padding=args.padding, sheet_columns=args.sheet_columns,
            animated=args.animated, fps=args.fps, loop=args.loop, matte=args.matte)
        for warning in result.warnings:
            console.warn(f"{path.name}: {warning}")
        console.say(f"{path} -> {out_dir}  ({len(result.frames)} frames, "
                    f"{result.size[0]}x{result.size[1]}, {_seconds(start)})")
        return {"source": str(path), "output": str(out_dir), "frames": len(result.frames),
                "size": list(result.size), "sheet": str(result.sheet) if result.sheet else None,
                "animated": str(result.animated) if result.animated else None,
                "warnings": result.warnings}

    return _run_batch(console, inputs, one, "particles")


def _expand(paths: list[str], suffixes: tuple[str, ...], recursive: bool) -> list[Path]:
    out: list[Path] = []
    for item in paths:
        path = Path(item)
        if path.is_dir():
            pattern = "**/*" if recursive else "*"
            out += sorted(p for p in path.glob(pattern)
                          if p.is_file() and p.suffix.lower() in suffixes)
        else:
            out.append(path)
    return list(dict.fromkeys(out))


def _texture_format(text: str) -> str:
    key = text.lower()
    return "jpeg" if key == "jpg" else key


def cmd_textures(args: argparse.Namespace) -> int:
    from . import atf, pictures

    console = _Console(args.quiet, args.json)
    inputs = _expand(args.inputs, (".atf",), args.recursive)

    dds = args.format == "dds"
    if dds and args.cross:
        raise OptionError("a DDS file holds the six faces of a cube map itself: "
                          "leave --cross out")
    suffix = ".dds" if dds else pictures.suffix(args.format)
    pictures.check_quality(args.quality)

    def place(path: Path, stem: str) -> Path:
        return (Path(args.output) if args.output else path.parent) / f"{stem}{suffix}"

    cubes: dict[Path, bool] = {}

    def is_cube(path: Path) -> bool:
        if path not in cubes:
            try:
                with open(path, "rb") as f:
                    cubes[path] = atf.is_atf(head := f.read(16)) and atf.read_header(head).cube
            except (OSError, Awd2GltfError):
                cubes[path] = False     # the conversion itself says what is wrong with it
        return cubes[path]

    def faces_of(path: Path, stem: str) -> list[Path]:
        """The six pictures a cube map is written as, which need names of their own too."""
        if dds or args.cross or not is_cube(path):
            return []
        return [place(path, f"{stem}_{face}") for face in atf.FACES]

    stems = distinct_stems(inputs, place, faces_of)

    def one(path: Path) -> dict:
        _renamed(console, path, stems[path])
        target = place(path, stems[path])
        folder = target.parent
        if not path.is_file():
            raise OptionError(f"no such file: {path}")
        folder.mkdir(parents=True, exist_ok=True)
        if dds:
            what = atf.atf_to_dds(path, target, args.mip)
            levels = f"{what['levels']} level{'' if what['levels'] == 1 else 's'}"
            console.say(f"{path} -> {target}  ({what['width']}x{what['height']}, "
                        f"{what['encoding']}, {levels})")
            return {"source": str(path), "output": str(target), **what}
        if is_cube(path) and not args.cross:
            faces = atf.atf_to_face_images(path, folder, args.mip, args.format, args.quality,
                                           stems[path])
            console.say(f"{path} -> {folder / (stems[path] + '_*' + suffix)}  (cube map, "
                        f"{len(faces)} faces)")
            return {"source": str(path), "output": str(faces[0]),
                    "faces": [str(face) for face in faces]}
        width, height = atf.atf_to_image(path, target, args.mip, args.format, args.quality)
        console.say(f"{path} -> {target}  ({width}x{height})")
        return {"source": str(path), "output": str(target), "width": width, "height": height}

    return _run_batch(console, inputs, one, "textures")


def cmd_info(args: argparse.Namespace) -> int:
    from .describe import describe

    path = Path(args.input)
    if not path.is_file():
        raise OptionError(f"no such file: {path}")
    try:
        info = describe(path, [Path(d) for d in args.textures_dir or ()])
    except Awd2GltfError as exc:
        if args.json:       # a program reading the report gets one either way
            print(json.dumps({"file": str(path), "error": str(exc)}, indent=2))
        raise
    if args.json:
        print(json.dumps(info, indent=2))
        return EXIT_OK
    _print_info(info)
    return EXIT_OK


def _print_info(info: dict) -> None:
    kind = info["type"]
    print(f"{info['file']}  [{kind}]")
    if kind == "awd":
        lo_hi = info["bounds"]
        print(f"  AWD {info['version']}, {info['compression']} compression")
        if info["metadata"]:
            print("  " + ", ".join(f"{k}: {v}" for k, v in info["metadata"].items()))
        print(f"  {info['vertices']} vertices, {info['triangles']} triangles")
        if lo_hi:
            size = [round(b - a, 3) for a, b in zip(*lo_hi, strict=True)]
            print(f"  size {size[0]} x {size[1]} x {size[2]}")
        print(f"  nodes ({len(info['nodes'])}):")
        for node in info["nodes"]:
            detail = (f"{node['vertices']} vertices, {', '.join(node['materials']) or 'no material'}"
                      f"{', skinned' if node['skinned'] else ''}" if node["mesh"] else "empty")
            print(f"    {'  ' * node['depth']}{node['name']}  ({detail})")
        for skeleton in info["skeletons"]:
            print(f"  skeleton {skeleton['name']}: {skeleton['joints']} joints")
        if info["animations"]:
            print("  animations:")
            for clip in info["animations"]:
                loop = ", loops" if clip["looping"] else ""
                print(f"    {clip['name']}: {clip['type']}, {clip['frames']} frames, "
                      f"{clip['duration_ms'] / 1000:.2f}s{loop}")
        for light in info["lights"]:
            reach = (f", full to {light['radius']:g}, gone at {light['fall_off']:g}"
                     if light["type"] == "point" else "")
            shadows = ", casts shadows" if light["casts_shadows"] else ""
            print(f"  light {light['name']}: {light['type']}, {light['color']}, "
                  f"strength {light['strength']:g}{reach}{shadows}")
        for camera in info["cameras"]:
            lens = (f"{camera['fov']:g} degrees" if "fov" in camera
                    else f"{camera['height']:g} high" if "height" in camera
                    else "off-centre " + " ".join(f"{b:g}" for b in camera["bounds"]))
            print(f"  camera {camera['name']}: {camera['projection']}, {lens}, "
                  f"{camera['near']:g} to {camera['far']:g}{', active' if camera['active'] else ''}")
        for sky in info["sky_boxes"]:
            print(f"  sky box {sky['name']}: {', '.join(sky['faces']) or 'no cube texture'}")
        for name in info["projectors"]:
            print(f"  texture projector {name}")
        for material in info["materials"]:
            extra = ([] if material["blend"] == "normal" else [f"{material['blend']} blend"])
            extra += material["methods"]
            if extra:
                print(f"  material {material['name']}: {', '.join(extra)}")
        print("  textures found:" if info["textures"] else "  no textures found by name")
        for channel, path in info["textures"].items():
            print(f"    {channel}: {path}")
        for material in info["materials"]:
            for channel, url in material["linked_textures"].items():
                print(f"    {material['name']} links {channel}: {url}")
        if info["skipped_blocks"]:
            print("  not converted: " + ", ".join(
                f"{count} {name}" for name, count in info["skipped_blocks"].items()))
    elif kind == "effect":
        if "effects" in info:
            print(f"  archive with {len(info['effects'])} effect(s): {', '.join(info['effects'])}")
        print(f"  effect {info['name']}, {info['duration']:.2f}s, {len(info['layers'])} layers")
        for layer in info["layers"]:
            found = "" if layer["found"] else "  (texture missing)"
            print(f"    {layer['name']}: {layer['particles']} particles, {layer['blend']} "
                  f"blend, {layer['texture'] or 'no texture'}{found}")
            if layer.get("unknown_nodes"):
                print("      not simulated: " + ", ".join(layer["unknown_nodes"]))
    else:
        skip = {"file", "type"}
        for key, value in info.items():
            if key not in skip:
                print(f"  {key}: {value}")


def cmd_ui(args: argparse.Namespace) -> int:
    from .server import serve

    # A program that hosts the page starts without a folder; the page opens one.
    root = Path(args.folder) if args.folder else None if args.embedded else Path(".")
    serve(host=args.host, port=args.port, root=root,
          output=Path(args.output) if args.output else None,
          texture_dirs=[Path(d) for d in args.textures_dir or ()],
          open_browser=not args.no_browser, blender_exe=args.blender,
          embedded=args.embedded)
    return EXIT_OK


def cmd_open(args: argparse.Namespace) -> int:
    from .blender import open_models
    from .convert import expand_inputs

    console = _Console(args.quiet)
    inputs = expand_inputs(args.inputs, args.recursive)
    if not inputs:
        raise OptionError("no input files")
    exe = open_models(inputs, _convert_options(args), blender=args.blender)
    console.say(f"opened {len(inputs)} model{'s' if len(inputs) != 1 else ''} in {exe}")
    return EXIT_OK


def cmd_addon(args: argparse.Namespace) -> int:
    from .blender import extension

    console = _Console(args.quiet)
    if args.action == "zip":
        package = extension.build(args.output or Path.cwd())
        console.say(f"wrote {package}")
        console.say("  in Blender: Edit > Preferences > Get Extensions > Install from Disk")
        return EXIT_OK
    used = extension.install(args.blender)
    console.say(f"installed the AWD import add-on into Blender "
                f"{used['version'] or ''} ({used['blender']})".replace("  ", " "))
    console.say("  in Blender: File > Import > Away3D (.awd), or drop an .awd file on the view")
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    import platform

    from .blender import blender_version, extension, find_blender
    from .errors import BlenderError

    print(f"awd2gltf {__version__}")
    print(f"Python      {platform.python_version()} ({sys.executable})")
    for module in ("numpy", "PIL", "imagecodecs"):
        try:
            mod = __import__(module)
            print(f"{module:<12}{getattr(mod, '__version__', 'installed')}")
        except ImportError:
            print(f"{module:<12}MISSING")
    try:
        exe = find_blender(args.blender)
    except BlenderError as exc:
        print(f"Blender     not found: {exc}")
        print("            (only `render`, `open` and `addon` need Blender; convert, "
              "particles and textures do not)")
        return EXIT_FAILED
    version = blender_version(exe)
    print(f"Blender     {version or 'unknown version'} ({exe})")
    print("Add-on      " + ("installed" if extension.installed(version)
                            else "not installed (run `awd2gltf addon install` to import "
                                 ".awd files inside Blender)"))
    return EXIT_OK


# --- parser -----------------------------------------------------------------

def _add_common(parser: argparse.ArgumentParser, json_flag: bool = True) -> None:
    if json_flag:
        parser.add_argument("--json", action="store_true",
                            help="print a machine-readable JSON report")
    parser.add_argument("-q", "--quiet", action="store_true", help="print only errors")


def _add_texture_options(parser: argparse.ArgumentParser, full: bool = True) -> None:
    group = parser.add_argument_group("textures")
    group.add_argument("-t", "--textures-dir", action="append", metavar="DIR",
                       help="extra folder to search for textures (repeatable)")
    if not full:
        return
    group.add_argument("--texture", action="append", metavar="CHANNEL=FILE",
                       help="use FILE for one channel, or CHANNEL=none to drop it; channels: "
                            + ", ".join(tex.CHANNELS))
    group.add_argument("--no-texture-search", action="store_true",
                       help="do not look for <name>_<channel> texture files")


def _add_scene_options(parser: argparse.ArgumentParser, clips: bool = True) -> None:
    group = parser.add_argument_group("scene")
    group.add_argument("--markers", action="append", metavar="PREFIX",
                       help="export nodes whose name starts with PREFIX as empty marker points "
                            "(comma separated or repeatable)")
    group.add_argument("--exclude", action="append", metavar="PATTERN",
                       help="leave out nodes matching a glob or containing the text")
    if clips:
        group.add_argument("--clip", action="append", metavar="NAME",
                           help="export only these animation clips")
        group.add_argument("--no-animations", action="store_true",
                           help="do not export animations")


def _add_model_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("model")
    group.add_argument("--scale", type=float, default=1.0, metavar="FACTOR",
                       help="scale the model, e.g. 0.01 for centimetres to metres")
    group.add_argument("--origin", choices=("keep", "center", "base"), default="keep",
                       help="put the origin at the center of the model or the middle of its "
                            "base (default: keep the file's origin)")
    group.add_argument("--recompute-normals", action="store_true",
                       help="replace the file's normals with smooth computed ones")
    group.add_argument("--double-sided", action="store_true",
                       help="make every material double-sided")
    group.add_argument("--unlit", action="store_true",
                       help="write shadeless materials (KHR_materials_unlit)")
    group.add_argument("--max-texture-size", type=int, default=0, metavar="PIXELS",
                       help="shrink textures whose longer side is larger than this")
    group.add_argument("--texture-format", default="png", type=_texture_format,
                       choices=("png", "webp", "jpeg"), metavar="FORMAT",
                       help="how textures are stored: png (default), webp (much smaller; glTF "
                            "and GLB only) or jpeg (or jpg; textures with transparency stay PNG)")
    group.add_argument("--texture-quality", type=int, default=90, metavar="1-100",
                       help="quality of WebP and JPEG textures (default: 90; 100 makes WebP "
                            "lossless)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="awd2gltf",
        description="Convert Away3D AWD models to glTF/GLB or OBJ, render them as sprites "
                    "and inspect AWD, ATF and AWP files.")
    parser.add_argument("--version", action="version", version=f"awd2gltf {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    c = sub.add_parser("convert", help="convert AWD models to glb, gltf or obj",
                       description="Convert AWD models to glTF binary (.glb), glTF with "
                                   "separate files (.gltf) or Wavefront OBJ.")
    c.add_argument("inputs", nargs="+", metavar="INPUT", help="AWD files or folders")
    c.add_argument("-o", "--output", metavar="PATH",
                   help="output file or folder (default: next to each input)")
    c.add_argument("-f", "--format", choices=("glb", "gltf", "obj"),
                   help="output format (default: from -o's extension, else glb)")
    c.add_argument("-r", "--recursive", action="store_true", help="search folders recursively")
    _add_texture_options(c)
    _add_scene_options(c)
    _add_model_options(c)
    _add_common(c)
    c.set_defaults(func=cmd_convert)

    from .animated import FORMATS as ANIMATED
    from .render import PRESETS

    r = sub.add_parser("render", help="render turntable sprite frames with Blender",
                       description="Render a model turning on the spot to PNG frames, with "
                                   "Blender in the background. Also writes the pixel position "
                                   "of every marker in every frame.")
    r.add_argument("inputs", nargs="+", metavar="INPUT", help="AWD, GLB or glTF files or folders")
    r.add_argument("-o", "--output", metavar="DIR",
                   help="output folder (default: <name>_render next to the input)")
    r.add_argument("-p", "--preset", choices=tuple(PRESETS), default="studio",
                   help="starting values for the render options (default: studio)")
    r.add_argument("-r", "--recursive", action="store_true", help="search folders recursively")
    r.add_argument("--blender", metavar="EXE", help="Blender executable (default: auto-detect)")
    _add_render_options(r)
    _add_texture_options(r)
    _add_scene_options(r, clips=False)
    _add_common(r)
    r.set_defaults(func=cmd_render)

    p = sub.add_parser("particles", help="render AWP particle effects to frames",
                       description="Simulate Away3D particle effects (.awp, or .zip archives "
                                   "holding one) and draw them as PNG frames, and as an animated "
                                   "GIF, APNG or WebP when asked. No Blender needed.")
    p.add_argument("inputs", nargs="+", metavar="INPUT", help=".awp or .zip files or folders")
    p.add_argument("-o", "--output", metavar="DIR",
                   help="output folder (default: <name>_frames next to the input)")
    p.add_argument("--effect", metavar="NAME", help="effect to use from an archive with several")
    p.add_argument("--frames", type=_whole(1, 1000), default=30, metavar="N",
                   help="number of frames, 1 to 1000 (default: 30)")
    p.add_argument("--resolution", type=_whole(16, 4096), default=256, metavar="PIXELS",
                   help="frame size in pixels, 16 to 4096 (default: 256)")
    p.add_argument("--margin", type=_number(0.05, 10), default=1.2, metavar="FACTOR",
                   help="framing margin, 0.05 to 10 (default: 1.2)")
    p.add_argument("--duration", type=_number(0.001, 3600), metavar="SECONDS",
                   help="draw only the first SECONDS of the effect (default: all of it)")
    p.add_argument("--elevation", type=_number(-90, 90), default=45.0, metavar="DEGREES",
                   help="how high the camera stands above the front view, -90 to 90 "
                        "(default: 45; 90 looks straight down)")
    p.add_argument("--crop", action="store_true", help="crop all frames to the same tight box")
    p.add_argument("--padding", type=_whole(0, 4096), default=4, metavar="PIXELS",
                   help="pixels kept around a crop (default: 4)")
    p.add_argument("--sheet-columns", type=_whole(1, 1000), metavar="N",
                   help="also write a sprite sheet with N columns")
    p.add_argument("--animated", choices=tuple(ANIMATED),
                   help="also write the frames as one animated picture")
    p.add_argument("--fps", type=float, metavar="FPS",
                   help="frames a second the animated picture plays at "
                        "(default: the speed of the effect)")
    p.add_argument("--loop", action=argparse.BooleanOptionalAction, default=True,
                   help="start the animated picture again at its end (default: yes)")
    p.add_argument("--matte", metavar="COLOUR",
                   help="colour behind the animated picture (#rrggbb); without one it "
                        "stays clear")
    p.add_argument("-r", "--recursive", action="store_true", help="search folders recursively")
    _add_texture_options(p, full=False)
    _add_common(p)
    p.set_defaults(func=cmd_particles)

    t = sub.add_parser("textures", help="decode ATF textures to PNG, WebP, JPEG, TGA or DDS",
                       description="Decode Adobe ATF textures to pictures: every format, with "
                                   "DXT, ETC1, ETC2 or PVRTC data, cube maps included. DDS "
                                   "keeps the DXT blocks and the mip levels as they are.")
    t.add_argument("inputs", nargs="+", metavar="INPUT", help="ATF files or folders")
    t.add_argument("-o", "--output", metavar="DIR", help="output folder (default: next to input)")
    t.add_argument("-r", "--recursive", action="store_true", help="search folders recursively")
    t.add_argument("--mip", type=_whole(0, 32), metavar="N",
                   help="decode mip level N instead of the largest one (0 is the largest)")
    t.add_argument("--cross", action="store_true",
                   help="write a cube map as one unfolded picture instead of six faces")
    t.add_argument("-f", "--format", default="png", type=_texture_format,
                   choices=("png", "webp", "jpeg", "tga", "dds"), metavar="FORMAT",
                   help="png (default), webp, jpeg (or jpg; drops the alpha channel), tga, or "
                        "dds: the file's own DXT blocks with every mip level")
    t.add_argument("--quality", type=int, default=90, metavar="1-100",
                   help="quality of WebP and JPEG pictures (default: 90; 100 makes WebP "
                        "lossless)")
    _add_common(t)
    t.set_defaults(func=cmd_textures)

    i = sub.add_parser("info", help="describe an AWD, ATF or AWP file",
                       description="Show what a file contains: nodes, materials, animations "
                                   "and textures of a model, an ATF's format, or an effect's "
                                   "layers.")
    i.add_argument("input", metavar="INPUT")
    i.add_argument("--json", action="store_true", help="print JSON")
    _add_texture_options(i, full=False)
    i.set_defaults(func=cmd_info)

    u = sub.add_parser("ui", help="open the web interface",
                       description="Serve a local web page for browsing a folder, previewing "
                                   "its models in 3D and converting them.")
    u.add_argument("folder", nargs="?", metavar="DIR",
                   help="folder whose files the page shows, or a file to show in its "
                        "folder (default: current folder)")
    u.add_argument("-o", "--output", metavar="DIR",
                   help="folder for converted files (default: awd2gltf-out inside DIR)")
    u.add_argument("-t", "--textures-dir", action="append", metavar="DIR",
                   help="extra folder to search for textures (repeatable)")
    u.add_argument("--host", default="127.0.0.1", help="address to listen on")
    u.add_argument("--port", type=_whole(0, 65535), default=8765, metavar="PORT",
                   help="port to listen on (default: 8765; 0 picks a free one)")
    u.add_argument("--no-browser", action="store_true", help="do not open a browser")
    u.add_argument("--blender", metavar="EXE", help="Blender executable (default: auto-detect)")
    u.add_argument("--embedded", action="store_true",
                   help="for a program that hosts the page: open no browser, print one JSON "
                        "line with the address, start without a folder when DIR is left "
                        "out, and stop when standard input closes")
    u.set_defaults(func=cmd_ui)

    o = sub.add_parser("open", help="open models in Blender",
                       description="Convert models and open them in a Blender window. Nothing "
                                   "is written next to the files: Blender reads a temporary "
                                   "copy.")
    o.add_argument("inputs", nargs="+", metavar="INPUT", help="AWD, GLB or glTF files or folders")
    o.add_argument("-r", "--recursive", action="store_true", help="search folders recursively")
    o.add_argument("--blender", metavar="EXE", help="Blender executable (default: auto-detect)")
    _add_texture_options(o)
    _add_scene_options(o)
    _add_model_options(o)
    _add_common(o, json_flag=False)
    o.set_defaults(func=cmd_open)

    a = sub.add_parser("addon", help="install the Blender add-on that imports AWD files",
                       description="The add-on puts Away3D (.awd) into Blender's File > Import "
                                   "menu and lets you drop .awd files on the 3D view. It calls "
                                   "this installation of awd2gltf to read them.")
    a.add_argument("action", choices=("install", "zip"),
                   help="install: put it into Blender and turn it on; zip: write the file to "
                        "install by hand")
    a.add_argument("-o", "--output", metavar="PATH",
                   help="where `zip` writes the file (default: the current folder)")
    a.add_argument("--blender", metavar="EXE", help="Blender executable (default: auto-detect)")
    _add_common(a, json_flag=False)
    a.set_defaults(func=cmd_addon)

    d = sub.add_parser("doctor", help="check dependencies and find Blender")
    d.add_argument("--blender", metavar="EXE", help="Blender executable to check")
    d.set_defaults(func=cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except OptionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except Awd2GltfError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
