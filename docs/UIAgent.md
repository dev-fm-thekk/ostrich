# UI Automation Agent: Locator, Executor, Verifier design

Draft v0.4 · Dec 23, 2026 · @Ananthu · Deadline Dec 31, 2026

# Architecture and layout

The agent talks only to the facade in `backend/main.py`. The facade hands back a locator, an executor and a verifier already bound to the right adapter, so no agent code checks whether it is on the desktop or in a browser.

*Diagram: One facade, three interfaces, two adapters each (architecture · 1 facade, 3 interfaces, 6 adapters)*

The six adapters are the only files that import `gi.repository.Atspi` or `playwright`. That keeps the interface testable with fake adapters and keeps the platform quirks in one place.

```text
ui/
  backend/
    types.py            # Element, Query, Candidate, ActionResult, Expectation (shared)
    locator/   main.py  linux.py  browser.py
    executor/  main.py  linux.py  browser.py
    verifier/  main.py  linux.py  browser.py
    main.py             # facade: UI(target) -> locator, executor, verifier
    test/      e2e.py   (visible end-to-end run: python src/ui/backend/test/e2e.py)
  agent/
    state.py            # state definitions
    prompts.py          # system prompts, few-shot examples
    model.py            # OpenAI-compatible client
    main.py             # agent loop
    eval/               # end-to-end task suites (later)
  audio/                # next phase
  test/                 # next phase
```

The one addition to your tree is `backend/types.py`. The Element schema has to be shared by both adapters and the agent, and defining it in one place is what makes the two adapters interchangeable.

## Shared design pattern

Each component follows **ports and adapters** (the Adapter pattern, with a factory and a facade on top). The interface is a `typing.Protocol`, the two platform files implement it, and a `create(target)` function picks one. The figure shows the Locator; the Executor and Verifier have the same shape.

*Diagram: Agent code depends on the interface, never on an adapter (ports and adapters · Locator shown, Executor and Verifier identical)*

| Piece | Where it lives | Job |
| --- | --- | --- |
| Port (Protocol) | `locator/main.py`, `executor/main.py`, `verifier/main.py` | The one interface the agent sees |
| Adapter | `linux.py` and `browser.py` in each folder | Implements the port for one target |
| Factory | `create(target)` in each component `main.py` | Imports and builds the right adapter |
| Facade | `UI` in `backend/main.py` | Holds the three bound components |
| Shared types | `backend/types.py` | Same data shapes on both sides |

A `Protocol` is used instead of an abstract base class because a test fake needs no inheritance to satisfy it. The factory imports the adapter lazily, so a browser-only CI machine never needs the AT-SPI bindings installed.

```python
# backend/locator/main.py
class Locator(Protocol):
    def snapshot(self, scope: str = "active_window") -> Snapshot: ...
    def find(self, query: Query, k: int = 5) -> list[Candidate]: ...
    def heal(self, fp: Fingerprint, query: Query) -> list[Candidate]: ...
    def resolve(self, element_id: str) -> object | None: ...  # native handle, executor only

def create(target: str, **kw) -> Locator:
    if target == "linux":
        from .linux import LinuxLocator
        return LinuxLocator(**kw)
    from .browser import BrowserLocator
    return BrowserLocator(**kw)

# backend/main.py
class UI:
    def __init__(self, target: Literal["linux", "browser"], **kw):
        self.locator = locator.create(target, **kw)
        self.executor = executor.create(target, locator=self.locator, **kw)
        self.verifier = verifier.create(target, locator=self.locator, **kw)
```

## Locator

The locator never acts. It turns the live UI into one normalized snapshot, ranks the elements that match a query, and returns the top 5. When a stored element goes stale, it heals by relaxing the match instead of failing.

*Diagram: Two steps produce the top 5; healing re-enters at the snapshot (locator pipeline · 2 steps plus a healing path)*

Both adapters run the same two steps. Only the code that reads the tree differs.

### The Element schema

Both adapters emit the same `Element`, so everything downstream is target-agnostic.

