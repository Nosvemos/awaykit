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
# imports from PyInstaller: ask a Python what it loaded.
LOADED = json.loads(subprocess.check_output([
    sys.executable, "-c",
    "import json, sys, imagecodecs; imagecodecs.jpegxr_decode; print(json.dumps(sorted(sys.modules)))",
]))
CODECS = {name.split(".")[1] for name in LOADED if name.startswith("imagecodecs._")}
# Pillow's AVIF reader is its largest part and nothing here reads AVIF.
UNUSED = {"PIL._avif"}


def wanted(entry) -> bool:
    name = entry[0].replace("\\", "/").replace("/", ".")
    if name.split(".cp")[0].removesuffix(".pyd") in UNUSED:
        return False
    if not name.startswith("imagecodecs._"):
        return True
    return name.split(".")[1] in CODECS


analysis = Analysis(
    [str(Path(SPECPATH) / "main.py")],
    pathex=[str(SOURCE)],
    datas=[
        *data("web", "**/*"),                      # the page
        *data("blender", "*.py", "importer/*"),    # scripts that Blender runs itself
    ],
    hiddenimports=[name for name in LOADED if not name.startswith(("_", "cython_runtime"))],
    excludes=["tkinter", "pytest", "IPython", "matplotlib", "scipy", "pandas", "PyQt5", "PyQt6", "PySide6", "numpy.f2py"],
    noarchive=False,
)
analysis.binaries = [entry for entry in analysis.binaries if wanted(entry)]
analysis.pure = [entry for entry in analysis.pure if wanted(entry)]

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
