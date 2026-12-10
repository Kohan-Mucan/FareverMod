"""Gold orbs that burst out of a chest orb, grouped under that chest.

When a chest orb is opened, the game spawns a few gold orbs around it
(usually 3, but not always, so this never assumes a count). This module is
the pure matching half: given the previous 1 Hz tick's live event orbs and
the current tick's, it works out

* which chests were opened between the two ticks - an end chest
  (`..._ChestOrb_12_Chest_1`, an `ent.interactible.Chest`) whose state
  goes from Closed to Locked (the real game's opened read: it does not
  vanish and does not read opened), any other opened state already
  accepted, a start orb seen opening, or a vanish while the player
  stood at it (a vanish far from the player is a read-range unload,
  not an opening). A chest that reads Locked at START with orbs that
  carry its activity name already live also counts: chests are often
  opened before the app starts, so the Closed -> Locked moment may
  never happen while it runs; the named orbs themselves prove the
  open. A chest that reads Closed never counts that way, and a Locked
  chest with no named orbs opens nothing;
* which gold orbs are NEW this tick (an id the previous tick never
  showed) and belong to such a chest. The activity name is the only
  link: an orb whose id is `<activity>_Orb_<n>` belongs to that chest
  wherever it lands - those load long after the open (94 m, 180 m and
  further seen live), so no time window, distance or floor applies to
  them. Only a foreign orb (no activity-name link) needs the short
  watch window (about 5 s) plus the old 15 m / same-floor scatter guess.

No process reads and no Qt here: `OverlayManager._orb_tick` feeds it the
`live_chest_orbs()` it already reads, keeps the returned groups in the
profile's saved data, and publishes one waypoint marker per orb.
Keeping the rules here
makes them testable without a live game.
"""
from __future__ import annotations

import math

from .chest_resolver import ORB_DONE_STATES, is_event_orb_id

# A chest orb's gold orbs burst out within about this radius of it ...
ATTACH_RADIUS_M = 15.0
# ... and within about this time of the chest being opened ...
WATCH_WINDOW_S = 5.0
# ... on the same floor. The needle's same-level threshold
# (ui.nav_needle.LEVEL_DZ) is the app's one "same floor" number.
SAME_FLOOR_DZ = 3.0

# How close the PLAYER must be to a chest orb that vanished from the scene
# for the vanish to count as an opening. A vanish alone is not an opening:
# an orb also disappears when it leaves the read range, and arming a 5 s
# watch from that attaches the next pre-existing gold orb that loads
# nearby (a false child before any chest was opened). A real opening by
# definition happens at the chest, so the player is standing at it.
# 15 m is the burst radius above (the player interacts from beside the
# chest, never from its centre).
OPEN_PLAYER_DIST_M = 15.0

# States that mean "opened" for the chest that starts the burst. A start orb
# reads Disabled before its run starts too (see docs/CHEST_ORB_LOGIC.md), so
# only the end chest's own opened state - or the chest VANISHING from the
# scene - counts as opened; a start orb merely reading Disabled does not.
# "locked" is the real game's read for an END CHEST once opened: before
# open `ent.interactible.Chest ..._ChestOrb_12_Chest_1` reads Closed, and
# after open the same chest reads Locked at the same spot - it does not
# vanish and does not read opened (live report, 10 Dec 2026). Locked
# counts on the Closed -> Locked transition, and also when the chest
# READS Locked at start (`locked_at_start`) with orbs that carry its
# activity name already live: chests are often opened before the app
# starts, so that transition may never be seen while it runs, and the
# named orbs prove the open. The tick opens such a watch only when a
# live orb carries the chest's name (activity-name rule, any distance,
# any floor, no window); a Closed chest never does, and Locked alone
# opens nothing.
OPENED_STATES = ("opened", "open", "looted", "completed")
CLOSED_STATE = "closed"
LOCKED_STATE = "locked"

