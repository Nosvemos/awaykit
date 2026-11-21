"""Exception types shared across the toolkit."""
from __future__ import annotations


class UserError(ValueError):
    """Bad user input: an unknown/missing asset, an invalid option or file.

    The CLI prints these as ``error: <message>`` without a traceback. It
    subclasses ``ValueError`` so existing ``except ValueError`` handlers (the
    web API maps those to HTTP 400) keep working.
    """
