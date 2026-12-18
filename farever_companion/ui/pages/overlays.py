from __future__ import annotations

from PySide6 import QtCore, QtWidgets
from .. import theme
from ...config import dev_launch
from ...data import icons
from .. import components as C
from ..overlay_manager import dev_scanner_available

class OverlaysPageMixin:
    #: Shown inside the DPS HUD / Test Dummy HUD cards when that window is on
    #: while DPS capture is off: the short state, then a "settings" link. It
    #: sits on the card's Borderless/Transparent row, not on a row of its own.
    _CAPTURE_OFF_NOTE = "DPS capture is off —"

    def _open_dps_settings(self) -> None:
        """Jump to the page that turns capture back on (Settings → DPS)."""
        nav = getattr(self, "_select_nav", None)
        if callable(nav):
            nav("settings:DPS")

    def _overlay_window_open(self, key: str) -> bool:
        """Same truth the cards' switch is painted from: manager, then intent."""
        try:
            if self.overlay_mgr.overlays.get(key) is not None:
                return True
        except Exception:
            pass
        return bool(getattr(self.s, f"open_overlay_{key}", False))

    def _capture_is_off(self) -> bool:
        mode = str(getattr(self.s, "dps_mode", "proxy") or "proxy").lower()
        return mode == "off"

    def _refresh_overlay_capture_notes(self) -> None:
        """Show the capture-off hint under a combat window only while BOTH
        conditions hold: the window is on and no engine is recording. A window
        that is off has nothing to warn about, and a session with capture on
        shows nothing at all."""
        off = self._capture_is_off()
        for key, note in (getattr(self, "_overlay_capture_notes", None) or {}).items():
            try:
                note.setVisible(bool(off and self._overlay_window_open(key)))
            except Exception:
                pass   # page evicted/teardown: nothing to paint

    def _on_overlay_open_toggled(self, key: str, on: bool) -> None:
        req = getattr(self, "_request_overlay", None)
        if callable(req):
            req(key, on)
        else:
            self.overlay_mgr.request(key, on)
        self._refresh_overlay_capture_notes()

    def _page_overlays(self):
        page, v = self._page_container()

        # --- Section 1: ACTIVE OVERLAYS (2-column tactical grid) ---
        v.addWidget(C.SectionHeader("Active Overlays & Radars"))
        v.addSpacing(2)

        cards = QtWidgets.QGridLayout()
        cards.setSpacing(12)
        specs = [
            ("entity", "layers", "Entity HUD",
             "Nearby enemies, chests, companions, orbs & tactical sensors.",
             self.s.entity_bare, getattr(self.s, "entity_transparent", False), True, True),
            ("dungeon", "swords", "Dungeon HUD",
             "Instanced dungeon & rift radar: bosses, clones, loot and party.",
             self.s.dungeon_bare, getattr(self.s, "dungeon_transparent", False), True, True),
            ("map", "map", "Minimap Radar",
             "Real-time top-down POI radar of chests, foes, and gatherables.",
             self.s.minimap_bare, getattr(self.s, "minimap_transparent", False), True, True),
            ("speedrun", "timer", "Run Timer",
             "Dungeon run timer with a boss split. Automatic in dungeons and "
             "rifts: RUN starts on zone-in, BOSS on the fight's first damage, "
             "and both stop on the kill. The kill log is on the PB History "
             "page.",
             self.s.speedrun_bare, getattr(self.s, "speedrun_transparent", False), True, True),
            ("dps", "activity", "DPS HUD",
             "Real-time ranked damage meters and group DPS — dungeons and "
             "rifts, or everywhere with Instances Only off.",
             getattr(self.s, "dps_bare", False), getattr(self.s, "dps_transparent", False), True, True),
            ("dummy", "target-dummy", "Test Dummy HUD",
             "The dummy test: Stop / Start, DPS, healing and damage taken, "
             "per-skill numbers, vs-last-test and dummy health bars. Auto-shows "
             "while a training dummy is in range (Settings > DPS > Test Dummy).",
             getattr(self.s, "dummy_bare", False), getattr(self.s, "dummy_transparent", False), True, True),
            ("pve_flag_run", "activity", "PVE Flag Run HUD",
             "Event PVE Flag Run roster: every Red and Blue player, deaths "
             "and flag carrier. Shows only in the PVE Flag Run event zone.",
             False, False, False, False),
            ("compass", "crosshair", "Compass Needle",
             "Accent ring on minimap + 3D pointer overlay.",
             False, False, False, False),
            # git-ignored dev tool; the card only appears when
            # ai/workspace/dev_scanner/ exists on this machine
            *([("devscanner", "terminal", "Dev Scanner",
               "All-in-one scanner: units, aggro, elements, player, offsets, "
               "loot watch, full dump. Always visible.", False, False, False, False)]
              if dev_scanner_available() else []),
        ]

        # Soft capture-off notes under the two combat windows (see
        # _refresh_overlay_capture_notes): a HUD can be switched on while DPS
        # capture is off, and it would then sit on screen showing nothing.
        self._overlay_capture_notes = {}

        for i, spec in enumerate(specs):
            key, icon, t, d, bare, trans, has_bare, has_trans = spec
            card = C.OverlayCard(icon, t, d,
                                 bare_checked=bare, has_bare=has_bare,
                                 transparent_checked=trans, has_transparent=has_trans)
            if key == "compass":
                card.toggled.connect(self._set_show_compass)
                card.set_checked_silent(self.s.show_compass)
                self.compass_toggle = card
                if dev_launch():
                    # Developer aid (Run.bat / run-log.bat): the minimap's
                    # dashed track line, on the compass needle. Added in a
                    # source run only, so a release build never grows the pill.
                    line_btn = QtWidgets.QPushButton("Track Line")
                    line_btn.setCheckable(True)
                    line_btn.setChecked(bool(getattr(self.s, "compass_track_line", False)))
                    line_btn.setCursor(QtCore.Qt.PointingHandCursor)
                    line_btn.setFixedHeight(24)
                    line_btn.setStyleSheet(
                        "QPushButton {"
                        f" background: transparent; border: 1px solid {theme.BORDER};"
                        f" border-radius: 4px; padding: 3px 8px; color: {theme.MUTED};"
                        " font-size: 11px; font-weight: 600; }"
                        f" QPushButton:hover {{ color: {theme.TEXT}; }}"
                        f" QPushButton:checked {{ color: {theme.TEXT};"
                        f" border-color: {theme.ACCENT}; }}")
                    line_btn.toggled.connect(self._set_compass_track_line)
                    if not card.add_option_widget(line_btn):
                        card.layout().addWidget(line_btn, 0, QtCore.Qt.AlignRight)
                    self.compass_line_toggle = line_btn
            else:
                card.toggled.connect(
                    lambda on, k=key: self._on_overlay_open_toggled(k, on))
                if has_bare:
                    card.bareToggled.connect(lambda on, k=key: self._set_bare(k, on))
                if has_trans:
                    card.transparentToggled.connect(lambda on, k=key: self._set_transparent(k, on))
                init_checked = bool(self.overlay_mgr.overlays.get(key) is not None) or bool(getattr(self.s, f"open_overlay_{key}", False))
                card.set_checked_silent(init_checked)
                if key == "pve_flag_run" and dev_launch():
                    # Developer aid (source run only): the PVE Flag Run map
                    # toggle sits inside the HUD card, like Track Line on the
                    # Compass card, so a release build has no map card/pill.
                    map_btn = QtWidgets.QPushButton("PVE Flag Run")
                    map_btn.setCheckable(True)
                    map_btn.setCursor(QtCore.Qt.PointingHandCursor)
                    map_btn.setFixedHeight(24)
                    map_btn.setToolTip("Show the PVE Flag Run map overlay")
                    map_btn.setStyleSheet(
                        "QPushButton {"
                        f" background: transparent; border: 1px solid {theme.BORDER};"
                        f" border-radius: 4px; padding: 3px 8px; color: {theme.MUTED};"
                        " font-size: 11px; font-weight: 600; }"
                        f" QPushButton:hover {{ color: {theme.TEXT}; }}"
                        f" QPushButton:checked {{ color: {theme.TEXT};"
                        f" border-color: {theme.ACCENT}; }}")
                    map_init = (bool(self.overlay_mgr.overlays.get("pve_flag_run_map") is not None)
                                or bool(getattr(self.s, "open_overlay_pve_flag_run_map", False)))

                    def _map_silent(on: bool, b=map_btn) -> None:
                        b.blockSignals(True)
                        b.setChecked(bool(on))
                        b.blockSignals(False)

                    map_btn.set_checked_silent = _map_silent
                    _map_silent(map_init)
                    map_btn.toggled.connect(
                        lambda on: self._on_overlay_open_toggled("pve_flag_run_map", on))
                    if not card.add_option_widget(map_btn):
                        card.layout().addWidget(map_btn, 0, QtCore.Qt.AlignRight)
                    self._register_card("pve_flag_run_map", map_btn)
            
            self._register_card(key, card)
            if key in ("dps", "dummy"):
                # The hint lives INSIDE the card, under its own description:
                # it is about that window, so it belongs to that card and not
                # to the page. One short sentence + a link to the page that
                # turns capture back on.
                cap_row = QtWidgets.QWidget()
                cl = QtWidgets.QHBoxLayout(cap_row)
                cl.setContentsMargins(0, 0, 0, 0)
                cl.setSpacing(4)
                note = QtWidgets.QLabel(self._CAPTURE_OFF_NOTE)
                note.setWordWrap(False)
                # Amber and small: information, not an error. Red is reserved
                # for things the reader has to fix right now.
                note.setStyleSheet(
                    f"font-size: 11px; font-weight: 600; color: #FBBF24;")
                link = QtWidgets.QPushButton("settings")
                link.setCursor(QtCore.Qt.PointingHandCursor)
                link.setStyleSheet(
                    f"QPushButton {{ background: transparent; border: none; "
                    f"color: {theme.ACCENT}; font-weight: 700; font-size: 11px; "
                    f"padding: 0; }} "
                    f"QPushButton:hover {{ text-decoration: underline; }}")
                link.clicked.connect(self._open_dps_settings)
                cl.addWidget(note, 0, QtCore.Qt.AlignVCenter)
                cl.addWidget(link, 0, QtCore.Qt.AlignVCenter)
                cap_row.setVisible(False)
                # Same line as Borderless / Transparent; fall back to the card's
                # own layout if a future card has no chrome pills.
                if not card.add_option_widget(cap_row):
                    card.layout().addWidget(cap_row)
                self._overlay_capture_notes[key] = cap_row
            cards.addWidget(card, i // 3, i % 3)

        self._refresh_overlay_capture_notes()
        v.addLayout(cards)
        v.addSpacing(14)

        # --- Section 2: BEHAVIOR & APPEARANCE CARDS (2 side-by-side modules) ---
        bot_row = QtWidgets.QHBoxLayout()
        bot_row.setSpacing(12)
        bot_row.setAlignment(QtCore.Qt.AlignTop)

        # Left Module: BEHAVIOR & AUTOMATION
        beh_card = QtWidgets.QFrame()
        beh_card.setObjectName("OverlayCardFrame")
        beh_card.setStyleSheet(
            f"QFrame#OverlayCardFrame {{ background-color: {theme.PANEL}; "
            f"border: 1px solid {theme.BORDER}; border-radius: 6px; }}")
        beh_lay = QtWidgets.QVBoxLayout(beh_card)
        beh_lay.setContentsMargins(14, 12, 14, 14)
        beh_lay.setSpacing(10)

        beh_hdr = QtWidgets.QHBoxLayout()
        beh_hdr.setSpacing(8)
        beh_ico = QtWidgets.QLabel()
        beh_ico.setFixedSize(20, 20)
        beh_ico.setPixmap(icons.ui_icon("settings", theme.ACCENT, 20))
        beh_hdr.addWidget(beh_ico, 0, QtCore.Qt.AlignVCenter)
        beh_hdr.addWidget(C.SectionHeader("Behavior & Automation"), 1, QtCore.Qt.AlignVCenter)
        beh_lay.addLayout(beh_hdr)

        div1 = QtWidgets.QFrame()
        div1.setFixedHeight(1)
        div1.setStyleSheet(f"background:{theme.BORDER};border:none;")
        beh_lay.addWidget(div1)

        beh_items = [
            ("lock_overlays", "Lock (Click-through)", self.s.lock_overlays, self._set_lock),
            ("combat_click_through", "Auto-Lock in Combat", self.s.combat_click_through, self._set_combat_click_through),
            ("auto_hide_menus", "Auto-Hide in Menus", self.s.auto_hide_menus, self._set_auto_hide_menus),
        ]
        beh_grid = C.SegmentedGrid(beh_items, cols=3)
        beh_lay.addWidget(beh_grid)
        self.lock_toggle = beh_grid.btn("lock_overlays")
        self.combat_toggle = beh_grid.btn("combat_click_through")
        self.hide_toggle = beh_grid.btn("auto_hide_menus")

        # Mouse Snapping Row
        snap_lbl = QtWidgets.QLabel("MOUSE CENTERING (GAME SCREEN)")
        snap_lbl.setStyleSheet(
            f"font-family:'{theme.MONO_FONT}','Consolas',monospace;font-size:10px;"
            f"font-weight:700;letter-spacing:1px;color:{theme.ACCENT};background:transparent;")
        beh_lay.addWidget(snap_lbl)

        curr_snap = "Off"
        if self.s.snap_mouse_to_player:
            curr_snap = f"{self.s.mouse_snap_rate}ms"
        if curr_snap not in ("Off", "500ms", "250ms", "100ms"):
            curr_snap = "Off"

        def _on_snap_change(val: str) -> None:
            if val == "Off":
                self._set("snap_mouse_to_player", False)
                self.overlay_mgr.log.emit("Mouse snapping disabled.")
            else:
                rate = int(val.replace("ms", ""))
                self._set("snap_mouse_to_player", True)
                self._set("mouse_snap_rate", rate)
                self.overlay_mgr.log.emit(f"Mouse snapping ENABLED at {rate}ms rate.")
            self.overlay_mgr.update_combat_timer_rate()

        snap_seg = C.SegmentedControl(["Off", "500ms", "250ms", "100ms"], current=curr_snap)
        snap_seg.currentChanged.connect(_on_snap_change)
        self._snap_seg = snap_seg
        beh_lay.addWidget(snap_seg)
        bot_row.addWidget(beh_card, 1)

        # Right Module: APPEARANCE & STYLING
        app_card = QtWidgets.QFrame()
        app_card.setObjectName("OverlayCardFrame")
        app_card.setStyleSheet(
            f"QFrame#OverlayCardFrame {{ background-color: {theme.PANEL}; "
            f"border: 1px solid {theme.BORDER}; border-radius: 6px; }}")
        app_lay = QtWidgets.QVBoxLayout(app_card)
        app_lay.setContentsMargins(14, 12, 14, 14)
        app_lay.setSpacing(10)

        app_hdr = QtWidgets.QHBoxLayout()
        app_hdr.setSpacing(8)
        app_ico = QtWidgets.QLabel()
        app_ico.setFixedSize(20, 20)
        app_ico.setPixmap(icons.ui_icon("layout", theme.ACCENT, 20))
        app_hdr.addWidget(app_ico, 0, QtCore.Qt.AlignVCenter)
        app_hdr.addWidget(C.SectionHeader("Global Appearance"), 1, QtCore.Qt.AlignVCenter)
        app_lay.addLayout(app_hdr)

        div2 = QtWidgets.QFrame()
        div2.setFixedHeight(1)
        div2.setStyleSheet(f"background:{theme.BORDER};border:none;")
        app_lay.addWidget(div2)

        op = C.SliderRow("Overlay Opacity", 30, 100, int(self.s.opacity * 100),
                         lambda x: f"{x}%", default_val=90)
        op.valueChanged.connect(self._set_opacity)
        app_lay.addWidget(op)

        hl = C.ColorSwatch(self.s.hud_accent)
        hl.changed.connect(self._set_accent)
        app_lay.addWidget(C.Field("Highlight Accent Color", hl))
        bot_row.addWidget(app_card, 1)

        v.addLayout(bot_row)
        v.addStretch(1)
        return page

    def _set_bare(self, key: str, on: bool) -> None:
        attr = f"{key}_bare"
        self._set(attr, on)
        ov = self.overlay_mgr.overlays.get(key)
        if ov is not None and hasattr(ov, "set_bare"):
            ov.set_bare(on)

    def _set_transparent(self, key: str, on: bool) -> None:
        attr = f"{key}_transparent"
        self._set(attr, on)
        ov = self.overlay_mgr.overlays.get(key)
        if ov is not None and hasattr(ov, "set_transparent"):
            ov.set_transparent(on)

    def _set_lock(self, on):
        self.overlay_mgr.set_lock(on)


    def _set_auto_hide_menus(self, on: bool) -> None:
        self._set("auto_hide_menus", on)
        if not on:
            for key, ov in list(self.overlay_mgr.overlays.items()):
                if ov is not None and getattr(ov, "_auto_hidden", False):
                    ov.show()
                    ov._auto_hidden = False
            needle = self.overlay_mgr.tracker._needle
            if needle is not None and getattr(needle, "_auto_hidden", False):
                needle.show()
                needle._auto_hidden = False

    def _set_combat_click_through(self, on: bool) -> None:
        self._set("combat_click_through", on)
        self.overlay_mgr.set_combat_click_through(on)

    def _set_show_compass(self, on: bool) -> None:
        self._set("show_compass", on)
        tracker = self.overlay_mgr.tracker
        if on:
            if tracker.model is not None and tracker.s.track_kind and tracker.s.track_id:
                tracker._start()
        else:
            tracker.clear(reason="overlay-off")
        
        # Synchronize toggles on both pages if loaded
        for t in (getattr(self, "compass_toggle", None), getattr(self, "entity_compass_toggle", None)):
            if t is not None and t.isChecked() != on:
                t.blockSignals(True)
                t.setChecked(on)
                t.blockSignals(False)

    def _set_compass_track_line(self, on: bool) -> None:
        """Developer cue: the minimap's dashed track line, on the needle.

        The setting is the whole switch - `TrackController._tick_projected`
        reads it each tick and `NeedleOverlay` asks `dev_launch()` before it
        paints, so a release build keeps the line out.
        """
        self._set("compass_track_line", on)
        tracker = getattr(self.overlay_mgr, "tracker", None)
        needle = getattr(tracker, "_needle", None)
        if needle is not None:
            needle.update()

    def _set_overlay_cards_enabled(self, on: bool):
        self.overlay_mgr.set_cards_enabled(on)
        # Post-locate restore is owned by overlay_mgr.on_located (staggered,
        # one overlay per tick). This handler used to open every enabled HUD
        # synchronously here — the all-at-once burst + locate-tick jank — so
        # it must not request anything itself. Dungeon gating stays intact:
        # on_located builds it hidden in the overworld (request()'s
        # instance-only show-gate, read from the placement table) and the
        # visibility loop surfaces it on zone-in.
