from __future__ import annotations
import re
from functools import lru_cache
from .raw_data import DATA


@lru_cache(maxsize=1)
def load_dungeons() -> list[dict]:
    """Returns the list of dungeons, sorted by level then name, Rifts last.

    The compiled `raw_data['dungeons']` ships every row the app needs, both
    RIFTS included under their own ids: the dungeon scan states each rift's
    identity on its own sheet row - title, boss, level, the shared 'Rifts'
    entrance, its mob list and `is_rift` - and the compiler ships those rows as
    they stand, so there is nothing to recover here.
    """
    ds = list(DATA.get("dungeons", []))
    # Sort by: is_rift (False < True), then level, then name
    return sorted(ds, key=lambda d: (
        d.get("entrance_zone") == "Rifts" or bool(d.get("is_rift")),
        d.get("level", 99),
        d.get("name", "").lower()
    ))

@lru_cache(maxsize=1)
def by_id() -> dict[str, dict]:
    return {d["id"]: d for d in load_dungeons()}

@lru_cache(maxsize=1)
def by_entrance_zone() -> dict[str, dict]:
    """{entrance_zone: dungeon}, skipping the rows that declare none.

    The payload carries zone-less rows — a POI that only marks where a dungeon
    starts (`Z1_POI_Dungeon_ManfishGeyser`) — and indexing `d["entrance_zone"]`
    on one of those raised a KeyError for every caller, which reads as "no
    dungeon is here" for a zone that simply has no row. A row with no entrance
    zone is not an entrance.
    """
    return {d["entrance_zone"]: d for d in load_dungeons()
            if d.get("entrance_zone")}

def is_listable(d: dict) -> bool:
    """Does this row name anything the app can show as a dungeon?

    The payload carries rows that are only a PLACE the extraction saw, with no
    dungeon attached: `Z1_POI_Dungeon_ManfishGeyser` has no `name`, no
    `boss_id`/`boss_name`, no `entrance_zone` and no `dungeon_loc` - only a
    `level`. The Codex dungeon list renders the boss line as
    `boss_name or icon or "?"`, so such a row showed up as a bare `?` with
    `Lv 10`, unnameable and untrackable.

    Nothing else needs this test: every other consumer already skips a row
    without a name or a `boss_id` on its own (see `codex.bosses`,
    `sources._dungeon_roll_sources`). It is stated here so the rule lives with
    the data it describes instead of inside one widget.
    """
    return bool(d.get("boss_name") or d.get("boss_id") or d.get("name"))


def listable_groups() -> list[dict]:
    """One row per BOSS for the Codex Dungeon List.

    Two dungeons can share one boss: Yet'Ina guards both Crystalline
    Galleries and Yetina's Den. The list used to show a row per dungeon, so
    the same boss appeared twice, and the Yetina's Den row carried no
    entrance POI and could not be tracked at all. A group keeps the
    plottable door as its row (one with `dungeon_loc`, then the higher
    level) and lists every door name in `doors`; a dungeon with no boss id
    stands alone.
    """
    groups: dict[str, list[dict]] = {}
    for d in load_dungeons():
        if not is_listable(d):
            continue
        groups.setdefault(d.get("boss_id") or d.get("id") or "", []).append(d)
    out: list[dict] = []
    for rows in groups.values():
        primary = max(rows, key=lambda d: (
            1 if d.get("dungeon_loc") else 0, d.get("level") or 0))
        row = dict(primary)
        if len(rows) > 1:
            row["doors"] = tuple(
                str(r.get("name") or r.get("id") or "") for r in rows)
        out.append(row)
    return sorted(out, key=lambda d: (
        d.get("entrance_zone") == "Rifts" or bool(d.get("is_rift")),
        d.get("level", 99),
        d.get("name", "").lower()
    ))


@lru_cache(maxsize=1)
def dungeon_unit_ids() -> set[str]:
    """Returns a set of all unit IDs (bosses and mobs) that appear in dungeons."""
    ids = set()
    for d in load_dungeons():
        bid = d.get("boss_id")
        if bid: ids.add(bid)
        for mid in d.get("mobs", []): ids.add(mid)
    return ids

@lru_cache(maxsize=1)
def dungeon_for_name() -> dict[str, dict]:
    """{casefolded display name of a dungeon's boss or mob: its dungeon row}.

    Built from the compiled data: each row's `boss_name`, and the display name
    `names.unit_name` gives for each id in `mobs`. Boss names go in FIRST, so a
    name that is one dungeon's boss and another's mob names the boss's dungeon
    - that label is the stronger fact.

    This answers "is this name a boss or a trash mob?" for an archived label,
    which is what `core/dps_records.boss_of` needs to stop naming a dungeon run
    after one of its mobs.
    """
    from .names import unit_name
    rows = load_dungeons()
    out: dict[str, dict] = {}
    for d in rows:
        key = str(d.get("boss_name") or "").strip().casefold()
        if key:
            out[key] = d
    for d in rows:
        for mid in d.get("mobs") or []:
            key = str(unit_name(str(mid)) or "").strip().casefold()
            if key:
                out.setdefault(key, d)
    return out


