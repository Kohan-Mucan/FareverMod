"""Chests & Orbs list view for the Codex Collection tab.

The zone filter keys (All / <first word of each zone name>) slice the list by
the item's zone (orbs carry a baked region; chests resolve theirs from world
position / id prefix).
"""
from __future__ import annotations

from functools import lru_cache

from PySide6 import QtCore, QtWidgets

from ... import components as C
from ... import theme
from ....data import codex, names
from ....geo import chests as geo_chests
from ....geo import orbs as geo_orbs
from ....geo import zones as geo_zones
from .dungeon_list import _WrapLabel, _make_track_button, _tracked_only_button


def _chest_zone(c) -> str:
    """Zone tag ('Z1'/'Z2'/'Z3'/'Other') for a chest — world position first
    (covers id-less W1_* entries), id prefix as fallback."""
    from ....data import dungeons
    z = geo_zones.resolve_zone(c.x, c.y, c.z) or ""
    tag = dungeons.zone_tag_from_zone_id(z)
    if tag:
        return tag
    return dungeons.zone_tag_from_zone_id(c.chest_id) or "Other"


@lru_cache(maxsize=1)
def _chest_zone_cache() -> dict[str, str]:
    """chest_id -> zone tag, built once (positions are static)."""
    return {c.chest_id: _chest_zone(c) for c in geo_chests.load_chests()}


def _tracked_id_set(ui, profile, done: set[str]) -> set[str]:
    """Saved tracked-but-not-done ids (lower-cased). Done wins."""
    fn = getattr(getattr(ui, "s", None), "get_poi_tracked", None)
    if not callable(fn):
        return set()
    try:
        raw = fn(profile)
    except Exception:
        return set()
    return {str(t).lower() for t in (raw or []) if str(t).lower() not in done}


def _chest_orb_groups(ui, profile) -> dict:
    """Saved burst-orb groups for this profile ({chest id: [child, ...]}),
    cleaned; {} when the settings object has no such store (a test fake)
    or on any read failure - groups are a convenience, never a blocker."""
    fn = getattr(getattr(ui, "s", None), "get_chest_orb_groups", None)
    if not callable(fn):
        return {}
    try:
        from ....core.chest_orb_groups import clean_groups
        return clean_groups(fn(profile))
    except Exception:
        return {}


def _log_list_fault(where: str, exc: BaseException) -> None:
    """Dev start only: one [chest-list] line for a caught list fault.
    Never raises - this runs on the failure path."""
    from ....runtime import crash_log
    crash_log.dev_line("chest-list", f"ERROR {where} {exc!r}")


