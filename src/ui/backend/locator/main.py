"""Locator protocol and lazy adapter factory."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from ..types import Candidate, Fingerprint, Query, Snapshot


@runtime_checkable
class Locator(Protocol):
    """Port for observing the live UI, finding elements, and healing stale references."""

    def snapshot(self, scope: str = "active_window") -> Snapshot: ...

    def find(self, query: Query, k: int = 5) -> list[Candidate]: ...

    def heal(self, fp: Fingerprint, query: Query) -> list[Candidate]: ...

    def resolve(self, element_id: str) -> Any | None:
        """Native handle for an id from the latest snapshot, else None. Executor only."""
        ...


def create(target: str, **kw: Any) -> Locator:
    """Lazily import and construct the Locator adapter for the given target."""
    if target == "linux":
        from .linux import LinuxLocator

        return LinuxLocator(**kw)
    if target == "browser":
        from .browser import BrowserLocator

        return BrowserLocator(**kw)
    raise ValueError(f"Unsupported target: {target!r}")
