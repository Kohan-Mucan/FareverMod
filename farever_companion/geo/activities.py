"""Static world-activity (quest) index: id -> name, kind, zone, position.

Reads `activity_locs.json` (prefab scan). Live completion state comes from
`core.activity_progress`; an id missing from the live map is undiscovered,
so it counts as undone.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache

_ORB_NUM_RE = re.compile(r"_orb_(\d+)$", re.IGNORECASE)


@dataclass(frozen=True)
class Activity:
    id: str
    name: str
    kind: str
    zone: str
    x: float
    y: float
    z: float
    objectives: tuple = ()
    goal_refs: tuple = ()

    def dist2d(self, x: float, y: float) -> float:
        return math.hypot(self.x - x, self.y - y)


KIND_LABELS = {
    "WorldCamp": "Camp",
    "WorldPlant": "Plant",
    "WorldElite": "Elite",
    "FightStone": "Fight Stone",
    "ChestOrb": "Chest Orb",
    "TimerCollectRun": "Time Trial",
    "Ascension": "Ascension",
    "MountRush": "Mount Rush",
    "Snowball": "Snowball",
    "DialogQuest": "Quest",
}


def kind_label(kind: str) -> str:
    return KIND_LABELS.get(kind or "", (kind or "Activity").replace("World", ""))


# Quest row icon per activity kind (atlas_minimap_01 names).
# Picked to match the icons the game map shows for each kind.
QUEST_ICONS = {
    "WorldElite": "activity_skull",
    "FightStone": "activity_lock",
    "ChestOrb": "activity_castle",
    "TimerCollectRun": "activity_ring",
    "Ascension": "activity_target",
    "WorldCamp": "activity_swords",
    "WorldPlant": "activity_skull",
    "MountRush": "activity_exclamation_green",
    "Snowball": "snowball_banner_snowflake",
    "DialogQuest": "activity_exclamation",
}


def quest_icon(kind: str) -> str:
    return QUEST_ICONS.get(kind or "", "box")


# Shown when a quest is marked done (same green check the game map uses).
DONE_ICON = "activity_check"


# Goal refs that do not map to a world-activity kind still get their own
# coloured atlas icon. "Talk to <NPC>" uses the teal chat bubble: the plain
# `activity_exclamation` sprite is grey and read as a missing icon.
DIALOG_GOAL_ICONS = {
    "NpcTalked": "activity_chat",
}


# NPC dialog quests all share kind "DialogQuest"; the icon comes from their
# objective type so a kill quest, a gathering quest and a talk quest do not
# all look like the same "!" marker.
DIALOG_GOAL_KINDS = {
    "KillBoss": "WorldElite",        # skull: kill a boss
    "FoeNbKills": "WorldElite",      # skull: eliminate named targets
    "FoeKilledOnce": "WorldCamp",    # swords: slay N foes
    "ItemOwned": "ChestOrb",         # chest/castle: collect items
    "CatchCritter": "TimerCollectRun",  # ring: catch a critter
}


def activity_icon(a) -> str:
    """Atlas icon name for one quest/activity row or map pin."""
    kind = getattr(a, "kind", "") or ""
    if kind == "DialogQuest":
        for ref in getattr(a, "goal_refs", ()) or ():
            direct = DIALOG_GOAL_ICONS.get(str(ref))
            if direct:
                return direct
            mapped = DIALOG_GOAL_KINDS.get(str(ref))
            if mapped:
                return quest_icon(mapped)
        return quest_icon(kind)
    return quest_icon(kind)


def clean_name(name: str, kind: str) -> str:
    """Drop a generated ``<Kind> — `` prefix from an activity name.

    The game data names some activities after their kind plus the place, e.g.
    ``Elite — High Peaks Of Obral 1``. The HUD already shows the kind on the
    tracked row and the icon carries it elsewhere, so the readable name is the
    place part: ``High Peaks Of Obral 1``. The same rule applies to every kind
    (Ascension, Chest Orb, Time Trial, Fight Stone, Snowball, ...).
    """
    label = KIND_LABELS.get(kind or "", "")
    if not label or not name:
        return name
    for sep in (" — ", " – ", " - "):
        prefix = label + sep
        if name.startswith(prefix):
            rest = name[len(prefix):].strip()
            return rest or name
    return name


def track_key(a: Activity) -> str:
    """Tracker/minimap waypoint key for an activity: 'x,y,z|name|id'."""
    return f"{a.x:.1f},{a.y:.1f},{a.z:.1f}|{a.name}|{a.id}"


def live_orb_target(elements, activity_id: str | None):
    """Next live event orb for a tracked activity: (x, y, z, orb_num) or None.

    A TimerCollectRun / ChestOrb activity that the player starts spawns live
    orbs under the same base id (`..._TimerCollectRun_15_Orb_1`). The tracked
    activity follows the lowest-numbered enabled orb (the chain's start orb
    is never a target), the same walk a clicked gold orb does.
    """
    if not elements or not activity_id:
        return None
    from ..core.chest_orb_groups import activity_base_id, _is_start_orb
    from ..core.chest_resolver import ORB_DONE_STATES
    best = None
    best_num = None
    best_n = 1 << 30
    for e in elements:
        eid = str(getattr(e, "elem_id", "") or "")
        if not eid or activity_base_id(eid) != activity_id:
            continue
        if _is_start_orb(eid):
            continue
        if str(getattr(e, "state", "") or "").lower() in ORB_DONE_STATES:
            continue
        m = _ORB_NUM_RE.search(eid)
        n = int(m.group(1)) if m else (1 << 30)
        if best is None or n < best_n:
            best, best_n = e, n
            best_num = int(m.group(1)) if m else None
    if best is None:
        return None
    try:
        return (float(best.x), float(best.y), float(getattr(best, "z", 0.0)), best_num)
    except (TypeError, ValueError):
        return None


@lru_cache(maxsize=1)
def load_activities() -> list[Activity]:
    """All world activities with a world position."""
    from ..data import cdb
    rows = cdb.lines("activity_locs")
    if isinstance(rows, dict):
        rows = next((v for v in rows.values() if isinstance(v, list)), [])
    out = []
    for m in rows or []:
        if not isinstance(m, dict):
            continue
        try:
            x, y = float(m["x"]), float(m["y"])
            z = float(m.get("z", 0.0))
        except (KeyError, TypeError, ValueError):
            continue
        aid = str(m.get("id") or "")
        if not aid:
            continue
        kind = str(m.get("kind") or "")
        out.append(Activity(
            id=aid,
            name=clean_name(str(m.get("name") or aid), kind),
            kind=kind,
            zone=str(m.get("zone") or ""),
            x=x, y=y, z=z,
        ))
    out.extend(load_dialog_quests())
    return out


@lru_cache(maxsize=1)
def load_dialog_quests() -> list[Activity]:
    """Named NPC dialog quests scanned from the world prefabs.

    The prefab scan writes `dialog_quests.json` beside `activity_locs.json`.
    A missing or broken file gives no rows, never an error.
    """
    import json
    rows = None
    try:
        from ..data import cdb
        rows = cdb.lines("dialog_quests")
    except Exception:
        rows = None
    if not rows:
        try:
            from .. import paths
            path = paths.activity_locs_path().parent / "dialog_quests.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            rows = data.get("quests") if isinstance(data, dict) else data
        except Exception:
            return []
    out = []
    for m in rows or []:
        if not isinstance(m, dict):
            continue
        try:
            x, y = float(m["x"]), float(m["y"])
            z = float(m.get("z", 0.0))
        except (KeyError, TypeError, ValueError):
            continue
        aid = str(m.get("id") or "")
        name = str(m.get("name") or "")
        if not aid or not name:
            continue
        texts = tuple(
            str(o.get("text") or "").strip()
            for o in (m.get("objectives") or [])
            if isinstance(o, dict) and str(o.get("text") or "").strip())
        refs = tuple(
            str(o.get("ref") or "")
            for o in (m.get("objectives") or [])
            if isinstance(o, dict) and str(o.get("ref") or "")
        )
        out.append(Activity(
            id=aid,
            name=name,
            kind="DialogQuest",
            zone=str(m.get("zone") or ""),
            x=x, y=y, z=z,
            objectives=texts,
            goal_refs=refs,
        ))
    return out


DONE_CONFIRM_S = 4.0
_activity_done_pending: dict = {}


def auto_mark_done(states, done_list, owner=None, now: float = 0.0,
                   confirm_s: float = DONE_CONFIRM_S) -> bool:
    """Save live-completed activity ids into `done_list`.

    A completion is trusted only after the SAME set of newly completed ids
    has read true for `confirm_s` seconds. A failed read or a short mass
    flip marks nothing. Returns True when `done_list` changed.
    """
    pend = _activity_done_pending
    if not states:
        pend.pop(owner, None)
        return False
    known = {a.id for a in load_activities()}
    done_l = {str(d or "").casefold() for d in (done_list or [])}
    newly = {aid for aid, v in states.items()
             if v and aid in known and aid.casefold() not in done_l}
    if not newly:
        pend.pop(owner, None)
        return False
    rec = pend.get(owner)
    if rec is None or rec[0] != newly:
        pend[owner] = (newly, now)
        return False
    if now - rec[1] < confirm_s:
        return False
    added = False
    fresh = {str(d or "").casefold() for d in (done_list or [])}
    for aid in sorted(newly):
        if aid.casefold() not in fresh:
            done_list.append(aid)
            fresh.add(aid.casefold())
            added = True
    pend.pop(owner, None)
    return added


def undone(states=None, x: float | None = None, y: float | None = None,
           limit: int = 20, done=None) -> list[Activity]:
    """Undone activities (not saved done), nearest first.

    The static game-file list is the base. `done` is the persisted completed
    id list; `states` is accepted for callers but never clears the list, so
    a failed or bad live game read cannot blank it.
    """
    done_l = {str(d or "").casefold() for d in (done or [])}
    rows = [a for a in load_activities() if a.id.casefold() not in done_l]
    if x is not None and y is not None:
        rows.sort(key=lambda a: (a.dist2d(x, y), a.name))
    else:
        rows.sort(key=lambda a: (a.zone, a.name))
    return rows[:limit] if limit and limit > 0 else rows
