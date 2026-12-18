"""Pure row helpers for the Entity HUD list (no `self` state).

Split out of `entity_gather.py` to keep that file under the UI line budget.
"""
from __future__ import annotations

import dataclasses

from ...core import chest_resolver
from ...data import names
from ..tracker import is_goldorb_track_key, track_id_part


def _target_in_saved_group(settings, profile, key) -> bool:
    """True when the tracked key's own id is a child still held in a
    saved chest-orb group for this profile. Reads only the id part of
    the key (never coords/label - see `track_id_part`); a settings
    object with no group store reads as "not held". Never raises."""
    tid = track_id_part(key)
    if not tid or not is_goldorb_track_key(key):
        return False
    fn = getattr(settings, "get_chest_orb_groups", None)
    if not callable(fn):
        return False
    try:
        groups = fn(profile) or {}
    except Exception:
        return False
    for kids in groups.values():
        for k in kids or []:
            if isinstance(k, dict) and k.get("id") == tid:
                return True
    return False


def _dev_hud_log(line: str) -> None:
    """Dev start only: one [entity-hud] line (crash_log.dev_line)."""
    from ...runtime import crash_log
    crash_log.dev_line("entity-hud", line)


def one_row_per_activity(rows):
    """ONE row per activity: a live end chest (`..._ChestOrb_13_Chest_1`) and
    its own base (`..._ChestOrb_13`) are the same chest, so they collapse into
    one row named for the base ("Chest Orb 13", never "Chest Orb 13 1").

    No name list here decides this. The base name comes from the existing
    classifiers: the resolver (`core/chest_resolver.activity_base_id`)
    names an end chest's base (None for a bare base), and the groups module
    (`core/chest_orb_groups.activity_base_id`) strips the same tail while
    keeping the id spelling. Whether that base is an activity base comes
    from the one ring-fenced orb test (`core/chest_resolver.is_event_orb_id`):
    probing `<base>_Orb_1` is True only for activity bases, because only
    they name orbs. A PLAIN zone chest (`W1_Siagarta_Chest_1`) has a plain
    zone base: the probe is False, so it never folds and keeps its own
    row - folding it would put every chest in the zone on one row named
    "W 1 Siagarta" (the 2026-12-11 regression where the CHESTS group lost
    its rows).

    Order is kept (rows arrive nearest first), the base row keeps its own
    spelling, and any fault returns the plain list: never raises.
    """
    try:
        from ...core.chest_orb_groups import activity_base_id as _base_of

        def _end_base(cid: str) -> str:
            # A spawned orb is never an end chest. The resolver names the
            # base (lowercase); the groups base keeps the spelling and
            # must name the same base, else this is not a plain end chest.
            # The base folds only when it is an activity base (probe).
            if chest_resolver.is_event_orb_id(cid):
                return ""
            base = chest_resolver.activity_base_id(cid)
            if not base:
                return ""                 # a bare base or a plain chest
            spelled = _base_of(cid)
            if not spelled or spelled.casefold() != base:
                return ""
            if chest_resolver.is_event_orb_id(spelled + "_Orb_1"):
                return spelled
            return ""

        plain = {(getattr(r, "chest_id", "") or "").casefold()
                 for r in rows
                 if not _end_base(getattr(r, "chest_id", "") or "")}
        out, seen = [], set()
        for r in rows:
            cid = getattr(r, "chest_id", "") or ""
            if not cid:
                continue                      # a bad row is skipped
            base = _end_base(cid)
            if not base:
                out.append(r)                 # plain chest: its own row
                continue
            key = base.casefold()
            if key in plain or key in seen:
                continue                      # the base row is already listed
            seen.add(key)
            out.append(r if base == cid else dataclasses.replace(r, chest_id=base))
        return out
    except Exception:
        return list(rows)

def gold_orb_rows(gold_orbs, xyz=None) -> list[dict]:
    """One row per burst orb of an open chest: its own id, name and own
    distance. An EMPTY list when there are no burst orbs - the GOLD ORBS
    group is then absent (no header, no blank row), never an empty shell.
    Never raises: a malformed entry is skipped."""
    import math as _math
    out = []
    for c in gold_orbs or []:
        if not isinstance(c, dict):
            continue
        try:
            tx, ty, tz = float(c["x"]), float(c["y"]), float(c["z"])
        except (KeyError, TypeError, ValueError):
            continue
        cid = str(c.get("id") or "")
        if not cid:
            continue
        d = None
        if xyz:
            try:
                d = _math.hypot(tx - xyz[0], ty - xyz[1])
            except (TypeError, ValueError, IndexError):
                d = None
        out.append({"id": cid,
                    "label": c.get("label") or names.goldorb_label(cid),
                    "x": tx, "y": ty, "z": tz, "dist": d})
    return out
