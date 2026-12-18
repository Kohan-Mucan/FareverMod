"""Compass-needle track controller.

One tracking target for the whole app, owned by the OverlayManager: secret
orbs (static world position) or live units ("unit" kind locks onto the
*nearest* instance of that unit id each tick, so it follows the top entry of
the entity list). Drives the centre-screen NeedleOverlay on its own fast timer
so the needle stays smooth regardless of which overlays are open. The target
persists in Settings (track_kind / track_id) and resumes on attach.
Read-only: consumes LiveModel only.
"""
from __future__ import annotations

import math
import sys
import time

from PySide6 import QtCore, QtWidgets

from .nav_needle import LEVEL_DZ, NeedleOverlay
from ..config.model import LAST_DEATH_CLEAR_RANGE
from ..core import chest_resolver, game_state
from ..data import names
from ..geo import nav, orbs as geo_orbs

def _dev_track_clear_log(line: str) -> None:
    """Dev start only: one [chest-track] CLEAR line (dev_line).

    Shared by every `clear()` so one line names the reason and where it
    came from. Never raises - a log failure must not break tracking."""
    from ..runtime import crash_log
    crash_log.dev_line("chest-track", f"CLEAR {line}")


TICK_MS = 33
ARRIVE = 4.0          # world units = "you are here" (matches nav_needle)
# static waypoints (dungeons, rifts, obelisks, soulstone summon spots, and
# the NPC / codex spawn pins that carry kind 'pos') stop tracking once
# you're this close — you've arrived, so the needle/HUD row clears itself
ARRIVE_CLEAR = 15.0
# A spot you have to stand ON — an NPC, a mob's or a pet's codex spawn —
# lets go closer in than a gate does: 10m is "you're on it", 15m is
# "you're at the gate".
POS_CLEAR = 10.0
# ...and the last death at the distance its own row and the map's skull clear
# at: both drop the corpse once the player walks within
# `LAST_DEATH_CLEAR_RANGE` of it, so the needle must let go there too rather
# than point at a corpse neither surface still shows.
ARRIVE_CLEAR_DIST = {"dungeon": ARRIVE_CLEAR, "soulstone": ARRIVE_CLEAR,
                     "rift": ARRIVE_CLEAR, "obelisk": ARRIVE_CLEAR,
                     "pos": POS_CLEAR, "food": POS_CLEAR,
                     "death": LAST_DEATH_CLEAR_RANGE}
# Both of those are places on a FLOOR, not just points on the map: a spawn
# 8m away and 20m below (over a ledge, through the floor of a hatch) is not
# walked onto, and a corpse on the floor under your feet is not walked up
# to. `LEVEL_DZ` is the needle's own same-level threshold, so the ▲/▼ mark
# it draws and the arrival rule agree on what "same level" means.
SAME_LEVEL_KINDS = ("pos", "death", "activity")
# The kinds whose tracked key is a world coordinate ("x,y,z|label[|id]"): the
# minimap's markers and the codex's pins. ONE set, because three places used to
# spell it out for themselves and had drifted - the HUD's `static` alias below,
# `_fixed_waypoint` and `_target`'s coordinate branch.
WAYPOINT_KINDS = frozenset({"pos", "food", "chest", "chest_orb", "recipe",
                            "dungeon", "rift", "obelisk", "soulstone",
                            "death", "checkpoint", "activity"})
# The HUD's `static` row kind stands in for every fixed waypoint that has no row
# kind of its own, plus a respawn point (which the HUD files as static too).
STATIC_ALIAS_KINDS = (WAYPOINT_KINDS | {"respawn"}) - {"chest", "chest_orb",
                                                       "recipe", "death"}

# Kinds whose tracked target the profile can mark done (a chest, chest orb,
# recipe chest, secret orb, or POI/NPC spot). When the profile says the
# target is done, the tracker drops it on its own tick - even when no HUD is
# on screen. Food is NOT here: a food spot is never a "done" POI.
_DONE_CLEAR_KINDS = frozenset({"orb", "chest", "chest_orb", "recipe", "pos"})


def track_id_part(key) -> str:
    """The trailing id of a tracker key ('coords|label|id'), else ''.

    A plain chest click and a burst-orb click both ride kind "chest"
    (tracker.track files chest_orb under chest), so ONLY this id part can
    tell them apart. The coords and label parts must never be read: a
    chest row's id (W1_..._ChestOrb_12) contains the token "chestorb",
    and its label reads "Chest Orb 12" - a token search over the whole
    key called a plain chest a goldorb ("Chest Orb 12 1" waypoint before
    the chest was ever opened).
    """
    parts = str(key or "").split("|")
    return parts[-1] if len(parts) >= 3 else ""


def is_goldorb_track_key(key) -> bool:
    """True when a tracked key's OWN id is a burst/start orb (a child).

    Judged on the id part only, by the one ring-fenced classifier
    (core/chest_resolver.is_event_orb_id, not edited here). A bare base id
    (..._ChestOrb_12) and an end-chest id (..._ChestOrb_12_Chest_1) are
    False: a plain chest tracks as a chest. A real child
    (..._ChestOrb_12_Orb_1) is True. A key with no id part (an old
    two-part waypoint) stays a chest.

    It lives here, beside the key format it parses (`track` stores that
    format), so the entity HUD and the minimap share one classifier.
    """
    tid = track_id_part(key)
    return bool(tid) and chest_resolver.is_event_orb_id(tid)

