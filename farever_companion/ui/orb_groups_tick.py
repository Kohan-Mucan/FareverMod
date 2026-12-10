"""Chest-orb gold-orb grouping tick for the OverlayManager.

Split out of `overlay_manager.py` (its UI line budget): the manager owns
the tick timers, this mixin owns one concern inside the existing 1 Hz
`_orb_tick` - grouping the gold orbs that burst out of an opened chest
orb under that chest in the Chest / Orb list, and one waypoint
marker per orb (see `core/chest_orb_groups.py` for the pure matching rules).

Needs from the manager: `s` (settings), `model`, `tracker`, and the
session fields `_orb_group_prev` / `_orb_group_watches` /
`_orb_group_profile` (set in `__init__`).
"""
from __future__ import annotations

import copy
import re
import time

from ..core import chest_orb_groups as g
from ..core.chest_resolver import ORB_DONE_STATES, is_event_orb_id
from ..data import names


def _dev_group_log(line: str) -> None:
    """One [chest-orb-group] line in the run.log dev log (run-log.bat
    only); shared writer, never raises (crash_log.dev_line)."""
    from ..runtime import crash_log
    crash_log.dev_line("chest-orb-group", line)


# A watched chest that sits unchanged gets at most one summary line
# every SUMMARY_EVERY_S seconds, and none at all while it is active.
SUMMARY_EVERY_S = 300.0
# Hard bound on open watches (item 3): entries are added one per
# opened chest, so without a cap the list grows all session.
# 64 live watches is far more than one chest run opens at once.
MAX_WATCHES = 64


def _is_start_orb(orb_id: str | None) -> bool:
    # A chain's entry point (_StartOrb_1, _Start_2, bare _Start).
    return bool(re.search(r"_(?:startorb|start)(?:_\d+)?$", orb_id or "", re.IGNORECASE))


# --- goldorb chains (TimerCollectRun / ChestOrb) ---------------------------
# No automatic target, ever: a collected tracked gold orb takes NO new
# target by itself. The grouping tick below keeps the group and the
# waypoint markers; only a tap on an orb row sets a target. The old
# chain walk (`next_goldorb`) that handed the needle to the next orb in
# line is removed with item 2 of the review fixes.