def _row_for_label(label: str | None) -> dict | None:
    """The dungeon row a boss or mob label belongs to, else None.

    The one lookup every naming rule reads through: the board's 👑/🎯 emblem is
    ignored, the name is casefolded, and the shipped `dungeon_for_name` map
    answers. No caller strips an emblem or builds its own key.
    """
    key = (str(label or "").replace("\U0001f451", "").replace("\U0001f3af", "")
           .strip().casefold())
    return dungeon_for_name().get(key) if key else None


def run_name_for_label(label: str | None, *, trash: bool = False) -> str:
    """The name a run is filed under, from the label its fight reached.

    Three cases, and this is the only place the rule is written:

      * a BOSS label keeps the boss's name;
      * a listed MOB label names its dungeon - a run that started on the pack
        is not named after the pack;
      * a TRASH label (`trash=True`) always names its dungeon, because a trash
        run is called by the instance it ran in, not by the boss it reached.

    A label no dungeon claims answers "", so each caller keeps the name it
    already has rather than inventing one.
    """
    row = _row_for_label(label)
    if not row:
        return ""
    written = (str(label or "").replace("\U0001f451", "")
               .replace("\U0001f3af", "").strip())
    boss = str(row.get("boss_name") or "").strip()
    if not trash and boss and written.casefold() == boss.casefold():
        return written
    name = str(row.get("name") or row.get("ingame_name") or "").strip()
    return name or ("" if trash else boss)


def is_dungeon_mob(name_or_label: str | None) -> bool:
    """True for a name the dungeon data lists as TRASH, not as its boss.

    The sheets flag some dungeon mobs like bosses, so the dungeon the name
    belongs to decides: `boss_name` is the boss, every other listed name is a
    mob. A name that is one dungeon's boss and another's mob reads as the boss.
    Unit IDs use the same boss-first rule (`is_dungeon_mob_id`).
    """
    row = _row_for_label(name_or_label)
    if not row:
        return False
    key = str(name_or_label or "").strip().casefold()
    return key != str(row.get("boss_name") or "").strip().casefold()


def is_dungeon_boss_id(unit_id: str | None) -> bool:
    """True for a unit id the dungeon data names as a NON-RIFT boss.

    Rift rows are excluded: both rifts share one entrance and declare no
    boss, so a rift boss id must never trigger the hold in the DPS scan.
    Keyed on the canonical unit id, like `is_dungeon_mob_id`.
    """
    if not unit_id:
        return False
    row = unit_to_dungeon_map().get(unit_id)
    if not row:
        return False
    if unit_id != row.get("boss_id"):
        return False
    if row.get("entrance_zone") == "Rifts" or row.get("is_rift"):
        return False
    return True


def is_dungeon_mob_id(unit_id: str | None) -> bool:
    """True for a unit id the dungeon data lists as TRASH, not as any boss.

    The id twin of `is_dungeon_mob`: the row the id belongs to names its own
    boss by `boss_id`, so an id that IS some row's boss is never a mob here,
    and every other listed id is. Keyed on the canonical unit id, which does
    not change with how a name was spelled on its way in.
    """
    if not unit_id:
        return False
    row = unit_to_dungeon_map().get(unit_id)
    if not row:
        return False
    return unit_id != row.get("boss_id")


@lru_cache(maxsize=1)
def unit_to_dungeon_map() -> dict[str, dict]:
    """Returns a mapping of unit ID -> dungeon dict for all dungeon bosses and mobs."""
    mapping = {}
    for d in load_dungeons():
        bid = d.get("boss_id")
        if bid:
            mapping[bid] = d
        for mid in d.get("mobs", []):
            mapping[mid] = d
    return mapping

def zone_tag_from_zone_id(zone_id: str) -> str | None:
    """'Z1_Enripit_Falls' -> 'Z1' (Crimson -> Z3), or None.

    Every open-world zone counts, not just Z1/Z2/Z3: the Obral Summit update
    added Z4, and a fixed prefix table made its dungeons, NPCs and chests
    report 'Other' instead of the region they stand in.
    """
    if not zone_id:
        return None
    if "Crimson" in zone_id:
        return "Z3"
    m = re.match(r"(?i)z(\d+)(?:_|$)", zone_id)
    return f"Z{m.group(1)}" if m else None


