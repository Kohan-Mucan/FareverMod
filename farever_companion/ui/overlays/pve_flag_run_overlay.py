"""PVE Flag Run HUD for the PVE Flag Run event zone (Z4_Event / Snowflakes Realms).

A dedicated window, separate from the Dungeon HUD so dungeon/rift behaviour can
never change. It lists every player hero in the scene — both CTF teams, not
just the local party — grouped into RED TEAM / BLUE TEAM sections (with a NO
TEAM group in the event lobby), with their real name, class colour, distance /
bearing / height and per-session death count. Clicking a row points the shared
compass needle at that player.

It appears in the PVE Flag Run event zone when its Overlays card is on.
"""
from __future__ import annotations

import sys

from PySide6 import QtCore, QtWidgets

from .. import theme
from ..overlay_base import OverlayWindow, TrackerHostMixin
from ...config.store import dev_launch
from ...core import attributes, game_state
from ...data import units as udata
from .entity_rows import (_Section, _scroll_body, RowSpec, dist_text,
                          hud_view_phi, level_dz, side_bearing)

POLL_MS = 350

_TEAM_GROUPS = (
    ("red", "RED TEAM", theme.DANGER),
    ("blue", "BLUE TEAM", theme.BLUE),
    ("none", "NO TEAM", theme.MUTED),
)


