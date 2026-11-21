"""Turntable sprite render orchestrator.

Builds the render config (defaults + CLI overrides), invokes Blender headless
to render frames + raw point coordinates, then does the stable crop and
coordinate adjustment in system Python (Pillow).

Usage:
    python -m do3d.render sibelon
    python -m do3d.render sibelon --frames 36 --resolution 512
    python -m do3d.render sibelon --camera-model orbit --light-model blender --hdri city.exr
    python -m do3d.render sibelon --queue --follow
    python -m do3d.render --all
"""
from __future__ import annotations

from concurrent.futures import CancelledError
import glob
import json
import math
import os
import statistics
import sys

import numpy as np
from PIL import Image

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from do3d import config
from do3d.pipeline import (blend_fingerprint, blend_is_current, blend_stamp_path,
                          build_inputs, convert, discard_blend_stamp, resolve_design,
                          run_cmd, write_json_atomic)


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def stable_crop(out_dir: str, raw: dict, padding: int, origin: str,
                align_box: list[int] | None = None,
                cancel_check=None) -> tuple[dict, dict]:
    """Crop every frame to one global alpha+point bbox; return adjusted coords."""
    res = raw["resolution"]
    paths = [os.path.join(out_dir, fn) for fn in raw["frames"]]
    points = raw["points"]

    if align_box:
        gx1, gy1, gx2, gy2 = align_box
    else:
        threshold = raw.get('crop_alpha_threshold', 10)
        lut = [255 if p > threshold else 0 for p in range(256)]
        gx1 = gy1 = res
        gx2 = gy2 = 0
        for i, path in enumerate(paths):
            if cancel_check:
                cancel_check()
            with Image.open(path) as image:
                bbox = image.convert("RGBA").getchannel("A").point(lut).getbbox()
            if not bbox:
                continue
            x1, y1, x2, y2 = bbox
            for vals in points.values():
                v = vals[i]
                if v:
                    # bbox right/bottom are exclusive; keep the (rounded) point
                    # pixel inside the crop so its coordinate stays in range.
                    x1, y1 = min(x1, math.floor(v[0])), min(y1, math.floor(v[1]))
                    x2, y2 = max(x2, math.ceil(v[0]) + 1), max(y2, math.ceil(v[1]) + 1)
            gx1, gy1 = min(gx1, x1 - padding), min(gy1, y1 - padding)
            gx2, gy2 = max(gx2, x2 + padding), max(gy2, y2 + padding)

        gx1, gy1 = _clamp(gx1, 0, res), _clamp(gy1, 0, res)
        gx2, gy2 = _clamp(gx2, 0, res), _clamp(gy2, 0, res)
        # nothing visible in any frame (e.g. empty render) -> keep the full frame
        if gx2 <= gx1 or gy2 <= gy1:
            gx1, gy1, gx2, gy2 = 0, 0, res, res
    crop_h = gy2 - gy1
    for path in paths:
        if cancel_check:
            cancel_check()
        with Image.open(path) as image:
            cropped = image.convert("RGBA").crop((gx1, gy1, gx2, gy2))
        cropped.save(path)

    adjusted: dict[str, list] = {}
    for name, vals in points.items():
        out = []
        for v in vals:
            if not v:
                out.append("OFF")
                continue
            x, y = v[0] - gx1, v[1] - gy1
            if origin == "BOTTOM_LEFT":
                y = (crop_h - 1) - y
            out.append([int(round(x)), int(round(y))])
        adjusted[name] = out
    return adjusted, {"crop": [gx1, gy1, gx2, gy2], "size": [gx2 - gx1, gy2 - gy1]}


def _reference_sprite_data(mesh_name: str) -> str | None:
    """Find the matching DarkOrbit client atlas metadata, when installed."""
    mesh_key = mesh_name.lower().replace("-", "_")
    ship_group = "pets" if mesh_key.startswith("pet_") else "players"
    filename = f"{mesh_key}_data.json"
    configured = os.environ.get("DARKORBIT_REFERENCE_CLIENT")
    client_roots = [configured] if configured else []
    # The user's reference client normally sits next to this tool checkout.
    client_roots.append(os.path.join(os.path.dirname(config.ROOT), "NosGalaxy_2012", "client"))
    for client_root in client_roots:
        if not client_root:
            continue
        path = os.path.join(client_root, "assets", "spacemap", "ships", ship_group, filename)
        if os.path.isfile(path):
            return path
    return None


