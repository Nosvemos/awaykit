"""What the packed backend runs: the awd2gltf command line, unchanged.

The desktop application starts it as ``awd2gltf-backend ui --embedded``, and
the Blender add-on it installs calls it to convert files.
"""
import sys

from awd2gltf.cli import main

if __name__ == "__main__":
    sys.exit(main())
