"""The Gear page's Armor Table tab: every armor piece in one sortable table.

A SECOND armor view beside the tile grid, which stays exactly as it is. The
tab is one of the Gear page's Quick tabs and takes the page's own search box
and class / type (slot) / rating chips, exactly as the Jewelry tab does; it
carries no search box, picker or count of its own.

The row is the Jewelry table's row, reproduced by measurement: the same 26px
icon tile and 8px gap, the same 12px rarity-coloured name, the same 13px
signed stat chips, the same 12px mono header with letter spacing, and the same
4px gap between 26px rows.

The item cell holds the icon and the name, like the Jewelry table's item
cell holds its own. No slot column, no tier column. An unreleased piece
(`idata.item_unreleased`) carries an UNRELEASED tag beside its name.

Ten stat columns: Armor, Vita, Strength, Dexterity, Intellect, Faith,
Fervor, Crit, ArPen and MaPen. The data's own labels for the ratings are the short
ones: "Crit" is Critical, "Vita" is Vitality, "ArPen" is Armor
Penetration and "MaPen" is Magic Penetration - the same short names
`support.STAT_SHORT` gives them, and the Jewelry table uses. Penetration is
a per-item stat here, not a derived total: a piece carries it or it does
not, and a piece that does not shows the table's empty dot, never a zero.

The rows come from the catalog the armor list reads (`idata.items()`), with
the same list gates, read in ONE pass and cached. A model + delegate paints
only the visible rows, so all 760 pieces are ready before the tab is shown.
"""
from __future__ import annotations

from collections import Counter
from functools import lru_cache

from PySide6 import QtCore, QtGui, QtWidgets

from ... import components as C
from ... import theme
from ....data import icons
from ....data import items as idata
from ..tile_delegate import paint_accent_header
from . import support
from . import table_layout

#: Every armor stat, in the order the table shows it. The labels are the ones
#: `support.stat_map` returns, i.e. the data's own names ("Crit" is Critical,
#: "ArPen" is Armor Penetration, "MaPen" is Magic Penetration). The ratings
#: follow the Jewelry table's own order (Fervor, Crit, ArPen, MaPen, Vita).
_STAT_COLUMNS = ("Armor", "Vita", "Strength", "Dexterity", "Intellect",
                 "Faith", "Fervor", "Crit", "ArPen", "MaPen")

#: Short header words for the long stat names. The columns stay next to their
#: chips, so the header must not spread the table wide.
SHORT_HEADERS = {"Strength": "Str", "Dexterity": "Dex", "Intellect": "Int",
                 "Faith": "Fai"}

# --- the Jewelry table's measured row/header metrics -----------------------#
ICON = 26          # IconTile(26)
ICON_GAP = 8       # the row layout's spacing
NAME_PX = 14       # name button font-size
CHIP_PX = 13       # support.chip_style(size=13)
HEAD_PX = 12       # header label font-size
ROW_H = 26         # the Jewelry row's own height
ROW_GAP = 4        # the grid's vertical spacing between rows
PITCH = ROW_H + ROW_GAP   # rows sit 30px apart, exactly as there
HEAD_H = 14        # the header labels' own height
HEAD_GAP = 4       # the grid's vertical spacing under the header
COL_GAP = 10       # the grid's horizontal spacing between columns
HEAD_PAD = 6       # breathing room around a short header word

#: The UNRELEASED tag drawn beside an unreleased piece's name.
UNRELEASED_TEXT = "UNRELEASED"
TAG_PX = 8
TAG_GAP = 6
TAG_PAD = 4

#: The name button's own box inside the 26px row: 4px down, 18px tall, so the
#: text baseline is the Jewelry row's (the button is centred in the row).
NAME_TOP = 4
NAME_H = 18

#: The width the Jewelry table gives the stat columns it shares with this one.
#: A wider chip still grows its column: no value is ever clipped.
JEWELRY_STAT_W = {"Vita": 34, "Crit": 34}

#: How far below a stat's own chip-and-header width its column may go when
#: the columns will not fit the viewport. A column never goes below the
#: widest chip it must hold.
MIN_STAT_W = {"Armor": 39, "Strength": 32, "Dexterity": 32, "Intellect": 32}

#: The narrowest the item-name cell may get: the icon, its gaps and a short
#: piece of the name. A narrower window elides the name there (full name in
#: the tooltip) before any stat column loses its header or chip.
MIN_NAME_W = 64

#: The default sort, on load and after every rebuild no header click has
#: changed: by Armor, highest first; equal Armor falls back to the item
#: name, A to Z. The table NEVER sorts by name alone after it loads — junk
#: pieces with no Armor value sit at the bottom, not the top.
DEFAULT_SORT_KEY = "Armor"
DEFAULT_SORT_REV = True        # True = the marker points down = high first
LEVEL_SORT_KEY = "level"