def zone_tag(d: dict) -> str | None:
    """Zone filter tag for a dungeon ('Z1'/'Z2'/'Z3'), or None.

    Crimson entrances map to Z3 — the codex treats Crimson Island as Z3 even
    though its metadata entrance zones are Z2_CrimsonIsland_*. For every other
    dungeon `entrance_zone` IS the zone it sits in.

    A RIFT is the exception: both rifts share the one 'Rifts' entrance, which
    says nothing about where their bosses stand (Z1 Enripit Falls / Z2 Krisomal
    North — the two overworld rift gates, and nothing in the game data binds
    either gate to a rift), so the row states its own `zone`. That value is
    curated in `Dungeons_Scanner/dungeons_config.json` and carried onto the row
    by the capture, so this reads the sheet instead of keeping a table here.
    """
    return zone_tag_from_zone_id(d.get("zone") or d.get("entrance_zone") or "")


def get_dungeon_info(activity_id_or_name: str | None) -> dict | None:
    if not activity_id_or_name:
        return None
    
    # 1. Try by ID (exact)
    d_map = by_id()
    if activity_id_or_name in d_map:
        return d_map[activity_id_or_name]
        
    # 2. Try by entrance zone
    e_map = by_entrance_zone()
    if activity_id_or_name in e_map:
        return e_map[activity_id_or_name]
        
    # 3. Try by Name or In-game Name (fuzzy)
    low_val = activity_id_or_name.lower()
    
    # Handle "Rift " prefix (try both with and without)
    search_vals = [low_val]
    if low_val.startswith("rift "):
        search_vals.append(low_val[5:].strip())
    
    for d in load_dungeons():
        d_name = d.get("name", "").lower()
        d_ig = d.get("ingame_name", "").lower()
        
        for v in search_vals:
            # Pre-process for common typos/quirks in poi_locs.json names
            v_clean = v.replace("abbandoned", "abandoned").replace("mines", " mines")
            v_clean = v_clean.replace("barraks", "barracks").replace("goulp", "gulp")
            v_clean = v_clean.replace("manfish", "manfish ").strip()

            if d_name == v or d_ig == v or d_name == v_clean or d_ig == v_clean:
                return d
            
    return None


def display_name(d: dict) -> str:
    """A dungeon's display name: `ingame_name` whenever the sheet spells
    one out ('Crimson Sacristy'), else its `name`. The two Nightling rifts
    are the only rows whose `ingame_name` is the raw key ('maat' /
    'shaarlize') while `name` carries the real title, so a single-token
    value falls back to it rather than printing the key."""
    ig = str(d.get("ingame_name") or "").strip()
    nm = str(d.get("name") or "").strip()
    if ig and (" " in ig or not nm):
        return ig
    return nm or ig


def name_for_poi(name: str | None, activity: str | None) -> str | None:
    """The dungeon an entrance POI marks, under its readable title.

    An entrance row carries a technical `target_activity`
    (`Z4_POI_Dungeon_RailsCrystal`) and a sheet-ish name ('Z4 POI
    Dungeon RailsCrystal'); neither is what the game calls the instance
    ('Crystalline Galleries'). `get_dungeon_info` resolves either key to
    the dungeon row, and `display_name` prints it the way the Codex and
    the Dungeons tab do. None when no row matches (a rift gate: both
    gates share `POI_Rift_01`, so the row cannot say which is which).
    """
    for key in (activity, name):
        if not key:
            continue
        row = get_dungeon_info(key)
        if row:
            title = display_name(row)
            if title:
                return title
    return None


def declared_boss_id(zone: str | None) -> str | None:
    """The boss unit id the game itself names for this instance, else None.

    The zone the player is standing in is resolved to a dungeon row, and that
    row's ``boss_id`` is the instance declaring who its boss is. This is the
    only INDEPENDENT boss signal the tracker has: everything else it can see
    (a unit's class, the runtime boss flag, a distance) describes a unit that is
    present, not the one this instance is actually about.

    Rifts return None on purpose. Both rifts share one entrance zone, so the
    lookup can only ever name one of the two and the answer would be wrong half
    the time - worse than saying nothing, because a rift boss is recognised
    perfectly well by its own unit id (see `units._is_rift_boss`). A zone with
    no dungeon row, a row with no boss id, and the shared Rifts entrance all
    return None, which reads downstream as "this instance declares no boss".
    """
    if not zone:
        return None
    info = get_dungeon_info(zone)
    if not info:
        return None
    if info.get("entrance_zone") == "Rifts":
        return None
    return (info.get("boss_id") or None)