def _alpha_bbox(image: Image.Image, threshold: int):
    alpha = image.convert("RGBA").getchannel("A")
    return alpha.point(lambda value: 255 if value >= threshold else 0).getbbox()


def _fit_ship_frames_to_reference(mesh_name: str, frame_paths: list[str], coords: dict,
                                  meta: dict, resolution: int, progress=None,
                                  cancel_check=None) -> dict | None:
    """Match source sprite scale and canvas around the fixed mesh midpoint.

    This runs after the common crop, so every frame shares the same camera-space
    mesh midpoint. The identical scale and paste offset are used for all frames.
    """
    reference_path = _reference_sprite_data(mesh_name)
    if not reference_path:
        if progress:
            progress(f"reference sprite atlas not found for {mesh_name}; pixel fit skipped")
        return None
    try:
        with open(reference_path, encoding="utf-8") as f:
            reference = json.load(f)
        ref_meta = reference["meta"]
        frame_w, frame_h = map(int, ref_meta["frameSize"])
        rects = reference["rects"]
        image_path = os.path.join(os.path.dirname(reference_path), ref_meta["image"])
        if not os.path.isfile(image_path) or not rects:
            raise ValueError("atlas image or frame rectangles are missing")
        with Image.open(image_path) as atlas_file:
            atlas = atlas_file.convert("RGBA")
        source_sizes = []
        frame_count = len(frame_paths)
        sample_indices = [round(i * (len(rects) - 1) / max(frame_count - 1, 1))
                          for i in range(frame_count)]
        for index in sample_indices:
            x, y = map(int, rects[index])
            bounds = _alpha_bbox(atlas.crop((x, y, x + frame_w, y + frame_h)), 240)
            if bounds:
                source_sizes.append((bounds[2] - bounds[0], bounds[3] - bounds[1]))
        if len(source_sizes) != frame_count:
            raise ValueError("reference atlas does not contain enough visible frames")
        source_hull_w = statistics.median(width for width, _ in source_sizes)
        source_hull_h = statistics.median(height for _, height in source_sizes)
    except (OSError, KeyError, TypeError, ValueError, IndexError) as exc:
        if progress:
            progress(f"reference sprite atlas unavailable for {mesh_name}: {exc}; pixel fit skipped")
        return None

    crop = meta.get("crop")
    if not isinstance(crop, list) or len(crop) != 4:
        if progress:
            progress(f"stable crop metadata missing for {mesh_name}; pixel fit skipped")
        return None
    crop_x, crop_y, crop_r, crop_b = map(int, crop)
    source_crop_w, source_crop_h = crop_r - crop_x, crop_b - crop_y
    rendered_sizes = []
    for path in frame_paths:
        if cancel_check:
            cancel_check()
        with Image.open(path) as image:
            bounds = _alpha_bbox(image, 245)
        if bounds:
            rendered_sizes.append((bounds[2] - bounds[0], bounds[3] - bounds[1]))
    if len(rendered_sizes) != frame_count:
        raise RuntimeError(f"{mesh_name}: could not measure all rendered ship frames")
    render_hull_w = statistics.median(width for width, _ in rendered_sizes)
    render_hull_h = statistics.median(height for _, height in rendered_sizes)
    scale = math.sqrt((source_hull_w / render_hull_w) *
                      (source_hull_h / render_hull_h))

    target_w = math.ceil(frame_w * 1.16)
    target_h = math.ceil(frame_h * 1.16)
    resized_w = max(1, round(source_crop_w * scale))
    resized_h = max(1, round(source_crop_h * scale))
    scale_x, scale_y = resized_w / source_crop_w, resized_h / source_crop_h
    input_anchor_x = (resolution - 1) / 2 - crop_x
    input_anchor_y = (resolution - 1) / 2 - crop_y
    output_anchor_x, output_anchor_y = (target_w - 1) / 2, (target_h - 1) / 2
    paste_x = round(output_anchor_x - ((input_anchor_x + 0.5) * scale_x - 0.5))
    paste_y = round(output_anchor_y - ((input_anchor_y + 0.5) * scale_y - 0.5))
    if progress:
        progress(f"matching {mesh_name} frames to {frame_w}x{frame_h} reference sprite")

    for path in frame_paths:
        if cancel_check:
            cancel_check()
        with Image.open(path) as image:
            resized = image.convert("RGBA").resize(
                (resized_w, resized_h), Image.Resampling.LANCZOS)
        fitted = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
        fitted.paste(resized, (paste_x, paste_y))
        pixels = np.asarray(fitted).copy()
        yy = np.minimum(np.arange(target_h) + 1, target_h - np.arange(target_h)).astype(np.float32)
        xx = np.minimum(np.arange(target_w) + 1, target_w - np.arange(target_w)).astype(np.float32)
        fade_y = np.clip(yy / 6.0, 0.0, 1.0)
        fade_x = np.clip(xx / 6.0, 0.0, 1.0)
        fade_y = fade_y * fade_y * (3.0 - 2.0 * fade_y)
        fade_x = fade_x * fade_x * (3.0 - 2.0 * fade_x)
        pixels[:, :, 3] = np.rint(
            pixels[:, :, 3].astype(np.float32) * fade_y[:, None] * fade_x[None, :]
        ).astype(np.uint8)
        Image.fromarray(pixels, "RGBA").save(path, optimize=True)

    for point, samples in coords.items():
        converted = []
        for position in samples:
            if position == "OFF" or position is None:
                converted.append("OFF")
            else:
                converted.append([
                    int(round((float(position[0]) + 0.5) * scale_x - 0.5 + paste_x)),
                    int(round((float(position[1]) + 0.5) * scale_y - 0.5 + paste_y)),
                ])
        coords[point] = converted

    meta["source_render_crop"] = crop
    meta["source_render_size"] = meta.get("size", [source_crop_w, source_crop_h])
    meta["size"] = [target_w, target_h]
    fit = {
        "source": os.path.abspath(reference_path),
        "source_frame_size": [frame_w, frame_h],
        "source_hull_median": [source_hull_w, source_hull_h],
        "render_hull_median": [render_hull_w, render_hull_h],
        "scale": scale,
        "effective_scale": [scale_x, scale_y],
        "target_size": [target_w, target_h],
        "input_mesh_midpoint": [input_anchor_x, input_anchor_y],
        "output_mesh_midpoint": [output_anchor_x, output_anchor_y],
        "paste_origin": [paste_x, paste_y],
        "source_crop": crop,
        "effect_padding_fraction": 0.16,
        "centering": "fixed projected mesh-bounds midpoint for every frame; no per-frame alpha-bounds recentering",
        "frame_count": frame_count,
    }
    meta["pixel_match_reference"] = fit
    return fit