# Orbs that carry the watching chest's own activity name can load long
# after the open, so their watch lasts far longer than the 5 s near-open
# window - but it is still bounded. 300 s fits one chest run (open the
# chest, the burst loads in around it, walk the burst and collect it)
# with room to spare, while a watch that matched nothing in 5 minutes
# is a stale read, not a slow load: it must end, so the watch list can
# never grow by one entry per chest for a whole session. A chest that
# is still truly open re-arms on its next Locked-at-start tick.
ACTIVITY_WATCH_S = 300.0


def _is_done_state(state) -> bool:
    return (state or "").lower() in ORB_DONE_STATES


def _is_start_orb(orb_id: str) -> bool:
    """A chain's entry point (`_StartOrb_1`, `_Start_2`, bare `_Start`) -
    the chest you open to spawn its orbs."""
    low = (orb_id or "").lower()
    return ("_startorb" in low or low.endswith("_start")
            or "_start_" in low)


import re as _re

_ORB_TAIL_RE = _re.compile(
    r"_(?:startorb|orb|start|chest)(?:_\d+)?$", _re.IGNORECASE)


def activity_base_id(orb_id: str | None) -> str:
    """The activity base a spawned orb (or end chest) belongs to: its id
    minus the ``_StartOrb_<n>`` / ``_Orb_<n>`` / ``_Start`` / ``_Chest_<n>``
    tail (`..._ChestOrb_12_Chest_1` -> `..._ChestOrb_12`). The chest row in the
    static index (and therefore the groups dict, the list lookup and the
    saved format) is keyed by this base - ``..._ChestOrb_1`` - never by a
    spawned orb's own id (``..._ChestOrb_1_StartOrb_1``). Returns the id
    unchanged when it carries no orb tail, and "" for no id."""
    return _ORB_TAIL_RE.sub("", orb_id or "")


def _is_end_chest(orb_id: str) -> bool:
    """A reward end chest (`..._ChestOrb_12_Chest_1`) - the real chest the
    player opens, an `ent.interactible.Chest`, not a spawned gold orb.
    Same `_Chest` segment rule as chest_resolver.is_event_orb_id: a real
    `_Chest`/`_Chest_<n>` tail, never the `_chest` inside `chestorb`."""
    return bool(_re.search(r"_chest(?:_\d+)?$", (orb_id or "").lower()))


def _same_floor(z1: float, z2: float) -> bool:
    return abs((z1 or 0.0) - (z2 or 0.0)) <= SAME_FLOOR_DZ


def _close(ax, ay, az, bx, by, bz) -> bool:
    """Within ATTACH_RADIUS_M on the ground plane and on the same floor."""
    return (math.hypot((ax or 0.0) - (bx or 0.0),
                       (ay or 0.0) - (by or 0.0)) <= ATTACH_RADIUS_M
            and _same_floor(az, bz))


