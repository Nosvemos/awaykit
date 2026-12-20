"""Blender add-on: import Away3D AWD models.

The add-on does not read AWD files itself. It asks the awd2gltf command to
convert the file to a temporary GLB and hands that to Blender's own glTF
importer, so nothing has to be installed into Blender's Python.

``awd2gltf addon install`` records the command of the installation it was run
from in ``command.json`` next to this file. The add-on's preferences can name
another one.
"""
import json
import os
import shlex
import shutil
import subprocess
import tempfile

import bpy
from bpy.props import BoolProperty, CollectionProperty, FloatProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

from .finish import finish

RECORDED = os.path.join(os.path.dirname(__file__), "command.json")


def recorded():
    """What was written down when the add-on was installed: ``(command, folder)``.

    ``folder`` is where that installation's Python finds the awd2gltf package.
    """
    try:
        with open(RECORDED, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return [], ""
    command = data.get("command")
    folder = data.get("pythonpath")
    if not isinstance(command, list) or not all(isinstance(part, str) for part in command):
        return [], ""
    return command, folder if isinstance(folder, str) else ""


def awd2gltf_command(context):
    """How to run awd2gltf: ``(command, folder)``.

    The preference comes first, then the recorded command, then PATH.
    """
    addon = context.preferences.addons.get(__package__)
    typed = addon.preferences.command.strip() if addon else ""
    if typed:
        return shlex.split(typed, posix=os.name != "nt"), ""
    command, folder = recorded()
    if command and (os.path.isfile(command[0]) or shutil.which(command[0])):
        return command, folder
    found = shutil.which("awd2gltf")
    return ([found] if found else []), ""


def run_awd2gltf(command, folder, args):
    """Run awd2gltf and return ``(ok, message)``."""
    env = {key: value for key, value in os.environ.items()
           if key not in ("PYTHONHOME", "PYTHONPATH")}   # Blender's Python is not ours
    if folder:
        env["PYTHONPATH"] = folder
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run([*command, *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=env,
                              creationflags=flags, timeout=600, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"cannot run {command[0]}: {exc}"
    lines = [line for line in (done.stderr or done.stdout).splitlines() if line.strip()]
    return done.returncode == 0, lines[-1] if lines else ""


def names(text):
    return [part.strip() for part in text.split(",") if part.strip()]


class Awd2GltfPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    command: StringProperty(
        name="awd2gltf command",
        description="How to run awd2gltf, for example the path of its program. "
                    "Leave empty to use the one that installed this add-on",
    )

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "command")
        found = awd2gltf_command(context)[0]
        if found:
            layout.label(text="Using: " + " ".join(found), icon="CHECKMARK")
        else:
            layout.label(text="awd2gltf was not found. Install it with: pip install awd2gltf",
                         icon="ERROR")


class IMPORT_SCENE_OT_awd(bpy.types.Operator, ImportHelper):
    """Import an Away3D AWD model, with its textures and animations"""
    bl_idname = "import_scene.awd"
    bl_label = "Import AWD"
    bl_options = {"REGISTER", "UNDO", "PRESET"}

    filename_ext = ".awd"
    filter_glob: StringProperty(default="*.awd", options={"HIDDEN"})
    files: CollectionProperty(type=bpy.types.OperatorFileListElement,
                              options={"HIDDEN", "SKIP_SAVE"})
    directory: StringProperty(subtype="DIR_PATH", options={"HIDDEN", "SKIP_SAVE"})

    scale: FloatProperty(
        name="Scale", default=1.0, min=0.0001, soft_max=100.0,
        description="Multiplies the size of the model. AWD has no unit; Blender means metres")
    find_textures: BoolProperty(
        name="Find textures by file name", default=True,
        description="Look for <name>_<channel> images next to the model")
    textures_dir: StringProperty(
        name="Texture folder", subtype="DIR_PATH",
        description="Another folder to search for the model's textures")
    animations: BoolProperty(
        name="Animations", default=True, description="Import the animation clips")
    recompute_normals: BoolProperty(
        name="Recompute normals", default=False,
        description="Replace the file's normals with smooth ones")
    sky: BoolProperty(
        name="Sky box as the world", default=True,
        description="Make the file's sky box, if it has one, the world of the scene")
    markers: StringProperty(
        name="Markers",
        description="Objects whose name starts with one of these become empties. "
                    "Separate names with commas")
    exclude: StringProperty(
        name="Leave out",
        description="Objects whose name matches one of these patterns are not imported. "
                    "* stands for any text; separate patterns with commas")

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "scale")
        layout.prop(self, "animations")
        layout.prop(self, "recompute_normals")
        layout.prop(self, "sky")
        column = layout.column(heading="Textures")
        column.prop(self, "find_textures", text="Find by file name")
        column.prop(self, "textures_dir", text="Folder")
        column = layout.column()
        column.prop(self, "markers")
        column.prop(self, "exclude")

    def invoke(self, context, event):
        # A file dropped on the window, or named by a script, is imported at
        # once; File > Import has to show the file browser every time. Whether
        # the path is filled in does not tell the two apart: Blender keeps the
        # path of the last import and fills it in again. What it fills in that
        # way does not count as set, and that is what Blender's own importers
        # go by.
        if self.dropped() or self.named():
            return self.execute(context)
        return super().invoke(context, event)

    def dropped(self):
        """The AWD files that came with their folder: dropped ones, or the browser's choice."""
        if not self.directory:
            return []
        picked = [os.path.join(self.directory, item.name) for item in self.files if item.name]
        return [path for path in picked if path.lower().endswith(".awd")]

    def named(self):
        """Whether this was started with the path of a file that is there."""
        return bool(self.properties.is_property_set("filepath") and self.filepath
                    and os.path.isfile(self.filepath))

    def sources(self):
        picked = self.dropped()
        if not picked and self.filepath and os.path.isfile(self.filepath) \
                and self.filepath.lower().endswith(".awd"):
            picked = [self.filepath]
        return picked

    def arguments(self):
        args = ["--scale", repr(self.scale)]
        if not self.find_textures:
            args.append("--no-texture-search")
        if self.textures_dir:
            args += ["--textures-dir", bpy.path.abspath(self.textures_dir)]
        if not self.animations:
            args.append("--no-animations")
        if self.recompute_normals:
            args.append("--recompute-normals")
        for name in names(self.markers):
            args += ["--markers", name]
        for pattern in names(self.exclude):
            args += ["--exclude", pattern]
        return args

    def execute(self, context):
        sources = self.sources()
        if not sources:
            self.report({"ERROR"}, "Choose an .awd file")
            return {"CANCELLED"}
        command, folder = awd2gltf_command(context)
        if not command:
            self.report({"ERROR"}, "awd2gltf was not found. Install it with "
                                   "'pip install awd2gltf', or name it in the add-on's preferences")
            return {"CANCELLED"}
        work = tempfile.mkdtemp(prefix="awd2gltf-")
        imported = 0
        try:
            for source in sources:
                stem = os.path.splitext(os.path.basename(source))[0]
                target = os.path.join(work, stem + ".glb")
                ok, message = run_awd2gltf(
                    command, folder, ["convert", source, "-o", target, "-f", "glb", "-q",
                              *self.arguments()])
                if not ok or not os.path.isfile(target):
                    self.report({"ERROR"}, f"{os.path.basename(source)}: "
                                           f"{message or 'awd2gltf could not convert it'}")
                    continue
                before = set(bpy.data.objects)
                bpy.ops.import_scene.gltf(filepath=target)
                finish(context.scene, [ob for ob in bpy.data.objects if ob not in before],
                       sky=target if self.sky else None)
                imported += 1
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if not imported:
            return {"CANCELLED"}
        self.report({"INFO"}, f"Imported {imported} AWD file{'s' if imported != 1 else ''}")
        return {"FINISHED"}


class IO_FH_awd(bpy.types.FileHandler):
    bl_idname = "IO_FH_awd"
    bl_label = "Away3D AWD"
    bl_import_operator = "import_scene.awd"
    bl_file_extensions = ".awd"

    @classmethod
    def poll_drop(cls, context):
        return context.area is not None and context.area.type in {"VIEW_3D", "OUTLINER"}


def menu_import(self, context):
    self.layout.operator(IMPORT_SCENE_OT_awd.bl_idname, text="Away3D (.awd)")


CLASSES = (Awd2GltfPreferences, IMPORT_SCENE_OT_awd, IO_FH_awd)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(menu_import)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu_import)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
