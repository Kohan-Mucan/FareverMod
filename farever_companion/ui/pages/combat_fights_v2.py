"""Fights v2: a boss list on the left, the picked boss's fights on the right.

The left column lists every archived boss as one monospaced row - name, fight
count, best damage - and is the selector. The right column draws the SELECTED
boss alone: its heading, a quiet facts line, and a FIGHT / DMG / DPS / TIME /
RESULT table whose rows are grouped by the character that fought them, with the
BY CHARACTER box above naming each character's damage per second on that boss.

It reads the same index the Fights list reads (`scan_history_dir`), and only
parses a log through the row's own lazy sessions. There is no second index.
"""
from __future__ import annotations

import time

from PySide6 import QtCore, QtWidgets

from .. import theme
from ..dps_source_text import difficulty_label
from ...core.dps_records import boss_of, was_killed
from ...config import dps_dir
from .combat_fight_owner import fight_owner
from ..combat import scan_history_dir

_MONO = f"'{theme.MONO_FONT}', 'Consolas', monospace"


# --- pure data helpers -----------------------------------------------------#


def _dmg_text(value: float) -> str:
    """A damage number short enough for a row: 1.2M above a million."""
    value = float(value or 0.0)
    if value >= 1_000_000:
        return f"{value / 1_000_000:.2f}M"
    return f"{value:,.0f}"


def _time_text(stamp: float | None) -> str:
    if not stamp:
        return "--"
    return time.strftime("%b %d, %H:%M", time.localtime(stamp))


def fight_records(row: dict) -> list[dict]:
    """The boss fights in one index row, each with ITS OWN character.

    `fight_owner` reads the fight's own `is_me` row, so a log shared by two
    characters keeps every pull where it belongs.
    """
    out = []
    for sess in row["sessions"]:
        damage = float(getattr(sess, "group_damage", 0.0) or 0.0)
        duration = float(getattr(sess, "duration", 0.0) or 0.0)
        out.append({
            "char": fight_owner(sess) or "",
            "boss": boss_of(sess),
            "dmg": damage,
            "dps": damage / duration if duration > 0 else 0.0,
            "duration": duration,
            "time": getattr(sess, "start_time", None),
            "killed": bool(was_killed(sess)),
            "name": getattr(sess, "name", "") or "",
        })
    return out


def group_by_char(fights: list[dict]) -> list[tuple[str, list[dict]]]:
    """The fights of one boss grouped by character, biggest group first.

    Rows inside a group stay oldest first, so a group reads as that character's
    short history on that boss.
    """
    groups: dict[str, list[dict]] = {}
    for f in fights:
        groups.setdefault(f.get("char") or "", []).append(f)
    return sorted(groups.items(),
                  key=lambda kv: (-sum(r.get("dmg") or 0.0 for r in kv[1]),
                                  kv[0].casefold()))


def char_rates(fights: list[dict]) -> list[tuple[str, float]]:
    """[(character, dps)] on one boss, biggest first.

    Damage per second is the character's own damage over its own event time, so
    one who joined a single pull is not diluted by the other's duration.
    """
    agg: dict[str, tuple[float, float]] = {}
    for f in fights:
        dmg, dur = agg.get(f.get("char") or "", (0.0, 0.0))
        agg[f.get("char") or ""] = (dmg + float(f.get("dmg") or 0.0),
                                    dur + float(f.get("duration") or 0.0))
    rows = [(who, dmg / dur if dur > 0 else 0.0)
            for who, (dmg, dur) in agg.items()]
    rows.sort(key=lambda r: r[1], reverse=True)
    return rows


def char_dps_text(rates: list[tuple[str, float]], unit: str = "dps") -> str:
    """``"Kohan 275 dps · Kartik 122 dps"`` from `char_rates`."""
    return " \u00b7 ".join(
        f"{who.strip() or 'Unknown'} {rate:,.0f} {unit}" for who, rate in rates)