# Gather Assist: a target that is not one node but the NEXT one.
#
# The candidates are the LIVE scene walk (`model.gatherables()`), which is the
# SAME cached walk the red orbs, chest orbs and obelisks read - `scene.elements`
# is one scan per ELEMS_TTL (150 ms) shared by every accessor - so the loop
# costs no process reads of its own and a picked node is simply absent from
# the next scan. The static node table is only the fallback for a scene that
# holds none of the ticked types (another zone, a loading screen, a failed
# read), never a way to outvote the scan: a table entry the scene does not
# have is a node that is gone, at any distance.
GATHER_NEXT = "*"
# A FIXED waypoint is a world coordinate in ONE space - the open world or one
# instance. An overworld spot means nothing inside a dungeon/rift (and a chest
# tracked inside one means nothing once you leave), so the target dies on the
# transition instead of pointing at nothing. The Entity HUD applies the same rule
# (`entity_gather._last_was_in_dungeon`) and OverlayManager clears everything on
# a map-ID change - but the needle ticks on its own, so with that HUD closed
# nothing was watching: tracking an NPC and entering a rift left it pointing at
# an open-world spot (reported live 2026-10-08).

# world-space needle decal dimensions (world units, ground plane)
N_TIP = 3.0
N_SHOULDER = 1.2
N_HALF_W = 0.25
N_BASE = 0.65
N_TAIL = 1.3
N_TAIL_W = 0.25
RING_R = 0.7
# The tracked mob's on-screen marker (dev track line only): the head point sits
# this far above the unit's feet position, so the marker floats over the mob.
MOB_MARK_DZ = 2.0


def _game_window_rect(pid: int):
    """Client-area rect (x, y, w, h) of the game's main window, or None."""
    if not sys.platform.startswith("win"):
        return None
    import ctypes
    import ctypes.wintypes as wt
    user32 = ctypes.windll.user32
    best = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        p = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value != pid:
            return True
        r = wt.RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(r)):
            return True
        w, h = r.right, r.bottom
        if w < 320 or h < 240:
            return True
        pt = wt.POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        best.append((w * h, pt.x, pt.y, w, h))
        return True

    user32.EnumWindows(cb, 0)
    if not best:
        return None
    _a, x, y, w, h = max(best)
    return (x, y, w, h)


class _VolatileTrackSettings:
    """Attribute proxy for a SECOND TrackController (the Dungeon HUD needle):
    every attribute reads through to the real Settings EXCEPT track_kind /
    track_id, which live only in memory, and save() is a no-op. This keeps the
    dungeon needle's target fully separate from the main compass target and
    out of settings.json."""

    def __init__(self, real):
        object.__setattr__(self, "_real", real)
        self.track_kind = ""
        self.track_id = ""

    def __getattr__(self, name):
        return getattr(self._real, name)

    def save(self):
        pass