def remaining_items(ui, kinds=None) -> list[dict]:
    """Secret orbs + chests the attached profile hasn't collected yet.

    Each item: {kind ('orb'|'chest'), id, label, x, y, z, zone, tracked,
    poi_type}. `tracked` comes from the profile's saved marks
    (`poi_tracked` storage) and `poi_type` from the live classifier
    (these rows come from the static indexes, so it always knows
    them), so a tracked row shows its type and the view can filter
    to tracked rows only. `kinds` limits to a subset ({'chest'} /
    {'orb'}); None means both. Read-only; callers may filter/sort
    freely. With no profile attached the shared lists are used.

    A chest orb with burst gold orbs grouped under it carries them in
    `children` ([{id, label, x, y, z}]) and is `expandable`; children
    already collected (in the done set, or gone from their group) never
    appear, so an all-collected chest is a plain row again. The view
    expands such a row by itself and indents the children under it.
    """
    from ....geo.poi_types import classify_poi_id
    kinds = {"chest", "orb"} if kinds is None else set(kinds)
    profile = ui.model.player_profile() if (hasattr(ui, "model") and ui.model) else None
    done = _done_id_set(ui, profile)
    tracked = _tracked_id_set(ui, profile, done)
    groups = _chest_orb_groups(ui, profile)
    items: list[dict] = []
    if "orb" in kinds:
        for o in geo_orbs.load_orbs():
            if o.orb_id.lower() in done:
                continue
            items.append({
                "kind": "orb",
                "id": o.orb_id,
                "label": geo_orbs.orb_label(o.orb_id),
                "x": o.x, "y": o.y, "z": o.z,
                "zone": o.region if codex.is_zone_region(o.region) else "Other",
                "tracked": o.orb_id.lower() in tracked,
                "poi_type": classify_poi_id(o.orb_id),
            })
    if "chest" in kinds:
        zones = _chest_zone_cache()
        try:
            static_chests = list(geo_chests.load_chests())
        except Exception as exc:
            _log_list_fault("load_chests", exc)
            static_chests = []
        for c in static_chests:
            # Recipe chests are their own thing — the minimap renders them as
            # recipe icons and the entity HUD never lists them, so they don't
            # belong in the remaining-chests hunt either.
            if "recipe" in c.chest_id.lower() or "recipe" in (c.loot_table or "").lower():
                continue
            if c.chest_id.lower() in done:
                continue
            # clean_groups() keys every group by activity base id, which
            # is what a static chest row carries - one lookup, no count,
            # child row or arrow for a chest with no grouped children.
            kids = [k for k in (groups.get(c.chest_id) or [])
                    if k["id"].lower() not in done]
            children = [{"id": k["id"],
                         "label": names.goldorb_label(k["id"]),
                         "x": k["x"], "y": k["y"], "z": k["z"]}
                        for k in kids]
            # A chest row is the chest: name it with the chest namer, on the
            # activity base, so a ChestOrb row reads as a chest and an
            # end-chest id (..._ChestOrb_12_Chest_1) never adds a stray
            # trailing number ("Chest Orb 12 1"). poi_label would read the
            # base as an orb ("Chest Orb 12") and the end-chest as
            # "Chest Orb 12 Chest 1".
            from ....core.chest_resolver import activity_base_id
            label_id = activity_base_id(c.chest_id) or c.chest_id
            # The chest row is PLAIN: no children, no count, no arrow. A
            # chest with burst orbs gets its own group row below it, so
            # nothing about the chest depends on the expand path.
            chest_label = (names.chest_label(label_id, c.loot_table)
                           or names.poi_label(c.chest_id) or c.chest_id)
            items.append({
                "kind": "chest",
                "id": c.chest_id,
                "label": chest_label,
                "x": c.x, "y": c.y, "z": c.z,
                "zone": zones.get(c.chest_id) or "Other",
                "tracked": c.chest_id.lower() in tracked,
                "poi_type": classify_poi_id(c.chest_id),
                "children": [],
                "expandable": False,
            })
            if children:
                # The burst orbs' own row: three child rows under it, each
                # trackable on its own tap. Its id is prefixed so it can
                # never be mistaken for a chest/orb id.
                items.append({
                    "kind": "gold_orb",
                    "id": "group:" + c.chest_id,
                    "label": f"Gold Orbs · {chest_label}",
                    "x": c.x, "y": c.y, "z": c.z,
                    "zone": zones.get(c.chest_id) or "Other",
                    "tracked": False,
                    "poi_type": "chest_orb",
                    "children": children,
                    "expandable": True,
                })
    return items


def _done_id_set(ui, profile: str | None) -> set[str]:
    """Collected ids (lower-cased) plus the activity base of any end-chest id.

    The minimap marks event chests done with their full end-chest id (e.g.
    ``..._ChestOrb_10_Chest_1``, ``..._FightStone_11_Chest_1``) but the static
    index stores the activity base (``..._ChestOrb_10``), so a raw membership
    test leaves completed event chests listed as uncollected.  Same
    normalization the minimap uses at render time (activity_base_id).
    """
    from ....core import chest_resolver
    raw = ui.s.get_poi_done(profile)
    out = {d.lower() for d in raw}
    for d in raw:
        b = chest_resolver.activity_base_id(d)
        if b:
            out.add(b.lower())
    return out


def _zone_order(zone: str) -> int:
    """Z1, Z2, … in numeric order (Z4 is Obral Summit); untagged rows last."""
    return int(zone[1:]) if zone.startswith("Z") and zone[1:].isdigit() else 99


def _sort_key(it: dict):
    zone_order = _zone_order(it["zone"])
    kind_order = 0 if it["kind"] == "orb" else 1
    if it["kind"] == "orb":
        try:
            num = int(it["id"].rsplit("_", 1)[-1])
        except ValueError:
            num = 0
        return (zone_order, kind_order, num)
    return (zone_order, kind_order, it["label"].lower())