def render(mesh_name: str, overrides: dict, fx: bool = False,
           textures: dict | None = None, clip: str | None = None,
           overlay: str | None = None, output_name: str | None = None,
           progress=None, cancel_event=None, process_callback=None,
           cancel_check=None, design: str | None = None,
           effect_preset: str = "auto",
           appearance_overrides: dict | None = None) -> str:
    def check_cancelled():
        if cancel_check:
            cancel_check()
        elif cancel_event is not None and cancel_event.is_set():
            raise CancelledError("job cancelled")

    check_cancelled()
    overrides = dict(overrides or {})
    effect_preset = overrides.pop("effect_preset", effect_preset)
    inline_appearance = {
        key: overrides.pop(key) for key in config.APPEARANCE_KEYS
        if key in overrides
    }
    appearance_overrides = {**inline_appearance, **(appearance_overrides or {})}
    design = resolve_design(mesh_name, design)
    appearance_preset, appearance = config.resolve_appearance_settings(
        effect_preset, design, appearance_overrides)
    export_name = config.safe_output_name(output_name, mesh_name)
    base = config.FX_OUT if fx else config.OUT_DIR

    # Resolve and validate the render settings before any expensive work, so a
    # bad value fails here with its name instead of inside Blender after a
    # full GLB build.
    cfg = dict(config.RENDER_DEFAULTS)
    profile = overrides.get("profile") or cfg.get("profile")
    if profile in config.RENDER_PROFILES:
        cfg.update(config.RENDER_PROFILES[profile])
    quality = overrides.get("quality") or cfg.get("quality")
    if quality in config.QUALITY_PRESETS:
        cfg.update(config.QUALITY_PRESETS[quality])
    cfg.update(overrides)
    _validate_render_cfg(cfg)
    work = config.work_dir(export_name, base)
    cfg_path = os.path.join(work, f"{export_name}_render_cfg.json")
    # Read before this run rewrites its own cfg/meta (an export may align to itself).
    align_box = _resolve_crop_align(cfg.get("crop_align"), base, cfg["resolution"])

    glb = os.path.join(config.model_dir(export_name, base), f"{export_name}.glb")
    build_stamp = os.path.join(work, f"{export_name}_build.json")
    try:
        with open(build_stamp, encoding="utf-8") as f:
            built = json.load(f)
    except (OSError, ValueError, TypeError):
        built = {}
    if not isinstance(built, dict):
        built = {}
    hide_objs = overrides.get("hide_objects")
    expected_build = build_inputs(
        mesh_name, fx=fx, textures=textures, clip=clip, overlay=overlay,
        hide_objects=hide_objs, output_name=export_name, design=design)
    build_matches = (built.get("version") == config.MODEL_BUILD_VERSION and
                     all(built.get(key) == value
                         for key, value in expected_build.items()))
    # Rebuild missing/stale GLBs as well as explicit per-run source overrides.
    # Compare provenance too: one export name can be reused for different
    # source meshes or build options, and must not keep the previous model.
    if (textures or clip or overlay or hide_objs or not os.path.exists(glb) or
            not build_matches):
        if progress:
            progress("building glb…")
        convert(mesh_name, fx=fx, textures=textures, clip=clip, overlay=overlay,
                output_name=export_name, hide_objects=hide_objs, design=design,
                appearance_overrides=appearance_overrides,
                effect_preset=effect_preset,
                save_blend=False,
                progress=progress,
                cancel_event=cancel_event, process_callback=process_callback)

    check_cancelled()
    sprites = config.sprites_dir(export_name, base)
    os.makedirs(work, exist_ok=True)
    os.makedirs(sprites, exist_ok=True)
    # clear previous frames so the sprite set always matches this run's frame count
    # (escape the directory: a checkout path may contain glob characters like "[")
    for old in glob.glob(os.path.join(glob.escape(sprites), f"{export_name}_*.png")):
        os.remove(old)

    if appearance is not None:
        cfg["appearance"] = appearance
    cfg["source_scene"] = os.path.join(work, f"{export_name}.scene.json")
    cfg["effect_preset"] = effect_preset
    if appearance_preset and cfg.get("design_particles", True):
        from do3d.fx.scene import prepare
        with open(cfg["source_scene"], encoding="utf-8") as f:
            mesh_radius = json.load(f).get("bounds_radius", 100.)
        recipes = config.design_particles(appearance_preset, appearance,
                                          mesh_radius=mesh_radius)
        if recipes:
            cfg["particle_scene"] = prepare(recipes, work, cfg, check_cancelled)
    # Re-save the packed .blend (frame-1 scene) only when it is missing or was
    # produced from different inputs; packing + saving on every render is waste.
    blend_path = os.path.join(config.model_dir(export_name, base), f"{export_name}.blend")
    blend_stamp = blend_stamp_path(work, export_name)
    fingerprint = blend_fingerprint(cfg, glb)
    save_blend = not blend_is_current(blend_path, blend_stamp, fingerprint)
    if save_blend:
        discard_blend_stamp(blend_stamp)
        cfg["blend_path"] = blend_path
    write_json_atomic(cfg_path, cfg)

    if progress:
        progress("rendering frames…")
    run_cmd([config.BLENDER_EXE, "--background", "--python-exit-code", "1", "--python",
             config.RENDER_SCRIPT, "--", glb, sprites, cfg_path], progress,
            cancel_event=cancel_event, process_callback=process_callback)
    check_cancelled()
    if save_blend and os.path.isfile(blend_path):
        write_json_atomic(blend_stamp, {"fingerprint": fingerprint})

    raw_path = os.path.join(sprites, f"{export_name}_render_raw.json")
    if not os.path.isfile(raw_path):
        raise RuntimeError(
            "Blender finished without writing render metadata at "
            f"{raw_path}; check the preceding Blender output in the queue log")
    with open(raw_path, encoding="utf-8") as f:
        raw = json.load(f)
    if cfg.get('particle_scene'):
        # The faint outer tail is part of the effect, not disposable empty space.
        raw['crop_alpha_threshold'] = 0

    if cfg["stable_crop"] or align_box:
        coords, meta = stable_crop(sprites, raw, cfg["crop_padding"],
                                   cfg["coord_origin"], align_box=align_box,
                                   cancel_check=check_cancelled)
    else:
        res = raw["resolution"]
        coords = {}
        for k, vals in raw["points"].items():
            coords[k] = []
            for v in vals:
                if not v:
                    coords[k].append("OFF")
                    continue
                # Blender reports top-left pixel coordinates; honour --origin
                # here too, exactly as stable_crop does for the cropped frame.
                y = (res - 1) - v[1] if cfg["coord_origin"] == "BOTTOM_LEFT" else v[1]
                coords[k].append([int(round(v[0])), int(round(y))])
        meta = {"size": [res] * 2}
    os.remove(raw_path)  # keep sprites/ tidy (kept until here for failed crops)

    pixel_fit = None
    if cfg.get("profile") == "darkorbit" and cfg.get("mode") == "ship" and design:
        frame_paths = [os.path.join(sprites, name) for name in raw["frames"]]
        pixel_fit = _fit_ship_frames_to_reference(
            mesh_name, frame_paths, coords, meta, int(cfg["resolution"]),
            progress=progress, cancel_check=check_cancelled)
        if pixel_fit:
            cfg["pixel_match_reference"] = pixel_fit
            write_json_atomic(cfg_path, cfg)

    # Coords.json only when there are tracked points (ship mode); item / point-less
    # renders skip it. Flat {point_name: [[x, y] | "OFF", ...]} matches the app format.
    coords_path = os.path.join(sprites, f"{export_name}_Coords.json")
    if coords:
        write_json_atomic(coords_path, coords, indent=4)
    elif os.path.exists(coords_path):
        os.remove(coords_path)  # stale coords from a previous ship-mode run
    write_json_atomic(os.path.join(work, f"{export_name}_meta.json"), meta, indent=4)
    return sprites


