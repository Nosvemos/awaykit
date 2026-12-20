"""Pack awd2gltf and its Python into ``backend/dist/awd2gltf-backend/``.

    python backend/build.py

The desktop application ships that folder and runs the program in it, so the
people who install the application need no Python. This needs PyInstaller and
awd2gltf's own dependencies in the Python that runs it:

    pip install pyinstaller numpy Pillow imagecodecs
"""
from __future__ import annotations

import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
PROGRAM = HERE / "dist" / "awd2gltf-backend" / ("awd2gltf-backend.exe" if sys.platform == "win32" else "awd2gltf-backend")


def check() -> None:
    """Try the packed program: it must serve the page, stop when told and read JPEG XR."""
    process = subprocess.Popen(
        [str(PROGRAM), "ui", "--embedded", "--port", "0"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        said = json.loads(process.stdout.readline())
        with urlopen(said["url"], timeout=20) as answer:
            page = answer.read().decode("utf-8")
        if "<title>" not in page:
            raise SystemExit("the packed program does not serve the page")
    finally:
        process.stdin.close()
        process.wait(timeout=20)
    with tempfile.TemporaryDirectory() as folder:
        # A texture in the one format that needs a codec from outside Python.
        import imagecodecs
        import numpy
        block = imagecodecs.jpegxr_encode(numpy.full((8, 8, 3), 200, numpy.uint8))
        texture = Path(folder, "check.atf")
        texture.write_bytes(b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 1, 0, 0, 0, 3, 3, 1]) + struct.pack(">I", len(block)) + block)
        subprocess.run([str(PROGRAM), "textures", str(texture), "-o", folder], check=True, stdout=subprocess.DEVNULL)
        if not Path(folder, "check.png").is_file():
            raise SystemExit("the packed program does not decode JPEG XR textures")
    doctor = subprocess.run([str(PROGRAM), "doctor"], capture_output=True, text=True, check=False)
    print(doctor.stdout.strip())
    if doctor.returncode not in (0, 1):   # 1: something optional (Blender) is missing
        raise SystemExit(doctor.stderr)


def main() -> None:
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--distpath", str(HERE / "dist"), "--workpath", str(HERE / "build"),
         str(HERE / "awd2gltf-backend.spec")],
        check=True,
    )
    check()
    size = sum(file.stat().st_size for file in PROGRAM.parent.rglob("*") if file.is_file())
    print(f"{PROGRAM.parent}  ({size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