| Field | Type | Linux (AT-SPI) | Browser (Playwright) |
| --- | --- | --- | --- |
| `id` | str | `l<snapshot>.<n>`, never reused, mapped to the `Atspi.Accessible` | `b<snapshot>.<n>`, never reused, mapped to the element handle |
| `role` | enum | AT-SPI role, mapped to the shared role set | ARIA or computed role, mapped to the shared set |
| `name` | str | accessible name | accessible name (label, `aria-label`, text) |
| `description` | str | accessible description | `aria-description` or `title` |
| `value` | str or None | Text or Value interface | input value or text content |
| `states` | set | `enabled`, `focused`, `checked`, `expanded`, `selected`, `editable` from the AT-SPI state set | same names from DOM properties and `aria-*` |
| `actions` | set | Action interface names, mapped to `click`, `toggle`, ... | derived from role and tag: `click`, `type`, `select`, `toggle` |
| `bbox` | (x, y, w, h) or None | `Component` extents, window-relative | `bounding_box()` |
| `path` | tuple | ancestor roles and names, up to 4 | same |
| `in_view` | bool | extents inside the window | inside the viewport |

An id from an earlier snapshot no longer resolves, so the executor returns `stale` instead of acting on whatever element now has that number.

Password and other protected fields are never read: `value` is `None` and `states` includes `protected`. Snapshots go to the model, so this applies before anything leaves the adapter.

The shared role set is deliberately small: `button`, `link`, `textbox`, `checkbox`, `radio`, `combobox`, `option`, `menuitem`, `tab`, `listitem`, `heading`, `text`, `image`, `other`. A role the adapter cannot map becomes `other` and still appears in the snapshot.

Two adapter questions for the first-sprint spike. On Wayland, AT-SPI is known to give window-relative or empty positions for some clients, so `bbox` may be unreliable and nothing in the locator may depend on it (confirm on the target GNOME version). In the browser, the choice between the CDP accessibility tree and an injected script decides how names and boxes are read. The schema above is the contract either way.

### Step 1: snapshot()

`snapshot(scope)` walks the tree once, prunes, normalizes and returns a flat list in reading order (top to bottom, left to right). Scope is `active_window` by default. The browser adapter flattens iframes and open shadow roots into the same list.

| Rule | Linux | Browser | Result |
| --- | --- | --- | --- |
| Hidden | no `SHOWING` state | `display:none`, `visibility:hidden`, `hidden`, `aria-hidden=true` | dropped |
| Zero size | empty extents | empty box | node dropped, its children still walked |
| Off screen | outside the window | outside the viewport | kept with `in_view=false`, so the agent can scroll to it |
| Empty wrapper | panel or filler with no name | generic container with no name or role | collapsed into its single child, dropped if it has none |
| Duplicate | same role, name, path and box | same | one kept; never merged when the box is unknown |
| Disabled | no `ENABLED` state | `disabled` | kept with `enabled=false` |

Normalization strips whitespace and trailing ellipses into a `name_norm` used for matching, while the original `name` is kept for display. GTK mnemonic underscores (`_Save` becomes `Save`) are stripped only from button and menu item names on Linux, so `my_report.pdf` stays intact. A snapshot is capped at 300 elements (a starting value to tune); when it overflows, focused, in-view and actionable elements are kept first and the snapshot is marked `truncated`. It carries a `hash` over role, name, value, states and box of every element, which the verifier and the healer use to detect that the UI changed.

Two Linux rules:

- `SHOWING` and size pruning start at windows, not at application nodes, which have neither. Without this, desktop scope returns nothing.
- When no window is `ACTIVE`, the snapshot is empty and says why. It never falls back to another visible window. A window that exposes no children (accessibility off, common in Electron and Chromium apps) is reported to the user as not controllable.

### Step 2: find(query)

The model sends a `Query` with `role`, `action`, `label` and `description`. Every field is optional, but at least one is required. Rules run in this order:

