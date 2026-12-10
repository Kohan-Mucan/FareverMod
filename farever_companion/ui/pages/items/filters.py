"""Item page filters: the search + filter pipeline — refiltering,
per-mode filter-panel rebuilds, the removable chip row, and the quick
Weapons/Armor/Jewelry tabs. The list rows and detail pane live in the
other mixins.
"""
from __future__ import annotations

from . import support
from ....data import items as idata

_ID = support.ID_ROLE
_IS_TYPE_HEADER = support.TYPE_HEADER_ROLE
_CAT = support.CAT_ROLE
_TYPE = support.TYPE_ROLE


def dungeon_group(page) -> dict | None:
    """The active faction's dungeon group (or None off the Dungeons tab) —
    shared by the rarity counts and the Dungeons refresh."""
    dv = support.built_view(page, "_items_dungeon_view")
    groups = getattr(dv, "_groups", None) or {}
    return groups.get(getattr(dv, "_fac", ""))


class _ClassClear:
    """Adapter so the chip row's clear-click drops the active class (and
    the Only chip, which can't mean anything without one)."""

    def __init__(self, page):
        self._page = page

    def clear(self) -> None:
        p = self._page
        if p._items_class:
            p._items_toggle_class(p._items_class, False)


class _RatingClear:
    """Adapter so the chip row's clear-click drops the active rating."""

    def __init__(self, page):
        self._page = page

    def clear(self) -> None:
        p = self._page
        rating = getattr(p, "_items_rating", "")
        chips = getattr(p, "_items_rating_chips", {})
        if rating and rating in chips:
            chips[rating].setChecked(False)


def _uncheck_silent(chip) -> None:
    """Uncheck a filter chip WITHOUT firing its toggled handler.

    A programmatic sweep (picking one class or type, Clear all) would
    otherwise call the toggle handler - and the full refilter, table
    rebuild included - once per chip it unchecks. The caller runs one
    refilter after the sweep.
    """
    silent = getattr(chip, "set_checked_silent", None)
    if callable(silent):
        silent(False)
        return
    try:
        chip.blockSignals(True)
        chip.setChecked(False)
    finally:
        chip.blockSignals(False)


