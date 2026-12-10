"""Dev-only layout variants for the Armor Table and Jewelry tabs.

One switch picks the variant at runtime, with no rebuild:

- the environment variable ``FAREVER_ARMOR_TABLE_VARIANT`` (``1`` or
  ``3``; ``0`` or unset keeps the current behaviour), and
- hidden keys on the items page (Ctrl+Shift+1, Ctrl+Shift+3,
  Ctrl+Shift+0 for the current behaviour), created only when the env var is
  set, so a normal run never carries them.

Variant 1 (full width): the right detail card is hidden on the Armor Table
and Jewelry tabs, and the Armor Table keeps every column at its wanted width
with the long header words.
Variant 3 (collapsible): the layout is the current one, plus a real button in
the page's search header row ("Hide details" / "Show details") that hides or
shows the detail card; hidden uses variant 1's widths, shown uses the
current shrink order.

Nothing here touches any other tab. The variant only ever hides or shows the
shared detail scroll on the two table tabs, and only the Armor Table reads
column widths.
"""
from __future__ import annotations

import logging
import os

from PySide6 import QtCore, QtGui, QtWidgets

from ... import theme

logger = logging.getLogger("farever_companion")

ENV_VAR = "FAREVER_ARMOR_TABLE_VARIANT"

_ALIASES = {"1": 1, "full": 1, "full-width": 1, "full_width": 1,
            "3": 3, "collapsible": 3, "collapse": 3}


def env_variant() -> int:
    """The variant the env var picks: 1 or 3; 0 = current behaviour."""
    raw = os.environ.get(ENV_VAR, "").strip().lower()
    return _ALIASES.get(raw, 0)


def dev_enabled() -> bool:
    """True when the dev switch is on at all (any non-empty env value)."""
    return bool(os.environ.get(ENV_VAR, "").strip())


def _effective(page) -> int:
    return int(getattr(page, "_items_table_variant", 0) or 0)


def _detail_should_hide(page) -> bool:
    variant = _effective(page)
    cat = getattr(page, "_items_category", "")
    if variant == 1 and cat in ("@armor_table", "Accessory"):
        return True
    if variant == 3 and cat == "@armor_table" \
            and getattr(page, "_items_detail_hidden", False):
        return True
    return False


def _cols_layout(page):
    """The (columns layout, right layout) of the browse page, or (None, None).

    Found by walking the layout tree from the browse widget: the columns
    QHBoxLayout holds the left and right QVBoxLayouts, and the right one
    holds the detail scroll. Walking (not parent()) because a layout's
    parent() is its host widget.
    """
    scroll = getattr(page, "_items_scroll", None)
    body = getattr(page, "_items_body", None)
    if scroll is None or body is None:
        return None, None
    browse = body.widget(0) if body.count() else None
    if browse is None or browse.layout() is None:
        return None, None

    def _find(layout, target):
        for i in range(layout.count()):
            it = layout.itemAt(i)
            if it.widget() is target:
                return layout
            if it.layout() is not None:
                got = _find(it.layout(), target)
                if got is not None:
                    return got
        return None

    right = _find(browse.layout(), scroll)
    if right is None:
        return None, None
    # the columns layout is the one whose item holds the right layout
    cols = _find(browse.layout(), scroll)  # placeholder, replaced below
    # walk again: find the layout that contains `right` as an item layout
    def _holder(layout, wanted):
        for i in range(layout.count()):
            it = layout.itemAt(i)
            if it.layout() is wanted:
                return layout
            if it.layout() is not None:
                got = _holder(it.layout(), wanted)
                if got is not None:
                    return got
        return None

    return _holder(browse.layout(), right), right


def apply_left_floor(page) -> None:
    """While the detail card is hidden (variant 1, or 3 hidden), give the
    left column the full width: its stretch does the rest.
    
    Why this is needed: the filter box reports a 565 px minimum width (its
    FlowLayout chip rows, measured in one line), so that floor would hold
    the left column at its share even with the card hidden — the table would
    never gain variant 1's width. Hiding the right layout item gives the
    hidden column no space and lets the left column take the rest. A shown
    card gets the 3:2 browse split (60% left, 40% right), except on
    Dungeons (1:1).
    """
    scroll = getattr(page, "_items_scroll", None)
    if scroll is None:
        return
    cols, right = _cols_layout(page)
    if cols is None or right is None:
        return
    idx = cols.indexOf(right)
    if idx < 0:
        return
    if _detail_should_hide(page):
        left_n, right_n = 1, 0
        scroll.setVisible(False)
    else:
        # every tab with a shown card uses the same 3:2 browse split
        left_n, right_n = 3, 2
        scroll.setVisible(True)
    if idx > 0:
        cols.setStretch(idx - 1, left_n)
    cols.setStretch(idx, right_n)


