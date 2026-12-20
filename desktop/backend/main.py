"""What the packed backend runs: the awaykit command line, unchanged.

The desktop application starts it as ``awaykit-backend ui --embedded``, and
the Blender add-on it installs calls it to convert files.
"""
import sys

from awaykit.cli import main

if __name__ == "__main__":
    sys.exit(main())