def _number(cfg: dict, key: str, *, integer: bool = False, minimum=None,
            maximum=None, allow_none: bool = False):
    """Validate one numeric render option in place and return it."""
    value = cfg.get(key)
    if value is None and allow_none:
        return None
    kind = "an integer" if integer else "a number"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"render option {key} must be {kind}, got {value!r}")
    if not math.isfinite(value) or (integer and value != int(value)):
        raise ValueError(f"render option {key} must be {kind}, got {value!r}")
    if integer:
        value = cfg[key] = int(value)
    if (minimum is not None and value < minimum) or \
            (maximum is not None and value > maximum):
        bounds = (f"between {minimum} and {maximum}" if maximum is not None
                  else f"at least {minimum}")
        raise ValueError(f"render option {key} must be {bounds}, got {value!r}")
    return value


def _validate_render_cfg(cfg: dict) -> None:
    """Reject values that would otherwise fail obscurely inside Blender."""
    _number(cfg, "frames", integer=True, minimum=1)
    _number(cfg, "resolution", integer=True, minimum=1, maximum=16384)
    _number(cfg, "samples", integer=True, minimum=1)
    _number(cfg, "frame_start", integer=True)
    _number(cfg, "crop_padding", integer=True, minimum=0)
    _number(cfg, "total_degrees")
    _number(cfg, "deg_per_frame", allow_none=True)
    _number(cfg, "cam_margin", minimum=0.01)
    _number(cfg, "cam_fov", minimum=0.1, maximum=179.9)
    _number(cfg, "anim_frame_start", allow_none=True)
    _number(cfg, "anim_frame_end", allow_none=True)
    if cfg.get("world_hdri"):   # joined onto Blender's studio-lights folder
        config.check_asset_name(cfg["world_hdri"], "render option world_hdri")
    if cfg.get("coord_origin") not in ("TOP_LEFT", "BOTTOM_LEFT"):
        raise ValueError("render option coord_origin must be TOP_LEFT or "
                         f"BOTTOM_LEFT, got {cfg.get('coord_origin')!r}")


