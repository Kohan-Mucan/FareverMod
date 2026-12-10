"""The Gear page's Jewelry tab: the Accessory category's one view — every
ring, neck and trinket in one table, drawn like the Enchants > Gems card: a
name column, a LEVEL column and one signed chip column per stat a piece
grants, grouped by slot. Every tier shows at once, so the tab reads as one
lookup list. The rows take the shared search and the type / class / rating
chips; a row's name opens that piece's card.

A model + delegate paints the rows (the same way the Armor and Weapons
tables work), so a filter change only resets the model: the view paints
just its visible rows and no row widget is rebuilt.
"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from ... import components as C
from ... import theme
from ....data import icons
from ....data import items as idata
from . import support

_SLOT = {"GearFinger": "Rings", "GearNeck": "Necks", "GearTrinket": "Trinkets"}
_SLOT_ORDER = ("Rings", "Necks", "Trinkets")
_STAT_ORDER = ("Fervor", "Crit", "ArPen", "MaPen", "Vita")

# --- measured row/header metrics (shared with the Armor and Weapons tables) -#
ICON = 26          # icon tile size
ICON_GAP = 8       # the gap between the icon and the name
NAME_PX = 14       # name font-size
LEVEL_PX = 11      # LEVEL column font-size
CHIP_PX = 13       # player stat chip font-size
HEAD_PX = 12       # header label font-size
ROW_H = 26         # row band height
ROW_GAP = 4        # gap under each row
PITCH = ROW_H + ROW_GAP
HEAD_H = 14        # header labels' own height
HEAD_GAP = 4       # gap under the header
COL_GAP = 10       # gap between columns
HEAD_PAD = 6       # breathing room around a header word
SECTION_H = 27     # slot section title row
#: The narrowest the item-name cell may get: the icon, its gaps and a short
#: piece of the name. A narrower window elides the name there (full name in
#: the tooltip) before any stat column loses its header or chip.
MIN_NAME_W = 64


def _stats(it: dict) -> dict[str, float]:
    """The piece's stat lines at its max drop level, keyed by the short label.

    Shared with the Armor Table (`support.stat_map`), so both tables read
    the same numbers through the same loader.
    """
    return support.stat_map(it)


def _rows(page) -> list[dict]:
    """Every jewelry item the current gates let through. The rarity buttons
    are passed empty on purpose: this tab lists every tier together."""
    q = page._items_search.text().strip()
    cls = getattr(page, "_items_class", "")
    types = getattr(page, "_items_type_filter", set())
    only = getattr(page, "_items_only", False)
    rating = getattr(page, "_items_rating", "")
    out = []
    for it in idata.items():
        if (it.get("type") or "") not in _SLOT:
            continue
        if page._items_match(it["id"], q, "Accessory", cls, types, only,
                             (), rating):
            out.append({**it, "_stats": _stats(it),
                        "_level": support.table_level(it)})
    out.sort(key=lambda it: (
        _SLOT_ORDER.index(_SLOT[it["type"]]),
        -it["_level"],
        -support.rarity_rank(it.get("rarity") or ""),
        (it.get("name") or it["id"]).lower()))
    return out


def _columns(rows: list[dict]) -> list[str]:
    """The stat columns the visible pieces need, the rated four first."""
    seen: set[str] = set()
    for r in rows:
        seen |= set(r["_stats"])
    head = [s for s in _STAT_ORDER if s in seen]
    return head + sorted(seen - set(head))


class _JewelryModel(QtCore.QAbstractTableModel):
    """Rows are piece dicts with a section break before each slot group.
    Column 0 is the item cell, column 1 the LEVEL cell, then one stat column
    each."""

    ROW_ROLE = QtCore.Qt.UserRole + 1
    SECTION_ROLE = QtCore.Qt.UserRole + 2

    def __init__(self):
        super().__init__()
        self._entries: list[dict] = []
        self._columns: list[str] = []

    def rowCount(self, parent=QtCore.QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._entries)

    def columnCount(self, parent=QtCore.QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else 2 + len(self._columns)

    def is_section(self, row: int) -> bool:
        return bool(self._entries[row].get("@section"))

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid():
            return None
        entry = self._entries[index.row()]
        if entry.get("@section"):
            if role == self.SECTION_ROLE:
                return entry["title"]
            return None
        if role == self.ROW_ROLE:
            return entry
        if role == self.SECTION_ROLE:
            return None
        if role == QtCore.Qt.ToolTipRole:
            return entry.get("name") or entry["id"]
        if role == QtCore.Qt.DisplayRole:
            if index.column() == 1:
                return f"L{entry['_level']}"
            if index.column() >= 2:
                value = entry["_stats"].get(
                    self._columns[index.column() - 2])
                return "" if value is None else f"{value:g}"
        return None

    def set_rows(self, rows: list[dict], columns: list[str]) -> None:
        """Store the rows (already grouped by slot in `_rows`) and insert one
        section break before each slot group."""
        entries: list[dict] = []
        prev = None
        band = 0
        for r in rows:
            key = _SLOT[r["type"]]
            if key != prev:
                group = sum(1 for x in rows if _SLOT[x["type"]] == key)
                entries.append({"@section": True,
                                "title": f"{key.upper()} · {group}"})
                prev = key
                band = 0
            entries.append({**r, "_band": bool(band % 2)})
            band += 1
        self.beginResetModel()
        self._columns = list(columns)
        self._entries = entries
        self.endResetModel()

    def row_entry(self, row: int) -> dict:
        return self._entries[row]


class _JewelryDelegate(QtWidgets.QStyledItemDelegate):
    """Paints the Jewelry row: icon + rarity-coloured name, the level text,
    and one signed stat chip per column."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._icons: dict[tuple[str, str], QtGui.QPixmap] = {}

    @staticmethod
    def _font(px: int, weight=QtGui.QFont.Normal,
              mono: bool = False) -> QtGui.QFont:
        f = QtGui.QFont(theme.MONO_FONT if mono else theme.UI_FONT)
        f.setPixelSize(px)
        f.setWeight(weight)
        return f

    def _icon(self, row: dict) -> QtGui.QPixmap:
        key = (row["id"], row.get("rarity") or "")
        pm = self._icons.get(key)
        if pm is None:
            pm = icons.tile("item", row["id"], ICON,
                            theme.rarity_color(row.get("rarity") or ""))
            self._icons[key] = pm
        return pm

    def paint(self, painter, option, index):
        sec = index.data(_JewelryModel.SECTION_ROLE)
        if sec is not None:
            self._paint_section(painter, option.rect, sec)
            return
        row = index.data(_JewelryModel.ROW_ROLE)
        if row is None:
            return
        band = option.rect.adjusted(0, 0, 0, -ROW_GAP)
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        if row.get("_band"):
            painter.fillRect(band, QtGui.QColor(theme.with_alpha(theme.TEXT, 10)))
        col = index.column()
        if col == 0:
            self._paint_item(painter, band, row)
        elif col == 1:
            self._paint_level(painter, band, index)
        else:
            self._paint_stat(painter, band, index)
        painter.restore()

    def _paint_section(self, painter, rect, text) -> None:
        f = self._font(HEAD_PX, QtGui.QFont.Bold, mono=True)
        f.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 1)
        painter.setFont(f)
        painter.setPen(QtGui.QColor(theme.MUTED))
        painter.drawText(rect.adjusted(0, 8, 0, 0),
                         QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, text)

    def _paint_item(self, painter, rect, row) -> None:
        painter.drawPixmap(rect.left(), rect.top(), self._icon(row))
        f = self._font(NAME_PX, QtGui.QFont.DemiBold)
        painter.setFont(f)
        painter.setPen(QtGui.QColor(
            theme.rarity_color(row.get("rarity") or "")))
        x = rect.left() + ICON + ICON_GAP
        avail = max(1, rect.right() - x - 1)
        name = row.get("name") or row["id"]
        fm = QtGui.QFontMetrics(f)
        if fm.horizontalAdvance(name) > avail:
            name = fm.elidedText(name, QtCore.Qt.ElideRight, avail)
        painter.drawText(QtCore.QRect(x, rect.top(), avail, rect.height()),
                         QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, name)

    def _paint_level(self, painter, rect, index) -> None:
        text = index.data(QtCore.Qt.DisplayRole) or ""
        painter.setFont(self._font(LEVEL_PX, mono=True))
        painter.setPen(QtGui.QColor(theme.DIM))
        painter.drawText(rect, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                         text)

    def _paint_stat(self, painter, rect, index) -> None:
        # the column carries the grid's 10px gap on its left; the chip is
        # centred in the space after it
        rect = rect.adjusted(COL_GAP, 0, 0, 0)
        text = index.data(QtCore.Qt.DisplayRole) or ""
        if not text:
            painter.setFont(self._font(CHIP_PX, mono=True))
            painter.setPen(QtGui.QColor(theme.DIM))
            painter.drawText(rect, QtCore.Qt.AlignCenter, "·")
            return
        negative = text.startswith("-")
        color = theme.DANGER if negative else theme.ACCENT
        shown = f"−{text[1:]}" if negative else f"+{text}"
        painter.setFont(self._font(CHIP_PX, QtGui.QFont.Bold, mono=True))
        painter.setPen(QtGui.QColor(theme.with_alpha(color, 90)))
        painter.setBrush(QtGui.QColor(theme.with_alpha(color, 25)))
        painter.drawRoundedRect(QtCore.QRect(rect), 3, 3)
        painter.setPen(QtGui.QColor(color))
        painter.drawText(rect, QtCore.Qt.AlignCenter, shown)