def _level_value(row: dict) -> float:
    """A row's level as a number for sorting: the piece level as loaded
    (`item_fixed_level or level`), blank levels count as 0 (they sink in
    level order, never crash it)."""
    try:
        return float(row.get("level"))
    except (TypeError, ValueError):
        return 0.0


def _name_font() -> QtGui.QFont:
    """The item-name font: the same face the row paints."""
    f = QtGui.QFont(theme.UI_FONT)
    f.setPixelSize(NAME_PX)
    f.setWeight(QtGui.QFont.DemiBold)
    return f


@lru_cache(maxsize=4096)
def _wrapped_lines(text: str, avail: int) -> int:
    """How many lines `text` needs when wrapped into `avail` pixels."""
    if avail <= 0:
        return 1
    fm = QtGui.QFontMetrics(_name_font())
    if fm.horizontalAdvance(text) <= avail:
        return 1
    rect = fm.boundingRect(
        QtCore.QRect(0, 0, avail, 10000),
        QtCore.Qt.TextWordWrap | QtCore.Qt.TextWrapAnywhere, text)
    return max(1, (rect.height() + fm.lineSpacing() - 1) // fm.lineSpacing())


def _name_avail(item_w: int, row: dict) -> int:
    """The width the name wraps inside for an item column `item_w` wide."""
    tag_w = 0
    if idata.item_unreleased(row["id"]):
        tag_w = int(_tag_width()) + TAG_GAP
    return max(1, item_w - ICON - ICON_GAP - 1 - tag_w)


def _name_text_height(row: dict, item_w: int) -> int:
    """The name's drawn height: one line's box or the wrapped line count."""
    fm = QtGui.QFontMetrics(_name_font())
    lines = _wrapped_lines(row["name"], _name_avail(item_w, row))
    return max(NAME_H, lines * fm.lineSpacing())


def _row_height(row: dict, item_w: int) -> int:
    """A data row's full pitch: the band holding the wrapped name + gap."""
    text_h = _name_text_height(row, item_w)
    band = max(ROW_H, NAME_TOP + text_h + 2)
    return band + ROW_GAP


def _tag_font() -> QtGui.QFont:
    f = QtGui.QFont(theme.MONO_FONT)
    f.setPixelSize(TAG_PX)
    f.setBold(True)
    return f


@lru_cache(maxsize=1)
def _tag_width() -> int:
    """Width of the UNRELEASED tag plate, padding included."""
    return QtGui.QFontMetrics(_tag_font()).horizontalAdvance(UNRELEASED_TEXT)         + 2 * TAG_PAD


def _fit_widths(item_w: int, wanted: dict[str, int],
                minw: dict[str, int], viewport_w: int,
                order: list[str], gap: int,
                item_min: int = 0) -> tuple[int, dict[str, int]]:
    """The item width and `wanted` stat widths, shrunk to fit `viewport_w`.

    The item cell gives up width first, down to `item_min`; the name elides
    there (with the full name in the tooltip). Next the stat columns give up
    their slack in `order` - widest slack first - down to their minimums
    (widest chip and a whole header). Whatever still will not fit stays as
    it is: a sideways scroll beats a cut header or chip.
    """
    item = item_w
    widths = dict(wanted)
    total = item + sum(widths[s] + gap for s in order)
    if total <= viewport_w or viewport_w <= 0:
        return item, widths
    if item > item_min:
        take = min(item - item_min, total - viewport_w)
        item -= take
        total -= take
    for s in order:
        if total <= viewport_w:
            break
        room = widths[s] - minw.get(s, widths[s])
        if room <= 0:
            continue
        take = min(room, total - viewport_w)
        widths[s] -= take
        total -= take
    return item, widths


@lru_cache(maxsize=1)
def armor_rows() -> tuple[dict, ...]:
    """Every listable armor piece, with its stats, read in one pass.

    Same loader and cache as the armor tile list (`idata.items()`), same list
    gates, and the same `stat_map` helper the Jewelry table reads. Cached: a
    second open costs a filter and a sort only.
    """
    out: list[dict] = []
    for it in idata.items():
        if idata.category(it.get("type")) != "Armor":
            continue
        if support.is_hidden_shop_item(it) or not support.is_listable_item(it):
            continue
        iid = it["id"]
        out.append({
            "id": iid,
            "name": it.get("name") or iid,
            "slot": it.get("type") or "",
            "rarity": idata.item_display_rarity(iid),
            "level": support.table_level(it),
            "stats": support.stat_map(it),
        })
    return tuple(out)


def stat_columns(rows) -> list[str]:
    """The nine armor stat columns the loaded data actually carries."""
    seen: set[str] = set()
    for r in rows:
        seen |= set(r["stats"])
    return [s for s in _STAT_COLUMNS if s in seen]


def page_rows(page) -> list[dict]:
    """The armor pieces the page's live search and chips let through.

    The SAME gates the tile list uses: the shared search box, the class and
    Only chips, the type (slot) chips, the rating chips and the Rarity buttons:
    Rare + Epic shows only those two tiers; the Jewelry tab still lists every tier at once.
    """
    rows = list(armor_rows())
    match = getattr(page, "_items_match", None)
    if match is None:
        return rows
    q = page._items_search.text().strip()
    cls = getattr(page, "_items_class", "")
    types = getattr(page, "_items_type_filter", set())
    only = getattr(page, "_items_only", False)
    rating = getattr(page, "_items_rating", "")
    rarities = getattr(page, "_items_rarity_filter", ()) if page is not None else ()
    return [r for r in rows
            if match(r["id"], q, "Armor", cls, types, only, rarities, rating)]


def _group_key(row: dict) -> str:
    """The section a row belongs to: the unreleased group, else its slot."""
    if idata.item_unreleased(row["id"]):
        return support.UNRELEASED_TYPE
    return row.get("slot") or ""


def _section_title(key: str, n: int) -> str:
    if key == support.UNRELEASED_TYPE:
        return f"{support.UNRELEASED_HEADER} · {n}"
    return support.type_header_label(key, n)


def _class_segments(rows: list[dict]) -> tuple:
    """Per-class counts for a slot group's header line (same shape as the
    Armor tile tab's section bars)."""
    cnt: Counter = Counter()
    for r in rows:
        cls = (idata.item(r["id"]) or {}).get("classes")
        if cls:
            cnt.update(cls)
        else:
            cnt[""] += 1
    out = []
    for c in idata.gear_classes():
        n = cnt.get(c, 0)
        if n:
            out.append((idata.class_label(c), theme.class_color(c), n))
    if out and cnt.get("", 0):
        out.append(("Universal", theme.MUTED, cnt[""]))
    return tuple(out)


class _ArmorModel(QtCore.QAbstractTableModel):
    """Rows are piece dicts with a section break before each slot group and
    the UNRELEASED group; column 0 is the item cell, then one per stat."""

    ROW_ROLE = QtCore.Qt.UserRole + 1
    SECTION_ROLE = QtCore.Qt.UserRole + 2

    def __init__(self, columns: list[str]):
        super().__init__()
        self._rows: list[dict] = []
        self._entries: list[dict] = []
        self._columns = list(columns)

    def rowCount(self, parent=QtCore.QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._entries)

    def columnCount(self, parent=QtCore.QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else 1 + len(self._columns)

    def is_section(self, row: int) -> bool:
        return bool(self._entries[row].get("@section"))

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid():
            return None
        entry = self._entries[index.row()]
        if entry.get("@section"):
            if role == self.SECTION_ROLE:
                return entry["title"], entry["segs"]
            return None
        if role == self.ROW_ROLE:
            return entry
        if role == self.SECTION_ROLE:
            return None
        if role == QtCore.Qt.ToolTipRole:
            if idata.item_unreleased(entry["id"]):
                return f"{entry['name']} — {support.UNRELEASED_TIP}"
            return entry["name"]
        if role == QtCore.Qt.DisplayRole and index.column() > 0:
            value = entry["stats"].get(self._columns[index.column() - 1])
            return "" if value is None else f"{value:g}"
        return None

    def set_rows(self, rows: list[dict]) -> None:
        """Store the rows (already grouped by `_sorted`) and insert one
        section break before each new group."""
        counts: Counter = Counter(_group_key(r) for r in rows)
        entries: list[dict] = []
        prev = None
        for r in rows:
            key = _group_key(r)
            if key != prev:
                group = [x for x in rows if _group_key(x) == key]
                entries.append({"@section": True,
                                "title": _section_title(key, counts[key]),
                                "segs": _class_segments(group)})
                prev = key
            entries.append(r)
        self.beginResetModel()
        self._rows = rows
        self._entries = entries
        self.endResetModel()


class _ArmorDelegate(QtWidgets.QStyledItemDelegate):
    """Paints the Jewelry table's row with the same fonts, gaps and chips."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._icons: dict[tuple[str, str], QtGui.QPixmap] = {}

    @staticmethod
    def _font(px: int, weight=QtGui.QFont.Normal,
              mono: bool = False) -> QtGui.QFont:
        """The Jewelry row's fonts: chips are mono, the name is the app's UI
        font at weight 600, the chips at weight 700."""
        f = QtGui.QFont(theme.MONO_FONT if mono else theme.UI_FONT)
        f.setPixelSize(px)
        f.setWeight(weight)
        return f

    def _icon(self, row: dict) -> QtGui.QPixmap:
        key = (row["id"], row["rarity"])
        pm = self._icons.get(key)
        if pm is None:
            pm = icons.tile("item", row["id"], ICON,
                            theme.rarity_color(row["rarity"]))
            self._icons[key] = pm
        return pm

    def paint(self, painter, option, index):
        sec = index.data(_ArmorModel.SECTION_ROLE)
        if sec is not None:
            paint_accent_header(painter, option, sec[0], sec[1])
            return
        row = index.data(_ArmorModel.ROW_ROLE)
        if row is None:
            return
        # The Jewelry grid spaces its rows 4px apart; a view has no spacing,
        # so the row paints its 26px band and leaves the gap under it.
        band = option.rect.adjusted(0, 0, 0, -ROW_GAP)
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        if index.row() % 2:
            painter.fillRect(band, QtGui.QColor(theme.with_alpha(theme.TEXT, 10)))
        if index.column() == 0:
            self._paint_item(painter, band, row)
        else:
            self._paint_stat(painter, band, index)
        painter.restore()

    def _paint_item(self, painter, rect, row) -> None:
        painter.drawPixmap(rect.left(), rect.top(), self._icon(row))
        name_font = _name_font()
        painter.setFont(name_font)
        painter.setPen(QtGui.QColor(theme.rarity_color(row["rarity"])))
        x = rect.left() + ICON + ICON_GAP
        tag_w = int(_tag_width()) if idata.item_unreleased(row["id"]) else 0
        avail = max(1, rect.right() - x - (tag_w + TAG_GAP if tag_w else 0))
        # wrap the name onto the next line when it cannot fit its cell
        text_h = _name_text_height(row, rect.width())
        box = QtCore.QRect(x, rect.top() + NAME_TOP, avail, text_h)
        painter.drawText(box,
                         QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter
                         | QtCore.Qt.TextWordWrap | QtCore.Qt.TextWrapAnywhere,
                         row["name"])
        if tag_w:
            tx = rect.right() - tag_w - 1
            plate = QtCore.QRect(tx, rect.top() + NAME_TOP, tag_w, NAME_H)
            painter.setFont(_tag_font())
            painter.setPen(QtGui.QColor(theme.with_alpha(theme.GOLD, 90)))
            painter.setBrush(QtGui.QColor(theme.with_alpha(theme.GOLD, 25)))
            painter.drawRoundedRect(plate, 3, 3)
            painter.setPen(QtGui.QColor(theme.GOLD))
            painter.drawText(plate, QtCore.Qt.AlignCenter, UNRELEASED_TEXT)

    def _paint_stat(self, painter, rect, index) -> None:
        # the column carries the grid's 10px gap on its left; the chip and its
        # header are centred in the space after it, so they line up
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
        font = self._font(CHIP_PX, QtGui.QFont.Bold, mono=True)
        painter.setFont(font)
        # the Jewelry chip is a QLabel as wide as its column and as tall as
        # the row (26): the same box, the same 3px radius, the same centre
        chip = QtCore.QRect(rect)
        painter.setPen(QtGui.QColor(theme.with_alpha(color, 90)))
        painter.setBrush(QtGui.QColor(theme.with_alpha(color, 25)))
        painter.drawRoundedRect(chip, 3, 3)
        painter.setPen(QtGui.QColor(color))
        painter.drawText(chip, QtCore.Qt.AlignCenter, shown)


class _ArmorHeader(QtWidgets.QWidget):
    """The Jewelry header row, painted: same 12px bold mono labels and marker,
    with each label a click target for its column's sort."""

    def __init__(self, on_click):
        super().__init__()
        self._click = on_click
        self._item_w = 0
        self._stats: list[tuple[str, int]] = []   # (label, content width)
        self._sort_key = DEFAULT_SORT_KEY
        self._sort_rev = DEFAULT_SORT_REV
        self.setFixedHeight(HEAD_H)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                           QtWidgets.QSizePolicy.Fixed)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setMouseTracking(True)

    def set_layout(self, item_w: int, stats: list[tuple[str, int]],
                   sort_key: str, rev: bool) -> None:
        self._item_w = item_w
        self._stats = stats
        self._sort_key = sort_key
        self._sort_rev = rev
        self.update()

    def _label(self, stat: str) -> str:
        """The short header word for the stat."""
        return SHORT_HEADERS.get(stat, stat)

    def _title(self, key: str, title: str, active_color: str) -> tuple[str, str]:
        """The header text (no sort marker: the sorted column is underlined)
        and its colour."""
        if key == self._sort_key:
            return title, theme.ACCENT_LIGHT
        return title, active_color

    def _item_title(self) -> str:
        """The item-cell header word: ARMOR by name, LEVEL under the level
        sort. The sorted header is underlined, not marked."""
        return "LEVEL" if self._sort_key == LEVEL_SORT_KEY else "ARMOR"

    def _item_color(self) -> str:
        if self._sort_key in ("name", LEVEL_SORT_KEY):
            return theme.ACCENT_LIGHT
        return theme.MUTED

    def titles(self) -> dict[str, str]:
        """The header text as drawn, for a quick check."""
        out = {"name": self._item_title()}
        for label, _w in self._stats:
            out[label] = self._title(label, self._label(label), "")[0]
        return out

    def paintEvent(self, ev):  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.TextAntialiasing)
        f = QtGui.QFont(theme.MONO_FONT)
        f.setPixelSize(HEAD_PX)
        f.setBold(True)
        f.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 1)
        painter.setFont(f)
        fm = painter.fontMetrics()
        accent = QtGui.QColor(theme.ACCENT_LIGHT)

        text, color = self._item_title(), self._item_color()
        painter.setPen(QtGui.QColor(color))
        painter.drawText(QtCore.QRect(0, 0, self._item_w, HEAD_H),
                         QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, text)
        if self._sort_key in ("name", LEVEL_SORT_KEY):
            tw = fm.horizontalAdvance(text)
            painter.fillRect(QtCore.QRect(0, HEAD_H - 2, tw, 2), accent)

        x = self._item_w
        for label, content_w in self._stats:
            x += COL_GAP
            text, color = self._title(label, self._label(label),
                                      theme.stat_color(label))
            painter.setPen(QtGui.QColor(color))
            painter.drawText(QtCore.QRect(x, 0, content_w, HEAD_H),
                             QtCore.Qt.AlignHCenter | QtCore.Qt.AlignVCenter,
                             text)
            if label == self._sort_key:
                tw = fm.horizontalAdvance(text)
                ux = x + (content_w - tw) // 2
                painter.fillRect(QtCore.QRect(ux, HEAD_H - 2, tw, 2), accent)
            x += content_w
        painter.end()

    def _stat_at(self, x: float):
        """The stat whose header owns pixel `x` (gap included), or None."""
        if x < self._item_w:
            return None
        col = self._item_w
        for label, content_w in self._stats:
            if col <= x < col + COL_GAP + content_w:
                return label
            col += COL_GAP + content_w
        return None

    def mouseMoveEvent(self, ev):  # noqa: N802
        x = ev.position().x()
        if x < self._item_w:
            mods = ev.modifiers()
            self.setToolTip("Level" if mods & QtCore.Qt.ShiftModifier else "")
        else:
            self.setToolTip("")
        super().mouseMoveEvent(ev)

    def mousePressEvent(self, ev):  # noqa: N802
        if ev.button() != QtCore.Qt.LeftButton:
            return
        x = ev.position().x()
        if x < self._item_w:
            # Shift+click on the item header sorts by level (no level
            # column exists); a plain click sorts by name. Both reverse
            # on a second click, like every other column.
            mods = ev.modifiers()
            self._click(LEVEL_SORT_KEY
                        if mods & QtCore.Qt.ShiftModifier else "name")
            return
        stat = self._stat_at(x)
        if stat is not None:
            self._click(stat)
            return


