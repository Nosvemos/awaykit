"""Pipeline orchestrator: .awd + .atf -> .glb / .gltf / .obj.

System-Python side: decode ATF textures to PNG, parse the AWD into a scene,
emit an intermediate JSON, then invoke Blender headless to build and export.

Usage:
    python -m do3d.pipeline cubikon              # one mesh
    python -m do3d.pipeline --all                # every mesh in meshes/
    python -m do3d.pipeline cubikon --gltf --obj # extra formats
    python -m do3d.pipeline cubikon --queue      # enqueue on the web UI worker
"""
from __future__ import annotations

from concurrent.futures import CancelledError
import hashlib
import json
import os
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from do3d import config
from do3d.atf import atf_to_png
from do3d.errors import UserError
from do3d.awd import parse_file


def write_json_atomic(path: str, data, **dump_kwargs) -> None:
    """Write JSON via a sibling temp file so readers never see a partial file."""
    directory = os.path.dirname(os.path.abspath(path))
    fd, temp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, **dump_kwargs)
        os.replace(temp, path)
    except BaseException:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise


def _find_texture(textures_dir: str, mesh_name: str, channel: str) -> str | None:
    """Locate a channel ATF, preferring higher resolution (512 > 256 > 128 > none)."""
    # ships.xml abstract_petbasic / abstract_wildpet: all ordinary levels use
    # texture="pet" independently of their pet-1 ... pet-15 geometry.
    level = mesh_name.lower().removeprefix('pet-')
    if mesh_name.lower().startswith('pet-') and level.isdigit() and 1 <= int(level) <= 15:
        mesh_name = 'pet'
    for suffix in ("_512", "_256", "_128", ""):
        atf = os.path.join(textures_dir, f"{mesh_name}_{channel}{suffix}.atf")
        if os.path.exists(atf):
            return atf
    return None


def _resolve_atf(spec: str, dirs: list[str], option: str = "texture") -> str | None:
    """Resolve a user-supplied ATF name (basename, with/without .atf) to a path."""
    config.check_asset_name(spec, option)
    base = spec[:-4] if spec.lower().endswith(".atf") else spec
    for d in dirs:
        p = os.path.join(d, base + ".atf")
        if os.path.exists(p):
            return p
    return None


def _check_mesh_names(mesh_name: str, overlay: str | None) -> None:
    """Mesh and overlay names are joined onto the meshes/textures folders."""
    config.check_asset_name(mesh_name, "mesh")
    if overlay:
        config.check_asset_name(overlay, "overlay")


def resolve_design(mesh_name: str, design: str | None) -> str | None:
    """Validate and normalize a supported DarkOrbit design preset."""
    if design in (None, ""):
        return None
    key = str(design).strip().lower()
    if key not in config.DESIGNS:
        choices = ", ".join(sorted(config.DESIGNS))
        raise UserError(f"unknown design '{design}' (choose {choices})")
    if mesh_name.lower() not in config.DESIGNS[key]['meshes']:
        raise UserError(f"design '{key}' does not support mesh '{mesh_name}'")
    return key


def _design_geometry(mesh_name: str, design: str | None) -> str:
    key = resolve_design(mesh_name, design)
    if key:
        return config.DESIGNS[key]["geometry"]
    return mesh_name


def _design_texture_overrides(mesh_name: str, design: str | None,
                              textures: dict | None) -> dict | None:
    key = resolve_design(mesh_name, design)
    defaults = dict(config.DESIGNS[key]["textures"]) if key else {}
    defaults.update(textures or {})
    return defaults or None


def _input_file_state(path: str | None) -> dict | None:
    if not path:
        return None
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return {"path": os.path.normcase(os.path.abspath(path)),
            "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _texture_input_states(mesh_name: str, textures_dir: str,
                          overrides: dict | None = None) -> dict:
    overrides = overrides or {}
    search = [textures_dir, config.TEXTURES_DIR, config.FX_DIR]
    found = {}
    for channel in config.CHANNELS:
        if overrides.get(channel) == "none":
            continue
        atf = _resolve_atf(overrides[channel], search, f"texture {channel}") \
            if overrides.get(channel) else _find_texture(textures_dir, mesh_name, channel)
        if overrides.get(channel) and not atf:
            raise UserError(f"Missing {channel} ATF: {overrides[channel]}")
        if atf:
            found[channel] = _input_file_state(atf)
    if not found and not overrides:
        single = os.path.join(textures_dir, f"{mesh_name}.atf")
        if os.path.exists(single):
            found["diffuse"] = _input_file_state(single)
    return found


