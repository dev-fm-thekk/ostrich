"""Shared data types for the UI automation backend."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Role(StrEnum):
    """Normalized UI element roles shared across Linux AT-SPI and Browser adapters."""

    BUTTON = "button"
    LINK = "link"
    TEXTBOX = "textbox"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    COMBOBOX = "combobox"
    OPTION = "option"
    MENUITEM = "menuitem"
    TAB = "tab"
    LISTITEM = "listitem"
    HEADING = "heading"
    TEXT = "text"
    IMAGE = "image"
    OTHER = "other"


BBox = tuple[float, float, float, float]


@dataclass(frozen=True)
class Element:
    """Normalized UI element emitted by both Linux and Browser locators."""

    id: str
    role: Role | str
    name: str
    description: str = ""
    value: str | None = None
    states: frozenset[str] = field(default_factory=frozenset)
    actions: frozenset[str] = field(default_factory=frozenset)
    bbox: BBox | None = None
    path: tuple[tuple[str, str], ...] = ()
    in_view: bool = True
    name_norm: str = ""


@dataclass(frozen=True)
class Snapshot:
    """Flat, reading-order snapshot of normalized UI elements."""

    elements: tuple[Element, ...] = ()
    hash: str = ""
    scope: str = "active_window"
    truncated: bool = False
    reason: str | None = None  # why the snapshot is empty or incomplete


@dataclass(frozen=True)
class Query:
    """Structured element lookup query; at least one field must be provided."""

    role: str | None = None
    action: str | None = None
    label: str | None = None
    description: str | None = None

    def __post_init__(self) -> None:
        if not any((self.role, self.action, self.label, self.description)):
            raise ValueError(
                "Query requires at least one of role, action, label, or description"
            )


@dataclass(frozen=True)
class Fingerprint:
    """Stable identity features used to heal stale element references."""

    role: Role | str
    name_norm: str
    description: str = ""
    path: tuple[tuple[str, str], ...] = ()
    sibling_index: int = 0
    center: tuple[float, float] | None = None


@dataclass(frozen=True)
class Candidate:
    """Ranked element match returned by Locator.find() or Locator.heal()."""

    rank: int
    score: float
    element: Element
    parts: dict[str, float]
    fingerprint: Fingerprint
    heal_level: int = 0


@dataclass(frozen=True)
class ActionResult:
    """Structured outcome returned by Executor methods instead of raising."""

    ok: bool
    method: str
    error: str | None = None
    ms: int = 0


@dataclass(frozen=True)
class Expectation:
    """Post-action condition checked by Verifier.verify()."""

    snapshot_changed: bool = False
    previous_hash: str | None = None
    query: Query | None = None
    state: str | None = None  # "checked", or "!checked" for absence
    value: str | None = None
    timeout_ms: int = 2000


@dataclass(frozen=True)
class VerifyResult:
    """Outcome of a post-action verification check."""

    ok: bool
    reason: str | None = None
    snapshot_hash: str | None = None
    ms: int = 0