class ChestOrbListCell(QtWidgets.QFrame):
    """One 2-column cell: orb/chest marker icon + label + zone sub-label."""

    # Right-click marks the chest/orb collected, so the copy menu skips it.
    # Ctrl+right-click still reaches the menu (copy_menu's dev override), and
    # the guard in mousePressEvent below keeps that gesture from marking done.
    _no_copy_menu = True
    pick = QtCore.Signal(object)  # item dict
    save_track = QtCore.Signal(object)  # item dict

    # A grouped chest row: tapping toggles its children (see the view);
    # a child row reuses this cell with kind gold_orb.
    _is_child = False

    def __init__(self, ui, item: dict, parent=None):
        super().__init__(parent)
        self.ui = ui
        self.item = item
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setStyleSheet(
            "QFrame { background: transparent; border: 0; }"
            f"QFrame:hover {{ background: {theme.with_alpha(theme.TEXT, 10)}; }}")

        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 10, 4)
        lay.setSpacing(10)

        icon = C.IconTile(size=42)
        if item["kind"] == "orb":
            icon.set_marker("orb", theme.KIND_COLOR["orb"])
        elif item["kind"] == "gold_orb":
            icon.set_marker("chest_orb", theme.KIND_COLOR["chest_orb"])
        else:
            icon.set_marker("chest", theme.CHEST)
        lay.addWidget(icon)

        # Expand/collapse arrow for a chest with grouped burst orbs.
        # Empty (a fixed 14 px slot) on plain rows so every row's icon
        # lines up; the view flips it on tap.
        self._expand_lbl = QtWidgets.QLabel("")
        self._expand_lbl.setStyleSheet(
            f"color:{theme.MUTED}; font-size:12px;")
        self._expand_lbl.setFixedWidth(14)
        lay.addWidget(self._expand_lbl)
        self.set_expanded(bool(item.get("expanded", False)) if item.get("expandable") else False)

        txt = QtWidgets.QVBoxLayout()
        txt.setSpacing(1)
        txt.setContentsMargins(0, 0, 0, 0)
        txt.setAlignment(QtCore.Qt.AlignVCenter)

        self._name_lbl = _WrapLabel(item["label"])
        self._name_lbl.setStyleSheet(f"color:{theme.TEXT}; font-size:14px; font-weight:bold;")
        self._name_lbl.setMinimumWidth(0)
        txt.addWidget(self._name_lbl)

        zone_name = geo_orbs.REGION_NAMES.get(item["zone"], item["zone"])
        kind_word = ("Secret Orb" if item["kind"] == "orb"
                     else "Gold Orb" if item["kind"] == "gold_orb"
                     else "Chest")
        dist = item.get("dist")
        dist_txt = f" · {dist:.0f} m" if dist is not None else ""
        sub = f"{zone_name} · {kind_word}{dist_txt}"
        self._sub_lbl = _WrapLabel(sub)
        self._sub_lbl.setStyleSheet(f"color:{theme.MUTED}; font-size:12px;")
        self._sub_lbl.setMinimumWidth(0)
        txt.addWidget(self._sub_lbl)

        self._track_lbl = QtWidgets.QLabel("◈ TRACKING")
        self._track_lbl.setStyleSheet(f"color:{theme.ACCENT}; font-size:11px; font-weight:bold;")
        self._track_lbl.setVisible(False)
        txt.addWidget(self._track_lbl)
        lay.addLayout(txt, 1)

        self._save_btn = _make_track_button(
            lambda: self.save_track.emit(self.item))
        lay.addWidget(self._save_btn)
        self.setToolTip(f"{item['id']}\nRight-click to mark collected (hides it)")
        self.refresh_tracked()

    def refresh_tracked(self) -> None:
        """SAVED tracked rows: accent name + a '◈ TRACKING' row; the
        button reads Track/Untrack from the saved mark. Done rows never
        show tracked: the helpers refuse the mark and report it off."""
        on = self.ui._is_chest_orb_tracked(self.item)
        ptype = self.item.get("poi_type")
        self._track_lbl.setText(
            f"◈ TRACKING · {ptype}" if ptype and ptype != "unknown"
            else "◈ TRACKING")
        accent = self.ui.s.hud_accent or theme.ACCENT
        self._track_lbl.setStyleSheet(f"color:{accent}; font-size:11px; font-weight:bold;")
        self._track_lbl.setVisible(on)
        self._name_lbl.setStyleSheet(
            f"color:{accent}; font-size:14px; font-weight:bold;" if on
            else f"color:{theme.TEXT}; font-size:14px; font-weight:bold;")
        self._save_btn.setText("Untrack" if on else "Track")

    def set_expanded(self, on: bool) -> None:
        """The expand arrow: "▾" expanded, "▸" collapsed, blank on a
        plain row (no grouped children)."""
        if self.item.get("expandable"):
            self._expand_lbl.setText("▾" if on else "▸")
        else:
            self._expand_lbl.setText("")

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton:
            self.pick.emit(self.item)
        elif e.button() == QtCore.Qt.RightButton:
            if e.modifiers() & QtCore.Qt.ControlModifier:
                # Ctrl+right-click belongs to the dev copy menu (copy_menu's
                # override): asking "which file draws this row?" must not also
                # mark the chest collected and make the row disappear.
                return
            # Record as collected in the attached profile -> row disappears.
            # A burst-orb child collects into its group (the tick prunes
            # it), never into the static done list under its instance id.
            if self._is_child:
                mark_child_done = getattr(self.ui, "_mark_child_done", None)
                if callable(mark_child_done):
                    mark_child_done(self.item)
            elif self.item.get("expandable"):
                return          # the group row is a container, not a place
            else:
                self.ui._mark_chest_orb_done(self.item)
        super().mousePressEvent(e)