def _pack_away3d_specular(specular_png: str) -> str:
    """Pack Away3D R strength and G gloss into glTF-compatible channels.

    glTF stores roughness in the metallic-roughness texture's G channel and
    KHR_materials_specular strength in the specular texture's alpha channel.
    The source specular map instead stores strength in R and gloss in G.
    """
    with Image.open(specular_png) as source:
        rgba = source.convert("RGBA")
        red, green, _blue, _alpha = rgba.split()
        roughness = green.point(
            lambda gloss: round(255.0 * (2.0 / (50.0 * gloss / 255.0 + 2.0)) ** 0.5)
        )
        zero = Image.new("L", rgba.size, 0)
        packed = Image.merge("RGBA", (zero, roughness, zero, red))
        output = os.path.splitext(specular_png)[0] + "_gltf.png"
        packed.save(output)
    return output


def detect_textures(mesh_name: str, textures_dir: str,
                    single_atf_fallback: bool = False) -> dict[str, str]:
    """Auto-detected {channel: atf_basename} for a mesh (for UI pre-fill)."""
    out = {}
    for channel in config.CHANNELS:
        atf = _find_texture(textures_dir, mesh_name, channel)
        if atf:
            out[channel] = os.path.splitext(os.path.basename(atf))[0]
    if not out and single_atf_fallback:
        single = os.path.join(textures_dir, f"{mesh_name}.atf")
        if os.path.exists(single):
            out["diffuse"] = mesh_name
    return out


def texture_candidates(mesh_name: str, textures_dir: str, limit: int = 5) -> list[str]:
    """Texture-set stems that share ``mesh_name``'s leading name token.

    Only a hint for meshes without auto-detected textures (e.g. plague-mothership
    uses the plague-npc set): a shared prefix does not prove the UV layouts
    match, so these are suggested, never applied automatically.
    """
    import re
    token = re.split(r"[-_]", mesh_name.lower(), maxsplit=1)[0]
    channels = "|".join(config.CHANNELS)
    pattern = re.compile(rf"^(.+)_(?:{channels})(?:_\d+)?\.atf$", re.IGNORECASE)
    found = set()
    for name in os.listdir(textures_dir) if os.path.isdir(textures_dir) else ():
        match = pattern.match(name)
        if match and re.split(r"[-_]", match.group(1).lower(), maxsplit=1)[0] == token:
            found.add(match.group(1))

    def shared(stem):
        count = 0
        for x, y in zip(stem.lower(), mesh_name.lower()):
            if x != y:
                break
            count += 1
        return count
    return sorted(found, key=lambda stem: (-shared(stem), stem))[:limit]


def decode_textures(mesh_name: str, textures_dir: str, model_out: str,
                    overrides: dict | None = None) -> dict[str, str]:
    """Decode each channel ATF to PNG; return {channel: png_path}.

    `overrides` maps a channel -> an ATF basename chosen manually (UI); it takes
    precedence over the filename-convention auto-detection, per channel.
    """
    overrides = overrides or {}
    tex_out = os.path.join(model_out, "textures")
    os.makedirs(tex_out, exist_ok=True)
    search = [textures_dir, config.TEXTURES_DIR, config.FX_DIR]
    found: dict[str, str] = {}
    for channel in config.CHANNELS:
        if overrides.get(channel) == "none":
            continue
        atf = _resolve_atf(overrides[channel], search, f"texture {channel}") \
            if overrides.get(channel) else _find_texture(textures_dir, mesh_name, channel)
        if overrides.get(channel) and not atf:
            raise UserError(f"Missing {channel} ATF: {overrides[channel]}")
        if atf:
            png = os.path.join(tex_out, f"{mesh_name}_{channel}.png")
            try:
                atf_to_png(atf, png)
                found[channel] = png
            except Exception as exc:
                raise UserError(f"Cannot decode {channel} texture {atf}: {exc}") from exc
    if found.get("specular"):
        found["specular_pbr"] = _pack_away3d_specular(found["specular"])
    # fx meshes have no channel convention; fall back to a single <mesh>.atf
    if not found and not overrides:
        single = os.path.join(textures_dir, f"{mesh_name}.atf")
        if os.path.exists(single):
            png = os.path.join(tex_out, f"{mesh_name}_diffuse.png")
            try:
                atf_to_png(single, png)
                found["diffuse"] = png
            except Exception:
                pass
    return found


