"""Reusable row widgets for the Entity HUD and the drop-table window.

`RowSpec` is the pure data description of one row; `_EntityRow` renders it
(icon tile + name + optional sub + right value, pooled); `_Section` groups
rows under a header; `_scroll_body` builds the shared scroll container;
`dist_text()` spells a row's distance value in the tracker's own colours:
when the row names the target's world position, a «/» turn cue in the
needle's level green. Above/below is NOT here: the row's own height
column (`level_dz(z, player_z)`) owns the ▲/▼ marker and its metres, so
the value never repeats the height and the two cannot disagree.
"""
from __future__ import annotations

import html
import math
import re
from dataclasses import dataclass

from PySide6 import QtCore, QtGui, QtWidgets

from .. import theme
from ..components import SectionHeader, IconTile
from ..nav_needle import COL_LEVEL  # the turn cue's level green
from ...config.model import (
    ROW_MARKER_CUE_MODES, ROW_MARKER_DEFAULT, normalize_row_markers)
from ...core import chest_resolver
from ...geo import nav


# The two guillemets, PAINTED by `_CueMarker` as mirrored chevron
# strokes, not typed: the row font carries none of the U+25xx glyphs, and
# a typed stroke fell through to whichever system symbol font Qt picked.
# Above and below are not here at all — the row's height column paints
# its own ▲/▼ with the metres, so the value never repeats the height.
# `test_ui_utils.test_the_turn_cues_paint_as_mirrored_chevrons` pins it.
LEVEL_LEFT = " «"     # target to the left of the view (the needle's frame)
LEVEL_RIGHT = " »"    # target to the right of the view (the needle's frame)
# The marker lives in its OWN fixed-width label after the number (`CUE_WIDTH`,
# always present, empty when there is no cue), so a cue appearing never
# pushes the right-aligned number — that jump happened when it was drawn
# inline in the value and the value took the extra width.
CUE_WIDTH = 12

# The row's height lives in its OWN reserved column at the row's right,
# painted cold blue ▲ above and red ▼ below with the metres — a level row, or
# one whose z is unread, paints nothing (the green dot it used to draw read as
# a mess of dots down the column). Readings are capped at `HEIGHT_CAP_M`,
# so the widest one is `999m`, then a SPACE, then the arrow, measured from
# the column's own font by `height_width()`, never hard-coded. A row hands
# its own text size to the column (it must read exactly like the distance
# beside it); `HEIGHT_FONT_PX` is only the size before a row says.
HEIGHT_FONT_PX = 12
# The tallest height the column ever prints. A hundred storeys up is long
# past the map, and clamping keeps the reading three digits wide.
HEIGHT_CAP_M = 999
ARROW_WIDTH = 8
# The space between the metres and the arrow: without it `14m` ran straight
# into the triangle and read as `14m▲`.
ARROW_GAP = 4
# The arrow tip's inset from the column's right edge.
ARROW_INSET = 3


# Markup a row's name/sub can carry (the rift card's `<font>` line): a tag
# opens with `<` + a letter, so a name that merely holds `<` ("Yet'Iri <3")
# stays text and is never swallowed as a tag.
_MARKUP_TAG_RE = re.compile(r"</?[A-Za-z][^>]*>")
_MARKUP_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)


def _markup_as_plain(markup: str) -> str:
    """`markup` as the plain text it renders: tags gone, `<br>` a newline,
    entities (`&nbsp;`) as the characters they stand for."""
    text = _MARKUP_BR_RE.sub("\n", markup)
    text = _MARKUP_TAG_RE.sub("", text)
    return html.unescape(text)


def height_font(px: int | None = None) -> QtGui.QFont:
    """The column's font: the row's mono and bold, at the row's own size."""
    f = QtGui.QFont(theme.MONO_FONT)
    f.setPixelSize(int(px or HEIGHT_FONT_PX))
    f.setBold(True)
    return f


def height_width(px: int | None = None) -> int:
    """`999m` + the space + the arrow, measured in the column's font."""
    fm = QtGui.QFontMetrics(height_font(px))
    return (fm.horizontalAdvance("999m") + ARROW_GAP + ARROW_WIDTH
            + ARROW_INSET)


