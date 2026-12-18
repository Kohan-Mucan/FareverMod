"""Entity HUD refresh logic: gather live lists, auto-mark done state and
force tracked/selected targets back into the lists.

Split out of `entity_overlay.py` (whose `_refresh` had grown past the UI line
budget) into a mixin so the overlay file stays small. Everything here mutates
`self` state (`_enemies`, `_chests`, ...) that `entity_render` draws.
"""
from __future__ import annotations

import dataclasses
import math
import re
import time
from collections import defaultdict

from ...data import names, units as udata
from ...data import dungeons
from ...core import chest_resolver, game_state
from ...core.scene import is_discovered_beacon
from ...geo import activities as geo_activities, orbs as geo_orbs, pois as geo_pois, zones as geo_zones
from ..tracker import (WAYPOINT_KINDS, is_goldorb_track_key,
                       track_id_part)
from .entity_rows import _is_chest_orb_id
from .last_death import LastDeathMixin


from .entity_row_helpers import (  # noqa: F401 (re-exported for callers/tests)
    _dev_hud_log, _target_in_saved_group, gold_orb_rows, one_row_per_activity)


class EntityGatherMixin(LastDeathMixin):
    """Provides `_refresh` and its data-collection helpers."""

    # Class-level (not per-instance) {profile: orb ids seen glowing this
    # session}: the overlay object can be rebuilt, the process cannot, and
    # the glow memory must survive both. See _sync_done_state section 2.
    _orb_glow_seen: dict = {}

    def _refresh(self):
        """Guarded HUD refresh: a fault logs one line and shows the last
        good list (review fix 6). Every caller - the 350 ms timer and
        each direct tap/select/hide call - goes through here, so no
        entry path can raise into the UI. The body only touches the
        rendered lists after it has gathered fresh data, so a fault
        mid-body leaves the on-screen list as it was."""
        try:
            self._refresh_body()
        except Exception as exc:
            try:
                _dev_hud_log(f"REFRESH skipped reason={exc!r}")
            except Exception:
                pass

    def _refresh_body(self):
        if self.model is None:
            return
        xyz = self.model.player_xyz()
        if xyz is None:
            return

        profile = self.model.player_profile()
        # Database lock cap (review fix 7): the profile flushes below
        # run with instant=True - a busy database (profdb busy_timeout
        # 5 s) fails the write at once instead of stalling this HUD
        # refresh for seconds. The batch stays pending and the 1 Hz
        # orb tick (the steady drumbeat) retries it, so nothing is
        # lost and the HUD never waits on the lock.
        # Character change: land the old character's pending batch now,
        # so its file is current before play moves on.
        try:
            self.s.flush_profile_on_switch(profile, instant=True)
        except Exception:
            pass
        # A queued batch whose 5-minute window closed is due by now:
        # land it before basing this tick's sync on the list.
        try:
            self.s.flush_due_profile_writes(instant=True)
        except Exception:
            pass
        # Memory copy (loaded from disk once per profile; see
        # get_poi_done_memory). Refuse entirely when our base is
        # empty while the disk file holds data (the wipe guard).
        done_list = self.s.get_poi_done_memory(profile)
        if not self.s.sync_done_list_safe(profile, done_list):
            return

        # Clear all lists while inside a dungeon/rift — overworld enemies, chests
        # and orbs are irrelevant there and stale data would be confusing.
        try:
            in_dg = game_state.in_instance(self.model)

            # If we just entered or just left a dungeon, clear ALL tracking
            if in_dg != self._last_was_in_dungeon:
                self._last_was_in_dungeon = in_dg  # Update first to prevent recursion
                if self._tracker is not None:
                    self._tracker.blockSignals(True)
                    try:
                        self._tracker.clear(reason="dungeon-transition")
                    finally:
                        self._tracker.blockSignals(False)
                self._sel = None

            if in_dg:
                # A death here is not a world corpse: drop it and absorb its
                # marker so it never shows up after leaving the dungeon.
                try:
                    self._ignore_instance_death()
                except Exception:
                    pass
                self.death_box.hide()
                self._enemies = []
                self._spark_mobs = []
                self._group_members = []
                self._group_away = []
                self._comps = []
                self._orbs = []
                self._gatherables = []
                self._chests = []
                self._loots = []
                self._foods = []
                self._static_pois = []
                self._activities = []
                return
        except Exception:
            pass

        _zid = geo_zones.resolve_zone(xyz[0], xyz[1], xyz[2])
        _zname = names.zone_name(_zid) if _zid else ""
        # Drop any raw technical IDs like "Z1", "Z2", "Z1_Enripit" that weren't mapped
        if _zname and re.fullmatch(r"Z\d+.*", _zname, re.IGNORECASE):
            _zname = ""
        self._track_last_death(_zid, xyz)
        isz = round(self.s.icon_size * self._scale)

        # Limit by range (400m) toggle restricts everything in the list to 400m.
        # Zone filtering was removed as it was unreliable.
        eff_max_dist = 400.0 if self.s.limit_by_zone else self.s.max_dist
        if eff_max_dist <= 0:
            eff_max_dist = 1000.0  # Plausible world-load limit if off

        # Companion range: False = 300m, Number = that range, True = eff_max_dist (fallback)
        c_debug = getattr(self.s, "show_companions_debug", False)
        if isinstance(c_debug, (int, float)) and not isinstance(c_debug, bool):
            comp_max_dist = float(c_debug)
        else:
            comp_max_dist = 300.0 if c_debug is False else eff_max_dist

        show_e = self.s.show_enemies
        show_s = getattr(self.s, "show_spark_mobs", False)

        self._gather_data(xyz, profile, done_list, eff_max_dist, comp_max_dist, show_e, show_s)
        done_list = self._sync_done_state(xyz, profile, done_list, eff_max_dist)
        self._force_selection_targets(xyz, profile, done_list, eff_max_dist)
        self._render_sections(profile, done_list, isz, show_e, show_s, xyz)
        self._check_auto_height()

    def _last_death_hook(self) -> None:
        """The corpse is dismissed: hide its row and drop its needle."""
        self.death_box.hide()
        tr = getattr(self, "_tracker", None)
        if tr is not None and self.s.track_kind == "death":
            tr.clear(reason="last-death-gone")

    def _track_last_death(self, zone_id, xyz=None) -> None:
        """The corpse spot the minimap's skull marks, remembered only while
        the LAST DEATH layer is on (off = nothing tracked at all, so the row
        and the skull follow one switch each)."""
        if self.s.entity_last_death:
            super()._track_last_death(zone_id, xyz)

    # --- 1) gather every section's list (selection cycles across all of them)
    def _gather_group_away(self) -> list:
        """Off-scene party members as (name, class, zone_name), for the
        PLAYERS section.

        The scene scan only ever sees heroes near you, so a member who is in
        another zone was previously invisible in the HUD entirely. The party
        roster carries every member at any distance, and each member's hero
        has a readable world position, so their zone resolves with the same
        anchor lookup the map uses.

        Reads the roster CACHE only (`cached_group_roster`), never a live
        decode: the decode is a heap sweep measured in seconds, and this runs
        on the overlay's tick. The DPS tracker seeds the same cache, so it is
        normally already warm; when it is not, this simply lists nothing
        rather than stalling the HUD.
        """
        cached = getattr(self.model, "cached_group_roster", None)
        zones_of = getattr(self.model, "group_member_zones", None)
        if not callable(cached) or not callable(zones_of):
            return []
        try:
            roster = cached()
            if roster is None:
                return []
            zones = zones_of(roster)
        except Exception:
            return []
        if not zones:
            return []
        # Members already listed from the scene carry a live distance; this
        # list is only for the ones the scene cannot see.
        shown = {getattr(e, "addr", 0) for e, _d in self._group_members}
        out = []
        for m in (getattr(roster, "members", None) or []):
            hero = getattr(m, "hero", 0) or 0
            if not hero or hero in shown or getattr(m, "is_me", False):
                continue
            zname = zones.get(hero)
            if not zname:
                continue
            try:
                cls = self.model.hero_class_of(hero) or ""
            except Exception:
                cls = ""
            out.append((getattr(m, "name", "") or "Hero", cls, zname))
        out.sort(key=lambda t: t[2].lower())
        return out

    def _gather_data(self, xyz, profile, done_list, eff_max_dist, comp_max_dist, show_e, show_s):
        # Using 2D distance for filtering ensures consistency with the Minimap's top-down view

        # Companion hidden set, read once for the gather filter below.
        comp_hidden = set(self.s.get_companion_hidden_units(profile))

        # ENEMIES: Grouping first to ensure the 'enemy_count' limit applies to groups, not raw units
        self._spark_mobs = []
        self._enemies = []

        if show_e or show_s:
            # Get a large pool of all potential enemies first
            pool = self.model.nearest_enemies(xyz, 150, eff_max_dist, use_2d=True)

            # 1. Handle Spark Mobs (Always bypass hidden/collected if toggle is ON)
            if show_s:
                spark_pool = [(e, d) for e, d in pool if udata.drops_spark(e.unit_id)]
                groups = {}
                for e, d in spark_pool:
                    name = names.unit_name(e.unit_id) or "?"
                    groups.setdefault(name, []).append((e, d))
                sorted_names = sorted(groups.keys(), key=lambda n: min(v[1] for v in groups[n]))
                for name in sorted_names[:self.s.enemy_count]:
                    self._spark_mobs.extend(groups[name])

            # 2. Handle Regular Enemies
            if show_e:
                hidden = set(self.s.get_entity_hidden_units(profile))
                if getattr(self.s, "entity_hide_collected", True):
                    hidden.update(done_list)

                groups = {}
                for e, d in pool:
                    # Filter out hidden
                    if e.unit_id in hidden:
                        continue
                    name = names.unit_name(e.unit_id) or "?"
                    groups.setdefault(name, []).append((e, d))

                sorted_names = sorted(groups.keys(), key=lambda n: min(v[1] for v in groups[n]))
                for name in sorted_names[:self.s.enemy_count]:
                    self._enemies.extend(groups[name])

        # All items in the entity list respect the 400m limit if enabled.
        # Zone filtering was removed as it was unreliable.
        self._group_members = self.model.nearest_group_members(
            xyz, self.s.group_count, eff_max_dist, use_2d=True) \
            if getattr(self.s, "show_group_members", False) else []
        # The local player is part of the party too ("players inc. myself"):
        # nearest_group_members deliberately excludes player_addr, so re-add
        # me at distance 0 the way the Dungeon HUD's PLAYERS list does - my
        # class always sorts first.
        if getattr(self.s, "show_group_members", False):
            pa = getattr(self.model, "player_addr", 0) or 0
            if pa and not any(getattr(e, "addr", 0) == pa for e, _d in self._group_members):
                me = next((e for e in self.model.units()
                           if e.is_hero and e.addr == pa
                           and not udata.is_codex_unit(e.unit_id)), None)
                if me is not None:
                    self._group_members.insert(0, (me, 0.0))
        # Members in another zone have no scene entity, so the list above can
        # never show them - this is where their location comes from (the
        # roster's own hero positions, resolved to a zone name).
        self._group_away = self._gather_group_away() \
            if getattr(self.s, "show_group_members", False) else []
        self._comps = self.model.nearest_companions(
            xyz, self.s.companion_count, eff_max_dist, player_zone=None, use_2d=True,
            hide_units=comp_hidden) \
            if self.s.show_companions else []
        self._orbs = self._ranked_orbs(xyz, profile, player_zone=None, max_dist=eff_max_dist) if self.s.show_orbs else []
        self._static_pois = []
        self._activities = []
        self._activity_live = None
        try:
            if getattr(self.s, "show_activities", False):
                _acount = int(getattr(self.s, "activity_count", 4) or 4)
                self._activities = geo_activities.undone(
                    None, xyz[0], xyz[1], limit=_acount, done=done_list)
                tk_act = getattr(self.s, "track_kind", "")
                tid_act = str(getattr(self.s, "track_id", "") or "")
                want = None
                if tk_act == "activity" and "|" in tid_act:
                    want = tid_act.rsplit("|", 1)[-1]
                elif self._sel and self._sel[0] == "activity":
                    want = self._sel[1]
                _done_l = {str(d or "").casefold() for d in done_list}
                if want and want.casefold() in _done_l:
                    next_a = None
                    if (self._tracker is not None and tk_act == "activity"
                            and getattr(self.s, "auto_select_next_collectible", False)):
                        next_a = next(
                            (a for a in self._activities
                             if str(a.id).casefold() != want.casefold()), None)
                    if self._tracker is not None and tk_act == "activity":
                        if next_a is not None:
                            # Auto-Track Next follows the same rule for quests:
                            # a finished quest hands over to the next undone
                            # quest on the HUD (same kind only).
                            self._sel = ("activity", next_a.id)
                            self._tracker.track(
                                "activity", geo_activities.track_key(next_a))
                        else:
                            self._tracker.clear(reason="activity-done")
                    if (next_a is None and self._sel
                            and self._sel[0] == "activity"
                            and self._sel[1] == want):
                        self._sel = None
                elif want and not any(a.id == want for a in self._activities):
                    a = next((a for a in geo_activities.load_activities()
                              if a.id == want), None)
                    if a is not None:
                        self._activities.append(a)
                if tk_act == "activity" and want:
                    try:
                        _orbs = self.model.live_chest_orbs()
                    except Exception:
                        _orbs = None
                    _tgt = geo_activities.live_orb_target(_orbs, want)
                    if _tgt is not None:
                        self._activity_live = _tgt
        except Exception:
            self._activities = []
            self._activity_live = None
        # The burst orbs of an open chest are their OWN group in the HUD
        # (GOLD ORBS), not rows inside WAYPOINT: one row per orb, each
        # with its own distance. Empty means the group is not shown.
        self._gold_orbs = gold_orb_rows(
            getattr(self._tracker, "group_children", [])
            if self._tracker is not None else [], xyz)

        if getattr(self.s, "show_gatherables", True):
            from ...geo import gatherables as geo_gatherables
            raw_g = []

            # 1. Live memory elements first
            for g in self.model.gatherables(player_zone=None, max_dist=eff_max_dist, use_2d=True):
                eid = g.elem_id or ""
                # A row has to be an id the gatherable TABLES name. The scene's
                # `is_gatherable` also catches other interactibles such as a
                # Rogue's thrown dagger; word lists cannot do this job
                # ("orbiting" contains "tin"). See docs/GAME_NOTES.md.
                if geo_gatherables.get_type_key(eid) is None:
                    continue
                dg = g.dist2d(xyz[0], xyz[1])
                raw_g.append(((g.x, g.y, g.z, "gather", eid, f"gl{g.addr}"), dg))

            # 2. Static nodes from JSON
            for g in geo_gatherables.load_nodes():
                d = math.hypot(g.x - xyz[0], g.y - xyz[1])
                if d <= eff_max_dist:
                    if any(math.hypot(g.x - ex, g.y - ey) < 2.0 for (ex, ey, ez, ek, el, ei), ed in raw_g):
                        continue
                    raw_g.append(((g.x, g.y, g.z, "gather", g.name, f"g{g.x}{g.y}"), d))

            # Sort groups by nearest member distance and take top N types
            raw_g.sort(key=lambda t: t[1])
            # Limit search to 20 nearest nodes to keep grouped counts small and relevant
            near_g = raw_g[:20]

            groups = defaultdict(list)
            for g_data, d in near_g:
                base = geo_gatherables.get_display_name(g_data[4])
                groups[base].append((g_data, d))

            sorted_group_names = sorted(groups.keys(), key=lambda n: min(v[1] for v in groups[n]))
            limited_names = sorted_group_names[:getattr(self.s, "gatherable_count", 5)]

            self._gatherables = []
            for name in limited_names:
                self._gatherables.extend(groups[name])
        else:
            self._gatherables = []

        # Force tracked unit/hero/gather into the list so it doesn't auto-flip when leaving range
        if self._tracker is not None:
            tk, tid, taddr = self.s.track_kind, self.s.track_id, self._tracker.locked_addr
            if tk == "unit" and tid:
                # 1. Check if we have a specific address match already in the lists
                has_tracked = (taddr and (any(getattr(e, "addr", None) == taddr for e, _ in self._enemies) or
                                         any(getattr(e, "addr", None) == taddr for e, _ in self._spark_mobs) or
                                         any(getattr(e, "addr", None) == taddr for e, _ in self._comps))) or \
                              (not taddr and (any(e.unit_id == tid for e, _ in self._enemies) or
                                              any(e.unit_id == tid for e, _ in self._spark_mobs) or
                                              any(e.unit_id == tid for e, _ in self._comps)))

                if not has_tracked:
                    # Find the best match in memory
                    ent = None
                    if taddr:
                        ent = next((e for e in self.model.units() if e.addr == taddr), None)
                    else:
                        # Find the nearest one of this type
                        cands = [(e, e.dist2d(xyz[0], xyz[1])) for e in self.model.units() if e.unit_id == tid]
                        if cands:
                            ent = min(cands, key=lambda x: x[1])[0]

                    if ent:
                        dist = ent.dist2d(xyz[0], xyz[1])
                        if udata.is_companion(ent.unit_id):
                            if self.s.show_companions:
                                self._comps.append((ent, dist))
                        elif show_s and udata.drops_spark(ent.unit_id):
                            self._spark_mobs.append((ent, dist))
                        elif show_e:
                            self._enemies.append((ent, dist))
            elif tk == "hero" and tid and taddr and getattr(self.s, "show_group_members", True):
                if not any(getattr(e, "addr", None) == taddr for e, _ in self._group_members):
                    ent = next((e for e in self.model.units() if e.addr == taddr
                                and not udata.is_codex_unit(e.unit_id)), None)
                    if ent:
                        self._group_members.append((ent, ent.dist2d(xyz[0], xyz[1])))
            elif tid and (tk in ("pos", "food", "checkpoint", "dungeon", "rift", "obelisk", "soulstone")
                              or (tk == "chest" and is_goldorb_track_key(tid))):
                try:
                    parts = tid.split("|")
                    coords_str = parts[0]
                    label = parts[1] if len(parts) > 1 else ""
                    tx, ty, tz = (float(v) for v in coords_str.split(","))
                    if not any(math.hypot(tx - p[0], ty - p[1]) < 0.5 for p, _ in self._static_pois):
                        dg = math.hypot(tx - xyz[0], ty - xyz[1])

                        # Use the dungeon data for boss info and clean names
                        boss_id, boss_level, dungeon_name = None, None, ""
                        if tk == "rift":
                            d_info = dungeons.get_dungeon_info(label)
                            if d_info:
                                display_name = d_info['name']
                                if not display_name.lower().startswith("rift"):
                                    display_name = f"Rift {display_name}"
                                boss_id = d_info['boss_id']
                            else:
                                display_name = label if (label and label.lower() != "rift") else "Rift"
                                if display_name.lower() != "rift" and not display_name.lower().startswith("rift"):
                                    display_name = f"Rift {display_name}"
                        elif tk == "respawn":
                            display_name = label if (label and label.lower() != "respawn") else "Respawn"
                        elif tk == "obelisk":
                            display_name = names.poi_label(label or tk)
                            dungeon_name = "Obelisk"
                        elif tk == "soulstone":
                            display_name = names.poi_label(label or tk)
                            dungeon_name = ""
                            if len(parts) > 2:
                                from .minimap_render import soulstone_zone_text
                                poi = geo_pois.by_id().get(parts[2])
                                # line 2 shows the summon zone (like a
                                # dungeon's name), not a literal "Soulstone"
                                dungeon_name = soulstone_zone_text(poi) or ""
                                # the summoned demon boss becomes the row's
                                # secondary icon (the soulstone gem stays the
                                # primary tile)
                                if poi and poi.spawn_unit:
                                    boss_id = poi.spawn_unit
                        elif tk == "dungeon":
                            d_info = dungeons.get_dungeon_info(label)
                            if d_info:
                                # `.get` for every field: a dungeon row the
                                # POI_Def left level-less must still draw its
                                # WAYPOINT row (`.get` keeps the row, a KeyError
                                # dropped the whole static-POI pass).
                                display_name = d_info.get('boss_name') or d_info.get('name') or label
                                dungeon_name = d_info.get('name') or "Dungeon"
                                boss_id = d_info.get('boss_id')
                                boss_level = d_info.get('level')
                            else:
                                # Use cleaned name from poi_locs if dungeon lookup fails
                                display_name = names.poi_label(label or tk)
                                for prefix in ("Dungeon ", "Boss "):
                                    if display_name.startswith(prefix):
                                        display_name = display_name[len(prefix):]
                                # Simple typo fix for display if we still don't have d_info
                                dungeon_name = "Dungeon"
                        elif tk == "chest":
                            # A tracked goldorb: `tracker.track` files a
                            # chest_orb click under "chest" (its key is a
                            # position, not a chest id), so this row names the
                            # event it belongs to, not a bare "Goldorb".
                            display_name = names.goldorb_label(label or tid)
                        else:
                            display_name = names.poi_label(label or tk)

                        sid = parts[2] if len(parts) > 2 else f"s{tx:.1f},{ty:.1f}"
                        row_kind = "chest_orb" if tk == "chest" else tk
                        self._static_pois.append(((tx, ty, tz, row_kind, display_name, sid, boss_id, boss_level, dungeon_name), dg))
                except (ValueError, IndexError):
                    pass
            elif tk == "gather" and tid:
                from ...geo import gatherables as geo_gatherables
                if "|" not in tid:
                    # Tracking by type name
                    if not any(geo_gatherables.get_display_name(g[4]) == tid for g, _ in self._gatherables):
                        # Find matching ones in memory/static and add at least the nearest one
                        cands = []
                        for g in self.model.gatherables(max_dist=eff_max_dist, use_2d=True):
                            # the same id gate: a stale type track must not
                            # rebuild a plant row from a non-gatherable id
                            if geo_gatherables.get_type_key(g.elem_id or "") is None:
                                continue
                            if geo_gatherables.get_display_name(g.elem_id or "") == tid:
                                cands.append(((g.x, g.y, g.z, "gather", g.elem_id, f"gl{g.addr}"), g.dist2d(*xyz[:2])))
                        for node in geo_gatherables.load_nodes():
                            if geo_gatherables.get_display_name(node.name) == tid:
                                if not any(math.hypot(node.x - p[0], node.y - p[1]) < 2.0 for p, _ in cands):
                                    cands.append(((node.x, node.y, node.z, "gather", node.name, f"g{node.x}{node.y}"), math.hypot(node.x - xyz[0], node.y - xyz[1])))
                        if cands:
                            self._gatherables.append(min(cands, key=lambda x: x[1]))
                else:
                    # Tracking specific instance
                    try:
                        parts = tid.split("|")
                        coords_str = parts[0]
                        label = parts[1] if len(parts) > 1 else ""
                        tx, ty, tz = (float(v) for v in coords_str.split(","))
                        # the row is named from the saved track, so only an id
                        # the tables carry may come back
                        if (geo_gatherables.get_type_key(label) is not None
                                and not any(math.hypot(tx - g[0], ty - g[1]) < 0.5
                                            for g, _ in self._gatherables)):
                            dg = math.hypot(tx - xyz[0], ty - xyz[1])
                            gid = parts[2] if len(parts) > 2 else f"g{tx}{ty}"
                            self._gatherables.append(((tx, ty, tz, "gather", label, gid), dg))
                    except (ValueError, IndexError):
                        pass

        if self.s.track_kind == "orb" and self.s.track_id:
            if not any(o.orb_id == self.s.track_id for o, _ in self._orbs):
                o = geo_orbs.by_id().get(self.s.track_id)
                if o and not self.s.is_done(o.orb_id, profile):
                    self._orbs.append((o, o.dist2d(xyz[0], xyz[1])))

        # (The burst orbs are NOT waypoint rows: `_gold_orbs`, filled
        # above, is their own HUD group - see entity_render's GOLD ORBS.)

    # --- 2) auto-mark opened chests / collected orbs as done in settings
    def _sync_done_state(self, xyz, profile, done_list, eff_max_dist):
        # One-way only: we add to done_list when a chest/orb is opened, but NEVER
        # auto-remove. Live state is unreliable during load transitions (e.g. dungeon
        # exit) — chests reappear in memory as "closed" before the game syncs their
        # state, which would wipe collected progress. Un-marking is manual only
        # (right-click on the minimap).
        changed = False

        # 1. Chests
        # Do not limit live chests check to player_zone here (scans all loaded elements)
        opened_chests: list[tuple[str, float, float]] = []
        for e in self.model.live_chests(max_dist=eff_max_dist, use_2d=True):
            if not e.elem_id:
                continue
            eid = e.elem_id
            if eid.lower() == "fightstone":
                # Generic live id shared by EVERY fight-spot chest — resolve
                # it to the fight-spot base so done stays per-chest (and the
                # generic id never lands in the profile).  live_chests()
                # usually does this; safety net for odd cases.  The bare
                # chest point is never the target (window: 60 m).
                # ⛔ ORB-CHEST ACTIVITY LOGIC — user-approved edit 2026-12-11.
                fs = [c for c in self.model.chests if "fightstone" in c.chest_id.lower() and c.chest_id != "FightStone"]
                nearest = min(fs, key=lambda c: math.hypot(c.x - e.x, c.y - e.y)) if fs else None
                if nearest is None or math.hypot(nearest.x - e.x, nearest.y - e.y) >= 60.0:
                    continue  # unresolvable — never touch the generic id
                eid = nearest.chest_id
            is_open = e.state and e.state.lower() in ("opened", "open", "looted")
            if is_open:
                if eid not in done_list:
                    done_list.append(eid)
                    changed = True
                opened_chests.append((eid, e.x, e.y))
            else:
                # A closed live chest is not evidence that a persisted mark is
                # stale. During zoning/loading the game can briefly report a
                # collected chest as closed; removing the mark here makes the
                # minimap and Entity HUD show it as uncollected again. Manual
                # un-marking remains available from the minimap.
                # ⛔ ORB-CHEST ACTIVITY LOGIC — DO NOT EDIT (see
                # docs/CHEST_ORB_LOGIC.md).
                pass

        # 2. World Orbs (RedOrb_World)
        # Glow disappears reliably when collected. A live `RedOrb_World_<n>`
        # id IS the prefab id the static index keys on, so it resolves by id
        # first (position matching only for an id the index doesn't know).
        # Session memory of which orbs have glowed (class-level, so it
        # survives across ticks). A dark read only counts for an orb that
        # glowed earlier this session, unless the game state is `Disabled`.
        # See docs/GAME_NOTES.md.
        seen_glow = EntityGatherMixin._orb_glow_seen.setdefault(profile, set())
        for oid, glow, ox, oy, ostate in self.model.world_orb_fx():
            orb = geo_orbs.resolve(oid, ox, oy)
            if orb is None:
                continue
            sid = orb.orb_id
            if glow:
                seen_glow.add(sid)
                continue
            # The game's own state (core/model.world_orb_fx): Disabled =
            # collected, read directly at any loaded range, with no glow
            # history needed. See docs/GAME_NOTES.md.
            if str(ostate or "").strip().lower() != "disabled" \
                    and sid not in seen_glow:
                continue        # fx never seen, state not collected -> no opinion
            newly_collected = sid not in done_list
            if newly_collected:
                done_list.append(sid)
                changed = True
            # The orb the compass is tracking was picked up -> CLEAR it. A
            # tracked orb is locked to the one you picked, so the needle must
            # not turn to the next nearest orb (reported live 2026-12-13); the
            # old hand-off did exactly that, and it was the swap. Guarded by
            # distance so a LOD-missing glow far away cannot clear a target
            # across the map.
            if (newly_collected and self._tracker is not None
                    and self.s.track_kind == "orb"
                    and self.s.track_id == sid):
                if orb.dist2d(xyz[0], xyz[1]) <= 30.0:
                    self._tracker.clear(reason="orb-collected")
            # Glow can be missing during load transitions or distance LOD, so
            # it is not sufficient evidence to remove a persisted collection
            # mark. Manual reset only.

        # ⛔ ORB-CHEST ACTIVITY LOGIC — DO NOT EDIT (see docs/CHEST_ORB_LOGIC.md).
        #
        # 3. Activity orbs (ChestOrb / TimerCollectRun) — done when their end
        #    chest opens (e.g. Z1_World_Greenlands_ChestOrb_3_Chest_7 means the
        #    Z1_World_Greenlands_ChestOrb_3 activity is collected). End-chest ids
        #    may end in "_Chest_<n>" or just "_Chest". The base activity id
        #    (e.g. ..._ChestOrb_3) is exactly what the minimap's chest_orb
        #    section checks against the done list, so derive it straight from
        #    the opened chest id — no live-orb scan, and no prefix ambiguity
        #    between e.g. ChestOrb_3 and ChestOrb_30.
        from ...core.chest_orb_groups import activity_base_id as _group_base
        for cid, cx, cy in opened_chests:
            base = chest_resolver.activity_base_id(cid)
            if not base:
                continue
            # No name list: the base is an activity base only when it
            # names orbs, by the one ring-fenced orb test (the same
            # probe one_row_per_activity uses).
            if not chest_resolver.is_event_orb_id(_group_base(cid) + "_Orb_1"):
                continue
            # The reward chest's `_Chest_<n>` number does NOT reliably name its
            # activity (e.g. ..._ChestOrb_10_Chest_2 sits on the ..._ChestOrb_12
            # base), so the id prefix must not decide which activity is done —
            # mark the NEAREST activity base instead.  If none is close, the
            # chest stands alone (its own id is already in done_list above) and
            # no activity is attributed.
            near, nd = None, chest_resolver.ACTIVITY_BASE_MATCH_DIST
            for c in self.model.chests:
                if not chest_resolver.is_event_orb_id(c.chest_id + "_Orb_1"):
                    continue
                d = math.hypot(c.x - cx, c.y - cy)
                if d <= nd:
                    near, nd = c, d
            if near and near.chest_id not in done_list:
                done_list.append(near.chest_id)
                changed = True

        # 4. Ascension activities — a Completed course is done, so its
        #    checkpoints/finish shouldn't linger as goldorb markers on the map.
        #    Start points are teleporters and stay visible regardless of course
        #    completion, so we never auto-mark them done.
        for e in self.model.obelisks(max_dist=eff_max_dist, use_2d=True):
            eid_l = (e.elem_id or "").lower()
            if not any(x in eid_l for x in ("checkpoint", "start_", "finish_")):
                continue
            if "start_" in eid_l or eid_l.endswith("_start"):
                continue  # teleporter — keep visible even when the course is complete
            if (e.state or "").lower() == "completed" and e.elem_id not in done_list:
                done_list.append(e.elem_id)
                changed = True

        # 5. Respawn points and obelisks (fast travel): one activation each, so
        #    one discovery rule (`is_discovered_beacon`). A discovered beacon is
        #    the map's "done" (it drops the thick red ring). One-way like
        #    chests: a just-loaded beacon can read "Closed" for a tick, and
        #    un-discovering one the player has already used would be wrong.
        for e in self.model.obelisks(max_dist=eff_max_dist, use_2d=True):
            if not e.elem_id or not is_discovered_beacon(e):
                continue
            if e.elem_id not in done_list:
                done_list.append(e.elem_id)
                changed = True

        # 6. World-map quests: live completedOnce entries save as done only
        # after the same set reads completed for a few seconds.
        _act_fn = getattr(self.model, "activity_states", None)
        _act_states = _act_fn() if callable(_act_fn) else None
        if geo_activities.auto_mark_done(
                _act_states, done_list, profile, time.monotonic()):
            changed = True

        # Drop stale generic "FightStone" done entries (written by older builds
        # before live fight-chest ids were resolved) — they'd hide every fight
        # chest.  ⛔ ORB-CHEST ACTIVITY LOGIC — DO NOT EDIT.
        if any(d.lower() == "fightstone" for d in done_list):
            done_list = [d for d in done_list if d.lower() != "fightstone"]
            changed = True

        if changed:
            if profile:
                # Batch write: memory updates now (the row hides this
                # tick); the file write lands with the next 5-minute
                # batch (or on close / character change), never per pickup.
                self.s.queue_profile_progress(profile, done_list)
            else:
                self.s.save()
        return done_list

    # --- 3) chest list + keep selection/tracker valid
    def _force_selection_targets(self, xyz, profile, done_list, eff_max_dist):
        done_lower = {str(done_id or "").casefold() for done_id in done_list}
        # Read once: the tracked/selected re-add and the final pass use the
        # same collection state the HUD list is filtered by.
        comp_hidden = set(self.s.get_companion_hidden_units(profile))
        for d in done_list:
            b = chest_resolver.activity_base_id(d)
            if b:
                done_lower.add(b.casefold())
        try:
            raw_chests = self.model.nearest_chests_merged(
                xyz, self.s.chest_count + 20, eff_max_dist,
                player_zone=None, use_2d=True) if self.s.show_chests else []
        except Exception as exc:
            # A busy or half-read model must not kill the list build.
            _dev_hud_log(f"CHESTS read failed {exc!r}")
            raw_chests = []

        # Filter out recipes, event orbs (ChestOrb/TimerCollectRun) and collected chests
        raw_chests = [c for c in raw_chests if "recipe" not in c.chest_id.lower() and "recipe" not in (c.loot_table or "").lower() and not _is_chest_orb_id(c.chest_id)]
        if getattr(self.s, "entity_hide_collected", True):
            # Collected check mirrors the minimap: exact id match OR the
            # activity-base match.  Event end-chests re-spawn with new
            # `_Chest_<n>` numbers (…_ChestOrb_3_Chest_7 -> base …_ChestOrb_3),
            # so an exact-only check keeps showing a completed event chest.
            # Normalize BOTH sides: done end-chest ids contribute their base
            # (same end_open_profile set the minimap builds).
            def _is_done(cid: str) -> bool:
                if str(cid or "").casefold() in done_lower:
                    return True
                b = chest_resolver.activity_base_id(cid)
                return bool(b and b.casefold() in done_lower)
            raw_chests = [c for c in raw_chests if not _is_done(c.chest_id)]

        # ONE row per activity: the live base element and its end chest are
        # the same chest and must not show twice ("Chest Orb 13" and
        # "Chest Orb 13 1"). A fault here falls back to the plain list.
        try:
            self._chests = one_row_per_activity(raw_chests)[
                :self.s.chest_count]
        except Exception as exc:
            _dev_hud_log(f"CHESTS dedupe failed {exc!r}")
            self._chests = raw_chests[:self.s.chest_count]

        # Dropped loot on the ground (ent.interactible.LootDrop) — the
        # dungeon HUD owns rift loot; the overworld list shows the rest
        self._loots = self.model.loot_drops(
            max_dist=eff_max_dist, use_2d=True) \
            if getattr(self.s, "show_loot", True) else []

        # Player-placed food (Plainswalker Feast, alchemist cauldrons, ...)
        try:
            self._foods = self.model.food_stations(
                max_dist=eff_max_dist, use_2d=True)
        except Exception:
            self._foods = []

        if (self.s.track_kind == "chest" and self.s.track_id
                and getattr(self.s, "show_chests", True)):
            try:
                from ...core.chest_resolver import ChestRow
                parts = self.s.track_id.split("|")
                coords_str = parts[0]
                label = parts[1] if len(parts) > 1 else "chest"
                raw_id = parts[2] if len(parts) > 2 else label

                tx, ty, tz = (float(v) for v in coords_str.split(","))

                # Filter out recipes from the HUD list even if tracked
                if "recipe" in label.lower():
                    pass
                else:
                    if len(parts) <= 2:
                        matching_c = next((c for c in self.model.chests if c.chest_id == label), None)
                        if not matching_c:
                            matching_c = next((c for c in self.model.chests if math.hypot(tx - c.x, ty - c.y) < 1.0), None)
                        raw_id = matching_c.chest_id if matching_c else label

                    if not _is_chest_orb_id(raw_id) and (not getattr(self.s, "entity_hide_collected", True) or not _is_done(raw_id)):
                        is_in_list = False
                        for c in self._chests:
                            if c.chest_id == raw_id or math.hypot(tx - c.x, ty - c.y) < 1.0:
                                is_in_list = True
                                break
                        if not is_in_list:
                            # Explicit chest tracking (codex list / minimap) is a
                            # fixed waypoint — the chest is static, so distance
                            # must never drop the row or clear the tracker (a
                            # far target used to vanish at >800m).
                            dist = math.hypot(tx - xyz[0], ty - xyz[1])
                            matching_c = next((c for c in self.model.chests if c.chest_id == raw_id), None)
                            loot_table = matching_c.loot_table if matching_c else label
                            level = matching_c.level if matching_c else None
                            self._chests.append(ChestRow(raw_id, dist, loot_table, level, None, False, tx, ty, tz))
            except Exception as exc:
                # A bad tracked id, a busy model or a missing static index:
                # name it and keep the rest of the list.
                _dev_hud_log(f"TRACKED CHEST re-add failed {exc!r}")

        # Force active selection into target lists so selection persists across ticks
        if self._sel is not None:
            skind, skey = self._sel
            if (skind == "hero" and getattr(self.s, "show_group_members", True)
                    and not any(str(getattr(e, "addr", None)) == str(skey) for e, _ in self._group_members)):
                ent = next((e for e in self.model.units() if str(getattr(e, "addr", None)) == str(skey)
                            and not udata.is_codex_unit(getattr(e, "unit_id", None))), None)
                if ent:
                    self._group_members.append((ent, ent.dist2d(xyz[0], xyz[1])))
            elif (skind == "comp" and getattr(self.s, "show_companions", True)
                  and not any(str(getattr(e, "addr", None)) == str(skey)
                              and e.unit_id not in comp_hidden for e, _ in self._comps)):
                ent = next((e for e in self.model.units() if str(getattr(e, "addr", None)) == str(skey)
                            and e.unit_id not in comp_hidden), None)
                if ent:
                    self._comps.append((ent, ent.dist2d(xyz[0], xyz[1])))
            elif skind == "enemy" and getattr(self.s, "show_enemies", True):
                # For enemies, skey is the unit_id. If no unit of this type is in the list, force the nearest one.
                if not any(e.unit_id == skey for e, _ in self._enemies):
                    cands = [(e, e.dist2d(xyz[0], xyz[1])) for e in self.model.units() if e.unit_id == skey]
                    if cands:
                        ent, dist = min(cands, key=lambda x: x[1])
                        self._enemies.append((ent, dist))
            elif skind == "gather" and getattr(self.s, "show_gatherables", True):
                from ...geo import gatherables as geo_gatherables
                # For gatherables, skey is the display name
                if not any(geo_gatherables.get_display_name(g[4]) == skey for g, _ in self._gatherables):
                    # Find matching ones in memory/static and add at least the nearest one
                    cands = []
                    for g in self.model.gatherables(max_dist=eff_max_dist, use_2d=True):
                        if geo_gatherables.get_display_name(g.elem_id or "") == skey:
                            cands.append(((g.x, g.y, g.z, "gather", g.elem_id, f"gl{g.addr}"), g.dist2d(*xyz[:2])))
                    for node in geo_gatherables.load_nodes():
                        if geo_gatherables.get_display_name(node.name) == skey:
                            if not any(math.hypot(node.x - p[0], node.y - p[1]) < 2.0 for p, _ in cands):
                                cands.append(((node.x, node.y, node.z, "gather", node.name, f"g{node.x}{node.y}"), math.hypot(node.x - xyz[0], node.y - xyz[1])))
                    if cands:
                        self._gatherables.append(min(cands, key=lambda x: x[1]))
            elif (skind == "orb" and self.s.show_orbs
                  and not any(str(o.orb_id) == str(skey) for o, _ in self._orbs)):
                if not getattr(self.s, "entity_hide_collected", True) or not self.s.is_done(skey, profile):
                    o = geo_orbs.by_id().get(skey)
                    if o:
                        self._orbs.append((o, o.dist2d(xyz[0], xyz[1])))
            elif (skind in ("chest", "recipe") and getattr(self.s, "show_chests", True)
                  and not _is_chest_orb_id(skey)
                  and not any(str(c.chest_id) == str(skey) for c in self._chests)):
                if not getattr(self.s, "entity_hide_collected", True) or str(skey or "").casefold() not in done_lower:
                    from ...core.chest_resolver import ChestRow
                    matching_c = next((c for c in self.model.chests if str(c.chest_id) == str(skey)), None)
                    if matching_c:
                        dist = matching_c.dist2d(xyz[0], xyz[1])
                        self._chests.append(ChestRow(matching_c.chest_id, dist, matching_c.loot_table, matching_c.level, None, False, matching_c.x, matching_c.y, matching_c.z))

        # Deduplicate unit lists by address to prevent duplicate HUD rows
        def _dedup_units(lst):
            seen, res = set(), []
            for item, dist in lst:
                addr = getattr(item, "addr", id(item))
                if addr not in seen:
                    seen.add(addr)
                    res.append((item, dist))
            return res

        self._enemies = _dedup_units(self._enemies)
        # A hidden companion stays out of the list even when the tracked or
        # selected re-adds above run past the gather's own hide filter - the
        # collection entry is the only thing that decides it.
        self._comps = [(e, d) for e, d in _dedup_units(self._comps)
                       if e.unit_id not in comp_hidden]
        self._group_members = _dedup_units(self._group_members)

        # 2) keep selection valid (auto-flip to first available target)
        targets = self._targets()
        _chain_cleared = False

        # A collected gold orb steps to the next orb IN THE SAME SET
        # only. Gold orbs have their own rule: never a chest, never a
        # world orb, never an orb from another set, and not gated by
        # auto_select_next_collectible (that toggle owns
        # chests/orbs/gatherables only).
        # This runs on EVERY refresh while the tracked target is a gold
        # orb, not only when the HUD selection leaves the list: the
        # tracked orb's own WAYPOINT row is re-added every refresh, so
        # its selection never looks "gone" and a selection-gone-only
        # step never fired (TimerCollectRun orbs stayed on the taken one).
        # Two sources, same set (same activity base): the GOLD ORBS
        # rows (burst orbs of an open chest) and the live event orbs
        # (model.live_chest_orbs - the only list a time trial chain
        # ever sits in; it never enters _gold_orbs, so a TimerCollectRun
        # orb found no next row and the needle stayed on the taken orb).
        # Lowest orb number first; a start orb is never the next target.
        # The step fires only when the tracked orb is really gone
        # (not enabled in the live read): a live time-trial orb has
        # no HUD row, so its selection looks "gone" every tick, and
        # stepping on that alone would jump the needle every tick.
        if getattr(self.s, "track_kind", "") == "chest" and is_goldorb_track_key(getattr(self.s, "track_id", "")):
            from ...core.chest_orb_groups import (activity_base_id as _set_base,
                                                  _is_start_orb)
            _gone_id = track_id_part(self.s.track_id)
            _gone_base = _set_base(_gone_id)
            _live = None
            _read_live = getattr(getattr(self, "model", None), "live_chest_orbs", None)
            if callable(_read_live):
                try:
                    _live = _read_live()
                except Exception:
                    _live = None
            _live_by_id = {}
            if _live is not None:
                for _e in _live:
                    _eid = str(getattr(_e, "elem_id", "") or "")
                    if _eid:
                        _live_by_id[_eid] = _e
            if _live is not None:
                _gone_el = _live_by_id.get(_gone_id)
                _collected = (_gone_el is None or
                              (getattr(_gone_el, "state", "") or "").lower()
                              in chest_resolver.ORB_DONE_STATES)
            else:
                # No live read (failed read or a fake model): the GOLD
                # ORBS row leaving the list is the collected signal.
                _collected = _gone_id not in {
                    o.get("id") for o in getattr(self, "_gold_orbs", []) or []}
            _cand = {}
            for _o in getattr(self, "_gold_orbs", []) or []:
                _oid = str(_o.get("id") or "")
                if _oid and _oid != _gone_id and _gone_base and _set_base(_oid) == _gone_base:
                    _cand[_oid] = _o
            for _oid, _e in _live_by_id.items():
                if (_oid == _gone_id or not _gone_base
                        or _set_base(_oid) != _gone_base
                        or _is_start_orb(_oid)
                        or (getattr(_e, "state", "") or "").lower()
                        in chest_resolver.ORB_DONE_STATES):
                    continue
                _cand.setdefault(_oid, {
                    "id": _oid, "x": _e.x, "y": _e.y,
                    "z": getattr(_e, "z", 0.0),
                    "label": names.goldorb_label(_oid)})
            def _orb_num(_oid):
                _m = re.search(r"_orb_(\d+)$", _oid or "", re.IGNORECASE)
                return int(_m.group(1)) if _m else 1 << 30
            _next = (min(_cand.values(), key=lambda o: _orb_num(o.get("id")))
                     if _cand else None)
            if not _collected:
                pass                 # still up: keep everything as it is
            elif _next is not None:
                if self._sel is not None:
                    self._sel = ("static", _next["id"])
                self._track(
                    "chest_orb",
                    f"{_next['x']:.1f},{_next['y']:.1f},{_next.get('z', 0.0):.1f}"
                    f"|{_next.get('label') or _next['id']}|{_next['id']}",
                    force=True)
            elif _live is not None and _gone_id in _live_by_id:
                # Last orb of the set just taken (its dead element is
                # still in the read): clear, never keep the old spot.
                # A gone element with no read at all keeps the waypoint
                # below - an unload is not a collection.
                if self._tracker is not None:
                    self._tracker.clear(reason="goldorb-chain-done")
                    _chain_cleared = True
                if (self._sel is not None and self._sel[0] == "static"
                        and self._sel[1] == _gone_id):
                    self._sel = None
            else:
                # Last burst orb collected: keep the waypoint so the
                # guards below do not treat a gold orb as gone.
                # Section 3 clears it once the group drops the child.
                pass

        if self._sel is not None and self._sel not in targets:
            old_sel = self._sel
            self._sel = None

            # A tracked waypoint is a world spot ("x,y,z|label|id"), not a row,
            # so it can match no row key and look gone. Never retarget it here;
            # the gold-orb step above owns its end. One target in the app:
            # clearing here dropped a hand-tracked child with no click.
            if getattr(self.s, "track_kind", "") in WAYPOINT_KINDS:
                self._sel = old_sel

            # Spark Mobs: Auto-select the next available spark mob ONLY if a spark mob was actively selected by user
            elif old_sel and old_sel[0] == "spark" and getattr(self.s, "show_spark_mobs", False):
                next_spark = next((t for t in targets if t[0] == "spark"), None)
                if next_spark:
                    self._sel = next_spark
                    self._track("unit", next_spark[1], force=True)

            # Collectibles: ONLY auto-select the next one if the toggle is actually ON in settings
            elif getattr(self.s, "auto_select_next_collectible", False):
                old_kind = old_sel[0]
                # A collected ORB hands over to the next orb, like a chest.
                # It only hands over once it is really COLLECTED (its profile
                # done mark): an orb that merely left the list (walking away,
                # more orbs in range re-ranking the short list) must never
                # swap the tracked orb to a different one (reported live
                # 2026-12-13).
                orb_ready = True
                if old_kind == "orb":
                    try:
                        orb_ready = bool(self.s.is_done(old_sel[1], profile))
                    except Exception:
                        orb_ready = False
                old_layer_on = {
                    "chest": bool(getattr(self.s, "show_chests", True)),
                    "gather": bool(getattr(self.s, "show_gatherables", True)),
                    "orb": bool(getattr(self.s, "show_orbs", True)),
                }.get(old_kind, False)
                if old_kind in ("chest", "gather", "orb") and orb_ready and old_layer_on:
                    # The next one of the SAME kind, and nothing else: a picked
                    # chest hands over to another chest, a collected orb to the
                    # next orb. It used to fall back
                    # to any collectible when none of that kind was left, which
                    # put the needle on a nearby plant after the last chest of
                    # a run (reported live 2026-12-13). With none left the
                    # target clears: section 3 below owns a collected chest's
                    # end.
                    next_coll = next((t for t in targets if t[0] == old_kind), None)

                    if next_coll:
                        limit = eff_max_dist if eff_max_dist > 0 else 500.0
                        if next_coll[0] == "orb":
                            o = next((orb for orb, _dist in self._orbs if orb.orb_id == next_coll[1]), None)
                            dist = o.dist2d(xyz[0], xyz[1]) if o else 9999.0
                            if dist <= limit:
                                self._sel = next_coll
                                self._track("orb", next_coll[1], force=True)
                        elif next_coll[0] == "chest":
                            c = next((ch for ch in self._chests if ch.chest_id == next_coll[1]), None)
                            if c and c.dist <= limit:
                                label = names.chest_label(c.chest_id, c.loot_table)
                                self._sel = next_coll
                                self._track("chest", f"{c.x:.1f},{c.y:.1f},{c.z:.1f}|{label}|{c.chest_id}", force=True)
                        elif next_coll[0] == "gather":
                            # next_coll[1] is the type name (e.g. "Madrigold")
                            self._sel = next_coll
                            self._track("gather", next_coll[1], force=True)

            # If the selected target is gone and no auto-replacement was found, clear the compass & map pan.
            # A tracked fixed waypoint (chest/child included) has no row to
            # match, so it must not look "gone" here - the needle's own rules
            # (arrival, done, chain) own its end. One target in the app:
            # clearing here dropped a hand-tracked child with no click.
            if (not _chain_cleared and self._sel is None
                    and self._tracker is not None
                    and getattr(self.s, "track_kind", "") not in WAYPOINT_KINDS
                    and getattr(self.s, "track_kind", "") != "orb"):
                self._tracker.clear(reason="selection-gone")
                mgr = self._tracker.parent()
                if mgr:
                    map_ov = getattr(mgr, "overlays", {}).get("map")
                    if map_ov and hasattr(map_ov, "canvas") and (map_ov.canvas._pan_x != 0.0 or map_ov.canvas._pan_y != 0.0):
                        map_ov.canvas._pan_x = map_ov.canvas._pan_y = 0.0
                        map_ov.canvas.update()

        # 3) fallback: clear tracker if the target is now "done" (handles minimap clicks without HUD selection)
        if self._tracker is not None and self.s.track_kind in ("orb", "chest", "recipe", "gather", "pos"):
            tk, tid = self.s.track_kind, self.s.track_id
            parts = tid.split("|")
            target_id = parts[-1] if (tk in ("chest", "recipe", "gather", "pos") and len(parts) >= 3) else (tid if tk == "orb" else "")

            if tk in ("chest", "recipe", "gather", "pos") and not target_id:
                try:  # resolve from coords
                    coords_str = parts[0]
                    label = parts[1] if len(parts) > 1 else ""
                    tx, ty, _ = (float(v) for v in coords_str.split(","))
                    if tk in ("chest", "recipe"):
                        matching_c = next((c for c in self.model.chests if math.hypot(tx - c.x, ty - c.y) < 1.0), None)
                        target_id = matching_c.chest_id if matching_c else label
                    else:
                        target_id = label
                except Exception:
                    target_id = label

            # Only auto-clear the tracker if we are hiding collected items.
            # If the user is showing collected items, they likely want to be able to point at them.
            # A burst-orb child held in a saved group is never "done" here:
            # opening its chest marks the chest's activity base done (see
            # section 3 above), and the old exact-id pass cleared a tracked
            # child whose base had just been marked - the waypoint vanished
            # with no click (2026-12-11 run.log). A child still in its group
            # is a live target; the group tick prunes it when collected.
            if target_id and self.s.is_done(target_id, profile) and getattr(self.s, "entity_hide_collected", True):
                if not _target_in_saved_group(self.s, profile, tid):
                    self._tracker.clear(reason="entity-hud-done")