def _dist_to(ui, pos: dict) -> float | None:
    """Ground distance from the player to a grouped child, or None when
    the player isn't located (the cell then shows no distance)."""
    model = getattr(ui, "model", None)
    if model is None:
        return None
    xyz_fn = getattr(model, "player_xyz", None)
    if not callable(xyz_fn):
        return None
    try:
        p = xyz_fn()
    except Exception:
        return None
    if not p:
        return None
    import math
    return math.hypot(pos["x"] - p[0], pos["y"] - p[1])


class ChestOrbListView(QtWidgets.QFrame):
    """Centered 2-column list of remaining chests + secret orbs, grouped by
    zone with count headers; spans the codex grid when the toggle is active."""

    def __init__(self, ui, parent=None):
        super().__init__(parent)
        self.ui = ui
        self.row_count = 0
        self._cells: list[ChestOrbListCell] = []
        self._child_cells: list[ChestOrbListCell] = []
        self._children_cells: dict[str, list[ChestOrbListCell]] = {}
        self._expandable_cells: dict[str, ChestOrbListCell] = {}

        grid = QtWidgets.QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(4)
        grid.setAlignment(QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop)

        # The view is split by kind: the 'Chests' toggle lists only chests,
        # 'Orbs' only secret orbs. Zone filter (All / zone-name keys) slices
        # whatever kind is active.
        kind = getattr(ui, "_codex_chest_orb_kind", lambda: None)()
        kinds = ({"chest"} if kind == "chests" else {"orb"} if kind == "orbs"
                 else {"chest", "orb"})
        zone = getattr(ui, "_dungeon_zone", "All") or "All"
        tracked_only = bool(getattr(ui, "_codex_tracked_only", False))
        try:
            items = [it for it in remaining_items(ui, kinds)
                     if zone == "All" or it["zone"] == zone]
        except Exception as exc:
            _log_list_fault("remaining_items", exc)
            items = []
        if tracked_only:
            items = [it for it in items if it.get("tracked")]
        items.sort(key=_sort_key)

        # Tracked-only toggle: state lives on the page (ui), so it
        # survives the rebuild this click triggers.
        self._tracked_only_btn = _tracked_only_button(ui, tracked_only)
        grid.addWidget(self._tracked_only_btn, 0, 0, 1, 2)

        # Expanded state lives on the ui (like the tracked-only toggle),
        # so it survives the rebuild a track click triggers. A chest with
        # attached children starts expanded unless the player collapsed
        # it by hand this session (`toggle_chest`).
        expanded = getattr(ui, "_codex_expanded_chests", None)
        if expanded is None:
            expanded = ui._codex_expanded_chests = set()
        for it in items:
            if it.get("expandable") and it["id"] not in expanded \
                    and it["id"] not in getattr(ui, "_codex_collapsed_chests", set()):
                expanded.add(it["id"])

        row = 1
        for ztag in (*codex.zone_region_ids(), "Other"):
            zi = [it for it in items if it["zone"] == ztag]
            if not zi:
                continue
            n_orb = sum(1 for it in zi if it["kind"] == "orb")
            n_chest = len(zi) - n_orb
            zname = geo_orbs.REGION_NAMES.get(ztag, "Other")
            counts = " · ".join(p for p in (f"{n_orb} orbs" if n_orb else "",
                                             f"{n_chest} chests" if n_chest else "") if p)
            header = QtWidgets.QLabel(f"{zname.upper()} — {counts}")
            header.setStyleSheet(f"color: {theme.ACCENT}; margin-top: 10px; margin-bottom: 4px; font-size: 13px;")
            grid.addWidget(header, row, 0, 1, 2)
            row += 1
            # A chest occupies its own line when it has grouped children
            # (expanded or not): the children stack indented under it.
            # Plain rows keep the compact 2-column flow.
            r = row
            col = 0
            for it in zi:
                if it.get("expandable"):
                    if col:
                        r += 1
                        col = 0
                    cell = ChestOrbListCell(ui, it)
                    cell.pick.connect(lambda _it, cid=it["id"]: self.toggle_chest(cid))
                    cell.save_track.connect(ui._toggle_chest_orb_saved_tracked)
                    cell._save_btn.hide()   # a group row expands; its orbs track
                    cell.set_expanded(it["id"] in expanded)
                    grid.addWidget(cell, r, 0, 1, 2, QtCore.Qt.AlignTop)
                    self._cells.append(cell)
                    self._expandable_cells[it["id"]] = cell
                    r += 1
                    self._children_cells.setdefault(it["id"], [])
                    if it["id"] in expanded:
                        for kid in it.get("children") or []:
                            child_item = {
                                "kind": "gold_orb", "id": kid["id"],
                                "label": kid["label"],
                                "x": kid["x"], "y": kid["y"], "z": kid["z"],
                                "zone": ztag, "tracked": False,
                                "poi_type": "chest_orb",
                                "dist": _dist_to(ui, kid),
                            }
                            ccell = ChestOrbListCell(ui, child_item)
                            ccell._is_child = True
                            ccell.pick.connect(ui._track_chest_orb)
                            ccell._save_btn.hide()   # a child tracks by tap, not a saved mark
                            # Indent: the child row spans the line with
                            # its contents pushed right, under the chest.
                            lay = ccell.layout()
                            if lay is not None:
                                m = lay.contentsMargins()
                                lay.setContentsMargins(m.left() + 36,
                                                       m.top(), m.right(),
                                                       m.bottom())
                            grid.addWidget(ccell, r, 0, 1, 2, QtCore.Qt.AlignTop)
                            self._child_cells.append(ccell)
                            self._children_cells[it["id"]].append(ccell)
                            r += 1
                else:
                    cell = ChestOrbListCell(ui, it)
                    cell.pick.connect(ui._track_chest_orb)
                    cell.save_track.connect(ui._toggle_chest_orb_saved_tracked)
                    grid.addWidget(cell, r, col, 1, 1, QtCore.Qt.AlignTop)
                    self._cells.append(cell)
                    col += 1
                    if col == 2:
                        r += 1
                        col = 0
            if col:
                r += 1
            row = r
        self.row_count = len(items)

        self._tr = getattr(getattr(ui, "overlay_mgr", None), "tracker", None)
        if self._tr is not None:
            self._tr.changed.connect(self.refresh_tracked)
        # The button flips the saved mark without touching the live
        # waypoint, so refresh the row labels straight from the cells.
        for cell in self._cells:
            cell.save_track.connect(lambda _it, c=cell: c.refresh_tracked())
        self.refresh_tracked()

    def refresh_tracked(self) -> None:
        if not self.isVisible():
            return
        for cell in self._cells:
            # Child rows have no saved mark (a tap tracks them live), so
            # their Track button/labels stay untouched.
            if not cell._is_child:
                cell.refresh_tracked()

    def toggle_chest(self, chest_id: str) -> None:
        # Dev log only: an expand-only tap changes no target, and the line
        # proves it (the old silent path looked like a tracked-row click).
        """Expand/collapse one chest's children (a row tap). The state is
        kept on the ui so a rebuild (a track click) preserves it; a chest
        the player collapses by hand stays collapsed in the session, so
        the auto-expand on attach never fights them."""
        expanded = getattr(self.ui, "_codex_expanded_chests", None)
        if expanded is None:
            expanded = self.ui._codex_expanded_chests = set()
        collapsed = getattr(self.ui, "_codex_collapsed_chests", None)
        if collapsed is None:
            collapsed = self.ui._codex_collapsed_chests = set()
        if chest_id in expanded:
            expanded.discard(chest_id)
            collapsed.add(chest_id)
        else:
            expanded.add(chest_id)
            collapsed.discard(chest_id)
        try:
            from .map_ui import _dev_track_log
            _tr = getattr(getattr(self.ui, "overlay_mgr", None), "tracker", None)
            _st = getattr(self.ui, "s", None)
            _dev_track_log(f"row={chest_id} what=chest target={getattr(_st, 'track_id', '') or '(none)'} live={bool(_tr and _tr.is_tracked('chest', getattr(_st, 'track_id', '')))} expand={'yes' if chest_id in expanded else 'no'} action=expand-only")
        except Exception:
            pass
        refresh = getattr(self.ui, "_refresh_codex_grid", None)
        if callable(refresh):
            try:
                refresh()
            except Exception:
                pass