def opened_chests(prev, cur, player_xyz=None) -> list[dict]:
    """Chest orbs opened between two consecutive live ticks.

    `prev`/`cur` are the ticks' live event orbs (objects with elem_id, x, y,
    z, state); `player_xyz` is the player's (x, y, z) this tick (may be
    None when unlocated). A chest orb counts as opened when it was present
    and not done last tick and is now either gone from the scene or in an
    opened state, AND it is a start orb (the chest that spawns the burst):
    the chain's collectible orbs turning done means they were picked up,
    not opened, and a start orb merely reading Disabled is its pre-run
    state, not an opening.

    `cur` also says which chests read Locked at START: an end chest
    already Locked this tick whose activity name a live gold orb
    carries opens a watch with `how` "locked-at-start" (the orbs prove
    the open; no state change is needed). A chest read Closed at start
    never counts that way, and a Locked chest with no named orb opens
    nothing. The two-tick transition rules below read `prev`/`cur` as
    before.

    A VANISH only counts while the player stands at the chest
    (`OPEN_PLAYER_DIST_M` on the ground plane): an orb that vanishes far
    from the player has left the read range, and arming a watch from that
    attaches the next pre-existing gold orb that loads nearby as a false
    child. With no player position at all, a vanish is never an open -
    the tick is skipped for that orb. An opened STATE read live counts
    at any distance - the element itself says it opened.

    Returns [{id, x, y, z, how}] spots (`how` is "state" or "vanished";
    last seen position for a vanished chest, live position for one still
    readable as opened). `id` is the start orb's own id; the tick keys
    the saved group by `activity_base_id(id)`.
    """
    cur_by_id = {}
    for e in cur or []:
        eid = getattr(e, "elem_id", None)
        if eid:
            cur_by_id.setdefault(eid, e)
    out = []
    for e in prev or []:
        eid = getattr(e, "elem_id", None)
        is_end = _is_end_chest(eid or "")
        if not eid or not (is_end or _is_start_orb(eid)):
            continue
        prev_state = (getattr(e, "state", "") or "").lower()
        if _is_done_state(prev_state):
            continue                 # already done last tick: not a new opening
        now = cur_by_id.get(eid)
        if now is not None:
            now_state = (now.state or "").lower()
            if is_end:
                # The real game's end-chest open: Closed -> Locked, at
                # any player distance (the element itself says it
                # opened). Any other opened state accepted before
                # still counts. A bare Locked with no Closed before it
                # does NOT count - the transition is the signal.
                if now_state == LOCKED_STATE and prev_state != CLOSED_STATE:
                    continue
                if now_state not in OPENED_STATES and now_state != LOCKED_STATE:
                    continue             # still there and not opened
                out.append({"id": eid, "x": e.x, "y": e.y, "z": e.z,
                            "how": "locked" if now_state == LOCKED_STATE
                            else "state"})
                continue
            if now_state not in OPENED_STATES:
                continue             # still there and not opened
            out.append({"id": eid, "x": e.x, "y": e.y, "z": e.z,
                        "how": "state"})
            continue
        # Vanished: an opening only if the player stood at the chest.
        # No player position at all means no proof the player stood
        # there, so a vanish alone never counts as an open this tick.
        if player_xyz is None:
            continue
        d = math.hypot((e.x or 0.0) - player_xyz[0],
                       (e.y or 0.0) - player_xyz[1])
        if d > OPEN_PLAYER_DIST_M:
            continue
        out.append({"id": eid, "x": e.x, "y": e.y, "z": e.z,
                    "how": "vanished"})
    # Locked at start: the chest was opened before the app started, so
    # no Closed -> Locked moment will be seen. The named orbs in this
    # tick's live read prove the open (the tick only arms the watch
    # when its activity-name offers below are non-empty). One watch per
    # chest the two-tick pass did not already open; a read that is not
    # Locked, and a Locked chest with no named orb live, open nothing.
    live_bases = {activity_base_id(eid) for eid in cur_by_id
                  if eid and is_event_orb_id(eid) and not _is_start_orb(eid)
                  and not _is_done_state(getattr(cur_by_id[eid], "state", ""))}
    have = {o["id"] for o in out}
    for e in cur or []:
        eid = getattr(e, "elem_id", None)
        if not eid or eid in have or not _is_end_chest(eid):
            continue
        if (getattr(e, "state", "") or "").lower() != LOCKED_STATE:
            continue
        if activity_base_id(eid) not in live_bases:
            continue
        out.append({"id": eid, "x": e.x, "y": e.y, "z": e.z,
                    "how": "locked-at-start"})
        have.add(eid)
    return out