def _resolve_crop_align(crop_align, base: str, resolution: int) -> list[int] | None:
    """Return the reference crop box for ``crop_align``, scaled to ``resolution``.

    ``crop_align`` is a ``*_meta.json`` path or an export name under ``base``
    (falling back to the ordinary output root). An explicit but unusable
    reference is an error rather than a silently unaligned render.
    """
    if crop_align in (None, ""):
        return None
    reference = str(crop_align)
    if os.path.isfile(reference):
        meta_path = reference
        master_cfg_path = meta_path.replace("_meta.json", "_render_cfg.json")
    else:
        meta_path = master_cfg_path = None
        for root in dict.fromkeys((base, config.OUT_DIR)):
            work = os.path.join(root, reference, "work")
            candidate = os.path.join(work, f"{reference}_meta.json")
            if os.path.isfile(candidate):
                meta_path = candidate
                master_cfg_path = os.path.join(work, f"{reference}_render_cfg.json")
                break
        if meta_path is None:
            raise ValueError(f"crop_align reference '{reference}' not found "
                             "(give an export name with a previous render, "
                             "or a *_meta.json path)")
    try:
        with open(meta_path, encoding="utf-8") as f:
            box = json.load(f).get("crop")
        if not (isinstance(box, list) and len(box) == 4):
            raise ValueError("it has no 4-value crop box")
        box = [int(v) for v in box]
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise ValueError(f"crop_align reference {meta_path} is unusable: {exc}") from exc
    master_res = None
    if master_cfg_path != meta_path and os.path.isfile(master_cfg_path):
        try:
            with open(master_cfg_path, encoding="utf-8") as f:
                master_res = json.load(f).get("resolution")
        except (OSError, ValueError, AttributeError):
            master_res = None
    if isinstance(master_res, (int, float)) and master_res > 0 and master_res != resolution:
        scale = resolution / master_res
        box = [int(round(v * scale)) for v in box]
    return box


