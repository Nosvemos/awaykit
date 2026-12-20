"""Fixtures shared by the server tests: a folder of files and a server over it."""
import json
import threading
from pathlib import Path

import pytest
from PIL import Image

from awd2gltf import blender
from awd2gltf.blender import Cancelled
from awd2gltf.server import App, make_server
from tests.builders import atf_raw_file, dxt1_block, quad_file


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "assets"
    (root / "models").mkdir(parents=True)
    (root / "models" / "quad.awd").write_bytes(quad_file(animated=True))
    Image.new("RGB", (4, 4), (200, 40, 40)).save(root / "models" / "quad_diffuse.png")
    (root / "models" / "broken.awd").write_bytes(b"AWD\x02\x01\x00\x00\x01\x10\x00\x00\x00not zlib")
    (root / "textures").mkdir()
    (root / "textures" / "panel.atf").write_bytes(
        atf_raw_file(3, 4, 4, dxt1_block(0xF800, 0x001F, [0] * 16)))
    (root / "notes.txt").write_text("not listed")
    (tmp_path / "secret.txt").write_text("outside the root")
    return root


@pytest.fixture
def server(workspace):
    app = App(workspace)
    httpd = make_server(app, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


class FakeBlender:
    """Stands in for Blender: writes the frames a render job asks for.

    ``hold`` makes a render wait until it is cancelled or ``release`` is set.
    """

    def __init__(self, path: Path):
        self.path = path
        self.started: list[list[str]] = []
        self.hold = False
        self.release = threading.Event()

    def find(self, explicit=None):
        return self.path

    def run_script(self, script, args, *, blender=None, progress=None, cancel=None):
        job = json.loads(Path(args[0]).read_text(encoding="utf-8"))
        if self.hold:
            while not self.release.wait(0.02):
                if cancel is not None and cancel.is_set():
                    raise Cancelled("cancelled")
        folder = Path(job["frames_dir"])
        names = []
        for index in range(1, job["frames"] + 1):
            name = job["pattern"].format(name=job["name"], index=index)
            image = Image.new("RGBA", (job["resolution"],) * 2, (0, 0, 0, 0))
            image.paste((255, 200, 0, 255), (8, 8, 24, 20))
            image.save(folder / name)
            names.append(name)
            if progress:
                progress(f"[awd2gltf] frame {index}/{job['frames']}")
        if progress:
            progress("[awd2gltf] view transform 'Filmic' unavailable")
        (folder / job["raw"]).write_text(json.dumps(
            {"frames": names, "points": {}, "resolution": job["resolution"]}), encoding="utf-8")


@pytest.fixture
def fake_blender(tmp_path, monkeypatch):
    """Make the package believe Blender is installed, without starting it."""
    exe = tmp_path / "blender-fake"
    exe.write_text("not a program")
    fake = FakeBlender(exe)
    monkeypatch.setattr(blender, "find_blender", fake.find)
    monkeypatch.setattr(blender, "blender_version", lambda executable: "4.2.0")
    monkeypatch.setattr(blender, "run_script", fake.run_script)
    monkeypatch.setattr(blender, "start_detached", fake.started.append)
    return fake