# The row layout's spacing between the value and the parts right of it. A mode
# that drops a part drops the gap before it too (Qt leaves hidden widgets out
# of the layout), so `marker_columns_width` counts each part WITH its gap.
ROW_SPACING = 9


def marker_columns_width(mode: str | None) -> int:
    """Width the parts right of the distance take, their gaps included.

    This is what the window gives back when a mode hides them: Qt leaves a
    hidden widget out of the layout, so the right-aligned distance would
    otherwise slide into the height column's old spot on screen.
    """
    mode = normalize_row_markers(mode)
    width = 0
    if mode in ROW_MARKER_CUE_MODES:
        width += ROW_SPACING + CUE_WIDTH
    if "Height" in mode:
        width += ROW_SPACING + height_width()
    return width


def hud_width_for_markers(entity_width: int, mode: str | None) -> int:
    """The HUD width that keeps the distance column where it already was.

    The Width setting is the HUD's width in `ROW_MARKER_DEFAULT`. A mode
    that draws fewer parts narrows the window by exactly those parts and
    their gaps, so switching modes moves the window's edge and not the
    digits: the distance column stays put instead of moving into the space
    the ▲/▼ column owned.
    """
    return (int(entity_width)
            - marker_columns_width(ROW_MARKER_DEFAULT)
            + marker_columns_width(mode))


def level_dz(z: float | None, player_z: float | None) -> float | None:
    """How far a row's target is above the player (negative = below), or None.

    The row's only height reading — `dist_text` takes no z at all, so the
    ▲/▼ marker and its metres live here alone. Either z unknown means no
    reading (None), and the column then shows nothing at all.
    """
    if z is None or player_z is None:
        return None
    return z - player_z


def _marker_cell(marker, col):
    """The cue inline in `dist_text`'s text.

    `_EntityRow` parts it out into the marker's own label and paints it a
    size up and bold — the bare caret next to the digits was too small to
    see; the text keeps it so any surface rendering `dist_text` directly
    still shows the marker.
    """
    return f'<font color="{col}">&nbsp;{marker.strip()}</font>'


# The side cue uses the guillemets, the level marker the triangles — both
# render through the labels' family list (`theme.SYMBOL_FONT` fallback).


_INLINE_CUE = re.compile(
    r'<font color="(?P<col>#[0-9a-fA-F]{6})">&nbsp;(?P<marker>[^<])</font>$')


def split_marker(text: str) -> tuple[str, str, str]:
    """`dist_text`'s text parted into (number, marker, marker colour).

    The marker suits its own fixed-width spot in `_EntityRow` (right of the
    number, reserved whether or not a cue shows), so the digits cannot move;
    the number keeps the row's own colour. Text with no marker comes back
    untouched with empty marker and colour.
    """
    found = _INLINE_CUE.search(text)
    if found is None:
        return text, "", ""
    return text[:found.start()], found.group("marker"), found.group("col")

SIDE_DZ = math.radians(25.0)      # inside this cone: dead ahead, no cue
SIDE_MAX = math.radians(110.0)    # beyond this: behind you, no left/right


def hud_view_phi(host, xyz=None) -> float | None:
    """The live view rotation for a HUD (the needle's own frame), or None.

    The HUDs' adapter over `nav.live_view_phi` — the same call the
    tracker's needle and the minimap's rotation make, so a row's «/» turns
    exactly like the map's compass needle. None when the row-marker mode
    draws no direction (`hud_row_markers` is Height, one setting for both
    HUDs), when no game is attached, or when a read fails; every row then
    draws only what its mode shows.
    """
    model = getattr(host, "model", None)
    mode = normalize_row_markers(
        getattr(getattr(host, "s", None), "hud_row_markers", None))
    if model is None or mode not in ROW_MARKER_CUE_MODES:
        return None
    try:
        return nav.live_view_phi(
            model.view_matrix() if xyz else None, xyz,
            model.camera_yaw(), model.player_heading())
    except Exception:
        return None


