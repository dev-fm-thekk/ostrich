"""Linux verifier adapter (implementation in OST-107)."""

from __future__ import annotations

from typing import Any

from ..locator.main import Locator
from ..types import Expectation, VerifyResult


class LinuxVerifier:
    """Verifier adapter for Linux desktop UI state."""

    def __init__(self, locator: Locator | None = None, **kw: Any) -> None:
        self.locator = locator
        self._options = kw

    def verify(self, expectation: Expectation) -> VerifyResult:
        raise NotImplementedError("LinuxVerifier.verify is not implemented yet")
