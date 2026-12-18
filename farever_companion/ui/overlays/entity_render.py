"""Entity HUD section rendering.

Builds the RowSpec lists for every HUD section (spark mobs, enemies, group,
companions, gatherables, orbs, chests, rift, waypoints) and fills the pooled
sections. Split out of `entity_overlay.py` to keep that file under the UI
line budget.
"""
from __future__ import annotations

import math
from collections import defaultdict

from .. import theme
from ...core import game_state
from ...data import icons, names, units as udata
from ...geo import activities as geo_activities, orbs as geo_orbs
from .entity_rows import (
    RowSpec, dist_text, hud_view_phi, level_dz, side_bearing)
from .minimap_render import done_marker
from .entity_gather import _dev_hud_log


def _static_waypoint_marker(kind: str) -> str:
    """Map-marker asset name for a tracked static-POI kind (the Entity HUD
    waypoint row icon, matching the minimap's marker art). Soulstones use the
    bundled `soulstone` gem marker; a plain tracked position (an NPC or a
    codex-card mob) uses the `npc` marker.

    It used to fall back to 'map-pin'. That pin DOES draw as a HUD tile —
    `tile_marker('map-pin')` reads the loose map_icons file, so the row was
    never blank (a tracked bear's WAYPOINT row, 2026-12-03) — what has no art
    is the MINIMAP's map-pin: no minimap-atlas sprite and an empty
    `ui_icon('map-pin')`, so the map drew the bare dot. The row now asks for
    `npc` so the HUD and the map show the same waypoint art, and a tracked
    NPC reads as an NPC rather than a generic pin. Only `pos` reaches here:
    the static list carries pos / dungeon / rift / obelisk / soulstone, and
    the four named kinds return above."""
    if kind in ("dungeon", "rift"):
        return "rift" if kind == "rift" else "dungeon"
    if kind == "obelisk":
        return "obelisk"
    if kind == "respawn":
        return "respawnpoint"
    if kind == "soulstone":
        return "soulstone"
    if kind == "chest_orb":
        # A tracked goldorb uses the minimap's own goldorb marker.
        return "goldorb"
    if kind == "pos":
        return "npc"
    return "npc"


def gold_orb_specs(rows, sel, accent, px, py, pz, phi,
                   cb_for=None) -> list:
    """RowSpec list for the GOLD ORBS group: one row per burst orb, each
    with its own distance. EMPTY when there are no orbs; the caller then
    hides the whole group, so an empty group never shows a header or a
    blank row."""
    out = []
    for o in rows or []:
        key = ("static", o["id"])
        on = sel == key
        d = o.get("dist")
        if d is None:
            try:
                d = math.hypot(o["x"] - px, o["y"] - py)
            except (TypeError, ValueError):
                d = 0.0
        out.append(RowSpec(
            None, None, accent if on else theme.GOLD,
            o["label"], accent if on else theme.TEXT,
            value=dist_text(d, side_bearing(phi, px, py, o["x"], o["y"])),
            level_dz=level_dz(o.get("z"), pz),
            bold=False, highlight=on, outlined=True,
            cb=(cb_for(key) if cb_for else None),
            marker="goldorb", key=key))
    return out


def _waypoint_mob_uid(kind: str, p_data) -> str | None:
    """The unit id a tracked 'pos' waypoint names, or None.

    A codex card's Track pins a LIVE unit: its key ('x,y,z|name|unit_id') keeps
    the unit id as the trailing field, which `entity_gather` copies into the
    row's sid. That mob's own sprite is the row's tile (an enemy row's icon).
    A plain position (an NPC or a chest poi id) has no Units sprite and keeps
    the neutral marker.
    """
    if kind != "pos" or len(p_data) <= 5:
        return None
    uid = p_data[5]
    return uid if uid and icons.has_icon("Units", uid) else None


def _height_sorted(groups, pz):
    """Mob groups ordered by height, the one nearest the player first.

    A group sits where its closest-height member is: a target on the
    player's own floor (`0m`) sorts first, then the next height up or down,
    and so on. Distance is the tie-break, so rows that share a height keep
    the nearest-first order they had. A group whose z could not be read has
    no reading and sorts after every measured one.
    """
    def key(item):
        variants = item[1]
        heights = [abs(r) for r in (level_dz(e.z, pz) for e, _d in variants)
                   if r is not None]
        return (not heights,
                min(heights) if heights else 0.0,
                min(d for _e, d in variants))
    return sorted(groups.items(), key=key)


