"""Runs inside Blender: import converted models into a fresh window.

Started by ``awd2gltf.blender.open_in_blender`` as
``blender --python open_model.py -- job.json``. The job names the GLB files
and the temporary folder that holds them, which is removed once they are in.
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile

import bpy


def read_job():
    path = sys.argv[sys.argv.index("--") + 1]
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def load_finish():
    """The add-on's own finishing step, which lives beside its other code."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "importer", "finish.py")
    spec = importlib.util.spec_from_file_location("awd2gltf_finish", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.finish


def clear_startup_cube():
    """Blender's default cube would sit inside the model."""
    cube = bpy.data.objects.get("Cube")
    if cube is not None and cube.type == "MESH" and len(cube.data.vertices) == 8:
        bpy.data.objects.remove(cube, do_unlink=True)


def frame_views():
    """Fit every 3D view to the model. Runs once the window is drawn."""
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type != "VIEW_3D":
                continue
            region = next((r for r in area.regions if r.type == "WINDOW"), None)
            if region is None:
                continue
            with bpy.context.temp_override(window=window, area=area, region=region):
                bpy.ops.view3d.view_all()
    return None   # do not run again


def remove_work_folder(folder):
    """Remove the temporary folder, and nothing that is not one of ours."""
    folder = os.path.realpath(folder)
    inside_temp = os.path.dirname(folder) == os.path.realpath(tempfile.gettempdir())
    if inside_temp and os.path.basename(folder).startswith("awd2gltf-"):
        shutil.rmtree(folder, ignore_errors=True)


def main():
    job = read_job()
    try:
        clear_startup_cube()
        finish = load_finish()
        for path in job["files"]:
            before = set(bpy.data.objects)
            bpy.ops.import_scene.gltf(filepath=path)
            finish(bpy.context.scene, [ob for ob in bpy.data.objects if ob not in before],
                   take_camera=True, sky=path)
    finally:
        if job.get("work"):
            remove_work_folder(job["work"])
    if not bpy.app.background:
        bpy.app.timers.register(frame_views, first_interval=0.5)
    camera = bpy.context.scene.camera
    print(f"[awd2gltf] opened {len(job['files'])} model(s)"
          + (f", camera {camera.name!r}" if camera else ""), flush=True)


main()
