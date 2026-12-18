"""Codex Collection list tracking helpers (chests, orbs, quests).

These used to live in map_ui.py with the map panel code; they only need the
codex page's settings/profile/canvas accessors, so they are their own mixin to
keep map_ui.py inside the UI line budget.
"""
from __future__ import annotations

from PySide6 import QtGui

from ... import theme
from ....core import chest_resolver

# Secret-orb pins on the codex preview map plot red; everywhere else
# (list icons, HUD, minimap) the orb stays its blue KIND_COLOR.
ORB_PIN_COLOR = "#ef4444"


def _dev_track_log(line: str) -> None:
    """Dev start only: one [chest-track] line (crash_log.dev_line)."""
    from ....runtime import crash_log
    crash_log.dev_line("chest-track", line)


class CodexListTrackMixin:
    # --- Chests & Orbs list (inline remaining-tracker section) -----------
    def _chest_track_key(self, item: dict) -> str:
        """Tracker waypoint key for a chest item ('x,y,z|label|id'), matching
        the minimap marker key shape so is_tracked() resolves it."""
        return (f"{item['x']:.1f},{item['y']:.1f},{item['z']:.1f}"
                f"|{item['label']}|{item['id']}")

    def _codex_chest_orb_pin(self, item: dict) -> dict:
        """One codex-map pin for a chest/orb row. Both the single-row track
        and the plot-the-remaining pass build the same dict, so it is built
        once here: a secret orb plots red on THIS preview map, everything
        else in its normal chest colour."""
        color = ORB_PIN_COLOR if item["kind"] == "orb" else theme.CHEST
        return {"x": item["x"], "y": item["y"], "color": QtGui.QColor(color),
                "name": item["label"], "is_chest": item["kind"] == "chest"}

    def _clear_other_saved_tracks(self, keep_id: str, profile) -> None:
        """Only one chest/orb/quest row keeps a saved tracked mark: tracking
        a new row drops the old rows' mark so their TRACKING label goes away."""
        fn = getattr(self.s, "get_poi_tracked", None)
        raw = list(fn(profile) or []) if callable(fn) else []
        if not raw:
            return
        known = set()
        try:
            from .chest_orb_list import remaining_items, remaining_quests
            for it in remaining_items(self, None):
                known.add(str(it["id"]).casefold())
                for kid in it.get("children") or []:
                    known.add(str(kid["id"]).casefold())
            for it in remaining_quests(self):
                known.add(str(it["id"]).casefold())
        except Exception:
            known = {str(x).casefold() for x in raw}
        keep = str(keep_id or "").casefold()
        for old in raw:
            if str(old).casefold() != keep and str(old).casefold() in known:
                self._saved_set_tracked(old, False, profile)

    def _refresh_chest_orb_list_labels(self) -> None:
        view = getattr(self, "_codex_chest_list", None)
        if view is not None and hasattr(view, "refresh_tracked"):
            view.refresh_tracked()

    def _track_chest_orb(self, item: dict) -> None:
        """Track a chest/orb row exactly like clicking its minimap marker
        (compass needle + Entity HUD waypoint row), and plot the same spot as
        a pin on the codex map. Click again to stop.

        A plain chest row tracks the chest ONLY: its own id in the key,
        kind chest, never a child. A child can become the target only by
        clicking a gold_orb child row (attached after a real open) or by
        hand pick on a gold_orb child row - never from a chest row click.

        The click sets the SAVED mark (`set_poi_tracked`) to the live
        result as well, so the label other surfaces read is set from
        the list."""
        tr = getattr(getattr(self, "overlay_mgr", None), "tracker", None)
        if tr is None:
            return
        if item["kind"] == "gold_orb":
            # A grouped burst orb (attached only after a real open):
            # track its saved spot like a minimap goldorb click (kind
            # chest, event-orb id in the key).
            key = self._chest_track_key(item)
            tr.toggle("chest_orb", key)
            live = tr.is_tracked("chest_orb", key)
            profile = self._codex_profile()
            if live and callable(getattr(self, "_clear_other_saved_tracks", None)):
                self._clear_other_saved_tracks(item["id"], profile)
            self._saved_set_tracked(item["id"], live, profile)
            if callable(getattr(self, "_refresh_chest_orb_list_labels", None)):
                self._refresh_chest_orb_list_labels()
            _dev_track_log(
                f"row={item['id']} target={key} what=child live={tr.is_tracked('chest_orb', key)}")
            canvas = self._codex_map_canvas()
            if canvas is not None:
                canvas.set_multi_pins(item["label"], [self._codex_chest_orb_pin({**item, "kind": "chest"})])
            lbl = self._codex_info_label()
            if lbl is not None:
                lbl.setText(item["label"])
            return
        if item["kind"] == "orb":
            tr.toggle("orb", item["id"])
            live = tr.is_tracked("orb", item["id"])
            _dev_track_log(f"row={item['id']} what=chest target={item['id'] if live else '(none)'} live={live} kind=orb")
        else:
            # A plain chest (orb kind is handled above): the target is
            # the chest itself. An event-orb id here would mean the row
            # was misfiled - keep the chest anyway, name it as a chest,
            # and let the log line show it.
            key = self._chest_track_key(item)
            tr.toggle("chest", key)
            live = tr.is_tracked("chest", key)
            _what = ('child' if chest_resolver.is_event_orb_id(item['id'])
                     else 'chest')
            _dev_track_log(
                f"row={item['id']} target={key if live else '(none)'} "
                f"what={_what} live={live}")
        # The saved mark follows the live result, so the two never disagree.
        # Tracking a new chest/orb clears the previous row's saved mark.
        profile = self._codex_profile()
        if live and callable(getattr(self, "_clear_other_saved_tracks", None)):
            self._clear_other_saved_tracks(item["id"], profile)
        self._saved_set_tracked(item["id"], live, profile)
        if callable(getattr(self, "_refresh_chest_orb_list_labels", None)):
            self._refresh_chest_orb_list_labels()
        canvas = self._codex_map_canvas()
        if canvas is not None:
            if live:
                canvas.set_multi_pins(item["label"],
                                      [self._codex_chest_orb_pin(item)])
            else:
                canvas.set_multi_pins("", [])
        lbl = self._codex_info_label()
        if lbl is not None:
            lbl.setText(item["label"])

    def _track_quest(self, item: dict) -> None:
        """Click a Quests row: track it live (compass + HUD), keep only this
        saved tracked mark, and plot the spot on the codex map. Click again
        to stop."""
        tr = getattr(getattr(self, "overlay_mgr", None), "tracker", None)
        if tr is None:
            return
        from ....geo import activities as geo_activities
        a = next((a for a in geo_activities.load_activities()
                  if a.id == item["id"]), None)
        key = geo_activities.track_key(a) if a is not None else item["id"]
        tr.toggle("activity", key)
        live = tr.is_tracked("activity", key)
        profile = self._codex_profile()
        if live:
            self._clear_other_saved_tracks(item["id"], profile)
        self._saved_set_tracked(item["id"], live, profile)
        self._refresh_chest_orb_list_labels()
        canvas = self._codex_map_canvas()
        if canvas is not None:
            if live:
                canvas.set_multi_pins(item["label"], [{
                    "x": item["x"], "y": item["y"], "z": item.get("z", 0.0),
                    "color": QtGui.QColor(theme.KIND_COLOR.get("activity", theme.ACCENT)),
                    "name": item["label"]}])
            else:
                canvas.set_multi_pins("", [])
        lbl = self._codex_info_label()
        if lbl is not None:
            lbl.setText(item["label"])

    def _mark_quest_done(self, item: dict) -> None:
        """Right-click a Quests row: mark it done (the same saved done list as
        chests/orbs) so it leaves the list and the quest HUD."""
        profile = self._codex_profile()
        self.s.toggle_done(item["id"], profile)
        tr = getattr(getattr(self, "overlay_mgr", None), "tracker", None)
        if tr is not None and getattr(self.s, "track_kind", "") == "activity":
            tid = str(getattr(self.s, "track_id", "") or "")
            if tid.rsplit("|", 1)[-1] == item["id"]:
                tr.clear(reason="row-mark-done")
        if hasattr(self, "_last_hidden_chest_orb"):
            self._last_hidden_chest_orb = (item["id"], item["label"], "quest")
        if hasattr(self, "_update_last_hidden_widget"):
            self._update_last_hidden_widget()
        lbl = self._codex_info_label()
        if lbl is not None:
            lbl.setText(f"Done: {item['label']}")
        from shiboken6 import isValid
        view = getattr(self, "_codex_chest_list", None)
        if (view is not None and isValid(view) and view.isVisible()
                and getattr(self, "_chest_orb_kind", None) == "quests"):
            try:
                if view.remove_quest_cell(item["id"]):
                    return
            except RuntimeError:
                pass
        self._refresh_codex_grid()

    def _set_quests_done_view(self, on: bool) -> None:
        """Top button in the Quests list: show done quests or remaining."""
        self._codex_quests_done_view = bool(on)
        self._refresh_codex_grid(reset_scroll=True)

    def _restore_quest_done(self, item: dict) -> None:
        """Click a done quest row: remove its done mark and put it back in
        the remaining list (undo for a miss-click)."""
        profile = self._codex_profile()
        self.s.toggle_done(item["id"], profile)
        if getattr(self, "_last_hidden_chest_orb", None) and \
                self._last_hidden_chest_orb[0] == item["id"]:
            self._last_hidden_chest_orb = None
            if hasattr(self, "_update_last_hidden_widget"):
                self._update_last_hidden_widget()
        lbl = self._codex_info_label()
        if lbl is not None:
            lbl.setText(f"Restored: {item['label']}")
        from shiboken6 import isValid
        view = getattr(self, "_codex_chest_list", None)
        if (view is not None and isValid(view) and view.isVisible()
                and getattr(self, "_chest_orb_kind", None) == "quests"):
            try:
                if view.remove_quest_cell(item["id"]):
                    return
            except RuntimeError:
                pass
        self._refresh_codex_grid()

    def _mark_chest_orb_done(self, item: dict) -> None:
        """Right-click on a Chests/Orbs row: record it as collected in the
        attached profile so it drops out of the remaining list (and is hidden
        on the minimap when hide-collected is on).  Any plotted zone pins are
        cleared and the list re-renders."""
        profile = self.model.player_profile() if (hasattr(self, "model") and self.model) else None
        self.s.toggle_done(item["id"], profile)
        tr = getattr(getattr(self, "overlay_mgr", None), "tracker", None)
        if tr is not None:
            if item["kind"] == "orb":
                if tr.is_tracked("orb", item["id"]):
                    tr.clear(reason="row-mark-done")
            elif tr.is_tracked("chest", self._chest_track_key(item)):
                tr.clear(reason="row-mark-done")
        if hasattr(self, "_zone_pins_active"):
            self._zone_pins_active = False
        canvas = self._codex_map_canvas()
        if canvas is not None:
            canvas.set_multi_pins("", [])
        lbl = self._codex_info_label()
        if lbl is not None:
            lbl.setText(f"Collected: {item['label']}")
        # Undo chip: show the Last Hidden frame so a mistaken right-click can
        # be reverted (click the chip to un-collect).
        if hasattr(self, "_last_hidden_chest_orb"):
            self._last_hidden_chest_orb = (item["id"], item["label"], item["kind"])
        if hasattr(self, "_update_last_hidden_widget"):
            self._update_last_hidden_widget()
        self._refresh_codex_grid()

    def _plot_remaining_chest_orbs(self, zone: str | None) -> None:
        """Plot pins for the remaining chests + secret orbs (all zones, or a
        single zone when `zone` is given) — used by the Chests / Orbs views'
        zone keys and their pins button. Only the active kind is plotted."""
        self._zone_pins_active = True
        canvas = self._codex_map_canvas()
        if canvas is None:
            return
        from .chest_orb_list import remaining_items, remaining_quests
        kind = self._codex_chest_orb_kind()
        if kind == "quests":
            qcol = QtGui.QColor(theme.KIND_COLOR.get("activity", theme.ACCENT))
            pins = [{"x": it["x"], "y": it["y"], "z": it.get("z", 0.0),
                     "color": qcol, "name": it["label"]}
                    for it in remaining_quests(self)
                    if (not zone or it["zone"] == zone)
                    and (not self._codex_tracked_only_active() or it.get("tracked"))]
            canvas.set_multi_pins(f"{zone} Quests" if zone else "Remaining Quests", pins)
            lbl = self._codex_info_label()
            if lbl is not None:
                lbl.setText(f"{len(pins)} remaining quests plotted")
            return
        kinds = {"chest"} if kind == "chests" else {"orb"} if kind == "orbs" else None
        pins = []
        for it in remaining_items(self, kinds):
            if zone and it["zone"] != zone:
                continue
            if self._codex_tracked_only_active() and not it.get("tracked"):
                continue
            pins.append(self._codex_chest_orb_pin(it))
        label = f"{zone} Remaining" if zone else "Remaining Chests & Orbs"
        canvas.set_multi_pins(label, pins)
        lbl = self._codex_info_label()
        if lbl is not None:
            lbl.setText(f"{len(pins)} remaining plotted")

