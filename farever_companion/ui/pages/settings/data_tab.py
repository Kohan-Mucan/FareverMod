"""Settings module: the Data tab - read and export the profile database.

Each character's profile lives in one SQLite file (`profile_<name>.db`).
This tab is the in-app way to read it: one row per item (kind, name,
state, type, zone) plus the record rows (dps/speedrun bests). A text
export writes the
same rows to a plain file you can open anywhere.

Read-only, one character at a time. Every read opens the profile file
read-only (`mode=ro`), reads one bounded page (100 rows), and closes
the connection before the next step - it never takes a write lock,
never sets up schema, never migrates, and keeps no connection open
after the tab closes or the character changes. If the file is busy
(the game is saving), the read backs off at once, the tab shows a
short message, and the file is left exactly as it is.
"""

from functools import lru_cache

from ._shared import *  # noqa: F401,F403


@lru_cache(maxsize=1)
def _data_zone_meta():
    """(zone names, zone order) - static game data, built once."""
    try:
        from ....data import codex as _codex
        return _codex.region_names(), list(_codex.zone_region_ids()) + ["Other"]
    except Exception:
        return {}, ["Z1", "Z2", "Z3", "Z4", "Other"]


class SettingsDataMixin:
    """The Data tab: profile database viewer + text export."""

    def _tab_data(self):
        page, v = self._tab_page()
        v.addWidget(C.SectionHeader("Character Data", tag="PROFILE DATABASE"))

        note = QtWidgets.QLabel(
            "One database file per character. A save changes one row only. "
            "This view reads the rows directly, grouped by zone.")
        note.setWordWrap(True)
        note.setStyleSheet(
            f"font-size: 12px; color: {theme.MUTED}; background: transparent;")
        v.addWidget(note)

        # Character picker: the current character first, then every other
        # profile database found in the data folder.
        from ....config import profdb
        profiles = self._data_tab_profiles()
        self._data_profile_combo = QtWidgets.QComboBox()
        self._data_profile_combo.addItems(profiles)
        self._data_profile_combo.currentTextChanged.connect(
            lambda _t: self._refresh_data_tab())
        v.addWidget(self._data_profile_combo)

        self._data_summary = QtWidgets.QLabel("")
        self._data_summary.setWordWrap(True)
        self._data_summary.setStyleSheet(
            f"font-size: 12px; color: {theme.TEXT}; background: transparent;")
        v.addWidget(self._data_summary)

        # Type filter: narrows the rows to one POI type (chest, orb,
        # beacon...) - the poi_done list itself stays one merged list
        # in storage-backed readers, this only filters the view.
        self._data_type_combo = QtWidgets.QComboBox()
        self._data_type_combo.addItem("All types")
        self._data_type_combo.currentTextChanged.connect(
            lambda _t: self._refresh_data_tab())
        v.addWidget(self._data_type_combo)

        # State filter: done work and tracked work apart - tracked rows
        # are saved to-dos, not completions.
        self._data_state_combo = QtWidgets.QComboBox()
        self._data_state_combo.addItems(
            ["All states", "done", "tracked"])
        self._data_state_combo.currentTextChanged.connect(
            lambda _t: self._refresh_data_tab())
        v.addWidget(self._data_state_combo)

        # Zone filter: narrows the rows to one zone (Z1..Z4), so the
        # list never has to show every zone at once.
        self._data_zone_combo = QtWidgets.QComboBox()
        self._data_zone_combo.addItem("All zones", "")
        self._data_zone_combo.currentTextChanged.connect(
            lambda _t: self._refresh_data_tab())
        v.addWidget(self._data_zone_combo)

        self._data_table = QtWidgets.QTableWidget(0, 5)
        self._data_table.setHorizontalHeaderLabels(
            ["Kind", "Item", "State", "Type", "Zone"])
        self._data_table.horizontalHeader().setStretchLastSection(False)
        self._data_table.horizontalHeader().setSectionResizeMode(
            0, QtWidgets.QHeaderView.ResizeToContents)
        self._data_table.horizontalHeader().setSectionResizeMode(
            1, QtWidgets.QHeaderView.Stretch)
        self._data_table.horizontalHeader().setSectionResizeMode(
            2, QtWidgets.QHeaderView.ResizeToContents)
        self._data_table.horizontalHeader().setSectionResizeMode(
            3, QtWidgets.QHeaderView.ResizeToContents)
        self._data_table.horizontalHeader().setSectionResizeMode(
            4, QtWidgets.QHeaderView.ResizeToContents)
        self._data_table.setEditTriggers(
            QtWidgets.QAbstractItemView.NoEditTriggers)
        self._data_table.verticalHeader().setVisible(False)
        # More rows land only on scroll-to-end or this button: one page
        # is 100 rows (profdb.DATA_TAB_PAGE_ROWS).
        self._data_table.verticalScrollBar().valueChanged.connect(
            lambda val: self._data_maybe_more(val))
        v.addWidget(self._data_table, 1)

        self._data_more_btn = QtWidgets.QPushButton("Show more rows")
        self._data_more_btn.clicked.connect(
            lambda: self._data_load_more())
        v.addWidget(self._data_more_btn)

        export_btn = QtWidgets.QPushButton("Export as text file")
        export_btn.clicked.connect(self._on_data_export)
        v.addWidget(export_btn)

        self._refresh_data_tab()
        # Leaving the tab (or the page being torn down) drops the read
        # state at once. No connection is ever kept between reads - this
        # only forgets the cached page and counters, so nothing about
        # one character can bleed into the next.
        try:
            page.destroyed.connect(lambda *_a: self._data_close_reads())
        except Exception:
            pass
        return page

    def _data_close_reads(self) -> None:
        """Forget the Data tab's read state (cached rows, counts).

        Reads open one read-only connection, read one page, and close
        it inside profdb - there is no connection to close here. This
        drops the in-memory page cache so a closed tab or a character
        change can never carry another character's rows."""
        cache = getattr(self, "_data_cache", None)
        if isinstance(cache, dict):
            cache.clear()
        self._data_shown = 0
        self._data_total = 0
        self._data_profile_open = ""

    def _data_current_profile(self) -> str:
        """The character now in the game, from the cached profile."""
        try:
            cached = getattr(self.model, "_last_profile", None)
            if cached:
                return cached
            return self.model.player_profile() or ""
        except Exception:
            return ""

    def _data_sync_to_current(self) -> None:
        """Select the current character in the picker when it can be
        named - the tab opens on the character now in the game, not a
        stale one."""
        combo = getattr(self, "_data_profile_combo", None)
        if combo is None:
            return
        current = self._data_current_profile()
        if not current:
            return
        if combo.findText(current) < 0:
            blocked = combo.blockSignals(True)
            try:
                combo.addItem(current)
            finally:
                combo.blockSignals(blocked)
        if combo.currentText() != current:
            combo.setCurrentText(current)

    def _data_tab_profiles(self) -> list[str]:
        """Profile names with a database (or a legacy file not migrated
        yet), current character first."""
        from ....config import config_dir, profdb
        names: set[str] = set()
        try:
            cdir = config_dir()
            for p in cdir.glob("profile_*.db"):
                if p.name != "profile_default.db":
                    names.add(p.stem[len("profile_"):])
            for p in cdir.glob("progress_*.json"):
                if p.name != "progress_default.json":
                    names.add(p.stem[len("progress_"):])
        except Exception:
            pass
        current = self._data_current_profile()
        if current:
            names.add(current)
        ordered = ([current] if current in names else []) + \
            sorted(n for n in names if n != current)
        return ordered or [""]

    def _data_load_more(self, keep_profile: bool = False) -> None:
        """Show the next 100 rows (scroll-to-end or "Show more rows")."""
        shown = int(getattr(self, "_data_shown", 0) or 0)
        total = int(getattr(self, "_data_total", 0) or 0)
        if total and shown >= total:
            return
        self._refresh_data_tab(extra=shown, keep_profile=True)

    def _data_maybe_more(self, value: int) -> None:
        """Scroll near the end -> load the next page (once per page)."""
        table = getattr(self, "_data_table", None)
        if table is None:
            return
        bar = table.verticalScrollBar()
        if bar.maximum() <= 0 or value < bar.maximum() - 20:
            return
        self._data_load_more()

    def _refresh_data_tab(self, extra: int = 0, keep_profile: bool = False) -> None:
        combo = getattr(self, "_data_profile_combo", None)
        table = getattr(self, "_data_table", None)
        summary = getattr(self, "_data_summary", None)
        if combo is None or table is None:
            return
        if keep_profile:
            profile = (getattr(self, "_data_profile_open", "")
                       or combo.currentText() or "")
        else:
            # One character at a time: any read state from the previous
            # pick goes before the next profile is opened.
            if getattr(self, "_data_profile_open", ""):
                self._data_close_reads()
            self._data_sync_to_current()
            profile = combo.currentText() or ""
        from ....config import profdb
        # Read-only, one short connection per refresh: one bounded page
        # (100 rows, more only on scroll / "Show more"), small facet
        # counts for the filter labels, and zones for the shown rows
        # only. No migration, no schema setup, no write lock - and the
        # open connection is closed inside profdb before this returns,
        # so the game's saves land while this tab stays open. A busy
        # file backs off at once: show a short message and carry on.
        zone_names, zone_order = _data_zone_meta()
        state_combo = getattr(self, "_data_state_combo", None)
        want_state = ""
        if state_combo is not None:
            want_state = (state_combo.currentText() or "")
            if want_state == "All states":
                want_state = ""
        type_combo = getattr(self, "_data_type_combo", None)
        want = ""
        if type_combo is not None:
            want = ((type_combo.currentData() or "") or "").casefold()
        # One new page per "more" ask: a page is 100 rows, so loading
        # uses offset = already shown; a plain refresh restarts at 0.
        page_no = max(1, (int(extra or 0) // profdb.DATA_TAB_PAGE_ROWS) + 1)
        limit = profdb.DATA_TAB_PAGE_ROWS
        page_offset = (page_no - 1) * limit if keep_profile else 0
        busy = False
        rows, total = [], 0
        kind_counts: dict = {}
        type_counts: dict = {}
        if profile:
            try:
                rows, total = profdb.read_profile_items_page(
                    profile, limit=limit, offset=page_offset,
                    want_state=want_state, want_type=want)
            except profdb.ProfileBusy:
                busy = True
            kind_counts, type_counts = profdb.profile_item_facets(profile)
        # On "more", append this page to the rows already shown (read
        # from the cache BEFORE it is overwritten below), so the table
        # grows one page per ask and _data_shown counts them all.
        if keep_profile and page_offset and not busy:
            cached = (getattr(self, "_data_cache", None) or {}).get(profile)
            if cached:
                prior = list(cached[1][0])
                seen = {(q[0], q[1]) for q in prior}
                rows = prior + [r for r in rows if (r[0], r[1]) not in seen]
        self._data_profile_open = profile
        self._data_shown = len(rows)
        self._data_total = int(total or 0)
        zone_of_item: dict[tuple[str, str], str] = {}
        try:
            from ....geo.poi_types import poi_zone_of
        except Exception:
            poi_zone_of = None
        for _k, _i, _d, _pt, _tr in rows:
            tag = "Other"
            if poi_zone_of is not None:
                try:
                    tag = poi_zone_of(_i) or "Other"
                except Exception:
                    tag = "Other"
            if tag == "Z0":
                tag = "Other"
            zone_of_item[(_k, _i)] = tag
        if busy and summary is not None:
            summary.setText(
                "Profile file is busy (game is saving). "
                "Showing nothing new - try again in a moment.")
        cache = getattr(self, "_data_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._data_cache = cache
        # Only this character's shown page is ever cached - replacing
        # the whole cache keeps one profile at a time.
        cache.clear()
        cache[profile] = (profdb.profile_rows_sig(profile) if profile else (0, 0),
                          (rows, zone_of_item))
        self._data_shown = len(rows)

        # Type filter options from the facet counts (one small aggregate
        # read - never the whole table), `beacon` standing for obelisks
        # and respawn points together. The label carries the row count;
        # the data holds the bare type word.
        if type_combo is not None:
            current_data = type_combo.currentData() or ""
            counts_by_type = dict(type_counts)
            if type_counts.get("obelisk") or type_counts.get("respawn"):
                counts_by_type["beacon"] = (
                    int(type_counts.get("obelisk", 0) or 0)
                    + int(type_counts.get("respawn", 0) or 0))
            ordered_types = sorted(counts_by_type)
            blocked = type_combo.blockSignals(True)
            try:
                type_combo.clear()
                type_combo.addItem("All types", "")
                for word in ordered_types:
                    type_combo.addItem(f"{word} ({counts_by_type[word]})", word)
                idx = type_combo.findData(current_data)
                type_combo.setCurrentIndex(idx if idx >= 0 else 0)
                want = (type_combo.currentData() or "").casefold()
            finally:
                type_combo.blockSignals(blocked)

        # Zone filter options: every zone present for this character,
        # in zone order, with the unzoned rows last under 'Other'.
        zone_combo = getattr(self, "_data_zone_combo", None)
        want_zone = ""
        if zone_combo is not None:
            want_zone = zone_combo.currentData() or ""
            # Zones present in the shown page only (zone needs the
            # static indexes per row; counting every row's zone would
            # read the whole profile again). The Zone filter still
            # narrows the shown page; counts say "shown".
            zone_counts: dict[str, int] = {}
            for _k, _i, _d, _pt, _tr in rows:
                _tag = zone_of_item.get((_k, _i), "Other")
                zone_counts[_tag] = zone_counts.get(_tag, 0) + 1
            present = set(zone_counts)
            ordered = [z for z in zone_order if z in present]
            ordered += sorted(z for z in present if z not in zone_order)
            blocked = zone_combo.blockSignals(True)
            try:
                zone_combo.clear()
                zone_combo.addItem("All zones", "")
                for tag in ordered:
                    name = zone_names.get(tag) or ("Other / unknown zone" if tag == "Other" else tag)
                    label = f"{tag} — {name}" if tag != "Other" else name
                    zone_combo.addItem(f"{label} shown ({zone_counts[tag]})", tag)
                idx = zone_combo.findData(want_zone)
                zone_combo.setCurrentIndex(idx if idx >= 0 else 0)
            finally:
                zone_combo.blockSignals(blocked)
            want_zone = zone_combo.currentData() or ""

        def _shown(row) -> bool:
            if want_zone and zone_of_item.get((row[0], row[1]), "Other") != want_zone:
                return False
            if want_state:
                _k, _i, _d, _pt, _tr = row
                row_state = "done" if _d else "tracked"
                if row_state != want_state:
                    return False
            if not want:
                return True
            _kind, _item, _done, ptype, _tracked = row
            if want == "beacon":
                return ptype in ("obelisk", "respawn")
            return (ptype or "").casefold() == want

        # Type/state already filtered in SQL; zone narrows the page.
        # ("More" pages were merged into `rows` above, before the
        # cache write, so the cache holds the grown set.)
        if keep_profile and page_offset:
            cached = (getattr(self, "_data_cache", None) or {}).get(profile)
            if cached:
                zone_of_item.update(dict(cached[1][1]))
        shown = [r for r in rows if _shown(r)]
        # Group by zone (one heading row per zone) so the list reads
        # zone by zone instead of one flat 500-row list. Rows keep
        # their kind/id order inside each zone.
        groups: dict[str, list] = {}
        for r in shown:
            groups.setdefault(zone_of_item.get((r[0], r[1]), "Other"), []).append(r)
        group_order = [z for z in zone_order if z in groups]
        group_order += sorted(z for z in groups if z not in zone_order)
        table.setRowCount(len(shown) + len(group_order))
        i = 0
        for tag in group_order:
            grows = groups[tag]
            name = zone_names.get(tag) or ("Other / unknown zone" if tag == "Other" else tag)
            head = QtWidgets.QTableWidgetItem(
                f"{name} ({len(grows)})" if tag == "Other"
                else f"{tag} — {name} ({len(grows)})")
            head.setData(QtCore.Qt.UserRole, "heading")
            head.setFlags(head.flags() & ~QtCore.Qt.ItemIsSelectable)
            font = head.font()
            font.setBold(True)
            head.setFont(font)
            table.setItem(i, 0, head)
            table.setSpan(i, 0, 1, 5)
            i += 1
            for kind, item_id, done, ptype, tracked in grows:
                table.setItem(i, 0, QtWidgets.QTableWidgetItem(kind))
                table.setItem(i, 1, QtWidgets.QTableWidgetItem(item_id))
                state = "done" if done else "tracked"
                table.setItem(i, 2, QtWidgets.QTableWidgetItem(state))
                table.setItem(i, 3, QtWidgets.QTableWidgetItem(ptype))
                table.setItem(i, 4, QtWidgets.QTableWidgetItem(tag))
                i += 1
        if summary is not None and not busy:
            if kind_counts:
                text = " · ".join(
                    f"{k}: {kind_counts[k]}" for k in sorted(kind_counts))
            else:
                text = "No saved items for this character yet."
            if total > len(rows):
                text += (f". Showing {len(rows)} of {total} rows "
                         f"- scroll down or use Show more rows.")
            summary.setText(text)
        more_btn = getattr(self, "_data_more_btn", None)
        if more_btn is not None:
            more_btn.setEnabled(bool(total) and len(shown) < int(total or 0))
            more_btn.setText(
                f"Show more rows ({len(shown)}/{total})"
                if total else "Show more rows")

    def _on_data_export(self) -> None:
        combo = getattr(self, "_data_profile_combo", None)
        profile = (combo.currentText() if combo else "") or ""
        if not profile:
            self.log("Data: no character selected to export.")
            return
        from ....config import profdb
        try:
            text = profdb.export_profile_text(profile)
        except profdb.ProfileBusy:
            self.log("Data: profile file is busy (game is saving) - "
                     "export skipped, nothing was changed.")
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export character data",
            f"profile_{profile}.txt", "Text files (*.txt)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text + "\n")
            self.log(f"Data: exported {profile} to {path}")
        except OSError as exc:
            self.log(f"Data: export failed ({exc})")