def new_gold_orbs(prev, cur) -> list[dict]:
    """Gold orbs that appear for the first time between two ticks: event
    orbs whose id the previous tick never showed and that are not in a done
    state (a done newborn is a picked-up orb the scan caught late, never a
    burst orb). Returns [{id, x, y, z}] in scene order."""
    prev_ids = {getattr(e, "elem_id", None) for e in (prev or [])}
    out = []
    for e in cur or []:
        eid = getattr(e, "elem_id", None)
        if not eid or eid in prev_ids:
            continue
        if not is_event_orb_id(eid) or _is_start_orb(eid):
            continue
        if _is_done_state(getattr(e, "state", "")):
            continue
        out.append({"id": eid, "x": e.x, "y": e.y, "z": e.z})
    return out


def _near_open_live(watch, now) -> bool:
    """True while the watch's short near-open window is still open.

    A watch stamps `opened_at` when the chest opened and `until` for the
    activity-name life. The near-open fallback lives only inside
    WATCH_WINDOW_S of the open; once that window has passed a foreign
    orb near the chest spot is just a nearby pre-existing orb loading in,
    never a burst child. With no clock supplied, the watch's own
    `near_until` (if the tick stamped one) decides; a watch with no
    window stamp at all keeps the old in-watch behaviour for direct
    callers that pass a pre-filtered live list."""
    if now is not None:
        opened_at = watch.get("opened_at")
        if opened_at is not None:
            return now - opened_at <= WATCH_WINDOW_S
        until = watch.get("until")
        return until is None or now <= until
    return True


def match_why(orb, watches, now=None) -> str:
    """Which rule takes `orb` into a watch: "activity-name" (the orb's id
    is `<activity>_Orb_<n>`, so the NAME is the link - no distance, no
    floor, no activity deadline), "near-open" (foreign orb inside the
    short watch window near an opened chest), or "" when no rule takes
    it. The near-open fallback stops once the open window has passed.
    `match_new_orbs` and `offer_rejection` both read this, so the dev
    log's `why=` always names the rule that decided."""
    own = activity_base_id(orb.get("id"))
    for w in watches or []:
        if own and own == activity_base_id(w.get("id")):
            return "activity-name"
    for w in watches or []:
        if not _near_open_live(w, now):
            continue
        if _close(orb["x"], orb["y"], orb["z"], w["x"], w["y"], w["z"]):
            return "near-open"
    return ""


def offer_rejection(orb, watches, now=None) -> str:
    """Why `orb` does not join any watch, as a short dev-log reason, or ""
    when it does join one. Mirrors `match_new_orbs` exactly: keep the two
    in step - the tick logs this for every orb it offers."""
    if match_why(orb, watches, now):
        return ""
    if watches and now is not None and not any(
            _near_open_live(w, now) for w in watches):
        return "near-open window passed"
    if not watches:
        return "no watch open"
    near = min(watches, key=lambda w: math.hypot(orb["x"] - w["x"],
                                                 orb["y"] - w["y"]))
    d = math.hypot(orb["x"] - near["x"], orb["y"] - near["y"])
    if d > ATTACH_RADIUS_M:
        return (f"too far from {near['id']} ({d:.1f} m > "
                f"{ATTACH_RADIUS_M:.0f} m, different activity)")
    return (f"different floor from {near['id']} "
            f"(dz {abs((orb['z'] or 0.0) - (near['z'] or 0.0)):.1f} m, "
            f"different activity)")