# CLI flag name -> RENDER_DEFAULTS key (only flags the user set are applied)
_FLAG_TO_KEY = {
    "profile": "profile", "mode": "mode",
    "frames": "frames", "total_degrees": "total_degrees",
    "deg_per_frame": "deg_per_frame", "start_angle": "start_angle",
    "frame_start": "frame_start", "resolution": "resolution",
    "samples": "samples", "engine": "engine", "view_transform": "view_transform",
    "origin": "coord_origin", "hdri": "world_hdri",
    "world_strength": "world_strength", "sun_energy": "sun_energy",
    "ambient_strength": "ambient_strength",
    "specular_strength": "specular_strength",
    "emission": "emission_strength", "elevation": "cam_elevation",
    "azimuth": "cam_azimuth", "cam_tilt": "cam_tilt", "cam_pan": "cam_pan",
    "cam_fov": "cam_fov", "cam_distance": "cam_distance",
    "camera_model": "camera_model",
    "sun_tilt": "sun_tilt", "sun_pan": "sun_pan", "light_model": "light_model",
    "light_quality": "light_quality", "margin": "cam_margin",
    "anim_frame_start": "anim_frame_start", "anim_frame_end": "anim_frame_end",
    "sun_color": "sun_color", "world_color": "world_color",
    "ambient_color": "ambient_color",
    "quality": "quality",
    "hide_objects": "hide_objects",
    "crop_align": "crop_align",
    "effect_time": "effect_time", "effect_fps": "effect_fps", "effect_style": "effect_style",
    "cam_zoom": "cam_zoom", "camera_framing": "camera_framing",
    **{key:key for key in config.APPEARANCE_KEYS},
}


