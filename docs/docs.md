# UI backend: Locator, Executor, Verifier

How the code in `src/ui/backend/` works, class by class. Small private helpers are left out.

## 1. Overview

| Part | Question it answers | Linux class | Browser class |
|---|---|---|---|
| Locator | What is on screen, and which element is meant? | `LinuxLocator` | `BrowserLocator` |
| Executor | How do I act on it? | `LinuxExecutor` | `BrowserExecutor` |
| Verifier | Did the action work? | `LinuxVerifier` | `BrowserVerifier` |

Each part has a `Protocol` (the interface) and a `create(target)` factory in its `main.py`. The factory imports the platform module only when asked, so a browser-only setup never loads AT-SPI.

A typical step:

```
snapshot() -> find(query) -> executor.click(element) -> verifier.verify(expectation)
                  ^                    |
                  +---- heal(fingerprint, query) if the element went stale
```

### `UI` (`main.py`)

`UI("linux")` or `UI("browser")` builds the three parts and gives the executor and verifier the **same** locator. This matters because only that locator holds the native handles behind each element id. `UI.close()` shuts down the browser if one was started.

## 2. Data types (`types.py`)

| Type | Meaning |
|---|---|
| `Element` | One control: `id`, `role`, `name`, `value`, `states`, `actions`, `bbox` (x, y, width, height), `path` (up to 4 ancestors as role and name), `in_view` |
| `Snapshot` | All elements in reading order, with a `hash`, a `truncated` flag and a `reason` when empty or incomplete |
| `Query` | What to look for: any of `role`, `action`, `label`, `description`. At least one is required |
| `Fingerprint` | Identity that survives a reload: role, name, description, path, sibling index, centre |
| `Candidate` | A ranked match: element, score, score parts, fingerprint, `heal_level` |
| `ActionResult` | `ok`, `method` used, `error` code, `ms` |
| `Expectation` | What should be true after an action |
| `VerifyResult` | `ok`, `reason`, `snapshot_hash`, `ms` |

`states` can be `enabled`, `focused`, `checked`, `expanded`, `selected`, `editable`, `protected`. `actions` can be `click`, `type`, `toggle`, `select`.

## 3. Locator

### 3.1 The interface

| Method | What it does |
|---|---|
| `snapshot(scope)` | Reads the live UI into a `Snapshot` |
| `find(query, k)` | Ranks elements of the latest snapshot and returns the best `k` |
| `heal(fingerprint, query)` | Takes a new snapshot and finds an element that went stale |
| `resolve(element_id)` | Returns the native handle for an id. Used by the executor |

**Ids are only valid until the next snapshot.** Each `snapshot()` clears the handle table and uses a new generation number (`l3.12` on Linux, `b3.12` in the browser). The verifier takes snapshots too, so after `verify()` you must `find` or `heal` again before acting.

### 3.2 `LinuxLocator` (`locator/linux.py`)

Reads desktop apps through AT-SPI, the Linux accessibility interface. `gi` is imported only on first use. `desktop` and `atspi` can be passed in in place of the real ones.

#### `snapshot(scope="active_window")`

1. Clears old handles and increases the generation number.
2. Lists top-level windows. With `active_window`, keeps only the focused one.
3. Walks each window's tree depth first:
   - Stops at 5000 visited nodes, and marks the snapshot `truncated`.
   - Skips a node and its children if it is not `SHOWING`.
   - Maps the AT-SPI role to a normalized `Role`. A non-editable `TEXT` node becomes `text`, not `textbox`.
   - Cleans the name. For buttons and menu items it removes the GTK shortcut underscore (`_Save` becomes `Save`).
   - Collects states, bounding box (window coordinates), actions and value.
   - Never reads the value of a password field. It adds the `protected` state instead, because snapshots are given to the model.
   - Drops zero-size nodes and unnamed layout wrappers (panels, fillers, viewports). Their children are still walked.
4. Passes the elements to `finalize_snapshot`.
5. Sets `reason` if there is no active window, or the window exposes no controls (often accessibility is off).

#### `find(query, k=5)`

Uses the last snapshot, or takes one if there is none, and calls `score_snapshot`. It does not refresh on its own, so results can be out of date if the screen changed.

#### `heal(fp, query)`

Takes a fresh snapshot and calls `heal_with_snapshot`.

### 3.3 `BrowserLocator` (`locator/browser.py`)

Reads web pages by injecting a JavaScript scanner into every frame.