class TrackController(QtCore.QObject):
    changed = QtCore.Signal()     # target set/cleared -> overlays re-render rows

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.s = settings
        self.model = None
        self._needle: NeedleOverlay | None = None
        self._lock_addr: int | None = None    # sticky unit instance (hysteresis)
        self._hard_lock = False               # True if set via manual HUD click
        # The space the current target was set in (see `_space_changed`).
        self._track_in_instance = False
        self._rect = None                     # game window rect cache
        self._rect_at = 0.0
        self._gather_pick = None              # last harvest-loop pick (hysteresis)
        self._gather_name = ""                # its display name (HUD row highlight)
        # Every burst orb of a chest open in this session, one entry each:
        # the Entity HUD GOLD ORBS group draws one row per entry, so a chest
        # shows THREE orbs (own spot, own distance), never one. The group
        # tick publishes this list; it is session state, never saved.
        self.group_children: list[dict] = []
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._tick)

    def set_group_children(self, children) -> None:
        """Replace the burst-orb marker list (one waypoint marker each)."""
        new = [dict(c) for c in (children or []) if isinstance(c, dict)]
        if new != self.group_children:
            self.group_children = new
            self.changed.emit()

    # --- lifecycle ---------------------------------------------------------
    def set_model(self, model) -> None:
        """Model on attach, None on detach (needle hides, target persists)."""
        self.model = model
        if model is None:
            self._timer.stop()
            self.set_group_children([])      # markers belong to the session
            if self._needle is not None:
                self._needle.hide()
        elif self.s.track_kind and self.s.track_id:
            self._start()
        elif self._gather_loop_default():
            # The harvest loop is always on: with no other target the needle
            # walks the ticked gatherables (see `GATHER_NEXT`). It is a TARGET
            # and targets are never written to disk, so it starts on attach.
            self.track("gather", GATHER_NEXT)

    def _kind_layer_on(self, kind: str) -> bool:
        """True when this target kind's layer is on for a tracker surface.

        Entity HUD and minimap each have their own switch; either one on keeps
        the kind visible and trackable. Unknown/unlayered kinds stay on. Tests
        use a bare settings double: missing Entity attrs default to on.
        """
        if isinstance(self.s, _VolatileTrackSettings):
            return True
        k = str(kind or "")
        if not k:
            return True
        if k == "gather":
            pairs = (("show_gatherables", True), ("minimap_gatherables", False))
        elif k in ("chest", "chest_orb", "recipe"):
            pairs = (("show_chests", True), ("minimap_chests", False))
        elif k == "orb":
            pairs = (("show_orbs", True), ("minimap_orbs", False))
        elif k == "activity":
            pairs = (("show_activities", True), ("minimap_activities", False))
        elif k == "unit":
            pairs = (("show_enemies", True), ("minimap_enemies", False),
                     ("show_spark_mobs", True), ("minimap_spark_mobs", False),
                     ("show_companions", True), ("minimap_companions", False))
        elif k == "hero":
            pairs = (("show_group_members", True), ("minimap_players", False))
        elif k == "death":
            pairs = (("entity_last_death", True), ("minimap_last_death", False))
        elif k in ("obelisk", "soulstone"):
            pairs = (("show_obelisks", True), ("minimap_obelisks", False),
                     ("minimap_soulstones", False))
        else:
            return True
        return any(bool(getattr(self.s, attr, default)) for attr, default in pairs)

    def _gather_loop_default(self) -> bool:
        """True when an empty target falls back to the harvest loop.

        Only the main compass: the Dungeon HUD needle keeps an empty default.
        The loop follows the same layer rule as every other target group: no
        gatherables on the Entity HUD or the minimap, or no ticked type, means
        no harvest-loop fallback (a finished quest must not start tracking a
        plant the user has switched off).
        """
        if isinstance(self.s, _VolatileTrackSettings):
            return False
        if not self._kind_layer_on("gather"):
            return False
        types = getattr(self.s, "show_gatherable_types", None)
        if types is not None and not types:
            return False
        return True

    def shutdown(self) -> None:
        self._timer.stop()
        if self._needle is not None:
            self._needle.close()
            self._needle = None

    # --- target ------------------------------------------------------------
    def is_tracked(self, kind: str, key: str) -> bool:
        if not key or not self.s.track_id: return False
        s_key = str(key)
        
        # Normalize kinds (HUD often treats 'enemy' as kind, tracker uses 'unit')
        tk = "unit" if kind == "enemy" else kind
        curr_tk = self.s.track_kind
        
        # If kinds don't match, it's not the same target (e.g. tracking orb while selecting chest)
        if curr_tk != tk:
            # Fallback for chest/recipe/chest_orb ambiguity
            if tk in ("chest", "recipe", "chest_orb") and curr_tk in ("chest", "recipe", "chest_orb"):
                pass
            # Fallback for 'static' HUD kind matching specific sub-kinds
            elif tk == "static" and curr_tk in STATIC_ALIAS_KINDS:
                pass
            else:
                return False
        
        # Harvest loop (`GATHER_NEXT`): the row of the node it is heading to
        # is the tracked one, so the list says which ore/plant comes next.
        if tk == "gather" and self.s.track_id == GATHER_NEXT:
            return bool(self._gather_name) and str(key) == self._gather_name

        if self.s.track_id == s_key: return True
        # Match against technical ID at the end of a coordinate string (x,y,z|Label|ID)
        if self.s.track_id.endswith(f"|{s_key}"): return True
        # Match against Label in coordinate string (x,y,z|Label|ID)
        if "|" in self.s.track_id:
            parts = self.s.track_id.split("|")
            if len(parts) >= 2 and parts[1] == s_key: return True
            # Also check display name for gatherables
            if tk == "gather":
                from ..geo import gatherables as geo_gatherables
                if geo_gatherables.get_display_name(parts[1]) == s_key: return True

        # Match against coordinates if 'key' is also a coordinate string
        if "|" in s_key:
            return s_key.split("|")[0] == self.s.track_id.split("|")[0]
            
        return False

    def is_tracked_instance(self, kind: str, key: str | None, addr=None) -> bool:
        """True when this live instance is the one the needle follows.

        `is_tracked` answers per type (a row badge). A unit id can have many
        live instances, so on-screen labels and map pins ask the INSTANCE
        question: only the locked instance may wear the mark.
        """
        if not self.is_tracked(kind, key):
            return False
        tk = "unit" if kind == "enemy" else kind
        if tk in ("unit", "hero") and addr is not None:
            locked = self._lock_addr
            if locked is None:
                locked = self.tracked_instance_addr(tk, key)
            return locked is not None and addr == locked
        return True

    def toggle(self, kind: str, key: str, addr=None) -> None:
        cur = self._lock_addr
        if addr is not None and cur is None and kind in ("unit", "hero"):
            cur = self.tracked_instance_addr(kind, key)
        if self.is_tracked(kind, key) and (addr is None or cur == addr):
            self.clear(reason="toggle-off")
        else:
            self.track(kind, key)
            # Seed the lock immediately so the HUD badge appears on the clicked
            # entity right away, not whichever instance is closest on the next tick
            if addr is not None:
                self._lock_addr = addr
                self._hard_lock = True

    def track(self, kind: str, key: str, addr=None) -> None:
        # A goldorb checkpoint is a real target (the teleporter you click on
        # the minimap). A bare respawn point is not.
        if kind == "respawn":
            return
        if kind == "chest_orb":
            kind = "chest"
        if kind == "orb" and key not in geo_orbs.by_id():
            return
        self.s.track_kind, self.s.track_id = kind, key
        self._gather_pick = None
        self._gather_name = ""
        self._track_in_instance = self._in_instance()
        self._lock_addr = addr
        self._hard_lock = addr is not None
        self.s.save()
        if self.model is not None:
            self._start()
        self.changed.emit()

    def clear(self, reason: str = "unspecified") -> None:
        prev_kind = getattr(self.s, "track_kind", "") or ""
        prev_id = getattr(self.s, "track_id", "") or ""
        # Log only a real clear: a no-op clear on an empty tracker (a map
        # change, a detach) used to add an empty "kind= target=" line.
        if prev_kind or prev_id:
            _dev_track_clear_log(
                f"reason={reason} kind={prev_kind} target={prev_id}")
        self.s.track_kind = self.s.track_id = ""
        self._gather_pick = None
        self._gather_name = ""
        self._lock_addr = None
        self._hard_lock = False
        self._track_in_instance = False
        # The harvest loop is the only cross-kind fallback. It may take over
        # only when gatherables is on AND the cleared target's own layer was
        # on: a group switched off must clear empty, never jump to another
        # group (reported live after a quest switched Gatherables off).
        fallback = (self._gather_loop_default()
                    and (not prev_kind or self._kind_layer_on(prev_kind)))
        if fallback:
            self.s.track_kind, self.s.track_id = "gather", GATHER_NEXT
            self._track_in_instance = self._in_instance()
        self.s.save()
        if self.model is not None and fallback:
            self._start()
        else:
            self._timer.stop()
            if self._needle is not None:
                self._needle.hide()
        self.changed.emit()

    @property
    def locked_addr(self) -> int | None:
        """The live unit instance the needle is locked on (see _target)."""
        return self._lock_addr

    def tracked_instance_addr(self, kind: str, key: str | None) -> int | None:
        """The live instance address a unit/hero target points at, or None.

        One answer for every surface: the needle aims at it, the minimap rings
        it and draws the line to it, and the HUD row reads its distance.
        Resolves with the needle's own pick rule even while the needle timer
        is off (show_compass false), so a hidden needle cannot let a map
        look-alike take the mark.
        """
        if not key or self.model is None:
            return None
        tk = "unit" if kind == "enemy" else kind
        if tk not in ("unit", "hero"):
            return None
        if getattr(self.s, "track_kind", "") != tk \
                or str(getattr(self.s, "track_id", "") or "") != str(key):
            return None
        try:
            units = self.model.units()
        except Exception:
            return None
        player_addr = getattr(self.model, "player_addr", None)
        cands = [e for e in units
                 if getattr(e, "unit_id", None) == key
                 and (tk != "hero" or getattr(e, "addr", None) != player_addr)]
        if not cands:
            return None
        try:
            xyz = self.model.player_xyz()
        except Exception:
            xyz = None
        return self._pick_unit_instance(cands, xyz).addr

    def tracked_gather_node(self, key: str | None = None):
        """The gatherable node the needle follows, as (x, y, z, label) or None.

        A tracked gatherable is a TYPE (`gather` + display name), the gather
        loop (`GATHER_NEXT`), or a fixed coordinate (`x,y,z|label|id`).
        `_next_gatherable` picks ONE live node each tick with the same 1.25x
        hysteresis as a unit lock; the minimap halo and the Entity HUD row
        read that pick, so they name the node the needle is on instead of
        every node of the type. Resolves while the needle timer is off.
        """
        if self.model is None:
            return None
        tk = getattr(self.s, "track_kind", "")
        tid = str(getattr(self.s, "track_id", "") or "")
        if tk != "gather" or not tid:
            return None
        if "|" in tid:
            try:
                parts = tid.split("|")
                coords = (float(v) for v in parts[0].split(","))
                x, y, z = coords
            except (ValueError, StopIteration):
                return None
            label = parts[1] if len(parts) > 1 else ""
            return (x, y, z, label)
        if key is not None and tid != GATHER_NEXT and tid != key:
            return None
        tgt = self._next_gatherable(None if tid == GATHER_NEXT else tid)
        if not tgt or tgt[0] == "searching":
            return None
        return tgt

    def set_opacity(self, value: float) -> None:
        if self._needle is not None:
            self._needle.set_opacity(value)

    # --- tick --------------------------------------------------------------
    def _start(self) -> None:
        if not getattr(self.s, "show_compass", False):
            if self._needle is not None:
                self._needle.hide()
            self._timer.stop()
            return
        if self._needle is None:
            self._needle = NeedleOverlay(self.s)
        self._needle.show()
        self._timer.start(TICK_MS)
        self._tick()

    @staticmethod
    def _fixed_waypoint(kind: str, key: str) -> bool:
        """A target that IS a world coordinate, rather than a live entity or a
        gatherable re-resolved by type each tick (whose spot is wherever you are
        standing now, so it crosses no boundary)."""
        if kind == "orb" or kind in WAYPOINT_KINDS:
            return True
        return kind == "gather" and "|" in key

    def _in_instance(self) -> bool:
        """The app's one instance gate (`core.game_state`), False with no model."""
        m = self.model
        if m is None:
            return False
        return bool(game_state.in_instance(m))

    def _space_changed(self) -> bool:
        """Has the player crossed an instance boundary since this was tracked?

        Only a transition clears, never the space the waypoint was set in. A
        target resumed from Settings never went through `track()` in this
        session, so it is measured against the open world - which is where every
        fixed waypoint a user pins by hand comes from (NPCs, orbs, dungeon
        and rift entrances, codex map pins) - and a detached tracker has no model
        to ask, so it keeps whatever it had.
        """
        return self._in_instance() != self._track_in_instance

    def _tracked_child_in_group(self, key) -> bool:
        """True when the tracked key's own id is a burst child still held
        in a saved chest-orb group for the attached profile. Judged on
        the id part only (coords/label never read - a chest base carries
        the token "chestorb"). Never raises."""
        tid = track_id_part(key)
        if not tid:
            return False
        try:
            from ..core.chest_resolver import is_event_orb_id
            if not is_event_orb_id(tid):
                return False
        except Exception:
            return False
        fn = getattr(self.s, "get_chest_orb_groups", None)
        if not callable(fn):
            return False
        profile = None
        try:
            if self.model is not None:
                profile = self.model.player_profile()
        except Exception:
            profile = None
        try:
            groups = fn(profile) or {}
        except Exception:
            return False
        for kids in groups.values():
            for k in kids or []:
                if isinstance(k, dict) and k.get("id") == tid:
                    return True
        return False

    def _tracked_target_done(self, kind: str, key) -> bool:
        """True when the tracked target is marked done for this profile.

        `key` is the waypoint key ("x,y,z|label[|id]") or, for kind "orb",
        the orb id. A burst child still held in its saved chest-orb group
        is not done here: the group tick prunes it when collected, and only
        then does this check fire. Activity orbs (ChestOrb / TimerCollectRun)
        are marked done under their activity base id, so the base id counts
        too when the key names a child. Honours the Entity HUD's "Hide
        Collected" switch, the same gate the HUD's own done-clear uses.
        Never raises.
        """
        if kind == "activity":
            # World-map quest: done when its id is saved in the profile done
            # list (auto-marked after a stable live read, or right-clicked).
            if "|" not in str(key):
                return False
            tid = track_id_part(key)
            is_done = getattr(self.s, "is_done", None)
            if not tid or not callable(is_done):
                return False
            profile = None
            try:
                if self.model is not None:
                    profile = self.model.player_profile()
            except Exception:
                profile = None
            try:
                return bool(is_done(tid, profile))
            except Exception:
                return False
        if kind not in _DONE_CLEAR_KINDS:
            return False
        if not getattr(self.s, "entity_hide_collected", True):
            return False
        is_done = getattr(self.s, "is_done", None)
        if not callable(is_done):
            return False
        tid = str(key or "") if kind == "orb" else track_id_part(key)
        if not tid:
            return False
        if kind != "orb" and self._tracked_child_in_group(key):
            return False
        profile = None
        try:
            if self.model is not None:
                profile = self.model.player_profile()
        except Exception:
            profile = None
        try:
            if is_done(tid, profile):
                return True
        except Exception:
            return False
        try:
            # Orb tails (_Orb_<n>, _StartOrb_<n>, _Chest_<n>): the activity
            # base is what the profile marks done.
            from ..core.chest_orb_groups import activity_base_id
            base = activity_base_id(tid) or ""
        except Exception:
            base = ""
        if base and base != tid:
            try:
                return bool(is_done(base, profile))
            except Exception:
                return False
        return False

    def _activity_live_orb(self, key):
        """Next live event orb for a tracked activity key, or None."""
        if "|" not in str(key) or self.model is None:
            return None
        aid = track_id_part(key)
        if not aid:
            return None
        try:
            els = self.model.live_chest_orbs()
        except Exception:
            return None
        from ..geo import activities as geo_activities
        return geo_activities.live_orb_target(els, aid)

    def _target(self):
        """(x, y, z, label) of the current target, or (None, label) shapes:
        returns None when the target is gone for good, ('searching', label)
        when a tracked unit just isn't in the loaded scene right now."""
        kind, key = self.s.track_kind, self.s.track_id
        if kind and not self._kind_layer_on(kind):
            # The target's layer is off: drop it. clear() sees the layer off
            # and will not fall back to another group either.
            return None
        if self._fixed_waypoint(kind, key) and self._space_changed():
            # A burst child still held in its saved group stays a valid
            # target: it was tracked in THIS space (a hand pick on its
            # row), and a space read that disagrees must not drop a child that
            # still exists in its group (2026-12-11 run.log).
            if self._tracked_child_in_group(key):
                pass
            else:
                return None
        if kind == "orb":
            if self._tracked_target_done(kind, key):
                return None
            o = geo_orbs.by_id().get(key)
            if o is None:
                return None
            return (o.x, o.y, o.z,
                    f"{geo_orbs.orb_label(key)} · {geo_orbs.orb_region_name(o)}")
        if kind in WAYPOINT_KINDS or kind in ("gather", "respawn"):
            # A tracked chest / orb / POI that the profile already marks done
            # is no longer a target (even with the Entity HUD closed).
            if self._tracked_target_done(kind, key):
                return None
            if kind == "activity":
                orb = self._activity_live_orb(key)
                if orb is not None:
                    ox, oy, oz, onum = orb
                    base_lbl = str(key).split("|")[1] if "|" in str(key) else "Activity"
                    lbl = (f"{base_lbl} · Orb {onum}"
                           if onum is not None else base_lbl)
                    return (ox, oy, oz, lbl)
            # fixed waypoint: "x,y,z|label[|id]" (any minimap marker)
            if kind == "gather" and "|" not in key:
                if key == GATHER_NEXT and not self._gather_loop_default():
                    return None
                # One resolver for both: Gather Assist (`GATHER_NEXT`) walks
                # every ticked type, a row click pins ONE type. Neither may
                # point at a node the scan no longer has, which is what the
                # old per-type path did with its "static nodes within 25 m"
                # guess - it kept the needle on a node already picked.
                return self._next_gatherable(None if key == GATHER_NEXT else key)

            try:
                parts = key.split("|")
                coords = parts[0]
                label = parts[1] if len(parts) > 1 else kind.capitalize()
                x, y, z = (float(v) for v in coords.split(","))

                # Auto-clear a fixed waypoint once you arrive: the needle has
                # done its job (and the HUD row drops via `changed`), same as
                # gatherables clear on pickup. The distance is the kind's own,
                # because a corpse clears much further out than a waypoint.
                # A grouped burst child must not be arrival-cleared by the
                # needle's gone check either: "arrived" needs the live orb
                # too. While its group still holds it, keep pointing at the
                # saved spot; the group tick prunes it when collected.
                if self._tracked_child_in_group(key):
                    clear_at = None
                else:
                    clear_at = ARRIVE_CLEAR_DIST.get(kind)
                if clear_at is not None:
                    pxyz = self.model.player_xyz()
                    if pxyz is not None and math.hypot(x - pxyz[0], y - pxyz[1]) <= clear_at:
                        # ...and only on the floor that spot is on. A
                        # read without a z has no level to compare, so it
                        # keeps the plain distance rule.
                        try:
                            same_level = abs(z - pxyz[2]) <= LEVEL_DZ
                        except (IndexError, TypeError):
                            same_level = True
                        if kind not in SAME_LEVEL_KINDS or same_level:
                            return None

                # Auto-clear tracking for live gatherables once picked up
                if kind == "gather" and len(parts) >= 3:
                    target_id = parts[2]
                    pxyz = self.model.player_xyz()
                    # Only clear if we are close enough that it SHOULD be in memory (e.g. < 30m)
                    if pxyz and math.hypot(x - pxyz[0], y - pxyz[1]) < 25.0:
                        is_there = False
                        live_g = self.model.gatherables(max_dist=60.0)
                        if target_id.startswith("gl"):
                            addr = int(target_id[2:])
                            is_there = any(g.addr == addr for g in live_g)
                        else:
                            # Static node: check if any live node of same type is near its spot
                            from ..geo import gatherables as geo_gatherables
                            base_type = geo_gatherables.get_display_name(label)
                            is_there = any(geo_gatherables.get_display_name(g.elem_id or "") == base_type
                                           and math.hypot(g.x - x, g.y - y) < 2.0 for g in live_g)

                        if not is_there:
                            # If we are basically standing on it (< 5m) and it's not in memory, it's definitely gone
                            if math.hypot(x - pxyz[0], y - pxyz[1]) < 5.0:
                                return None
                            # Otherwise, if it's not in the wider 60m live scan, it's also gone
                            if not any(math.hypot(g.x - x, g.y - y) < 5.0 for g in live_g):
                                return None
            except Exception:
                return None

            if kind == "rift":
                from ..data import dungeons
                d_info = dungeons.get_dungeon_info(label)
                if d_info:
                    label = d_info['name']
                    if not label.lower().startswith("rift"):
                        label = f"Rift {label}"
                elif label and label.lower() != "rift":
                    label = label if label.lower().startswith("rift") else f"Rift {label}"
                else:
                    label = "Rift"
            elif kind == "respawn":
                label = "Respawn"
            elif kind == "death":
                # the Entity HUD's corpse row: one name, never `poi_label`
                label = "Last death"
            elif kind == "dungeon":
                from ..data import dungeons
                d_info = dungeons.get_dungeon_info(label)
                if d_info:
                    # `level` is the one sheet field a dungeon row can lack (the
                    # POI_Def for a freshly added dungeon states none), and this
                    # label is built on the tracker's tick — a KeyError here
                    # aborted the tick before the needle was ever drawn, which
                    # reads as "this dungeon cannot be tracked".
                    lvl = d_info.get("level")
                    label = (f"{d_info.get('boss_name') or d_info['name']} · Level {lvl} ({d_info['name']})"
                             if lvl is not None
                             else f"{d_info.get('boss_name') or d_info['name']} ({d_info['name']})")
                elif label:
                    label = names.poi_label(label)
            elif label:
                label = names.poi_label(label)

            return (x, y, z, label or "Waypoint")
        if kind in ("unit", "hero"):
            if kind == "unit":
                profile = self.model.player_profile() if (hasattr(self.model, "player_profile") and callable(self.model.player_profile)) else None
                hidden_units = set(self.s.get_entity_hidden_units(profile)) | set(self.s.get_companion_hidden_units(profile))

                # Spark mobs bypass hidden status if either global toggle is ON
                from ..data import units as udata
                is_spark = udata.drops_spark(key)
                show_spark = getattr(self.s, "show_spark_mobs", False) or getattr(self.s, "minimap_spark_mobs", False)

                if key in hidden_units and not (is_spark and show_spark):
                    self.clear(reason="unit-hidden")
                    return None
            label = names.unit_name(key) or key
            xyz = self.model.player_xyz()
            cands = [e for e in self.model.units()
                     if e.unit_id == key
                     and (kind != "hero" or e.addr != self.model.player_addr)]
            if not cands:
                self._lock_addr = None
                # If this was a tracked companion/pet unit that despawned/captured, clear tracking instead of switching/staying in invalid state
                if kind == "unit":
                    from ..data import collections as col
                    comp_ids = set(r["id"] for r in col.items("companions"))
                    if key in comp_ids:
                        self.clear(reason="companion-gone")
                        return None
                # Inside a dungeon/rift, allow up to 90s (1.5m) for boss intermissions/transitions;
                # in the open world, keep a 3s grace for dead/despawned mobs.
                in_dg = self.model is not None and game_state.in_instance(self.model)
                limit = 90.0 if in_dg else 3.0

                now = time.monotonic()
                since = getattr(self, "_miss_since", None)
                if since is None:
                    self._miss_since = now
                elif now - since >= limit:
                    self._miss_since = None
                    self.clear(reason="unit-missing-timeout")
                    return None
                return ("searching", label)
            self._miss_since = None
            e = self._pick_unit_instance(cands, xyz)
            return (e.x, e.y, e.z, label)
        return None

    def _pick_unit_instance(self, cands, xyz):
        """The instance of a tracked unit/hero that the needle points at.

        An explicit click (hard lock) stays on that instance; otherwise the
        nearest wins, and the current lock survives a near tie (1.25x) so two
        equally close mobs do not flap the needle.
        """
        if xyz is None:
            e = cands[0]
        else:
            hard_locked = (next((c for c in cands if c.addr == self._lock_addr), None)
                           if self._hard_lock else None)
            if hard_locked is not None:
                e = hard_locked
            else:
                e = min(cands, key=lambda c: c.dist(*xyz))
                cur = next((c for c in cands if c.addr == self._lock_addr), None)
                if cur is not None and cur.dist(*xyz) <= e.dist(*xyz) * 1.25:
                    e = cur
        self._lock_addr = e.addr
        return e

    def _next_gatherable(self, only_name: str | None = None):
        """Nearest gatherable to walk to: an ENABLED type, or `only_name`.

        Every tick it re-picks from LIVE scene memory, and that is what makes
        the loop work: the node you just picked leaves the scene, so it leaves
        the candidates, and the needle turns to the next one without anything
        having to clear the target.

        That walk is the app's one element scan: `scene.elements` is cached for
        `ELEMS_TTL` (150 ms) and shared by the red orbs, the chest orbs, the
        obelisks and this - so the loop costs no process reads of its own and
        sees exactly what those layers see. Because of that the scan IS the
        answer: a static table entry the scene does not have is a node that is
        gone, with no distance to guess at. The table is consulted only when
        nothing live matches - and even then only for nodes OUTSIDE the
        player's own area, because a node standing in it would be in the scan
        if it still existed.
        Types and sizes are the ones ticked in Settings > Layers > Gatherables.

        A remembered pick survives only while it is still a candidate, so a
        harvested node drops out on the very next tick - the hysteresis is
        there to stop two equally-close nodes flapping the needle, not to
        hold a node that is no longer there.
        """
        from ..geo import gatherables as geo_gatherables
        xyz = self.model.player_xyz() if self.model is not None else None
        if xyz is None:
            return ("searching", "Gatherable")
        enabled = set(getattr(self.s, "show_gatherable_types", []) or [])
        cands: list[tuple[float, float, float, float, str]] = []

        def wanted(name: str | None) -> str:
            """Display name of a live/table node when it is in scope."""
            if not geo_gatherables.is_size_enabled(self.s, name or ""):
                return ""
            label = geo_gatherables.get_display_name(name or "")
            if only_name is not None:
                return label if label == only_name else ""
            key = geo_gatherables.get_type_key(name)
            return label if key and key in enabled else ""

        try:
            live = self.model.gatherables()   # the cached scene walk, shared
        except Exception:
            live = []
        for g in live:
            label = wanted(g.elem_id)
            if label:
                cands.append((g.x, g.y, g.z, g.dist2d(xyz[0], xyz[1]), label))
        if not cands:
            # Nothing live matches, so the needle can only be pointed from the
            # placement table - and then only at nodes the scan COULD NOT have
            # seen. A table entry standing in the player's own area would be in
            # the scan; it is not, so that node is gone (picked). Skipping those
            # is what keeps the needle off a harvested node instead of parking
            # it on the spot you just emptied.
            from ..geo import zones as geo_zones
            try:
                pzone = geo_zones.resolve_zone(xyz[0], xyz[1], xyz[2])
            except Exception:
                pzone = None
            for node in geo_gatherables.load_nodes():
                label = wanted(node.name)
                if not label:
                    continue
                if pzone and geo_gatherables.node_zone(node) == pzone:
                    continue
                cands.append((node.x, node.y, node.z,
                              math.hypot(node.x - xyz[0], node.y - xyz[1]),
                              label))
        if not cands:
            self._gather_pick = None
            self._gather_name = ""
            return ("searching", only_name or "Gatherable")

        best = min(cands, key=lambda c: c[3])
        pick = best
        if self._gather_pick is not None:
            cur = next((c for c in cands
                        if math.hypot(c[0] - self._gather_pick[0],
                                      c[1] - self._gather_pick[1]) < 0.5), None)
            if cur is not None and cur[3] <= best[3] * 1.25:
                pick = cur
        self._gather_pick = (pick[0], pick[1], pick[2])
        self._gather_name = pick[4]
        return (pick[0], pick[1], pick[2], pick[4])

    def _game_rect(self):
        now = time.monotonic()
        if now - self._rect_at > 2.0:
            self._rect_at = now
            try:
                self._rect = _game_window_rect(self.model.proc.pid)
            except Exception:
                self._rect = None
        return self._rect

    def _tick(self) -> None:
        if self._needle is None or not self._needle.isVisible():
            return
        m = self.model
        if m is None or m.player_addr is None:
            return
        tgt = self._target()
        if tgt is None:
            self.clear(reason="needle-target-gone")
            return
        xyz = m.player_xyz()
        searching = tgt[0] == "searching"
        if xyz is None:
            self._needle.set_searching(tgt[1] if searching else "")
            return
        # projected mode: draw through the game's own camera matrix, exactly
        # on the ground under the player
        M = m.view_matrix()
        rect = self._game_rect()
        if M and rect and self._tick_projected(M, rect, xyz, tgt, searching):
            return
        # fallback: centred pivot + yaw/pitch heuristics
        if searching:
            self._needle.set_searching(tgt[1])
            return
        px, py, pz = xyz
        tx, ty, tz, label = tgt
        phi = nav.live_view_phi(M, xyz, m.camera_yaw(), m.player_heading())
        ang = nav.needle_angle(px, py, tx, ty, phi)
        dist = ((tx - px) ** 2 + (ty - py) ** 2 + (tz - pz) ** 2) ** 0.5
        squash = nav.ground_squash(m.camera_pitch())
        self._needle.set_state(ang, dist, tz - pz, label, squash)

    def _display_scale(self) -> float:
        """Qt's device pixel ratio for the screen the game is on.

        `_game_window_rect` asks Win32, which answers in PHYSICAL pixels, while
        Qt sizes and paints this overlay in LOGICAL ones. On a scaled display
        (125% = 1.25) the two differ, so the raw rect put a 1.25x-too-large
        needle window on the screen AND painted the ring 25% away from the
        character's feet — the "compass is off my char" symptom on a 1440p
        panel at Windows' default scaling.
        """
        scr = self._needle.screen() if self._needle is not None else None
        if scr is None:
            app = QtWidgets.QApplication.instance()
            scr = app.primaryScreen() if app is not None else None
        try:
            return float(scr.devicePixelRatio()) if scr is not None else 1.0
        except Exception:
            return 1.0

    def _tick_projected(self, M, rect, xyz, tgt, searching: bool) -> bool:
        # Win32 rect -> Qt logical rect (see `_display_scale`): every projected
        # point below is a logical pixel of THIS window, so the conversion has
        # to happen once, here, before anything is scaled or positioned.
        dpr = self._display_scale() or 1.0
        rx, ry = round(rect[0] / dpr), round(rect[1] / dpr)
        rw, rh = round(rect[2] / dpr), round(rect[3] / dpr)
        px, py, pz = xyz

        def scr(wx, wy, wz):
            return nav.needle_xy(M, wx, wy, wz, rw, rh)

        ring = []
        for i in range(16):
            a = i * math.tau / 16
            pt = scr(px + math.cos(a) * RING_R, py + math.sin(a) * RING_R, pz)
            if pt is None:
                return False
            ring.append(pt)

        head = tail = None
        track = None
        if searching:
            dist, dz, label = -1.0, 0.0, tgt[1]
        else:
            tx, ty, tz, label = tgt
            dx, dy = tx - px, ty - py
            dist = (dx * dx + dy * dy + (tz - pz) ** 2) ** 0.5
            dz = tz - pz
            flat = math.hypot(dx, dy)
            if dist > ARRIVE and flat > 1e-6:
                ux, uy = dx / flat, dy / flat
                nx, ny = -uy, ux
                slope = dz / dist
                slope = max(-1.0, min(1.0, slope))
                head = [
                    scr(px + ux * N_TIP, py + uy * N_TIP, pz + N_TIP * slope),
                    scr(px + ux * N_SHOULDER + nx * N_HALF_W, py + uy * N_SHOULDER + ny * N_HALF_W, pz + N_SHOULDER * slope),
                    scr(px + ux * N_BASE, py + uy * N_BASE, pz + N_BASE * slope),
                    scr(px + ux * N_SHOULDER - nx * N_HALF_W, py + uy * N_SHOULDER - ny * N_HALF_W, pz + N_SHOULDER * slope),
                ]
                tail = [
                    scr(px - ux * N_BASE + nx * N_TAIL_W, py - uy * N_BASE + ny * N_TAIL_W, pz - N_BASE * slope),
                    scr(px - ux * N_TAIL, py - uy * N_TAIL, pz - N_TAIL * slope),
                    scr(px - ux * N_BASE - nx * N_TAIL_W, py - uy * N_BASE - ny * N_TAIL_W, pz - N_BASE * slope),
                ]
                if any(p is None for p in head) or any(p is None for p in tail):
                    if not getattr(self.s, "compass_track_line", False):
                        return False
                    # Track line on: needle points past the camera plane
                    # cannot be drawn, so drop the needle for this tick -
                    # but keep going, so the clamped track line below
                    # still draws instead of the centred legacy fallback.
                    head = tail = None
        # A tracked live unit (a mob, or a tracked player) draws a marker on
        # the game screen itself, over its head, like the Rust rebuild's
        # marker overlay. It is a screen overlay, so it shows through walls.
        # No ground line for a unit: the line made the mob marker look off.
        mob = None
        is_live_unit = (not searching
                        and getattr(self.s, "track_kind", "") in ("unit", "hero"))
        if is_live_unit:
            mxy = nav.target_on_screen(M, tx, ty, tz + MOB_MARK_DZ, rw, rh)
            if mxy is not None:
                mob = (mxy[0], mxy[1], mxy[2], label)
        # The source-run track line (Settings.compass_track_line): the
        # player's own ground point and the target's, both projected through
        # this camera, so the needle can join them. Computing it here is what
        # keeps the line on the ground the needle already lies on. Fixed
        # waypoint targets only - a live unit uses the marker above.
        if (track is None and not searching and dist > ARRIVE
                and not is_live_unit
                and getattr(self.s, "compass_track_line", False)):
            # `nav.needle_xy` for the player (in front of the camera);
            # `nav.clamped_target_xy` for the target, whose behind-camera
            # flip and edge clamp live with the other projection math.
            here = nav.needle_xy(M, px, py, pz, rw, rh)
            there = nav.clamped_target_xy(M, tx, ty, tz, rw, rh)
            if here is not None and there is not None:
                track = (here, there)
        # window covers the game client area; coords above are window-local
        n = self._needle
        if (n.x(), n.y(), n.width(), n.height()) != (rx, ry, rw, rh):
            n.setGeometry(rx, ry, rw, rh)
        all_pts = ring + (head or []) + (tail or [])
        text_xy = (sum(p[0] for p in ring) / len(ring),
                   max(p[1] for p in all_pts) + 6)
        n.set_scene(head, tail, ring, text_xy, dist, dz, label,
                    track_line=track, mob=mob)
        return True