def add_appearance_args(ap):
    for key in config.APPEARANCE_KEYS:
        ap.add_argument('--' + key.replace('_','-'),
                        type=str if key.endswith('color') else float,
                        help='override the active appearance preset ' + key.replace('_',' '))


def add_render_args(ap):
    """Attach the render flags to a parser (shared by `render` and the CLI)."""
    add_appearance_args(ap)
    ap.add_argument("--profile", choices=sorted(config.RENDER_PROFILES),
                    help="visual profile (default: darkorbit)")
    ap.add_argument('--effect-style', choices=('softened', 'source'), help='particle styling (default softened)')
    ap.add_argument('--effect-preset', choices=config.EFFECT_PRESET_CHOICES,
                    default='auto', help='appearance and particles; auto follows --design')
    ap.add_argument('--effect-time', type=float, help='PET effect start time in seconds (default 2)')
    ap.add_argument('--effect-fps', type=float, help='PET effect sampling rate (default 30)')
    ap.add_argument('--cam-zoom', type=float, help='Observer3D zoom, 1 through 3')
    ap.add_argument('--camera-framing', choices=['sprite', 'native'],
                    help='sprite: enlarge a crop at game distance; native: full game FOV')
    ap.add_argument("--mode", choices=["auto", "ship", "item"],
                    help="ship: track points + Coords.json; item: plain render, "
                         "no points; auto: ship if points exist (default)")
    g = ap.add_argument_group("turntable")
    g.add_argument("--frames", type=int, help="frame count (e.g. 32, 72)")
    g.add_argument("--total-degrees", type=float, dest="total_degrees",
                   help="total sweep, default 360")
    g.add_argument("--deg-per-frame", type=float, dest="deg_per_frame",
                   help="explicit per-frame step (overrides total/frames)")
    g.add_argument("--start-angle", type=float, dest="start_angle")
    g.add_argument("--frame-start", type=int, dest="frame_start",
                   help="first frame number in filenames (default 1)")
    g.add_argument("--clip", help="play/export a single animation clip (default: all)")
    g.add_argument("--no-rotation", action="store_true", help="disable turntable Z rotation")
    g.add_argument("--anim-frame-start", type=int, dest="anim_frame_start",
                   help="start frame of the animation clip (default 1)")
    g.add_argument("--anim-frame-end", type=int, dest="anim_frame_end",
                   help="end frame of the animation clip")

    g = ap.add_argument_group("output / quality")
    g.add_argument("--resolution", type=int)
    g.add_argument("--samples", type=int)
    g.add_argument("--engine")
    g.add_argument("--view-transform", dest="view_transform",
                   help="Standard / AgX / Filmic")
    g.add_argument("--no-crop", action="store_true", help="disable stable crop")
    g.add_argument("--no-transparent", action="store_true",
                   help="render on opaque background")
    g.add_argument("--origin", choices=["TOP_LEFT", "BOTTOM_LEFT"])
    g.add_argument("--quality", choices=["extra_low", "low", "medium", "high", "extra_high", "custom"])
    g.add_argument("--hide", "--hide-objects", dest="hide_objects",
                   help="comma-separated list of object names to hide/exclude")
    g.add_argument("--crop-align", dest="crop_align",
                   help="align stable crop coordinates with a reference metadata name or file path")

    g = ap.add_argument_group("camera / lighting")
    g.add_argument("--hdri", help="bundled world HDRI, e.g. studio.exr / city.exr")
    g.add_argument("--use-hdri", action="store_true",
                   help="enable Blender world HDRI lighting")
    g.add_argument("--no-hdri", action="store_true",
                   help="disable Blender world HDRI lighting")
    g.add_argument("--world-strength", type=float, dest="world_strength")
    g.add_argument("--ambient-strength", type=float, dest="ambient_strength",
                   help="material ambient-fill strength (separate from world background)")
    g.add_argument("--sun-energy", type=float, dest="sun_energy")
    g.add_argument("--specular-strength", type=float, dest="specular_strength",
                   help="DarkOrbit LightSettings specular multiplier")
    g.add_argument("--emission", type=float, help="glow emission strength")
    g.add_argument("--camera-model", choices=["darkorbit", "orbit"],
                   dest="camera_model")
    g.add_argument("--elevation", type=float)
    g.add_argument("--azimuth", type=float)
    g.add_argument("--cam-tilt", type=float, dest="cam_tilt",
                   help="DarkOrbit Observer3D tilt")
    g.add_argument("--cam-pan", type=float, dest="cam_pan",
                   help="DarkOrbit Observer3D pan")
    g.add_argument("--fov", "--cam-fov", type=float, dest="cam_fov",
                   help="perspective camera field of view")
    g.add_argument("--cam-distance", type=float, dest="cam_distance",
                   help="fixed camera distance; omitted means fit object")
    g.add_argument("--persp", action="store_true", help="force perspective camera")
    g.add_argument("--ortho", action="store_true", help="force orthographic camera")
    g.add_argument("--margin", type=float, help="frame padding factor (>1 zooms out)")
    g.add_argument("--light-model", choices=["darkorbit", "blender"],
                   dest="light_model")
    g.add_argument("--sun-tilt", type=float, dest="sun_tilt",
                   help="DarkOrbit sun directionTilt")
    g.add_argument("--sun-pan", type=float, dest="sun_pan",
                   help="DarkOrbit sun directionPan")
    g.add_argument("--light-quality", choices=["low", "medium", "high"],
                   dest="light_quality")
    g.add_argument("--hero-light", action="store_true",
                   help="enable DarkOrbit hero-position point light")
    g.add_argument("--no-hero-light", action="store_true",
                   help="disable DarkOrbit hero-position point light")
    g.add_argument("--sun-color", dest="sun_color", help="sun light color (hex)")
    g.add_argument("--world-color", dest="world_color", help="world background light color (hex)")
    g.add_argument("--ambient-color", dest="ambient_color",
                   help="material ambient-fill color (hex)")