class EntityRenderMixin:
    """Provides `_render_sections` and one helper per section."""

    def _locked_pair(self, variants):
        """The `(entity, dist)` pair the needle locked, when it is in this group.

        A tracked unit id can have many live instances; the row names the one
        the needle points at so distance and turn cue agree with the compass.
        """
        fn = getattr(self, "_is_tracked_instance", None)
        if fn is None:
            return None
        for v in variants:
            e = v[0]
            if fn("unit", getattr(e, "unit_id", None),
                  getattr(e, "addr", None)):
                return v
        return None

    def _render_sections(self, profile, done_list, isz, show_e, show_s, xyz=None):
        # The tick's own player position supplies every row's height column
        # (`level_dz`); a direct render call (the dev tab, a test) passes
        # none and falls back to the model's own position — the same
        # fallback the loots section below already used. Without it only
        # the loot rows got a reading, so the dev preview never showed a
        # ▲/▼ and the height column could not be judged at all.
        if xyz is None and self.model is not None:
            xyz = self.model.player_xyz()
        pz = xyz[2] if xyz else None
        px, py = (xyz[0], xyz[1]) if xyz else (None, None)
        phi = hud_view_phi(self, xyz)

        # 2.5) render spark mobs
        if show_s:
            self.spark_box.show()
            groups = defaultdict(list)
            for e, d in self._spark_mobs:
                name = names.unit_name(e.unit_id) or "?"
                groups[name].append((e, d))

            sorted_groups = _height_sorted(groups, pz)
            specs = []
            for name, variants in sorted_groups:
                variants.sort(key=lambda x: x[1])
                tracked_pair = self._locked_pair(variants)
                sel_pair = next((v for v in variants if ("spark", v[0].unit_id) == self._sel), None)
                e, d = tracked_pair or (sel_pair if sel_pair else variants[0])
                count = len(variants)
                key = ("spark", e.unit_id)
                tracked = tracked_pair is not None or self._is_tracked("unit", e.unit_id)

                # Icon color: Use standard enemy color (Red) so they look like enemies,
                # but use the Accent for the name color and tracking status.
                icon_col = theme.KIND_COLOR.get(e.kind, theme.DANGER)
                name_col = self.s.hud_accent or theme.ACCENT
                spark_sheet = next(
                    (sh for sh in ("pets", "collection") if icons.has_icon(sh, e.unit_id)),
                    "Units")

                dz = level_dz(e.z, pz)
                specs.append(RowSpec(
                    spark_sheet, e.unit_id, icon_col, name if count <= 1 else f"{name} (x{count})", name_col,
                    sub="◈ TRACKING" if tracked else "",
                    value=dist_text(d,
                                    side_bearing(phi, px, py, e.x, e.y)),
                    level_dz=dz,
                    bold=tracked, highlight=tracked,
                    outlined=True, outline_border=1,
                    cb=(lambda k=key: self._select(*k)),
                    key=key))
            self.spark_box.fill(specs, isz)
            self.spark_box.setVisible(bool(specs))
        else:
            self.spark_box.hide()

        # 3) render enemies
        if show_e:
            self.enemy_box.show()

            # Sort groups by nearest member distance
            # (Note: self._enemies is already limited to N groups by the logic in _refresh)
            groups = defaultdict(list)
            for e, d in self._enemies:
                name = names.unit_name(e.unit_id) or "?"
                groups[name].append((e, d))

            sorted_groups = _height_sorted(groups, pz)

            specs = []
            for name, variants in sorted_groups:
                variants.sort(key=lambda x: x[1])
                # The locked instance is the one the needle points at: the row
                # reads its distance and cue, so every surface names the same mob.
                tracked_pair = self._locked_pair(variants)
                # Check if the user selected a specific member of this group
                sel_pair = next((v for v in variants if ("enemy", v[0].unit_id) == self._sel), None)
                e, d = tracked_pair or (sel_pair if sel_pair else variants[0])
                count = len(variants)

                key = ("enemy", e.unit_id)
                # Badge shows if this unit type is tracked
                tracked = tracked_pair is not None or self._is_tracked("unit", e.unit_id)

                is_boss = udata.is_boss(e.unit_id)
                is_elite = udata.is_elite(e.unit_id)
                # Bosses: a gold icon-box border. Elites: a silver one — the
                # thicker 4px ring alone made an elite read as a boss in
                # game, so the two could not be told apart.
                border_col = (theme.GOLD if is_boss
                              else theme.SILVER if is_elite else None)

                # Base color for this row (Default: Danger/Red for enemies)
                base_col = theme.KIND_COLOR.get(e.kind, theme.DANGER)

                # Icon and Outline color
                if is_boss:
                    col = theme.GOLD
                elif is_elite:
                    col = theme.SILVER
                else:
                    col = base_col

                # Name color - Accent if selected/tracked, otherwise Gold for boss, normal (Red) for elite/trash
                if is_boss:
                    name_col = theme.GOLD
                elif tracked:
                    name_col = self.s.hud_accent or theme.ACCENT
                else:
                    name_col = base_col

                display_name = name if count <= 1 else f"{name} (x{count})"
                dz = level_dz(e.z, pz)
                specs.append(RowSpec(
                    "Units", e.unit_id, col, display_name, name_col,
                    sub="◈ TRACKING" if tracked else "",
                    value=dist_text(d,
                                    side_bearing(phi, px, py, e.x, e.y)),
                    level_dz=dz,
                    bold=is_boss or tracked, highlight=tracked,
                    outlined=True, outline_border=4 if (is_boss or is_elite) else 2,
                    border_color=border_col,
                    cb=(lambda k=key: self._select(*k)),
                    right_cb=(lambda u=e.unit_id: self._hide_unit(u)),
                    key=key))

            # Undo slot for enemies
            panel = getattr(self, "_main_win", None)
            last = getattr(panel, "_last_hidden_unit", None) if panel else None
            if last:
                hidden_units = set(self.s.get_entity_hidden_units(profile))
                if last[0] in hidden_units:
                    specs.append(RowSpec(
                        "Units", last[0], theme.MUTED, last[1], theme.MUTED,
                        sub="Undo Last Hidden", value="HIDDEN",
                        highlight=True, outlined=True,
                        cb=lambda: panel._unhide_last_unit() if panel else None,
                        right_cb=lambda: panel._unhide_last_unit() if panel else None,
                        key=("hidden", last[0])))

            self.enemy_box.fill(specs, isz)
            tag = ""
            if not getattr(self.model, "units_ok", True):
                tag = "READ FAILED · RETRYING"
            self.enemy_box.header.set_tag(tag)
            self.enemy_box.setVisible(bool(specs) or bool(tag))
        else:
            self.enemy_box.hide()

        # 3.5) render group members
        if getattr(self.s, "show_group_members", False):
            self.group_box.show()
            # per-session death tracking: alive(>0) -> dead(<=0) transition
            from ...core import attributes as _attr
            deaths = getattr(self, "_player_deaths", {})
            prev_alive = getattr(self, "_player_prev_alive", {})
            for e, _d in self._group_members:
                addr = getattr(e, "addr", None)
                if not addr:
                    continue
                try:
                    hp = _attr.health(self.model.hl, e.addr)
                except Exception:
                    continue
                if hp is None:
                    continue
                alive = hp > 0
                was = prev_alive.get(addr)
                if was is True and not alive:
                    deaths[addr] = deaths.get(addr, 0) + 1
                prev_alive[addr] = alive
            self._player_deaths = deaths
            self._player_prev_alive = prev_alive

            specs = []
            for e, d in self._group_members:
                addr = getattr(e, "addr", None)
                key = ("hero", addr)
                sel = addr is not None and key == self._sel
                # Badge follows the selected row; the instance check keeps it
                # on the needle's locked hero.
                tracked = sel and self._is_tracked_instance("hero", e.unit_id, addr)
                cls_name = e.cls or ""
                resolved = getattr(e, "hero_class", None) or udata.resolve_hero_class(cls_name, getattr(e, "unit_id", None))
                hero_class = resolved.lower() if resolved else "warrior"

                col_hex = theme.HERO.get(hero_class, theme.TEXT)
                col = col_hex  # Keep class color even when selected/tracked
                # My own row: hero_display_name keys on the group roster and
                # never matches me, so it would fall back to the class label.
                # Resolve me directly instead (same pattern as the Dungeon
                # HUD's named renderer).
                pa = getattr(self.model, "player_addr", 0) or 0
                is_me = bool(addr and pa and addr == pa)
                if is_me:
                    nm = f"{self.model.player_name(pa) or 'You'} (You)"
                else:
                    nm = self.model.hero_display_name(e)
                dz = level_dz(e.z, pz)
                specs.append(RowSpec(
                    None, None, col, nm, col,
                    sub="◈ TRACKING" if tracked else "",
                    value=dist_text(d,
                                    side_bearing(phi, px, py, e.x, e.y)),
                    level_dz=dz,
                    bold=tracked, highlight=tracked, outlined=True,
                    ui_icon="player",
                    cb=(lambda k=key: self._select(*k)) if addr is not None else None,
                    key=key))
            # Members outside the local scene: no live entity, so no distance -
            # their zone name (from the roster's hero position) is the payload.
            for nm, cls, zname in getattr(self, "_group_away", None) or []:
                # hero_class_of already returns the canonical class name
                # ("Warrior"), so this matches the scene rows' colour key.
                col = theme.HERO.get((cls or "").lower(), theme.MUTED)
                specs.append(RowSpec(
                    None, None, col, nm, col,
                    sub=zname, sub_color=theme.MUTED,
                    value="AWAY", value_color=theme.MUTED,
                    outlined=True, ui_icon="player"))
            self.group_box.fill(specs, isz)
            n_dead = sum(deaths.values())
            # The gather step adds me at distance 0 when in-world, so the
            # row count IS the party size; the old +1 assumed the rows only
            # list other members and double-counted me when present.
            pa = getattr(self.model, "player_addr", 0) or 0
            me_in_list = pa and any(
                getattr(e, "addr", 0) == pa for e, _d in self._group_members)
            total = len(specs) + (0 if me_in_list else 1)
            hdr = f"PLAYERS · {total}" + (f" · ☠{n_dead}" if n_dead else "")
            self.group_box.header.set_text(hdr)
            tag = ""
            if not getattr(self.model, "units_ok", True):
                tag = "READ FAILED · RETRYING"
            self.group_box.header.set_tag(tag)
            self.group_box.setVisible(bool(specs) or bool(tag))
        else:
            self.group_box.hide()

        # 4) render wild companions (critters) - their own section, never
        # enemies, never distance-capped. Ones missing from the account
        # collection get flagged.
        if self.s.show_companions:
            self.comp_box.show()
            specs = []
            n_new = 0
            for e, d in self._comps:
                unit_id = e.unit_id
                # unit_name humanizes an id no sheet names on its own
                display_name = names.unit_name(unit_id)

                missing = self._owned is not None and unit_id not in self._owned
                n_new += missing
                addr = getattr(e, "addr", None)
                sel = addr is not None and ("comp", addr) == self._sel
                # Badge follows the selected row; the instance check keeps it
                # on the needle's locked companion.
                tracked = sel and self._is_tracked_instance("unit", unit_id, addr)
                # The one shared Spark predicate — this row used to spell the rule
                # itself ("spark" in the display name), so a companion the id
                # named but the label didn't still went unmarked here.
                is_spark = udata.is_spark_variant(unit_id)

                if tracked:
                    col = self.s.hud_accent or theme.ACCENT
                else:
                    col = theme.GOLD if (missing or is_spark) else theme.GOOD

                sub_bits = [b for b in (
                    "★ SPARK" if is_spark else "",
                    "★ NOT COLLECTED" if missing else "",
                    "◈ TRACKING" if tracked else "") if b]
                if tracked:
                    sub_bits.append(unit_id)
                icon_sheet = icons.map_icon_sheet(unit_id)
                dz = level_dz(e.z, pz)
                specs.append(RowSpec(
                    icon_sheet, unit_id, col,
                    display_name, col,
                    sub="  ·  ".join(sub_bits),
                    value=dist_text(d,
                                    side_bearing(phi, px, py, e.x, e.y)),
                    level_dz=dz,
                    bold=missing or tracked or is_spark,
                    highlight=missing or tracked, outlined=True,
                    outline_border=2,
                    border_color=theme.GOLD if is_spark else None,
                    cb=(lambda k=("comp", addr): self._select(*k)) if addr is not None else None,
                    right_cb=(lambda u=unit_id: self._hide_companion(u)),
                    key=("comp", addr)))

            # Undo slot for companions (excludes mounts & gliders)
            panel = getattr(self, "_main_win", None)
            last = getattr(panel, "_last_hidden_comp", None) if panel else None
            if last and not (last[0].startswith("Mount_") or last[0].startswith("Glider_")):
                hidden_comps = set(self.s.get_companion_hidden_units(profile))
                if last[0] in hidden_comps:
                    specs.append(RowSpec(
                        "pets", last[0], theme.MUTED, last[1], theme.MUTED,
                        sub="Undo Last Hidden", value="HIDDEN",
                        highlight=True, outlined=True,
                        cb=lambda: panel._unhide_last_comp() if panel else None,
                        right_cb=lambda: panel._unhide_last_comp() if panel else None,
                        key=("hidden", last[0])))

            self.comp_box.fill(specs, isz)
            tag = "WILD"
            if not getattr(self.model, "units_ok", True):
                tag = "READ FAILED · RETRYING"
            self.comp_box.header.set_tag(tag)
            self.comp_box.setVisible(bool(specs))
        else:
            self.comp_box.hide()

        # 4.5) render gatherables (Ores/Plants)
        if getattr(self.s, "show_gatherables", True):
            self.gather_box.show()
            from ...geo import gatherables as geo_gatherables

            # Group them for rendering (similar to enemies)
            groups = defaultdict(list)
            for g_data, d in self._gatherables:
                # Size is filtered before grouping: a row is named by its
                # nearest variant, so a node the size row hides must not be
                # the one that keeps the group on screen.
                if not geo_gatherables.is_size_enabled(self.s, g_data[4]):
                    continue
                base = geo_gatherables.get_display_name(g_data[4])
                groups[base].append((g_data, d))

            sorted_groups = sorted(groups.items(), key=lambda x: min(v[1] for v in x[1]))

            specs = []
            for name, variants in sorted_groups:
                variants.sort(key=lambda x: x[1])
                g_data, d = variants[0]
                count = len(variants)

                label = g_data[4]
                key = ("gather", name)
                tracked = self._is_tracked("gather", name)
                if tracked:
                    # The row names the node the needle follows (same spot,
                    # distance and turn cue), never another node of the type.
                    tr = getattr(self, "_tracker", None)
                    fn = getattr(tr, "tracked_gather_node", None)
                    node = fn(name) if fn is not None else None
                    if node is not None:
                        match = next((v for v in variants
                                      if math.hypot(v[0][0] - node[0],
                                                    v[0][1] - node[1]) < 1.0), None)
                        if match is not None:
                            g_data, d = match
                            label = g_data[4]

                name_l = label.lower()
                is_ore = geo_gatherables.is_ore(label)
                # Per-type ore color (used to tint the fallback ore sprite).
                # Ores keep a grey icon ring + grey text so the icon reads clearly.
                ore_color = None
                if is_ore:
                    ore_base = geo_gatherables.get_base_name(label).lower()
                    ore_color = theme.ORE_COLOR.get(ore_base)
                if is_ore:
                    accent = theme.KIND_COLOR.get("ore", "#c2c6d0")  # grey icon ring
                    text_col = ore_color or theme.KIND_COLOR.get("ore", "#c2c6d0")
                else:
                    # Flowers: one generic shape, no ring, GREEN text so the
                    # label reads clearly without any background wash.
                    accent = theme.KIND_COLOR["flower"]
                    flower_base = geo_gatherables.get_base_name(label).lower()
                    flower_color = theme.FLOWER_COLOR.get(flower_base, theme.KIND_COLOR["flower"])
                    text_col = theme.KIND_COLOR["flower"]
                col = self.s.hud_accent if tracked else text_col

                # Auto-scale logic match (for sub-text or visual emphasis)
                is_large = "_large" in name_l or "_big" in name_l or "tungstene" in name_l

                display_name = name if count <= 1 else f"{name} (x{count})"
                marker = geo_gatherables.get_icon_name(label)

                # Check if this gatherable type is enabled in settings
                type_key = geo_gatherables.get_type_key(label)
                if type_key and type_key not in self.s.show_gatherable_types:
                    continue

                # If the per-type sprite isn't actually resolvable from the atlas
                # (e.g. the minimap sheet was renamed), fall back to the single
                # generic "ore"/"flower" sprite, tinted per-item to its type color
                # (1 ore / 1 flower — the same sprite recolored per variant).
                marker_tint = None
                icon_pixmap = None
                border_color = None
                if not icons.atlas_sprite_resolvable("minimap", marker):
                    if is_ore:
                        marker = "ore"
                        marker_tint = ore_color or accent
                    else:
                        marker = "flower"
                        marker_tint = flower_color
                sub = ""
                if tracked:
                    sub = "◈ TRACKING"

                dz = level_dz(g_data[2], pz)
                specs.append(RowSpec(
                    None, None,
                    # Ores use their per-type color; plants use the single flower
                    # sprite tinted to their per-plant color (1:1 with the atlas).
                    accent,
                    display_name, col,
                    sub=sub,
                    value=dist_text(d,
                                    side_bearing(phi, px, py, g_data[0], g_data[1])),
                    level_dz=dz,
                    bold=tracked or is_large,
                    highlight=tracked, outlined=True,
                    # Ores keep a thin grey ring; flowers get NO outline — just the
                    # tinted sprite (cleaner, and the green ring read as ~2px thick).
                    outline_border=1 if not is_ore else 2,
                    ring=True,
                    thin_ring=True,
                    cb=(lambda k=key: self._select(*k)),
                    marker=marker,
                    marker_tint=marker_tint,
                    icon_pixmap=icon_pixmap,
                    border_color=border_color,
                    key=key))
            self.gather_box.fill(specs, isz)
            self.gather_box.header.set_tag("")
            self.gather_box.setVisible(bool(specs))
        else:
            self.gather_box.hide()

        # 5) render the nearest uncollected secret orbs (click = compass needle)
        if self.s.show_orbs:
            self.orb_box.show()
            orb_col = theme.KIND_COLOR["orb"]
            specs = []
            for o, d in self._orbs:
                done = self.s.is_done(o.orb_id, profile)
                tracked = self._is_tracked("orb", o.orb_id)

                col = self.s.hud_accent if tracked else orb_col

                dz = level_dz(o.z, pz)
                specs.append(RowSpec(
                    None, None, col if tracked else None, geo_orbs.orb_label(o.orb_id), col,
                    sub="◈ TRACKING" if tracked else "",
                    value=dist_text(d,
                                    side_bearing(phi, px, py, o.x, o.y)),
                    level_dz=dz,
                    bold=tracked,
                    highlight=tracked, outlined=True,
                    outline_border=2,
                    cb=(lambda oid=o.orb_id: self._select("orb", oid)),
                    marker=done_marker("orb") if done else "orb",
                    key=("orb", o.orb_id)))
            self.orb_box.fill(specs, isz)
            self.orb_box.header.set_tag(
                "" if self._orbs else "ALL MARKED")
            self.orb_box.setVisible(bool(specs))
        else:
            self.orb_box.hide()

        # 6) render chests (also selectable -> trackable on the map)
        if self.s.show_chests:
            self.chest_box.show()
            specs = []
            try:
                done_lower = {str(done_id or "").casefold() for done_id in done_list}
                for c in self._chests:
                    is_recipe = "recipe" in c.chest_id.lower() or (c.loot_table and "recipe" in (c.loot_table or "").lower())
                    kind = "recipe" if is_recipe else "chest"
                    color = theme.CHEST  # Keep gold color even when selected/tracked

                    done = str(c.chest_id or "").casefold() in done_lower
                    label = names.chest_label(c.chest_id, c.loot_table)

                    cx, cy, cz = c.x, c.y, c.z
                    # check if this specific chest is the tracked target
                    is_tracked = self._is_tracked(kind, f"{cx:.1f},{cy:.1f},{cz:.1f}|{label}") or \
                                 self._is_tracked("pos", f"{cx:.1f},{cy:.1f},{cz:.1f}|{label}")

                    accent = theme.CHEST
                    if is_recipe:
                        marker = "Recipe2" if done else "Recipe"
                    else:
                        marker = done_marker("chest") if done else "chest"

                    sub = ""
                    if is_tracked:
                        state_tag = (c.state or ("OPENED" if done else "CLOSED")).upper()
                        sub = f"◈ TRACKING  ·  {state_tag}"

                    name_col = self.s.hud_accent if is_tracked else color

                    dz = level_dz(c.z, pz)
                    specs.append(RowSpec(
                        None, None, None if (done or is_recipe) else accent, label, name_col,
                        sub=sub,
                        value=dist_text(c.dist,
                                        side_bearing(phi, px, py, c.x, c.y)),
                        level_dz=dz,
                        bold=is_tracked, highlight=is_tracked, outlined=True,
                        outline_border=2,
                        cb=(lambda k=(kind, c.chest_id): self._select(*k)),
                        marker=marker,
                        key=(kind, c.chest_id)))
            except Exception as exc:
                # A bad chest row must never kill the HUD paint:
                # name it and draw the rows built so far.
                _dev_hud_log(f"CHEST rows failed {exc!r}")
            self.chest_box.fill(specs, isz)
            self.chest_box.header.set_tag("")
            self.chest_box.setVisible(bool(specs))
        else:
            self.chest_box.hide()

        # --- LOOT (dropped loot on the ground; rarity floor + best first) --
        if getattr(self, "_loots", None):
            from .loot_rows import build_loot_specs
            xyz = xyz or (self.model.player_xyz() if self.model is not None else None) or (0.0, 0.0, 0.0)
            loot_specs = build_loot_specs(
                self._loots, xyz, getattr(self.s, "loot_filter", "Off"),
                is_tracked=self._is_tracked, track=self._track,
                accent=self.s.hud_accent, phi=phi)
            if loot_specs:
                self.loot_box.show()
                self.loot_box.fill(loot_specs, isz)
                self.loot_box.header.set_tag("")
                self.loot_box.setVisible(True)
            else:
                self.loot_box.hide()
        else:
            self.loot_box.hide()

        # --- PLAYER FOOD (placed feasts / cauldrons) ------------------------
        if getattr(self, "_foods", None):
            xyz = xyz or (self.model.player_xyz() if self.model is not None else None) or (0.0, 0.0, 0.0)
            from ...data.items import catalog as _cat

            def _fdist(f):
                return f.dist2d(xyz[0], xyz[1])

            food_specs = []
            for f in sorted(self._foods, key=_fdist)[:4]:
                disp_name, iid = _cat.resolve_food_info(f.name)
                dz = level_dz(f.z, pz)
                pos_key = f"{f.x:.1f},{f.y:.1f},{f.z:.1f}|{disp_name}"
                _it = getattr(self, "_is_tracked", None)
                tracked = bool(_it and _it("food", pos_key))
                _tr = getattr(self, "_track", None)
                common = dict(
                    accent="#FB923C", name=disp_name, name_color="#FDBA74",
                    value=dist_text(_fdist(f),
                                    side_bearing(phi, px, py, f.x, f.y)),
                    level_dz=dz, bold=tracked, highlight=tracked,
                    cb=(lambda k=pos_key: _tr("food", k)) if _tr else None,
                    key=("food", getattr(f, "addr", None)))
                food_specs.append(RowSpec("item", iid, **common))
            if food_specs:
                self.food_box.show()
                self.food_box.fill(food_specs, isz)
                self.food_box.header.set_tag("")
                self.food_box.setVisible(bool(food_specs))
            else:
                self.food_box.hide()
        else:
            self.food_box.hide()

        # RIFT TIMER card — two gates: the section switch (entity_show_rift,
        # the Entity HUD's own titlebar button) and the global mode
        # (show_rift_timer Off / Active / Always). Section off wins outright,
        # so no game-state read happens for a hidden section.
        rift_mode = (self._get_rift_mode()
                     if getattr(self.s, "entity_show_rift", True) else "Off")

        rst = game_state.rift(self.model) if rift_mode != "Off" else None
        if rst and rst.state in ("WARNING", "ACTIVE", "CLOSING", "SCHEDULED"):
            show_card = (rift_mode == "Always") or (rift_mode == "Active" and rst.state in ("WARNING", "ACTIVE", "CLOSING"))
            if show_card:
                self.rift_box.show()
                self.rift_box.header.set_tag("")
                r_key = ("rift_active", f"s{rst.poi_x:.1f},{rst.poi_y:.1f}" if rst.poi_x is not None else "rift_schedule")
                r_sel = self._sel == r_key

                # Highlight only during active/warning (15m + 3m window)
                is_active_window = rst.state in ("WARNING", "ACTIVE", "CLOSING")
                r_col = theme.GOLD if rst.state in ("WARNING", "SCHEDULED") else (theme.DANGER if rst.state == "CLOSING" else (theme.GOOD if rst.state == "ACTIVE" else theme.TEXT))

                in_range = getattr(rst, "in_range", False)
                at_any_rift = getattr(rst, "at_any_rift", False)
                subzone = getattr(rst, "subzone", rst.rift_name or "")

                area = subzone if subzone and subzone != "Rift" else ""
                t = rst.formatted_time
                show_time = bool(t) and rst.state != "ACTIVE"

                # LINE 1 is the rift's NAME alone, LINE 2 its numbers. The
                # state word ("Starting In" / "Closing In") must never ride in
                # the name: "Rift · Outer Ruins of Tihocha Starting In" wrapped
                # over four lines in the HUD and stranded the numbers in the
                # value column (2026-12-07).
                prefix = "Rift" if is_active_window else "Next Rift"
                if area:
                    r_label = f"{prefix} · {area}"
                else:
                    r_label = (rst.status_label or "Rift Active") \
                        if rst.state == "ACTIVE" else prefix

                # The one warning line that survives an out-of-range read.
                r_sub = ""
                if area and not in_range and at_any_rift:
                    if rst.state == "WARNING":
                        r_sub = f"Rift is at {area}"
                    elif rst.state in ("ACTIVE", "CLOSING"):
                        r_sub = f"WRONG LOCATION · Head to {area}"

                pxyz = self.model.player_xyz() if self.model is not None else None
                r_val = ""
                if rst.poi_x is not None and pxyz:
                    r_val = (f"{math.hypot(rst.poi_x - pxyz[0], rst.poi_y - pxyz[1]):.0f}m")
                # LINE 2 — the countdown in the tracker's level green, then
                # the distance in the row's colour, on one line under the name.
                numbers = "&nbsp;&nbsp;".join(n for n in (
                    f'<font color="{theme.GOOD}">{t}</font>' if show_time else "",
                    f'<font color="{r_col}">{r_val}</font>' if r_val else "") if n)
                r_line = "<br>".join(p for p in (
                    numbers,
                    f'<font color="{theme.MUTED}">{r_sub}</font>'
                    if r_sub else "") if p)

                # Size: Active/Warning/Closing (The "Rift" is active) is 16px, Upcoming is 17px
                r_fs = 16 if is_active_window else 17

                self.rift_box.fill([RowSpec(
                    None, None, "#C084FC" if is_active_window else None,
                    r_label, r_col,
                    sub=r_line, sub_color=theme.MUTED,
                    bold=is_active_window or r_sel,
                    highlight=is_active_window or r_sel,
                    outlined=True, marker="rift",
                    elide=True,
                    cb=(lambda k=r_key: self._select(*k)),
                    key=r_key,
                    font_size=r_fs
                )], isz)
            else:
                self.rift_box.hide()
        else:
            self.rift_box.hide()

        # 6.4) render undone quests (world activities not yet completed)
        _acts = getattr(self, "_activities", None)
        if _acts and getattr(self.s, "show_activities", False):
            a_specs = []
            _alive = getattr(self, "_activity_live", None)
            for a in _acts:
                akey = ("activity", a.id)
                asel = self._sel == akey
                atkey = geo_activities.track_key(a)
                atracked = self._is_tracked("activity", atkey)
                tx, ty, tz = a.x, a.y, a.z
                if atracked and _alive is not None:
                    tx, ty, tz = _alive[0], _alive[1], _alive[2]
                ad = (math.hypot(tx - px, ty - py)
                      if px is not None and py is not None else 0.0)
                # Like orbs/chests: the second line shows only on the tracked
                # row. Untracked quest rows stay one line.
                asub = ""
                if atracked:
                    if _alive is not None and _alive[3] is not None:
                        asub = "◈ TRACKING  ·  ORB " + str(_alive[3])
                    else:
                        asub = "◈ TRACKING  ·  " + geo_activities.kind_label(a.kind)
                        _objs = getattr(a, "objectives", ()) or ()
                        if _objs:
                            _otxt = _objs[0] + ("…" if len(_objs) > 1 else "")
                            asub += "  ·  " + _otxt
                acol = self.s.hud_accent if (asel or atracked) else theme.KIND_COLOR.get("activity", theme.ACCENT)
                a_specs.append(RowSpec(
                    None, None, acol, a.name,
                    self.s.hud_accent if (asel or atracked) else theme.TEXT,
                    sub=asub,
                    sub_color=(self.s.hud_accent if atracked else theme.MUTED),
                    value=dist_text(ad, side_bearing(phi, px, py, tx, ty)),
                    level_dz=level_dz(tz, pz),
                    bold=asel or atracked, highlight=asel or atracked,
                    ui_icon=geo_activities.activity_icon(a),
                    icon_pixmap=icons.asset_icon(
                        geo_activities.activity_icon(a), isz),
                    outlined=True, outline_border=2,
                    cb=(lambda k=akey: self._select(*k)),
                    right_cb=(lambda aid=a.id, nm=a.name:
                              self._toggle_activity_done(aid, nm)),
                    key=akey))
            self.activity_box.header.set_text("QUESTS  ·  " + str(len(a_specs)))
            self.activity_box.header.set_tag("")
            _last_done = getattr(self, "_last_done_act", None)
            if _last_done:
                _done_ids = {str(d or "").casefold() for d in (done_list or [])}
                if _last_done[0].casefold() in _done_ids:
                    a_specs.append(RowSpec(
                        None, None, theme.MUTED, _last_done[1], theme.MUTED,
                        sub="Undo Last Done", value="DONE",
                        highlight=True, outlined=True,
                        ui_icon=geo_activities.DONE_ICON,
                        icon_pixmap=icons.asset_icon(
                            geo_activities.DONE_ICON, isz),
                        cb=self._undo_last_activity_done,
                        right_cb=self._undo_last_activity_done,
                        key=("activity_done", _last_done[0])))
            self.activity_box.show()
            self.activity_box.fill(a_specs, isz)
        elif hasattr(self, "activity_box"):
            self.activity_box.hide()

        # 6.5) render tracked static POIs (Dungeons/Obelisks/Waypoints)
        specs = []
        if self._static_pois:
            self.static_box.header.set_text("WAYPOINT  ◈ TRACKING")

            for p_data, d in self._static_pois:
                label = p_data[4]
                kind = p_data[3]
                key = ("static", p_data[5])
                # boss_id is at index 6, level at index 7, dungeon_name at index 8
                boss_id = p_data[6] if len(p_data) > 6 else None
                level = p_data[7] if len(p_data) > 7 else None
                dname = p_data[8] if len(p_data) > 8 else ""
                sel = self._sel == key

                # Determine icon and accent based on kind
                ui_icon = ""
                marker_name = _static_waypoint_marker(kind)

                # A codex card's Track pins a LIVE unit: the row draws the
                # mob's own sprite (an enemy row's tile) instead of the
                # generic waypoint marker.
                mob_uid = _waypoint_mob_uid(kind, p_data)
                has_mob = bool(mob_uid)
                flow_col = theme.DANGER
                if has_mob:
                    marker_name = ""
                    flow_col = (theme.GOLD if udata.is_boss(mob_uid)
                                else theme.SILVER if udata.is_elite(mob_uid)
                                else theme.DANGER)

                sub = ""
                sub_color = None

                if level:
                    # Line 1: Boss Name  ·  Level # (Boss Name bold, Level normal)
                    label = f"<b>{label}</b>  ·  Level {level}"
                elif dname:
                    # Line 1: Bold Title for Dungeons/Obelisks
                    label = f"<b>{label}</b>"

                if dname:
                    # Line 2: Dungeon Name / POI Type
                    sub = dname
                    sub_color = self.s.hud_accent if sel else theme.GOLD

                soul_col = theme.KIND_COLOR.get("soulstone", theme.ACCENT)
                dz = level_dz(p_data[2], pz)
                if boss_id:
                    acc = self.s.hud_accent if sel else (soul_col if kind == "soulstone" else None)
                    boss_acc = self.s.hud_accent if sel else theme.GOLD
                    color = self.s.hud_accent if sel else theme.GOLD
                    # Same two-icon layout as dungeons: the kind marker as the
                    # primary tile (the soulstone gem) plus the boss sprite as
                    # the secondary tile. The soulstone demons are elites, not
                    # bosses, so the boss sprite's border is silver to match
                    # the codex's elite badges.
                    if kind == "soulstone" and not sel:
                        boss_acc = (theme.SILVER if udata.is_elite(boss_id)
                                    else theme.GOLD)
                    specs.append(RowSpec(
                        None, None, acc, label or kind.capitalize(), color,
                        sub=sub, sub_color=sub_color,
                        value=dist_text(d,
                                        side_bearing(phi, px, py,
                                                     p_data[0], p_data[1])),
                        level_dz=dz,
                        bold=False, highlight=sel, outlined=True,
                        cb=(lambda k=key: self._select(*k)),
                        ui_icon=ui_icon, marker=marker_name,
                        extra_icon=("Units", boss_id, "", True, boss_acc),
                        key=key,
                        size_override=isz + 2 if kind in ("dungeon", "rift") else None))
                else:
                    acc = self.s.hud_accent if sel else (
                        flow_col if has_mob
                        else soul_col if kind == "soulstone"
                        else theme.GOLD if kind == "chest_orb" else None)
                    color = self.s.hud_accent if sel else theme.TEXT
                    specs.append(RowSpec(
                        "Units" if has_mob else None,
                        mob_uid if has_mob else None,
                        acc, label or kind.capitalize(), color,
                        sub=sub, sub_color=sub_color,
                        value=dist_text(d,
                                        side_bearing(phi, px, py,
                                                     p_data[0], p_data[1])),
                        level_dz=dz,
                        bold=False, highlight=sel, outlined=True,
                        cb=(lambda k=key: self._select(*k)),
                        marker=marker_name,
                        ui_icon=ui_icon,
                        key=key,
                        size_override=isz + 2 if kind in ("dungeon", "rift") else None))
        death = self._last_death_spec(xyz, pz, phi, isz) if xyz else None
        # its OWN group above WAYPOINT: the corpse is not a waypoint, and the
        # old insert-at-the-top kept renaming WAYPOINT's header (a section
        # whose title changed with its content, under the tracked POIs). The
        # group has no header of its own: the row already reads "Last death".
        if death is not None:
            self.death_box.show()
            self.death_box.fill([death], isz)
        else:
            self.death_box.hide()
        if specs:
            self.static_box.show()
            self.static_box.fill(specs, isz)
        else:
            self.static_box.hide()
            self.static_box.header.set_text("WAYPOINT")
        # GOLD ORBS: every burst orb of a chest open in this session, one
        # row each with its own position and distance, in a group of its
        # own. No orbs, no group: no header, no blank row.
        g_specs = gold_orb_specs(
            getattr(self, "_gold_orbs", []), self._sel, self.s.hud_accent,
            px, py, pz, phi,
            cb_for=lambda k: (lambda *_: self._select(*k)))
        if g_specs:
            self.gold_orb_box.show()
            self.gold_orb_box.fill(g_specs, isz)
        else:
            self.gold_orb_box.hide()

    def _last_death_spec(self, xyz, pz, phi, isz) -> "RowSpec | None":
        """The last death as its own row (no header), when
        `entity_last_death` is on.

        `_death_xyz` is the corpse `_track_last_death` followed (same marker
        and zone as the minimap's skull), so this row and that skull always
        name the same place. It never joins WAYPOINT: it fills `death_box`,
        its own group, so the switch off or a right click on the row leaves
        WAYPOINT exactly as it is. A left click tracks the corpse on the
        compass needle like any other fixed waypoint (right click dismisses).
        """
        if not self.s.entity_last_death:
            return None
        spot = self._death_xyz
        if spot is None:
            return None
        # no check here: `_track_last_death` clears `_death_xyz` on the tick
        # after a right click on EITHER surface, so this row follows the
        # shared marker without a second model read on every render
        d = math.hypot(spot[0] - xyz[0], spot[1] - xyz[1])
        key = ("death", "last")
        sel = self._sel == key
        # Only this row can be the tracked death, so the tracker's own kind is
        # the whole test: no key to compare, and a bare render host (a test)
        # reads as untracked without a tracker.
        tracked = self.s.track_kind == "death"
        dz = level_dz(spot[2], pz)
        return RowSpec(
            None, None, theme.DANGER, "Last death", theme.DANGER,
            value=dist_text(d,
                            side_bearing(phi, xyz[0], xyz[1],
                                         spot[0], spot[1])),
            level_dz=dz,
            bold=sel or tracked, highlight=sel or tracked, outlined=True,
            outline_border=2,
            cb=(lambda k=key: self._select(*k)),
            # Right click dismisses the row (the corpse no longer matters),
            # and so does walking within the arrive radius of it (the tick in
            # `_track_last_death` calls the same dismissal); a NEW death
            # brings it back.
            right_cb=self._dismiss_last_death,
            # the GAME's marker, not the bundled flat-red skull cell: white
            # skull with red eyes, the same art the minimap's death marker
            # stands for
            icon_pixmap=icons.last_death_marker(isz),
            key=key)