def side_bearing(phi: float | None, px: float | None, py: float | None,
                 x: float | None, y: float | None) -> float | None | object:
    """The needle's screen angle to (x, y): 0 straight ahead, + right.

    `nav.needle_angle` spells the geometry. No row or player position
    (NO_BEARING) is not the switch: the level marker still draws. A None
    phi is `hud_view_phi`'s off/unreadable verdict, and that silences
    every marker for the row.
    """
    if None in (px, py, x, y):
        return NO_BEARING
    if phi is None:
        return None
    return nav.needle_angle(px, py, x, y, phi)


# `dist_text(..., bearing=NO_BEARING)` = the caller asked for no side
# cue (or the target's position is unknown); `bearing=None` = `side_bearing`
# got an off/unreadable view from `hud_view_phi`, so the Row Markers
# switch is off and the row draws no cue either.
NO_BEARING = object()


class DistanceText(str):
    """A row's distance value, with the cue markup it was built from.

    The text is exactly what every surface prints (it compares and slices as
    a plain `str`); `_EntityRow` parts its cue into its own label.
    """


def dist_text(dist: float,
              bearing: float | None | object = NO_BEARING) -> DistanceText:
    """A row's right-hand distance, with the needle's «/» turn cue.

    Above/below is NOT in this value: the row's height column owns the
    ▲/▼ marker and its metres (from `level_dz`), so the value never
    repeats the height and the two can never read differently.

    The distance itself stays the row's own (2D, as the top-down scans
    report it) and keeps the row's colour. With the target on your level,
    a «/» cue shows which way to turn, from `bearing` (`side_bearing` —
    the needle's screen angle, so it agrees with the map) in the needle's
    level green; a target dead ahead (inside `SIDE_DZ`) or behind you
    draws no cue.

    The Turn Cues switch is off (`bearing` is None from `hud_view_phi`)
    and the row draws no cue at all: a switch that leaves the guillemets
    on screen reads as broken. A caller that never computes bearings
    (tests, plain rows) keeps its cue.

    The marker rides at the END of this text, but `_EntityRow` parts it
    into its own fixed-width label right of the number (`split_marker`),
    so turning left or right never moves the digits. The number is NOT
    padded to a wide field: the right-aligned value plus its reserved cue
    label hold the digits in place, so `22m` hugs its own text and the
    height column right of it is only the layout's spacing away. In its
    own label the cue is drawn a size up and bold — the bare caret next
    to the digits was too small.
    """
    head = f"{dist:.0f}m"
    # `bearing=None` is the view off / unreadable: no cue at all.
    # The sentinel is “no side cue” (no position, or nobody asked).
    off = bearing is None
    side = bearing is not None and bearing is not NO_BEARING
    text = head
    if not off and side and SIDE_DZ < abs(bearing) <= SIDE_MAX:
        marker = LEVEL_RIGHT if bearing > 0 else LEVEL_LEFT
        text = head + _marker_cell(marker, COL_LEVEL)
    return DistanceText(text)


def _is_chest_orb_id(chest_id: str | None) -> bool:
    """ChestOrb / TimerCollectRun rows are event orbs, not loot chests — never
    list them under CHESTS in the entity HUD (pre-v0.3.5 behavior). End-chests
    (…_ChestOrb_3_Chest_7) are real loot chests and DO list, as do FightStone
    fight-spot chests.

    ⛔ ORB-CHEST ACTIVITY LOGIC — DO NOT EDIT.  Thin wrapper over
    chest_resolver.is_event_orb_id(); see docs/CHEST_ORB_LOGIC.md.  Do not
    change unless explicitly asked because a GAME UPDATE broke it."""
    if not chest_id:
        return False
    return chest_resolver.is_event_orb_id(chest_id)