def build_char_dps_box() -> QtWidgets.QFrame:
    """The small BY CHARACTER box; `body_label` carries the text."""
    box = QtWidgets.QFrame()
    box.setObjectName("FightsV2CharDps")
    box.setSizePolicy(QtWidgets.QSizePolicy.Maximum,
                      QtWidgets.QSizePolicy.Maximum)
    # A word-wrapped QLabel reports a tiny width hint, so a right-aligned box
    # shrank to one cramped column and cut its own line. The floor gives it room
    # for "Kohan 1,200 dps · Kartik 450 dps".
    box.setMinimumWidth(240)
    box.setMaximumWidth(560)
    box.setStyleSheet(
        f"QFrame#FightsV2CharDps {{ background: {theme.PANEL_LOW}; "
        f"border: 1px solid {theme.BORDER}; border-radius: 6px; }}")
    lay = QtWidgets.QVBoxLayout(box)
    lay.setContentsMargins(8, 5, 10, 6)
    lay.setSpacing(2)
    head = QtWidgets.QLabel("BY CHARACTER")
    head.setStyleSheet(
        f"font-size: 9px; font-weight: 800; color: {theme.DIM}; "
        f"letter-spacing: 1px; background: transparent;")
    lay.addWidget(head)
    body = QtWidgets.QLabel("No character damage yet")
    body.setObjectName("FightsV2CharDpsBody")
    body.setWordWrap(True)
    body.setStyleSheet(
        f"font-size: 10.5px; font-weight: 700; color: {theme.ACCENT_LIGHT}; "
        f"font-family: {_MONO}; background: transparent;")
    lay.addWidget(body)
    box.body_label = body
    return box


def boss_entries(rows: list[dict]) -> list[dict]:
    """One entry per boss from the index rows, sorted by name.

    Each entry carries its fights (oldest first, numbered #1.. as the boss's own
    history), its kill count, its best damage and its per-character rates.
    """
    by_boss: dict[str, dict] = {}
    for row in rows:
        if (row.get("kind") or "").lower() != "boss":
            continue
        mode = str(row.get("mode") or "")
        for f in fight_records(row):
            boss = f["boss"] or (row.get("name") or "").strip() or "Unknown boss"
            entry = by_boss.setdefault(
                boss, {"boss": boss, "mode": "", "fights": []})
            entry["mode"] = entry["mode"] or mode
            entry["fights"].append(f)
    out = []
    for entry in by_boss.values():
        fights = sorted(entry["fights"], key=lambda f: f.get("time") or 0.0)
        for n, f in enumerate(fights, 1):
            f["n"] = n
        entry["fights"] = fights
        entry["count"] = len(fights)
        entry["kills"] = sum(1 for f in fights if f["killed"])
        entry["best"] = max(f["dmg"] for f in fights)
        entry["chars"] = char_rates(fights)
        out.append(entry)
    out.sort(key=lambda e: e["boss"].casefold())
    return out


def list_text(entry: dict) -> str:
    """The plain monospaced left-list row: name, fights, best damage."""
    return (f"{entry['boss'][:26]:<26}  {entry['count']:>3}  "
            f"{_dmg_text(entry['best']):>8}")


def facts_line(entry: dict) -> str:
    """The quiet line under a boss heading: difficulty, fights, kills, best."""
    parts = []
    label = difficulty_label(entry.get("mode"))
    if label:
        parts.append(label)
    n = entry.get("count") or 0
    parts.append(f"{n} fight" + ("" if n == 1 else "s"))
    k = entry.get("kills") or 0
    parts.append(f"{k} kill" + ("" if k == 1 else "s"))
    parts.append(f"best {_dmg_text(entry.get('best'))} damage")
    return "  \u00b7  ".join(parts)


# --- the view --------------------------------------------------------------#


