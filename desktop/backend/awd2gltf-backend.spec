# PyInstaller recipe for the program the desktop application runs: awd2gltf
# with its own Python, as a folder (dist/awd2gltf-backend/). Run it through
# build.py, which also checks the result.
import json
import subprocess
import sys
from pathlib import Path

SOURCE = Path(SPECPATH).resolve().parents[1] / "src"
PACKAGE = SOURCE / "awd2gltf"


def data(folder: str, *patterns: str) -> list[tuple[str, str]]:
    """Files the package reads from disk at run time, kept at the same place."""
    found = []
    for pattern in patterns:
        for file in sorted((PACKAGE / folder).glob(pattern)):
            if file.is_file() and "__pycache__" not in file.parts:
                found.append((str(file), str(Path("awd2gltf") / file.relative_to(PACKAGE).parent)))
    return found


# awd2gltf asks imagecodecs for JPEG XR only. Its other codecs are tens of
# megabytes of libraries this program never loads, so keep just the modules
# that reading a JPEG XR image brings in. They are compiled, which hides their
# imports from PyInstaller: ask a Python what it loaded, and where the package is.
LOADED, CODEC_FOLDER = json.loads(subprocess.check_output([
    sys.executable, "-c",
    "import json, sys, imagecodecs; imagecodecs.jpegxr_decode; "
    "print(json.dumps([sorted(sys.modules), imagecodecs.__path__[0]]))",
]))
# Leaving the others out before the analysis also leaves out the libraries
# they alone need, which on Linux and macOS are separate files.
COMPILED = {file.name.split(".")[0] for file in Path(CODEC_FOLDER).iterdir()
            if file.name.startswith("_") and file.suffix in (".pyd", ".so")}
UNUSED = sorted(f"imagecodecs.{name}" for name in COMPILED if f"imagecodecs.{name}" not in LOADED)
# Pillow's AVIF reader is its largest part and nothing here reads AVIF.
UNUSED.append("PIL._avif")


analysis = Analysis(
    [str(Path(SPECPATH) / "main.py")],
    pathex=[str(SOURCE)],
    datas=[
        *data("web", "**/*"),                      # the page
        *data("blender", "*.py", "importer/*"),    # scripts that Blender runs itself
    ],
    # typing.io and typing.re are names in sys.modules, not modules to be found
    hiddenimports=[name for name in LOADED if not name.startswith(("_", "cython_runtime", "typing."))],
    excludes=["tkinter", "pytest", "IPython", "matplotlib", "scipy", "pandas", "PyQt5", "PyQt6", "PySide6", "numpy.f2py",
              *UNUSED],
    noarchive=False,
)

pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    exclude_binaries=True,
    name="awd2gltf-backend",
    console=True,   # it talks over its standard streams; the application hides the window
    upx=False,
)
COLLECT(exe, analysis.binaries, analysis.datas, name="awd2gltf-backend", upx=False)
