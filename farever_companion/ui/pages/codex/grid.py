"""Codex grid pipeline: rebuild, filter, sort, render, and chrome helpers."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from ... import components as C
from ... import theme
from ....data import codex
from ....data import units as udata
from .card import CodexUnitCard
from .lazy_rows import CodexCardInfo, make_codex_card


class CodexGridMixin:
    def _refresh_codex_grid(self, reset_scroll: bool = False) -> None:
        """Re-build the grid based on active tab, search query, and status filter."""
        # the Codex page may have been evicted while the search debounce fired
        if not hasattr(self, "_codex_grid") or not isValid(self._codex_grid):
            return

        scroll_val = self._codex_scroll.verticalScrollBar().value() if (hasattr(self, "_codex_scroll") and self._codex_scroll) else 0
        old_height = self._codex_scroll.widget().height() if (hasattr(self, "_codex_scroll") and self._codex_scroll and self._codex_scroll.widget()) else 0
        if old_height > 0 and not reset_scroll:
            self._codex_scroll.widget().setMinimumHeight(old_height)

        current_rid, tab_label = self._codex_current_region()
        # Nearby only filters real world entities, so on the Collection tab it
        # only applies to the Pets sub-view. Sync the status key BEFORE the
        # filter state is read so a stale Nearby selection can never silently
        # empty the grid on Mounts/Gliders.
        self._sync_nearby_status_key(current_rid, tab_label)
        query, status_filter = self._codex_filter_state()
        is_global = self._codex_is_global(query, status_filter, tab_label)

        watch = getattr(self, "_codex_watch_viewport", None)
        if callable(watch):
            watch()
        # Performance: disable updates during bulk grid rebuild
        self._codex_grid.parentWidget().setUpdatesEnabled(False)
        try:
            self._clear_codex_grid()
            self._update_codex_chrome(current_rid, tab_label, query, status_filter, is_global)
            regions_to_show = self._codex_regions_to_show(current_rid, tab_label, is_global)

            profile = self.model.player_profile() if hasattr(self, "model") and self.model else None
            hidden_units = set(self.s.get_entity_hidden_units(profile))
            hidden_comps = set(self.s.get_companion_hidden_units(profile)) if hasattr(self.s, "get_companion_hidden_units") else set()
            self._update_last_hidden_widget()

            # the cached zone blocks belong to ONE filter state; a move in
            # the search, status, hidden sets or card style drops them
            block_key = self._codex_block_state_key(
                query, status_filter, hidden_units, hidden_comps)
            if getattr(self, "_codex_block_state", None) != block_key:
                self._codex_drop_blocks()
                self._codex_block_state = block_key

            nearby_info = self._codex_nearby_info() if status_filter == "NEARBY" else {}
            dungeon_tab = current_rid == "Bosses"
            collection_tab = current_rid == "Pets" or tab_label == "Collection"
            # A query on the Collection tab searches the whole collection
            # instead of the lit sub-view (see the regions block below).
            collection_search = collection_tab and bool(query) and not is_global
            others_tab = current_rid == "Z0" or tab_label in ("Others", "Other")

            grid_row = 0
            total_shown = 0
            if getattr(self, "_npc_list_mode", False) and others_tab:
                # 'NPC' view on the Other tab: the placed-NPC list replaces
                # the cards (the NPCs have no codex cards at all).
                grid_row, total_shown = self._render_npc_list(grid_row)
            elif getattr(self, "_rep_list_mode", False) and others_tab:
                # 'Reputation' view on the Other tab: the reputation ladders replace
                # the cards (ranks are not items either).
                grid_row, total_shown = self._render_rep_list(grid_row)
            elif getattr(self, "_chest_orb_kind", None) and (dungeon_tab or collection_tab):
                # 'Chests' / 'Orbs' view active: remaining uncollected items
                grid_row, total_shown = self._render_chest_orb_list(grid_row)
            elif getattr(self, "_soulstones_mode", False) and dungeon_tab:
                grid_row, total_shown = self._render_soulstone_list(grid_row)
            elif getattr(self, "_dungeon_list_mode", False) and dungeon_tab:
                # 'Dungeon List' view active: render the list instead of cards
                grid_row, total_shown = self._render_dungeon_list(grid_row)
            else:
                if collection_tab and not is_global:
                    # Collection sub-view: pets, mounts, gliders, or all three.
                    # A search looks through all three: filtering the hits by the
                    # lit sub-view made a glider search on Pets come back empty.
                    regions_to_show = self._codex_collection_regions(
                        all_sub=collection_search)
                for rid, rname in regions_to_show.items():
                    items = codex.units_by_region(rid, ingame_order=True)
                    matches = self._codex_item_matches(rid, items, query, status_filter,
                                                       nearby_info, hidden_units, hidden_comps,
                                                       dungeon_tab, collection_tab,
                                                       collection_search)
                    if not matches:
                        continue
                    self._sort_codex_matches(matches, rid, status_filter, query, collection_tab)
                    cacheable = self._codex_block_cacheable(
                        rid, is_global, regions_to_show, status_filter,
                        collection_tab)
                    if cacheable:
                        hit = (getattr(self, "_codex_block_cache", {}) or {}).get(rid)
                        if hit is not None and hit[0] == block_key:
                            # the tab was built under this exact filter state:
                            # reparent its block instead of re-cutting cards
                            block, rows, count = hit[1], hit[2], hit[3]
                            self._mount_codex_block(block, grid_row)
                            self._codex_cards.extend(
                                getattr(block, "_codex_cards", ()))
                            self._codex_card_specs.extend(
                                getattr(block, "_codex_card_infos", ()))
                            grid_row += rows
                            total_shown += count
                            continue
                        # build the region into a block of its own, so the
                        # next visit to this tab is the cheap path above
                        block = QtWidgets.QWidget()
                        block._codex_block = True
                        bgrid = QtWidgets.QGridLayout(block)
                        bgrid.setHorizontalSpacing(4)
                        bgrid.setVerticalSpacing(4)
                        bgrid.setContentsMargins(0, 0, 0, 0)
                        bgrid.setAlignment(QtCore.Qt.AlignTop)
                        first_card = len(self._codex_cards)
                        first_info = len(self._codex_card_specs)
                        rows = self._render_codex_region(
                            rid, rname, matches, 0, is_global,
                            status_filter, current_rid, collection_tab,
                            collection_search, target=bgrid, owner=block)
                        block._codex_cards = self._codex_cards[first_card:]
                        block._codex_card_infos = \
                            self._codex_card_specs[first_info:]
                        self._mount_codex_block(block, grid_row)
                        self._codex_block_cache[rid] = (block_key, block,
                                                        rows, len(matches))
                        grid_row += rows
                        total_shown += len(matches)
                        continue
                    grid_row = self._render_codex_region(rid, rname, matches, grid_row,
                                                         is_global, status_filter, current_rid,
                                                         collection_tab, collection_search)
                    total_shown += len(matches)

            # No trailing stretch row: it used to hold "push the cards up",
            # but an empty stretched row swallows every spare pixel, and when
            # the body grew after a rebuild (clearing a search -> 291 cards)
            # that row took the whole height while every card row stayed 0px
            # tall — the grid then painted one overlapping row of cards and
            # nothing else. Top alignment already keeps short views at the top
            # (the layout is created with Qt.AlignTop).
            self._update_codex_count(total_shown, is_global, current_rid, tab_label)
            self._update_plot_pins_button(current_rid, tab_label)
            self._update_bulk_buttons_state()
        finally:
            self._codex_grid.parentWidget().setUpdatesEnabled(True)
            if hasattr(self, "_codex_scroll") and self._codex_scroll:
                body = self._codex_scroll.widget()
                if body:
                    # The rebuild itself is synchronous, the relayout is not:
                    # the body kept the previous view's height, so the fresh
                    # cards were measured against a too-short box (their rows
                    # collapsed to 0px and they all landed on y=0). Asking for
                    # the new size explicitly, then pinning the body to the
                    # content height, makes the grid lay out for real.
                    body.setMinimumHeight(0)
                    self._codex_grid.invalidate()
                    self._codex_grid.activate()
                    body.setMinimumHeight(self._codex_grid.sizeHint().height())
                    body.updateGeometry()
                    update_rows = getattr(self, "_codex_update_visible_rows", None)
                    if callable(update_rows):
                        update_rows()   # build the rows that sit in the viewport
                sb = self._codex_scroll.verticalScrollBar()
                if reset_scroll:
                    sb.setValue(0)
                else:
                    sb.setValue(scroll_val)
                    QtCore.QTimer.singleShot(0, lambda val=scroll_val: sb.setValue(val))
                # This view's header strip just changed height (a zone row, a
                # family row, or nothing) — remeasure the map pane's top once
                # the header has actually been laid out again.
                if hasattr(self, "_sync_codex_map_top"):
                    QtCore.QTimer.singleShot(0, self._sync_codex_map_top)

    def _codex_filter_state(self) -> tuple[str, str]:
        """(lowercased search query, status filter label) from the current controls."""
        query = self._codex_search.text().strip().lower() if hasattr(self, "_codex_search") else ""
        status_filter = "ALL"
        if hasattr(self, "_status_btns"):
            checked = self._status_btns.checkedButton()
            if checked:
                # The Collection tab styles the status labels with counts
                # ('Visible (51)'), so the filter key lives in a property.
                key = checked.property("statusKey")
                status_filter = (key if key else checked.text()).upper()
        return query, status_filter

    def _codex_is_global(self, query: str, status_filter: str, tab_label: str) -> bool:
        """True when the grid spans all regions (search or Nearby filter);
        collection-style tabs always stay local."""
        is_global = bool(query) or status_filter == "NEARBY"
        if tab_label.lower() in ("pets", "collection", "mounts", "gliders", "dungeons", "others", "other"):
            is_global = False
        return is_global

    # ── the per-region block cache ───────────────────────────────────
    # A zone tab renders ONE region of cards, and re-cutting those cards
    # is what made a region switch cost 50-85 ms (measured: 65-95 cards,
    # offscreen, real settings). The finished block of a tab is kept, so
    # coming back to it is a reparent; any filter that changes what the
    # block CONTAINS (search, status, hidden sets, compact, badges) is in
    # the state key, and a changed key drops every block.

    def _codex_block_state_key(self, query: str, status_filter: str,
                               hidden_units, hidden_comps) -> tuple:
        """Everything a cached block depends on EXCEPT its region."""
        return (query, status_filter, frozenset(hidden_units),
                frozenset(hidden_comps),
                bool(getattr(self.s, "codex_compact", False)),
                bool(getattr(self.s, "codex_pets_compact", True)),
                tuple(sorted(getattr(self, "_source_filters", ()) or ())),
                bool(getattr(self, "_spark_only", False)),
                bool(getattr(self, "_dungeon_only", False)))

    def _codex_block_cacheable(self, rid: str, is_global: bool,
                               regions_to_show: dict,
                               status_filter: str,
                               collection_tab: bool) -> bool:
        """True when this refresh renders exactly one zone's cards.

        Global views stack every region, the Dungeons / Collection / Other
        tabs render their own lists, and NEARBY carries live distances
        that a stored block would freeze — none of those are cached."""
        return (not is_global and not collection_tab
                and status_filter != "NEARBY"
                and len(regions_to_show) == 1
                and rid.startswith("Z") and rid != "Z0"
                and rid[1:].isdigit())

    def _codex_block_hold(self) -> QtWidgets.QWidget:
        """The hidden owner a cached block waits in while another tab
        is on screen (so clearing the grid never deletes it)."""
        hold = getattr(self, "_codex_block_store", None)
        if hold is None or not isValid(hold):
            hold = QtWidgets.QWidget()
            hold.hide()
            self._codex_block_store = hold
        return hold

    def _codex_drop_blocks(self) -> None:
        """Forget every cached block (the state key moved)."""
        for _key, block, _rows, _count in (
                getattr(self, "_codex_block_cache", {}) or {}).values():
            block.setParent(None)
            block.deleteLater()
        self._codex_block_cache = {}

    def _mount_codex_block(self, block, row: int) -> None:
        """Put a cached or just-built block into the grid at `row`: full
        width, shown, and all four card columns stretchable."""
        self._codex_grid.addWidget(block, row, 0, 1, 4)
        block.show()
        for c in range(4):
            self._codex_grid.setColumnStretch(c, 1)
        adopt = getattr(self, "_codex_adopt_block_rows", None)
        if callable(adopt):
            adopt(block)

    def _clear_codex_grid(self) -> None:
        """Drop every widget from the grid and reset row stretches."""
        while self._codex_grid.count():
            item = self._codex_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                # Hide before deleteLater: removed widgets stay painted at
                # their old spot until the deferred delete runs, so an
                # unfiltered key click would briefly flash the stale cards
                # under/around the rebuilt grid.
                w.setVisible(False)
                if getattr(w, "_codex_block", False):
                    # a cached zone block: park it instead of deleting it
                    w.setParent(self._codex_block_hold())
                else:
                    w.deleteLater()
        self._codex_cards.clear()
        self._codex_pending_rows = []
        self._codex_card_specs = []
        for r in range(self._codex_grid.rowCount()):
            self._codex_grid.setRowStretch(r, 0)
        for c in range(self._codex_grid.columnCount()):
            self._codex_grid.setColumnStretch(c, 0)

    def _codex_regions_to_show(self, current_rid: str, tab_label: str, is_global: bool) -> dict[str, str]:
        """{region_id: label} rendered by this refresh (all regions when global)."""
        all_regions = codex.region_names()
        if is_global:
            regions_to_show = {current_rid: all_regions[current_rid]}
            for rid, name in all_regions.items():
                if rid != current_rid:
                    regions_to_show[rid] = name
        else:
            regions_to_show = {current_rid: tab_label}
        return regions_to_show

    def _update_codex_chrome(self, current_rid: str, tab_label: str, query: str,
                             status_filter: str, is_global: bool) -> None:
        """Sync compact button, search placeholder, sub-tabs, legends, and bulk
        buttons to the current tab/filter state."""
        if hasattr(self, "_update_codex_profile_label"):
            self._update_codex_profile_label()

        # Compact button reflects the correct per-tab setting
        compact_mobs = self.s.codex_compact if hasattr(self.s, "codex_compact") else False
        compact_pets = self.s.codex_pets_compact if hasattr(self.s, "codex_pets_compact") else True
        is_compact = compact_pets if self._codex_is_collection_view(current_rid, tab_label) else compact_mobs
        if hasattr(self, "_btn_compact"):
            self._btn_compact.blockSignals(True)
            self._btn_compact.setChecked(is_compact)
            self._btn_compact.blockSignals(False)

        if hasattr(self, "_codex_search"):
            if tab_label == "Collection":
                self._codex_search.setPlaceholderText("Search collection…")
            elif tab_label == "Dungeons":
                self._codex_search.setPlaceholderText("Search dungeons…")
            else:
                self._codex_search.setPlaceholderText("Search Codex…")

        # Others sub-tabs (All/Shop/Unreleased/Misc/NPC). Defaults to All on
        # entry (the button is built checked); leaving the tab drops the NPC
        # list view so it can't come back up behind another tab's cards.
        is_others_tab = current_rid == "Z0" or tab_label in ("Others", "Other")
        if hasattr(self, "_others_sub_bar"):
            self._others_sub_bar.setVisible(is_others_tab)
            if not is_others_tab:
                self._leave_npc_view()

        # Dungeons-tab view switcher: the list is the default view; 'Dungeon
        # Mobs' switches to the old card grid, 'Soulstones' to the summon-spot
        # list. Hidden on every other tab, and reset to the list default when
        # the tab is left.
        is_dungeon_tab = current_rid == "Bosses" or tab_label == "Dungeons"
        if hasattr(self, "_btn_dungeon_list"):
            view_btns = (self._btn_dungeon_list, self._btn_dungeon_mobs,
                         self._btn_dungeon_soulstones)
            for b in view_btns:
                b.blockSignals(True)
                b.setVisible(is_dungeon_tab)
            if not is_dungeon_tab:
                self._dungeon_list_mode = True  # default on next visit
                self._soulstones_mode = False
                self._btn_dungeon_list.setChecked(True)
                self._btn_dungeon_mobs.setChecked(False)
                self._btn_dungeon_soulstones.setChecked(False)
            else:
                self._btn_dungeon_list.setChecked(self._dungeon_list_mode)
                self._btn_dungeon_mobs.setChecked(
                    not self._dungeon_list_mode and not self._soulstones_mode)
                self._btn_dungeon_soulstones.setChecked(self._soulstones_mode)
            for b in view_btns:
                b.blockSignals(False)

        # Collection sub-tabs: All/Pets/Mounts/Gliders/Chests/Orbs. The checked
        # button mirrors the active sub-view; leaving the tab resets to All
        # (and drops the chest/orb mode) so nothing leaks across tabs.
        is_collection_tab = current_rid == "Pets" or tab_label == "Collection"
        if hasattr(self, "_collection_sub_bar"):
            self._collection_sub_bar.setVisible(is_collection_tab)
            if is_collection_tab:
                target = self._codex_collection_sub_tag()
                for lbl, btn in self._collection_sub_btns.items():
                    btn.blockSignals(True)
                    btn.setChecked(lbl.lower() == target)
                    btn.blockSignals(False)
            else:
                self._collection_sub = "all"
                self._chest_orb_kind = None

        # Collection species-group sub-menu (the second sub-bar per unit
        # type) — owned by the grouping mixin, synced on every refresh (the
        # status filter feeds the chip counts for Visible/Hidden). The shared
        # status chips pick up their visible/hidden totals on the same views.
        self._sync_codex_group_bar(current_rid, tab_label, status_filter)
        self._update_codex_status_chips(current_rid, tab_label)

        # 'Grid / Outline' compact toggle only matters for the card grid, so
        # hide it only while a click-to-track list view is active (Dungeon
        # List, Soulstones, Chests/Orbs remaining lists). _dungeon_list_mode
        # is a Dungeons-tab concept that defaults True, so it must be gated by
        # is_dungeon_tab — otherwise the Collection card views (Pets /
        # Mounts / Gliders) would hide the toggle too and the outline look
        # would be unreachable there.
        if hasattr(self, "_btn_compact"):
            list_view_active = ((is_dungeon_tab and (getattr(self, "_dungeon_list_mode", True)
                                                     or getattr(self, "_soulstones_mode", False)))
                                or getattr(self, "_chest_orb_kind", None) is not None
                                or self._codex_npc_view_active())
            self._btn_compact.setVisible(not list_view_active)

        # Legends only on open-world zone tabs; reset filters when leaving
        is_special = current_rid in ("Pets", "Mounts", "Gliders", "Bosses", "Z0") or tab_label in ("Pets", "Collection", "Mounts", "Gliders", "Dungeons", "Others", "Other")
        show_legends = not is_special
        if hasattr(self, "_dungeon_filter_btn"):
            self._dungeon_filter_btn.setVisible(show_legends)
        if hasattr(self, "_spark_filter_btn"):
            self._spark_filter_btn.setVisible(show_legends)
            if not show_legends:
                if self._spark_filter_btn.isChecked():
                    self._spark_filter_btn.setChecked(False)
                if self._dungeon_filter_btn.isChecked():
                    self._dungeon_filter_btn.setChecked(False)

        # Source-badge filter keys (Vendor / Achievement / Dungeon / Chest /
        # Shop / Mob Drop) on the collection-view tabs (Pets / Others) — the
        # zone tabs show the spark/dungeon filter toggles instead, so the two
        # legend sets are mutually exclusive. Keys that can't match anything on
        # the current tab are disabled in place (dimmed, unclickable). Reset the
        # source filters when leaving so they never leak into zone/dungeon views.
        # Source-badge keys on the card-grid views (Collection pets/mounts/
        # gliders + Others); the Chests/Orbs list views don't use the key
        # system — they get the dungeon zone block instead.
        # The NPC list has no cards to badge, so it hides the key set the same
        # way the Chests/Orbs lists do.
        show_source_keys = (current_rid in ("Pets", "Z0")
                            or tab_label in ("Pets", "Collection", "Others", "Other")) \
            and not (is_collection_tab and getattr(self, "_chest_orb_kind", None)) \
            and not self._codex_npc_view_active()
        if hasattr(self, "_source_legend_frame"):
            self._source_legend_frame.setVisible(show_source_keys)
            if show_source_keys:
                self._sync_source_key_visibility(current_rid, tab_label)
            else:
                self._source_filters = set()
                for btn in getattr(self, "_source_filter_btns", {}).values():
                    btn.blockSignals(True)
                    btn.setChecked(False)
                    btn.blockSignals(False)

        # Bulk buttons on every tab EXCEPT the Dungeons tab (where they don't
        # exist), and always in place so the status keys never shift: the
        # 'Enable All' / 'Disable All' text only shows in the All view —
        # elsewhere the buttons sit as empty, disabled cells so the controls
        # cell never reflows. Enabling is gated in _update_bulk_buttons_state.
        show_bulk = not is_dungeon_tab
        in_all_view = status_filter == "ALL" and not is_global
        if hasattr(self, "_btn_codex_enable"):
            if show_bulk:
                self._btn_codex_enable.setVisible(True)
                self._btn_codex_disable.setVisible(True)
                self._btn_codex_enable.setText("Enable All" if in_all_view else "")
                self._btn_codex_disable.setText("Disable All" if in_all_view else "")
            else:
                self._btn_codex_enable.setVisible(False)
                self._btn_codex_disable.setVisible(False)
                self._btn_codex_enable.setText("")
                self._btn_codex_disable.setText("")
            if not in_all_view:
                self._btn_codex_confirm.setVisible(False)
                self._btn_codex_cancel.setVisible(False)
            elif self._btn_codex_confirm.isVisible():
                self._btn_codex_enable.setVisible(False)
                self._btn_codex_disable.setVisible(False)

        # Dungeons tab: the status block (All/Nearby/Visible/Hidden) becomes
        # zone filters (All/Z1/Z2/Z3) to slice the dungeon list by region
        # (rifts by their fixed spawn point). The zone filter resets when the
        # tab is left, and the status buttons come back.
        if hasattr(self, "_zone_btns"):
            # The All/Z1/Z2/Z3 block replaces the status buttons on the
            # Dungeons tab and on the Collection Chests/Orbs views.
            zone_block_active = is_dungeon_tab or (is_collection_tab and getattr(self, "_chest_orb_kind", None))
            if zone_block_active:
                for b in self._zone_widgets.values():
                    b.setVisible(True)
                for b in self._status_btns.buttons():
                    b.setVisible(False)
                checked = self._zone_btns.checkedButton()
                self._dungeon_zone = next((t for t, b in self._zone_widgets.items() if b is checked), "All")
            else:
                for b in self._zone_widgets.values():
                    b.setVisible(False)
                if getattr(self, "_dungeon_zone", "All") != "All":
                    self._dungeon_zone = "All"
                    all_btn = self._zone_widgets.get("All")
                    if all_btn:
                        self._zone_btns.blockSignals(True)
                        all_btn.setChecked(True)
                        self._zone_btns.blockSignals(False)
                # Zone-filter pins only live while the Dungeons tab is active.
                if getattr(self, "_zone_pins_active", False):
                    self._clear_zone_dungeon_pins()
                for b in self._status_btns.buttons():
                    b.setVisible(True)

    def _sync_nearby_status_key(self, current_rid: str, tab_label: str) -> None:
        """Fade the Nearby status key out where it can't match anything
        (Nearby filters by real world entities, so it only makes sense for
        the Pets sub-view and the zone tabs); it's cleared if left checked
        so the filter never silently empties the grid."""
        if not hasattr(self, "_status_widgets") or "Nearby" not in self._status_widgets:
            return
        is_collection_tab = current_rid == "Pets" or tab_label == "Collection"
        nearby_ok = not (is_collection_tab and self._codex_collection_sub_tag() != "pets")
        btn = self._status_widgets["Nearby"]
        btn.setEnabled(nearby_ok)
        eff = btn.graphicsEffect()
        if nearby_ok:
            if eff is not None:
                btn.setGraphicsEffect(None)
        else:
            if not isinstance(eff, QtWidgets.QGraphicsOpacityEffect):
                eff = QtWidgets.QGraphicsOpacityEffect(btn)
                eff.setOpacity(0.45)
                btn.setGraphicsEffect(eff)
            if btn.isChecked():
                all_btn = self._status_widgets.get("All")
                if all_btn:
                    all_btn.setChecked(True)  # exclusive group unchecks Nearby

    def _codex_nearby_info(self) -> dict[str, float]:
        """uid -> nearest distance for enemies/companions within 300m."""
        nearby_info = {}
        if hasattr(self, "model") and self.model:
            xyz = self.model.player_xyz()
            if xyz:
                for e, d in self.model.nearest_enemies(xyz, 500, max_dist=300.0):
                    if e.unit_id:
                        nearby_info[e.unit_id] = min(nearby_info.get(e.unit_id, 999.0), d)
                for e, d in self.model.nearest_companions(xyz, 100, max_dist=300.0):
                    if e.unit_id:
                        nearby_info[e.unit_id] = min(nearby_info.get(e.unit_id, 999.0), d)
        return nearby_info

    def _codex_item_matches(self, rid: str, items: list[dict], query: str, status_filter: str,
                            nearby_info: dict, hidden_units: set, hidden_comps: set,
                            dungeon_tab: bool, collection_tab: bool = False,
                            collection_search: bool = False) -> list[tuple]:
        """Filter one region's items; returns (uid, item, is_active, is_pet, dist) tuples."""
        cur_rid, _tab_label = self._codex_current_region()
        matches = []
        for item in items:
            uid = item["id"]
            uname = item["name"]

            # Mounts/gliders carry type "Mount"/"Glider" (no is_critter) but hide
            # through the collection/companion namespace.
            itype_l = (item.get("type") or "").lower()
            is_pet = rid in ("Pets", "Mounts", "Gliders") or item.get("is_critter", False) \
                or itype_l in ("mount", "glider", "mounts", "gliders", "companion", "pet") \
                or uid.startswith(("Mount_", "Glider_"))
            is_active = uid not in (hidden_comps if is_pet else hidden_units)

            if status_filter == "VISIBLE" and not is_active:
                continue
            if status_filter == "HIDDEN" and is_active:
                continue
            if status_filter == "NEARBY" and uid not in nearby_info:
                continue
            if query and query not in uname.lower() and query not in uid.lower():
                continue
            # The "Spark Dust" filter asks the DUST question through the one
            # shared predicate rather than the payload key, so the filter and the
            # card badge cannot be built from two different rules.
            if getattr(self, "_spark_only", False) and not udata.drops_spark(uid):
                continue
            # Dungeon tab mobs are already dungeon mobs, so never filter them
            if getattr(self, "_dungeon_only", False) and not item.get("is_dungeon") and not dungeon_tab:
                continue
            # Dungeon-tab zone filter (All / Z1 / Z2 / Z3 keys): keep only mobs
            # whose dungeon entrance (or rift spawn point) sits in the zone.
            zone = getattr(self, "_dungeon_zone", "All") or "All"
            if dungeon_tab and zone != "All" and codex.dungeon_zone_tag(uid) != zone:
                continue
            # Source-badge filter (Pets / Others legend keys): when any of the
            # Vendor / Achievement / Dungeon / Chest keys are checked, an item
            # must match at least one. Sources are treated as mutually
            # exclusive (the card badges also show only one, priority-chained),
            # so OR-over-the-checked-keys is the right semantics — shared
            # predicate with the badges via codex.item_sources().
            src_filters = getattr(self, "_source_filters", set())
            if src_filters and codex.source_badge(item) not in src_filters:
                continue
            # Collection species-group filter (the secondary Pets/Mounts/
            # Gliders sub-menu): when a family key is active, keep only that
            # family's cards.
            # (a search overrides it — it looks through every family)
            group_filter = getattr(self, "_codex_group_filter", "All")
            if collection_tab and not collection_search and group_filter != "All" \
                    and self._codex_sub_group(item, rid, rid == "Z0") != group_filter:
                continue

            # Sub-view filters on the Collection / Others tabs: Z0 items split
            # by type on Collection (Mounts/Gliders, unreleased excluded) and
            # by status on Others (All/Shop/Unreleased/TODO). The global
            # search view uses the Others 'All' predicate for the Z0 rows so
            # released mounts/gliders never render under the Other header
            # there either.
            if rid in ("Z0", "Mounts", "Gliders"):
                if collection_tab:
                    sub_tag = ("all" if collection_search
                               else self._codex_collection_sub_tag())
                    if not self._codex_collection_ok(item, sub_tag):
                        continue
                elif rid == "Z0" and hasattr(self, "_others_btn_group"):
                    sub_tag = self._codex_others_sub_tag() if cur_rid == "Z0" else "all"
                    if not self._codex_others_sub_ok(item, sub_tag):
                        continue

            matches.append((uid, item, is_active, is_pet, nearby_info.get(uid, 0)))
        return matches

    def _sort_codex_matches(self, matches: list, rid: str, status_filter: str, query: str,
                            collection_tab: bool = False) -> None:
        """Sort a region's matches in place (in-game order preserved by default)."""
        if status_filter == "NEARBY":
            matches.sort(key=lambda x: x[4])
        elif rid == "Bosses":
            # Rift status, then level, then dungeon name, then boss-first, then name
            matches.sort(key=lambda x: (
                x[1].get("is_rift", False),
                x[1].get("level", 99),
                x[1].get("type") or "",
                not x[1].get("is_boss", False),
                x[1]["name"].lower()
            ))
        elif rid in ("Pets", "Z0", "Mounts", "Gliders"):
            # Pets group by species, Collection mounts/gliders by their
            # `group` family, and Z0 Others rows by type bucket — the shared
            # `_codex_sub_group` key keeps each family's cards contiguous so
            # the sub-headers render one per group.
            matches.sort(key=lambda x: (
                self._codex_sub_group(x[1], rid, collection_tab and rid in ("Z0", "Mounts", "Gliders")),
                not x[1].get("is_boss", False),
                x[1]["name"].lower()
            ))
        elif query or status_filter != "ALL":
            matches.sort(key=lambda x: x[1]["name"].lower())

    def _render_codex_region(self, rid: str, rname: str, matches: list, grid_row: int,
                             is_global: bool, status_filter: str, current_rid: str,
                             collection_tab: bool = False,
                             collection_all: bool = False,
                             target: QtWidgets.QGridLayout | None = None,
                             owner=None) -> int:
        """Render one region's cards into the grid; returns the next grid row.

        `target` renders into a block of its own instead of the page grid
        (the per-region cache), so a zone's cards can be built once and
        kept."""
        cols = 4
        grid = target if target is not None else self._codex_grid
        compact_mobs = self.s.codex_compact if hasattr(self.s, "codex_compact") else False
        compact_pets = self.s.codex_pets_compact if hasattr(self.s, "codex_pets_compact") else True
        is_collection_view = self._codex_is_collection_view(current_rid, rname)

        # The four card columns SHARE the panel width: every column takes the
        # same stretch, so a card widens with the pane (grid view and the
        # compact outline view alike) and the row keeps its 4-per-row order
        # instead of leaving a dead gap between the last column and the map.
        # `_clear_codex_grid` zeroes these on every rebuild, so a list view
        # never inherits them.
        for c in range(cols):
            grid.setColumnStretch(c, 1)

        # The Collection tab's All view renders three regions back to back, so
        # it keeps the section headers there too — otherwise the pets simply
        # run into the first mount family with nothing saying where you are.
        if is_global or (collection_tab and (
                collection_all or self._codex_collection_sub_tag() == "all")):
            header = C.SectionHeader(rname)
            grid.addWidget(header, grid_row, 0, 1, cols)
            grid_row += 1

        lazy = self.__dict__.get("_codex_scroll") is not None
        infos = self.__dict__.setdefault("_codex_card_specs", [])

        def add_row(cards, row):
            if lazy:
                self._codex_lazy_add_row(grid, row, cards, owner)
                return
            # no page scroll (test doubles): build the cards straight away
            for col, spec in enumerate(cards):
                card = make_codex_card(self, spec)
                grid.addWidget(card, row, col)
                card.show()
                self._codex_cards.append(card)

        curr_col = 0
        last_type = None
        row_cards = []
        for uid, item, is_active, is_pet, dist in matches:
            # Species/category sub-headers (Pets, Dungeons, Others) on the
            # 'ALL' view. The Collection tab's Mounts/Gliders views key by the
            # compiled `group` family (Aries / Boar / Wolf / …), just like
            # Pets keys by species — via the shared `_codex_sub_group` helper.
            group_key = self._codex_sub_group(item, rid, collection_tab and rid in ("Z0", "Mounts", "Gliders"))
            if rid in ("Pets", "Bosses", "Z0", "Mounts", "Gliders") and not is_global and status_filter == "ALL" and group_key != last_type:
                if curr_col > 0:
                    add_row(row_cards, grid_row)
                    row_cards = []
                    grid_row += 1
                    curr_col = 0
                last_type = group_key
                if rid in ("Pets", "Mounts", "Gliders") or (collection_tab and rid == "Z0"):
                    # Species families read as spaced words: 'FlyingFish' ->
                    # 'FLYING FISH' (Mounts/Gliders) and 'DemonDog' ->
                    # 'DEMON DOG' (Pets) — the same labels as the group
                    # sub-menu buttons.
                    header_text = self._codex_group_label(group_key)
                else:
                    header_text = self._codex_type_header(rid, last_type)
                if header_text and str(header_text).upper() != "OTHERS":
                    header_text = str(header_text).upper()
                    if rid == "Bosses":
                        is_rift = item.get("is_rift", False)
                        level = item.get("level")
                        if level and not is_rift:
                            header_text = f"<b>{header_text}</b> (LEVEL {level})"
                    sub_header = QtWidgets.QLabel(header_text)
                    sub_header.setStyleSheet(f"color: {theme.ACCENT}; margin-top: 10px; margin-bottom: 4px; font-size: 13px;")
                    grid.addWidget(sub_header, grid_row, 0, 1, cols)
                    grid_row += 1

            is_coll = is_pet or is_collection_view
            compact = compact_pets if is_coll else compact_mobs
            # one spec per card: (uid, item, active, compact, hide badge,
            # locked, is_pet, distance). A row in the viewport is built from
            # its specs at once; an off-screen row waits behind a placeholder
            # until it scrolls into view (see lazy_rows.py).
            row_cards.append((uid, item, is_active, bool(compact),
                              current_rid == "Bosses", rid == "Bosses",
                              is_pet, dist))
            infos.append(CodexCardInfo(uid, item, is_active, is_pet))
            curr_col += 1
            if curr_col >= cols:
                add_row(row_cards, grid_row)
                row_cards = []
                curr_col = 0
                grid_row += 1

        if row_cards:
            add_row(row_cards, grid_row)
            grid_row += 1
        return grid_row

    def _render_chest_orb_list(self, grid_row: int) -> tuple[int, int]:
        """Render the Chests & Orbs list (remaining chests + secret orbs from
        the profile's collected state) into the grid, replacing cards while
        the 'Chests & Orbs' toggle is active. Returns the next grid row and
        the number of items listed."""
        from .chest_orb_list import ChestOrbListView
        cols = 4
        view = ChestOrbListView(self)
        self._codex_chest_list = view   # jump-to-chest reveal targets a row
        self._codex_grid.addWidget(view, grid_row, 0, 1, cols)
        grid_row += 1
        for c in range(cols):
            self._codex_grid.setColumnStretch(c, 1)
        return grid_row, view.row_count

    def _render_dungeon_list(self, grid_row: int) -> tuple[int, int]:
        """Render the click-to-track dungeon list into the grid (replacing
        cards while the 'Dungeon List' toggle is active). Returns the next
        grid row and the number of dungeons listed."""
        from .dungeon_list import DungeonListView
        cols = 4
        view = DungeonListView(self)
        self._codex_dungeon_list = view  # jump-to-boss reveal targets a row
        self._codex_grid.addWidget(view, grid_row, 0, 1, cols)
        grid_row += 1
        # Let the outer columns share the panel width so the list fills it
        # (and the 2-column block centers itself) instead of hugging the left.
        for c in range(cols):
            self._codex_grid.setColumnStretch(c, 1)
        return grid_row, view.row_count

    def _render_rep_list(self, grid_row: int) -> tuple[int, int]:
        """Render the reputation ladders into the grid (replacing cards while
        the Other tab's 'Reputation' chip is active). Returns the next grid row and
        the number of rank rows listed."""
        from .rep_list import RepListView
        cols = 4
        view = RepListView(self)
        self._codex_rep_list = view
        self._codex_grid.addWidget(view, grid_row, 0, 1, cols)
        grid_row += 1
        for c in range(cols):
            self._codex_grid.setColumnStretch(c, 1)
        return grid_row, view.row_count

    def _render_npc_list(self, grid_row: int) -> tuple[int, int]:
        """Render the placed-NPC list into the grid (replacing cards while
        the Other tab's 'NPC' chip is active). Returns the next grid row and
        the number of NPC placements listed."""
        from .npc_list import NpcListView
        cols = 4
        view = NpcListView(self)
        self._codex_npc_list = view
        self._codex_grid.addWidget(view, grid_row, 0, 1, cols)
        grid_row += 1
        for c in range(cols):
            self._codex_grid.setColumnStretch(c, 1)
        return grid_row, view.row_count

    def _render_soulstone_list(self, grid_row: int) -> tuple[int, int]:
        """Render the click-to-track soulstone summon-spot list into the grid
        (replacing cards while the 'Soulstones' toggle is active). Returns the
        next grid row and the number of spots listed."""
        from .soulstones import SoulstoneListView
        cols = 4
        view = SoulstoneListView(self)
        self._codex_soulstone_list = view  # jump-to-soulstone reveal targets a row
        self._codex_grid.addWidget(view, grid_row, 0, 1, cols)
        grid_row += 1
        for c in range(cols):
            self._codex_grid.setColumnStretch(c, 1)
        return grid_row, view.row_count

    def _codex_others_sub_tag(self) -> str:
        """Current Others sub-view ('all' / 'shop' / 'unreleased' / 'misc' /
        'npc')."""
        if hasattr(self, "_others_btn_group"):
            checked = self._others_btn_group.checkedButton()
            return checked.text().lower() if checked else "all"
        return "all"

    def _codex_npc_view_active(self) -> bool:
        """True when the Other tab's placed-NPC list is the active view."""
        return bool(getattr(self, "_npc_list_mode", False))

    def _codex_others_sub_ok(self, item: dict, sub_tag: str) -> bool:
        """True when an Others-tab (Z0) item belongs in the given sub-view
        (All / Shop / Unreleased / Misc). Shop items are buyable now;
        'unreleased' content isn't in the game yet; 'misc' entries are
        compiler todo placeholders.

        'npc' owns no Z0 CARD at all — it swaps the grid to the placed-NPC
        list (`NpcListView`), whose rows come from the world index rather than
        from the codex, so no card belongs to it and this answers False.
        """
        if sub_tag == "npc":
            return False
        if sub_tag == "all":
            return codex.belongs_in_others(item)
        if sub_tag == "shop":
            return codex.is_shop_item(item)
        if sub_tag == "unreleased":
            # Shop and vendor items are obtainable NOW even though the raw
            # data may still flag them 'unreleased'.
            return (item.get("kind") or "").lower() == "unreleased" \
                and codex.is_unreleased(item)
        if sub_tag in ("misc", "todo"):
            k = (item.get("kind") or "").lower()
            uid = (item.get("id") or "").lower()
            uname = (item.get("name") or "").lower()
            return k == "todo" or "todo" in uid or "todo" in uname
        return True

    def _codex_collection_sub_tag(self) -> str:
        """Active Collection sub-view: 'chests'/'orbs' when a remaining list
        is showing, otherwise the checked sub-bar button ('all'/'pets'/
        'mounts'/'gliders')."""
        if getattr(self, "_chest_orb_kind", None):
            return self._chest_orb_kind
        if hasattr(self, "_collection_btn_group"):
            checked = self._collection_btn_group.checkedButton()
            if checked:
                return checked.text().lower()
        return getattr(self, "_collection_sub", "pets")

    def _codex_collection_ok(self, item: dict, sub_tag: str) -> bool:
        """True when an item belongs in the active Collection sub-view
        (Mounts / Gliders / All). Pets render from their own 'Pets' region."""
        uid = item["id"]
        itype = (item.get("type") or "").lower()
        is_m = "mount" in itype or uid.startswith("Mount_")
        is_g = "glider" in itype or uid.startswith("Glider_")
        if sub_tag == "mounts":
            return is_m
        if sub_tag == "gliders":
            return is_g
        return is_m or is_g  # 'all'

    def _codex_collection_regions(self, all_sub: bool = False) -> dict[str, str]:
        """{region_id: header label} rendered by the Collection tab's active
        sub-view: Pets / Mounts / Gliders regions, and all three for 'all' —
        the default view. `all_sub` forces the all view for a search, which
        looks through every sub-view."""
        sub = "all" if all_sub else self._codex_collection_sub_tag()
        if sub == "mounts":
            return {"Mounts": "Mounts"}
        if sub == "gliders":
            return {"Gliders": "Gliders"}
        if sub == "all":
            return {"Pets": "Pets", "Mounts": "Mounts", "Gliders": "Gliders"}
        return {"Pets": "Pets"}  # 'pets' (and the safe default)

    def _codex_type_header(self, rid: str, ttype: str | None) -> str:
        """Card-grid category sub-header label: species names for Pets, and
        normalized Mounts/Gliders/Misc buckets for the Others/Collection Z0
        views (the raw data types are singular 'Mount'/'Glider')."""
        t = (ttype or "").lower()
        if rid == "Z0":
            if "mount" in t:
                return "Mounts"
            if "glider" in t:
                return "Gliders"
            if t in ("misc", "other", "todo"):
                return "Misc"
        return ttype or ""

    def _sync_source_key_visibility(self, current_rid: str, tab_label: str) -> None:
        """Keep the source-badge legend keys locked to their full 2x3
        footprint: every key stays visible in the fixed 2-column grid, while
        a key that can't match anything in the current sub-view is pruned
        when checked and disabled outright (greyed, not clickable). Clicking
        the active key again clears the filter."""
        present: set[str] = set()
        if current_rid == "Pets":
            regions = self._codex_collection_regions()
        else:
            regions = self._codex_regions_to_show(current_rid, tab_label, is_global=False)
        for rid in regions:
            for item in codex.units_by_region(rid, ingame_order=True):
                if rid in ("Mounts", "Gliders") and current_rid == "Pets" and not self._codex_collection_ok(item, self._codex_collection_sub_tag()):
                    continue
                if rid == "Z0" and current_rid == "Pets" and not self._codex_collection_ok(item, self._codex_collection_sub_tag()):
                    continue
                if rid == "Z0" and current_rid == "Z0" and not self._codex_others_sub_ok(item, self._codex_others_sub_tag()):
                    continue
                badge = codex.source_badge(item)
                if badge:
                    present.add(badge)

        # Locked layout: the buttons keep the 2x3 slots they were built with
        # (no reflow between sub-views) — only the filter state prunes. A
        # checked key with nothing to match is unchecked so the grid never
        # silently empties, and keys that can't match anything are disabled
        # (dimmed, unclickable) instead of flashing on/off when clicked.
        for kind, btn in self._source_filter_btns.items():
            btn.setVisible(True)
            faded = kind not in present
            btn.setEnabled(not faded)
            # Fade keys that can't match the current view instead of just
            # dimming the label — same QGraphicsOpacityEffect approach as
            # OverlayCard.setEnabled (ui/cards.py), so the icon tile fades too.
            eff = btn.graphicsEffect()
            if faded:
                if not isinstance(eff, QtWidgets.QGraphicsOpacityEffect):
                    eff = QtWidgets.QGraphicsOpacityEffect(btn)
                    eff.setOpacity(0.45)
                    btn.setGraphicsEffect(eff)
            elif eff is not None:
                btn.setGraphicsEffect(None)
            if faded and btn.isChecked():
                btn.blockSignals(True)
                btn.setChecked(False)
                btn.blockSignals(False)
        if getattr(self, "_source_filters", set()):
            self._source_filters = {k for k in self._source_filters if k in present}

    def _leave_npc_view(self) -> None:
        """Drop the Other tab's placed-NPC / reputation lists and park its
        sub-bar back on All, so no card view (or another tab) comes up behind
        a stale list. A no-op unless one of the list chips is actually the
        active sub-view."""
        group = getattr(self, "_others_btn_group", None)
        checked = group.checkedButton() if group is not None else None
        checked_tag = checked.text().lower() if checked is not None else ""
        if not getattr(self, "_npc_list_mode", False) \
                and not getattr(self, "_rep_list_mode", False) \
                and checked_tag not in ("npc", "rep", "reputation"):
            return
        self._npc_list_mode = False
        self._rep_list_mode = False
        all_btn = getattr(self, "_others_sub_btns", {}).get("All")
        if all_btn is not None:
            all_btn.blockSignals(True)
            all_btn.setChecked(True)
            all_btn.blockSignals(False)

    def _on_others_sub_toggled(self, checked: bool) -> None:
        """An Other sub-view chip was clicked: 'NPC' swaps the grid to the
        placed-NPC list, 'Reputation' to the reputation ladders, and the card
        chips (All / Shop / Unreleased / Misc) swap either back."""
        if not hasattr(self, "_others_btn_group"):
            return
        btn = self._others_btn_group.checkedButton()
        tag = btn.text().lower() if btn is not None else "all"
        want = ("npcs" if tag == "npc"
                else "rep" if tag in ("rep", "reputation")
                else "mobs")
        cur = ("npcs" if getattr(self, "_npc_list_mode", False)
               else "rep" if getattr(self, "_rep_list_mode", False)
               else "mobs")
        if want == cur:
            return  # no view change: the group's own refresh is enough
        self._set_dungeon_view_mode(want)

    def _codex_chest_orb_kind(self) -> str | None:
        """Active remaining list kind ('chests'/'orbs'), or None when the card
        grid or dungeon list is showing."""
        return getattr(self, "_chest_orb_kind", None)

    def _codex_chest_orb_view_active(self) -> bool:
        """True when a remaining Chests or Orbs list is the active grid view."""
        return self._codex_chest_orb_kind() is not None

    def _on_dungeon_list_toggled(self, checked: bool) -> None:
        """Dungeon List view active — swap the grid to the track list."""
        self._set_dungeon_view_mode("list")

    def _on_dungeon_soulstones_toggled(self, checked: bool) -> None:
        """Soulstones view active — swap the grid to the summon-spot list."""
        self._set_dungeon_view_mode("soulstones")

    def _on_dungeon_mobs_toggled(self, checked: bool) -> None:
        """Dungeon Mobs view active — swap the grid back to the card grid."""
        self._set_dungeon_view_mode("mobs")

    def _on_chest_list_toggled(self, checked: bool) -> None:
        """Chests view active — swap the grid to the remaining-chests list."""
        self._set_dungeon_view_mode("chests")

    def _on_orb_list_toggled(self, checked: bool) -> None:
        """Orbs view active — swap the grid to the remaining-secret-orbs list."""
        self._set_dungeon_view_mode("orbs")

    def _on_quest_list_toggled(self, checked: bool) -> None:
        """Quests view active — swap the grid to the remaining-quests list."""
        self._set_dungeon_view_mode("quests")

    def _on_collection_sub_toggled(self, checked: bool) -> None:
        """Collection sub-view (All / Pets / Mounts / Gliders) selected — the
        card-grid modes. Chests/Orbs are handled by their own handlers. Reads
        the clicked button directly (not `_codex_collection_sub_tag`, which
        would still report the stale chest/orb mode)."""
        if not hasattr(self, "_collection_btn_group"):
            return
        checked_btn = self._collection_btn_group.checkedButton()
        if checked_btn is None:
            return
        tag = checked_btn.text().lower()
        if tag in ("chests", "orbs", "quests"):
            return
        old_sub = getattr(self, "_collection_sub", "pets")
        if old_sub != tag and hasattr(self, "_nav_history") and not getattr(self._nav_history, "_restoring", False):
            self._nav_history.record(f"codex:Collection:{old_sub.capitalize()}", f"codex:Collection:{tag.capitalize()}")
        self._collection_sub = tag
        self._chest_orb_kind = None
        self._dungeon_list_mode = False
        self._refresh_codex_grid(reset_scroll=True)

    def _set_dungeon_view_mode(self, mode: str, force: bool = False) -> None:
        """Switch between the card grid ('mobs'), the dungeon list ('list'),
        the soulstone list ('soulstones'), the chests/orbs/quests lists, and
        the Other tab's NPC ('npcs') and reputation ('rep') lists. Skip the
        refresh when the view didn't change, unless the grid is empty (the
        page was rebuilt after eviction) or `force` is set (an explicit
        navigation to this view must show fresh rows)."""
        cur = (getattr(self, "_chest_orb_kind", None)
               or ("npcs" if getattr(self, "_npc_list_mode", False)
                   else "rep" if getattr(self, "_rep_list_mode", False)
                   else "soulstones" if getattr(self, "_soulstones_mode", False)
                   else "list" if getattr(self, "_dungeon_list_mode", False)
                   else "mobs"))
        grid = getattr(self, "_codex_grid", None)
        grid_empty = grid is None or not isValid(grid) or grid.count() == 0
        if mode == cur and not force and not grid_empty:
            return
        if hasattr(self, "_nav_history") and not getattr(self._nav_history, "_restoring", False):
            tab_label = self._codex_tabs.currentText().strip() if hasattr(self, "_codex_tabs") else ""
            if tab_label == "Collection" and mode in ("chests", "orbs", "quests"):
                self._nav_history.record(f"codex:Collection:{cur.capitalize()}", f"codex:Collection:{mode.capitalize()}")
            elif tab_label == "Dungeons" and mode in ("list", "soulstones", "mobs"):
                self._nav_history.record(f"codex:Dungeons:{cur.capitalize()}", f"codex:Dungeons:{mode.capitalize()}")
            elif tab_label in ("Other", "Others") and mode in ("npcs", "rep", "mobs"):
                self._nav_history.record(f"codex:Other:{cur.capitalize()}", f"codex:Other:{mode.capitalize()}")
        self._dungeon_list_mode = mode == "list"
        self._soulstones_mode = mode == "soulstones"
        self._npc_list_mode = mode == "npcs"
        self._rep_list_mode = mode == "rep"
        self._chest_orb_kind = mode if mode in ("chests", "orbs", "quests") else None
        if mode in ("chests", "orbs", "quests"):
            self._collection_sub = mode
        self._refresh_codex_grid(reset_scroll=True)

    def _update_codex_count(self, total_shown: int, is_global: bool,
                            current_rid: str = "", tab_label: str = "") -> None:
        if hasattr(self, "_codex_count"):
            # Same label in both Dungeon views: the list keeps 'ZONE TOTAL'
            # instead of swapping to a separate 'DUNGEON LIST' count. The
            # Collection tab isn't a zone — its sub-views span the Pets region
            # and Z0 at once — so it reads 'TOTAL'. When the query spans every
            # region the count is the hit set, not a zone's own total.
            if is_global:
                lbl_text = f"SEARCH MATCHES: {total_shown}"
            elif current_rid == "Pets" or tab_label == "Collection":
                lbl_text = f"TOTAL: {total_shown}"
            else:
                lbl_text = f"ZONE TOTAL: {total_shown}"
            self._codex_count.setText(lbl_text)

