"""Browser Playwright locator adapter (implementation in OST-102/103/104)."""

from __future__ import annotations

from typing import Any

from ..types import Candidate, Fingerprint, Query, Snapshot


class BrowserLocator:
    """Locator adapter targeting web pages via Playwright."""

    def __init__(self, **kw: Any) -> None:
        self._options = kw

    def snapshot(self, scope: str = "active_window") -> Snapshot:
        raise NotImplementedError("BrowserLocator.snapshot is not implemented yet")

    def find(self, query: Query, k: int = 5) -> list[Candidate]:
        raise NotImplementedError("BrowserLocator.find is not implemented yet")

    def heal(self, fp: Fingerprint, query: Query) -> list[Candidate]:
        raise NotImplementedError("BrowserLocator.heal is not implemented yet")