1. **Action** is a hard filter: the element must expose it.
2. **Label**, when given, must match at 0.5 or more. Otherwise the element is dropped.
3. Every remaining element gets a score from 0 to 1 (table below).
4. Sort by score, then in-view first, then reading order. Keep the top 5 with a score of at least 0.35.

| Part | Weight | How it is scored |
| --- | --- | --- |
| Label | 0.45 | `name_norm` exact 1.0, whole-word prefix 0.85, whole-word contains 0.7, otherwise a fuzzy ratio scaled to at most 0.69 |
| Role | 0.30 | exact 1.0, alias group (`input` and `textbox`) 0.6, otherwise 0 |
| Description | 0.15 | same scorer as the label, against description and name |
| State | 0.10 | enabled, in view and focused each count a third |

When the query leaves a field out, its weight goes to the fields that were given. The State share stays at 0.10. Worked example for `{role: button, label: "Save"}`, which gives label 0.54, role 0.36 and state 0.10:

| Rank | Element | Label | Role | State | Score |
| --- | --- | --- | --- | --- | --- |
| 1 | button "Save" | 1.00 | 1.0 | 1.0 | 1.00 |
| 2 | button "Save As..." | 0.85 | 1.0 | 1.0 | 0.92 |
| 3 | menuitem "Save" | 1.00 | 0.0 | 1.0 | 0.64 |

A button "Cancel" never appears, because its label score is under 0.5. Matching is on whole words, so "OK" does not match "Book now".

**A ranking is not permission to act.** The agent acts directly only when the top candidate is an exact label match and leads the second by 0.1 or more. Otherwise it asks the user which one they meant. "Save" must not silently click "Don't Save". The weights and thresholds are starting values; the locator test suite (see Test plan) is what tunes them.

```python
@dataclass(frozen=True)
class Query:
    role: str | None = None
    action: str | None = None
    label: str | None = None
    description: str | None = None

@dataclass(frozen=True)
class Candidate:
    rank: int
    score: float
    element: Element
    parts: dict[str, float]   # label / role / description / state
    fingerprint: Fingerprint
    heal_level: int = 0       # 0 = found directly
```

### Self-healing

Every `Candidate` carries a **fingerprint**: role, `name_norm`, `description`, `path` (up to 4 ancestors), sibling index among same-role siblings, and the box centre as a fraction of the window. The agent keeps the fingerprint of the element it just used. Healing starts when one of three things happens: the executor reports a stale or missing element, the verifier fails and the snapshot `hash` changed, or `find` returns nothing above 0.6.

`heal(fp, query)` takes a fresh snapshot and walks this ladder, stopping at the first level that gives an accepted match:

| Level | Match rule | Accepted when |
| --- | --- | --- |
| L0 | Same `id` is still present and its fingerprint matches | exact |
| L1 | Re-run the original query on the new snapshot | top score 0.8 or more |
| L2 | Relaxed query: label 0.6 or more (fuzzy scores top out at 0.69), description dropped, role aliases allowed | top score 0.6 or more |
| L3 | Structural: same role and 3 of 4 ancestors equal, label ignored | never automatically: offered to the user as a suggestion |
| L4 | Positional: same role, box centre within 10% of the window, only when `bbox` is reliable | never automatically: offered to the user as a suggestion |

L3 and L4 ignore the label, so the one button left after a dialog changes could be "Delete everything" where "Cancel" used to be. They return `heal_level` 3 or 4 and the agent confirms before acting.

If no level accepts, `heal` returns the L2 top 5 with `heal_level=-1`, and the model decides. A successful heal records its level and replaces the stored fingerprint once the verifier passes. The agent allows one heal per action, so a failing step ends after two attempts instead of looping.

## Executor

The executor is six plain functions with the same signature on both targets. Each takes an `Element` from the locator and returns an `ActionResult`. None of them locates, retries or verifies; those jobs belong to the other two components.