class ArmorTable(QtWidgets.QWidget):
    """The Armor Table tab: header + rows, the page's filters, the page's tag."""

    def __init__(self, page=None):
        super().__init__()
        self._page = page
        self._count = 0
        self._sort_key = DEFAULT_SORT_KEY
        self._sort_rev = DEFAULT_SORT_REV
        self._all_stats = stat_columns(armor_rows())
        # dev-only layout variant (table_layout): 0 = default (short header
        # words, columns hug their chips), 1 = detail card hidden,
        # 3 = collapsible detail card (the button lives in the page's search
        # header row).
        self._variant = 0
        self._detail_hidden = False
        self._log_last: tuple = ()
        #: the picked armor slot ("" = every slot)
        self._slot_filter = ""
        self._slot_chips: dict[str, C.FilterChip] = {}

        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self._header = _ArmorHeader(self.sort_by)

        self._model = _ArmorModel(self._all_stats)
        self._table = QtWidgets.QTableView()
        self._table.setObjectName("ArmorTable")
        self._table.setModel(self._model)
        self._table.setItemDelegate(_ArmorDelegate(self._table))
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
            f"QTableView::item {{ border: 0; }}")
        self._table.clicked.connect(self._on_cell_clicked)
        self._table.installEventFilter(self)
        # the viewport is what actually decides how many columns fit, and it
        # resizes a beat after the table; wait for that width, not the old one
        self._table.viewport().installEventFilter(self)

        self._empty = QtWidgets.QLabel("")
        self._empty.setObjectName("Mono")
        self._empty.setAlignment(QtCore.Qt.AlignCenter)
        self._empty.setStyleSheet(
            f'color:{theme.MUTED};font-family:"{theme.MONO_FONT}", '
            f'"Consolas", monospace;font-size:12px;padding:40px 0;')

        # the tab's own slot chips (Back, Chest, ...): a local filter row
        # right above the table, so Armor never depends on the shared
        # gear-type chip row
        self._chips_row = QtWidgets.QWidget()
        chips_lay = support.FlowLayout(self._chips_row)
        chips_lay.setContentsMargins(0, 0, 0, 0)
        for slot in sorted({r["slot"] for r in armor_rows() if r.get("slot")}):
            chip = C.FilterChip(support.family_label(slot), checked=False,
                                parent=self._chips_row)
            chip.toggled.connect(
                lambda on, s=slot: self._toggle_slot(s, on))
            chips_lay.addWidget(chip)
            self._slot_chips[slot] = chip

        # header + rows, 4px apart, exactly the Jewelry grid's spacing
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

        self._item_w_now = None
        self.refresh()                      # hidden: rows only, no fit (see refresh)
        self._seed_header()
        self._item_w_now = self._item_width()
        self._apply_row_heights()

    def _seed_header(self) -> None:
        """Give the header its labels before the first show, without painting
        the table: the header is a plain widget, it can hold the widths
        while hidden. The table itself waits for its Show (see refresh)."""
        item_w = self._item_width()
        wanted = {s: self._stat_width(s)
                  for s in self._all_stats}
        stats = [(s, wanted[s]) for s in self._all_stats]
        self._header.set_layout(item_w, stats, self._sort_key,
                                self._sort_rev)

    # --- public ------------------------------------------------------------#

    def row_count(self) -> int:
        """How many pieces the last build listed."""
        return self._count

    def reset_filters(self) -> None:
        """Drop the slot chip pick (a tab switch or Clear all)."""
        if not self._slot_filter:
            return
        self._slot_filter = ""
        for chip in self._slot_chips.values():
            chip.set_checked_silent(False)

    def _toggle_slot(self, slot: str, on: bool) -> None:
        """A slot chip toggled: single-select, and re-clicking the lit chip
        clears it (every slot shows again)."""
        if on:
            self._slot_filter = slot
            for other, chip in self._slot_chips.items():
                if other != slot and chip.isChecked():
                    chip.set_checked_silent(False)
        elif self._slot_filter == slot:
            self._slot_filter = ""
        else:
            return
        self.refresh()
        # the count tag above the list follows the table, like every filter
        hdr = getattr(self._page, "_items_search_header", None)
        if hdr is not None and hasattr(hdr, "set_tag"):
            hdr.set_tag(f"ITEMS {self._count}")

    def sort_by(self, key: str) -> None:
        """A header click: sort by ``key``; the same key again reverses it.

        A new key starts at its natural direction: Armor and level start
        high-first (the default order), every other stat starts
        low-first, name starts A to Z. The same key
        clicked again reverses. `key` may be "name" (plain click on the
        item header), "level" (Shift+click, no column) or a stat label."""
        if key == self._sort_key:
            self._sort_rev = not self._sort_rev
        else:
            self._sort_key = key
            self._sort_rev = key in (DEFAULT_SORT_KEY, LEVEL_SORT_KEY)
        self.refresh()
        if not self.isVisible():
            # a sort picked while the table is hidden (a unit test, or any
            # caller before the first show): keep the header's marker in
            # step without painting the table — `_fit_columns` itself is a
            # no-op while hidden, and its Show will fit for real.
            self._seed_header()


    def refresh(self) -> None:
        """Rebuild the rows from the cached data and the page's live filters.

        Keeps the picked sort, so the tab keeps it while it stays open.
        While the table is hidden it rebuilds the rows but skips the fit:
        `_fit_columns` reads the viewport width, and a hidden table's
        width is a placeholder that changes the moment it is shown. The
        fit runs on Show (see eventFilter), so the first paint of the
        shown table already has the correct column widths — no second
        fit, no second paint."""
        all_rows = armor_rows()
        base = page_rows(self._page)
        # the chip counts ignore the slot pick (like the shared type chips):
        # each count is how many pieces clicking that chip would show
        counts = {slot: 0 for slot in self._slot_chips}
        for r in base:
            counts[r["slot"]] = counts.get(r["slot"], 0) + 1
        for slot, chip in self._slot_chips.items():
            chip.setText(
                f"{support.family_label(slot)} · {counts.get(slot, 0)}")
        if self._slot_filter:
            base = [r for r in base if r["slot"] == self._slot_filter]
        rows = self._sorted(base)
        self._count = len(rows)
        if self.isVisible():
            self._fit_columns()
        self._model.set_rows(rows)
        self._apply_sections()
        self._table.setVisible(bool(rows))
        if not all_rows:
            self._empty.setText("No armor data is loaded.")
        elif not rows:
            self._empty.setText("No armor matches the current filters.")
        self._empty.setVisible(not rows)

    def _apply_sections(self) -> None:
        """Span each section break across the row and give it the tile tab's
        header height, so it paints as a full-width accent bar."""
        tb = self._table
        tb.clearSpans()
        for r in range(self._model.rowCount()):
            if not self._model.is_section(r):
                continue
            title, segs = self._model.data(
                self._model.index(r, 0), _ArmorModel.SECTION_ROLE)
            tb.setSpan(r, 0, 1, self._model.columnCount())
            tb.verticalHeader().resizeSection(
                r, support.HEADER_H
                + (support.HEADER_EXTRA_CLASS if segs else 0) + 4)
        self._apply_row_heights()

    def _apply_row_heights(self) -> None:
        """Give every data row the height its wrapped item name needs."""
        item_w = getattr(self, "_item_w_now", None)
        if item_w is None:
            return
        tb = self._table
        m = self._model
        for r in range(m.rowCount()):
            if m.is_section(r):
                continue
            row = m.data(m.index(r, 0), m.ROW_ROLE)
            if row is None:
                continue
            tb.verticalHeader().resizeSection(r, _row_height(row, item_w))

    # --- sort --------------------------------------------------------------#

    def _on_cell_clicked(self, index) -> None:
        row = index.data(_ArmorModel.ROW_ROLE) if index.column() == 0 else None
        if row is not None and self._page is not None \
                and hasattr(self._page, "_items_show_id"):
            self._page._items_show_id(row["id"])

    def _sorted(self, rows: list[dict]) -> list[dict]:
        """Rows in the picked order, grouped by slot like the Armor tile
        tab: slots alphabetically (Back, Chest, Feet, Hands, Head, Legs,
        Shoulders, Waist), then the UNRELEASED group. The picked sort key
        orders the rows INSIDE every group, so a header click never mixes
        the groups.

        - "Armor" (the default): Armor high to low, name A to Z on ties.
        - "level": level high to low, then Armor high to low, then name.
        - a stat: that stat low to high, then name A to Z.
        - "name": name alone (plain item-header click).
        """
        def name(r):
            return r["name"].casefold()

        def stat(r, lbl):
            return r["stats"].get(lbl, -1.0)

        key, rev = self._sort_key, self._sort_rev
        if key == "name":
            order = lambda sub: sorted(sub, key=name, reverse=not rev)
        elif key == LEVEL_SORT_KEY:
            base = lambda r: (-_level_value(r), -stat(r, "Armor"), name(r))
            order = lambda sub: sorted(sub, key=base, reverse=not rev)
        elif key == DEFAULT_SORT_KEY:
            base = lambda r: (-stat(r, "Armor"), name(r))
            order = lambda sub: sorted(sub, key=base, reverse=not rev)
        else:
            base = lambda r: (stat(r, key), name(r))
            order = lambda sub: sorted(sub, key=base, reverse=not rev)
        normal = [r for r in rows if _group_key(r) != support.UNRELEASED_TYPE]
        unreleased = [r for r in rows if _group_key(r) == support.UNRELEASED_TYPE]
        out: list[dict] = []
        for slot in sorted({r.get("slot") or "" for r in normal}):
            out.extend(order([r for r in normal
                              if (r.get("slot") or "") == slot]))
        out.extend(order(unreleased))
        return out

    # --- geometry: the Jewelry table's measured layout ---------------------#

    def set_variant(self, variant: int, detail_hidden: bool = False) -> None:
        """Apply a dev layout variant (see `table_layout`)."""
        self._variant = int(variant)
        self._detail_hidden = bool(detail_hidden)
        self._fit_columns(force=True)

    def _header_title(self, stat: str) -> str:
        """The drawn header title: the short stat name. The sorted column is
        underlined, so no marker widens the label."""
        return SHORT_HEADERS.get(stat, stat)

    def _header_cut(self, stat: str, content_w: int) -> bool:
        """True when the drawn header title is wider than the column."""
        return self._header_width(self._header_title(stat)) > content_w

    def _order(self, rows: list[dict]) -> list[tuple]:
        """Order proof for a test: (name, Armor, level) per row as shown."""
        return [(r["name"], r["stats"].get("Armor"), r.get("level"))
                for r in rows]

    def _log_fit(self, viewport_w: int, item_w: int,
                 widths: dict[str, int]) -> None:
        """One proof line per open (dev variants only): the variant, the
        width the columns had, each column's content width, whether any
        header is cut, and whether a sideways scroll exists."""
        if self._variant == 0:
            return
        sig = (self._variant, self._detail_hidden, viewport_w, item_w,
               tuple(widths.get(s, 0) for s in self._all_stats),
               self._table.horizontalScrollBar().maximum())
        if sig == self._log_last:
            return
        self._log_last = sig
        cols = ",".join(f"{s}:{widths.get(s, 0)}" for s in self._all_stats)
        cut = ",".join(s for s in self._all_stats
                        if self._header_cut(s, widths.get(s, 0))) or "none"
        scroll = "yes" if self._table.horizontalScrollBar().maximum() > 0 \
            else "no"
        table_layout.logger.info(
            "[armor-table-variant] variant=%s detail_hidden=%s "
            "viewport=%s item=%s cols=%s header_cut=%s hscroll=%s",
            self._variant, self._detail_hidden, viewport_w, item_w,
            cols, cut, scroll)

    def _text_width(self, text: str, px: int,
                    weight=QtGui.QFont.Normal, mono: bool = True) -> int:
        f = QtGui.QFont(theme.MONO_FONT if mono else theme.UI_FONT)
        f.setPixelSize(px)
        f.setWeight(weight)
        return QtGui.QFontMetrics(f).horizontalAdvance(text)

    def _item_min_width(self) -> int:
        """The narrowest item cell: the icon, its gaps and a short name."""
        return ICON + ICON_GAP + MIN_NAME_W + ICON_GAP

    def _item_width(self) -> int:
        """The item cell: the widest name with the icon and its gap. The
        UNRELEASED tag is drawn inside the cell and only a name that needs
        its room elides there."""
        widest = max((self._text_width(r["name"], NAME_PX,
                                       QtGui.QFont.DemiBold, mono=False)
                      for r in armor_rows()), default=0)
        return ICON + ICON_GAP + widest + ICON_GAP

    def _header_width(self, text: str) -> int:
        """The 12px bold mono header label's own width, letter spacing and
        all. The Jewelry columns are sized to it ('Fervor' is 37px wide and
        its column is 37), so a label is never clipped there, and it is
        never clipped here."""
        f = QtGui.QFont(theme.MONO_FONT)
        f.setPixelSize(HEAD_PX)
        f.setBold(True)
        f.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 1)
        return QtGui.QFontMetrics(f).horizontalAdvance(text)

    def _chip_width(self, stat: str) -> int:
        """The widest chip in the column (text + the chip's 12px padding)."""
        widest = 0
        for r in armor_rows():
            v = r["stats"].get(stat)
            if v is None:
                continue
            text = f"+{v:g}" if v > 0 else f"−{abs(v):g}"
            widest = max(widest, self._text_width(
                text, CHIP_PX, QtGui.QFont.Bold))
        return widest + 12

    def _stat_width(self, stat: str) -> int:
        """The column's content width: its chip, its short header word plus
        padding, or the Jewelry table's own width, whichever is wider."""
        return max(self._chip_width(stat),
                   self._header_width(self._header_title(stat)) + HEAD_PAD,
                   JEWELRY_STAT_W.get(stat, 0),
                   self._text_width("·", CHIP_PX))

    def _fit_columns(self, force: bool = False) -> None:
        """Set the item cell and the nine stat columns to their own widths.

        The Jewelry table's spacing (10px between columns) is kept. No column
        is ever dropped and no name is ever cut: the item cell holds the
        widest name in full, and the stat columns hold their widest chip.
        While the table is hidden this is a no-op: the fit reads the
        viewport width, which is a placeholder until the table is shown,
        and the Show handler in eventFilter fits then, before the first
        paint. `force` kept for callers; it no longer bypasses the guard.

        A fit that computes the same widths as the last one is a no-op:
        it does not set column widths and does not touch the header. So
        the resize storm of a slow layout settle (or the show right after
        a resize) never repaints the table a second time."""
        # widths never depend on the view: the item cell holds the widest
        # name and every stat its widest chip, so setting them again is a
        # cheap, idempotent pass (and it keeps the header's marker in step)
        if not self.isVisible():
            return
        width_hint = self._table.viewport().width()
        if not self._table.isVisible() or width_hint < 100:
            self._table.horizontalScrollBar().setValue(0)
        item_w = self._item_width()
        wanted = {s: self._stat_width(s)
                  for s in self._all_stats}
        # a column never goes below its short header word + padding or its
        # widest chip: if the window is too narrow the table scrolls sideways
        # instead of squashing a header
        floor = {s: max(MIN_STAT_W.get(s, 0), self._chip_width(s),
                        self._header_width(self._header_title(s)) + HEAD_PAD)
                 for s in self._all_stats}
        if self._variant == 1 or (self._variant == 3 and self._detail_hidden):
            # full width: every column keeps its wanted width
            widths = dict(wanted)
        else:
            # hug the chips and short words; when the wanted widths do not
            # fit, the columns give up only their slack over their floor
            # (header word + padding, widest chip), in `_fit_widths`
            # order, widest first.
            order = sorted(self._all_stats,
                           key=lambda s: wanted[s] - floor[s],
                           reverse=True)
            item_w, widths = _fit_widths(
                item_w, wanted, floor,
                width_hint if width_hint >= 100 else 0,
                order, COL_GAP, self._item_min_width())
        stats = [(stat, widths[stat]) for stat in self._all_stats]
        sig = (self._variant, self._detail_hidden, self._sort_key,
               self._sort_rev, item_w, tuple(w for _s, w in stats))
        if sig == getattr(self, "_fit_sig", None):
            return
        self._fit_sig = sig
        self._item_w_now = item_w
        self._table.setColumnWidth(0, item_w)
        for c, stat in enumerate(self._all_stats, start=1):
            self._table.setColumnWidth(c, widths[stat] + COL_GAP)
        self._header.set_layout(item_w, stats, self._sort_key,
                                self._sort_rev)
        self._apply_row_heights()
        self._log_fit(width_hint, item_w, widths)

    def eventFilter(self, obj, ev):  # noqa: N802
        if obj is self._table or obj is self._table.viewport():
            if ev.type() == QtCore.QEvent.Resize:
                self._fit_columns()
            elif ev.type() == QtCore.QEvent.Show:
                # The tab may have been built (and fitted) while hidden, at a
                # fallback width; fit again against the width it really has.
                self._fit_columns(force=True)
        return False