class _JewelryHeader(QtWidgets.QWidget):
    """The Jewelry header row, painted: the same 12px bold mono labels."""

    def __init__(self):
        super().__init__()
        self._item_w = 0
        self._level_w = 0
        self._stats: list[tuple[str, int]] = []   # (label, content width)
        self.setFixedHeight(HEAD_H)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                           QtWidgets.QSizePolicy.Fixed)

    def set_layout(self, item_w: int, level_w: int,
                   stats: list[tuple[str, int]]) -> None:
        self._item_w = item_w
        self._level_w = level_w
        self._stats = stats
        self.update()

    def paintEvent(self, ev):  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.TextAntialiasing)
        f = QtGui.QFont(theme.MONO_FONT)
        f.setPixelSize(HEAD_PX)
        f.setBold(True)
        f.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 1)
        painter.setFont(f)

        painter.setPen(QtGui.QColor(theme.MUTED))
        painter.drawText(QtCore.QRect(0, 0, self._item_w, HEAD_H),
                         QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                         "JEWELRY")
        x = self._item_w + COL_GAP
        painter.drawText(QtCore.QRect(x, 0, self._level_w, HEAD_H),
                         QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                         "LEVEL")
        x += self._level_w + COL_GAP
        for label, content_w in self._stats:
            painter.setPen(QtGui.QColor(theme.stat_color(label)))
            painter.drawText(QtCore.QRect(x, 0, content_w, HEAD_H),
                             QtCore.Qt.AlignHCenter | QtCore.Qt.AlignVCenter,
                             label)
            x += content_w + COL_GAP
        painter.end()


