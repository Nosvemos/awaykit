# Working with Blender

awd2gltf and [Blender](https://www.blender.org/) work together in three ways:

- an **add-on** that lets Blender open `.awd` files itself;
- a command, and a button in the web interface, that **opens a model in a
  Blender window**;
- **sprite rendering**, where Blender draws turntable frames of a model. That
  one has its own page: [rendering.md](rendering.md).

All three need Blender 4.2 or newer. It is found on `PATH`, in the usual
install locations (Steam included), through the `BLENDER` environment
variable or with `--blender`. `awd2gltf doctor` shows which Blender was found
and whether the add-on is installed in it.

## The import add-on

```bash
awd2gltf addon install
```

installs the add-on into Blender and turns it on. Blender must not be needed
for anything else while this runs; start it again afterwards. It then has

- **File › Import › Away3D (.awd)**, which shows the file browser every time
  and opens one file or several at once;
- drag and drop: `.awd` files dropped on the 3D view or the outliner are
  imported at once, without the file browser. So is a file a script names:
  `bpy.ops.import_scene.awd(filepath="ship.awd")`.

A model arrives as Blender would get a glTF file: meshes with their
materials, textures packed into the scene, a skeleton as an armature, every
animation clip as an action (UV animations too), lights, cameras and markers
as empties. Three things are set up after the import, because a glTF file
cannot say them:

- **Light strengths.** Away3D's strengths have no unit, and Blender would
  read them as a few lux or candela: nearly black. A sun gets the strength
  that lights a surface as Away3D did, and a point light the power that does
  so at the middle of the model, or at the light's own radius when that is
  nearer. A point light fades with distance in Blender and hardly does in
  Away3D, so one distance has to be chosen; adjust the power if the scene
  needs another.
- **The camera.** The camera the file marks as active becomes the scene's
  camera if the scene has none (`awd2gltf open` always uses it).
- **The sky box.** Blender's world takes one picture of the whole sky, not
  the six faces of a cube, so the faces are laid out as such a picture (up to
  4096 pixels across, packed into the `.blend` file) and a new world shows
  it. The world the scene had stays in the file. Untick **Sky box as the
  world** in the import dialog to leave the scene's world alone.

The import dialog has the options that matter most:

| Option               | Meaning                                                    |
|----------------------|------------------------------------------------------------|
| Scale                | Multiplies the size. AWD has no unit; Blender means metres |
| Find textures        | Look for `<name>_<channel>` images next to the model       |
| Texture folder       | Another folder to search for textures                      |
| Animations           | Import the animation clips                                 |
| Recompute normals    | Replace the file's normals with smooth ones                |
| Sky box as the world | Make the file's sky box the world of the scene             |
| Markers              | Name prefixes of the objects that become empties           |
| Leave out            | Name patterns of the objects that are not imported         |

### How it works

The add-on does not read AWD files itself. It runs the awd2gltf command, which
converts the file to a temporary GLB, and hands that to Blender's own glTF
importer. So the add-on reads exactly what `awd2gltf convert` writes, and a
newer awd2gltf makes the add-on better without reinstalling it.

`awd2gltf addon install` writes down the command of the installation it was
run from, and the add-on uses that. If awd2gltf moves (another Python
environment, a new folder), run `awd2gltf addon install` again, or type the
command in **Edit › Preferences › Add-ons › AWD (Away3D) import**.

### Installing by hand

```bash
awd2gltf addon zip -o ~/Downloads
```

writes `awd2gltf_importer-<version>.zip`. In Blender, open
**Edit › Preferences › Get Extensions**, choose **Install from Disk** from the
menu in the corner and pick the file. Use this for a Blender that
`addon install` cannot reach, such as one on another machine; awd2gltf must be
installed there too, and the add-on's preference must name its command when it
is not on `PATH`.

To remove the add-on, uninstall it in Blender's preferences.

## Opening a model in Blender

```bash
awd2gltf open ship.awd
awd2gltf open models/ -r --scale 0.01
```

converts the models and starts Blender with them in a new scene. Nothing is
written next to the files: Blender reads a temporary copy, which it removes
once the models are in. `open` takes the texture, scene and model options of
[`convert`](cli.md#convert), and `.glb` and `.gltf` files as they are.

In the [web interface](web-ui.md) the same thing is **File › Open in Blender**
and a button on the **Render** tab. The model opens as the page shows it: with
the export options, the hidden objects left out and the textures chosen there.

## From Python

```python
from awd2gltf import ConvertOptions
from awd2gltf.blender import open_models, extension

open_models(["ship.awd"], ConvertOptions(scale=0.01))   # starts Blender, returns its path
extension.build("awd2gltf_importer.zip")                # the add-on as a file
extension.install()                                     # into the Blender that is found
```

`open_models` takes the paths as text or as `Path` objects. When a model
cannot be converted or Blender cannot be started it raises, and the temporary
folder it made is removed.
