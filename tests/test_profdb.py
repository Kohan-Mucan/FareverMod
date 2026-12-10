"""config/profdb.py - the per-character SQLite profile store.

Four areas, each with the failure it exists to prevent:

  * **Migration** - `progress_<name>.json` becomes `profile_<name>.db`.
    The copy is verified before the JSON leaves the data folder, the JSON
    is ARCHIVED beside a verified database backup (never deleted), and a
    failed copy leaves the JSON exactly where it was for the next retry.
  * **Corrupt file** - an unreadable `.db` is moved aside as `.bak`, never
    silently deleted, and the next write makes a working database at the
    same path instead of failing forever.
  * **Locked file** - the instant HUD flush (`busy_timeout_ms=0`) fails at
    once, keeps the file in place (a lock is not corruption) and the same
    batch lands after the lock goes. The Data tab's read-only reader
    reports `ProfileBusy` instead of waiting or repairing.
  * **Backup / restore** - `snapshot_profile_db` copies through the SQLite
    backup API, so the copy is readable with the live rows; `restore_
    profile_db` puts a copy back over the live file.

Every test runs against its own temp data folder (the `moddata` fixture
points `FAREVER_MODDATA_DIR` at `tmp_path`), so the real `dist/moddata`
folders are unreachable from here - see `tests/conftest.py` for why that
matters.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time

import pytest

from farever_companion.config import profdb


PROFILE = "TestChar"


@pytest.fixture
def moddata(tmp_path, monkeypatch):
    """A private data folder for one test (never the real moddata)."""
    d = tmp_path / "moddata"
    d.mkdir()
    monkeypatch.setenv("FAREVER_MODDATA_DIR", str(d))
    return d


def _sample() -> dict:
    """A profile dict in the legacy JSON shape.

    A duplicated id proves the read-back is the cleaned copy; `poi_tracked`
    and the two record keys cover the dict/scalar side of the store.
    """
    return {
        "poi_done": ["Z1_World_Chest_2", "Z1_World_Chest_1", "Z1_World_Chest_1"],
        "poi_tracked": ["Z1_World_Chest_9"],
        "dungeon_orb_done": ["R1_POI_Dungeon_RedOrb1"],
        "entity_hidden_units": ["ent_2", "ent_1"],
        "dps_best": {"Kohan": 12345},
        "speedrun_best_s": 95.5,
    }


def _write_json(jp, data) -> bytes:
    jp.write_text(json.dumps(data), encoding="utf-8")
    return jp.read_bytes()


def _quick_check(path) -> str:
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        return conn.execute("PRAGMA quick_check").fetchone()[0]
    finally:
        conn.close()


def _done_ids(path, kind: str | None = None) -> list[str]:
    """Done item ids in a database copy, sorted (all kinds unless `kind`)."""
    sql = "SELECT item_id FROM items WHERE done = 1"
    params: tuple = ()
    if kind:
        sql += " AND kind = ?"
        params = (kind,)
    conn = sqlite3.connect(str(path))
    try:
        return [r[0] for r in conn.execute(sql + " ORDER BY item_id", params)]
    finally:
        conn.close()


def _row_state(item_id: str) -> tuple[int, int]:
    """(done, tracked) of the one stored poi_done row for `item_id`."""
    conn = sqlite3.connect(str(profdb.db_path(PROFILE)))
    try:
        return conn.execute(
            "SELECT done, tracked FROM items WHERE kind = 'poi_done'"
            " AND item_id = ?", (item_id,)).fetchone()
    finally:
        conn.close()


def _backup_dir(moddata):
    return moddata / "db_backups"


# --- migration -------------------------------------------------------------

def test_migration_archives_the_json_and_reads_back_the_same_rows(moddata):
    jp = profdb.json_path(PROFILE)
    data = _sample()
    source = _write_json(jp, data)

    assert profdb.migrate_profile_json(PROFILE) is True

    # the database exists and the data folder root no longer holds the JSON
    db = profdb.db_path(PROFILE)
    assert db.exists()
    assert not jp.exists()

    # archived, not deleted: byte-identical copy in db_backups/
    archived = _backup_dir(moddata) / (jp.name + ".migrated")
    assert archived.exists()
    assert archived.read_bytes() == source

    # a verified database backup sits beside it
    copies = sorted(_backup_dir(moddata).glob(f"profile_{PROFILE}-*.db"))
    assert len(copies) == 1
    assert _quick_check(copies[0]) == "ok"
    assert _done_ids(copies[0], "poi_done") == ["Z1_World_Chest_1", "Z1_World_Chest_2"]

    # read-back equals the cleaned source: dedupe, sort, records intact
    back = profdb.read_profile_dict_from_db(PROFILE)
    assert back == profdb._canonical_profile(data)
    assert "Z1_World_Chest_9" not in back["poi_done"]
    assert back["poi_tracked"] == ["Z1_World_Chest_9"]
    assert back["dps_best"] == {"Kohan": 12345}
    assert back["speedrun_best_s"] == 95.5

    meta = profdb.get_profile_meta(PROFILE)
    assert meta["migrated"] == "1"
    assert meta["migrated_from"] == jp.name
    assert meta["migrated_json"] == "db_backups/" + jp.name + ".migrated"


def test_second_migration_call_changes_nothing(moddata):
    jp = profdb.json_path(PROFILE)
    _write_json(jp, _sample())
    assert profdb.migrate_profile_json(PROFILE) is True
    before = profdb.profile_rows_sig(PROFILE)
    rows_before = profdb.read_profile_dict_from_db(PROFILE)
    copies_before = sorted(p.name for p in _backup_dir(moddata).iterdir())

    assert profdb.migrate_profile_json(PROFILE) is False

    assert profdb.profile_rows_sig(PROFILE) == before
    assert profdb.read_profile_dict_from_db(PROFILE) == rows_before
    assert sorted(p.name for p in _backup_dir(moddata).iterdir()) == copies_before
    assert not jp.exists()


def test_unreadable_json_stays_in_place_and_writes_no_database(moddata):
    jp = profdb.json_path(PROFILE)
    jp.write_text('{"poi_done": [', encoding="utf-8")

    assert profdb.migrate_profile_json(PROFILE) is False

    assert jp.exists()
    assert not profdb.db_path(PROFILE).exists()
    assert profdb.read_profile_dict_from_db(PROFILE) is None


def test_a_poison_source_that_is_not_a_json_object_is_left_alone(moddata):
    jp = profdb.json_path(PROFILE)
    jp.write_text("[1, 2, 3]", encoding="utf-8")

    assert profdb.migrate_profile_json(PROFILE) is False

    assert jp.exists()
    assert not profdb.db_path(PROFILE).exists()


def test_an_existing_database_wins_and_the_stray_json_is_archived(moddata):
    """The database is the primary store: a leftover JSON is banked, not merged."""
    profdb.profile_dict_to_db(PROFILE, {"poi_done": ["kept"]})
    jp = profdb.json_path(PROFILE)
    _write_json(jp, {"poi_done": ["other"]})

    assert profdb.migrate_profile_json(PROFILE) is False

    assert profdb.read_profile_dict_from_db(PROFILE) == {"poi_done": ["kept"]}
    assert not jp.exists()
    assert (_backup_dir(moddata) / (jp.name + ".migrated")).exists()


# --- corrupt database file -------------------------------------------------

def test_corrupt_database_is_moved_aside_not_deleted(moddata):
    db = profdb.db_path(PROFILE)
    garbage = b"this is not a sqlite database" * 64
    db.write_bytes(garbage)

    assert profdb.read_profile_dict_from_db(PROFILE) is None

    assert not db.exists()
    bak = db.with_name(db.name + ".bak")
    assert bak.exists()
    assert bak.read_bytes() == garbage   # the bytes survive the move


def test_the_next_write_replaces_a_corrupt_file_with_a_working_database(moddata):
    db = profdb.db_path(PROFILE)
    db.write_bytes(b"not a database")

    assert profdb.profile_dict_to_db(PROFILE, {"poi_done": ["a"]}) is True

    assert db.exists()
    assert profdb.read_profile_dict_from_db(PROFILE) == {"poi_done": ["a"]}
    assert db.with_name(db.name + ".bak").exists()


def test_a_corrupt_file_reads_as_empty_for_the_data_tab(moddata):
    db = profdb.db_path(PROFILE)
    db.write_bytes(b"still not a database")

    assert profdb.list_profile_db_items(PROFILE) == []
    assert profdb.profile_item_facets(PROFILE) == ({}, {})


# --- locked file -----------------------------------------------------------

def test_instant_flush_fails_at_once_on_a_locked_file(moddata):
    profdb.profile_dict_to_db(PROFILE, {"poi_done": ["kept"]})
    db = profdb.db_path(PROFILE)

    holder = sqlite3.connect(str(db), timeout=0, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")          # another writer holds the file
    try:
        started = time.monotonic()
        result = profdb.apply_profile_writes(
            PROFILE, {"poi_done": ["new"]},
            busy_timeout_ms=0, retry_locked=False)
        elapsed = time.monotonic() - started
    finally:
        holder.execute("ROLLBACK")
        holder.close()

    # the batch is reported failed, not lost, and the wait is not seconds
    assert result is None
    assert elapsed < 1.0
    # a lock is not corruption: the file stays exactly where it is
    assert db.exists()
    assert not db.with_name(db.name + ".bak").exists()
    # nothing was written
    assert profdb.read_profile_dict_from_db(PROFILE) == {"poi_done": ["kept"]}
    # the same batch lands once the lock is gone
    assert profdb.apply_profile_writes(PROFILE, {"poi_done": ["new"]}) \
        == {"poi_done": ["new"]}


def test_patient_write_waits_for_a_short_lock_and_then_lands(moddata):
    """The default path waits out a brief lock instead of losing the batch.

    The lock is released 0.5 s in, from another thread, while the
    patient write (busy_timeout 5 s) is still waiting for it. The
    batch must land once the lock goes - the recovery the instant
    path (busy_timeout_ms=0) deliberately does not attempt.
    """
    profdb.profile_dict_to_db(PROFILE, {"poi_done": ["kept"]})
    db = profdb.db_path(PROFILE)

    holder = sqlite3.connect(str(db), timeout=0, isolation_level=None,
                             check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")

    def _release():
        try:
            holder.execute("ROLLBACK")
        except sqlite3.DatabaseError:
            pass
        holder.close()

    releaser = threading.Timer(0.5, _release)
    releaser.start()
    try:
        result = profdb.apply_profile_writes(PROFILE, {"poi_done": ["new"]})
    finally:
        releaser.join()

    assert result == {"poi_done": ["new"]}
    assert profdb.read_profile_dict_from_db(PROFILE) == {"poi_done": ["new"]}


def test_data_tab_read_reports_busy_on_an_exclusively_locked_file(moddata):
    profdb.profile_dict_to_db(PROFILE, {"poi_done": ["kept"]})
    db = profdb.db_path(PROFILE)

    holder = sqlite3.connect(str(db), timeout=0, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")          # blocks readers too
    try:
        with pytest.raises(profdb.ProfileBusy):
            profdb.read_profile_items_page(PROFILE, limit=10)
        with pytest.raises(profdb.ProfileBusy):
            profdb.export_profile_text(PROFILE)
    finally:
        holder.execute("ROLLBACK")
        holder.close()

    # the file is untouched and still reads once the lock is gone
    assert db.exists()
    assert profdb.read_profile_items_page(PROFILE, limit=10)[1] == 1


# --- done wins over tracked ------------------------------------------------

def test_a_done_poi_is_never_rewritten_as_tracked(moddata):
    """The incremental write keeps a finished POI done.

    `set_poi_tracked` refuses a done id in the app, but the store must
    hold that rule on its own: a batch that names a done id in
    `poi_tracked` must not flip its one row to `tracked = 1, done = 0`
    (that would drop the finished work from `poi_done`). The other
    marks in the same batch still land.
    """
    done_id = "Z1_World_Chest_1"
    assert profdb.profile_dict_to_db(PROFILE, {"poi_done": [done_id]}) is True

    back = profdb.apply_profile_writes(
        PROFILE, {"poi_tracked": [done_id, "Z1_World_Chest_9"]})

    assert back == {"poi_done": [done_id],
                    "poi_tracked": ["Z1_World_Chest_9"]}
    assert _row_state(done_id) == (1, 0)
    assert _row_state("Z1_World_Chest_9") == (0, 1)
    assert [i for i, _t in profdb.list_poi_tracked_items(PROFILE)] \
        == ["Z1_World_Chest_9"]


def test_done_wins_when_both_lists_share_a_batch(moddata):
    """Key order in one batch cannot flip a done row to tracked."""
    done_id = "Z1_World_Chest_1"
    for writes in ({"poi_tracked": [done_id], "poi_done": [done_id]},
                   {"poi_done": [done_id], "poi_tracked": [done_id]}):
        profdb.delete_profile_db(PROFILE)

        back = profdb.apply_profile_writes(PROFILE, writes)

        assert back == {"poi_done": [done_id]}
        assert _row_state(done_id) == (1, 0)


# --- backup and restore ----------------------------------------------------

def test_snapshot_is_a_readable_copy_and_restore_brings_the_rows_back(moddata, tmp_path):
    data = {"poi_done": ["a", "b"], "dps_best": {"Kohan": 10}}
    assert profdb.profile_dict_to_db(PROFILE, data) is True

    copy = tmp_path / "snapshot.db"
    assert profdb.snapshot_profile_db(PROFILE, copy) is True
    assert copy.exists()
    assert _quick_check(copy) == "ok"
    assert _done_ids(copy, "poi_done") == ["a", "b"]

    # the live file moves on, the copy does not
    profdb.profile_dict_to_db(PROFILE, {"poi_done": ["a"]})
    assert profdb.read_profile_dict_from_db(PROFILE) == {"poi_done": ["a"]}

    assert profdb.restore_profile_db(PROFILE, copy) is True
    assert profdb.read_profile_dict_from_db(PROFILE) == {
        "poi_done": ["a", "b"], "dps_best": {"Kohan": 10}}


def test_snapshot_and_restore_refuse_a_missing_file(moddata, tmp_path):
    assert profdb.snapshot_profile_db(PROFILE, tmp_path / "none.db") is False
    assert not (tmp_path / "none.db").exists()

    profdb.profile_dict_to_db(PROFILE, {"poi_done": ["kept"]})
    assert profdb.restore_profile_db(PROFILE, tmp_path / "missing.db") is False
    assert profdb.read_profile_dict_from_db(PROFILE) == {"poi_done": ["kept"]}


def test_two_backups_in_one_second_never_overwrite(moddata, monkeypatch):
    """Two copies made in the same second get two names, not one file.

    The migration bank and the snapshot rotation both write
    `profile_<name>-<stamp>.db`. A one-second stamp made the second copy
    land on the first copy's name and replace it. The clock is frozen
    here, so both calls see the very same second.
    """
    assert profdb.profile_dict_to_db(PROFILE, {"poi_done": ["a"]}) is True
    fixed = profdb.datetime(2026, 1, 2, 3, 4, 5, 678901)

    class _Frozen:
        @staticmethod
        def now():
            return fixed

    monkeypatch.setattr(profdb, "datetime", _Frozen)

    assert profdb._make_profile_db_backup(PROFILE) is True
    assert profdb.profile_dict_to_db(
        PROFILE, {"poi_done": ["a", "b"]}) is True
    assert profdb._make_profile_db_backup(PROFILE) is True

    copies = sorted(_backup_dir(moddata).glob(f"profile_{PROFILE}-*.db"))
    assert len(copies) == 2
    assert copies[0].name != copies[1].name
    # the rotation reads the profile name from the two dashes on the right
    assert [c.stem[len("profile_"):].rsplit("-", 2)[0] for c in copies] \
        == [PROFILE, PROFILE]
    # the first copy still holds its own rows: it was not overwritten
    assert _done_ids(copies[0], "poi_done") == ["a"]
    assert _done_ids(copies[1], "poi_done") == ["a", "b"]
    assert _quick_check(copies[0]) == "ok"
    assert _quick_check(copies[1]) == "ok"


def test_a_second_archive_in_one_second_never_overwrites_the_first(moddata, monkeypatch):
    """The banked legacy JSON gets the same unique-name rule as the .db copies.

    A failed archive leaves the JSON in place; the retry inside the
    same second must not replace the JSON already banked under the
    plain `.migrated` name. The clock is frozen, so both archives
    see the very same second.
    """
    jp = profdb.json_path(PROFILE)
    fixed = profdb.datetime(2026, 1, 2, 3, 4, 5, 678901)

    class _Frozen:
        @staticmethod
        def now():
            return fixed

    monkeypatch.setattr(profdb, "datetime", _Frozen)

    _write_json(jp, {"poi_done": ["first"]})
    assert profdb._archive_migrated_json(PROFILE, jp) is True
    _write_json(jp, {"poi_done": ["second"]})
    assert profdb._archive_migrated_json(PROFILE, jp) is True

    archived = sorted(_backup_dir(moddata).glob("progress_*.json.migrated*"))
    assert len(archived) == 2
    contents = {json.loads(p.read_text(encoding="utf-8"))["poi_done"][0]
                for p in archived}
    assert contents == {"first", "second"}


def test_restored_copy_is_the_backup_a_failed_archive_left_behind(moddata):
    """The migration's own copy restores cleanly - the archive is real data."""
    jp = profdb.json_path(PROFILE)
    data = _sample()
    _write_json(jp, data)
    assert profdb.migrate_profile_json(PROFILE) is True

    copies = sorted(_backup_dir(moddata).glob(f"profile_{PROFILE}-*.db"))
    assert len(copies) == 1
    profdb.delete_profile_db(PROFILE)
    assert profdb.read_profile_dict_from_db(PROFILE) is None

    assert profdb.restore_profile_db(PROFILE, copies[0]) is True
    assert profdb.read_profile_dict_from_db(PROFILE) == profdb._canonical_profile(data)