class JewelryTable(QtWidgets.QWidget):
    def __init__(self, page):
        super().__init__()
        self._page = page
        self._count = 0
        self._rows: list[dict] = []
        self._stats_now: list[str] = []
        self._fit_sig = None
        #: the picked Ring / Neck / Trinket slot (item type), "" = every slot
        self._slot = ""
        self._slot_chips: dict[str, C.FilterChip] = {}

        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self._header = _JewelryHeader()
        self._model = _JewelryModel()
        self._table = QtWidgets.QTableView()
        self._table.setObjectName("JewelryTable")
        self._table.setModel(self._model)
        self._table.setItemDelegate(_JewelryDelegate(self._table))
        self._table.setShowGrid(False)
        self._table.setWordWrap(False)
        self._table.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._table.setSelectionMode(
            QtWidgets.QAbstractItemView.NoSelection)
        self._table.setEditTriggers(
            QtWidgets.QAbstractItemView.NoEditTriggers)
        self._table.setFocusPolicy(QtCore.Qt.NoFocus)
        self._table.setHorizontalScrollMode(
            QtWidgets.QAbstractItemView.ScrollPerPixel)
        self._table.setVerticalScrollMode(
            QtWidgets.QAbstractItemView.ScrollPerPixel)
        # scroll sideways on narrow windows instead of clipping columns
        self._table.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self._table.horizontalHeader().setVisible(False)
        self._table.verticalHeader().setVisible(False)
        self._table.verticalHeader().setDefaultSectionSize(PITCH)
        self._table.setStyleSheet(
            "QTableView { background: transparent; border: 0; outline: none; }"
            "QTableView::item { border: 0; }")
        self._table.clicked.connect(self._on_cell_clicked)
        self._table.installEventFilter(self)
        # the viewport decides how many columns fit, and it resizes a beat
        # after the table; wait for its width, not the old one
        self._table.viewport().installEventFilter(self)

        self._empty = QtWidgets.QLabel("No jewelry matches the current filters.")
        self._empty.setObjectName("Mono")
        self._empty.setAlignment(QtCore.Qt.AlignCenter)
        self._empty.setStyleSheet(
            f'color:{theme.MUTED};font-family:"{theme.MONO_FONT}", '
            f'"Consolas", monospace;font-size:12px;padding:40px 0;')

        # the tab's own Ring / Neck / Trinket chips: a small, local filter
        # row right above the table, so the Jewelry tab never depends on the
        # shared gear-type chip row
        self._chips_row = QtWidgets.QWidget()
        chips_lay = QtWidgets.QHBoxLayout(self._chips_row)
        chips_lay.setContentsMargins(0, 0, 0, 0)
        chips_lay.setSpacing(6)
        for typ in ("GearFinger", "GearNeck", "GearTrinket"):
            chip = C.FilterChip(support.slot_label(typ), checked=False,
                                parent=self._chips_row)
            chip.toggled.connect(
                lambda on, t=typ: self._toggle_slot(t, on))
            chips_lay.addWidget(chip)
            self._slot_chips[typ] = chip
        chips_lay.addStretch(1)

        body = QtWidgets.QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(HEAD_GAP)
        # the page hosts the chip row in its filter panel (under the quick
        # tabs, above the Rarity / Clear all row), so Clear all stays after
        # every filter; a table built without a page keeps it in its body
        host = getattr(page, "_items_quick_body", None)
        host_lay = host.layout() if host is not None else None
        if host_lay is not None:
            host_lay.addWidget(self._chips_row)
            self._chips_row.hide()
            self._chips_row_hosted = True
        else:
            self._chips_row_hosted = False
            body.addWidget(self._chips_row)
        body.addWidget(self._header)
        body.addWidget(self._table, 1)
        body.addWidget(self._empty, 1)
        v.addLayout(body, 1)

        self.refresh()

    # --- public ------------------------------------------------------------#

    def row_count(self) -> int:
        """How many pieces the last build listed (the count tag reads it)."""
        return self._count

    def reset_filters(self) -> None:
        """Drop the Ring / Neck / Trinket pick (a tab switch or Clear all)."""
        if not self._slot:
            return
        self._slot = ""
        for chip in self._slot_chips.values():
            chip.set_checked_silent(False)

    def _toggle_slot(self, typ: str, on: bool) -> None:
        """A Ring / Neck / Trinket chip toggled: single-select, and
        re-clicking the lit chip clears it (every slot shows again)."""
        if on:
            self._slot = typ
            for other, chip in self._slot_chips.items():
                if other != typ and chip.isChecked():
                    chip.set_checked_silent(False)
        elif self._slot == typ:
            self._slot = ""
        else:
            return
        self.refresh()
        # the count tag above the list follows the table, like every filter
        hdr = getattr(self._page, "_items_search_header", None)
        if hdr is not None and hasattr(hdr, "set_tag"):
            hdr.set_tag(f"ITEMS {self._count}")

    def refresh(self) -> None:
        """Rebuild the rows from the page's live filters."""
        base = _rows(self._page)
        # the chip counts ignore the slot pick (like the shared type chips):
        # each count is how many pieces clicking that chip would show
        counts = {typ: 0 for typ in _SLOT}
        for r in base:
            counts[r["type"]] = counts.get(r["type"], 0) + 1
        for typ, chip in self._slot_chips.items():
            chip.setText(f"{support.slot_label(typ)} · {counts.get(typ, 0)}")
        rows = ([r for r in base if r["type"] == self._slot]
                if self._slot else base)
        cols = _columns(rows)
        self._rows = rows
        self._stats_now = cols
        self._count = len(rows)
        self._model.set_rows(rows, cols)
        self._apply_sections()
        if rows and self.isVisible():
            self._fit_columns()
        self._header.setVisible(bool(rows))
        self._table.setVisible(bool(rows))
        self._empty.setVisible(not rows)

    def _apply_sections(self) -> None:
        """Span each section break across the row, so it paints as one
        full-width slot title."""
        tb = self._table
        tb.clearSpans()
        for r in range(self._model.rowCount()):
            if self._model.is_section(r):
                tb.setSpan(r, 0, 1, self._model.columnCount())
                tb.verticalHeader().resizeSection(r, SECTION_H)
            else:
                tb.verticalHeader().resizeSection(r, PITCH)

    def _on_cell_clicked(self, index) -> None:
        if index.column() != 0:
            return
        row = index.data(_JewelryModel.ROW_ROLE)
        if row is not None and self._page is not None \
                and hasattr(self._page, "_items_show_id"):
            self._page._items_show_id(row["id"])

    # --- geometry ----------------------------------------------------------#

    @staticmethod
    def _text_width(text: str, px: int,
                    weight=QtGui.QFont.Normal, mono: bool = True) -> int:
        f = QtGui.QFont(theme.MONO_FONT if mono else theme.UI_FONT)
        f.setPixelSize(px)
        f.setWeight(weight)
        return QtGui.QFontMetrics(f).horizontalAdvance(text)

    def _header_width(self, text: str) -> int:
        """The 12px bold mono header label's own width, letter spacing and
        all: a header word is never clipped."""
        f = QtGui.QFont(theme.MONO_FONT)
        f.setPixelSize(HEAD_PX)
        f.setBold(True)
        f.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 1)
        return QtGui.QFontMetrics(f).horizontalAdvance(text)

    def _item_width(self, rows: list[dict]) -> int:
        widest = max((self._text_width(r.get("name") or r["id"], NAME_PX,
                                       QtGui.QFont.DemiBold, mono=False)
                      for r in rows), default=0)
        return ICON + ICON_GAP + widest + ICON_GAP

    def _item_min_width(self) -> int:
        return ICON + ICON_GAP + MIN_NAME_W + ICON_GAP

    def _level_width(self, rows: list[dict]) -> int:
        widest = max((self._text_width(f"L{r['_level']}", LEVEL_PX)
                      for r in rows), default=0)
        return max(self._header_width("LEVEL"), widest)

    def _chip_width(self, rows: list[dict], stat: str) -> int:
        """The widest chip in the column (text + the chip's 12px padding)."""
        widest = 0
        for r in rows:
            v = r["_stats"].get(stat)
            if v is None:
                continue
            text = f"+{v:g}" if v > 0 else f"−{abs(v):g}"
            widest = max(widest, self._text_width(text, CHIP_PX,
                                                  QtGui.QFont.Bold))
        return widest + 12

    def _stat_width(self, rows: list[dict], stat: str) -> int:
        return max(self._chip_width(rows, stat),
                   self._header_width(stat) + HEAD_PAD,
                   self._text_width("·", CHIP_PX))

    def _fit_columns(self, force: bool = False) -> None:
        """Set the item cell, the LEVEL cell and the stat columns to their
        own widths. A fit that computes the same widths as the last one is a
        no-op, so a resize storm never repaints the table a second time.
        While hidden this is a no-op: the Show handler in eventFilter fits
        against the width the table really has."""
        if not self.isVisible():
            return
        width_hint = self._table.viewport().width()
        if not self._table.isVisible() or width_hint < 100:
            self._table.horizontalScrollBar().setValue(0)
        rows = self._rows
        item_w = self._item_width(rows)
        level_w = self._level_width(rows)
        wanted = {s: self._stat_width(rows, s) for s in self._stats_now}
        floor = {s: max(self._chip_width(rows, s),
                        self._header_width(s) + HEAD_PAD)
                 for s in self._stats_now}
        order = sorted(self._stats_now,
                       key=lambda s: wanted[s] - floor[s], reverse=True)
        # when the columns do not fit the viewport, the item cell gives up
        # width first (down to its minimum, then elides the name); the stat
        # columns give up only their slack over their floor. Whatever still
        # will not fit scrolls sideways, so no header or chip is ever cut.
        item = item_w
        widths = dict(wanted)
        total = item + COL_GAP + level_w \
            + sum(COL_GAP + widths[s] for s in self._stats_now)
        if width_hint >= 100 and total > width_hint:
            item_min = self._item_min_width()
            if item > item_min:
                take = min(item - item_min, total - width_hint)
                item -= take
                total -= take
            for s in order:
                if total <= width_hint:
                    break
                room = widths[s] - floor.get(s, widths[s])
                if room <= 0:
                    continue
                take = min(room, total - width_hint)
                widths[s] -= take
                total -= take
        stats = [(s, widths[s]) for s in self._stats_now]
        sig = (item, level_w, tuple(stats))
        if sig == self._fit_sig:
            return
        self._fit_sig = sig
        self._table.setColumnWidth(0, item)
        self._table.setColumnWidth(1, COL_GAP + level_w)
        for c, (stat, w) in enumerate(stats, start=2):
            self._table.setColumnWidth(c, COL_GAP + w)
        self._header.set_layout(item, level_w, stats)

    def eventFilter(self, obj, ev):  # noqa: N802
        if obj is self._table or obj is self._table.viewport():
            if ev.type() == QtCore.QEvent.Resize:
                self._fit_columns()
            elif ev.type() == QtCore.QEvent.Show:
                # the tab may have been built while hidden, at a fallback
                # width; fit against the width it really has
                self._fit_columns(force=True)
        return False
