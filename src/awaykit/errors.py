"""Exceptions raised by awaykit.

Every error a user can cause (a bad path, an unreadable file, an invalid
option) derives from :class:`AwaykitError`; the command line prints those as
one line without a traceback.
"""
from __future__ import annotations


class AwaykitError(Exception):
    """Base class for errors caused by input or options, not by a bug."""


class AwdError(AwaykitError, ValueError):
    """An AWD file is missing, truncated, corrupt or not an AWD file at all."""


class AtfError(AwaykitError, ValueError):
    """An ATF texture cannot be decoded."""


class AwpError(AwaykitError, ValueError):
    """An AWP particle effect cannot be read."""


class OptionError(AwaykitError, ValueError):
    """An option has an invalid value."""


class BlenderError(AwaykitError, RuntimeError):
    """Blender is missing or a Blender run failed."""