class OrbGroupTickMixin:
    """The grouping tick: `_chest_orb_group_tick` (called from `_orb_tick`
    on the same live read - no extra scan) and `_reset_orb_groups`
    (detach / character change)."""

    def _reset_orb_groups(self) -> None:
        """Drop the session grouping memory (last tick + open watches) -
        a detach or character change must not match the old scene's orbs
        against the new one's. Saved groups live in the profile and are
        untouched."""
        self._orb_group_prev = []
        self._orb_group_prev_chests = []
        self._orb_group_watches = []
        self._orb_group_profile = None
        self._orb_group_quiet_since = 0.0
        self._orb_group_summary_at = 0.0
        self._orb_group_marker_sig = None

    def _chest_orb_group_tick(self, profile) -> None:
        """Guarded entry: a fault is logged and swallowed, never raised.

        A chest open must never raise into the 1 Hz orb tick. The body
        keeps the prev reads so the NEXT tick still works: on a fault the
        last live reads are re-kept where the body had already taken them.
        """
        try:
            self._chest_orb_group_tick_body(profile)
        except Exception as exc:            # never raise out of the tick
            _dev_group_log(f"TICK ERROR {exc!r}")
            try:
                import traceback
                _dev_group_log(
                    "TICK ERROR trace start\n"
                    + "".join(traceback.format_exception(exc))
                    + "TICK ERROR trace end")
            except Exception:
                pass

    def _chest_orb_group_tick_body(self, profile) -> None:
        """Group the gold orbs that burst out of an opened chest orb under
        that chest (core/chest_orb_groups.py) and mark each one.

        Runs inside the existing 1 Hz `_orb_tick` on the SAME
        `live_chest_orbs()` read it already makes - no extra scan. A
        start orb opened since the last tick opens a short watch; new
        gold orbs appearing inside it attach to their chest (whatever
        count showed up, never forced to 3). Collected children leave
        their group. No target is ever taken here.
        """
        from ..core import chest_orb_groups as g
        m = self.model
        if m is None:
            return
        _prev_chests_local = []
        # Seed `prev` at the start of the body (review fix 7): take the
        # previous tick's read into a local, then stamp THIS tick's read
        # as the baseline for the next tick before any matching work
        # runs, so a fault below can never replay a stale set. On a
        # character change the profile check below still discards the
        # local (first tick of a scene only seeds, never matches).
        _live_raw = m.live_chest_orbs()
        if _live_raw is None:
            # Failed read (review fix, item 4 follow-up): the model
            # could not read the scene this tick, which is NOT a real
            # empty scene. Stop here - no matching, no pruning, and
            # `prev` keeps last tick's read for the next good tick -
            # so a read failure can never look like a collection.
            # A genuinely empty scene still arrives as [] and prunes
            # gone children of an open chest below.
            _dev_group_log("GROUP read failed reason=scene-read-failed")
            return
        live = list(_live_raw)
        live_ids = [getattr(e, "elem_id", None) for e in live]
        now = time.monotonic()
        prev = getattr(self, "_orb_group_prev", []) or []
        _prev_chests_local = getattr(self, "_orb_group_prev_chests", []) or []
        self._orb_group_prev = live
        # A character change (or a fresh attach) resets the tick memory:
        # the first tick of a scene only seeds `prev`, it never matches.
        if getattr(self, "_orb_group_profile", None) != profile:
            self._reset_orb_groups()
            self._orb_group_profile = profile
            prev = []
            _prev_chests_local = []
            self._orb_group_prev = live
            self._orb_group_prev_chests = []
        # One entry per chest, always: a watch list that grew on every
        # tick (2026-12-11 run.log, 159 copies of the same chest) came
        # from re-appending an already-watched chest each tick. Dedupe
        # by chest id here AND on insert below, so the log's watch list
        # can never hold two copies of one chest.
        watches = []
        _watch_seen = set()
        for w in self._orb_group_watches or []:
            wid = w.get("id")
            if w["until"] < now or wid in _watch_seen:
                continue
            _watch_seen.add(wid)
            watches.append(w)
        # The end chest the player opens (`..._ChestOrb_12_Chest_1`) is an
        # `ent.interactible.Chest`, not an event orb: `live_chest_orbs()`
        # never returns it, so the Closed -> Locked open read is invisible
        # without the chest list too. One extra filtered read per tick
        # (scene.elements is cached per frame, so this costs no new walk);
        # a model without live_chests (a test fake) just skips it.
        chests = []
        try:
            read_chests = getattr(m, "live_chests", None)
            if callable(read_chests):
                chests = [c for c in (read_chests() or [])
                          if getattr(c, "elem_id", None) and
                          g.activity_base_id(c.elem_id)
                          and "chestorb" in c.elem_id.lower()]
        except Exception:
            chests = []
        prev_chests = _prev_chests_local
        # (baseline for the next tick is stamped at body start, item 7)
        # Each list is compared against its own last tick (orbs against
        # orbs, chests against chests): a chest Closed last tick and
        # Locked now opens the watch even when no orb was live then.
        opened = []
        if prev:
            opened += g.opened_chests(prev, live, m.player_xyz())
        if prev_chests:
            opened += g.opened_chests(prev_chests, chests, m.player_xyz())
        # A chest that reads Locked at START (opened before the app
        # started) also opens a watch when orbs that carry its activity
        # name are already live - any distance, any floor, no window.
        # A Closed chest never does; Locked alone (no named orb) opens
        # nothing (the rule in core/chest_orb_groups.opened_chests).
        live_bases = {g.activity_base_id(e.elem_id) for e in live
                      if getattr(e, "elem_id", None)
                      and is_event_orb_id(e.elem_id)
                      and not _is_start_orb(e.elem_id)
                      and (getattr(e, "state", "") or "").lower()
                      not in ORB_DONE_STATES}
        have_open = {o["id"] for o in opened}
        for c in chests:
            if c.elem_id in have_open or not g._is_end_chest(c.elem_id):
                continue
            if (getattr(c, "state", "") or "").lower() != "locked":
                continue
            if g.activity_base_id(c.elem_id) not in live_bases:
                continue
            opened.append({"id": c.elem_id, "x": c.x, "y": c.y,
                           "z": c.z, "how": "locked-at-start"})
            have_open.add(c.elem_id)
        for o in opened:
            # Activity-named orbs can load long after the open, so this
            # watch never expires; the 5 s window below is only for the
            # foreign near-open fallback. One entry per chest: a chest
            # already watched (a Locked end chest reads Locked every
            # tick) is neither re-added nor re-announced.
            if o["id"] in _watch_seen:
                continue
            _watch_seen.add(o["id"])
            watches.append({**o, "opened_at": now,
                            "until": now + g.ACTIVITY_WATCH_S})
            _dev_group_log(
                f"OPEN detected chest={o['id']} pos=({o['x']:.1f},"
                f"{o['y']:.1f},{o['z']:.1f}) how={o.get('how', '')}")
        if len(watches) > MAX_WATCHES:
            # Bound the list (item 3): one entry per chest for a whole
            # session was the old infinite-watch growth. Keep the most
            # recently opened watches; the rest expire unseen.
            watches = watches[-MAX_WATCHES:]
        self._orb_group_watches = watches
        # (prev_chests is seeded beside _orb_group_prev below)
        attached: dict[str, list[dict]] = {}
        # Reading the saved groups must never abort the tick: a busy or
        # unreadable profile database only means "no known children".
        groups_readable = True

        def _saved_groups() -> dict:
            nonlocal groups_readable
            try:
                return self.s.get_chest_orb_groups(profile) or {}
            except Exception:
                groups_readable = False
                return {}

        if watches:
            known = {cid for kids in _saved_groups().values() for cid in
                     (k.get("id") for k in kids)}
            fresh = [o for o in g.new_gold_orbs(prev, live)
                     if o["id"] not in known]
            # The burst orbs are often ALREADY in the live read before the
            # chest opens (they spawn reading a not-collectible state), so
            # `new_gold_orbs` calls them "not new" on the tick the chest
            # really opens and nothing was ever offered - the 2026-12-11
            # 01:07:03 session opened chest 12 and no ORB was accepted, so
            # the list showed no children. Any open (a live Closed -> Locked
            # or a chest already open at start) therefore also offers the
            # live orbs that carry the opened chest's activity name.
            opened_bases = {g.activity_base_id(o.get("id")) for o in opened}
            fresh += [{"id": e.elem_id, "x": e.x, "y": e.y,
                       "z": e.z}
                      for e in live
                      if getattr(e, "elem_id", None)
                      and g.activity_base_id(e.elem_id) in opened_bases
                      and is_event_orb_id(e.elem_id)
                      and not _is_start_orb(e.elem_id)
                      and e.elem_id not in known
                      and (getattr(e, "state", "") or "").lower()
                      not in ORB_DONE_STATES
                      and e.elem_id not in {o["id"] for o in fresh}]
            if not prev:
                # First tick of a scene: every live gold orb is new by
                # construction (nothing was shown before), so only the
                # activity-name rule may take them - a watch opened this
                # tick by a chest seen Closed last tick, with no orb
                # live then. Foreign orbs stay unattached (guard).
                fresh = [o for o in fresh
                         if g.match_why(o, watches, now) == "activity-name"]
            matched = g.match_new_orbs(fresh, watches, now)
            accepted = {id(orb) for _cid, orb in matched}
            for orb in fresh:
                if id(orb) in accepted:
                    cid = next(c for c, o in matched if o is orb)
                    _dev_group_log(
                        f"ORB accepted id={orb['id']} chest={cid} "
                        f"why={g.match_why(orb, watches, now) or 'near-open'} "
                        f"pos=({orb['x']:.1f},{orb['y']:.1f},{orb['z']:.1f})")
                else:
                    _dev_group_log(
                        f"ORB rejected id={orb['id']} "
                        f"pos=({orb['x']:.1f},{orb['y']:.1f},{orb['z']:.1f}) "
                        f"why={g.offer_rejection(orb, watches, now)}")
            for chest_id, orb in matched:
                # Normalise at save time: the watch id here is the END
                # chest (..._ChestOrb_12_Chest_1) but the list row is the
                # activity base (..._ChestOrb_12). Key the group by the
                # base NOW, not by a later clean pass.
                base_id = g.activity_base_id(chest_id) or chest_id
                attached.setdefault(base_id, []).append(
                    {"id": orb["id"], "x": orb["x"], "y": orb["y"],
                     "z": orb["z"]})
        # Load the saved groups, prune collected children, merge the new.
        raw_groups = _saved_groups()
        groups = copy.deepcopy(g.clean_groups(raw_groups))
        pxyz = m.player_xyz()
        live_by_id: dict = {}
        for e in live:
            if getattr(e, "elem_id", None):
                live_by_id.setdefault(e.elem_id, e)

        def _probe(child):
            probe = dict(child)
            if pxyz is not None:
                probe["_px"], probe["_py"] = pxyz[0], pxyz[1]
            return probe

        changed = False
        # Pruning (item 4): a collected child leaves its saved group even
        # when the live list is empty or the player has left read range.
        # A child whose chest is open and that is GONE from the read was
        # collected (no 15 m player distance needed); a child reading a
        # done state prunes while its chest is open. A chest not known
        # open keeps the old rule (gone only near the player; present
        # done only-while-open, so pre-open burst orbs that sit in a
        # not-collectible state never wipe a saved group). Never prune
        # from a failed read: an unreadable profile (`groups_readable`
        # False) skips this whole pass, and a failed live read
        # (`live_chest_orbs()` -> None) stops the tick at its head.
        # Here `live` is always a list this tick really read, so an
        # empty list under an open chest still prunes its gone children.
        open_bases = {g.activity_base_id(w.get("id")) for w in watches}
        if groups_readable:
            for chest_id in list(groups):
                opened_now = chest_id in open_bases

                def _taken(child, _opened=opened_now) -> bool:
                    e = live_by_id.get(child.get("id"))
                    if e is not None:
                        # Present: a done state is a collection ONLY while
                        # its chest is open. Before the open the burst orbs
                        # sit in a not-collectible state, and pruning that
                        # wiped the saved group (the empty "GROUP " line).
                        return bool(
                            _opened
                            and (getattr(e, "state", "") or "").lower()
                            in ORB_DONE_STATES)
                    # Gone from the read: collected when its chest is
                    # open (no 15 m needed), else the near-player rule.
                    return g.child_done(_probe(child), live_by_id,
                                        chest_open=_opened)

                kept = [c for c in groups[chest_id] if not _taken(c)]
                if len(kept) != len(groups[chest_id]):
                    changed = True
                if kept:
                    groups[chest_id] = kept
                else:
                    del groups[chest_id]
                    changed = True
        for chest_id, kids in attached.items():
            have = {k["id"] for k in groups.get(chest_id, [])}
            add = [k for k in kids if k["id"] not in have]
            if add:
                groups.setdefault(chest_id, []).extend(add)
                changed = True
        if changed and not groups_readable:
            # The saved groups could not be read this tick (busy profile
            # database): writing our guess back could erase real children.
            _dev_group_log("GROUP skipped reason=profile-unreadable")
        elif changed:
            # Event-only line: the saved group key set or orb list moved.
            # Names the keys and the orbs left in each, nothing per-tick.
            _dev_group_log(
                "GROUP %s" % " ".join(
                    f"{cid}=[{','.join(str(k.get('id')) for k in kids)}]"
                    for cid, kids in sorted(groups.items())))
            try:
                self.s.set_chest_orb_groups(groups, profile)
            except Exception as exc:
                # A busy database is not a crash: name it and keep going.
                _dev_group_log(f"GROUP save failed {exc!r}")
            # A group changed under an already-open Chest / Orb list:
            # rebuild it now so a chest with fresh children expands on
            # this tick instead of staying a plain row until reopened.
            # The panel holds no reference back from here (the manager's
            # parent IS the ControlPanel by construction), so reach the
            # refresh through the parent when it has one; a fake/absent
            # parent (tests) just skips.
            if attached:
                try:
                    panel = self.parent() if hasattr(self, "parent") else None
                    refresh = getattr(panel, "_refresh_codex_grid", None)
                    if callable(refresh):
                        refresh()
                except Exception as exc:
                    _dev_group_log(f"REFRESH failed {exc!r}")
        # NO auto-track, ever: opening a chest must not take a target by
        # itself (live open or open at start). The orbs live in the GOLD
        # ORBS group and the player taps one to track it.
        # Every burst orb of a chest open in this session becomes its OWN
        # waypoint marker (the Entity HUD draws one row per entry): three
        # orbs show as three markers, each at its own spot with its own
        # distance. A collected orb leaves the group below, so its marker
        # goes with it; the group going away removes the last markers.
        marker_bases = {g.activity_base_id(w.get("id")) for w in watches}
        markers = []
        for cid in sorted(groups):
            if cid not in marker_bases:
                continue
            for k in groups[cid]:
                markers.append({"id": k["id"], "x": k["x"], "y": k["y"],
                                "z": k["z"],
                                "label": names.goldorb_label(k["id"])})
        tr = getattr(self, "tracker", None)
        if tr is not None and hasattr(tr, "set_group_children"):
            try:
                tr.set_group_children(markers)
            except Exception as exc:      # a marker must never break the tick
                _dev_group_log(f"MARKERS failed {exc!r}")
        # Debug, one line and only when the set changes: every burst orb
        # found this tick, its position, and whether a waypoint marker went
        # on it - three dots, or the reason one is missing.
        sig = [(m["id"], round(m["x"], 1), round(m["y"], 1),
                round(m["z"], 1)) for m in markers]
        if sig != self._orb_group_marker_sig:
            # A line for the markers appearing OR going away, never for a
            # tick that changes nothing (an empty list at start is silence).
            if sig or self._orb_group_marker_sig:
                _dev_group_log(
                    "MARKERS n=%d %s" % (len(markers), " ".join(
                        f"orb={m['id']} pos=({m['x']:.1f},{m['y']:.1f},"
                        f"{m['z']:.1f}) marker=yes" for m in markers)))
            self._orb_group_marker_sig = sig
        # `prev` was seeded at the start of the body (item 7); nothing
        # to stamp here.
        # Event-only logging: the old per-tick TICK line wrote one line
        # a second while a watch was open (hundreds per session). Real
        # events above (OPEN / accepted / rejected / GROUP / MARKERS /
        # TICK ERROR) are the only lines now. A watch that
        # sits unchanged earns at most one summary line every
        # SUMMARY_EVERY_S seconds of quiet, then stops entirely.
        had_event = bool(opened or changed)
        if watches:
            if had_event:
                self._orb_group_quiet_since = now
                self._orb_group_summary_at = 0.0
            else:
                if not self._orb_group_quiet_since:
                    self._orb_group_quiet_since = now
                if now - self._orb_group_quiet_since >= SUMMARY_EVERY_S \
                        and now >= self._orb_group_summary_at:
                    _dev_group_log(
                        "WATCH quiet watch=[%s] live=[%s] groups=%s" % (
                            ", ".join(str(w.get("id")) for w in watches),
                            ", ".join(str(i) for i in live_ids),
                            sorted(groups)))
                    self._orb_group_summary_at = now + SUMMARY_EVERY_S
        else:
            self._orb_group_quiet_since = 0.0
            self._orb_group_summary_at = 0.0

