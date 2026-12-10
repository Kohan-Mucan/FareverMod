"""The per-profile accessors Settings inherits.

Split out of the dataclass body: the fields and core persistence stay in
`model`, while everything that reads or writes one profile's state (POI done,
hidden units, dps/speedrun bests, owned gear) lives here as a plain mixin - it
adds no dataclass field, so field order is unchanged.
"""

from __future__ import annotations

import copy
import json
import time

from . import profdb
from ..runtime.persist import atomic_write_json, backup_corrupt

from .store import (
    _categorize_companion,
    _collection_path,
    _read_collection_disk,
    load_speedrun_history,
    write_speedrun_history,
)


def _clean_bests(best) -> dict:
    """`best` without the sub-second entries the 00:00 bug recorded.

    The floor lives in core.speedrun (MIN_PLAUSIBLE_SPLIT_S); the import is
    deferred to keep config core-free, and on failure the dict passes through
    untouched rather than losing a record.
    """
    try:
        from ..core.speedrun import clean_best_dict
        return clean_best_dict(best)[0]
    except Exception:
        return dict(best or {})


class _ProfileAccessors:
    # --- profile data helpers -------------------------------------------
    # Stamp of the profile STORE as this process last read or wrote it:
    # {profile: stamp}, where the stamp (profdb.profile_store_stamp)
    # covers the .db file AND its WAL sidecars (-wal/-shm) - in WAL mode
    # a recent write sits in -wal long before it reaches .db, so a
    # .db-only stamp would miss a second copy's writes entirely. A save
    # compares the stamp instead of re-reading the whole profile:
    # unchanged stamp = nobody else touched the store, so the memory copy
    # IS the current stored state and the write is one-key-on-memory; a
    # changed stamp = a second copy (or a backup restore) wrote since, so
    # refresh the base from disk first. The stamp is a few stat calls, no
    # file read. The store is built lazily in the instance dict (never a
    # shared class dict), so an instance made before this field existed
    # (hand-built in a test) still works.
    def _stamps(self) -> dict:
        stamps = self.__dict__.get("_profile_stamps")
        if stamps is None:
            stamps = self.__dict__["_profile_stamps"] = {}
        return stamps

    def _baselines(self) -> dict:
        # {profile: last state this copy read from (or wrote to) the
        # store}, built lazily in the instance dict like _stamps.
        bases = self.__dict__.get("_profile_baselines")
        if bases is None:
            bases = self.__dict__["_profile_baselines"] = {}
        return bases

    def _profile_json_path(self, profile: str):
        return profdb.json_path(profile)

    def _profile_stamp(self, profile: str):
        # WAL-aware (see profdb.profile_store_stamp): covers .db + -wal
        # + -shm, so a write still sitting in the journal counts.
        return profdb.profile_store_stamp(profile)

    def _remember_profile_stamp(self, profile: str) -> None:
        stamps = self._stamps()
        stamp = self._profile_stamp(profile)
        if stamp is None:
            stamps.pop(profile, None)
        else:
            stamps[profile] = stamp
        # Baseline = the last state this copy read from (or wrote to) the
        # store. save_profile_data diffs its cache against this, NOT
        # against the current disk state: a second copy's rows must never
        # read as this copy's deletions. The deep copy matters - callers
        # mutate the cached dict in place. Lazily built like _stamps, so
        # an instance made before the field existed still works.
        self._baselines()[profile] = copy.deepcopy(
            self._profile_progress.get(profile, {}) or {})

    def _ensure_profile_loaded(self, profile: str) -> None:
        if profile not in self._profile_progress:
            # One disk read (migrate-on-touch, database first, legacy
            # JSON fallback); a new character starts from {}.
            self._profile_progress[profile] = self._fresh_profile(profile) or {}
            # Remember what is on disk NOW: later saves only re-read the
            # file when the stamp says something else wrote it.
            self._remember_profile_stamp(profile)

    def _reload_profile(self, profile: str) -> None:
        """Replace the cached copy with the CURRENT file (and its stamp).

        The only path that reads the whole file after the first load, and
        it runs only when the stamp proves the file changed under us. A
        missing/unreadable file keeps the memory copy: the caller is about
        to write one key onto it, and a vanished file must not turn the
        write into an empty base."""
        fresh = self._fresh_profile(profile)
        if fresh is not None:
            self._profile_progress[profile] = fresh
            self._remember_profile_stamp(profile)

    def _profile_base(self, profile: str) -> dict:
        """The dict a single-key write applies to: the memory copy when the
        stamp proves it current, else the freshly read file. Always real
        disk data in both cases - a second copy's (or a restore's) newer
        keys are never dragged back."""
        stamps = self._stamps()
        if profile not in self._profile_progress:
            self._ensure_profile_loaded(profile)
            return self._profile_progress[profile]
        if self.__dict__.get("_profile_dirty", {}).get(profile) is not None:
            # Unflushed changes are pending in memory: reloading from disk
            # here would replace the cache and lose them. The flush merges
            # them onto the current disk state instead (three-way, by key).
            return self._profile_progress.get(profile, {})
        if stamps.get(profile) != self._profile_stamp(profile):
            self._reload_profile(profile)
        return self._profile_progress.get(profile, {})

    def _fresh_profile(self, profile: str) -> dict | None:
        """Current on-disk profile dict (FULL), or None when missing/unreadable.
        Writers that must never clobber data from partial memory use this as
        their base: the file is the truth, the memory cache is only a speed-up
        (a second instance / fresh Settings / a failed load must not overwrite
        a populated file with whatever happened to be cached). The profile
        DATABASE is the truth now; the legacy JSON file is a fallback
        source during migration (read only, never written)."""
        try:
            profdb.migrate_profile_json(profile)
        except Exception:
            pass
        data = profdb.read_profile_dict_from_db(profile)
        if data is not None:
            return data
        jpath = self._profile_json_path(profile)
        try:
            if jpath.exists():
                data = json.loads(jpath.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
                return {}          # a JSON file that is not a dict: empty
        except (OSError, json.JSONDecodeError):
            # never silently overwrite a corrupt per-character file
            try:
                backup_corrupt(jpath)
            except Exception:
                pass
        return None

    def _profile_write(self, profile: str, key: str, value) -> None:
        """One profile key change, in memory now, on disk at the batch.

        The base is the memory copy when the file stamp proves nobody
        else touched the file (the common case: no disk read at all);
        when the stamp moved - a second copy wrote, or a backup restore
        replaced the file - the base is refreshed from disk first, so a
        stale/partial memory copy never drags the file's OTHER keys
        (orbs / hidden / bests) back to an older state. Every profile
        setter funnels through here. Nothing writes to disk here (see
        the burst-saving section below)."""
        base = self._profile_base(profile)
        base[key] = value
        self._profile_progress[profile] = base
        # Deferred: memory only. The change is marked dirty and lands on
        # disk in one batch write when the deadline passes (or at flush /
        # clean close) - see the burst-saving section below. Until then
        # the stamp still proves the on-disk state, and the baseline still
        # holds it, so the flush can apply exactly this copy's changed
        # keys onto whatever disk holds by then.
        self._mark_profile_dirty(profile)

    def _profile_read(self, profile: str, key: str) -> list:
        """Current list for `key` — the base for a read-modify-write toggle,
        written back through _profile_write. Memory when the stamp proves
        it current, a fresh file read only when it moved."""
        base = self._profile_base(profile)
        return list(base.get(key, []) or [])

    def _clean_profile_dict(self, raw: dict) -> dict:
        """Clean, deduplicate and compact a profile dict (the rules the
        JSON writer applied: empty lists/dicts dropped, lists sorted and
        deduped)."""
        data = {}
        for k, v in (raw or {}).items():
            if isinstance(v, list):
                if v:
                    data[k] = sorted(set(v))
            elif isinstance(v, dict):
                if v:
                    data[k] = v
            elif v:
                data[k] = v
        return data

    def save_profile_data(self, profile: str) -> None:
        """Write the cached dict's CHANGED keys onto the current store.

        For callers that edited the cached dict directly. The diff is
        against the baseline (this copy's last read-from-disk state):
        keys only a second copy changed are absent from both sides and
        are never touched, keys this copy deleted (present in the
        baseline, cleaned away in the cache) are deleted by an empty
        write, and an unchanged cache writes nothing at all. The write
        itself is deferred to the batch flush (see below)."""
        try:
            raw = self._profile_progress.get(profile, {})
            mine = self._clean_profile_dict(raw)
            # This copy's LAST TRUSTED state. The diff against it is what
            # the flush applies: keys a second copy added since are absent
            # from both `mine` and the baseline, so they are never written;
            # only keys this copy actually changed (vs. the baseline) land.
            trusted = self._clean_profile_dict(
                self._baselines().get(profile) or {})
            if mine == trusted:
                return            # nothing this copy changed: no write
            # Deferred like every other profile change: memory already
            # holds the edit; the batch flush writes it (see below). The
            # cache is deliberately NOT refreshed from disk here - that
            # would re-baseline and turn a second copy's rows into this
            # copy's deletions. The flush reads the current disk state
            # itself and applies only the changed keys onto it.
            self._mark_profile_dirty(profile)
        except Exception:
            pass

    # --- deferred batch saving (every profile change) --------------------
    # Changes land in memory now and reach disk in ONE batch write per
    # profile, at most one write every BATCH_INTERVAL_S (5 minutes):
    # the first change after a flush opens the window, later changes
    # join the same batch, and the overlay ticks' flush-due call lands
    # it when the window closes. A clean close and a character change
    # flush at once (see flush_all_profile_writes / the tick callers).
    # A crash inside a window loses only that window's changes; the
    # scanner re-marks orbs/chests next launch. The flush applies only
    # this copy's changed keys (cache vs baseline) onto the current
    # disk state, so a second copy's newer keys survive.
    BATCH_INTERVAL_S = 300.0

    def _dirty_store(self) -> dict:
        # {profile: [deadline]} in the instance dict (lazy, like
        # _profile_stamps). The changes live in _profile_progress.
        store = self.__dict__.get("_profile_dirty")
        if store is None:
            store = self.__dict__["_profile_dirty"] = {}
        return store

    def _mark_profile_dirty(self, profile: str) -> None:
        """Mark `profile` pending in the current 5-minute batch window.

        The first change opens the window (deadline = now + 5 min);
        later changes keep the same deadline, so a burst of pickups
        becomes one write."""
        if not profile:
            return
        store = self._dirty_store()
        if profile not in store:
            store[profile] = [time.monotonic() + self.BATCH_INTERVAL_S]

    def queue_profile_progress(self, profile: str | None,
                               done_list: list[str]) -> bool:
        """Hold an auto-scan poi_done change in memory; write it later.

        Returns True when a write is now pending (including an earlier
        still-unflushed one), False when nothing is pending. The pending
        list replaces any earlier pending list for the profile inside the
        same 5-minute batch window, so a burst of changes becomes one
        file write.
        """
        if not profile:
            return False
        base = self._profile_base(profile)
        # Compare against the last state read from disk (the baseline),
        # NOT against the cached list: the orb/entity ticks mutate that
        # cached list in place and pass it straight here, so comparing
        # against it always reads "unchanged" and the batch would never
        # be marked dirty - collected orbs/chests stayed memory-only
        # and never reached the database, not even on a clean close.
        trusted = self._baselines().get(profile)
        trusted_set = (set((trusted or {}).get("poi_done", []) or [])
                       if trusted is not None else None)
        if trusted_set is not None and trusted_set == set(done_list or []):
            return profile in self._dirty_store()  # only an earlier batch
        base["poi_done"] = list(done_list or [])
        self._profile_progress[profile] = base
        self._mark_profile_dirty(profile)
        return True

    def _classify_pois(self, changes: dict) -> dict | None:
        """{kind: {item_id: type}} for the POI kinds in a flush, or None.

        The classifier lives in geo.poi_types (lazy import, like the
        core.speedrun borrow in `_clean_bests`) so config stays free of
        a hard geo edge: on any failure the flush writes rows without
        types and they read back as `unknown`, never a lost batch.
        Only `poi_done` is typed; every other kind keeps NULL types.
        Tracked rows (`poi_tracked`) are typed the same way, so a
        tracked-but-not-done row carries the type its done row would.
        """
        changes = changes or {}
        if "poi_done" not in changes and "poi_tracked" not in changes:
            return None
        try:
            from ..geo.poi_types import classify_poi_ids
            out: dict = {}
            if changes.get("poi_done") is not None:
                out["poi_done"] = classify_poi_ids(changes["poi_done"])
            if changes.get("poi_tracked") is not None:
                out["poi_tracked"] = classify_poi_ids(changes["poi_tracked"])
            return out or None
        except Exception:
            return None

    def _flush_profile_pending(self, profile: str,
                               instant: bool = False) -> bool:
        """Write this copy's changed keys in one transaction onto disk.

        False = nothing pending, or the write failed (then the profile
        stays dirty and the deadline moves out, so the batch retries -
        re-baselining would lose the changes).

        `instant=True` is the HUD path: the database write takes no
        lock wait at all (busy_timeout 0, no locked retry), so a busy
        file fails at once, the batch stays pending with its deadline
        UNMOVED, and the 1 s orb tick retries it on the next drumbeat.
        The HUD can never stall for seconds behind the lock, while
        nothing is lost: the same pending batch lands later.
        """
        store = self._dirty_store()
        if profile not in store:
            return False
        mine = self._clean_profile_dict(
            self._profile_progress.get(profile, {}) or {})
        trusted = self._clean_profile_dict(
            self._baselines().get(profile) or {})
        # Deleted list key -> []; deleted record key -> {} (row deleted).
        changes = {}
        for key in set(mine) | set(trusted):
            if mine.get(key) == trusted.get(key):
                continue
            if key in mine:
                changes[key] = mine[key]
            else:
                changes[key] = [] if isinstance(trusted.get(key), list) else {}
        if not changes:
            store.pop(profile, None)
            return False
        if instant:
            written = profdb.apply_profile_writes(
                profile, changes,
                types_by_kind=self._classify_pois(changes),
                busy_timeout_ms=0, retry_locked=False)
        else:
            written = profdb.apply_profile_writes(
                profile, changes,
                types_by_kind=self._classify_pois(changes))
        if written is None:
            entry = store.get(profile)
            if entry is not None and not instant:
                # A patient write failed: move the deadline out so the
                # batch retries later without busy-looping. The instant
                # HUD path keeps the deadline where it is, so the 1 s
                # orb-tick drumbeat retries the pending batch at once.
                entry[0] = time.monotonic() + self.BATCH_INTERVAL_S
            return False
        store.pop(profile, None)
        self._profile_progress[profile] = written
        self._remember_profile_stamp(profile)   # re-baseline on merged state
        return True

    def flush_due_profile_writes(self, now: float | None = None,
                                 instant: bool = False) -> list[str]:
        """Write every queued profile whose burst deadline has passed.

        Called from the overlay ticks (entity refresh, 1 s orb tick), so a
        queued write lands within a tick of its deadline without a timer
        of its own. `instant=True` (the HUD path) never waits on the
        database lock: a busy file leaves the batch pending for the
        next orb-tick drumbeat (see `_flush_profile_pending`)."""
        store = self._dirty_store()
        if not store:
            return []
        t = time.monotonic() if now is None else now
        flushed = []
        for profile in [p for p, e in store.items() if e[0] <= t]:
            if self._flush_profile_pending(profile, instant=instant):
                flushed.append(profile)
        return flushed

    def flush_profile_progress(self, profile: str | None = None) -> bool:
        """Write one queued profile now (or every queued profile)."""
        if profile:
            return self._flush_profile_pending(profile)
        flushed = False
        for p in list(self._dirty_store()):
            flushed = self._flush_profile_pending(p) or flushed
        return flushed

    def flush_profile_on_switch(self, current_profile: str | None,
                                instant: bool = False) -> list[str]:
        """Flush every pending profile except the current one.

        Called from the overlay ticks with the character now in the
        game: when the character changes, the previous character's
        batch lands at once instead of waiting out its window, so a
        close right after a switch loses nothing. The current
        character's batch keeps its 5-minute window. `instant=True`
        (the HUD path) never waits on the database lock; a busy file
        keeps the batch pending for the next orb-tick drumbeat."""
        flushed = []
        for profile in list(self._dirty_store()):
            if profile == current_profile:
                continue
            if self._flush_profile_pending(profile, instant=instant):
                flushed.append(profile)
        return flushed

    def flush_all_profile_writes(self) -> None:
        """Exit hook: no queued batch change is lost on close."""
        try:
            self.flush_profile_progress()
        except Exception:
            pass

    def get_poi_done_memory(self, profile: str | None = None) -> list[str]:
        """poi_done for the sync writers (orb/entity/minimap ticks), from MEMORY.

        The profile loads from disk ONCE, via _ensure_profile_loaded, the
        first time this process sees it, and every writer in this process
        keeps that one cached list current (every change funnels through
        _profile_write / queue_profile_progress). So after the first load
        the ticks read memory only and never touch disk - a later stored
        edit by a second copy is picked up when a SAVE checks the stamp
        (see _profile_base / _profile_write), not on this read. The wipe
        protection lives at the two ends instead of on every tick: the
        first load seeds memory from the real file (a second instance
        cannot start from an empty base), and sync_done_list_safe refuses
        an EMPTY base while the disk file still holds data.
        """
        if not profile:
            return self.poi_done
        # Memory only (seeded once by _ensure_profile_loaded): never a
        # per-tick disk read, and never a reload over a pending batch.
        self._ensure_profile_loaded(profile)
        return self._profile_progress[profile].setdefault("poi_done", [])

    def sync_done_list_safe(self, profile: str | None, done_list: list) -> bool:
        """False when the about-to-be-synced done-list is EMPTY while the
        on-disk profile file still holds done data - the partial-memory wipe
        signature (a second instance / fresh Settings that never loaded the
        profile must not wipe a populated file by syncing an empty base).
        True for missing/empty files and for any non-empty write. The baseline
        diff in the batch flush covers the partial-but-not-empty variants
        on top of this (a stale cache only ever diffs as changes this copy
        made, never as deletions of a second copy's rows)."""
        if not profile or done_list:
            return True   # a non-empty base can never be the wipe signature
        # Empty base: the ONLY case worth a disk look. If the stored
        # profile still holds done data, this process never really
        # loaded it - refuse the sync. A missing/empty profile (a
        # genuinely new character) passes.
        disk = self._fresh_profile(profile)
        if isinstance(disk, dict) and disk.get("poi_done"):
            return False
        return True


    def save_dps_best(self, profile: str | None, dps_best: dict) -> None:
        if not profile:
            self.dps_best = dps_best
            self.save()
            return
        # Single-key change in memory now, on disk at the batch flush
        # (see _profile_write)
        self._profile_write(profile, "dps_best", dps_best)

    def get_dps_baseline(self, profile: str | None = None) -> dict:
        """The remembered training-dummy test for this profile ({} when none).

        Per profile because a baseline is a statement about THIS character's
        gear and rotation — a Warrior's reference is meaningless to a Mage.
        """
        if not profile:
            return self.dps_baseline
        self._ensure_profile_loaded(profile)
        prof = self._profile_progress[profile].get("dps_baseline")
        if prof is not None:
            return prof
        return self.dps_baseline

    def save_dps_baseline(self, profile: str | None, snapshot: dict) -> None:
        """Store the just-finished dummy test as the next one's reference."""
        if not profile:
            self.dps_baseline = snapshot
            self.save()
            return
        # Single-key change in memory now, on disk at the batch flush
        # (see _profile_write)
        self._profile_write(profile, "dps_baseline", snapshot)

    def get_dps_best_dummy(self, profile: str | None = None) -> dict:
        """The best dummy test this profile has ever run ({} when none).

        Separate from the last-test reference on purpose: those have opposite
        lifetimes. The reference is REPLACED by every run, because "did that
        change help" is a question about the run before this one; the best is
        only ever beaten, because "is this gear actually better" is a question
        about the whole history — and a bad run must never be able to lower it.
        """
        if not profile:
            return self.dps_best_dummy
        self._ensure_profile_loaded(profile)
        prof = self._profile_progress[profile].get("dps_best_dummy")
        if prof is not None:
            return prof
        return self.dps_best_dummy

    def save_dps_best_dummy(self, profile: str | None, snapshot: dict) -> None:
        """Record a new personal best for this profile (only ever a better run)."""
        if not profile:
            self.dps_best_dummy = snapshot
            self.save()
            return
        # Single-key change in memory now, on disk at the batch flush
        # (see _profile_write)
        self._profile_write(profile, "dps_best_dummy", snapshot)

    def get_speedrun_best(self, profile: str | None = None) -> dict:
        if not profile:
            return self.speedrun_best
        self._ensure_profile_loaded(profile)
        prof_best = self._profile_progress[profile].get("speedrun_best")
        if prof_best is not None:
            return prof_best
        return self.speedrun_best

    def save_speedrun_best(self, profile: str | None, speedrun_best: dict) -> None:
        # Sub-second times are dropped here, at the store, so no caller - the
        # overlay, a restore, a test double - can store one as a PB.
        speedrun_best = _clean_bests(speedrun_best)
        if not profile:
            self.speedrun_best = speedrun_best
            self.save()
            return
        # Single-key change in memory now, on disk at the batch flush
        # (see _profile_write)
        self._profile_write(profile, "speedrun_best", speedrun_best)

    def get_speedrun_boss_best(self, profile: str | None = None) -> dict:
        if not profile:
            return self.speedrun_boss_best
        self._ensure_profile_loaded(profile)
        prof_best = self._profile_progress[profile].get("speedrun_boss_best")
        if prof_best is not None:
            return prof_best
        return self.speedrun_boss_best

    def save_speedrun_boss_best(self, profile: str | None, boss_best: dict) -> None:
        # Sub-second times are dropped here, at the store, so no caller - the
        # overlay, a restore, a test double - can store one as a PB.
        boss_best = _clean_bests(boss_best)
        if not profile:
            self.speedrun_boss_best = boss_best
            self.save()
            return
        # Single-key change in memory now, on disk at the batch flush
        # (see _profile_write)
        self._profile_write(profile, "speedrun_boss_best", boss_best)

    def get_speedrun_history(self) -> list:
        """Shared cross-character kill log, newest last (capped on write).
        The kill log lives in moddata/speedrun_history.json — one store for
        every character. PBs remain per-character (get_speedrun_best).
        """
        return load_speedrun_history()

    def save_speedrun_history(self, runs: list) -> None:
        """Replace the shared kill log (see get_speedrun_history)."""
        write_speedrun_history(list(runs or []))


    def get_poi_done(self, profile: str | None = None) -> list[str]:
        if not profile:
            return self.poi_done
        self._ensure_profile_loaded(profile)
        return self._profile_progress[profile].setdefault("poi_done", [])

    def is_done(self, poi_id: str, profile: str | None = None) -> bool:
        """Return whether a profile contains a collected POI.

        Game/static IDs are normally cased consistently, but live memory and
        older profiles have used different casing.  Normalize both sides so a
        collected item cannot reappear merely because the renderer received a
        differently-cased ID.
        """
        needle = str(poi_id or "").casefold()
        return bool(needle) and any(
            str(done_id or "").casefold() == needle
            for done_id in self.get_poi_done(profile)
        )

    # --- POI types -------------------------------------------------------------
    # `poi_done` is one merged list in memory (older readers keep it so);
    # the type of each id is classified on demand here and stored per
    # row at flush time (see _classify_pois). These accessors are the
    # by-type view: filter the done list to one kind of thing, or ask
    # what kind one id is, without touching the plain list API.
    def poi_type_of(self, poi_id: str,
                    profile: str | None = None) -> str:
        """The type word for one id (`unknown` when nothing knows it).

        With a profile, the stored row wins first: a type stamped in
        the database for this character's row (the flush writes it;
        see `_classify_pois`) is returned as-is, even when the live
        classifier would say something else - a stored verdict is the
        caller's own earlier decision. A row with no stored type (an
        old database not yet rewritten since types landed) falls
        through to the live classifier, so it still answers correctly.

        Without a profile there is no stored row to ask, so only the
        classifier runs.
        """
        if profile:
            needle = str(poi_id or "").casefold()
            try:
                # One row, not the whole table: the stored word for
                # this id only (read-only; see profdb).
                path = profdb.db_path(profile)
                if path.exists():
                    conn = profdb._connect_readonly(path)
                    try:
                        if "poi_type" in profdb._item_cols(conn):
                            row = conn.execute(
                                "SELECT poi_type FROM items"
                                " WHERE kind = 'poi_done'"
                                " AND lower(item_id) = ? LIMIT 1",
                                (needle,)).fetchone()
                            if row and row[0] and row[0] != "unknown":
                                return row[0]
                    finally:
                        profdb._close_conn(conn)
            except Exception:
                pass
        try:
            from ..geo.poi_types import classify_poi_id
            return classify_poi_id(poi_id)
        except Exception:
            return "unknown"

    def _stored_types(self, profile: str | None, items_fn, ids) -> dict | None:
        """Stored {id: type} for one profile (`items_fn` is a profdb
        listed-items reader), merged over a fresh classification of
        `ids` when this copy has a baseline - a batch may be pending
        in memory, so ids the stored rows do not know yet are
        classified directly; a stored type always wins. None when no
        profile is attached (the classifier answers per id instead).
        """
        if not profile:
            return None
        types = None
        try:
            # Read-only pages: page through the matching rows so the
            # type map covers the ids this view asks about. Each page
            # is one short connection; ids outside the pages fall back
            # to the classifier below. Never the whole table in one go.
            page_fn = getattr(items_fn, "__name__", "")
            if page_fn == "list_poi_done_items":
                types = {}
                off = 0
                while True:
                    got, total = profdb.list_poi_done_items_page(
                        profile, offset=off)
                    types.update(got)
                    off += len(got)
                    if not got or off >= int(total or 0):
                        break
            elif page_fn == "list_poi_tracked_items":
                types = {}
                off = 0
                while True:
                    got, total = profdb.read_profile_items_page(
                        profile, want_state="tracked", offset=off)
                    types.update(
                        (i, ty) for _k, i, _d, ty, _tr in got)
                    off += len(got)
                    if not got or off >= int(total or 0):
                        break
            else:
                types = dict(items_fn(profile))
        except Exception:
            types = None
        if profile in self._baselines():
            try:
                from ..geo.poi_types import classify_poi_ids
                merged = dict(classify_poi_ids(ids))
                for _i, _t in (types or {}).items():
                    if _t and _t != "unknown":
                        merged[_i] = _t
                types = merged
            except Exception:
                pass
        return types

    def _ids_by_type(self, ids: list, types, want: str) -> list:
        """`ids` filtered to type `want` (all ids when `want` is empty).
        `beacon` matches obelisks and respawn points together; the type
        of an id is its stored word when one is known, else the live
        classifier's verdict."""
        if not want:
            return ids

        def _type_of(item_id: str) -> str:
            if types:
                ty = types.get(item_id)
                if ty and ty != "unknown":
                    return ty
            try:
                from ..geo.poi_types import classify_poi_id
                return classify_poi_id(item_id)
            except Exception:
                return "unknown"

        if want == "beacon":
            return [i for i in ids if _type_of(i) in ("obelisk", "respawn")]
        return [i for i in ids if _type_of(i).casefold() == want]

    def get_poi_done_by_type(
            self, poi_type: str | None = None,
            profile: str | None = None) -> list[str]:
        """Done POI ids of one type (all types when `poi_type` is None).

        Memory-backed like `get_poi_done` (the profile's cached copy,
        seeded once from disk), so it never adds a per-tick disk read;
        when nothing is pending the cached list IS the stored list,
        and the type comes from the stored rows where they carry one.
        `beacon` matches obelisks and respawn points together - the
        two beacon sub-kinds the game discovers the same way.
        """
        want = str(poi_type or "").strip().casefold()
        if not profile:
            return self._ids_by_type(list(self.poi_done or []), None, want)
        self._ensure_profile_loaded(profile)
        ids = list(
            self._profile_progress[profile].get("poi_done", []) or [])
        types = self._stored_types(profile, profdb.list_poi_done_items, ids)
        return self._ids_by_type(ids, types, want)

    # --- tracked POIs -------------------------------------------------------
    # Items the user wants to track before finishing them: saved in the
    # profile database as poi_done rows with done = 0, tracked = 1, and
    # kept in memory as the `poi_tracked` list key (mirroring how
    # `poi_done` is a memory list over database rows). A tracked id is
    # never in `poi_done`: tracking is a to-do mark, done is the short
    # to-do list's crossed-out half - marking one done untracks it.

    def get_poi_tracked(self, profile: str | None = None) -> list[str]:
        """Tracked-but-not-done POI ids for this character (memory-backed
        like `get_poi_done`; the stored rows seed it on first load)."""
        if not profile:
            return self.poi_tracked
        self._ensure_profile_loaded(profile)
        return self._profile_progress[profile].setdefault("poi_tracked", [])

    def set_poi_tracked(self, poi_id: str, tracked: bool,
                        profile: str | None = None) -> bool:
        """Save (or drop) one tracked-but-not-done mark. Returns the new
        tracked state. Tracking a done id is a no-op (it stays done, not
        tracked), and marking an id done untracks it (see
        `toggle_done`/`is_tracked`)."""
        pid = str(poi_id or "")
        if not pid:
            return False
        if profile:
            tracked_list = list(self.get_poi_tracked(profile))
            if tracked:
                if pid in tracked_list or self.is_done(pid, profile):
                    return pid in tracked_list
                tracked_list.append(pid)
            elif pid in tracked_list:
                tracked_list.remove(pid)
            else:
                return False
            self._profile_write(profile, "poi_tracked", tracked_list)
            return True
        tracked_list = self.poi_tracked
        if tracked:
            if pid in tracked_list or self.is_done(pid):
                return pid in tracked_list
            tracked_list.append(pid)
        elif pid in tracked_list:
            tracked_list.remove(pid)
        else:
            return False
        self.save()
        return True

    def is_tracked(self, poi_id: str, profile: str | None = None) -> bool:
        """True when this id is saved as tracked-but-not-done (casefold:
        ids have been cased differently across builds, like `is_done`)."""
        needle = str(poi_id or "").casefold()
        if not needle:
            return False
        tracked = (self.get_poi_tracked(profile) if profile
                   else self.poi_tracked)
        return any(str(x or "").casefold() == needle for x in tracked)

    def get_poi_tracked_by_type(
            self, poi_type: str | None = None,
            profile: str | None = None) -> list[str]:
        """Tracked POI ids of one type (all types when `poi_type` is
        None) - the tracked half of `get_poi_done_by_type`. `beacon`
        matches obelisks and respawn points together, as there."""
        want = str(poi_type or "").strip().casefold()
        if not profile:
            return self._ids_by_type(list(self.poi_tracked or []), None, want)
        self._ensure_profile_loaded(profile)
        ids = list(
            self._profile_progress[profile].get("poi_tracked", []) or [])
        types = self._stored_types(
            profile, profdb.list_poi_tracked_items, ids)
        return self._ids_by_type(ids, types, want)

    # --- chest orb groups -------------------------------------------------------
    # The gold orbs that burst out of an opened chest orb, grouped under
    # that chest ({chest id: [{id, x, y, z}, ...]}), shown as child rows
    # in the Chest / Orb list. One dict/record in the profile store (the
    # records table holds dicts as JSON), in memory like poi_done: the
    # 1 Hz group tick reads/writes the cached copy and the batch flush
    # lands it with the rest. Old profiles have no such key and read as
    # empty groups, so old saved files load unchanged.

    def get_chest_orb_groups(self, profile: str | None = None) -> dict:
        """Chest-orb gold-orb groups for this character {chest_id:
        [child, ...]} (memory-backed like `get_poi_done`; the stored
        record seeds it on first load). Returned by reference - callers
        that edit must copy first, then hand the copy to the setter."""
        if not profile:
            return self.chest_orb_groups
        self._ensure_profile_loaded(profile)
        return self._profile_progress[profile].setdefault(
            "chest_orb_groups", {})

    def set_chest_orb_groups(self, groups: dict,
                             profile: str | None = None) -> bool:
        """Save the groups (cleaned to {chest_id: [{id, x, y, z}]}) through
        the deferred batch; returns True when anything changed."""
        try:
            from ..core.chest_orb_groups import clean_groups
            cleaned = clean_groups(groups)
        except Exception:
            # A failed clean must never write {} over the saved groups:
            # skip this write and keep the saved groups exactly as they
            # were. One dev-log line names the skip.
            try:
                from ..runtime import crash_log
                crash_log.dev_line(
                    "chest-orb-group",
                    "GROUP write skipped reason=clean-failed")
            except Exception:
                pass
            return False
        if profile:
            if cleaned == (self.get_chest_orb_groups(profile) or {}):
                return False
            self._profile_write(profile, "chest_orb_groups", cleaned)
            return True
        if cleaned == (self.chest_orb_groups or {}):
            return False
        self.chest_orb_groups = cleaned
        self.save()
        return True

    # --- dungeon orbs ---------------------------------------------------------
    # Dedicated per-character done-group for dungeon/rift secret orbs so they
    # never collide with overworld poi_done entries.
    def get_dungeon_orb_done(self, profile: str | None = None) -> list[str]:
        if profile:
            self._ensure_profile_loaded(profile)
            return self._profile_progress[profile].setdefault("dungeon_orb_done", [])
        return self.dungeon_orb_done


    def toggle_dungeon_orb_done(self, orb_id: str, profile: str | None = None) -> bool:
        if profile:
            # Stamp-checked base via _profile_read/_profile_write
            done_list = self._profile_read(profile, "dungeon_orb_done")
            if orb_id in done_list:
                done_list.remove(orb_id)
                done = False
            else:
                done_list.append(orb_id)
                done = True
            self._profile_write(profile, "dungeon_orb_done", done_list)
            if done:
                # A dungeon orb that is now done is no longer just
                # tracked: drop its tracked mark in the same batch.
                tracked_list = self._profile_read(profile, "poi_tracked")
                if orb_id in tracked_list:
                    tracked_list.remove(orb_id)
                    self._profile_write(profile, "poi_tracked", tracked_list)
            return done
        done_list = self.dungeon_orb_done
        if orb_id in done_list:
            done_list.remove(orb_id)
            done = False
        else:
            done_list.append(orb_id)
            done = True
            if orb_id in self.poi_tracked:
                self.poi_tracked.remove(orb_id)
        self.save()
        return done

    def toggle_done(self, poi_id: str, profile: str | None = None) -> bool:
        if profile:
            # Stamp-checked base via _profile_read/_profile_write
            done_list = self._profile_read(profile, "poi_done")
            if poi_id in done_list:
                done_list.remove(poi_id)
                done = False
            else:
                done_list.append(poi_id)
                done = True
            self._profile_write(profile, "poi_done", done_list)
            if done:
                # Done untracks: the tracked mark was a to-do note, and
                # a done row is never also tracked (the flush writes
                # the poi_tracked list too, in this same batch).
                tracked_list = self._profile_read(profile, "poi_tracked")
                if poi_id in tracked_list:
                    tracked_list.remove(poi_id)
                    self._profile_write(profile, "poi_tracked", tracked_list)
            return done
        done_list = self.poi_done
        if poi_id in done_list:
            done_list.remove(poi_id)
            done = False
        else:
            done_list.append(poi_id)
            done = True
            if poi_id in self.poi_tracked:
                self.poi_tracked.remove(poi_id)
        self.save()
        return done

    def get_entity_hidden_units(self, profile: str | None = None) -> list[str]:
        """Hidden mobs: per-character when a profile is attached, otherwise the
        global settings list (never a progress_default.json)."""
        if profile:
            self._ensure_profile_loaded(profile)
            return self._profile_progress[profile].setdefault("entity_hidden_units", [])
        return self.entity_hidden_units

    def toggle_unit_hidden(self, uid: str, hidden: bool, profile: str | None = None) -> None:
        if profile:
            # Stamp-checked base via _profile_read/_profile_write
            cur = set(self._profile_read(profile, "entity_hidden_units"))
            (cur.add if hidden else cur.discard)(uid)
            self._profile_write(profile, "entity_hidden_units", sorted(cur))
        else:
            cur = set(self.entity_hidden_units)
            (cur.add if hidden else cur.discard)(uid)
            self.entity_hidden_units = sorted(cur)
            self.save()

    def bulk_toggle_units_hidden(self, uids: list[str], hidden: bool, profile: str | None = None) -> None:
        if profile:
            # Stamp-checked base via _profile_read/_profile_write
            cur = set(self._profile_read(profile, "entity_hidden_units"))
            for uid in uids:
                (cur.add if hidden else cur.discard)(uid)
            self._profile_write(profile, "entity_hidden_units", sorted(cur))
        else:
            cur = set(self.entity_hidden_units)
            for uid in uids:
                (cur.add if hidden else cur.discard)(uid)
            self.entity_hidden_units = sorted(cur)
            self.save()

    def set_all_units_hidden(self, uids: list[str], hidden: bool, profile: str | None = None) -> None:
        if profile:
            # Single-key change onto the stamp-checked base (see _profile_write)
            self._profile_write(profile, "entity_hidden_units",
                                sorted(uids) if hidden else [])
        else:
            self.entity_hidden_units = sorted(uids) if hidden else []
            self.save()

    # --- companions ----------------------------------------------------------
    def get_companion_hidden_units(self, profile: str | None = None) -> list[str]:
        return self.companion_hidden_units

    def toggle_companion_hidden(self, uid: str, hidden: bool,
                                profile: str | None = None) -> None:
        """Disk-checked companion hide/show toggle.

        collection.json is the single source of truth and is never rewritten
        wholesale from memory (a stale in-memory copy is how the file got
        wiped before). This reads the CURRENT file, applies exactly this one
        unit to its category, and writes it back; the in-memory lists are
        synced to the written result so the UI stays consistent.
        """
        if not uid:
            return
        key = _categorize_companion(uid)
        cur = _read_collection_disk()
        lst = set(cur.get(key, []) or [])
        (lst.add if hidden else lst.discard)(uid)
        cur[key] = sorted(lst)
        try:
            atomic_write_json(_collection_path(), cur, compact_lists=True)
        except OSError:
            pass
        self.pet_hidden_units = sorted(set(cur.get("pets", []) or []))
        self.mount_hidden_units = sorted(set(cur.get("mounts", []) or []))
        self.glider_hidden_units = sorted(set(cur.get("gliders", []) or []))