class CombatFightsV2Mixin:
    """Builds and renders the Fights v2 tab; the old list is not used here."""

    def _build_fights_v2_view(self) -> QtWidgets.QWidget:
        """Left boss list + right boss section; built once, re-rendered."""
        outer = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(outer)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(6)
        split.setStyleSheet(
            f"QSplitter::handle {{ background-color: {theme.BORDER}; "
            f"border-radius: 2px; margin: 0px 2px; }}")

        self.cp_f2_list = QtWidgets.QListWidget()
        self.cp_f2_list.setObjectName("FightsV2BossList")
        self.cp_f2_list.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.cp_f2_list.setSelectionMode(
            QtWidgets.QAbstractItemView.SingleSelection)
        # The row is plain text in the row font, so the columns line up without
        # a widget per cell and the whole row stays one click target.
        self.cp_f2_list.setStyleSheet(
            f"QListWidget#FightsV2BossList {{ background: {theme.PANEL_LOW}; "
            f"border: 1px solid {theme.BORDER}; border-radius: 6px; "
            f"padding: 4px; font-family: {_MONO}; font-size: 11px; }}"
            f"QListWidget#FightsV2BossList::item {{ padding: 0px 8px; "
            f"border-radius: 4px; }}"
            f"QListWidget#FightsV2BossList::item:selected {{ "
            f"background: {theme.ACCENT_DIM}; }}")
        self.cp_f2_list.currentItemChanged.connect(self._cp_f2_selected_changed)

        right = QtWidgets.QWidget()
        right_lay = QtWidgets.QVBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(6)
        box_row = QtWidgets.QHBoxLayout()
        box_row.addStretch(1)
        self.cp_f2_char_box = build_char_dps_box()
        box_row.addWidget(self.cp_f2_char_box)
        right_lay.addLayout(box_row)

        self.cp_f2_scroll = QtWidgets.QScrollArea()
        self.cp_f2_scroll.setWidgetResizable(True)
        self.cp_f2_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.cp_f2_scroll.setStyleSheet("background: transparent;")
        self.cp_f2_body = QtWidgets.QWidget()
        self.cp_f2_body_lay = QtWidgets.QVBoxLayout(self.cp_f2_body)
        self.cp_f2_body_lay.setContentsMargins(0, 0, 0, 0)
        self.cp_f2_body_lay.setSpacing(8)
        self.cp_f2_scroll.setWidget(self.cp_f2_body)
        right_lay.addWidget(self.cp_f2_scroll, 1)

        split.addWidget(self.cp_f2_list)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 3)
        lay.addWidget(split, 1)

        self._cp_f2_root = outer
        self._cp_f2_entries: list[dict] = []
        self._cp_f2_selected = ""
        self._cp_f2_fp = None
        outer.hide()
        return outer

    # --- render ------------------------------------------------------------#

    def _render_fights_v2(self, force: bool = False) -> None:
        """Read the index and refill both columns, guarded by a file list.

        The live tick calls this every 250 ms; the guard makes an unchanged
        archive cost the scan and nothing else.
        """
        lst = getattr(self, "cp_f2_list", None)
        body_lay = getattr(self, "cp_f2_body_lay", None)
        if lst is None or body_lay is None:
            return
        rows = scan_history_dir(dps_dir())
        fp = tuple((str(r.get("path")), r.get("mtime", 0.0), r.get("size", 0))
                   for r in rows)
        if not force and fp == getattr(self, "_cp_f2_fp", None):
            return
        self._cp_f2_fp = fp

        entries = boss_entries(rows)
        self._cp_f2_entries = entries
        lst.blockSignals(True)
        lst.clear()
        for entry in entries:
            item = QtWidgets.QListWidgetItem(list_text(entry))
            item.setToolTip(entry["boss"])
            item.setData(QtCore.Qt.UserRole, entry["boss"])
            item.setSizeHint(QtCore.QSize(0, 26))
            lst.addItem(item)

        if not entries:
            lst.blockSignals(False)
            self._cp_f2_clear_body()
            self._cp_f2_set_char_box(None)
            empty = QtWidgets.QLabel(
                "No archived boss fights yet. Kill a boss and it is saved here.")
            empty.setAlignment(QtCore.Qt.AlignCenter)
            empty.setStyleSheet(
                f"color: {theme.DIM}; font-size: 12px; padding: 40px 0;")
            body_lay.addWidget(empty)
            body_lay.addStretch(1)
            return

        # The list is the selector, so the right column answers for one boss.
        want = getattr(self, "_cp_f2_selected", "") or entries[0]["boss"]
        idx = next((i for i, e in enumerate(entries) if e["boss"] == want), 0)
        lst.setCurrentRow(idx)
        lst.blockSignals(False)
        self._cp_f2_show_boss(entries[idx]["boss"])

    def _cp_f2_clear_body(self) -> None:
        """Empty the right column, so one boss's section is all that remains."""
        body_lay = getattr(self, "cp_f2_body_lay", None)
        if body_lay is None:
            return
        while body_lay.count():
            item = body_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _cp_f2_show_boss(self, boss: str) -> None:
        """Draw ONLY the chosen boss on the right."""
        body_lay = getattr(self, "cp_f2_body_lay", None)
        if body_lay is None:
            return
        self._cp_f2_clear_body()
        entry = next((e for e in getattr(self, "_cp_f2_entries", [])
                      if e["boss"] == boss), None)
        if entry is None:
            self._cp_f2_set_char_box(None)
            return
        self._cp_f2_selected = boss
        self._cp_f2_set_char_box(entry)
        body_lay.addWidget(self._cp_f2_section(entry))
        body_lay.addStretch(1)
        scroll = getattr(self, "cp_f2_scroll", None)
        if scroll is not None:
            scroll.verticalScrollBar().setValue(0)

    def _cp_f2_selected_changed(self, current, _previous=None) -> None:
        """The boss list is the selector: show that one boss on the right."""
        if current is None:
            return
        boss = current.data(QtCore.Qt.UserRole) or ""
        if boss and boss != getattr(self, "_cp_f2_selected", ""):
            self._cp_f2_show_boss(boss)

    def _cp_f2_set_char_box(self, entry: dict | None) -> None:
        body = getattr(getattr(self, "cp_f2_char_box", None), "body_label", None)
        if body is not None:
            body.setText(char_dps_text((entry or {}).get("chars") or [])
                          or "No character damage yet")

    def _cp_f2_section(self, entry: dict) -> QtWidgets.QWidget:
        """One boss: heading, facts line, then its rows grouped by character."""
        sec = QtWidgets.QFrame()
        sec.setObjectName("FightsV2Section")
        sec.setStyleSheet(
            f"QFrame#FightsV2Section {{ background: {theme.PANEL_LOW}; "
            f"border: 1px solid {theme.BORDER}; border-radius: 6px; }}")
        lay = QtWidgets.QVBoxLayout(sec)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(3)

        head = QtWidgets.QLabel(entry["boss"])
        head.setStyleSheet(
            f"font-size: 14px; font-weight: 800; color: {theme.ACCENT_LIGHT}; "
            f"background: transparent;")
        lay.addWidget(head)
        facts = QtWidgets.QLabel(facts_line(entry))
        facts.setStyleSheet(
            f"font-size: 10px; color: {theme.MUTED}; font-family: {_MONO}; "
            f"background: transparent;")
        lay.addWidget(facts)

        table = QtWidgets.QGridLayout()
        table.setContentsMargins(0, 6, 0, 0)
        table.setHorizontalSpacing(14)
        table.setVerticalSpacing(3)
        for col, title, align in (
                (0, "FIGHT", QtCore.Qt.AlignLeft),
                (1, "DMG", QtCore.Qt.AlignRight),
                (2, "DPS", QtCore.Qt.AlignRight),
                (3, "TIME", QtCore.Qt.AlignLeft),
                (4, "RESULT", QtCore.Qt.AlignLeft)):
            lbl = QtWidgets.QLabel(title)
            lbl.setAlignment(align | QtCore.Qt.AlignVCenter)
            lbl.setStyleSheet(
                f"font-size: 9px; font-weight: 800; color: {theme.DIM}; "
                f"letter-spacing: 1px; background: transparent;")
            table.addWidget(lbl, 0, col)
        # Compact columns: the boss name is the heading, so the numbers must not
        # be pushed to the far edge.
        table.setColumnStretch(4, 1)

        line = 1
        for char, fights in group_by_char(entry["fights"]):
            # The group names the character, so no row repeats it.
            group = QtWidgets.QLabel(
                f"[{char or 'Unknown'}]  \u00b7  {len(fights)} "
                + ("fight" if len(fights) == 1 else "fights"))
            group.setStyleSheet(
                f"font-size: 9px; font-weight: 800; color: {theme.MUTED}; "
                f"background: transparent; padding-top: 4px;")
            table.addWidget(group, line, 0, 1, 5)
            line += 1
            for f in fights:
                cells = (
                    (f"#{f['n']}", theme.TEXT, QtCore.Qt.AlignLeft, False),
                    (_dmg_text(f["dmg"]), theme.TEXT, QtCore.Qt.AlignRight, True),
                    (f"{f['dps']:,.0f}", theme.TEXT, QtCore.Qt.AlignRight, True),
                    (_time_text(f["time"]), theme.DIM, QtCore.Qt.AlignLeft, True),
                    ("KILLED" if f["killed"] else "FAILED",
                     theme.GOOD if f["killed"] else theme.DANGER,
                     QtCore.Qt.AlignLeft, False),
                )
                for col, (text, color, align, mono) in enumerate(cells):
                    lbl = QtWidgets.QLabel(text)
                    fam = f"font-family: {_MONO};" if mono else ""
                    lbl.setStyleSheet(
                        f"{fam} font-size: 10.5px; "
                        f"font-weight: {'800' if col == 4 else '600'}; "
                        f"color: {color}; background: transparent;")
                    if col == 0:
                        lbl.setToolTip(f"{f['name']}  \u00b7  {f['duration']:.1f}s")
                    lbl.setAlignment(align | QtCore.Qt.AlignVCenter)
                    table.addWidget(lbl, line, col)
                line += 1

        lay.addLayout(table)
        return sec