def build_scene_json(mesh_name: str, meshes_dir: str, textures_dir: str,
                     model_out: str, work: str, textures: dict | None = None,
                     clip: str | None = None, overlay: str | None = None,
                     output_name: str | None = None, hide_objects: list[str] | None = None,
                     design: str | None = None,
                     appearance: dict | None = None) -> str:
    """Parse the AWD and write the intermediate scene JSON. Returns its path."""
    _check_mesh_names(mesh_name, overlay)
    design = resolve_design(mesh_name, design)
    textures = _design_texture_overrides(mesh_name, design, textures)
    geometry_mesh = _design_geometry(mesh_name, design)
    export_name = config.safe_output_name(output_name, mesh_name)
    scene = parse_file(os.path.join(meshes_dir, f"{geometry_mesh}.awd"))
    main_textures = decode_textures(geometry_mesh, textures_dir, model_out,
                                   overrides=textures)

    objects = []

    def _should_hide(name: str) -> bool:
        if not hide_objects:
            return False
        return any(h in name for h in hide_objects if h)

    used_names = set()

    def add_scene_objects(sc, texs, is_overlay=False):
        for inst in sc.instances:
            geo = sc.geometry_for(inst)
            if not geo or not geo.subs:
                continue
            # merge sub-meshes into one vertex/index/uv set
            positions, indices, uvs, normals = [], [], [], []
            has_complete_normals = bool(geo.subs)
            for sub in geo.subs:
                base = len(positions) // 3
                positions += sub.positions
                indices += [base + i for i in sub.indices]
                uvs += sub.uvs if sub.uvs else [0.0] * (sub.vertex_count * 2)
                if len(sub.normals) == sub.vertex_count * 3:
                    normals += sub.normals
                else:
                    has_complete_normals = False
            is_point = inst.is_point
            # vertex-animation clips targeting this instance's geometry -> each becomes
            # its own named glTF animation (morph targets). `clip` limits to one clip;
            # otherwise every matching clip is exported separately.
            clips_out = []
            for c in sc.clips:
                if c.geometry_id != inst.geometry_id or (clip and c.name != clip):
                    continue
                frames = [fr for fr in c.frames if len(fr) == len(positions)]
                if frames:
                    clips_out.append({"name": c.name, "frames": frames})
            object_name = inst.name
            suffix = 1
            while object_name in used_names:
                object_name = f'{inst.name}.{suffix:03d}'
                suffix += 1
            used_names.add(object_name)
            objects.append({
                "name": object_name,
                "overlay": is_overlay,
                "matrix": _matrix16(inst, config.DESIGNS[design].get("mesh_scale", 1) if design and not is_overlay else 1),
                "positions": positions,
                "indices": indices,
                "uvs": uvs,
                # Away3D may omit this stream; preserve it exactly when every
                # merged sub-mesh supplies one, otherwise let Blender derive it.
                "normals": normals if has_complete_normals else [],
                # points become empties and need no textures; body meshes share the set
                "textures": {} if is_point else texs,
                "clips": clips_out,
                "hide": _should_hide(inst.name),
            })

    add_scene_objects(scene, main_textures)

    if overlay:
        overlay_scene = parse_file(os.path.join(meshes_dir, f"{overlay}.awd"))
        overlay_textures = decode_textures(overlay, textures_dir, model_out)
        add_scene_objects(overlay_scene, overlay_textures, is_overlay=True)

    data = {"name": export_name, "source": mesh_name,
            "geometry_source": geometry_mesh, "design": design,
            "appearance": appearance, "objects": objects,
            "bounds_radius": _scene_bounds_radius(objects)}
    os.makedirs(work, exist_ok=True)
    json_path = os.path.join(work, f"{export_name}.scene.json")
    write_json_atomic(json_path, data)
    return json_path


def _matrix16(inst, scale=1) -> list[float]:
    rows = inst.matrix_rows()
    rows = [[v * scale if i < 3 else v for v in row] for i, row in enumerate(rows)]
    return [v for row in rows for v in row]


