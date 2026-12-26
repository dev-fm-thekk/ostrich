"""Polling verification. Platform differences live in the locator, so both adapters share this."""

from __future__ import annotations

import time
from typing import Any

from ..locator.common import score_snapshot
from ..types import Expectation, Snapshot, VerifyResult

POLL_S = 0.1
# Exact or whole-word prefix only, so expecting "Done" is not met by "Not Done".
_MIN_LABEL = 0.85


def check(snapshot: Snapshot, expected: Expectation) -> tuple[bool, str]:
    """Return (passed, reason). Every condition set on the expectation must hold."""
    passed: list[str] = []
    if expected.snapshot_changed:
        if expected.previous_hash is None:
            return False, "no previous hash to compare with"
        if snapshot.hash == expected.previous_hash:
            return False, "snapshot did not change"
        passed.append("snapshot changed")

    if expected.query is not None:
        matches = [
            c for c in score_snapshot(snapshot, expected.query)
            if c.parts.get("label", 1.0) >= _MIN_LABEL
        ]
        if not matches:
            return False, "expected element not found"
        element = matches[0].element
        passed.append("element found")
        if expected.state is not None:
            wanted = not expected.state.startswith("!")
            if (expected.state.lstrip("!") in element.states) != wanted:
                return False, f"element state is not {expected.state}"
            passed.append(f"state {expected.state}")
        if expected.value is not None:
            if element.value != expected.value:
                return False, "element value differs"
            passed.append("value matches")
    elif expected.state is not None or expected.value is not None:
        return False, "state and value checks need a query"

    if not passed:
        return False, "nothing to verify"
    return True, ", ".join(passed)


class PollingVerifier:
    def __init__(self, locator: Any | None = None, **kw: Any) -> None:
        self.locator = locator
        self._options = kw

    def verify(self, expectation: Expectation) -> VerifyResult:
        start = time.monotonic()
        deadline = start + expectation.timeout_ms / 1000
        snapshot_hash = None
        while True:
            if self.locator is None:
                ok, reason = False, "no locator"
            else:
                try:
                    snapshot = self.locator.snapshot()
                    snapshot_hash = snapshot.hash
                    ok, reason = check(snapshot, expectation)
                except Exception as exc:  # e.g. the page is mid-navigation
                    ok, reason = False, f"snapshot failed: {type(exc).__name__}"
            if ok or time.monotonic() >= deadline:
                break
            time.sleep(POLL_S)
        return VerifyResult(ok, reason, snapshot_hash, int((time.monotonic() - start) * 1000))
