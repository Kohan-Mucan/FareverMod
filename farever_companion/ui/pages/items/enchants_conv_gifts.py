"""The Trades card's gift list: the left column of `_build_conv_table`.

Each gift family, then its Lesser and Major gift with the trade that gift
buys (Corrupted ±20 / ±40, Blighted ±32 / ±64). Its own module because the
Trades card is two pieces of paint — the twelve-pair matrix in
`enchants_rows` and this column — and because the row file sits on the line
budget; the matrix and the cash-in/drop tables around it stay where they are.
"""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from ... import theme
from ....data import items as idata
from .support import MONO_CSS


def conv_gift_list(convs: list[dict]) -> QtWidgets.QWidget:
    """The card's left column: each gift family, then its Lesser and
    Major gift with the trade that gift buys (Corrupted ±20 / ±40,
    Blighted ±32 / ±64).

    The two numbers are their OWN columns at one size, so the + and −
    read straight down the block instead of trailing each name at its
    own width. Names and values come from the rows themselves, so a
    re-scan moves them."""
    box = QtWidgets.QWidget()
    gl = QtWidgets.QGridLayout(box)
    gl.setContentsMargins(0, 0, 0, 0)
    gl.setHorizontalSpacing(8)
    gl.setVerticalSpacing(2)
    r = 0
    for key in ("corrupted", "blighted"):
        fam = [c for c in convs if c.get("family") == key]
        if not fam:
            continue
        if r:
            gl.setRowMinimumHeight(r, 8)     # air between the families
            r += 1
        head = QtWidgets.QLabel(key.upper())
        head.setObjectName("Mono")
        head.setStyleSheet(
            f"color:{theme.ACCENT};{MONO_CSS}font-size:11px;"
            "font-weight:700;letter-spacing:1px;background:transparent;")
        gl.addWidget(head, r, 0, 1, 3, QtCore.Qt.AlignLeft)
        r += 1
        for slot, major in (("rare", False), ("epic", True)):
            gift = fam[0].get(slot) or {}
            gid = gift.get("item") or ""
            gval = gift.get("value") or 0
            gname = ((idata.item(gid) or {}).get("name") or gid) \
                if gid else ""
            if not (gname and gval):
                continue
            # the family word is the heading's, not the line's:
            # 'LESSER GIFT' under CORRUPTED, not 'LESSER CORRUPTED
            # GIFT' three times down the block. The Major gift sits
            # a step down — the Lesser one is what the tabs price
            label = " ".join(
                gname.replace(key.capitalize(), "").split())
            name = QtWidgets.QLabel(label.upper())
            name.setObjectName("Mono")
            name.setStyleSheet(
                f"color:{theme.DIM if major else theme.TEXT};{MONO_CSS}"
                f"font-size:{11 if major else 12}px;letter-spacing:1px;"
                "padding-left:8px;background:transparent;")
            gl.addWidget(name, r, 0, QtCore.Qt.AlignLeft)
            for ci, (txt, col) in enumerate(
                    ((f"+{gval}", theme.ACCENT),
                     (f"−{gval}", theme.DANGER)), start=1):
                val = QtWidgets.QLabel(txt)
                val.setObjectName("Mono")
                val.setStyleSheet(
                    f"color:{col};{MONO_CSS}font-size:12px;"
                    "font-weight:700;background:transparent;")
                gl.addWidget(val, r, ci, QtCore.Qt.AlignLeft)
            r += 1
    return box