def match_new_orbs(new_orbs, watches, now=None) -> list[tuple[str, dict]]:
    """(chest_id, orb) pairs: each new orb joins one watching chest.

    `watches` is [{id, x, y, z, until, opened_at}] from `opened_chests`
    plus an expiry time; the tick keeps an activity-name watch open for
    ACTIVITY_WATCH_S and lets the near-open fallback live only inside
    WATCH_WINDOW_S of the open (`now` is the tick clock; without it the
    caller's live list is taken as already window-filtered). An orb
    whose activity base
    is the watching chest's own
    (`..._ChestOrb_12_Orb_1` under a `..._ChestOrb_12` watch) joins it at
    any distance and z - the game names its burst orbs after the chest, so
    that id link is stronger than the 15 m / same-floor scatter guess,
    and a burst orb that lands further out is no longer dropped. Any
    other new orb joins the nearest watching chest within
    ATTACH_RADIUS_M on the same floor. An orb matches at most one chest
    (its own activity when it has one, else the nearest), so two chests
    opened together never share an orb. Pairs carry the chest's activity
    BASE id (the key the static index, the saved groups and the Chest /
    Orb list all use)."""
    pairs = []
    for orb in new_orbs or []:
        own = activity_base_id(orb.get("id"))
        best = None
        for w in watches or []:
            wid = activity_base_id(w.get("id"))
            if own and own == wid:
                best = (0.0, wid)        # own activity: distance ignored
                break
            if not _near_open_live(w, now):
                continue          # near-open window has passed
            if not _close(orb["x"], orb["y"], orb["z"], w["x"], w["y"], w["z"]):
                continue
            d = math.hypot(orb["x"] - w["x"], orb["y"] - w["y"])
            if best is None or d < best[0]:
                best = (d, wid)
        if best is not None:
            pairs.append((best[1], orb))
    return pairs


def child_done(child: dict, live_by_id: dict,
               chest_open: bool = False) -> bool:
    """True when a grouped child is collected: its live element reads a
    done state, or it has vanished from the scene.

    `live_by_id` maps elem_id -> element for this tick; `child` carries
    its last seen position. A PRESENT child counts only in a done state.
    A GONE child counts when its chest is open (`chest_open`): the chest
    is proven open, so a burst orb leaving the read is a collection,
    not a read-range unload - no player distance is needed. When the
    chest is not known open, a gone child counts only while the player
    is close enough that a live orb would have been read (under
    ATTACH_RADIUS_M of the player - the same "close enough that it
    SHOULD be in memory" rule the tracker uses for gatherables). The
    caller decides read failure before calling: a failed read never
    reaches here."""
    e = live_by_id.get(child.get("id"))
    if e is not None:
        return _is_done_state(getattr(e, "state", ""))
    if chest_open:
        return True
    px, py = child.get("_px"), child.get("_py")
    if px is None:
        return False
    return math.hypot((child.get("x") or 0.0) - px,
                      (child.get("y") or 0.0) - py) <= ATTACH_RADIUS_M


def clean_groups(raw) -> dict:
    """A saved groups value as {chest_id: [child, ...]}, keeping only
    well-formed entries. Children are {id, x, y, z} dicts; anything else
    (an old file, a hand edit, a corrupt row) is dropped, never raised -
    the groups are a convenience record, and a bad row must not stop the
    profile loading."""
    out: dict[str, list[dict]] = {}
    if not isinstance(raw, dict):
        return out
    # Normalise each key to its activity base id: groups saved by the old
    # tick were keyed by the start orb's own id (`..._StartOrb_1`), which
    # the Chest / Orb list never finds when it looks up the static base
    # (`..._ChestOrb_1`). Merging here heals those saves on first read -
    # the stored shape ({chest id: [{id, x, y, z}]}) does not change.
    merged: dict[str, list] = {}
    for chest_id, kids in raw.items():
        if isinstance(kids, list):
            merged.setdefault(activity_base_id(str(chest_id or "")), [])
            merged[activity_base_id(str(chest_id or ""))].extend(kids)
    raw = merged
    for chest_id, kids in raw.items():
        if not chest_id or not isinstance(kids, list):
            continue
        cleaned = []
        seen = set()
        for k in kids:
            if not isinstance(k, dict):
                continue
            kid = str(k.get("id") or "")
            if not kid or kid in seen:
                continue
            try:
                x, y, z = float(k["x"]), float(k["y"]), float(k.get("z") or 0.0)
            except (KeyError, TypeError, ValueError):
                continue
            seen.add(kid)
            cleaned.append({"id": kid, "x": x, "y": y, "z": z})
        if cleaned:
            out[str(chest_id)] = cleaned
    return out
