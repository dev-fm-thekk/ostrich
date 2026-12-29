"""Verifier adapter for web pages."""

from __future__ import annotations

from .common import PollingVerifier


class BrowserVerifier(PollingVerifier):
    """Verifier adapter for web pages; the platform work is done by its locator."""
