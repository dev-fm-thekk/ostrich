"""Target-agnostic UI automation facade."""

from __future__ import annotations

from typing import Any, Literal

from .executor import main as executor_factory
from .executor.main import Executor
from .locator import main as locator_factory
from .locator.main import Locator
from .verifier import main as verifier_factory
from .verifier.main import Verifier


class UI:
    """Facade binding target-specific Locator, Executor, and Verifier behind shared Protocols."""

    def __init__(self, target: Literal["linux", "browser"], **kw: Any) -> None:
        self.target = target
        self.locator: Locator = locator_factory.create(target, **kw)
        self.executor: Executor = executor_factory.create(
            target, locator=self.locator, **kw
        )
        self.verifier: Verifier = verifier_factory.create(
            target, locator=self.locator, **kw
        )

    def close(self) -> None:
        """Release the browser, if this UI started one."""
        closer = getattr(self.locator, "close", None)
        if closer is not None:
            closer()