class ItemFiltersMixin:
    def _items_refilter(self, _=None):
        """The gear tab's visibility pass. On the Items tab this is a no-op
        (the pool list has its own pass — see _items_all_refilter)."""
        if getattr(self, "_items_mode", "gear") == "items":
            return
        if not hasattr(self, "_items_list"):
            return
        q = self._items_search.text().strip()
        cat = self._items_category or ""
        cls = getattr(self, "_items_class", "")
        types = getattr(self, "_items_type_filter", set())
        only = getattr(self, "_items_only", False)
        # the tab decides which tiers exist, so an unreachable pick is moved
        # BEFORE the rows are classified (see _items_snap_rarity_to_tab)
        self._items_snap_rarity_to_tab(cat)
        rarities = getattr(self, "_items_rarity_filter", ())
        rating = getattr(self, "_items_rating", "")
        shown = 0
        visible_types: dict[tuple[str, str], int] = {}
        for i in range(self._items_list.count()):
            li = self._items_list.item(i)
            if li.data(_IS_TYPE_HEADER):
                li.setHidden(True)          # headers follow their section
                continue   # (the UNRELEASED bar is re-shown in the pass below)
            ok = self._items_match(li.data(_ID), q, cat, cls, types, only,
                                   rarities, rating)
            if li.isHidden() == ok:
                li.setHidden(not ok)
            tags = idata.matched_stat_labels(li.data(_ID), q) if ok and q else ()
            if ok and q:
                # skill-name tags only when the query does NOT match the
                # item's own name/id/type: 'bonethrow' tags Cheese Moon,
                # while a generic 'axe' query would spam every axe
                it = idata.item(li.data(_ID)) or {}
                hay = (f"{it.get('name') or ''} {it.get('id') or ''} "
                       f"{it.get('type') or ''}").lower()
                if q.lower() not in hay:
                    tags += idata.matched_skill_labels(li.data(_ID), q)
            if ok and q or li.data(support.TAG_ROLE):
                li.setData(support.TAG_ROLE, tags)
            if ok:
                shown += 1
                c = li.data(_CAT)
                t = li.data(_TYPE) or ""
                visible_types[(c, t)] = visible_types.get((c, t), 0) + 1
        # type-section headers stay hidden — the list is a flat tile grid
        # (no per-type bars); they remain in the model only as grouping
        # rows the flow skips. The UNRELEASED bar is the one exception: it is
        # the only section whose meaning the reader cannot infer from the
        # tiles, so it shows whenever its own section still has a visible
        # tile (and hides with everything else when a filter empties it).
        show_slots = cat == "Armor"
        for i in range(self._items_list.count()):
            li = self._items_list.item(i)
            if li.data(_IS_TYPE_HEADER):
                hdr_cat = li.data(_CAT)
                sec = li.data(_TYPE)
                n = visible_types.get((hdr_cat, sec), 0)
                if sec == support.UNRELEASED_TYPE:
                    # the bar keeps showing how many pieces are under it,
                    # counted the way every other section's number is: the
                    # rows the current class/Only/search gate lets through
                    keep = n > 0
                    if keep:
                        li.setText(f"{support.UNRELEASED_HEADER} · {n}")
                else:
                    # the Armor tab keeps its slot group breaks; the other
                    # tabs stay a flat grid
                    keep = show_slots and hdr_cat == "Armor" and n > 0
                    if keep:
                        li.setText(support.type_header_label(sec, n))
                li.setHidden(not keep)
        if hasattr(self, "_items_search_header"):
            if q:
                # a search looks up the whole scope, so the found count
                # reads against the normal chip-filtered count (the chips
                # without the query) — '12 FOUND · 345 FILTERED'
                filtered = sum(
                    1 for i in range(self._items_list.count())
                    if not self._items_list.item(i).data(_IS_TYPE_HEADER)
                    and self._items_match(
                        self._items_list.item(i).data(_ID), "",
                        cat, cls, types, only, rarities, rating))
                self._items_search_header.set_tag(
                    f"ITEMS {shown} FOUND · {filtered} FILTERED")
            else:
                self._items_search_header.set_tag(
                    f"ITEMS {shown} / "
                    f"{getattr(self, '_items_total', 0) or self._items_list.count()}")
                self._items_update_chips()
        support.sync_quick_tabs(self)
        # matched-skill highlight on the open weapon's skill rows (live, as
        # the query changes — same search feedback as the tile chips)
        self._items_update_skill_highlight()
        # a synchronous re-flow after the visibility pass: Qt's icon-mode
        # hit-test tree goes stale when rows are hidden (the first tile is
        # painted but indexAt misses it), and the deferred layout that
        # follows setHidden doesn't always heal it — this makes the tiles
        # clickable immediately after every filter change. While the
        # list is not on screen (a hidden table tab's pass, or the build)
        # the re-flow only schedules a second layout pass on show, so it
        # is skipped; the Show runs the flow for real, once.
        if self._items_list.isVisible():
            self._items_list.doItemsLayout()
            self._items_list.viewport().update()   # repaint the stat tag chips
        # A table tab's rows take the same gates as the tiles above, so its
        # body is rebuilt on every pass (the list itself stays built). Both
        # tables list every tier at once, so the count tag follows the TABLE.
        if support.is_table_tab(cat):
            tbl = support.active_table(self)
            if tbl is not None:
                tbl.refresh()
                if hasattr(self, "_items_search_header"):
                    self._items_search_header.set_tag(
                        f"ITEMS {tbl.row_count()}")

    @staticmethod
    def _items_text_match(item_id: str, it: dict, q: str) -> bool:
        """The free-text half of _items_match (name / id / type / stat /
        skill / class), shared by the gear refilter and the Items tab's
        pool refilter."""
        ql = q.lower()
        hay = (f"{it.get('name') or ''} {it.get('id') or ''} "
               f"{it.get('type') or ''}").lower()
        if ql in hay:
            return True
        return bool(idata.matches_stat(item_id, ql)
                    or idata.matches_skill(item_id, ql)
                    or idata.matches_class(item_id, ql))

    def _items_match(self, item_id: str, q: str, cat: str, cls: str,
                     types: set[str], only: bool = False,
                     rarities=(), rating: str = "", mode: str = "gear") -> bool:
        cat = support.filter_category(cat)
        it = idata.item(item_id) or {}
        if support.is_hidden_shop_item(it):
            return False          # shop stock the list never carries
        if not support.is_listable_item(it):
            return False   # codex-only types + token rows are never listed
        # the Items tab carries the complement: the non-gear pool plus the
        # gear-typed Crafting mats (cloth/leather) the gear tab drops. The
        # gear tabs keep the equipment gate.
        if mode == "items":
            if idata.is_gear(it) \
                    and idata.category(it.get("type")) != "Crafting":
                return False
        else:
            if not idata.is_gear(it):
                return False
            if idata.category(it.get("type")) == "Crafting":
                return False              # gear tab is equipment only
        # a search looks up ALL gear: the class/rating/category/type
        # chips are suspended for the query (not cleared), so clearing
        # the search restores the filters
        if not q:
            if rating:
                # Combat-rating filter: only gear that rolls the picked
                # rating (ArPen / Crit / MaPen / Fervor — from the aptitude
                # curves, gated by faction). Zone gear with no faction rolls
                # no rating, so it never matches a rating chip.
                if rating not in idata.gear_ratings(item_id):
                    return False
            # the Rarity buttons: exact multi-select (see
            # support.rarity_passes). Skipped on Weapons, which shows
            # every weapon at once.
            if cat != "Weapons" \
                    and not support.rarity_passes(item_id, rarities):
                return False
            if cat and cat != "@dungeon" \
                    and idata.category(it.get("type")) != cat:
                return False
            classes = it.get("classes") or []
            if not classes:
                # Universal gear (rings, necks, trinkets, some armor — no
                # class field) has NO restriction: it is never filtered out
                # by the class filter panel. Only the category tabs, type
                # chips and search can hide it, like everything else.
                pass
            else:
                if cls and cls not in classes:
                    return False      # not usable by the picked class
                if only and cls and len(classes) > 1:
                    return False      # Only: dual-class gear drops out
            if types and support.type_family(it.get("type")) not in types:
                return False          # family chip covers every variant
        if q:
            if not self._items_text_match(item_id, it, q):
                return False
        return True

    def _items_ensure_loadout(self) -> None:
        """Build the Loadout tab body the first time the tab is opened."""
        if getattr(self, "_items_loadout_built", False):
            return
        lay = getattr(self, "_items_loadout_lay", None)
        if lay is None:
            return
        if hasattr(self, "_page_loadout"):
            self._page_loadout(lay)
        self._items_loadout_built = True

    def _items_ensure_enchants(self) -> None:
        """Build the Enchants tab body the first time the tab is opened.
        The page assembly creates the container + layout up front; only the
        widget build is deferred, so opening the Items page never pays for
        a hidden page."""
        if getattr(self, "_items_enchants_built", False):
            return
        lay = getattr(self, "_items_enchants_lay", None)
        if lay is None:
            return
        self._page_enchants(lay)
        self._items_enchants_built = True

    def _items_ensure_merchants(self) -> None:
        """Build the Merchants body the first time the chip is picked.

        Same lazy contract as Enchants: the container is there from page
        assembly, only the widget build waits. Merchants is the one view whose
        body depends on a data file that a scan rewrites, so it rebuilds on
        every open rather than once - see `_items_show_merchants`.
        """
        if getattr(self, "_merchants_lay", None) is None:
            return
        self._items_show_merchants()
        self._merchants_built = True

    # --- Enchants stat chips ---------------------------------------------
    # the chips' per-tab counts and the active pick live with the rest of
    # the filtering, beside the page that renders them
    def _ench_selected_stat(self) -> str:
        """The active filter stat ("" = all)."""
        return self._ench_stat.currentData() or ""

    def _ench_stat_counts(self) -> dict[str, int]:
        """How many rows on the ACTIVE tab touch each stat — the chips show
        the count ('Strength · 10'); a stat with zero rows on the page is
        hidden rather than shown as '· 0'."""
        tab = self._ench_tabs.currentText()
        out: dict[str, int] = {}

        def _grants(it: dict, s: str) -> bool:
            return any(x["n"] == s for x in (idata.own_stats(it) or []))

        def _aug_grants(it: dict, s: str) -> bool:
            if _grants(it, s):
                return True
            c = self._ench_corrupt_by_item.get(it.get("id") or "")
            return c is not None and s in (c["stat"], c["penalty"])

        for s in self._ench_stat_names:
            if tab == "Scrolls":
                n = sum(1 for r in self._ench_scrolls if r["stat"] == s)
                n += sum(1 for c in self._ench_corrupt
                         if s in (c["stat"], c["penalty"]))
            elif tab == "Gems":
                n = sum(1 for g in self._ench_gems if s in g["stats"])
            elif tab == "Conversions":
                # one trade per pair, however many gifts sell it
                n = len({(c["source"], c["target"])
                         for c in self._ench_convs
                         if s in (c["source"], c["target"])})
            elif tab == "Elixirs":
                n = sum(1 for it in self._ench_elixirs
                        + self._ench_potions if _grants(it, s))
            elif tab == "Food":
                n = sum(1 for it in self._ench_foods if _grants(it, s))
            elif tab in ("Upgrades", "Soulwell"):
                n = 0               # materials grant no stats, and the
                                    # Soulwell tab is sheet rules; both
                                    # leave the chips untouched (see
                                    # _ench_refilter)
            else:                                   # Augments
                n = sum(1 for it in (self._ench_enchanter
                                     + self._ench_outfitter
                                     + self._ench_blacksmith)
                        if _aug_grants(it, s))
            out[s] = n
        return out

    def _items_set_mode(self, mode: str, record_history: bool = True) -> None:
        """Switch the Gear / Items / Loadout / Enchants / Farm tabs.

        Merchants is not one of them - it is a chip on the Items tab, and its
        body is built by `_items_sync_allcat_view` when that chip is picked.
        """
        # the tab we are LEAVING, tracked by the page rather than read off
        # the strip: the strip's currentChanged fires after the clicked
        # segment is already checked, so currentText() reports the tab we
        # are moving TO — every sub-tab hop then recorded nothing and mouse
        # BACK jumped clean out of the page instead of returning to the tab
        # you came from (Craft/Codex/Settings track their own active tab for
        # the same reason)
        old_tab = getattr(self, "_items_active_tab", "")
        if (record_history and old_tab and old_tab != mode
                and hasattr(self, "_nav_history")
                and not getattr(self._nav_history, "_restoring", False)):
            self._nav_history.record(f"gear:{old_tab}", f"gear:{mode}")
        self._items_active_tab = mode
        if mode == "Items":
            # the non-gear pool view swaps into the browse page in place of
            # the gear list — the search box, count header and detail card
            # stay shared, so the list itself is a visibility swap, not a
            # stack change. The stack still has to come back to page 0: the
            # swap happens INSIDE the browse page, so arriving here from
            # Loadout/Enchants/Farm (stack 1/2/3) and only
            # toggling the two lists left the tab looking dead — the row that
            # lit up was on a page the stack wasn't showing
            self._items_mode = "items"
            body = getattr(self, "_items_body", None)
            if body is not None:
                body.setCurrentIndex(0)
            self._items_rebuild_filters()
            self._items_show_all_view(True)
            return
        if self._items_mode == "items":
            # leaving Items: restore the gear mode BEFORE the swap so its
            # refilter pass runs over the gear list again, then let the
            # branch below (Loadout/Enchants/Farm) overwrite it
            self._items_mode = "gear"
            self._items_show_all_view(False)
        if mode == "Loadout":
            self._items_mode = "loadout"
            self._items_ensure_loadout()
            body = getattr(self, "_items_body", None)
            if body is not None:
                body.setCurrentIndex(1)
            return
        if mode == "Enchants":
            self._items_mode = "enchants"
            self._items_ensure_enchants()
            body = getattr(self, "_items_body", None)
            if body is not None:
                body.setCurrentIndex(2)
            return
        if mode == "Farm":
            self._items_mode = "farm"
            body = getattr(self, "_items_body", None)
            if body is not None:
                body.setCurrentIndex(3)
            self._items_show_farm()
            return
        self._items_mode = "gear"
        body = getattr(self, "_items_body", None)
        if body is not None:
            body.setCurrentIndex(0)
        self._items_rebuild_filters()
        self._items_refilter()
        if hasattr(self, "_items_list"):
            self._items_list.scrollToTop()

    def _items_rebuild_filters(self) -> None:
        """Rebuild the labeled filter grid for the current mode using the
        pre-built permanent Field widgets (no un-parenting, so Qt never
        creates brief top-level OS windows on mode switch)."""
        lay = getattr(self, "_items_filter_lay", None)
        if lay is None:
            return
        if getattr(self, "_items_mode", "gear") != "items":
            # No-op when the grid already holds exactly these widgets in
            # exactly these cells: emptying and refilling it queues a
            # LayoutRequest that repaints the box a second time after the
            # switch's own frame, for no change at all.
            want = [
                (getattr(self, "_items_class_chips_box", None), (0, 0, 1, 2)),
                (getattr(self, "_items_rating_box", None), (1, 0, 1, 2)),
                (getattr(self, "_items_quick_group", None), (2, 0, 1, 2)),
            ]
            want = [(w, cell) for w, cell in want if w is not None]
            have = []
            for i in range(lay.count()):
                it = lay.itemAt(i)
                w = it.widget() if it is not None else None
                if w is not None:
                    have.append((w, lay.getItemPosition(i)[:4]))
            if have == want:
                box = getattr(self, "_items_filter_box", None)
                if box is not None and not box.isWindow() and not box.isVisible():
                    box.show()
                for f in (getattr(self, "_items_class_chips_box", None),
                          getattr(self, "_items_rating_box", None),
                          getattr(self, "_items_quick_group", None)):
                    if f is not None and not f.isVisible() \
                            and (box is None or not box.isWindow()):
                        f.show()
                return
        while lay.count():
            lay.takeAt(0)
        if getattr(self, "_items_mode", "gear") == "items":
            # the Items tab carries its own category chips above its pool
            # list — the gear class / rating / quick-type panel has no
            # meaning over the non-gear pool, so the whole filter grid
            # (and its parent box) stays hidden here. Leaving Items
            # re-runs this for gear and shows it again.
            for f in (getattr(self, "_items_class_chips_box", None),
                      getattr(self, "_items_rating_box", None),
                      getattr(self, "_items_quick_group", None)):
                if f is not None:
                    f.hide()
            box = getattr(self, "_items_filter_box", None)
            if box is not None:
                box.hide()
            return
        box = getattr(self, "_items_filter_box", None)
        # show() on a still-parentless box spawns a brief top-level OS
        # window mid-build; skip the shows/hides until it joins the page.
        # The fields stay visible while they move cells (and the box
        # stays shown): hiding and re-showing each one re-flows the grid
        # and repaints the shared rows at every intermediate height.
        # Only a hidden box coming back is shown, once, at the end state.
        embedded = box is not None and not box.isWindow()
        if embedded and not box.isVisible():
            box.show()
        if getattr(self, "_items_class_chips_box", None):
            lay.addWidget(self._items_class_chips_box, 0, 0, 1, 2)
        if getattr(self, "_items_rating_box", None):
            lay.addWidget(self._items_rating_box, 1, 0, 1, 2)
        if getattr(self, "_items_quick_group", None):
            lay.addWidget(self._items_quick_group, 2, 0, 1, 2)
        if embedded:
            # a field hidden in Items mode (or at build) comes back shown;
            # a field already shown stays untouched, so no extra pass runs
            for f in (getattr(self, "_items_class_chips_box", None),
                      getattr(self, "_items_rating_box", None),
                      getattr(self, "_items_quick_group", None)):
                if f is not None and not f.isVisible():
                    f.show()

    def _dg_refresh(self) -> None:
        """Re-run the class/Only filter over the Dungeons tab: re-fill the
        boss rows (weapon chips) and re-render the open faction card."""
        dv = self._items_view("_items_dungeon_view")
        if getattr(self, "_items_category", "") != "@dungeon" or dv is None:
            return
        fac = getattr(dv, "_fac", "")
        if fac and fac in getattr(dv, "_groups", {}):
            dv._fill_list(fac)
        dv.ensure_card()

    def consume_pane_back(self) -> bool:
        """Mouse-BACK inside the Gear page:
        1. Inside Dungeons: an open item detail returns to the faction sheet.
        2. Inside Dungeons: if at faction sheet and factions were stepped through,
           returns to the previous faction.
        3. Returns to the previous Quick category if one was switched from.
        """
        if getattr(self, "_items_category", "") == "@dungeon":
            if getattr(self, "_dg_pane_state", "") == "item":
                dv = self._items_view("_items_dungeon_view")
                last = getattr(self, "_dg_last_group", None)
                if not last and dv is not None:
                    fac = getattr(dv, "_fac", "")
                    last = getattr(dv, "_groups", {}).get(fac)
                if last:
                    from .dungeon_view import show_faction
                    # keep the boss the user was looking at (the pane carries
                    # that boss's Epic heroic drops)
                    sel = getattr(dv, "_sel", None) if dv is not None else None
                    boss_id = (sel[1] if sel and sel[0] == last.get("faction")
                               else "")
                    show_faction(self, last, boss_id)
                    if dv is not None and getattr(dv, "_fac", "") != last.get("faction"):
                        dv._pick(last.get("faction"), record_history=False)
                    return True
            dv = self._items_view("_items_dungeon_view")
            if dv is not None and getattr(dv, "_faction_history", None):
                prev_fac = dv._faction_history.pop()
                dv._pick(prev_fac, record_history=False)
                return True
        cat_hist = getattr(self, "_items_category_history", None)
        if cat_hist:
            prev_cat = cat_hist.pop()
            support.quick_pick(self, prev_cat, record_history=False)
            return True
        return False

    def _items_update_chips(self) -> None:
        """Rebuild the active-filter row above the list: the pinned Rarity
        buttons (multi-select exact), a removable chip for the live search query,
        and Clear all whenever any filter is active. Only the picked Quick
        category's gear-type chips show."""
        if not hasattr(self, "_items_chips_lay"):
            return
        self._items_sync_rarity_chips()
        cat = getattr(self, "_items_category", "")
        mode = getattr(self, "_items_mode", "gear")
        support.sync_table_chips(self)
        self._items_sync_rarity_visibility(cat, mode)
        self._items_sync_rarity_counts(cat)
        if mode == "items":
            # the Items tab: the class / rating / quick-type panel has no
            # meaning over the non-gear pool (its own category chips live
            # above its list), so the filter panel drops to nothing along
            # with the pinned Rarity row
            box = getattr(self, "_items_type_chips_box", None)
            if box is not None:
                box.hide()
            for f in (getattr(self, "_items_class_chips_box", None),
                      getattr(self, "_items_rating_box", None),
                      getattr(self, "_items_quick_group", None)):
                if f is not None:
                    f.hide()
            toggle = getattr(self, "_items_rarity_toggle_box", None)
            if toggle is not None:
                toggle.hide()
            active = []
            q = self._items_search.text().strip()
            if q:
                active.append((self._items_search, "Search", q))
            clear_all = bool(q)
            flow = getattr(self, "_items_chips_flow", None)
            if flow is not None:
                support.rebuild_filter_chips(
                    flow, self._items_chips_lay, active,
                    self._items_clear_all_filters, clear_all=clear_all)
            if hasattr(self, "_items_chips_box"):
                self._items_chips_box.setVisible(bool(active) or clear_all)
            return
        if cat == "@dungeon":
            # the Dungeons accordion has no item rows / type chips — it
            # carries its own filtered tiles, both tiers at once, so the
            # Rarity buttons would be dead weight here and stay hidden. The
            # removable chips DO show (the class/rating panel above filters
            # these tiles): they get the full row to themselves, so nothing
            # overlaps. Clear all stays scoped to this tab — the global one
            # would reset the category and leave Dungeons entirely.
            box = getattr(self, "_items_type_chips_box", None)
            if box is not None:
                box.hide()
            toggle = getattr(self, "_items_rarity_toggle_box", None)
            if toggle is not None:
                toggle.hide()
            active = []
            cls = getattr(self, "_items_class", "")
            if cls:
                active.append((_ClassClear(self), "Class",
                               idata.class_label(cls)))
            rating = getattr(self, "_items_rating", "")
            if rating:
                active.append((_RatingClear(self), "Rating", rating))
            clear_all = bool(cls or getattr(self, "_items_only", False)
                             or rating)
            flow = getattr(self, "_items_chips_flow", None)
            if flow is not None:
                support.rebuild_filter_chips(
                    flow, self._items_chips_lay, active,
                    self._dg_clear_filters, clear_all=clear_all)
            if hasattr(self, "_items_chips_box"):
                self._items_chips_box.setVisible(bool(active) or clear_all)
            return
        cls = getattr(self, "_items_class", "")
        class_types = getattr(self, "_class_types", {})
        fam_types = getattr(self, "_items_family_type", {})
        # the type chips only load once a Quick category is picked — like a
        # drop list, they're the submenu of the Weapons/Armor Table/Jewelry tabs.
        # Each chip carries its item count ('Back · 24'), matching the
        # list's BACK · 24 header, and the counts track every live filter
        # (class, Only, the Rarity buttons, a picked rating) so the chip
        # number always matches how many rows clicking it would show.
        # the WEAPONS tab's tier is a real gate (it filters on what the game
        # can hand a weapon out at), so it belongs in the chip counts:
        # 'Axes · N' counts the axes the lit tier actually leaves.
        rarities = getattr(self, "_items_rarity_filter", ())
        table_is_all_tier = (cat == "Accessory")
        if table_is_all_tier:
            # the Jewelry table lists every tier at once, so its chips carry the
            # all-tier counts its own rows use
            rarities = ()
        counts = support.family_counts(
            cls, getattr(self, "_items_only", False), rarities,
            getattr(self, "_items_rating", ""),
            mode=getattr(self, "_items_mode", "gear"))
        chip_cat = support.filter_category(cat)
        # Texts first, visibility second, and only on change: Qt delivers
        # each chip's LayoutRequest as it lands, so interleaving the two
        # paints the flow box at the OLD tab's chip sizes (a second,
        # taller frame) before the new ones settle. Setting every text
        # before any visibility change lets the box measure the end state
        # in one pass.
        # The OLD family is hidden BEFORE the texts change for the same
        # reason in reverse: measuring with the old chips still visible
        # paints the box once at the old height, then again at the new.
        for fam, chip in getattr(self, "_items_type_chips", {}).items():
            rep = fam_types.get(fam, fam)
            cat_ok = bool(cat) and idata.category(rep) == chip_cat
            cls_ok = not cls or fam in class_types.get(cls, ())
            if not (cat_ok and cls_ok) and not chip.isHidden():
                chip.setVisible(False)
        for fam, chip in getattr(self, "_items_type_chips", {}).items():
            rep = fam_types.get(fam, fam)
            chip.setText(f"{support.family_label(rep)} · {counts.get(fam, 0)}")
        for fam, chip in getattr(self, "_items_type_chips", {}).items():
            rep = fam_types.get(fam, fam)
            cat_ok = bool(cat) and idata.category(rep) == chip_cat
            cls_ok = not cls or fam in class_types.get(cls, ())
            want_visible = cat_ok and cls_ok
            # isHidden() (own flag): isVisible() also reads False when an
            # ancestor (the chips box) is hidden, which would skip the
            # sync and leave the chip's own state stale.
            if chip.isHidden() == want_visible:
                chip.setVisible(want_visible)
        # the Jewelry tab carries its own Ring / Neck / Trinket chip row, so
        # the shared gear-type chip row hides there
        support.sync_type_chips_box(self)
        active = []
        q = self._items_search.text().strip()
        if q:
            active.append((self._items_search, "Search", q))
        if cls and not q:
            # the active class as a removable chip — the same label as the
            # class chip in the filter panel (Warrior), cleared the same way;
            # hidden while a search runs (the search suspends the chips)
            active.append((_ClassClear(self), "Class",
                           idata.class_label(cls)))
        clear_all = (bool(q)  # a typed search is a user filter too
                     or bool(getattr(self, "_items_type_filter", ()))
                     or bool(getattr(self, "_items_category", ""))
                     or bool(getattr(self, "_items_class", ""))
                     or bool(getattr(self, "_items_only", False))
                     or bool(getattr(self, "_items_rating", "")))
        # the Rarity buttons are NOT in clear_all: their all-checked state
        # is the gear list's default look, and they have their own row.
        # Clear all resets them to that default.
        support.rebuild_filter_chips(self._items_chips_flow,
                                    self._items_chips_lay, active,
                                    self._items_clear_filters,
                                    clear_all=clear_all)
        toggle = getattr(self, "_items_rarity_toggle_box", None)
        if toggle is not None:
            # the Weapons tab and the Jewelry table carry no Rarity row — they
            # show every tier at once — so the toggle box stays hidden there
            # like the Dungeons / Items tabs.
            toggle.setVisible(
                cat not in ("Weapons", "@weapons_table", "Accessory"))
        self._items_chips_box.show()

    def _items_toggle_type(self, typ: str, on: bool) -> None:
        """A gear-type chip toggled: single-select — picking one type clears
        the previous selection; re-clicking the active chip clears the
        filter. The sweep's programmatic unchecks are idempotent, so they
        can't clobber the just-picked chip."""
        if on:
            self._items_type_filter.clear()
            for other, chip in getattr(self, "_items_type_chips", {}).items():
                if other != typ and chip.isChecked():
                    _uncheck_silent(chip)
            self._items_type_filter.add(typ)
        else:
            self._items_type_filter.discard(typ)
        self._items_refilter()

    def _items_sync_only_label(self) -> None:
        """The Only chip's label follows the picked class ('Warrior Only'
        with Warrior selected, plain 'Only' otherwise)."""
        chip = getattr(self, "_items_only_chip", None)
        if chip is None:
            return
        cls = getattr(self, "_items_class", "")
        chip.setText(f"{idata.class_label(cls)} Only"
                     if self._items_only and cls else "Only")

    def _items_toggle_class(self, cls: str, on: bool) -> None:
        """A class chip toggled: single-select — picking a class prunes the
        weapon-type chips to that class's weapons; re-clicking the active
        class clears the filter (and the Only chip). The sweep's
        programmatic unchecks are ignored so they can't clobber the pick."""
        if on:
            self._items_class = cls
            for other, chip in getattr(self, "_items_class_chips", {}).items():
                if other != cls and chip.isChecked():
                    chip.setChecked(False)
        elif self._items_class == cls:
            self._items_class = ""
            self._items_only = False
            chip = getattr(self, "_items_only_chip", None)
            if chip is not None:
                _uncheck_silent(chip)
        else:
            return                       # unchecking a non-selected chip
        self._items_sync_only_label()
        self._items_type_filter.clear()
        for chip in getattr(self, "_items_type_chips", {}).values():
            if chip.isChecked():
                _uncheck_silent(chip)
        self._items_refilter()
        # the Dungeons tab filters BOTH columns by the class/Only chips
        self._dg_refresh()

    def _items_toggle_only(self, on: bool) -> None:
        """The Only chip toggled: with a class picked, every shown item
        becomes one only that class can use; without a class the click is
        rejected and it snaps back off."""
        if on and not getattr(self, "_items_class", ""):
            chip = getattr(self, "_items_only_chip", None)
            if chip is not None:
                _uncheck_silent(chip)
            return
        self._items_only = on
        self._items_sync_only_label()
        self._items_refilter()
        self._dg_refresh()

    def _items_snap_rarity_to_tab(self, cat: str) -> None:
        """Keep only the picked tiers the current tab actually carries.
        Called ahead of the row pass, so the snapped filter is the one
        the rows are classified with."""
        if cat in ("Weapons", "@weapons_table", "Accessory", "@dungeon"):
            return
        tiers = support.category_rarities(cat)
        cur = set(getattr(self, "_items_rarity_filter", ()) or ())
        if not tiers or not cur:
            return
        kept = cur & set(tiers)
        if kept != cur:
            if kept:
                self._items_rarity_filter = kept
            else:
                default = set(support.RARITY_DEFAULT) & set(tiers)
                self._items_rarity_filter = default if default else {max(tiers, key=support.rarity_rank)}
            self._items_sync_rarity_chips()

    def _items_sync_rarity_visibility(self, cat: str,
                                      mode: str = "gear") -> None:
        """Show only the Rarity buttons the current tab can actually match:
        the data rolls no Epic weapon, so the Epic button is hidden on the
        Weapons tab instead of sitting there filtering nothing."""
        if mode == "items" or cat in ("Weapons", "@weapons_table",
                                      "Accessory"):
            # the pool is not tier-driven — the Rarity row is dead weight
            # here (the Dungeons tab hides it for the same reason). The
            # Weapons tab shows every weapon at once at its own tier, and the
            # Jewelry tab lists every tier together, so their
            # Rare/Epic/Legendary buttons are hidden the same way.
            for chip in getattr(self, "_items_rarity_toggle_chips", {}).values():
                if not chip.isHidden():
                    chip.setVisible(False)
            return
        # the DERIVED set defines what the row shows, the empty category
        # included — the fallback to every button there would put a
        # Legendary button on the all-tabs view, where it filters nothing.
        tiers = support.category_rarities(cat, mode)
        for rar, chip in getattr(self, "_items_rarity_toggle_chips", {}).items():
            want_visible = rar in tiers
            # isHidden() (the widget's OWN flag), not isVisible(): the
            # toggle box itself is hidden on the Weapons/table tabs, so
            # isVisible() reads False for every chip whatever its own
            # state and the sync would never set the buttons.
            if chip.isHidden() == want_visible:
                chip.setVisible(want_visible)

    def _items_sync_rarity_counts(self, cat: str) -> None:
        """Write each Rarity button's row count ('Rare · 311') — how many rows
        have that EXACT tier under the live class / Only / rating chips. The Dungeons row hides (both tiers always show there), so
        its counts skip the rating chip — the dungeon tiles themselves still
        follow it, like the class/Only chips."""
        rating = "" if cat == "@dungeon" else getattr(self, "_items_rating", "")
        ids = None
        if cat == "@dungeon":
            # the Dungeons tab shows one faction at a time, so its numbers
            # tally that faction's drops rather than every faction's — two
            # rows down the same faction: this holds every dungeon of the
            # family. The heroic EPIC set is part of it: without those
            # pieces the Epic button reads '1' while the pane shows a set
            g = dungeon_group(self)
            if g is not None:
                ids = (list(g["shared"])
                       + [w for b in g["bosses"] for w in b["weapons"]]
                       + list(idata.epic_pieces(g)))
        counts = support.rarity_counts(
            getattr(self, "_items_class", ""),
            bool(getattr(self, "_items_only", False)), rating, cat, ids)
        # Each number is the rows with that exact tier. Weapons read through every rung the game can hand
        # them out at (see support.rarity_counts), so 'Epic · 4' is the four
        # weapons the heroic cache can grant at Epic.
        for rar, chip in getattr(self, "_items_rarity_toggle_chips", {}).items():
            chip.setText(f"{rar} · {counts.get(rar, 0)}")

    def _items_sync_rarity_chips(self) -> None:
        """Check each picked Rarity button. Multi-select - empty means no
        tier gate (show all). Silent (no toggled re-entry)."""
        sel = set(getattr(self, "_items_rarity_filter", ()) or ())
        for rar, chip in getattr(self, "_items_rarity_toggle_chips", {}).items():
            set_silent = getattr(chip, "set_checked_silent", None)
            if callable(set_silent):
                set_silent(rar in sel)
            else:
                try:
                    chip.blockSignals(True)
                    chip.setChecked(rar in sel)
                finally:
                    chip.blockSignals(False)

    def _items_rarity_choice_for(self, category: str) -> set[str]:
        """The Rarity buttons' saved choice for a tab, made safe: unknown or
        unavailable tiers are dropped, and a choice that leaves no tier
        selected becomes the default (Rare + Epic, or the top tier the tab
        carries). No settings object or no saved entry gives the default."""
        s = getattr(self, "s", None)
        table = getattr(s, "gear_rarity_by_tab", None) if s is not None else None
        saved = None
        if isinstance(table, dict):
            saved = table.get(support.rarity_tab_key(category))
        return support.rarity_choice_for_tab(saved, category)

    def _items_load_rarity_choice(self, category: str) -> None:
        """Apply the saved Rarity choice of `category` to the buttons.

        Only tabs that show the Rarity row restore a saved choice; Weapons,
        Jewelry and Dungeons carry no Rarity row, so entering them leaves the
        live set alone (the matcher already skips the gate where it applies).
        """
        if getattr(self, "s", None) is None:
            return
        if category in ("Weapons", "@weapons_table", "Accessory", "@dungeon"):
            return
        self._items_rarity_filter = self._items_rarity_choice_for(category)
        self._items_sync_rarity_chips()

    def _items_save_rarity_choice(self, category: str | None = None) -> None:
        """Remember the Rarity choice for the current (or given) tab."""
        if category is None:
            category = getattr(self, "_items_category", "")
        s = getattr(self, "s", None)
        if s is None:
            return
        table = getattr(s, "gear_rarity_by_tab", None)
        if not isinstance(table, dict):
            table = {}
            try:
                s.gear_rarity_by_tab = table
            except Exception:
                return
        table[support.rarity_tab_key(category)] = sorted(
            set(self._items_rarity_filter or ()), key=support.rarity_rank)
        save = getattr(s, "save", None)
        if callable(save):
            save()

    def _items_toggle_rarity(self, rarity: str, on: bool) -> None:
        """A Rarity button toggled: multi-select EXACT match. On adds the
        tier, off drops it. Empty means no tier gate (show all)."""
        if getattr(self, "_items_rarity_filter", None) is None:
            return
        cur = set(self._items_rarity_filter or ())
        if on:
            cur.add(rarity)
        else:
            cur.discard(rarity)
        self._items_rarity_filter = cur
        self._items_sync_rarity_chips()
        self._items_save_rarity_choice()
        self._items_refilter()
        # the Dungeons tab's weapon/gear tiles follow the rarity buttons too
        self._dg_refresh()
    def _items_toggle_rating(self, rating: str, on: bool) -> None:
        """A Rating chip toggled: single-select — picking one rating clears
        the previous; re-clicking the active rating clears it entirely.
        The sweep's programmatic unchecks are ignored."""
        if on:
            self._items_rating = rating
            for other, chip in getattr(self, "_items_rating_chips", {}).items():
                if other != rating and chip.isChecked():
                    chip.setChecked(False)
        elif self._items_rating == rating:
            self._items_rating = ""
        else:
            return                       # unchecking a non-selected chip
        self._items_refilter()
        # the Dungeons tab's boss rows and faction tiles follow the rating
        # chips too (off the tab this is a no-op — see _dg_refresh)
        self._dg_refresh()

    def _items_clear_filters(self) -> None:
        """Reset every active filter for the current mode at once.

        A table tab (Armor Table, Jewelry) keeps its category: there the
        category is the view, so Clear all stays on the tab.
        """
        cat = getattr(self, "_items_category", "")
        keep_table = support.is_table_tab(cat)
        if not keep_table:
            self._items_category = ""
        self._items_class = ""
        self._items_only = False
        for chip in getattr(self, "_items_class_chips", {}).values():
            if chip.isChecked():
                _uncheck_silent(chip)
        only_chip = getattr(self, "_items_only_chip", None)
        if only_chip is not None:
            _uncheck_silent(only_chip)
        self._items_sync_only_label()
        # the Rarity buttons' default tier is the default look, not a user
        # choice — clearing restores it (and saves it for this tab)
        self._items_rarity_filter = set(support.RARITY_DEFAULT)
        self._items_save_rarity_choice()
        # the Rating filter is a user choice — clearing drops it
        self._items_rating = ""
        for chip in getattr(self, "_items_rating_chips", {}).values():
            if chip.isChecked():
                _uncheck_silent(chip)
        self._items_type_filter.clear()
        for chip in getattr(self, "_items_type_chips", {}).values():
            if chip.isChecked():
                _uncheck_silent(chip)
        if self._items_search.text():
            self._items_search.blockSignals(True)
            self._items_search.clear()
            self._items_search.blockSignals(False)
        # Clearing the category leaves the tables' categories behind: hide
        # them and hand the slot back to the tile list (it was otherwise
        # left as an empty frame the strip no longer named). A table tab
        # keeps its view, and _items_refilter refreshes its rows.
        if not keep_table:
            for name in ("_items_jewelry_table", "_items_armor_table",
                         "_items_weapons_table", "_items_dungeon_view"):
                w = self._items_view(name)
                if w is not None:
                    w.hide()
            if hasattr(self, "_items_list"):
                self._items_list.show()
        tbl = support.active_table(self)
        if tbl is not None and hasattr(tbl, "reset_filters"):
            tbl.reset_filters()
        self._items_refilter()
        self._dg_refresh()

    def _dg_clear_filters(self, _=None) -> None:
        """Clear the Dungeons-tab filters (class, Only, rating) without
        leaving the tab — the global Clear all resets the category too,
        which would drop the user out of Dungeons entirely."""
        self._items_class = ""
        self._items_only = False
        for chip in getattr(self, "_items_class_chips", {}).values():
            if chip.isChecked():
                _uncheck_silent(chip)
        only_chip = getattr(self, "_items_only_chip", None)
        if only_chip is not None:
            _uncheck_silent(only_chip)
        self._items_sync_only_label()
        self._items_rating = ""
        for chip in getattr(self, "_items_rating_chips", {}).values():
            if chip.isChecked():
                _uncheck_silent(chip)
        self._items_refilter()
        self._dg_refresh()