def _scene_bounds_radius(objects: list[dict]) -> float:
    """Return the visible model's bounding-sphere radius in scene units."""
    world_points = []
    point_prefixes = config.POINT_PREFIXES
    for obj in objects:
        if obj.get('hide') or obj.get('name', '').startswith(point_prefixes):
            continue
        positions, matrix = obj.get('positions') or (), obj.get('matrix') or ()
        if len(matrix) != 16 or len(positions) < 3:
            continue
        # Vectorized: large hulls have tens of thousands of vertices and this
        # runs on every conversion. A trailing partial triple is ignored.
        count = len(positions) // 3
        local = np.asarray(positions[:count * 3], dtype=np.float64).reshape(count, 3)
        rows = np.asarray(matrix, dtype=np.float64).reshape(4, 4)
        world_points.append(local @ rows[:3, :3].T + rows[:3, 3])
    if not world_points:
        return 0.
    world = np.concatenate(world_points)
    center = (world.min(axis=0) + world.max(axis=0)) / 2
    return float(np.sqrt(((world - center) ** 2).sum(axis=1).max()))


def require_mesh(mesh_name: str, fx: bool = False, overlay: str | None = None,
                 design: str | None = None) -> None:
    """Fail early with ``not found: <path>`` when a source .awd is missing."""
    _check_mesh_names(mesh_name, overlay)
    meshes_dir = config.FX_DIR if fx else config.MESHES_DIR
    names = [_design_geometry(mesh_name, design)] + ([overlay] if overlay else [])
    for name in names:
        path = os.path.join(meshes_dir, f"{name}.awd")
        if not os.path.isfile(path):
            raise UserError(f"not found: {path}")


def build_inputs(mesh_name: str, fx: bool = False, textures: dict | None = None,
                 clip: str | None = None, overlay: str | None = None,
                 hide_objects: list[str] | None = None,
                 output_name: str | None = None,
                 design: str | None = None) -> dict:
    """Return the normalized inputs that determine a generated GLB."""
    _check_mesh_names(mesh_name, overlay)
    design = resolve_design(mesh_name, design)
    if design and fx:
        raise UserError("PET design presets cannot be applied to FX meshes")
    effective_textures = _design_texture_overrides(mesh_name, design, textures)
    geometry_mesh = _design_geometry(mesh_name, design)
    export_name = config.safe_output_name(output_name, mesh_name)
    meshes_dir = config.FX_DIR if fx else config.MESHES_DIR
    textures_dir = config.FX_DIR if fx else config.TEXTURES_DIR
    overlay_files = None
    if overlay:
        overlay_files = {
            "awd": _input_file_state(os.path.join(meshes_dir, f"{overlay}.awd")),
            "textures": _texture_input_states(overlay, textures_dir),
        }
    return {
        "source": mesh_name,
        "export_name": export_name,
        "fx": bool(fx),
        "textures": dict(textures or {}),
        "design": design,
        "design_recipe": config.DESIGNS.get(design),
        "clip": clip or None,
        "overlay": overlay or None,
        "hide_objects": list(hide_objects or []),
        "input_files": {
            "awd": _input_file_state(os.path.join(meshes_dir, f"{geometry_mesh}.awd")),
            "textures": _texture_input_states(geometry_mesh, textures_dir,
                                               effective_textures),
            "overlay": overlay_files,
        },
    }


def stop_process(process: subprocess.Popen, timeout: float = 2.0) -> None:
    """Stop and reap a child process, escalating if it ignores termination."""
    if process.poll() is not None:
        return
    try:
        process.terminate()
    except OSError:
        pass
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait()
        except OSError:
            pass
    except OSError:
        pass


class ProcessFailedError(subprocess.CalledProcessError):
    """CalledProcessError whose message names the program and its last output.

    The default message is just the (very long) argv repr, which hides why
    Blender failed; queue jobs surface ``str(exc)`` to the user.
    """

    def __str__(self) -> str:
        program = os.path.basename(str(self.cmd[0])) if self.cmd else "process"
        message = f"{program} exited with status {self.returncode}"
        if self.output:
            message += "; last output:\n" + self.output
        return message


_ERROR_TAIL_LINES = 8


def _start_process(cmd: list[str], **kwargs):
    try:
        return subprocess.Popen(cmd, **kwargs)
    except FileNotFoundError as exc:
        hint = " (set the BLENDER environment variable)" \
            if cmd and cmd[0] == config.BLENDER_EXE else ""
        raise FileNotFoundError(
            exc.errno, f"executable not found: {cmd[0]}{hint}", cmd[0]) from exc


