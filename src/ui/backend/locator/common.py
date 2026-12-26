"""Shared locator normalization, hashing, scoring, and self-healing logic."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import hashlib
import re
from typing import Iterable, Sequence

from ..types import Candidate, Element, Fingerprint, Query, Role, Snapshot

MAX_SNAPSHOT_ELEMENTS = 300
MIN_LABEL_SCORE = 0.5
MIN_CANDIDATE_SCORE = 0.35

_ROLE_ALIASES: dict[str, frozenset[str]] = {
    "input": frozenset({"input", "textbox"}),
    "textbox": frozenset({"input", "textbox"}),
}

_MNEMONIC_RE = re.compile(r"_(\w)")
_TRAILING_ELLIPSIS_RE = re.compile(r"(?:\.\.\.|…)+$")
_WHITESPACE_RE = re.compile(r"\s+")


def strip_mnemonic(name: str) -> str:
    """Remove the first GTK mnemonic underscore. Only for button and menu item names."""
    return _MNEMONIC_RE.sub(r"\1", name, count=1)


def normalize_name(name: str) -> str:
    """Strip whitespace and trailing ellipses."""
    if not name:
        return ""
    cleaned = _WHITESPACE_RE.sub(" ", name).strip()
    cleaned = _TRAILING_ELLIPSIS_RE.sub("", cleaned).strip()
    return cleaned


def compute_snapshot_hash(elements: Sequence[Element]) -> str:
    """Compute a deterministic hash over role, name, and bbox of every element."""
    hasher = hashlib.sha256()
    for el in elements:
        bbox_part = (
            f"{el.bbox[0]:.1f},{el.bbox[1]:.1f},{el.bbox[2]:.1f},{el.bbox[3]:.1f}"
            if el.bbox is not None
            else "none"
        )
        record = (str(el.role), el.name, el.value, sorted(el.states), bbox_part)
        hasher.update(f"{record!r}\n".encode("utf-8"))
    return hasher.hexdigest()[:16]


def finalize_snapshot(
    elements: Iterable[Element],
    scope: str = "active_window",
    max_elements: int = MAX_SNAPSHOT_ELEMENTS,
) -> Snapshot:
    """Deduplicate, sort in reading order, cap, and hash a sequence of Elements."""
    seen: set[tuple] = set()
    unique: list[tuple[int, Element]] = []
    for idx, el in enumerate(elements):
        # An unknown box cannot prove two elements are the same one.
        if el.bbox is not None:
            key = (str(el.role), el.name, el.path, el.bbox)
            if key in seen:
                continue
            seen.add(key)
        unique.append((idx, el))

    unique.sort(
        key=lambda item: (
            (item[1].bbox[1], item[1].bbox[0], item[0])
            if item[1].bbox is not None
            else (float("inf"), float("inf"), item[0])
        )
    )
    ordered = [el for _, el in unique]
    truncated = len(ordered) > max_elements
    if truncated:
        def priority(i: int) -> tuple[bool, bool, bool, int]:
            el = ordered[i]
            return ("focused" not in el.states, not el.in_view, not el.actions, i)

        keep = sorted(sorted(range(len(ordered)), key=priority)[:max_elements])
        ordered = [ordered[i] for i in keep]
    capped = tuple(ordered)
    return Snapshot(
        elements=capped,
        hash=compute_snapshot_hash(capped),
        scope=scope,
        truncated=truncated,
    )


def _text_similarity(query_text: str, target_text: str) -> float:
    """Score query_text against target_text in [0.0, 1.0]."""
    q = normalize_name(query_text).lower()
    t = normalize_name(target_text).lower()
    if not q or not t:
        return 0.0
    if q == t:
        return 1.0
    # Whole words only: "ok" must not match "book", nor "no" match "notifications".
    word = re.compile(rf"(?<!\w){re.escape(q)}(?!\w)")
    if word.match(t):
        return 0.85
    if word.search(t):
        return 0.70

    q_tokens = set(q.split())
    t_tokens = set(t.split())
    token_overlap = (
        len(q_tokens & t_tokens) / max(len(q_tokens | t_tokens), 1)
        if q_tokens and t_tokens
        else 0.0
    )
    seq_ratio = SequenceMatcher(None, q, t).ratio()
    return round(min(0.69, max(token_overlap, seq_ratio) * 0.69), 4)


def _role_similarity(query_role: str, element_role: Role | str) -> float:
    q = query_role.lower().strip()
    e = str(element_role).lower().strip()
    if q == e:
        return 1.0
    aliases = _ROLE_ALIASES.get(q)
    if aliases and e in aliases:
        return 0.6
    return 0.0


def _state_score(el: Element) -> float:
    hits = 0
    if "enabled" in el.states:
        hits += 1
    if el.in_view:
        hits += 1
    if "focused" in el.states:
        hits += 1
    return hits / 3.0


def _compute_weights(query: Query) -> dict[str, float]:
    base = {
        "label": 0.45 if query.label is not None else 0.0,
        "role": 0.30 if query.role is not None else 0.0,
        "description": 0.15 if query.description is not None else 0.0,
    }
    active_sum = sum(base.values())
    if active_sum <= 0.0:
        return {"label": 0.0, "role": 0.0, "description": 0.0, "state": 1.0}
    scale = 0.90 / active_sum
    return {
        "label": base["label"] * scale,
        "role": base["role"] * scale,
        "description": base["description"] * scale,
        "state": 0.10,
    }


def _sibling_indices(elements: Sequence[Element]) -> dict[str, int]:
    """Compute each element's index among same-(parent-path, role) siblings."""
    counts: dict[tuple[tuple[tuple[str, str], ...], str], int] = {}
    result: dict[str, int] = {}
    for el in elements:
        key = (el.path, str(el.role))
        idx = counts.get(key, 0)
        result[el.id] = idx
        counts[key] = idx + 1
    return result


