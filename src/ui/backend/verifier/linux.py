"""Verifier adapter for Linux desktop apps."""

from __future__ import annotations

from .common import PollingVerifier


class LinuxVerifier(PollingVerifier):
    """Verifier adapter for Linux desktop apps; the platform work is done by its locator."""