def run_cmd(cmd: list[str], progress=None, cancel_event=None,
            process_callback=None) -> None:
    """Run a subprocess, stream progress, and optionally support cancellation."""
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("job cancelled")
    if progress is None and cancel_event is None:
        # Output goes straight to the console, so the user already sees it.
        p = _start_process(cmd)
        try:
            return_code = p.wait()
        finally:
            stop_process(p)
        if return_code:
            raise ProcessFailedError(return_code, cmd)
        return
    # Blender writes UTF-8; the Windows locale codec would raise mid-stream on
    # non-ASCII paths or object names, so decode explicitly and never fail.
    p = _start_process(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, encoding="utf-8", errors="replace", bufsize=1)
    tail: list[str] = []
    try:
        if process_callback:
            process_callback(p)
        for line in p.stdout:
            if cancel_event is not None and cancel_event.is_set():
                stop_process(p)
                raise CancelledError("job cancelled")
            line = line.strip()
            if line:
                tail.append(line)
                del tail[:-_ERROR_TAIL_LINES]
                if progress:
                    progress(line)
        return_code = p.wait()
        if cancel_event is not None and cancel_event.is_set():
            raise CancelledError("job cancelled")
        if return_code:
            raise ProcessFailedError(return_code, cmd, output="\n".join(tail))
    finally:
        if p.poll() is None:
            stop_process(p)
        if p.stdout:
            p.stdout.close()
        if process_callback:
            process_callback(None)


def run_blender(scene_json: str, out_glb: str, gltf: bool, obj: bool,
                progress=None, cancel_event=None, process_callback=None) -> None:
    cmd = [config.BLENDER_EXE, "--background", "--python-exit-code", "1", "--python",
           config.BUILD_SCENE_SCRIPT, "--", scene_json, out_glb]
    if gltf:
        cmd.append("--gltf")
    if obj:
        cmd.append("--obj")
    run_cmd(cmd, progress, cancel_event=cancel_event,
            process_callback=process_callback)


# --- packed .blend provenance ---------------------------------------------
# model/<name>.blend is the scene exactly as Blender set it up for frame 1
# (source shaders, camera, lights, particle snapshot). Only render_sprites.py
# saves it; convert's scene-only pass and render pass ``blend_path`` to it only
# when the file on disk was not already produced from the same inputs.
# Settings applied after Blender (crop, coordinate origin, filename numbering)
# do not change the saved scene and are left out of the fingerprint.
_BLEND_IGNORED_KEYS = frozenset({
    "blend_path", "frame_start", "stable_crop", "crop_padding", "coord_origin",
    "crop_align", "pixel_match_reference",
})
BLEND_STAMP_VERSION = 1