@dataclass
class RowSpec:
    sheet: str | None
    id_: str | None
    accent: str | None
    name: str
    name_color: str
    sub: str = ""
    sub_color: str | None = None
    value: str = ""
    value_color: str | None = None
    bold: bool = False
    highlight: bool = False
    cb: object = None
    right_cb: object = None
    marker: str = ""      # map-marker icon name instead of a game-sheet icon
    marker_tint: str | None = None  # force-recolor the marker sprite (ores)
    icon_pixmap: object = None  # raw QPixmap to draw directly (merged custom icons)
    ui_icon: str = ""     # UI SVG icon name instead of a game-sheet icon
    outlined: bool = False   # use outlined style (minimap style) instead of tile
    outline_border: int = 2
    border_color: str | None = None  # draw a CSS border of this color around the icon
    extra_icon: object = None  # tuple: (sheet, id, marker, outlined)
    key: object = None         # (kind, key) for selection mapping
    bg_tint: str | None = None  # subtle full-row wash (e.g. faint accent tint)
    thin_ring: bool = False     # skip the dark halo on tinted-marker rings (thinner outline)
    ring: bool = True           # draw the accent ring around tinted markers (False = none)
    font_size: int | None = None
    size_override: int | None = None
    level_dz: float | None = None  # target z - player z (the height column)
    # One line, no wrap: a name too long for the HUD is shortened with an
    # ellipsis instead of folding over the sub below it (the rift card's
    # name is a single line by design — its numbers have the line under it).
    elide: bool = False


class _CueMarker(QtWidgets.QWidget):
    """A row's «/» turn cue, painted as two chevron strokes, one size.

    The value carries this cue alone: above/below is the height column's
    (▲/▼ and the metres), so the value never repeats the height. The row
    font carries no U+25xx glyph, so the cue is painted rather than typed
    — a typed guillemet fell through to whichever system symbol font Qt
    picked. `text()` keeps the marker's character for the tests and the
    callers that read it.
    """

    def __init__(self):
        super().__init__()
        # the row's background, so only the marker itself paints
        self.setStyleSheet("background: transparent;")
        self._marker, self._color = "", theme.TEXT

    def text(self) -> str:
        return self._marker

    def set_marker(self, marker: str, color: str) -> None:
        if marker == self._marker and color == self._color:
            return
        self._marker, self._color = marker, (color or theme.TEXT)
        self.update()

    def paintEvent(self, _e):
        if not self._marker:
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        col = QtGui.QColor(self._color)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        pen = QtGui.QPen(col, 2.0)
        pen.setCapStyle(QtCore.Qt.RoundCap)
        pen.setJoinStyle(QtCore.Qt.RoundJoin)
        p.setPen(pen)
        d = 1.0 if self._marker == LEVEL_RIGHT.strip() else -1.0
        for ox in (0.0, 4.5):
            path = QtGui.QPainterPath()
            path.moveTo(cx - d * (4.0 - ox), cy - 4.5)
            path.lineTo(cx - d * (0.0 - ox), cy)
            path.lineTo(cx - d * (4.0 - ox), cy + 4.5)
            p.drawPath(path)
        p.end()


class _HeightColumn(QtWidgets.QWidget):
    """A row's reserved height column: the colour, the arrow and the metres.

    Above reads `14m ▲` in the cold blue and below `9m ▼` in the red.
    Level paints NOTHING: the green dot it used to draw read as a mess of
    dots down the column, and "nothing above or below" is already said by
    the absence of a mark. A row with no reading (no z, or no player z)
    paints nothing either. The column keeps `height_width()` either way (in
    `_EntityRow`), which is what stops the distance moving when a reading
    appears.
    """

    def __init__(self):
        super().__init__()
        self.setFixedWidth(height_width())
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self._dz: float | None = None
        self._px: int | None = None

    def set_level(self, dz: float | None, px: int | None = None) -> None:
        """The reading and the row's text size: the metres are the distance's
        neighbours, so they are painted at that same size, and the column's
        reserved width is measured for it."""
        dz = None if dz is None else float(dz)
        px = int(px) if px else None
        if px != self._px:
            self._px = px
            self.setFixedWidth(height_width(px))
        if dz != self._dz:
            self._dz = dz
            self.update()

    def paintEvent(self, _e):
        if self._dz is None or abs(self._dz) < 1.0:
            # unread, or level: nothing at all (no dot, no arrow, no metres)
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        h, cy = self.height(), self.height() / 2
        # `999m`, a space, then the arrow in the last glyphs — the text area
        # stops `ARROW_GAP` short of the arrow's base, so the two never touch
        tip_x = self.width() - ARROW_INSET
        half = ARROW_WIDTH / 2.0
        up = self._dz > 0
        col = QtGui.QColor(theme.BLUE if up else theme.DANGER)
        tip_y = cy - 6 if up else cy + 6
        base_y = cy + 4 if up else cy - 4
        tri = QtGui.QPainterPath()
        tri.moveTo(tip_x, tip_y)
        tri.lineTo(tip_x + half, base_y)
        tri.lineTo(tip_x - half, base_y)
        tri.closeSubpath()
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(col)
        p.drawPath(tri)
        p.setFont(height_font(self._px))
        p.setPen(col)
        # clamped at the cap: a reading past the map still reads as 999m
        metres = min(abs(self._dz), HEIGHT_CAP_M)
        p.drawText(QtCore.QRectF(0, 0, tip_x - half - ARROW_GAP, h),
                   QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                   f"{metres:.0f}m")
        p.end()


