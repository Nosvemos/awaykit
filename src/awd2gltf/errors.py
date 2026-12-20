"""Exceptions raised by awd2gltf.

Every error a user can cause (a bad path, an unreadable file, an invalid
option) derives from :class:`Awd2GltfError`; the command line prints those as
one line without a traceback.
"""
from __future__ import annotations


class Awd2GltfError(Exception):
    """Base class for errors caused by input or options, not by a bug."""


class AwdError(Awd2GltfError, ValueError):
    """An AWD file is missing, truncated, corrupt or not an AWD file at all."""


class AtfError(Awd2GltfError, ValueError):
    """An ATF texture cannot be decoded."""


class AwpError(Awd2GltfError, ValueError):
    """An AWP particle effect cannot be read."""


class OptionError(Awd2GltfError, ValueError):
    """An option has an invalid value."""


class BlenderError(Awd2GltfError, RuntimeError):
    """Blender is missing or a Blender run failed."""