class PveFlagRunOverlay(TrackerHostMixin, OverlayWindow):
    def __init__(self, model, settings, parent=None):
        super().__init__("PVE Flag Run", settings, geo_key="pve_flag_run", parent=parent)
        self._page_key = "settings:HUD's"
        self.titlebar.title.setText("PVE Flag Run")
        self.titlebar.title.setStyleSheet(
            f"color: {theme.TEXT}; font-weight: 800; font-size: 13px; "
            f"letter-spacing: 1px;")
        self.model = model
        self.s = settings
        self._tracker = None
        self._pve_flag_run_in_tick = False
        self._pve_flag_run_xyz = None
        self.reset_state()

        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        scroll, self._body = _scroll_body()
        self._scroll = scroll
        self.content.addWidget(scroll, 1)
        self._team_boxes = {
            key: _Section(title, col)
            for key, title, col in _TEAM_GROUPS
        }
        for box in self._team_boxes.values():
            box.hide()
            self._body.addWidget(box)
        self._bottom_spacer = QtWidgets.QSpacerItem(
            0, 6, QtWidgets.QSizePolicy.Minimum, QtWidgets.QSizePolicy.Fixed)
        self._body.addSpacerItem(self._bottom_spacer)
        self._body.addStretch(1)

        self.enable_resize_grip()
        self._base_w, self._base_h = max(
            280, min(700, int(getattr(self.s, "entity_width", 350)))), 420
        self.setMinimumWidth(260)
        self.setMaximumWidth(800)
        self.apply_scale(getattr(self.s, "entity_font_size", 15) / 14.0)
        self._last_h_config = None

        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(POLL_MS)

    def reset_state(self) -> None:
        """Clear zone-local state (selection, lists, death counters)."""
        self._sel = None
        self._pve_flag_run_players = []
        self._pve_flag_run_death_counts = {}
        self._pve_flag_run_prev_alive = {}

    @staticmethod
    def _hero_class(e) -> str:
        return (getattr(e, "hero_class", None)
                or udata.resolve_hero_class(getattr(e, "cls", None),
                                            getattr(e, "unit_id", None))
                or "Hero")

    def _tick(self):
        if not self.isVisible():
            return
        if getattr(self, "_pve_flag_run_in_tick", False):
            return
        self._pve_flag_run_in_tick = True
        try:
            if self.model is None:
                return
            if game_state.in_pve_flag_run_zone(self.model):
                self._refresh()
            else:
                self._clear_lists()
        except Exception as e:
            print(f"[PveFlagRunOverlay Error] {e}", file=sys.stderr, flush=True)
            import traceback
            traceback.print_exc(file=sys.stderr)
            sys.stderr.flush()
        finally:
            self._pve_flag_run_in_tick = False

    def _clear_lists(self):
        self._pve_flag_run_players = []
        for box in getattr(self, "_team_boxes", {}).values():
            box.hide()
        self._check_auto_height()

    def _refresh(self):
        model = self.model
        xyz = model.player_xyz()
        if xyz is None:
            return
        self._pve_flag_run_xyz = xyz
        try:
            # n=None: the PVE Flag Run zone has no player cap.
            players = list(model.nearest_group_members(
                xyz, None, 0, use_2d=True))
            # Keep only heroes actually in this PVE Flag Run event zone/layer; loaded
            # heroes from other zones must not leak into the PVE Flag Run list.
            players = [(e, d) for e, d in players
                       if model.hero_in_pve_flag_run_zone(getattr(e, "addr", None))]
        except Exception:
            players = []
        pa = getattr(model, "player_addr", 0) or 0
        if pa:
            try:
                units = model.units()
            except Exception:
                units = []
            me = next((e for e in units
                       if getattr(e, "is_hero", False)
                       and getattr(e, "addr", None) == pa
                       and not udata.is_codex_unit(getattr(e, "unit_id", None))),
                      None)
            if me is not None:
                players.insert(0, (me, 0.0))
        self._pve_flag_run_players = players

        counts = getattr(self, "_pve_flag_run_death_counts", {})
        prev = getattr(self, "_pve_flag_run_prev_alive", {})
        for e, _d in players:
            addr = getattr(e, "addr", None)
            if not addr:
                continue
            try:
                hp = attributes.health(model.hl, e.addr)
            except Exception:
                continue
            if hp is None:
                continue
            alive = hp > 0
            if prev.get(addr) is True and not alive:
                counts[addr] = counts.get(addr, 0) + 1
            prev[addr] = alive
        self._pve_flag_run_death_counts = counts
        self._pve_flag_run_prev_alive = prev

        self._render_players()
        self._check_auto_height()

    def _view(self):
        xyz = getattr(self, "_pve_flag_run_xyz", None)
        return (((xyz[0], xyz[1], xyz[2]) if xyz else (None, None, None))
                + (hud_view_phi(self, xyz),))

    def _render_players(self):
        boxes = getattr(self, "_team_boxes", {})
        if not self._pve_flag_run_players:
            for box in boxes.values():
                box.hide()
            return
        isz = round(self.s.icon_size * self._scale)
        px, py, pz, phi = self._view()
        pa = getattr(self.model, "player_addr", 0) or 0
        deaths = getattr(self, "_pve_flag_run_death_counts", {})
        grouped = {key: [] for key, _title, _col in _TEAM_GROUPS}
        for e, d in self._pve_flag_run_players:
            addr = getattr(e, "addr", None)
            is_me = bool(addr and pa and addr == pa)
            pname = None
            if addr:
                try:
                    pname = self.model.player_name(addr)
                except Exception:
                    pname = None
            if is_me:
                name = f"{pname or 'You'} (You)"
            else:
                name = (pname or self.model.hero_display_name(e)
                        or self._hero_class(e))
            n_dead = deaths.get(addr, 0)
            if n_dead:
                name += f" ☠{n_dead}"
            col = theme.HERO.get(self._hero_class(e).lower(), theme.TEXT)
            key = ("player", addr)
            unit_id = getattr(e, "unit_id", None)
            tracked = (addr is not None and dev_launch()
                       and self._is_tracked_instance("hero", unit_id, addr))
            team = None
            if addr:
                try:
                    team = self.model.hero_team(addr)
                except Exception:
                    team = None
            tkey = str(team or "").lower()
            if tkey not in ("red", "blue"):
                tkey = "none"
            sub_parts = []
            if tracked:
                sub_parts.append("◈ TRACKING")
            grouped[tkey].append((RowSpec(
                None, None, col, name, col,
                sub=" · ".join(sub_parts),
                value=dist_text(d,
                                side_bearing(phi, px, py,
                                             getattr(e, "x", None),
                                             getattr(e, "y", None))),
                level_dz=level_dz(getattr(e, "z", None), pz),
                bold=tracked, highlight=tracked,
                ui_icon="player",
                cb=(lambda u=unit_id, a=addr: self._pve_flag_run_select(u, a))
                if addr is not None else None,
                key=key), addr))
        for tkey, title, _col in _TEAM_GROUPS:
            box = boxes.get(tkey)
            if box is None:
                continue
            entries = grouped.get(tkey) or []
            if not entries:
                box.hide()
                continue
            box.show()
            box.fill([sp for sp, _a in entries], isz)
            dead = sum(deaths.get(a, 0) for _sp, a in entries)
            hdr = f"{title} · {len(entries)}" + (f" · ☠{dead}" if dead else "")
            box.header.set_text(hdr)

    def _pve_flag_run_select(self, unit_id, addr):
        # Tracking a player is a developer aid: a packaged build never
        # starts or stops tracking from this HUD.
        if not addr or not unit_id or self._tracker is None or not dev_launch():
            return
        self._pve_flag_run_in_tick = True
        try:
            if self._is_tracked_instance("hero", unit_id, addr):
                self._tracker.clear(reason="pve_flag_run-hud")
            else:
                self._tracker.track("hero", unit_id, addr=addr)
        finally:
            self._pve_flag_run_in_tick = False
        self._tick()

    def _check_auto_height(self):
        bottom_pad = max(3, round(6 * self._scale))
        if hasattr(self, "_bottom_spacer"):
            self._bottom_spacer.changeSize(
                0, bottom_pad, QtWidgets.QSizePolicy.Minimum,
                QtWidgets.QSizePolicy.Fixed)
        self._body.invalidate()
        player_count = len(getattr(self, "_pve_flag_run_players", []) or [])
        visible_groups = sum(
            1 for b in getattr(self, "_team_boxes", {}).values()
            if b.isVisible())
        curr = (player_count, visible_groups,
                getattr(self.s, "icon_size", 20),
                getattr(self.s, "entity_font_size", 14),
                getattr(self.s, "entity_width", 350),
                getattr(self.s, "hud_row_markers", None))
        if curr != getattr(self, "_last_h_config", None):
            self._last_h_config = curr
            fsize = getattr(self.s, "entity_font_size", 14)
            new_scale = fsize / 14.0
            if abs(new_scale - self._scale) > 0.005:
                self._base_w = max(280, min(700, int(
                    getattr(self.s, "entity_width", 350))))
                self.apply_scale(new_scale)
            QtCore.QTimer.singleShot(0, self._do_auto_height)

    def _ingame_height(self) -> int:
        try:
            body = getattr(self, "_body", None)
            if body is None:
                return 0
            screen = QtWidgets.QApplication.primaryScreen()
            screen_h = screen.availableGeometry().height() if screen else 900
            return max(60, min(body.sizeHint().height() + 50, screen_h - 40))
        except (RuntimeError, AttributeError):
            return 0

    def _do_auto_height(self):
        try:
            if not hasattr(self, "_body") or self._body is None:
                return
            target_h = self._ingame_height()
            if target_h and target_h != self.height():
                self._base_h = target_h
                self.resize(self.width(), target_h)
        except (RuntimeError, AttributeError):
            pass

    def closeEvent(self, e):
        self._timer.stop()
        super().closeEvent(e)


__all__ = ["PveFlagRunOverlay"]