- **Which browser:** pass an existing Playwright `page`, or it starts Chrome on first use with its own saved profile in `~/.local/share/ostrich/browser`, so logins persist.
- **`page`:** the tab being controlled, which is the newest open tab.
- **`close()`:** closes the browser it started.

#### `snapshot(scope)`

1. Clears handles and reads the window size.
2. For each frame (main page and iframes), runs the scanner. Hidden iframes are skipped, and iframe element positions are shifted by the iframe's position.
3. The scanner walks the DOM, including open shadow roots, and for each element:
   - Skips anything with `display: none`, `hidden` or `aria-hidden="true"`.
   - Picks a role from the `role` attribute, then from the tag.
   - Picks a name in this order: `aria-labelledby`, `aria-label`, `<label>`, then role-specific fallbacks such as inner text, placeholder or `alt`.
   - Records states and actions.
   - Never reads passwords, card fields or one-time codes. It marks them `protected`.
4. Builds `Element` objects and calls `finalize_snapshot`. If a frame navigated mid-scan, it is skipped and counted in `reason`.

`scope` is only recorded here. It does not change what is scanned.

`find` and `heal` behave as they do on Linux.

### 3.4 Shared logic (`locator/common.py`)

#### `finalize_snapshot(elements)`

1. Removes duplicates (same role, name, path and box). Elements without a box are always kept.
2. Sorts top to bottom, then left to right.
3. Caps at 300 elements. When cutting, it keeps focused, then in-view, then actionable elements first, and preserves reading order.
4. Hashes role, name, value, states and box of each element. The verifier uses this hash to detect change.

#### `score_snapshot(snapshot, query, k)`

The ranking function behind `find`.

**Filters** (an element is dropped if):
- `query.action` is set and the element does not support it
- `query.label` is set and the label score is below 0.5

**Label and description scores**

| Match | Score |
|---|---|
| Exact (ignoring case) | 1.0 |
| Whole words at the start (`Save` in `Save As`) | 0.85 |
| Whole words elsewhere | 0.70 |
| Fuzzy (word overlap or character similarity) | at most 0.69 |

**Role score:** 1.0 for the same role, 0.6 for the alias `input`/`textbox`, otherwise 0.

**State score:** one third each for enabled, in view and focused.

**Total:** label, role and description have weights 0.45, 0.30 and 0.15. The ones present in the query are rescaled to add up to 0.90, and state is the last 0.10. For label plus role: `0.54 × label + 0.36 × role + 0.10 × state`.

Results below 0.35 are dropped. Ties go to in-view elements, then reading order.

#### `heal_with_snapshot(snapshot, fingerprint, query)`

Tries five levels, from strict to loose, and stops at the first that succeeds.

| Level | Method | Accepted when |
|---|---|---|
| L0 | Same role, name, path and sibling index | Exactly one match (score 1.0) |
| L1 | Run the original query again | Top score at least 0.8 |
| L2 | Query without description, label score at least 0.6 | Top score at least 0.6 |
| L3 | Same role and at least 3 of 4 ancestors, name ignored | Exactly one match (score 0.75). Needs a path of 3 or more |
| L4 | Same role, centre within 10% of the old position | Exactly one match (score 0.65) |
| Fallback | The L2 results | Returned with `heal_level = -1` |

Treat `heal_level = -1` as "not healed": these are weak guesses. L3 and L4 ignore the name, so check `element.name` before doing anything risky.

## 4. Executor

### 4.1 Interface and shared rules

Methods: `open`, `click`, `type`, `press`, `scroll`, `select`. All return an `ActionResult` and **never raise** for UI failures.

Two shared functions in `executor/common.py` enforce this:

- **`require(locator, element, action)`** gets the native handle. It fails with `stale` if the id is unknown, `not_actionable` if the element is not enabled, and `unsupported` if it lacks the action.
- **`run(method, action, classify)`** runs the action, times it and turns exceptions into error codes.

| Error | Meaning | What to do |
|---|---|---|
| `stale` | The element is gone or the id is old | `heal` and retry |
| `not_actionable` | Disabled, covered, or the app refused | Wait, or choose another element |
| `unsupported` | This cannot be done this way | Use another method |
| `timeout` | Took too long | Retry or verify |

### 4.2 `BrowserExecutor` (`executor/browser.py`)

Uses Playwright. Before using a handle it also checks that the element is still attached to the page.