def element_center(
    el: Element, window_size: tuple[float, float] | None
) -> tuple[float, float] | None:
    """Return normalized (cx, cy) in [0, 1] relative to window_size, or None."""
    if el.bbox is None or window_size is None:
        return None
    win_w, win_h = window_size
    if win_w <= 0 or win_h <= 0:
        return None
    x, y, w, h = el.bbox
    return ((x + w / 2.0) / win_w, (y + h / 2.0) / win_h)


def build_fingerprint(
    el: Element,
    sibling_index: int = 0,
    window_size: tuple[float, float] | None = None,
) -> Fingerprint:
    """Construct a Fingerprint for an Element."""
    name_norm = el.name_norm or normalize_name(el.name)
    return Fingerprint(
        role=el.role,
        name_norm=name_norm,
        description=el.description,
        path=el.path[:4],
        sibling_index=sibling_index,
        center=element_center(el, window_size),
    )


@dataclass(frozen=True)
class _ScoredItem:
    order: int
    score: float
    element: Element
    parts: dict[str, float]


def score_snapshot(
    snapshot: Snapshot,
    query: Query,
    k: int = 5,
    *,
    min_label_score: float = MIN_LABEL_SCORE,
    min_score: float = MIN_CANDIDATE_SCORE,
    heal_level: int = 0,
    window_size: tuple[float, float] | None = None,
) -> list[Candidate]:
    """Filter, score, and rank elements from snapshot matching query."""
    weights = _compute_weights(query)
    sib_map = _sibling_indices(snapshot.elements)
    scored: list[_ScoredItem] = []

    for order, el in enumerate(snapshot.elements):
        if query.action is not None and query.action not in el.actions:
            continue

        parts: dict[str, float] = {}
        if query.label is not None:
            l_score = _text_similarity(query.label, el.name_norm or el.name)
            if l_score < min_label_score:
                continue
            parts["label"] = round(l_score, 4)

        if query.role is not None:
            parts["role"] = round(_role_similarity(query.role, el.role), 4)

        if query.description is not None:
            d_score = max(
                _text_similarity(query.description, el.description),
                _text_similarity(query.description, el.name_norm or el.name),
            )
            parts["description"] = round(d_score, 4)

        parts["state"] = round(_state_score(el), 4)

        total = sum(weights[part] * val for part, val in parts.items())
        if total < min_score:
            continue
        scored.append(
            _ScoredItem(
                order=order,
                score=round(total, 4),
                element=el,
                parts=parts,
            )
        )

    scored.sort(key=lambda item: (-item.score, not item.element.in_view, item.order))
    top = scored[:k]
    return [
        Candidate(
            rank=rank,
            score=item.score,
            element=item.element,
            parts=item.parts,
            fingerprint=build_fingerprint(
                item.element,
                sibling_index=sib_map.get(item.element.id, 0),
                window_size=window_size,
            ),
            heal_level=heal_level,
        )
        for rank, item in enumerate(top, start=1)
    ]


