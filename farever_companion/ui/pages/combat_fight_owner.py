"""Whose fight is it: the character a fight belongs to, and a log's owners.

Split out of `combat_fights_list.py` at its line budget. The rule, not the
page: a fight belongs to the character that fought it, and the list is scoped
to the character loaded today.
"""
from __future__ import annotations

from ...core.dps_archive import session_char


def fight_owner(sess) -> str:
    """The character that fought THIS fight (its own `is_me` row), or "".

    Read off the session, never off the file: a boss log can hold fights from
    more than one character, and a row-level `char` is only the file's.
    """
    try:
        return session_char(sess) or ""
    except Exception:
        return ""


def row_chars(row: dict) -> set[str]:
    """The characters a log holds a fight for, case-folded for matching."""
    chars = row.get("chars")
    if isinstance(chars, list) and chars:
        return {str(c).casefold() for c in chars if str(c).strip()}
    one = row.get("char")
    return {str(one).casefold()} if one else set()


def current_char(host) -> str:
    """The character loaded today, from the live model ("" when unknown)."""
    name = getattr(getattr(host, "model", None), "character_name", "") or ""
    return str(name).strip()


def same_char(a: str, b: str) -> bool:
    """Whether two character names mean the same character.

    The game stamps its own `me` row with a class/session suffix
    ("Kartik Warrior A1b2") while the model holds the plain name ("Kartik"),
    so an exact compare hid a character's own fights. The prefix must end on a
    SPACE - "Mary" must not match "Mary'Lyn".
    """
    a = str(a or "").strip().casefold()
    b = str(b or "").strip().casefold()
    if not a or not b:
        return False
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    return long_.startswith(short + " ")


def scope_rows(rows: list, host) -> list:
    """Only the loaded character's logs: a row's `chars` says what it holds.

    Unscoped when no character is read: an empty name must not hide the list.
    """
    me = current_char(host)
    if not me:
        return rows
    return [r for r in rows if any(same_char(me, c) for c in row_chars(r))]


def no_fights_message(me: str) -> str:
    """The empty list's line: names the character when one is known."""
    if me:
        return (f"No archived fights for {me} yet. Finish a fight on this "
                f"character and it is saved here automatically.")
    return ("No archived fights found in moddata yet. Finish a fight and it "
            "is saved here automatically (per character).")


def char_chip(who: str):
    """A small `[Name]` label naming a fight's own character (None if none)."""
    from PySide6 import QtWidgets

    from .. import theme

    if not who:
        return None
    lbl = QtWidgets.QLabel(f"[{who}]")
    lbl.setToolTip(f"Fought by {who}.")
    lbl.setStyleSheet(f"font-size: 10px; font-weight: 700; "
                      f"color: {theme.ACCENT_LIGHT}; background: transparent;")
    return lbl