def sync_detail(page) -> None:
    """Apply the current variant to the shared detail card and the button.

    Safe on a page that never built the gear layout (no detail scroll): a
    no-op there, so the quick-tab path can call it unconditionally.
    """
    scroll = getattr(page, "_items_scroll", None)
    if scroll is None:
        return
    hidden = _detail_should_hide(page)
    # A page that is still building holds the scroll in layouts only: it
    # joins the widget tree later (addWidget of `_items_browse`). Calling
    # setVisible(True) on a parentless QWidget makes Qt show it as its own
    # top-level window - the 200x100 box at the screen centre that flashed
    # on every Gear page rebuild. Wait for the tree; the build's own
    # `_items_show` calls this again once the page owns it.
    if scroll.parentWidget() is not None:
        scroll.setVisible(not hidden)
    btn = getattr(page, "_items_detail_toggle_btn", None)
    if btn is not None:
        on_armor = getattr(page, "_items_category", "") == "@armor_table"
        btn.setVisible(_effective(page) == 3 and on_armor)
        btn.setText("Show details" if hidden else "Hide details")
    apply_left_floor(page)


def set_variant(page, variant: int) -> None:
    """Pick a variant at runtime (env var at build, or a hidden key)."""
    page._items_table_variant = int(variant)
    sync_detail(page)
    # read the table without building it: an unbuilt table picks the variant
    # up when _items_ensure_view creates it
    tbl = getattr(page, "__dict__", {}).get("_items_armor_table")
    if tbl is not None and hasattr(tbl, "set_variant"):
        tbl.set_variant(int(variant),
                        detail_hidden=_detail_should_hide(page))


def toggle_detail(page) -> None:
    """Variant 3's button: flip the detail card on the Armor Table tab."""
    if _effective(page) != 3 \
            or getattr(page, "_items_category", "") != "@armor_table":
        return
    page._items_detail_hidden = not getattr(
        page, "_items_detail_hidden", False)
    sync_detail(page)
    tbl = getattr(page, "__dict__", {}).get("_items_armor_table")
    if tbl is not None and hasattr(tbl, "set_variant"):
        tbl.set_variant(3, detail_hidden=_detail_should_hide(page))


def make_toggle_button(page) -> QtWidgets.QPushButton:
    """The variant-3 show/hide button for the search header row: a real
    widget in the neutral chips' dress (existing theme colours only)."""
    btn = QtWidgets.QPushButton("Hide details", parent=page._items_search_header
                                if hasattr(page, "_items_search_header") else None)
    btn.setObjectName("ArmorTableDetailToggle")
    btn.setCursor(QtCore.Qt.PointingHandCursor)
    btn.setToolTip("Dev variant 3: hide or show the detail card")
    btn.setStyleSheet(
        f'QPushButton{{color:{theme.TEXT};'
        f'font-family:"{theme.MONO_FONT}","Consolas",monospace;'
        f'background:transparent;border:1px solid {theme.BORDER};'
        f'border-radius:0;padding:4px 10px;font-size:11px;font-weight:600;}}'
        f'QPushButton:hover{{border-color:{theme.ACCENT};}}')
    btn.clicked.connect(lambda: toggle_detail(page))
    btn.hide()
    return btn


def install_shortcuts(page) -> None:
    """The hidden keys: Ctrl+Shift+1/2/3 pick a variant, Ctrl+Shift+0 is off."""
    for variant, key in ((1, "Ctrl+Shift+1"), (3, "Ctrl+Shift+3"),
                         (0, "Ctrl+Shift+0")):
        shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), page)
        shortcut.setContext(QtCore.Qt.ApplicationShortcut)
        shortcut.activated.connect(
            lambda v=variant: set_variant(page, v))


def init_variant(page) -> None:
    """Build-time hook: read the env var, arm the keys, apply the variant."""
    page._items_table_variant = env_variant()
    page._items_detail_hidden = False
    if dev_enabled():
        install_shortcuts(page)
    sync_detail(page)