class _EntityRow(QtWidgets.QFrame):
    """IconTile + name (+ optional mono sub-label) + right value. Pooled."""
    clicked = QtCore.Signal()
    rightClicked = QtCore.Signal()

    def __init__(self, icon_size: int):
        super().__init__()
        self._highlight, self._cb, self._right_cb = "", None, None
        self._bg_tint = None
        # `elide` rows hold their full text here; the label shows the
        # shortened form that fits its width (see `_apply_elide`).
        self._elide = False
        self._full_name = ""
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(6, 2, 6, 2)
        lay.setSpacing(ROW_SPACING)
        self.icon_box = QtWidgets.QFrame()
        self.icon_box.setObjectName("IconBox")
        box_lay = QtWidgets.QHBoxLayout(self.icon_box)
        box_lay.setContentsMargins(0, 0, 0, 0)
        box_lay.setSpacing(0)
        self.tile = IconTile(icon_size)
        self.tile2 = IconTile(icon_size)
        self.tile2.hide()
        mid = QtWidgets.QVBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(0)
        self.name, self.sub = QtWidgets.QLabel(), QtWidgets.QLabel()
        # Word wrap alone only CLIPS: the wrapped height is applied by
        # `_fit_wrapped`, because Qt's height-for-width chain stops at the
        # HUD's scroll body (it sizes itself from its sizeHint), so a
        # wrapping label kept ONE line and painted its second line over the
        # sub below (a long boss name ran into "★ REAL BOSS" in a narrow
        # row).
        for lab in (self.name, self.sub):
            lab.setWordWrap(True)
            lab.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                              QtWidgets.QSizePolicy.Preferred)
        self.sub.setObjectName("Mono")
        mid.addWidget(self.name)
        mid.addWidget(self.sub)
        box_lay.addWidget(self.tile)
        box_lay.addWidget(self.tile2)
        self.value = QtWidgets.QLabel()
        self.value.setObjectName("Mono")
        # Rich text explicitly, NOT auto-detect: the value carries the
        # cue's own `<font>` tag, and auto-detect would drop the tag (and
        # the row would paint the raw markup).
        self.value.setTextFormat(QtCore.Qt.RichText)
        self.value.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        # the height column is always IN the row, never conditionally built:
        # it keeps its fixed width in the modes that draw it, and the overlay
        # narrows the window for the modes that hide it (`hud_width_for_markers`)
        # so the digits stay put either way. NOT `self.height`: that
        # attribute shadows QWidget.height(), and the highlight paint's
        # `self.height()` call then hands Qt a widget instead of a number
        # (an access violation, seen through the rift card's highlighted row).
        self.height_col = _HeightColumn()
        # the cue's own spot, reserved WITHIN the cue mode (empty rather
        # than hidden) so a cue appearing never moves the digits; the marker
        # mode hides the whole slot when it draws no cue
        self.cue = _CueMarker()
        self.cue.setFixedWidth(CUE_WIDTH)
        lay.addWidget(self.icon_box)
        lay.addLayout(mid, 1)
        lay.addWidget(self.value, 0)
        lay.addWidget(self.cue, 0)
        # the height column sits LAST (right-most), as chosen: the distance
        # hugs its own text instead of reserving a number block, so the
        # blank between them is just the layout's spacing
        lay.addWidget(self.height_col, 0)

    def _fit_wrapped(self) -> None:
        """Give a wrapped name/sub the height its wrapped text needs.

        Qt's height-for-width chain stops at the HUD's scroll body (the
        body's height comes from its sizeHint), so a label that wraps
        still received ONE line and painted its second line over the sub
        below it. The label's own minimum height does not depend on that
        chain: the row grows instead of overlapping. A label not laid out
        yet (no width) keeps its hint and is measured on `resizeEvent`.
        """
        for lab in (self.name, self.sub):
            # a label not laid out yet (a transient narrow width under
            # construction) would wrap into many lines and inflate the row:
            # only a width that can hold a few words is measured
            if lab.width() < 60:
                continue
            need = self._wrapped_height(lab)
            if lab.minimumHeight() != need:
                lab.setMinimumHeight(need)

    @staticmethod
    def _wrapped_height(lab) -> int:
        """The height `lab`'s text needs when wrapped at its width.

        A label carrying markup (the rift card's coloured label) must be
        measured as the WORDS it renders, never as its tags: raw
        `fontMetrics.boundingRect` treats `<font color=…>` as words, so the
        rift row measured TWICE its real height and the card spread the name
        over a huge empty box.

        It used to answer that with a new `QTextDocument` per label per
        refresh (every 350 ms, ~50k documents in one 5-hour session). The
        2026-12-12 17:33 run.log crash faulted on that very allocation
        (`QtGui.QTextDocument()`), so the markup is reduced to its plain
        text and measured with the label's own metrics. The height depends
        on the words and the width only — the colours cost nothing — so the
        row keeps the height it always had, without the document.
        """
        text = lab.text()
        if not text:
            return 0
        if _MARKUP_TAG_RE.search(text):
            text = _markup_as_plain(text)
            if not text:
                return 0
        fm = lab.fontMetrics()
        return fm.boundingRect(QtCore.QRect(0, 0, lab.width(), 10_000),
                               QtCore.Qt.TextWordWrap, text).height()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_elide()
        self._fit_wrapped()

    def _apply_elide(self) -> None:
        """A one-line row's name fits by ellipsis, never by wrapping."""
        if not self._elide:
            return
        width = self.name.width()
        if width < 40:            # not laid out yet: `resizeEvent` measures it
            return
        self.name.ensurePolished()
        fm = self.name.fontMetrics()
        short = fm.elidedText(self._full_name, QtCore.Qt.ElideRight, width)
        if self.name.text() != short:
            self.name.setText(short)

    def apply(self, spec: RowSpec, icon_size: int, markers: str | None = None):
        """Render `spec`. `markers` is the row-marker mode (Settings
        `hud_row_markers`); None keeps the full default, so a row built on
        its own (a test, the drop table) draws what it always drew."""
        mode = normalize_row_markers(markers)
        self._key = spec.key
        isz = spec.size_override if spec.size_override else icon_size
        icons_to_draw = [(self.tile, spec.sheet, spec.id_, spec.marker, spec.ui_icon, spec.outlined, spec.accent, spec.outline_border)]
        if spec.extra_icon:
            ex_sheet, ex_id, ex_marker, ex_outlined = spec.extra_icon[:4]
            ex_acc = spec.extra_icon[4] if len(spec.extra_icon) > 4 else spec.accent
            ex_border = spec.extra_icon[5] if len(spec.extra_icon) > 5 else 2
            icons_to_draw.append((self.tile2, ex_sheet, ex_id, ex_marker, None, ex_outlined, ex_acc, ex_border))

        for i, (t, s, id_, m, u, o, a, b) in enumerate(icons_to_draw):
            t.set_size(isz)
            t.show()
            if spec.icon_pixmap is not None:
                t.setPixmap(spec.icon_pixmap.scaled(
                    isz, isz, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation))
            elif u:
                t.set_ui_icon(u, a or theme.ACCENT)
            elif m:
                if spec.marker_tint and t is self.tile:
                    t.set_tinted_marker(m, spec.marker_tint, a,
                                        border=spec.outline_border,
                                        keyline=spec.thin_ring, ring=spec.ring)
                else:
                    t.set_marker(m, a, o, spec.outline_border)
            elif o:
                t.set_outlined(s, id_, a or theme.ACCENT, border=b)
            else:
                t.set(s, id_, a or theme.ACCENT)
        if not spec.extra_icon:
            self.tile2.hide()

        weight = "700" if spec.bold else "500"
        fs = f"font-size:{spec.font_size}px;" if (spec.font_size or 0) > 0 else ""
        # A one-line name (`elide`) keeps its full text here and shows the form
        # that fits (markup is never elided: the tags would be measured as
        # letters). With wrapping off QLabel's minimum width is the whole text,
        # so the ignored policy lets the layout keep its width instead of
        # pushing the row wider than the HUD.
        self._elide = spec.elide and "<" not in spec.name
        self._full_name = spec.name
        self.name.setText(spec.name)
        self.name.setWordWrap(not self._elide)
        self.name.setSizePolicy(
            QtWidgets.QSizePolicy.Ignored if self._elide
            else QtWidgets.QSizePolicy.Expanding,
            QtWidgets.QSizePolicy.Preferred)
        if "<font" in spec.name or "<span" in spec.name:
            self.name.setStyleSheet(f"font-weight:{weight};{fs}background:transparent;")
        else:
            self.name.setStyleSheet(f"color:{spec.name_color};font-weight:{weight};{fs}background:transparent;")
        self.sub.setText(spec.sub)
        self.sub.setVisible(bool(spec.sub))
        if spec.sub:
            scol = spec.sub_color or theme.MUTED
            self.sub.setStyleSheet(f"color:{scol};{fs}background:transparent;")
        vcol = getattr(spec, "value_color", None) or spec.name_color
        val, cue, ccol = split_marker(spec.value)
        self.value.setText(val)
        # The distance is the same text as the name beside it, so it is the
        # same SIZE: `#Mono`'s own 11px face left the numbers a notch smaller
        # than the line they belong to (a name is the app font, 13px). A spec
        # that names a size still wins for both.
        name_px = QtGui.QFontInfo(self.name.font()).pixelSize()
        vsize = spec.font_size if (spec.font_size or 0) > 0 else max(name_px, 0)
        vfs = f"font-size:{vsize}px;" if vsize > 0 else ""
        self.value.setStyleSheet(f"color:{vcol};{vfs}background:transparent;")
        self.cue.set_marker(cue, ccol)
        self.height_col.set_level(getattr(spec, "level_dz", None), vsize)
        # The mode owns what is in the row, not just what is painted: a part
        # that is off is HIDDEN. The overlay gives that width back to the
        # WINDOW (`hud_width_for_markers`), so the right-aligned distance
        # keeps its column instead of sliding into the height column's spot.
        self.cue.setVisible(mode in ROW_MARKER_CUE_MODES)
        self.height_col.setVisible("Height" in mode)
        self._highlight = spec.accent if spec.highlight else ""
        self._bg_tint = spec.bg_tint
        # Colored border via stylesheet — reliable, survives child-widget repaint
        bcol = getattr(spec, "border_color", None)
        if bcol != getattr(self, "_border_color", "__RESET__"):
            self._border_color = bcol
            if bcol:
                # 2px, not 1: the box is what marks an elite (silver) apart
                # from a boss (gold) at HUD scale — a hairline frame read as
                # part of the sprite art. The 1px inner margin keeps the box
                # the same size as the old 1px border's 2px margin.
                self.icon_box.setStyleSheet(
                    f"QFrame#IconBox {{ border: 2px solid {bcol}; }}")
                self.icon_box.layout().setContentsMargins(1, 1, 1, 1)
            else:
                self.icon_box.setStyleSheet("QFrame#IconBox { border: none; }")
                self.icon_box.layout().setContentsMargins(0, 0, 0, 0)
        self.set_callback(spec.cb, spec.right_cb)
        self.update()
        # a reused pooled row keeps its width, so measure the new text now
        # instead of waiting for a resize that may never come
        self._apply_elide()
        self._fit_wrapped()

    def set_callback(self, cb, right_cb=None):
        if self._cb is not None:
            self.clicked.disconnect(self._cb)
            self._cb = None
        if cb is not None:
            self._cb = cb
            self.clicked.connect(cb)

        if self._right_cb is not None:
            self.rightClicked.disconnect(self._right_cb)
            self._right_cb = None
        if right_cb is not None:
            self._right_cb = right_cb
            self.rightClicked.connect(right_cb)

        self.setCursor(QtCore.Qt.PointingHandCursor if (cb or right_cb) else QtCore.Qt.ArrowCursor)

    def paintEvent(self, e):
        super().paintEvent(e)          # draw QSS background/frame first
        if self._bg_tint:
            p = QtGui.QPainter(self)
            c = QtGui.QColor(self._bg_tint)
            c.setAlpha(16)
            p.fillRect(self.rect(), c)
            p.end()
        if self._highlight:
            p = QtGui.QPainter(self)
            p.setRenderHint(QtGui.QPainter.Antialiasing, False)
            c = QtGui.QColor(self._highlight)
            bg = QtGui.QColor(c)
            bg.setAlpha(30)
            p.fillRect(self.rect(), bg)
            p.fillRect(0, 0, 2, self.height(), c)
            p.end()

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton:
            self.clicked.emit()
        elif e.button() == QtCore.Qt.RightButton:
            self.rightClicked.emit()
        super().mousePressEvent(e)


