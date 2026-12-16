"""Live AT-SPI smoke test for LinuxLocator (snapshot, find, heal, get_accessible).

Run with system python3 (which has PyGObject / Atspi installed):
    PYTHONPATH=src python3 src/ui/backend/test/smoke_linux_locator.py
"""

from __future__ import annotations

from pathlib import Path
import sys

_SRC_DIR = Path(__file__).resolve().parents[3]
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from ui.backend.main import UI
from ui.backend.types import Query


def main() -> int:
    ui = UI("linux")
    locator = ui.locator

    snap = locator.snapshot(scope="active_window")
    scope_used = "active_window"
    if not snap.elements:
        snap = locator.snapshot(scope="desktop")
        scope_used = "desktop"

    print(f"[snapshot] scope={scope_used} elements={len(snap.elements)} hash={snap.hash}")
    if not snap.elements:
        print("FAIL: no AT-SPI elements found in active_window or desktop", file=sys.stderr)
        return 1

    for el in snap.elements[:5]:
        print(
            f"  - {el.id}: role={el.role} name={el.name_norm!r} "
            f"actions={sorted(el.actions)} bbox={el.bbox} in_view={el.in_view}"
        )

    target = next((el for el in snap.elements if el.name_norm), snap.elements[0])
    query = (
        Query(role=str(target.role), label=target.name_norm)
        if target.name_norm
        else Query(role=str(target.role))
    )

    candidates = locator.find(query, k=5)
    print(f"[find] query={query} -> {len(candidates)} candidate(s)")
    assert candidates, f"Expected at least one candidate for {query}"

    top = candidates[0]
    print(
        f"  top: rank={top.rank} score={top.score} id={top.element.id} "
        f"name={top.element.name_norm!r} parts={top.parts}"
    )

    healed = locator.heal(top.fingerprint, query)
    print(
        f"[heal] -> {len(healed)} candidate(s), "
        f"top_level={healed[0].heal_level if healed else None}"
    )
    assert healed and healed[0].heal_level >= 0, "Expected successful heal on live UI"

    acc = locator.get_accessible(healed[0].element.id)
    print(f"[get_accessible] id={healed[0].element.id} -> {acc!r}")
    assert acc is not None, "Expected non-None Atspi.Accessible handle"

    print("SMOKE TEST PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