def overrides_from_args(args) -> dict:
    """Build a RENDER_DEFAULTS override dict from parsed args."""
    ov: dict = {}
    for flag, key in _FLAG_TO_KEY.items():
        val = getattr(args, flag, None)
        if val is not None:
            ov[key] = val
    if getattr(args, "hdri", None):
        ov["use_hdri"] = True
    if getattr(args, "use_hdri", False):
        ov["use_hdri"] = True
    if getattr(args, "no_hdri", False):
        ov["use_hdri"] = False
    if getattr(args, "persp", False):
        ov["cam_ortho"] = False
    if getattr(args, "ortho", False):
        ov["cam_ortho"] = True
    if getattr(args, "hero_light", False):
        ov["hero_light"] = True
    if getattr(args, "no_hero_light", False):
        ov["hero_light"] = False
    if getattr(args, "no_crop", False):
        ov["stable_crop"] = False
    if getattr(args, "no_transparent", False):
        ov["film_transparent"] = False
    if getattr(args, "no_rotation", False):
        ov["rotation"] = False
    if getattr(args, "hide_objects", None) and isinstance(ov.get("hide_objects"), str):
        ov["hide_objects"] = [h.strip() for h in ov["hide_objects"].split(",") if h.strip()]
    return ov


def main():
    from do3d.cli import main as cli_main
    cli_main(["render", *sys.argv[1:]])


if __name__ == "__main__":
    main()
