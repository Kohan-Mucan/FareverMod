"""Codex lazy card rows: build card widgets only for the rows on screen.

A zone tab can hold 65-95 cards (4 per row, so 17-24 rows). Building every
card widget at open costs about 0.4 s, yet only a few rows fit in the
viewport. Rows outside the view get a light placeholder widget of the card
row's height; the real cards are built when the row scrolls into view (plus
one row of buffer below).

The data behind every card (uid, item, active state) is kept in
`_codex_card_specs` whether or not the card widget exists, so the map pin
plotter, the 'Missing (N)' button and the hide/show sync still see every
card of the view.
"""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from .card import CodexUnitCard

#: The compact card row pitch (130 px card + 4 px grid spacing): the
#: smallest row height. The viewport height in these units gives the number of
#: rows built from the first visible one, so both card styles build the same
#: rows for the same viewport and no visible row is left unbuilt.
_ROW_PITCH = 134
#: Placeholder height per card style (measured card heights).
_H_NORMAL = 155
_H_COMPACT = 130


class CodexCardInfo:
    """Data for one card on the grid, including rows not built yet."""

    __slots__ = ("uid", "data", "active", "is_pet")

    def __init__(self, uid: str, data: dict, active: bool, is_pet: bool):
        self.uid = uid
        self.data = data
        self.active = active
        self.is_pet = is_pet


def make_codex_card(page, spec):
    """Build one card widget from a row spec and wire it to `page`.

    The spec is (uid, item, active, compact, hide_badge, locked, is_pet,
    dist): everything the card constructor and its signal hooks need.
    """
    uid, item, is_active, compact, hide_badge, locked, is_pet, dist = spec
    card = CodexUnitCard(uid, item, 0, 10, is_active,
                         compact=compact, hide_dungeon_badge=hide_badge)
    card.is_pet = is_pet  # so _refresh_codex_sync hides through the same namespace
    if locked:
        card.locked = True
        card.set_active(True)
    if dist > 0:
        card.setToolTip(f"{card.toolTip()}\nDistance: {dist:.0f}m")
    if is_pet:
        card.toggled.connect(
            lambda on, u=uid: page._set_companion_hidden(u, not on))
    else:
        card.toggled.connect(
            lambda on, u=uid: page._set_unit_hidden(u, not on))
    card.selected.connect(
        lambda uid_arg, it=item: page._on_codex_mob_selected(uid_arg, it))
    return card


class _CodexViewportWatcher(QtCore.QObject):
    """Rebuild the visible rows when the grid viewport resizes or shows."""

    def __init__(self, page):
        super().__init__(page)
        self._page = page

    def eventFilter(self, obj, event):
        if event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            update = getattr(self._page, "_codex_update_visible_rows", None)
            if callable(update):
                update()
        return False


class CodexLazyRowsMixin:
    """Lazy card rows for the Codex grid (see the module docstring)."""

    def _codex_watch_viewport(self) -> None:
        """Wire the scrollbar and the viewport watcher once per page."""
        if self.__dict__.get("_codex_lazy_wired", False):
            return
        scroll = self.__dict__.get("_codex_scroll")
        if scroll is None:
            return
        scroll.verticalScrollBar().valueChanged.connect(
            self._codex_update_visible_rows)
        self._codex_viewport_watcher = _CodexViewportWatcher(self)
        scroll.viewport().installEventFilter(self._codex_viewport_watcher)
        self._codex_lazy_wired = True

    def _codex_lazy_add_row(self, grid, row: int, cards: list, owner=None) -> None:
        """Add one row of card specs to `grid` behind a placeholder."""
        compact = bool(cards[0][3])
        holder = QtWidgets.QWidget()
        holder.setFixedHeight(_H_COMPACT if compact else _H_NORMAL)
        holder.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        grid.addWidget(holder, row, 0, 1, 4)
        holder.show()
        entry = {"layout": grid, "row": row, "holder": holder,
                 "cards": list(cards), "owner": owner, "built": False}
        self.__dict__.setdefault("_codex_pending_rows", []).append(entry)
        if owner is not None:
            owner.__dict__.setdefault("_codex_pending_rows", []).append(entry)

    def _codex_build_row(self, entry: dict) -> None:
        """Replace a pending row's placeholder with its real card widgets."""
        if entry.get("built"):
            return
        entry["built"] = True
        grid = entry["layout"]
        row = entry["row"]
        holder = entry["holder"]
        owner = entry.get("owner")
        grid.removeWidget(holder)
        holder.hide()
        holder.deleteLater()
        for col, spec in enumerate(entry["cards"]):
            card = make_codex_card(self, spec)
            grid.addWidget(card, row, col)
            # Show as it is added so the first layout pass measures the row.
            card.show()
            self._codex_cards.append(card)
            if owner is not None:
                owner.__dict__.setdefault("_codex_cards", []).append(card)
        pending = self.__dict__.get("_codex_pending_rows") or []
        if entry in pending:
            pending.remove(entry)
        if owner is not None:
            owner_pending = owner.__dict__.get("_codex_pending_rows")
            if owner_pending and entry in owner_pending:
                owner_pending.remove(entry)

    def _codex_update_visible_rows(self, *args) -> None:
        """Build the pending rows that cover the viewport plus one buffer row."""
        if self.__dict__.get("_codex_lazy_busy", False):
            return
        rows = self.__dict__.get("_codex_pending_rows") or []
        scroll = self.__dict__.get("_codex_scroll")
        if not rows or scroll is None:
            return
        body = scroll.widget()
        if body is None:
            return
        self._codex_lazy_busy = True
        try:
            sb = scroll.verticalScrollBar()
            top = sb.value()
            view_h = scroll.viewport().height()
            if view_h <= 0:
                view_h = 600
            # first pending row that overlaps the viewport; a row already
            # below it means nothing visible is left unbuilt
            start = None
            for i, entry in enumerate(rows):
                holder = entry["holder"]
                try:
                    y = holder.mapTo(body, QtCore.QPoint(0, 0)).y()
                except RuntimeError:
                    continue
                if y + max(1, holder.height()) <= top:
                    continue          # already above the viewport
                if y > top + view_h:
                    return            # next pending row is below the viewport
                start = i
                break
            if start is None:
                return
            count = -(-(view_h + 40) // _ROW_PITCH) + 1
            for entry in list(rows[start:start + count]):
                self._codex_build_row(entry)
        finally:
            self._codex_lazy_busy = False

    def _codex_build_card_for(self, uid: str):
        """Build the pending row that holds `uid` and return its card."""
        for entry in list(self.__dict__.get("_codex_pending_rows") or []):
            if any(spec[0] == uid for spec in entry["cards"]):
                self._codex_build_row(entry)
                return next((c for c in self._codex_cards if c.uid == uid),
                            None)
        return None

    def _codex_adopt_block_rows(self, block) -> None:
        """Take a cached block's unbuilt rows into the page's pending list."""
        pending = getattr(block, "_codex_pending_rows", None)
        if not pending:
            return
        mine = self.__dict__.setdefault("_codex_pending_rows", [])
        for entry in pending:
            if not entry.get("built") and entry not in mine:
                mine.append(entry)
