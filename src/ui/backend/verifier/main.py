"""Verifier protocol and lazy adapter factory."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from ..types import Expectation, VerifyResult


@runtime_checkable
class Verifier(Protocol):
    """Port for verifying post-action UI state against an Expectation."""

    def verify(self, expectation: Expectation) -> VerifyResult: ...


def create(target: str, **kw: Any) -> Verifier:
    """Lazily import and construct the Verifier adapter for the given target."""
    if target == "linux":
        from .linux import LinuxVerifier

        return LinuxVerifier(**kw)
    if target == "browser":
        from .browser import BrowserVerifier

        return BrowserVerifier(**kw)
    raise ValueError(f"Unsupported target: {target!r}")