def heal_with_snapshot(
    snapshot: Snapshot,
    fp: Fingerprint,
    query: Query,
    *,
    window_size: tuple[float, float] | None = None,
) -> list[Candidate]:
    """Run the L0-L4 self-healing ladder against a fresh snapshot."""
    sib_map = _sibling_indices(snapshot.elements)

    # L0: exact fingerprint match
    l0_matches = [
        el
        for el in snapshot.elements
        if str(el.role) == str(fp.role)
        and (el.name_norm or normalize_name(el.name)) == fp.name_norm
        and el.path[:4] == fp.path[:4]
        and sib_map.get(el.id, 0) == fp.sibling_index
    ]
    if len(l0_matches) == 1:
        el = l0_matches[0]
        return [
            Candidate(
                rank=1,
                score=1.0,
                element=el,
                parts={"fingerprint": 1.0},
                fingerprint=build_fingerprint(
                    el, sibling_index=sib_map[el.id], window_size=window_size
                ),
                heal_level=0,
            )
        ]

    # L1: re-run original query (accepted when top score >= 0.8)
    l1 = score_snapshot(
        snapshot, query, k=5, heal_level=1, window_size=window_size
    )
    if l1 and l1[0].score >= 0.8:
        return l1

    # L2: relaxed query (fuzzy label >= 0.6, description dropped, role aliases allowed)
    relaxed_query = Query(
        role=query.role,
        action=query.action,
        label=query.label,
        description=None,
    )
    l2 = score_snapshot(
        snapshot,
        relaxed_query,
        k=5,
        min_label_score=0.6 if relaxed_query.label is not None else 0.0,
        min_score=0.35,
        heal_level=2,
        window_size=window_size,
    )
    if l2 and l2[0].score >= 0.6:
        return l2

    # L3: structural (same role and >= 3 of 4 ancestors equal, label ignored; unique match)
    if len(fp.path) >= 3:
        fp_ancestors = set(fp.path[:4])
        l3_matches = [
            el
            for el in snapshot.elements
            if str(el.role) == str(fp.role)
            and len(fp_ancestors & set(el.path[:4])) >= 3
        ]
        if len(l3_matches) == 1:
            el = l3_matches[0]
            return [
                Candidate(
                    rank=1,
                    score=0.75,
                    element=el,
                    parts={"structural": 1.0},
                    fingerprint=build_fingerprint(
                        el, sibling_index=sib_map[el.id], window_size=window_size
                    ),
                    heal_level=3,
                )
            ]

    # L4: positional (same role, box centre within 10% of window; unique match)
    if fp.center is not None and window_size is not None:
        l4_matches: list[Element] = []
        for el in snapshot.elements:
            if str(el.role) != str(fp.role):
                continue
            c = element_center(el, window_size)
            if c is None:
                continue
            if abs(c[0] - fp.center[0]) <= 0.10 and abs(c[1] - fp.center[1]) <= 0.10:
                l4_matches.append(el)
        if len(l4_matches) == 1:
            el = l4_matches[0]
            return [
                Candidate(
                    rank=1,
                    score=0.65,
                    element=el,
                    parts={"positional": 1.0},
                    fingerprint=build_fingerprint(
                        el, sibling_index=sib_map[el.id], window_size=window_size
                    ),
                    heal_level=4,
                )
            ]

    # Fallback: return L2 top 5 with heal_level=-1
    return [
        Candidate(
            rank=c.rank,
            score=c.score,
            element=c.element,
            parts=c.parts,
            fingerprint=c.fingerprint,
            heal_level=-1,
        )
        for c in l2
    ]