def _file_digest(path: str | None) -> str | None:
    if not path or not os.path.isfile(path):
        return None
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def blend_fingerprint(cfg: dict, glb: str) -> str:
    """Hash every input that shapes the saved .blend scene."""
    inputs = {
        "version": BLEND_STAMP_VERSION,
        "cfg": {k: v for k, v in cfg.items() if k not in _BLEND_IGNORED_KEYS},
        "glb": _file_digest(glb),
        "source_scene": _file_digest(cfg.get("source_scene")),
        "particle_scene": _file_digest(cfg.get("particle_scene")),
    }
    blob = json.dumps(inputs, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def blend_stamp_path(work: str, export_name: str) -> str:
    return os.path.join(work, f"{export_name}_blend.json")


def blend_is_current(blend_path: str, stamp_path: str, fingerprint: str) -> bool:
    """True when ``blend_path`` exists and was saved from ``fingerprint``."""
    if not os.path.isfile(blend_path):
        return False
    try:
        with open(stamp_path, encoding="utf-8") as f:
            stamp = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(stamp, dict) and stamp.get("fingerprint") == fingerprint


def discard_blend_stamp(stamp_path: str) -> None:
    """Forget the stamp before Blender rewrites the .blend (it may fail midway)."""
    try:
        os.remove(stamp_path)
    except FileNotFoundError:
        pass


def convert(mesh_name: str, gltf: bool = False, obj: bool = False,
            run: bool = True, fx: bool = False, textures: dict | None = None,
            clip: str | None = None, overlay: str | None = None,
            output_name: str | None = None, hide_objects: list[str] | None = None,
            progress=None, cancel_event=None, process_callback=None,
            design: str | None = None, save_blend: bool = True,
            effect_style: str = "softened", appearance_overrides: dict | None = None,
            effect_preset: str = "auto") -> str:
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("job cancelled")
    export_name = config.safe_output_name(output_name, mesh_name)
    design = resolve_design(mesh_name, design)
    if design and fx:
        raise UserError("PET design presets cannot be applied to FX meshes")
    appearance_preset, appearance = config.resolve_appearance_settings(
        effect_preset, design, appearance_overrides)
    effective_textures = _design_texture_overrides(mesh_name, design, textures)
    # Validate every source (mesh, overlay, texture overrides) before creating
    # folders or launching Blender: a bad override must not overwrite a good
    # GLB/.blend with an untextured build.
    require_mesh(mesh_name, fx=fx, overlay=overlay, design=design)
    inputs = build_inputs(mesh_name, fx=fx, textures=textures, clip=clip,
                          overlay=overlay, hide_objects=hide_objects,
                          output_name=export_name, design=design)
    meshes_dir = config.FX_DIR if fx else config.MESHES_DIR
    textures_dir = config.FX_DIR if fx else config.TEXTURES_DIR
    out_base = config.FX_OUT if fx else config.OUT_DIR
    model = config.model_dir(export_name, out_base)
    work = config.work_dir(export_name, out_base)
    # build_scene_json parses the AWD before it writes anything, so an
    # unreadable mesh leaves no empty output folder behind.
    scene_json = build_scene_json(mesh_name, meshes_dir, textures_dir, model, work,
                                  textures=effective_textures, clip=clip, overlay=overlay,
                                  output_name=export_name, hide_objects=hide_objects,
                                  design=design, appearance=appearance)
    os.makedirs(model, exist_ok=True)
    with open(scene_json, encoding="utf-8") as f:
        mesh_radius = json.load(f).get("bounds_radius", 100.)
    out_glb = os.path.join(model, f"{export_name}.glb")
    if run:
        # Drop the previous provenance stamp first: if Blender fails part-way
        # through overwriting the GLB, a still-matching stamp would make the
        # next render reuse the broken model instead of rebuilding it.
        build_stamp = os.path.join(work, f"{export_name}_build.json")
        try:
            os.remove(build_stamp)
        except FileNotFoundError:
            pass
        run_blender(scene_json, out_glb, gltf, obj, progress=progress,
                    cancel_event=cancel_event, process_callback=process_callback)
        if not os.path.isfile(out_glb) or os.path.getsize(out_glb) == 0:
            raise RuntimeError(
                f"Blender finished without creating the expected GLB: {out_glb}")
        if save_blend:
            blend_path = os.path.join(model, f'{export_name}.blend')
            cfg = {**config.RENDER_DEFAULTS, **config.RENDER_PROFILES['darkorbit'],
                   'frames': 1, 'source_scene': scene_json, 'effect_style': effect_style}
            def check_cancelled():
                if cancel_event is not None and cancel_event.is_set():
                    raise CancelledError('job cancelled')
            if appearance is not None:
                cfg['appearance'] = appearance
            if appearance_preset and cfg.get('design_particles', True):
                from do3d.fx.scene import prepare
                recipes = config.design_particles(appearance_preset, appearance,
                                                  mesh_radius=mesh_radius)
                if recipes:
                    cfg['particle_scene'] = prepare(recipes, work, cfg, check_cancelled)
            # The scene-only pass exists solely to save the .blend; skip the
            # whole Blender launch when an identical one is already on disk.
            fingerprint = blend_fingerprint(cfg, out_glb)
            blend_stamp = blend_stamp_path(work, export_name)
            if not blend_is_current(blend_path, blend_stamp, fingerprint):
                discard_blend_stamp(blend_stamp)
                cfg['blend_path'] = blend_path
                cfg_path = os.path.join(work, f'{export_name}_scene_cfg.json')
                write_json_atomic(cfg_path, cfg)
                run_cmd([config.BLENDER_EXE, '--background', '--python-exit-code', '1',
                         '--python', config.RENDER_SCRIPT, '--', out_glb, work,
                         cfg_path, '--scene-only'], progress, cancel_event=cancel_event,
                        process_callback=process_callback)
                if os.path.isfile(blend_path):
                    write_json_atomic(blend_stamp, {'fingerprint': fingerprint})
        write_json_atomic(build_stamp, {"version": config.MODEL_BUILD_VERSION, **inputs})
    return out_glb


def main():
    from do3d.cli import main as cli_main
    cli_main(["convert", *sys.argv[1:]])


if __name__ == "__main__":
    main()
