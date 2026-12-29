"""Browser locator adapter: an injected script reads the DOM of every frame."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from ..types import Candidate, Element, Fingerprint, Query, Role, Snapshot
from .common import finalize_snapshot, heal_with_snapshot, normalize_name, score_snapshot

DEFAULT_PROFILE = Path.home() / ".local" / "share" / "ostrich" / "browser"

# Returns {nodes: [Element], data: [record]} for one frame, walking open shadow roots.
_SCAN_JS = r"""
() => {
  const nodes = [], data = [];
  const ROLES = {button:'button', link:'link', textbox:'textbox', searchbox:'textbox',
    checkbox:'checkbox', switch:'checkbox', radio:'radio', combobox:'combobox', option:'option',
    menuitem:'menuitem', tab:'tab', listitem:'listitem', heading:'heading', img:'image'};
  const clean = s => (s || '').replace(/\s+/g, ' ').trim().slice(0, 200);
  const directText = el => clean([...el.childNodes].filter(n => n.nodeType === 3)
    .map(n => n.textContent).join(' '));

  const roleOf = el => {
    const explicit = (el.getAttribute('role') || '').split(' ')[0];
    if (ROLES[explicit]) return ROLES[explicit];
    const tag = el.tagName.toLowerCase();
    if (tag === 'a' && el.hasAttribute('href')) return 'link';
    if (tag === 'button' || tag === 'summary') return 'button';
    if (tag === 'input') {
      if (['button','submit','reset','image','file'].includes(el.type)) return 'button';
      if (el.type === 'checkbox' || el.type === 'radio') return el.type;
      return 'textbox';
    }
    if (tag === 'textarea' || (el.isContentEditable && !el.parentElement?.isContentEditable))
      return 'textbox';
    if (tag === 'select') return 'combobox';
    if (/^h[1-6]$/.test(tag)) return 'heading';
    if (tag === 'img') return 'image';
    if (tag === 'li') return 'listitem';
    return null;
  };

  const nameOf = (el, role) => {
    const by = el.getAttribute('aria-labelledby');
    if (by) {
      const root = el.getRootNode();
      const text = clean(by.split(/\s+/)
        .map(id => root.getElementById?.(id)?.textContent || '').join(' '));
      if (text) return text;
    }
    const aria = clean(el.getAttribute('aria-label'));
    if (aria) return aria;
    if (el.labels && el.labels.length) {
      // A wrapping <label> also contains the control's own text, so remove it.
      const text = clean([...el.labels].map(l => {
        const copy = l.cloneNode(true);
        copy.querySelectorAll('input,select,textarea').forEach(c => c.remove());
        return copy.textContent;
      }).join(' '));
      if (text) return text;
    }
    if (el.tagName === 'IMG' || el.type === 'image') return clean(el.getAttribute('alt'));
    if (el.tagName === 'INPUT' && role === 'button') return clean(el.value) || clean(el.title);
    if (role === 'textbox' || role === 'combobox')
      return clean(el.getAttribute('placeholder')) || clean(el.title) || clean(el.getAttribute('name'));
    if (['button','link','heading','tab','menuitem','option','checkbox','radio','listitem'].includes(role))
      return clean(el.innerText) || clean(el.querySelector('img[alt]')?.alt) || clean(el.title);
    return directText(el) || clean(el.title);
  };

  const isProtected = el => el.tagName === 'INPUT' && (el.type === 'password' ||
    /^(cc-|one-time-code|current-password|new-password)/.test(el.getAttribute('autocomplete') || ''));

  const walk = (el, path) => {
    const style = getComputedStyle(el);
    if (style.display === 'none' || el.hidden || el.getAttribute('aria-hidden') === 'true') return;
    if (['SCRIPT','STYLE','NOSCRIPT','TEMPLATE','HEAD'].includes(el.tagName)) return;
    let next = path;
    const rect = el.getBoundingClientRect();
    let role = roleOf(el);
    const clickable = el.hasAttribute('onclick') ||
      (el.hasAttribute('tabindex') && el.tabIndex >= 0);
    if (!role && (clickable || directText(el)) && !['LABEL','OPTION','IFRAME'].includes(el.tagName))
      role = clickable ? 'other' : 'text';
    if (role && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0) {
      const name = nameOf(el, role);
      const secret = isProtected(el);
      const disabled = el.matches(':disabled') || el.getAttribute('aria-disabled') === 'true';
      // A search box with suggestions is an <input role="combobox">: it takes text too.
      const typable = role === 'textbox' || (role === 'combobox' &&
        (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable));
      const editable = !disabled && !el.readOnly && typable;
      const states = [];
      if (!disabled) states.push('enabled');
      if (el.getRootNode().activeElement === el) states.push('focused');
      if (el.checked === true || el.getAttribute('aria-checked') === 'true') states.push('checked');
      if (el.open === true || el.getAttribute('aria-expanded') === 'true') states.push('expanded');
      if (el.getAttribute('aria-selected') === 'true') states.push('selected');
      if (editable) states.push('editable');
      if (secret) states.push('protected');
      const actions = [];
      if (!['text','heading','image'].includes(role) || clickable) actions.push('click');
      if (editable) actions.push('type');
      if (role === 'checkbox' || role === 'radio') actions.push('toggle');
      if (el.tagName === 'SELECT') actions.push('select');
      let value = null;
      if (!secret) {
        if (el.tagName === 'SELECT') value = clean(el.selectedOptions[0]?.label);
        else if (typable) value = (el.value ?? el.innerText ?? '').slice(0, 2000);
      }
      const description = clean(el.getAttribute('aria-description') || el.title);
      nodes.push(el);
      data.push({role, name, value, states, actions, path,
        description: description === name ? '' : description,
        box: [rect.x, rect.y, rect.width, rect.height]});
      next = [...path, [role, name]].slice(-4);
    }
    if (el.tagName === 'SELECT') return;
    const children = el.shadowRoot ? [...el.shadowRoot.children, ...el.children] : el.children;
    for (const child of children) walk(child, next);
  };
  if (document.body) walk(document.body, []);
  return {nodes, data};
}
"""


class BrowserLocator:
    """Locator adapter for web pages.

    Pass `page` to drive an existing Playwright page. Otherwise a Chrome window with
    Ostrich's own saved profile is started on first use, so logins persist.
    """

    def __init__(
        self,
        *,
        page: Any | None = None,
        profile_dir: str | Path = DEFAULT_PROFILE,
        headless: bool = False,
        channel: str | None = "chrome",
        **kw: Any,
    ) -> None:
        self._page = page
        self._profile_dir = Path(profile_dir)
        self._headless = headless
        self._channel = channel
        self._playwright: Any | None = None
        self._context: Any | None = None
        self._handles: dict[str, Any] = {}
        self._generation = 0
        self._last_snapshot: Snapshot | None = None
        self._window_size: tuple[float, float] | None = None

    @property
    def page(self) -> Any:
        """The page being controlled: the newest open tab."""
        if self._page is not None and self._context is None:
            return self._page
        if self._context is None:
            self._start()
        pages = self._context.pages
        return pages[-1] if pages else self._context.new_page()

    def _start(self) -> None:
        from playwright.sync_api import sync_playwright

        self._profile_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._playwright = sync_playwright().start()
        self._context = self._playwright.chromium.launch_persistent_context(
            str(self._profile_dir),
            headless=self._headless,
            channel=self._channel,
            no_viewport=not self._headless,
        )

    def close(self) -> None:
        if self._context is not None:
            self._context.close()
            self._context = None
        if self._playwright is not None:
            self._playwright.stop()
            self._playwright = None
        self._handles.clear()

    def resolve(self, element_id: str) -> Any | None:
        return self._handles.get(element_id)

    def snapshot(self, scope: str = "active_window") -> Snapshot:
        page = self.page
        self._handles.clear()
        self._generation += 1
        width, height = page.evaluate("() => [innerWidth, innerHeight]")
        self._window_size = (float(width), float(height))

        elements: list[Element] = []
        skipped = 0
        counter = 0
        for frame in page.frames:
            try:
                left, top = 0.0, 0.0
                if frame != page.main_frame:
                    box = frame.frame_element().bounding_box()
                    if box is None:  # hidden iframe
                        continue
                    left, top = box["x"], box["y"]
                result = frame.evaluate_handle(_SCAN_JS)
                records = result.get_property("data").json_value()
                handles = result.get_property("nodes").get_properties()
            except Exception:  # the frame navigated or detached mid-scan
                skipped += 1
                continue
            for index, record in enumerate(records):
                x, y, w, h = record["box"]
                x, y = x + left, y + top
                counter += 1
                element_id = f"b{self._generation}.{counter}"
                self._handles[element_id] = handles[str(index)].as_element()
                elements.append(
                    Element(
                        id=element_id,
                        role=Role(record["role"]),
                        name=record["name"],
                        description=record["description"],
                        value=record["value"],
                        states=frozenset(record["states"]),
                        actions=frozenset(record["actions"]),
                        bbox=(float(x), float(y), float(w), float(h)),
                        path=tuple((r, normalize_name(n)) for r, n in record["path"]),
                        in_view=x + w > 0 and y + h > 0 and x < width and y < height,
                        name_norm=normalize_name(record["name"]),
                    )
                )

        snap = finalize_snapshot(elements, scope=scope)
        if skipped:
            snap = replace(snap, reason=f"{skipped} frame(s) could not be read")
        self._last_snapshot = snap
        return snap

    def find(self, query: Query, k: int = 5) -> list[Candidate]:
        snap = self._last_snapshot if self._last_snapshot is not None else self.snapshot()
        return score_snapshot(snap, query, k=k, window_size=self._window_size)

    def heal(self, fp: Fingerprint, query: Query) -> list[Candidate]:
        snap = self.snapshot()
        return heal_with_snapshot(snap, fp, query, window_size=self._window_size)
