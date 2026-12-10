"""SQLite-backed per-character profile store (config/profiles.py's backend).

One `profile_<name>.db` file per character replaces the legacy
`progress_<name>.json`: list data (poi_done, dungeon_orb_done,
entity_hidden_units, ...) lives as rows in `items` (POI rows carry a
`poi_type` word - chest/orb/beacon... - so `poi_done` is not one merged
list, and a row the user wants to track but has not finished yet carries
`tracked = 1` with `done = 0`), dict/scalar data
(dps/speedrun bests) as JSON text in `records`, and migration markers in
`meta`. Profile changes stay in memory and land in one batch write
(see `apply_profile_writes`), never one write per change.

Connections are short-lived (open per operation) so the app, tests
and backup copies never hold a lock longer than one call. The journal
mode is DELETE (rollback journal): a write goes straight into the
.db file, and the small journal file exists only during that write
and is removed at commit. There are no -wal/-shm side files during
play and no checkpoint writes on close - one .db file per character,
and far fewer writes than WAL mode. synchronous=FULL makes each save
wait until the disk confirms it, so a crash or power loss cannot
leave a half-written database. checkpoint_all_profile_dbs() is the
clean-close check that also converts any old WAL database to this
mode. A corrupt database is moved aside (`*.bak`, via
runtime.persist.backup_corrupt) and the read returns None — never
silently deleted, never raised to callers.
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from .store import config_dir

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS items ("
    " kind TEXT NOT NULL,"
    " item_id TEXT NOT NULL,"
    " poi_type TEXT,"
    " tracked INTEGER NOT NULL DEFAULT 0,"
    " done INTEGER NOT NULL DEFAULT 1,"
    " PRIMARY KEY (kind, item_id))",
    "CREATE TABLE IF NOT EXISTS records ("
    " key TEXT PRIMARY KEY,"
    " value TEXT)",
    "CREATE TABLE IF NOT EXISTS meta ("
    " key TEXT PRIMARY KEY,"
    " value TEXT)",
)


def db_path(profile: str) -> Path:
    return config_dir() / f"profile_{profile}.db"


def json_path(profile: str) -> Path:
    return config_dir() / f"progress_{profile}.json"


def profile_db_exists(profile: str) -> bool:
    return db_path(profile).exists()


def profile_store_stamp(profile: str):
    """Change stamp for the whole on-disk profile store.

    The database uses the rollback journal (DELETE mode): a committed
    write lands straight in the `.db` file, and the journal file exists
    only during the write itself. The stamp still covers the legacy
    `-wal`/`-shm` sidecars of a not-yet-converted WAL database, so no
    second copy's write is missed either way. Per file it is
    (mtime_ns, size), None when absent. It only ever answers "did
    anything change" — it is one stat per file, no read."""
    path = db_path(profile)
    parts = []
    for suffix in ("", "-wal", "-shm"):
        try:
            st = path.with_name(path.name + suffix).stat()
            parts.append((st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append(None)
    if parts[0] is None and parts[1] is None:
        return None       # no database and no journal: nothing stored
    return tuple(parts)


def _is_locked_error(exc: BaseException) -> bool:
    """True for a busy/locked database: the file is healthy, another
    writer just holds it. Such a file is waited on briefly (the busy
    timeout does the waiting) and then reported, never moved aside."""
    msg = str(exc or "").lower()
    return "locked" in msg or "busy" in msg


def _move_corrupt_aside(path: Path) -> None:
    """Move a corrupt db file aside as `.bak` (never delete silently)."""
    try:
        from ..runtime.persist import backup_corrupt
        backup_corrupt(path)
    except Exception:
        try:
            path.replace(path.with_suffix(path.suffix + ".bak"))
        except OSError:
            pass
    if path.exists():
        # backup_corrupt swallowed a failure (target locked?): try once
        # more under a fresh connection-free name before giving up, so a
        # corrupt file is never left to poison every later open.
        try:
            path.replace(path.with_name(path.name + ".bak"))
        except OSError:
            pass
    # Stale WAL sidecars would poison a fresh database created at the same
    # path, so they go with the corrupt main file.
    for suffix in ("-wal", "-shm"):
        side = path.with_name(path.name + suffix)
        try:
            side.unlink(missing_ok=True)
        except OSError:
            pass


def _connect(path: Path, busy_timeout_ms: int = 5000) -> sqlite3.Connection:
    # The connect() timeout is the lock wait that applies BEFORE the
    # busy_timeout PRAGMA below runs, so it must follow the same
    # setting: busy_timeout_ms=0 (the HUD instant path) opens with a
    # zero timeout and can never wait on a locked file at all, while
    # the patient default keeps its old 30 s connect timeout.
    _ms = max(0, int(busy_timeout_ms))
    _timeout = (_ms / 1000.0) if _ms else 0.0
    if _ms >= 5000:
        _timeout = 30.0
    conn = sqlite3.connect(str(path), timeout=_timeout, isolation_level=None)
    try:
        conn.execute(f"PRAGMA busy_timeout={_ms}")
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA synchronous=FULL")
    except Exception:
        # Close before re-raising: an unclosed connection stays alive via
        # the traceback and blocks the corrupt-file rename on Windows.
        conn.close()
        raise
    return conn


def _close_conn(conn) -> None:
    """Close a connection. Never raises.

    There is no checkpoint here on purpose: the rollback journal needs
    none (committed writes are already in the .db file), and skipping
    it keeps plain reads from writing anything at all."""
    if conn is None:
        return
    try:
        conn.close()
    except Exception:
        pass


def _ensure_schema(conn: sqlite3.Connection) -> None:
    for stmt in _SCHEMA:
        conn.execute(stmt)
    # Old databases (before the poi_type / tracked columns) gain them
    # here: one ALTER each, existing rows read back with a NULL type and
    # tracked = 0 (not tracked) until the next write of that kind stamps
    # their real type. Typed readers (list_poi_done_items, the Data
    # tab) classify a NULL/`unknown` type on read, so an old row still
    # shows its real type - the stored NULL is filled in only by a later
    # write, never by a read. Schema-only - no row is rewritten, so a
    # plain read still writes nothing but these one-time column adds.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(items)")}
    if "poi_type" not in cols:
        conn.execute("ALTER TABLE items ADD COLUMN poi_type TEXT")
    if "tracked" not in cols:
        conn.execute(
            "ALTER TABLE items ADD COLUMN tracked INTEGER NOT NULL DEFAULT 0")


def open_profile_db(profile: str, create: bool = True) -> sqlite3.Connection | None:
    """Open the profile database (schema created when absent).

    Returns None when `create=False` and the file does not exist, or when
    the file is corrupt (it is moved aside as `.bak` first). The caller owns
    the connection and must close it.
    """
    path = db_path(profile)
    if not create and not path.exists():
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = None
    try:
        conn = _connect(path)
        _ensure_schema(conn)
        return conn
    except sqlite3.DatabaseError as exc:
        if conn is not None:
            conn.close()
        if _is_locked_error(exc):
            return None       # busy, not corrupt: file stays put
        _move_corrupt_aside(path)
        return None


def _clean_items(value) -> list[str]:
    """List values as the JSON writer kept them: deduped, sorted, strings."""
    out = set()
    for x in value or []:
        if x is None:
            continue
        s = str(x)
        if s:
            out.add(s)
    return sorted(out)


def _dict_from_conn(conn: sqlite3.Connection) -> dict:
    """The full profile dict off an OPEN connection.

    Done rows per kind as sorted id lists, the tracked overlay as
    `poi_tracked`, then the record rows. The caller opens the
    connection (schema ensured, or read-only); this reads the table
    and column set itself, so both readers share one walk.
    """
    data: dict = {}
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "items" not in tables:
        return data
    kinds: dict[str, list[str]] = {}
    for kind, item_id in conn.execute(
            "SELECT kind, item_id FROM items WHERE done = 1"
            " ORDER BY kind, item_id"):
        kinds.setdefault(kind, []).append(item_id)
    for kind in sorted(kinds):
        data[kind] = sorted(set(kinds[kind]))
    if "tracked" in _item_cols(conn):
        # One (kind, item_id) row per id, and done = 0 here, so a tracked
        # id can never also be a done id: no dedupe needed on read.
        tracked_ids = [item_id for (item_id,) in conn.execute(
            "SELECT item_id FROM items WHERE done = 0 AND tracked = 1"
            " AND kind = 'poi_done' ORDER BY item_id")]
        if tracked_ids:
            data["poi_tracked"] = tracked_ids
    if "records" in tables:
        for key, raw in conn.execute("SELECT key, value FROM records"):
            try:
                data[key] = json.loads(raw)
            except (TypeError, ValueError):
                continue      # one bad row must not lose the rest
    return data


def read_profile_dict_from_db(profile: str,
                               busy_timeout_ms: int = 5000) -> dict | None:
    """Full profile dict from the database, or None (missing/unreadable).

    List kinds come back as sorted item_id lists (done rows only, matching
    the JSON cleaning that dropped empty lists); records are parsed back
    from their JSON text. Never raises.

    Tracked-but-not-done POI ids ride along as one extra ``poi_tracked``
    list: a tracked row (`done = 0, tracked = 1`, kind `poi_done` in the
    database) is NOT in `poi_done`, so every older reader keeps seeing
    exactly the done list it always saw, while the tracked ids are still
    in memory (and in backups, which read this dict) for the features
    that want them. Rows already in `poi_done` are never repeated there.
    """
    path = db_path(profile)
    if not path.exists():
        return None
    conn = None
    corrupt = False
    try:
        conn = _connect(path, busy_timeout_ms=busy_timeout_ms)
        _ensure_schema(conn)
        return _dict_from_conn(conn)
    except sqlite3.DatabaseError as exc:
        if not _is_locked_error(exc):
            corrupt = True
        return None
    except OSError:
        return None
    finally:
        _close_conn(conn)
        # A corrupt file is moved aside only AFTER its connection is
        # closed: on Windows an open handle blocks the rename, and a
        # failed CREATE TABLE leaves the connection live in the handler.
        if corrupt:
            _move_corrupt_aside(path)


TRACKED_KIND = "poi_done"
"""The only list kind whose rows can be tracked-but-not-done."""


def _item_rows(key: str, value, types: dict | None = None) -> list[tuple]:
    """`(kind, item_id, poi_type, tracked, done)` rows for one list value.

    `types` ({item_id: type}) carries the classifier's verdicts from the
    caller (config/profiles.py stamps them at flush time); without it
    the type stays NULL and reads back as `unknown`. Only `poi_done`
    rows get a type - every other list kind keeps NULL types.

    The tracking overlay: a `poi_tracked` value writes rows under the
    SAME kind (`poi_done`) with `done = 0, tracked = 1`, so the saved
    POI id is a real row the database can filter on (kind + type +
    state) without ever entering the `poi_done` done list. The caller
    passes `types` for the `poi_tracked` key too, so a tracked row
    carries the same type word a done row would. The (kind, item_id)
    key is shared, so an id in BOTH lists is one row: done wins -
    `_write_all` drops the tracked copy, and the incremental write
    ignores a tracked insert that conflicts with a done row.
    """
    items = _clean_items(value)
    if key == TRACKED_KIND and types:
        return [(key, item, types.get(item), 0, 1) for item in items]
    if key == "poi_tracked":
        return [(TRACKED_KIND, item, (types or {}).get(item), 1, 0)
                for item in items]
    return [(key, item, None, 0, 1) for item in items]


def _write_all(conn: sqlite3.Connection, data: dict,
               types_by_kind: dict | None = None) -> None:
    """Full-replace write onto an open connection (caller holds the txn).

    `types_by_kind` ({kind: {item_id: type}}) is the optional typed
    overlay from the caller; see `_item_rows`.
    """
    conn.execute("DELETE FROM items")
    conn.execute("DELETE FROM records")
    for key, value in (data or {}).items():
        if key == "poi_tracked" and "poi_done" in (data or {}):
            # Same rows under another kind: the tracked overlay lands
            # after the done rows (dict order from the caller is not
            # guaranteed), so a tracked id can never be deleted by the
            # done write that follows it in this loop.
            continue
        if isinstance(value, list):
            rows = _item_rows(key, value, (types_by_kind or {}).get(key))
            if rows:
                conn.executemany(
                    "INSERT OR REPLACE INTO items"
                    " (kind, item_id, poi_type, tracked, done) VALUES (?, ?, ?, ?, ?)",
                    rows)
        elif value:        # dict or scalar; empty/falsy writes no row
            conn.execute(
                "INSERT OR REPLACE INTO records (key, value) VALUES (?, ?)",
                (key, json.dumps(value, ensure_ascii=False, sort_keys=True)))
    tracked = (data or {}).get("poi_tracked")
    if isinstance(tracked, list) and tracked:
        done_ids = set(_clean_items((data or {}).get("poi_done")))
        rows = [r for r in _item_rows(
            "poi_tracked", tracked, (types_by_kind or {}).get("poi_tracked"))
            if r[1] not in done_ids]
        if rows:
            conn.executemany(
                "INSERT OR REPLACE INTO items"
                " (kind, item_id, poi_type, tracked, done)"
                " VALUES (?, ?, ?, ?, ?)",
                rows)


def _run_write(profile: str, write_fn, busy_timeout_ms: int = 5000,
               retry_locked: bool = True) -> bool:
    """Run `write_fn(conn)` in one IMMEDIATE transaction, retrying once on a
    fresh database when the existing file turns out corrupt.

    `busy_timeout_ms` bounds how long SQLite waits for a locked file.
    The HUD flush path passes 0: try once, fail at once on a lock, and
    let the caller keep the batch pending for the next drumbeat - the
    HUD never waits seconds behind the lock (`retry_locked=False` also
    skips the 0.25 s sleep-retry). The default keeps the old patient
    behaviour for every non-HUD caller."""
    path = db_path(profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(2):
        conn = None
        try:
            conn = _connect(path, busy_timeout_ms=busy_timeout_ms)
            _ensure_schema(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                write_fn(conn)
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.DatabaseError:
                    pass
                raise
            return True
        except sqlite3.OperationalError as exc:
            # Locked (past busy_timeout), no table, disk trouble: the
            # file itself is fine - never move it aside. A lock gets
            # one brief wait and one retry, so a momentary second
            # writer costs a pause, not the batch; still locked then
            # fails so the caller keeps the batch pending and retries
            # later (the file is reported by the False return, never
            # treated as empty or corrupt).
            _close_conn(conn)
            conn = None
            if _is_locked_error(exc) and attempt == 0 and retry_locked:
                time.sleep(0.25)
                continue
            return False
        except sqlite3.DatabaseError:
            _close_conn(conn)
            conn = None
            _move_corrupt_aside(path)
            if attempt == 1:
                return False
        finally:
            _close_conn(conn)
    return False


def profile_dict_to_db(profile: str, data: dict,
                       types_by_kind: dict | None = None) -> bool:
    """Full replace: the database afterwards holds exactly `data` (cleaned
    like the JSON writer: empty lists/dicts dropped, lists deduped/sorted).
    Kinds present in the database but absent from `data` are deleted.
    `types_by_kind` ({kind: {item_id: type}}) stamps POI types - see
    `_item_rows`; without it, poi_done rows keep no type. Returns the
    write outcome (callers may ignore it)."""
    return _run_write(profile, lambda conn: _write_all(conn, data, types_by_kind))


def _apply_one(conn: sqlite3.Connection, key: str, value,
               types: dict | None = None) -> None:
    """One key change in an open transaction: a list replaces that kind's
    rows; a dict/scalar upserts one record row (empty/falsy deletes it).
    `types` ({item_id: type}) stamps POI types - see `_item_rows`.

    Done wins: a `poi_tracked` write never rewrites a finished POI -
    its insert ignores a conflict, so the one (kind, item_id) row
    stays `done = 1, tracked = 0`. A full replace (`_write_all`) needs
    no such guard: it clears the table first, so no done row survives
    it, and it drops tracked ids that are also done.
    """
    if isinstance(value, list):
        db_kind = TRACKED_KIND if key == "poi_tracked" else key
        if db_kind == TRACKED_KIND:
            # Clearing either POI list clears only ITS state rows: the
            # done write keeps tracked rows, the tracked write keeps
            # done rows (the two lists are independent).
            conn.execute(
                "DELETE FROM items WHERE kind = ? AND done = ?",
                (db_kind, 0 if key == "poi_tracked" else 1))
        else:
            conn.execute("DELETE FROM items WHERE kind = ?", (key,))
        rows = _item_rows(key, value, types)
        if rows:
            # Done wins: the DELETE above removed only tracked rows, so
            # a tracked insert that meets an existing row meets a done
            # one. OR IGNORE leaves that row untouched (done = 1,
            # tracked = 0, its stored type kept); every other insert
            # here replaces, as before.
            verb = ("INSERT OR IGNORE" if key == "poi_tracked"
                    else "INSERT OR REPLACE")
            conn.executemany(
                verb +
                " INTO items"
                " (kind, item_id, poi_type, tracked, done) VALUES (?, ?, ?, ?, ?)",
                rows)
    elif value:            # dict or scalar; empty/falsy deletes the row
        conn.execute(
            "INSERT OR REPLACE INTO records (key, value) VALUES (?, ?)",
            (key, json.dumps(value, ensure_ascii=False, sort_keys=True)))
    else:
        conn.execute("DELETE FROM records WHERE key = ?", (key,))


def apply_profile_write(profile: str, key: str, value,
                        types: dict | None = None) -> dict:
    """Single-key change only; returns the full current profile dict.

    Never raises. Exists for one-off writes (the PB purge); profile
    changes during play go through the batch flush instead.
    `types` ({item_id: type}) stamps POI types - see `_item_rows`.
    """
    return apply_profile_writes(profile, {key: value},
                                types_by_kind={key: types} if types else None) or {}


def apply_profile_writes(profile: str, writes: dict,
                         types_by_kind: dict | None = None,
                         busy_timeout_ms: int = 5000,
                         retry_locked: bool = True) -> dict | None:
    """Many-key change in ONE transaction; returns the current profile dict.

    Only the keys in `writes` are touched. None = write/read-back failed
    (caller keeps the changes pending and retries). Never raises.
    `types_by_kind` ({kind: {item_id: type}}) stamps POI types on the
    list rows it covers - see `_item_rows`; kinds without types keep
    NULL (read back as `unknown`).

    `busy_timeout_ms` / `retry_locked` pass through to `_run_write`:
    the HUD flush path uses 0 / False so a locked file fails at once
    and the batch stays pending for the next orb-tick drumbeat.
    """
    def _apply(conn: sqlite3.Connection) -> None:
        for key, value in (writes or {}).items():
            _apply_one(conn, key, value, (types_by_kind or {}).get(key))

    if not _run_write(profile, _apply, busy_timeout_ms=busy_timeout_ms,
                      retry_locked=retry_locked):
        return None
    # Read-back with the SAME no-wait setting: busy_timeout_ms=0/opens
    # with timeout 0, so a lock taken between write and read also
    # fails at once (None = caller keeps the batch pending), instead
    # of waiting seconds behind the patient timeout.
    return read_profile_dict_from_db(profile,
                                     busy_timeout_ms=busy_timeout_ms)


def get_profile_meta(profile: str) -> dict:
    """The `meta` table as a dict ({} when the database is missing/bad)."""
    path = db_path(profile)
    if not path.exists():
        return {}
    conn = None
    try:
        conn = _connect(path)
        _ensure_schema(conn)
        return {k: v for k, v in
                conn.execute("SELECT key, value FROM meta")}
    except (sqlite3.DatabaseError, OSError):
        return {}
    finally:
        _close_conn(conn)


def _set_meta(profile: str, pairs: dict) -> None:
    def _apply(conn: sqlite3.Connection) -> None:
        conn.executemany(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            [(k, str(v)) for k, v in pairs.items()])
    _run_write(profile, _apply)


def _canonical_profile(data: dict) -> dict:
    """A profile dict cleaned exactly the way a database round-trip
    returns it (lists deduped/sorted/stringified, empty dropped) - the
    shape a migration verifies its copy against."""
    out: dict = {}
    for key, value in (data or {}).items():
        if isinstance(value, list):
            items = _clean_items(value)
            if items:
                out[key] = items
        elif isinstance(value, dict):
            if value:
                out[key] = value
        elif value:
            out[key] = value
    return out


def profile_db_backup_dir() -> Path:
    d = config_dir() / "db_backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def unique_profile_db_backup_path(profile: str) -> Path:
    """A fresh `db_backups/profile_<name>-<stamp>.db` path.

    The stamp carries microseconds, so two copies made in one second get
    two names instead of one file that overwrites the other. A name that
    already exists (a coarse clock, or a copy made in the same
    microsecond) takes a short zero-padded `_02`, `_03`, ... suffix.
    Every name keeps the `profile_<name>-<stamp>.db` shape and the
    `-`-split the snapshot rotation uses, and name order stays time
    order.
    """
    dest_dir = profile_db_backup_dir()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S%f")
    path = dest_dir / f"profile_{profile}-{stamp}.db"
    n = 1
    while path.exists():
        n += 1
        path = dest_dir / f"profile_{profile}-{stamp}_{n:02d}.db"
    return path


def _make_profile_db_backup(profile: str) -> bool:
    """One timestamped database copy in db_backups/ (the same copies the
    snapshot rotation keeps), verified readable before it counts. The
    name is unique (see `unique_profile_db_backup_path`), so a second
    copy made in the same second never overwrites the first."""
    dest = unique_profile_db_backup_path(profile)
    if not snapshot_profile_db(profile, dest):
        return False
    try:
        conn = sqlite3.connect(f"file:{dest.as_posix()}?mode=ro", uri=True)
        try:
            ok = conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        finally:
            conn.close()
    except (sqlite3.DatabaseError, OSError):
        return False
    return ok and dest.exists()


def _archive_migrated_json(profile: str, jp: Path) -> bool:
    """Move the legacy JSON beside the database backups (kept on disk
    there, never deleted), so the data folder root holds no *.migrated
    pile. Same-folder move; False leaves the file where it was."""
    dest = profile_db_backup_dir() / (jp.name + ".migrated")
    if dest.exists():
        # Same rule as the database copies: a one-second stamp would let
        # a retry inside that second overwrite the banked JSON.
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S%f")
        dest = profile_db_backup_dir() / f"{jp.name}.migrated-{stamp}"
        n = 1
        while dest.exists():
            n += 1
            dest = profile_db_backup_dir() / (
                f"{jp.name}.migrated-{stamp}_{n:02d}")
    try:
        jp.replace(dest)
    except OSError:
        return False
    return dest.exists() and not jp.exists()


def _backup_and_archive(profile: str, jp: Path) -> bool:
    """Backup first, archive second: the old JSON leaves the data folder
    only once a verified database backup copy exists beside it. A failed
    backup (or a failed move) leaves the JSON exactly where it was."""
    if not _make_profile_db_backup(profile):
        return False
    if jp.exists():
        return _archive_migrated_json(profile, jp)
    return True


def migrate_profile_json(profile: str) -> bool:
    """One-time JSON -> database migration for one profile.

    Copies `progress_<profile>.json` into the database and verifies the
    copy (the read-back must equal the cleaned source). Only then - with
    a verified backup copy of the new database in db_backups/ - is the
    old JSON moved into that backup folder (kept there, never deleted),
    so the data folder root never accumulates *.migrated files. A failed
    backup or move leaves the JSON in place for the next touch to retry.
    Returns True only when this call migrated. Idempotent: an existing
    populated database is left alone (its stray legacy JSON, if any, is
    archived the same way).
    """
    jp = json_path(profile)
    if get_profile_meta(profile).get("migrated") == "1":
        # Already migrated: clear a stray legacy JSON a failed archive
        # left behind (the database is the primary store; it stays
        # readable-checked and backup-gated before the move).
        if jp.exists() and profile_db_exists(profile) \
                and read_profile_dict_from_db(profile) is not None:
            _backup_and_archive(profile, jp)
        return False
    if profile_db_exists(profile):
        existing = read_profile_dict_from_db(profile)
        if existing:
            if jp.exists():
                _backup_and_archive(profile, jp)
            _set_meta(profile, {"migrated": "1"})
            return False
    if not jp.exists():
        return False
    try:
        data = json.loads(jp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    profile_dict_to_db(profile, data)
    written = read_profile_dict_from_db(profile)
    if written is None or _canonical_profile(written) != _canonical_profile(data):
        return False             # copy did not verify: JSON stays untouched
    _set_meta(profile, {
        "migrated": "1",
        "migrated_from": jp.name,
        "migrated_at": datetime.now().isoformat(timespec="seconds"),
    })
    # Verified copy in hand: bank a backup copy, then archive the JSON
    # beside it. Either failing leaves the JSON in place (retry next
    # touch via the migrated=1 branch above); the database is durable.
    if _backup_and_archive(profile, jp):
        _set_meta(profile, {"migrated_json": "db_backups/" + jp.name + ".migrated"})
    return True


def checkpoint_profile_db(profile: str) -> bool:
    """Clean-close check for one profile database.

    Opens the database in DELETE journal mode — which converts an old
    WAL database if this is the last connection, folding its -wal file
    into the .db file so SQLite removes -wal/-shm itself — then closes
    it. Returns True when only the .db file remains. Never raises, and
    never unlinks a sidecar by hand; a database already in DELETE mode
    (the normal case now) is a read-only no-op."""
    path = db_path(profile)
    if not path.exists():
        return False
    conn = None
    try:
        conn = _connect(path)
        _ensure_schema(conn)
        conn.execute("PRAGMA journal_mode=DELETE").fetchone()
    except (sqlite3.DatabaseError, OSError):
        return False
    finally:
        _close_conn(conn)
    return not (path.with_name(path.name + "-wal").exists()
                or path.with_name(path.name + "-shm").exists())


def checkpoint_all_profile_dbs() -> list[str]:
    """Clean-close check for every character database in the data folder.

    One `profile_<name>.db` per character, no side files beside them.
    Returns the profiles confirmed clean. Never raises."""
    cleaned: list[str] = []
    try:
        paths = sorted(config_dir().glob("profile_*.db"))
    except OSError:
        return cleaned
    for path in paths:
        profile = path.stem[len("profile_"):]
        if checkpoint_profile_db(profile):
            cleaned.append(profile)
    return cleaned


def snapshot_profile_db(profile: str, dest_path: Path) -> bool:
    """Safe copy of the live database to `dest_path` via the SQLite backup
    API (a concurrent write cannot corrupt the copy). False when there is
    no database or the copy fails. Never raises."""
    path = db_path(profile)
    if not path.exists():
        return False
    src = None
    dst = None
    try:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        src = _connect(path)
        _ensure_schema(src)
        dst = _connect(Path(dest_path))
        src.backup(dst)
        return True
    except (sqlite3.DatabaseError, OSError):
        return False
    finally:
        _close_conn(dst)
        _close_conn(src)


def restore_profile_db(profile: str, src_path: Path) -> bool:
    """Replace the live database with a copy of `src_path` (backup API).
    False on any failure. Never raises."""
    src_file = Path(src_path)
    if not src_file.exists():
        return False
    src = None
    dst = None
    try:
        path = db_path(profile)
        path.parent.mkdir(parents=True, exist_ok=True)
        src = _connect(src_file)
        dst = _connect(path)
        src.backup(dst)
        return True
    except (sqlite3.DatabaseError, OSError):
        return False
    finally:
        _close_conn(dst)
        _close_conn(src)


def delete_profile_db(profile: str) -> bool:
    """Delete the profile database file (and its WAL sidecars)."""
    path = db_path(profile)
    ok = True
    for suffix in ("", "-wal", "-shm"):
        try:
            path.with_name(path.name + suffix).unlink(missing_ok=True)
        except OSError:
            ok = False
    return ok


# One page of the Data tab's item rows. The tab shows a bounded page
# (100 rows) and asks for the next page only when the player scrolls to
# the end or clicks "Show more" - opening the tab must never read the
# whole database (900+ rows) at once.
DATA_TAB_PAGE_ROWS = 100


class ProfileBusy(Exception):
    """The profile file is busy (locked by the game save path).

    Raised by the read-only Data tab reader only. The file is healthy
    and stays exactly where it is: the tab shows a short message and
    carries on. Nothing is closed, moved, rewritten or repaired."""


def _connect_readonly(path: Path) -> sqlite3.Connection:
    """A read-only connection: no write lock, no schema setup, no
    journal writes. The file can only be read through it - any write
    attempt fails at SQLite level, so this path can never touch the
    profile file for writing. A short busy timeout (0.25 s) makes a
    read back off and report busy at once instead of waiting on - or
    blocking - the game's save."""
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True,
                           timeout=0.25, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout=250")
    except Exception:
        conn.close()
        raise
    return conn


def _item_cols(conn: sqlite3.Connection) -> set:
    """Columns present in `items` (an old database may lack poi_type /
    tracked - a read never adds them, so the reader adapts instead)."""
    return {r[1] for r in conn.execute("PRAGMA table_info(items)")}


def _classify_rows(rows) -> list[tuple[str, str, bool, str, bool]]:
    """(kind, item_id, done, poi_type, tracked) rows as the Data tab
    shows them: a missing stored type (older database) is classified
    on read here and never written back."""
    classify = None
    out = []
    for k, i, d, ty, tr in rows:
        ptype = ty or ""
        if k == TRACKED_KIND and (not ptype or ptype == "unknown"):
            if classify is None:
                try:
                    from ..geo.poi_types import classify_poi_id
                    classify = classify_poi_id
                except Exception:
                    classify = False
            if classify:
                try:
                    ptype = classify(i)
                except Exception:
                    ptype = "unknown"
            else:
                ptype = "unknown"
        out.append((k, i, bool(d), ptype or "unknown", bool(tr)))
    return out


def read_profile_items_page(profile: str, limit: int = DATA_TAB_PAGE_ROWS,
                            offset: int = 0, want_state: str = "",
                            want_type: str = "") -> tuple[list, int]:
    """One bounded page of item rows, read-only, one profile at a time.

    Returns (rows, total) where rows are the classified
    (kind, item_id, done, poi_type, tracked) tuples for this page
    (ORDER BY kind, item_id, LIMIT/OFFSET) and total is the matching
    row count for the same filters. `want_state` is "" (both), "done"
    or "tracked"; `want_type` is "" (all types), a type word, or
    "beacon" (obelisk + respawn together). Zone filtering stays in the
    tab: zones come from the static indexes, not the file.

    The connection opens read-only, reads this one page, and closes
    before returning - never two open together, never kept after the
    call. A busy file raises ProfileBusy (caught by the tab, which
    shows a short message and carries on); a missing file reads as
    ([], 0). The file is never touched for writing here: no schema
    setup, no migration, no repair."""
    path = db_path(profile)
    if not path.exists():
        return [], 0
    limit = max(1, int(limit or 0) or DATA_TAB_PAGE_ROWS)
    offset = max(0, int(offset or 0))
    conn = None
    try:
        conn = _connect_readonly(path)
        cols = _item_cols(conn)
        if "items" not in {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}:
            return [], 0
        has_type = "poi_type" in cols
        has_tracked = "tracked" in cols
        sel_type = "poi_type" if has_type else "NULL"
        sel_tracked = "tracked" if has_tracked else "0"
        where, params = [], []
        if want_state == "done":
            where.append("done = 1")
        elif want_state == "tracked":
            where.append("done = 0")
            if has_tracked:
                where.append("tracked = 1")
        if want_type == "beacon":
            # Type covers poi_done rows only (other kinds carry NULL).
            # Untyped poi_done rows pass here too and are classified
            # in Python (an untyped obelisk must not vanish).
            if has_type:
                where.append("(poi_type IN ('obelisk', 'respawn')"
                             " OR poi_type IS NULL OR poi_type = 'unknown'"
                             " OR kind != 'poi_done')")
        elif want_type:
            if has_type:
                # Untyped rows (NULL / 'unknown' stored type) pass the
                # SQL filter and are classified in Python: the stored
                # NULL must not hide a row whose real type matches.
                where.append("(lower(poi_type) = ? OR poi_type IS NULL"
                             " OR poi_type = 'unknown'"
                             " OR kind != 'poi_done')")
                params.append(want_type.casefold())
        wsql = (" WHERE " + " AND ".join(where)) if where else ""
        total = conn.execute(
            f"SELECT COUNT(*) FROM items{wsql}", params).fetchone()[0]
        raw = conn.execute(
            f"SELECT kind, item_id, done, {sel_type}, {sel_tracked}"
            f" FROM items{wsql} ORDER BY kind, item_id LIMIT ? OFFSET ?",
            (*params, limit, offset)).fetchall()
        return _classify_rows(raw), int(total)
    except sqlite3.DatabaseError as exc:
        if _is_locked_error(exc):
            raise ProfileBusy(str(exc)) from exc
        return [], 0
    except OSError:
        return [], 0
    finally:
        _close_conn(conn)


def profile_item_facets(profile: str) -> tuple[dict, dict]:
    """(kind counts, type counts) for the Data tab's filter labels -
    small aggregate reads, still read-only and still one short
    connection. Never raises; a busy file reads as ({}, {})."""
    path = db_path(profile)
    if not path.exists():
        return {}, {}
    conn = None
    try:
        conn = _connect_readonly(path)
        if "items" not in {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}:
            return {}, {}
        kinds = {k: n for k, n in conn.execute(
            "SELECT kind, COUNT(*) FROM items GROUP BY kind")}
        types: dict[str, int] = {}
        if "poi_type" in _item_cols(conn):
            for ty, n in conn.execute(
                    "SELECT poi_type, COUNT(*) FROM items"
                    " WHERE kind = 'poi_done' GROUP BY poi_type"):
                if ty and ty != "unknown":
                    types[ty] = types.get(ty, 0) + int(n)
            # Untyped rows (older databases) are classified here, one
            # bounded page of ids at a time - the filter labels must
            # name the same types the rows show. Modern databases have
            # no such rows, so this costs one empty page.
            classify = None
            try:
                from ..geo.poi_types import classify_poi_id
                classify = classify_poi_id
            except Exception:
                classify = None
            off = 0
            while True:
                ids = [r[0] for r in conn.execute(
                    "SELECT item_id FROM items WHERE kind = 'poi_done'"
                    " AND (poi_type IS NULL OR poi_type = 'unknown')"
                    " ORDER BY item_id LIMIT ? OFFSET ?",
                    (DATA_TAB_PAGE_ROWS, off))]
                if not ids:
                    break
                for iid in ids:
                    word = "unknown"
                    if classify is not None:
                        try:
                            word = classify(iid) or "unknown"
                        except Exception:
                            word = "unknown"
                    types[word] = types.get(word, 0) + 1
                off += len(ids)
                if len(ids) < DATA_TAB_PAGE_ROWS:
                    break
        return kinds, types
    except (sqlite3.DatabaseError, OSError):
        return {}, {}
    finally:
        _close_conn(conn)


def profile_rows_sig(profile: str) -> tuple[int, int]:
    """(size, mtime_ns) of the profile database, or (0, 0) when missing.

    The Data tab's per-profile cache key: a save changes one of the two,
    so a stale view can never outlive a write, and filter changes with
    no save between them never re-read the file. Never raises."""
    try:
        st = db_path(profile).stat()
        return (st.st_size, st.st_mtime_ns)
    except Exception:
        return (0, 0)


def list_profile_db_items(profile: str) -> list[tuple[str, str, bool, str, bool]]:
    """Every item row as (kind, item_id, done, poi_type, tracked), sorted
    by kind then id. `poi_type` is the stored type word; a `poi_done`
    row from an older database carries none (NULL), so it is classified
    on read here (`unknown` only when the classifier has nothing) -
    types shown are never rewritten by a read. Other kinds keep
    `unknown`. `tracked` marks a tracked-but-not-done POI row (state
    "tracked"), so filters can show done work and tracked work apart."""
    path = db_path(profile)
    if not path.exists():
        return []
    conn = None
    try:
        conn = _connect(path)
        _ensure_schema(conn)
        rows = conn.execute(
            "SELECT kind, item_id, done, poi_type, tracked FROM items"
            " ORDER BY kind, item_id").fetchall()
    except sqlite3.DatabaseError as exc:
        if not _is_locked_error(exc):
            _close_conn(conn)
            _move_corrupt_aside(path)
        return []
    except OSError:
        return []
    finally:
        _close_conn(conn)
    return _classify_rows(rows)


def list_poi_done_items_page(profile: str, limit: int = DATA_TAB_PAGE_ROWS,
                             offset: int = 0) -> tuple[list[tuple[str, str]], int]:
    """One page of (item_id, poi_type) for done poi_done rows, plus the
    done-row total. Read-only (see read_profile_items_page); used by the
    by-type accessors so one type lookup never loads the whole table."""
    rows, total = read_profile_items_page(
        profile, limit=limit, offset=offset, want_state="done")
    done = [(i, ty) for k, i, d, ty, _tr in rows if k == TRACKED_KIND and d]
    if total and len(rows) == total:
        return done, total
    # The page holds every kind; recount done rows exactly with one
    # more bounded read is wrong, so fall back to the page's own count
    # only when the page is the whole set - otherwise count via SQL.
    path = db_path(profile)
    if not path.exists():
        return done, 0
    conn = None
    try:
        conn = _connect_readonly(path)
        total_done = conn.execute(
            "SELECT COUNT(*) FROM items WHERE kind = 'poi_done' AND done = 1"
        ).fetchone()[0]
        return done, int(total_done)
    except (sqlite3.DatabaseError, OSError):
        return done, len(done)
    finally:
        _close_conn(conn)


def list_poi_done_items(profile: str) -> list[tuple[str, str]]:
    """The done poi_done rows as (item_id, poi_type), sorted by id.

    The typed view of the one merged done list: callers filter or count
    by type here, while `read_profile_dict_from_db` keeps returning the
    plain id list every older reader expects. A stored type wins
    as-is; a row without one (an old database not yet rewritten since
    the type column landed, or an id no index knows) reads as the
    classifier's verdict, `unknown` when even that has nothing. Never
    raises.
    """
    # Read-only page: stored word wins, else the classifier's
    # verdict, else `unknown` - same answer as before, one short
    # connection, closed before returning.
    try:
        rows, _total = read_profile_items_page(
            profile, limit=100000, want_state="done")
    except ProfileBusy:
        return []
    return [(item_id, ptype)
            for kind, item_id, done, ptype, _tracked in rows
            if kind == "poi_done" and done]


def list_poi_tracked_items(profile: str) -> list[tuple[str, str]]:
    """The tracked-but-not-done POI rows as (item_id, poi_type), sorted
    by id - the tracked half of the typed view (see
    `list_poi_done_items` for the done half). One (kind, item_id) row
    cannot be both done and tracked, so done rows never appear here.
    Types follow the same rule as the done view (stored word wins,
    else the classifier, else `unknown`). Never raises."""
    # Types come classified from read_profile_items_page (see there).
    try:
        rows, _total = read_profile_items_page(
            profile, limit=100000, want_state="tracked")
    except ProfileBusy:
        return []
    return [(item_id, ptype)
            for kind, item_id, done, ptype, tracked in rows
            if kind == "poi_done" and tracked and not done]


def _profile_row_count_ro(profile: str) -> int:
    """Total item rows, read-only (0 on any failure)."""
    path = db_path(profile)
    if not path.exists():
        return 0
    conn = None
    try:
        conn = _connect_readonly(path)
        if "items" not in {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}:
            return 0
        return int(conn.execute("SELECT COUNT(*) FROM items").fetchone()[0])
    except sqlite3.DatabaseError as exc:
        if _is_locked_error(exc):
            raise ProfileBusy(str(exc)) from exc
        return 0
    except OSError:
        return 0
    finally:
        _close_conn(conn)


def _read_profile_dict_ro(profile: str) -> dict | None:
    """read_profile_dict_from_db on a read-only connection: no schema
    setup, no journal writes, and a busy file raises ProfileBusy
    instead of moving anything aside."""
    path = db_path(profile)
    if not path.exists():
        return None
    conn = None
    try:
        conn = _connect_readonly(path)
        return _dict_from_conn(conn)
    except sqlite3.DatabaseError as exc:
        if _is_locked_error(exc):
            raise ProfileBusy(str(exc)) from exc
        return {}
    except OSError:
        return {}
    finally:
        _close_conn(conn)


def export_profile_text(profile: str) -> str:
    """Human-readable dump for the UI page: one
    `kind<TAB>item<TAB>state<TAB>poi_type<TAB>zone` line per item
    (`done`/`tracked`), then one JSON line per record. Types
    are the read-side classified words (see `list_profile_db_items`),
    so an old row exports its real type without a database write.

    Read-only: an export never touches the profile file for writing,
    and a busy file raises ProfileBusy instead of being treated as
    corrupt - the file is never closed, moved, rewritten or repaired
    from here."""
    lines: list[str] = []
    zone_of = None
    try:
        from ..geo.poi_types import poi_zone_of
        zone_of = poi_zone_of
    except Exception:
        zone_of = None
    try:
        rows, _total = read_profile_items_page(
            profile, limit=max(1, _profile_row_count_ro(profile)))
    except ProfileBusy:
        raise
    for kind, item_id, done, ptype, tracked in rows:
        state = "done" if done else "tracked"
        zone = "Other"
        if zone_of is not None:
            try:
                zone = zone_of(item_id)
            except Exception:
                zone = "Other"
        lines.append(f"{kind}\t{item_id}\t{state}\t{ptype}\t{zone}")
    data = _read_profile_dict_ro(profile) or {}
    list_kinds = {r[0] for r in rows}
    for key in sorted(data):
        if key in list_kinds:
            continue
        lines.append(f"record\t{key}\t{json.dumps(data[key], ensure_ascii=False, sort_keys=True)}")
    return "\n".join(lines)