| Method | How it works |
|---|---|
| `open(target)` | Adds `https://` if there is no scheme. Allows only `http`, `https` and `about`, so a model cannot read local files |
| `click(el, button, count)` | Playwright click with a 5 s timeout. A timeout is reported as `not_actionable`, since it usually means the element is covered |
| `type(el, text, clear, submit)` | `clear=True` uses `fill`. Otherwise moves to the end and types key by key. `submit` presses Enter |
| `press(keys)` | Translates names such as `ctrl+enter`. `alt+left` and `alt+right` become back and forward |
| `scroll(el, direction, amount)` | `into_view` scrolls to the element. `up` and `down` use the mouse wheel, 300 px per step, hovering the element first if given |
| `select(el, option)` | Chooses a `<select>` option by its exact label |

### 4.3 `LinuxExecutor` (`executor/linux.py`)

Uses AT-SPI first, and the desktop portal for keys and scrolling. It cannot click at screen coordinates, because Wayland does not tell apps where windows are.

| Method | How it works |
|---|---|
| `open(target)` | Launches an installed app by desktop id or display name |
| `click(el)` | Calls the element's AT-SPI action (`toggle` or `click`). Right click and double click are `unsupported` |
| `type(el, text, clear, submit)` | Focuses the element, then writes through the AT-SPI text interface. If there is none, types through the portal, but only if focus was obtained |
| `press(keys)` | Sends the key combination through the portal to whatever has focus |
| `scroll(el, direction, amount)` | `into_view` uses AT-SPI `scroll_to`. `up` and `down` send portal wheel steps and do not target `el` |
| `select(el, option)` | Searches up to 3 levels of children for the option name, then selects it |

### 4.4 `Portal` (`executor/portal.py`)

A keyboard and scroll session through `xdg-desktop-portal` RemoteDesktop, needed on Wayland. It is created on first use, and GNOME shows a consent dialog (60 s limit).

- **`press(keys)`** holds the keys in order and always releases them in reverse, so a modifier is never left stuck.
- **`type_text(text)`** presses and releases one key per character.
- **`scroll(steps)`** sends wheel steps. Positive is down.

## 5. Verifier

Both `LinuxVerifier` and `BrowserVerifier` are empty subclasses of `PollingVerifier`. All platform differences are already handled by the locator.

### `PollingVerifier.verify(expectation)` (`verifier/common.py`)

1. Takes a snapshot and runs `check` on it.
2. If it passes, returns at once.
3. If not, waits 0.1 s and repeats until `timeout_ms` (default 2000).
4. A failed snapshot (for example, mid-navigation) counts as a failed attempt, not a crash.

The result holds the last reason and snapshot hash.

### `check(snapshot, expectation)`

Every condition set must pass.

| Condition | Passes when |
|---|---|
| `snapshot_changed=True` | The hash differs from `previous_hash` |
| `query` | A match exists. If the query has a label, its score must be at least 0.85 |
| `state="checked"` or `"!checked"` | The first match has, or lacks, the state |
| `value="..."` | The first match's value is exactly this |

`state` and `value` need a `query`. An empty expectation fails.

Example:

```python
before = ui.locator.snapshot()
box = ui.locator.find(Query(role="checkbox", label="Remember me"))[0]
ui.executor.click(box.element)
ui.verifier.verify(Expectation(
    snapshot_changed=True, previous_hash=before.hash,
    query=Query(role="checkbox", label="Remember me"), state="checked",
))
```

## 6. Known issues

Both were reproduced against the current code on Dec 24, 2026.

1. **The verifier can accept the wrong role.** Expecting `Query(role="button", label="Save")` passes when only a *link* called "Save" exists. A role mismatch lowers the score but the label alone keeps it above 0.35.
2. **`heal` can raise on a description-only query.** L2 removes the description, leaving an empty `Query`, which raises `ValueError`. This happens whenever L0 and L1 fail.

Also worth knowing (from reading the code, not reproduced):

- A Linux checkbox whose only AT-SPI action is `toggle` would have `toggle` but not `click`, so `click` would return `unsupported`.

Found by `src/ui/backend/test/e2e.py` on Dec 24, 2026:

- **GTK4 checkboxes cannot be clicked.** They expose no AT-SPI action, so `click` returns `unsupported`.
- **`scroll(el, "into_view")` fails on GTK4.** `scroll_to` raises, and the error is reported as `not_actionable`.
- **In the browser, `press("shift+a")` types a lowercase `a`.**