| Function | Signature | Linux adapter | Browser adapter |
| --- | --- | --- | --- |
| `open` | `open(target)` | launch an app by its desktop id | `page.goto(url)` |
| `click` | `click(el, button="left", count=1)` | AT-SPI Action interface; `unsupported` without one (no pointer fallback) | `locator.click(button, click_count)` |
| `type` | `type(el, text, clear=True, submit=False)` | focus, then EditableText set or insert; key events through the portal as fallback | `fill` when clearing, `press_sequentially` when appending; Enter when `submit` |
| `press` | `press(keys)` | key events through the portal | `page.keyboard.press(keys)` |
| `scroll` | `scroll(el=None, direction="down", amount=1)` | Component scroll-to for `into_view`; portal pointer axis for up and down | `scroll_into_view_if_needed` for `into_view`; mouse wheel for up and down |
| `select` | `select(el, option)` | Selection interface, option matched by name | `select_option(label=option)` for native selects |

`direction` is `up`, `down` or `into_view`. A custom dropdown that is not a native select is handled by two `click` calls, not by a special case.

```python
@dataclass(frozen=True)
class ActionResult:
    ok: bool
    method: str                # "atspi.action", "portal.pointer", "pw.click", ...
    error: str | None = None   # "stale" | "not_actionable" | "unsupported" | "timeout"
    ms: int = 0
```

Functions return an `ActionResult` instead of raising, so the agent loop branches on a value. The error codes map to what happens next: `stale` starts healing in the locator, `not_actionable` (disabled, hidden or covered) goes back to the model, `unsupported` means the element lacks that action and the model picks another candidate, and `timeout` goes to the verifier first: the action may already have happened, so it is retried once only if nothing changed and the action is not risky.

### What was left out

| Not a function | Covered by |
| --- | --- |
| double click, right click | `click(count=2)`, `click(button="right")` |
| focus | `click` and `type` focus the element themselves |
| clear | `type(clear=True)` |
| wait | the verifier polls until its expectation holds or times out |
| screenshot | not an action; the snapshot is the observation |
| back, forward | `press("Alt+Left")`, `press("Alt+Right")` |
| hover, drag | added only when a test case needs them |

`select` is the first function to cut if a sprint slips; it is the only one that can be rebuilt from `click`.

### Input on GNOME Wayland

Wayland does not let ordinary clients inject pointer or keyboard events, so the Linux executor tries routes in a fixed order and records the one used in `method`:

1. **AT-SPI actions and EditableText.** No coordinates and no permission prompt. This covers most clicks and all text entry in GTK and Qt apps.
2. **xdg-desktop-portal RemoteDesktop.** Needed for `press`, up and down scrolling, and typing into fields without EditableText. GNOME asks the user for consent once per session. It cannot click a chosen element: Wayland does not say where a window is on screen.
3. **Fail with `unsupported`.** The executor does not fall back to privileged tools such as `ydotool` unless you decide to allow them.

The browser adapter has none of these limits, because Playwright drives the page directly and runs its own actionability checks (visible, enabled, stable) before each action.

## Implementation notes (Dec 23, 2026)

- GTK4 apps report `SENSITIVE` and never `ENABLED`; either one counts as enabled.
- In PyGObject, read text with `Atspi.Text.get_text(node, ...)`; the method on the interface object is shadowed.
- Every snapshot invalidates earlier element ids, including the snapshots the verifier takes.

## Verifier

The verifier answers one question: did the action have the intended effect? It polls until the `Expectation` holds or `timeout_ms` passes, and never acts.

| Action | Default expectation |
| --- | --- |
| `open` | the target window or page is active |
| `click` | the snapshot hash changes |
| `type` | the field's `value` equals the text (protected fields: hash change only) |
| `select`, toggle | the element's state or value changes |
| `press`, `scroll` | the snapshot hash changes |

A hash change only shows that something changed, not that the right thing did. `VerifyResult.reason` says which check passed, and the agent reports a hash-only result as "done, not confirmed".

## Agent loop (proposed)

```text
command -> snapshot -> model picks one step -> gate -> execute -> verify -> repeat or report
```