class _Section(QtWidgets.QWidget):
    """A titled box of rows (the default), or just the rows.

    ``header=False`` builds NO header widget at all — not a hidden one — for a
    section whose title would only repeat what the window already says (the
    Test Dummy board names itself in its title bar and shows the total two
    lines above the rows). A hidden widget is still a widget: it kept showing
    up in the devicons element inventory as a ghost row, so the honest form of
    "label-less" is not building it.
    """

    def __init__(self, title, color, header: bool = True):
        super().__init__()
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 5, 0, 5)
        lay.setSpacing(2)
        self.header = (SectionHeader(title, color, colored_label=True)
                       if header else None)
        if self.header is not None:
            lay.addWidget(self.header)
        self.rows = QtWidgets.QVBoxLayout()
        self.rows.setSpacing(1)
        lay.addLayout(self.rows)
        self._pool: list[_EntityRow] = []

    def _marker_mode(self) -> str:
        """The row-marker mode this section's HUD is set to.

        The setting lives on the overlay's own Settings (`hud_row_markers`)
        and a section sits inside that overlay, so walking up the widget tree
        finds it — no global, and no extra argument at the 20 `fill()` sites.
        A section built on its own (a test, the drop table) keeps the default
        mode, which is what rows have always drawn.
        """
        w = self.parent()
        while w is not None:
            s = getattr(w, "s", None)
            if s is not None:
                return normalize_row_markers(
                    getattr(s, "hud_row_markers", None))
            w = w.parent()
        return ROW_MARKER_DEFAULT

    def fill(self, specs: list[RowSpec], icon_size):
        markers = self._marker_mode()
        while len(self._pool) < len(specs):
            r = _EntityRow(icon_size)
            self._pool.append(r)
            self.rows.addWidget(r)
        for i, spec in enumerate(specs):
            r = self._pool[i]
            r.apply(spec, icon_size, markers)
            r.show()
        for j in range(len(specs), len(self._pool)):
            r = self._pool[j]
            r.hide()
            # a hidden row keeps its last cue otherwise, and reappearing
            # later could flash a stale «/» after a section drained
            r.cue.set_marker("", "")


def _scroll_body():
    scroll = QtWidgets.QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    body = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(body)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    scroll.setWidget(body)
    return scroll, lay
