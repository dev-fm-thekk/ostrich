"""Browser verifier adapter (implementation in OST-107)."""

from __future__ import annotations

from typing import Any

from ..locator.main import Locator
from ..types import Expectation, VerifyResult


class BrowserVerifier:
    """Verifier adapter for Browser UI state."""

    def __init__(self, locator: Locator | None = None, **kw: Any) -> None:
        self.locator = locator
        self._options = kw

    def verify(self, expectation: Expectation) -> VerifyResult:
        raise NotImplementedError("BrowserVerifier.verify is not implemented yet")