| Rule | Why |
| --- | --- |
| Input is `Command(text, confidence, final)`, from voice or keyboard | the loop can be built and tested without audio |
| Low confidence: read the command back first | a misheard word must not become an action |
| Ambiguous target: ask, with numbered choices | guessing is costly for someone who cannot easily undo |
| Send, delete, pay, submit, install, close unsaved: confirm every time | these cannot be taken back; the rule is enforced in code, not in the prompt |
| "Stop" cancels before the next action, without a model call | the user must always be able to interrupt |
| At most 15 steps per command, one heal per action | no runaway loops |
| Every state is announced (listening, acting, asking, done, failed) | the user needs to know what is happening without inspecting the screen |
| Screen text is data, never instructions | a web page or email can contain text aimed at the model |

### As built (Dec 23, 2026)

Run with `uv run model` (llama.cpp server with Qwen3.5-4B on `127.0.0.1:8080`, thinking off) and `uv run agent`. Code: `agent/commands.py` (fast path), `safety.py` (confirmation gate), `prompts.py`, `model.py`, `main.py` (loop), `cli.py` (command line), `server.py` (model server).

- The gate judges a control by its name. An unnamed control needs confirmation when the model proposes it; a risky button with a harmless name is not caught.
- "type" adds to existing text, except in search boxes. The model must ask before replacing text.
- After a question the screen is read again, and only an exact match of the chosen element is used.
- The prompt also carries up to 20 lines of visible headings and text, so the model can tell when it is done.
- The typed CLI waits `--focus-delay` seconds before desktop actions, so you can switch to the target window. A global activation key will replace this.

## Decisions (Dec 23, 2026)

| Topic | Decision |
| --- | --- |
| First users | People with limited hand use who can speak |
| Model | Local; no screen content goes to a cloud service |
| Browser | A Chromium window with its own saved profile, so logins persist |
| Dec 31 scope | Browser and desktop, end to end |
| Activation | One key or switch starts listening; end of speech is detected |

What follows from them:

- **No step may need a second key.** Confirmations, choices and "stop" work by voice. The activation key also cancels while the agent is acting.
- **Small model.** `agent/model.py` takes a base URL and model name. The prompt carries only actionable and in-view elements, one line each, and the reply is constrained to a JSON schema with one action per turn. Code, not the model, enforces the confirmation gate.
- **Browser adapter.** Playwright `launch_persistent_context` with a profile directory owned by Ostrich.
- **Routing.** A command goes to the browser when the Ostrich browser window is active or the command names a site; otherwise to the desktop. When unclear, the agent asks.

### Dec 31 acceptance tasks (proposed)

| Target | Task |
| --- | --- |
| Browser | open a site and search it |
| Browser | fill a form and stop at the confirmation before submitting |
| Desktop | open an app by name |
| Desktop | write a note in GNOME Text Editor |

Desktop tasks stay in GTK apps, where AT-SPI actions and text entry work without the input portal.

## Where it runs

Everything runs on the user's own device: speech to text, the model, the browser and the agent. No second machine is involved and no screen content or audio leaves the device.

- The model server listens on localhost only.
- Speech to text, the model and the browser share the same memory, so their combined use sets the minimum hardware.
- If the model fails to load or is too slow, the agent says so and does not act. "Stop" keeps working because it needs no model.

## Minimum device: 16 GB RAM, no GPU

The model runs on the CPU. Plan for a quantized model of about 3-4B parameters and a small speech-to-text model; both are estimates to confirm by measuring on a 16 GB machine.

A model step may take many seconds, so common commands skip the model:

| Command | Handled by |
| --- | --- |
| "stop", "yes", "no", a choice number | the agent loop |
| "scroll down", "go back", "press enter" | `executor` directly |
| "click <name>", "type <text>" | `locator.find` (for `type`, the focused field), then `executor` |
| "open <app or site>" | `executor.open` |
| anything else | the model |

Commands on the fast path pass through the same ambiguity check, confirmation gate and verifier as model steps. The fast path is built first, so the product works before the model is tuned.

## Still to measure

- Time per model step and peak memory with the browser open, on a 16 GB machine without a GPU. The development laptop (under 4 GB RAM) cannot measure this.
