"""Codex / Bestiary data.

Maps units to regions for the Codex UI, and provides the region list.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache

from .. import paths
from ..rules import (NO_LOC_KINDS, PREMIUM_SHOP_ID_RE, UNRELEASED_KINDS,
                     is_dungeon_only_unit, is_premium_shop_id)
from . import cdb, units, names, collections as col

try:
    from . import raw_codex
except ImportError:
    raw_codex = None


@lru_cache(maxsize=1)
def region_names() -> dict[str, str]:
    """{region_id: region_name}, e.g. {'Z1': 'Skover Island'}."""
    out = {}
    for k, v in names._zone_region_names().items():
        out[f"Z{k}"] = v
    
    out["Bosses"] = "Dungeons"
    out["Pets"] = "Collection"
    out["Z0"] = "Other"
    return out


def is_zone_region(region_id: str) -> bool:
    """Returns True if region_id is an open-world zone (Z1, Z2, Z3, Z4... etc.), excluding Z0 (Other), Pets, and Bosses."""
    return bool(region_id and region_id.startswith("Z") and region_id != "Z0")


def zone_region_ids() -> list[str]:
    """The open-world region ids in zone-sheet order ('Z1'..'Z4').

    Read from the sheet, never a literal list: the Obral Summit update added
    Z4 and every fixed Z1/Z2/Z3 table here left its mobs unclassified (the
    new region's tab empty) or classed as Z1.
    """
    return [rid for rid in region_names() if is_zone_region(rid)]


# The Z<n> tag a unit id carries ('Bagon_Heavy_Z4W_2H' -> 'Z4').
_ZONE_TAG_RE = re.compile(r"(?i)(?:^|[_-])z(\d+)")


@lru_cache(maxsize=1)
def unit_regions() -> dict[str, str]:
    """Map of unit_id -> region_id (e.g. 'Z1') for all codex units."""
    out = {}
    
    # 1. Classify every concrete codex unit
    from . import dungeons
    d_mobs = dungeons.dungeon_unit_ids()

    for uid in units.codex_unit_ids():
        uname = names.unit_name(uid) or ""
        if "todo" in uname.lower() or "todo" in uid.lower():
            out[uid] = "Z0"
            continue

        is_boss = units.is_boss(uid)
        
        # Priority 1: Real bosses and Dungeon-only mobs go to the Bosses tab.
        # Open-world bosses (with Z1/Z2/Z3 in ID) go to their respective regions.
        r = units._units_by_id().get(uid, {})
        rid = r.get("region")

        is_dungeon = uid in d_mobs
        is_world_boss = (is_boss and _ZONE_TAG_RE.search(uid) is not None
                         and not is_dungeon)

        if (is_boss and not is_world_boss) or is_dungeon:
            out[uid] = "Bosses"
            continue

        # Priority 2: Get the default region mapping (from baked region or ID suffix)
        if not rid:
            zone_tag = _ZONE_TAG_RE.search(uid)
            if zone_tag:
                rid = f"Z{zone_tag.group(1)}"
            
        if rid:
            # The compiler bakes region="Dungeon" for dungeon-flagged units;
            # normalize it to the Bosses tab so they never vanish from the UI.
            out[uid] = "Bosses" if rid == "Dungeon" else rid
        else:
            out[uid] = "Z0"

    # 2. Add companions to the Pets region
    for uid in units._companion_ids():
        out[uid] = "Pets"

    return out


@lru_cache(maxsize=256)
@lru_cache(maxsize=1)
def _by_display_name() -> dict[str, str]:
    """Lowercased display name -> codex unit id, for names only ONE unit
    carries.

    Ambiguous names are dropped rather than resolved first-wins: two critters
    sharing a name must send the reader to neither rather than to whichever
    sorted first.

    Built from `enemies_data()` rather than the raw codex payload, so it
    carries exactly the keys the app compiles — the raw rows keep `icon` and
    `region`, the compiled ones do not.
    """
    counts: dict[str, list[str]] = {}
    for uid, entry in enemies_data().items():
        nm = str(entry.get("name") or "").strip().lower()
        if nm:
            counts.setdefault(nm, []).append(uid)
    return {nm: ids[0] for nm, ids in counts.items() if len(ids) == 1}


def find_by_name(name: str | None) -> str | None:
    """The codex unit id carrying this display name, or None.

    How a merchant offer for something that is not an ITEM still finds its
    page. The pets and critters have no `item.json` row at all — a vendor sells
    "Demonic Raminiature" and the item sheets have never heard of it — but they
    are full codex entries with a card, a region and art. Reporting them as
    unnamed was true of the item sheet and false of the game.

    None is a real answer: a name no codex unit carries is genuinely unknown,
    and inventing a link for it is the guess this whole module refuses.
    """
    nm = str(name or "").strip()
    if not nm:
        return None
    return _by_display_name().get(nm.lower())


def find_unit_region(unit_id: str | None) -> str | None:
    """The region a codex unit's card lives in ('Z1'..'Z3', 'Bosses',
    'Pets', 'Z0'), or None when the unit has no codex card. Powers the
    Drops From codex jumps: a drop source whose id resolves here (Slime
    King, the Stable Master) links to its card; everything else doesn't.
    Scans the per-region order lists (cached by units_by_region), so it's a
    dict hit after the first call per unit."""
    if not unit_id:
        return None
    for rid in (*zone_region_ids(), "Bosses", "Pets", "Z0"):
        for it in units_by_region(rid, ingame_order=True):
            if it.get("id") == unit_id:
                return rid
    return None


@lru_cache(maxsize=1)
def enemies_data() -> dict[str, dict]:
    """Consolidated enemy, pet, mount, and glider info from raw_data or raw_codex."""
    out = {r["id"]: r for r in cdb.display_data("enemies")}

    def _merge(base: dict, item: dict) -> dict:
        merged = {**base, **item}
        # A dump row that only repeats its own id carries no display name: the
        # codex dump leaves a cloned placement unnamed (`OgreKobold_Z1D_Claws_2`),
        # while the unit sheet names it from its base row. The merge must not
        # blank the name the base row resolved.
        if ((not merged.get("name") or merged.get("name") == merged.get("id"))
                and base.get("name")):
            merged["name"] = base["name"]
        return merged

    if raw_codex and hasattr(raw_codex, "DATA"):
        for zone_list in raw_codex.DATA.values():
            if isinstance(zone_list, dict):
                for sublist in zone_list.values():
                    for item in sublist:
                        if isinstance(item, dict) and "id" in item:
                            # Merge on top of the CDB row so codex-only keys
                            # (coords, vendor/chest/dungeon metadata) add to the
                            # base display data instead of replacing it.
                            out[item["id"]] = _merge(out.get(item["id"], {}), item)
            elif isinstance(zone_list, list):
                for item in zone_list:
                    if isinstance(item, dict) and "id" in item:
                        out[item["id"]] = _merge(out.get(item["id"], {}), item)
    # Spawn-scan fallback: the baked codex order only carries coords for the
    # regions it was dumped from, so a region with no dump section (Z4 Obral
    # Summit) drew cards with no map pins even though mob_locs/critter_locs
    # know exactly where every spawn stands.
    for uid, spots in _spawn_coords().items():
        row = out.get(uid)
        if isinstance(row, dict) and spots and not (row.get("coords") or row.get("locations")):
            out[uid] = {**row, "coords": [dict(c) for c in spots]}
    return out


def _loc_rows(key: str) -> list[dict]:
    """Rows of a world-scan loc dataset ('mob_locs' / 'critter_locs')."""
    payload = None
    try:
        from . import raw_locs
        payload = (getattr(raw_locs, "DATA", None) or {}).get(key)
    except Exception:
        payload = None
    if payload is None:
        try:
            from . import raw_data
            payload = (getattr(raw_data, "DATA", None) or {}).get(key)
        except Exception:
            payload = None
    if isinstance(payload, dict):
        payload = next((v for v in payload.values() if isinstance(v, list)), [])
    return [r for r in (payload or []) if isinstance(r, dict)]


@lru_cache(maxsize=1)
def _spawn_coords() -> dict[str, tuple[dict, ...]]:
    """unit id -> its open-world spawn points, from the world scan."""
    out: dict[str, list[dict]] = {}
    for key in ("mob_locs", "critter_locs"):
        for entry in _loc_rows(key):
            uids = list(entry.get("units") or [])
            if entry.get("unit"):
                uids.append(entry["unit"])
            x, y = entry.get("x"), entry.get("y")
            if x is None or y is None:
                continue
            c = {"x": round(float(x), 4), "y": round(float(y), 4)}
            for uid in uids:
                if not uid:
                    continue
                spots = out.setdefault(uid, [])
                if c not in spots:
                    spots.append(c)
    return {uid: tuple(spots) for uid, spots in out.items()}


@lru_cache(maxsize=None)
def clone_base_id(unit_id: str | None) -> str | None:
    """The base unit id of a cloned placement (`X_2` -> `X`), or None.

    The instances place a COPY of a creature under a `_<n>` suffix and the
    unit sheet lists only the base, so the clone has no row, no name and no art
    of its own. It IS the base creature, so its display data may be read from
    that row rather than invented. Scoped to a base the sheet actually carries,
    so a genuinely distinct `_2` unit (the sheet's own `Manfish_Z1W_Claws_2`)
    keeps its own data.
    """
    if not unit_id:
        return None
    base = re.sub(r"_\d+$", "", unit_id)
    if base == unit_id:
        return None
    rows = units._units_by_id()
    if base not in rows:
        return None
    # A clone the sheet names in its OWN right (the sheet's
    # `OgreKobold_Z1W_Claws_3` is "Steady Kobold Docker") is a different
    # creature and keeps its own art; one the sheet names exactly like its
    # base (a derived row, `..._2`) is the same creature.
    row = rows.get(unit_id) or {}
    if row and row.get("name") and row.get("name") != rows[base].get("name"):
        return None
    return base


@lru_cache(maxsize=1)
def unit_icon(unit_id: str | None) -> str:
    """The atlas sprite key for a codex unit card.

    A card names its own art in an `icon` field, and for the `TODO_*`
    placeholder cards that field is the ONLY usable key: the id names the
    CARD, the icon names the SPRITE. `TODO_WanderingMerchant.icon` is
    `WanderingMerchant` and `TODO_StableMaster.icon` is `StableMaster`, so
    drawing the id directly (as the Drops From rows did) hit no atlas entry
    and painted a bare placeholder box on every Guild Merchant / Stable
    Master row. Falls back to `unit_id` when the card carries no icon, and ''
    for an empty id."""
    if not unit_id:
        return ""
    entry = enemies_data().get(unit_id)
    if isinstance(entry, dict) and entry.get("icon"):
        return str(entry["icon"])
    base = clone_base_id(unit_id)
    if base:
        b_entry = enemies_data().get(base) or {}
        if isinstance(b_entry, dict) and b_entry.get("icon"):
            return str(b_entry["icon"])
        return base
    return unit_id


@lru_cache(maxsize=1)
def codex_order() -> dict:
    """Load the ground-truth unit order strictly from compiled raw_codex data.

    Region sections are always lists; anything else in the payload (e.g. the
    compiler's `__meta__` provenance block) is dropped so callers can iterate
    the whole dict safely."""
    if raw_codex and hasattr(raw_codex, "DATA"):
        return {k: v for k, v in raw_codex.DATA.items() if isinstance(v, list)}
    return {}


@lru_cache(maxsize=1)
def _dungeon_zone_by_uid() -> dict[str, str]:
    """Bosses-tab uid -> zone tag ('Z1'/'Z2'/'Z3'/'Rifts') for the Dungeons
    tab's zone filter keys.

    Derived from each entry's dungeon entrance zone (first entry wins, which
    matches units_by_region's dedup for mobs shared across dungeons).
    """
    from . import dungeons
    out: dict[str, str] = {}
    for e in codex_order().get("Bosses") or []:
        uid = e.get("id")
        if not uid or uid in out:
            continue
        d = dungeons.get_dungeon_info(e.get("type") or e.get("dungeon_name") or "")
        if not d:
            continue
        tag = dungeons.zone_tag(d)
        if tag:
            out[uid] = tag
    return out


def dungeon_zone_tag(uid: str) -> str | None:
    """Zone tag for a Dungeons-tab entry ('Z1'/'Z2'/'Z3'/'Rifts'), or None."""
    return _dungeon_zone_by_uid().get(uid)


# Entries flagged todo/unreleased have no locations by definition — the resolver
# short-circuits on these instead of running the expensive fallback chain.
# 'achievement' is the reflagged (compiler) form: an achievement reward is
# obtainable in-game but has no world spawn, so it resolves to its achievement
# title rather than the fuzzy species-group fallback.
_NO_LOC_KINDS = NO_LOC_KINDS

# Rift reward tables (scan_item_drops anchors them at the arena entrance as
# chest sources) — display as their natural name instead of "Chest: Rift_Tier6".
_RIFT_REWARD_LABELS = {
    "Rift_BonusChest": "Rift Bonus Chest",
    "Rift_Bosschest": "Rift Boss Chest",
    "Rift_Tier6": "Rift Tier 6",
}


# Vendor NPC cards whose own entry has no coordinates (a 'todo' placeholder
# like the Stable Master): the merchant's world spots live in the vendor
# records of the items they sell — every mount/glider Perina Wann sells
# carries 'Perina Wann' with her shop positions — so resolve_locations
# looks them up through this map instead of reporting 'No Map Locations'.
_VENDOR_NPC_UNITS = {"TODO_StableMaster": "Perina Wann"}


@lru_cache(maxsize=1)
def _vendor_name_coords() -> dict[str, tuple[tuple[dict, ...], str]]:
    """Vendor name -> (distinct world coords, display name), indexed from
    every codex item's vendor records — the merchant positions that only
    exist inside the items they sell. The mounts/gliders list Perina Wann
    at her two shop spots; her own card has none."""
    out: dict[str, list[dict]] = {}
    for e in enemies_data().values():
        v_raw = e.get("vendor_npcs") or e.get("vendor_npc") or []
        if isinstance(v_raw, dict):
            v_list = [v_raw]
        elif isinstance(v_raw, list):
            v_list = v_raw
        else:
            continue
        for v in v_list:
            if not (isinstance(v, dict)
                    and v.get("x") is not None and v.get("y") is not None):
                continue
            nm = v.get("name") or "Shop NPC"
            c = {"x": v["x"], "y": v["y"]}
            if c not in out.setdefault(nm, []):
                out[nm].append(c)
    return {nm: (tuple(cs), nm) for nm, cs in out.items()}


# Cash-shop / early-access premium items. The canonical list is the item
# data's own vendor rows (`_shop_ids` → `sources.shop_item_ids()`), so a shop
# item is one a counter actually sells; an id that reads as premium but has no
# vendor row is still caught here: an `_EA_` / `EarlyAccess` token
# (Glider_Butterfly_EA_Spark, Rabbit_EarlyAccess_Spark) or the 'Spark'
# premium species PREFIX (SparkHorse_01). Wild 'spark-dust' pets use the
# `_Spark` SUFFIX on a normal species (Rabbit_Spark, Frog_Spark) and are
# deliberately NOT matched.
# Re-exported from the shared rule module so `codex._SHOP_ID_RE` keeps
# resolving here (the tests read it) while the compiler reads the same pattern.
_SHOP_ID_RE = PREMIUM_SHOP_ID_RE

# Zone-mob ids embed their zone tag ('OgreManfish_Z2W_FS_Claws',
# 'Manfish_Z1D_Claws'). An ID-derived species group must never be one of
# these tokens — 'Z2W' would match every mob in the zone and paint the map
# with dozens of sibling spawns for a mob that has no recorded location.
# Curated `group` values baked by the compiler are trusted as-is.
_ZONE_TAG_RE = re.compile(r"(?i)^Z\d")


@lru_cache(maxsize=1)
def _shop_ids() -> frozenset[str]:
    """Item ids a shop counter sells — derived from the drops index.

    The drops index records every shop offer as a vendor drop row on the item.
    Imported lazily — `sources` imports this package's siblings.
    """
    try:
        from .items import sources as _sources
        return _sources.shop_item_ids()
    except Exception:
        return frozenset()


def is_vendor_item(item: dict) -> bool:
    """True when a real vendor NPC sells this item."""
    return bool(item.get("vendor_npc") or item.get("vendor_npcs"))


def is_shop_item(item: dict) -> bool:
    """True for cash-shop / early-access items.

    One rule: an item with a real vendor NPC is a vendor item, never a
    cash-shop item, even when its id is in the vendor-shop set or carries a
    leftover shop flag. Otherwise it is cash-shop when the codex scan flags
    `shop`, its id is in the vendor-derived shop set, or its id matches the
    known-premium pattern.
    """
    if is_vendor_item(item):
        return False
    if item.get("shop"):
        return True
    uid = item.get("id") or ""
    return uid in _shop_ids() or is_premium_shop_id(uid)


def item_sources(item: dict) -> set[str]:
    """Source-badge keys an item carries: 'npc' (vendor), 'ach'
    (achievement), 'dungeon', 'chest', 'shop' (cash shop / early access),
    'mob' (mob drop).

    Single source of truth for the Pets/Others card badges AND the matching
    legend filters — keep the predicates here so the two can't drift.
    """
    sources: set[str] = set()
    if is_vendor_item(item):
        sources.add("npc")
    if item.get("achievement"):
        sources.add("ach")
    if item.get("is_dungeon"):
        sources.add("dungeon")
    if item.get("chest_loc") or item.get("chest_locs"):
        sources.add("chest")
    if is_shop_item(item):
        sources.add("shop")
    # Mob-drop sourced — mounts/gliders that drop from specific mobs (the
    # resolver's 'Mob Drop:' chain; `drops_from` is the compiled marker, with
    # mob_id/drop_mob/mob_name kept for parity with the resolver).
    if item.get("drops_from") or item.get("mob_id") or item.get("drop_mob") or item.get("mob_name"):
        sources.add("mob")
    return sources


def source_badge(item: dict) -> str:
    """The single source key the card's badge shows ('' when none).

    The card draws one badge, priority-chained achievement -> shop ->
    dungeon -> chest -> vendor -> mob, so the legend's filter keys must
    match that same key: an achievement reward with a leftover shop flag
    must not appear under the Shop filter.
    """
    srcs = item_sources(item)
    for key in ("ach", "shop", "dungeon", "chest", "npc", "mob"):
        if key in srcs:
            return key
    return ""


def is_soulstone_drop(item: dict) -> bool:
    """True when the item drops from the soulstone demon bosses (Ariana
    Grandemon, Baphometal, Belzebeat, Luciferrari, ...).

    The Niflelian-family mounts/gliders drop from these summon-spot bosses;
    the card badges them with the soulstone gem instead of the plain mob
    sword so players can tell soulstone-farmed mounts from regular mob drops
    at a glance. Matches by the compiled `drops_from` ids against the
    poi_locs spawn map (authoritative — a future demon boss id that doesn't
    embed 'Soulstone' still counts).
    """
    df = item.get("drops_from")
    if not isinstance(df, list) or not df:
        return False
    ss = _soulstone_spawns()
    return any(isinstance(d, dict) and d.get("id") in ss for d in df)


def is_unreleased(item: dict) -> bool:
    """True when the item is not obtainable yet.

    Vendor-sold and cash-shop items are obtainable now, so a leftover
    `unreleased`/`todo` kind flag does not apply to them.
    """
    if (item.get("kind") or "").lower() not in UNRELEASED_KINDS:
        return False
    return not is_shop_item(item) and not is_vendor_item(item)


def belongs_in_others(item: dict) -> bool:
    """True when an item belongs in the Others bucket — the 'no home yet'
    list: cash-shop items, content not released yet, and todo placeholders.

    Released mounts/gliders (world drops and achievement rewards) are
    obtainable and live on the Collection tab's Mounts/Gliders views, so they
    must never render under Other. Shared predicate between the Others tab's
    'All' sub-view and the global search view so the two can't drift.
    """
    if is_shop_item(item):
        return True
    if is_unreleased(item):
        return True
    uid = (item.get("id") or "").lower()
    uname = (item.get("name") or "").lower()
    return "todo" in uid or "todo" in uname


def _valid_coords(coords) -> list[dict]:
    """Filter to real world positions (nonzero x/y)."""
    return [c for c in coords if isinstance(c, dict) and "x" in c and "y" in c
            and (abs(c["x"]) > 0.01 or abs(c["y"]) > 0.01)]


@lru_cache(maxsize=64)
def _group_mob_coords(group: str) -> tuple[tuple[dict, ...], tuple[str, ...]]:
    """(coords, matched_names) for every enemy whose id/name contains `group`.

    Cached per group name so the resolver's species-group fallback is a dict
    hit after the first call instead of a full enemies_data() scan per click.
    """
    gl = group.lower()
    coords: list[dict] = []
    names: list[str] = []
    for mid, m in enemies_data().items():
        ml = mid.lower()
        mn = (m.get("name") or "").lower()
        if "spark" in ml or "boss" in ml:
            continue
        if gl not in ml and gl not in mn:
            continue
        mc = _valid_coords(m.get("coords") or [])
        if mc:
            coords.extend(mc)
            if m.get("name") and m["name"] not in names:
                names.append(m["name"])
    return tuple(coords), tuple(names)


def _poi_locs_rows() -> list[dict]:
    """The poi_locs sheet as a flat list of rows, whichever shape it shipped in.

    The compiled shims keep this sheet two different ways: raw_data as a flat
    list, raw_locs as the scanner's own {"pois": [...]} wrapper. Reading
    raw_locs first and iterating the wrapper directly yielded its *keys*
    ("pois") instead of its rows, so the soulstone lookup came back empty no
    matter how fresh the data was. Unwrap here, then read the shims, then the
    loose JSON (a dev checkout can have a stale shim).
    """
    def rows_of(payload) -> list[dict]:
        if isinstance(payload, dict):
            payload = next((v for v in payload.values() if isinstance(v, list)), [])
        return [r for r in (payload or []) if isinstance(r, dict)]

    # Lazy like the original: raw_locs is a ~500 KB module and most sessions
    # never need this sheet at all.
    try:
        from . import raw_locs
    except Exception:
        raw_locs = None
    try:
        from . import raw_data
    except Exception:
        raw_data = None
    for mod in (raw_locs, raw_data):
        if mod is None:
            continue
        rows = rows_of((getattr(mod, "DATA", None) or {}).get("poi_locs"))
        if rows:
            return rows
    try:
        data = json.loads(paths.poi_locs_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return rows_of(data)


@lru_cache(maxsize=1)
def soulstone_pois() -> tuple[dict, ...]:
    """The 8 soulstone demon-boss summon spots (the poi_locs rows), each with
    the boss name, world position, zone, and summon cost. Read from the
    compiled shims (a frozen build has no loose JSONs), falling back to the
    JSON file in dev checkouts with a stale shim."""
    return tuple(r for r in _poi_locs_rows()
                 if r.get("sub_kind") == "soulstone")


@lru_cache(maxsize=1)
def _soulstone_spawns() -> dict[str, dict]:
    """Soulstone demon-boss summon spots, keyed by spawn unit id.

    The soulstone bosses (Ariana Grandemon, Baphometal, Belzebeat, ...) carry
    no spawn coords of their own in the codex — their world spots live in the
    poi_locs dataset (the same rows the Items page reads for soulstone summon
    zones). Indexed by `spawn_unit` so the resolver's mob-drop chain can plot
    the exact spot you fight the boss that drops a mount/glider.
    """
    out: dict[str, dict] = {}
    for p in soulstone_pois():
        wp = p.get("world_pos") or {}
        sid = p.get("spawn_unit")
        if (sid and isinstance(wp, dict)
                and wp.get("x") is not None and wp.get("y") is not None):
            out[sid] = {"x": wp["x"], "y": wp["y"],
                        "name": p.get("name") or sid}
    return out


@lru_cache(maxsize=1)
def _dungeon_pois() -> tuple[tuple[dict, ...], tuple[dict, ...]]:
    """(all dungeon/rift entrance POIs, rift-only POIs) with world positions.

    Only 14 POIs total, so the entrance-POI scan stays trivially fast and
    preserves the exact name-matching behavior of the old per-click resolver.
    """
    from ..geo import pois
    d_pois: list[dict] = []
    rifts: list[dict] = []
    for p in pois.load_pois():
        if p.sub_kind not in ("dungeon", "rift"):
            continue
        d_pois.append({"x": p.x, "y": p.y, "name": p.name or "", "activity": p.target_activity or ""})
        if p.sub_kind == "rift" or "rift" in (p.name or "").lower() or "rift" in (p.target_activity or "").lower():
            rifts.append({"x": p.x, "y": p.y})
    return tuple(d_pois), tuple(rifts)


@lru_cache(maxsize=1024)
@lru_cache(maxsize=1)
def _dungeon_card_names() -> frozenset[str]:
    """Every name a Dungeon Mobs card's `type` can carry.

    A card opened from a dungeon tab is stamped with the dungeon
    (`_find_item_coords` passes `dungeon_name`/`type` as the hint), while a
    zone card carries its species ('Bagon', 'FireGolems'). Membership in this
    set is what tells a dungeon card from a zone card without guessing.
    """
    from . import dungeons
    names: set[str] = set()
    for d in dungeons.load_dungeons():
        for key in ("id", "name", "ingame_name"):
            val = d.get(key)
            if val:
                names.add(val)
    names.add("Rifts")            # the shared rift entrance
    return frozenset(names)


@lru_cache(maxsize=1)
def _boss_drop_entrances() -> dict[str, dict]:
    """Instance-boss entrances a mob-drop source falls back to, by dropper id.

    An instance boss has no world spawn — its entrance is its baked
    `dungeon_loc`, and the pin wears the gate sprite (`is_dungeon`) like a
    dungeon card's own pin. A drop table can name the boss by a second unit id
    that carries no entrance of its own (`YetiriEntrance` drops the
    Spark-laden Owl while the instance boss `Yetiri` carries Ismud's Hot
    Springs' loc), so a same-display-name instance boss fills that gap.
    Dropper ids with no instance entrance stay absent.
    """
    own: dict[str, dict] = {}
    by_name: dict[str, dict] = {}
    for uid, e in enemies_data().items():
        d_loc = e.get("dungeon_loc")
        if not (isinstance(d_loc, dict) and "x" in d_loc and "y" in d_loc):
            continue
        ent = {"x": d_loc["x"], "y": d_loc["y"], "is_dungeon": True}
        own[uid] = ent
        name = (e.get("name") or "").casefold()
        if name:
            by_name.setdefault(name, ent)
    out = dict(own)
    for uid, e in enemies_data().items():
        if uid in out:
            continue
        ent = by_name.get((e.get("name") or "").casefold())
        if ent:
            out[uid] = ent
    return out


def _item_drop_unit_ids(uid: str) -> list[str]:
    """Unit drop sources the live drop index lists for an item, in order.

    The compiled card carries `drops_from` for most mob drops, but the sheet's
    drop index is the fuller record: a glider whose card names only its
    dungeon still lists the boss that drops it. Lazy import — the items
    package pulls the drop payload, which the codex otherwise avoids at import
    time.
    """
    if not uid:
        return []
    try:
        from .items import sources as item_sources
    except ImportError:          # a dev build without the items package
        return []
    rows = item_sources.shown_drops(uid)
    out: list[str] = []
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        sid = row.get("source_id")
        if sid and row.get("kind") == "unit" and sid not in out:
            out.append(sid)
    return out


def resolve_locations(uid: str, dungeon_hint: str | None = None,
                      zone_hint: str | None = None) -> tuple[tuple[dict, ...], str, bool]:
    """Map coordinates, a display title, and rift-ness for a codex unit.

    Pure lookup chain (vendor -> chest -> dungeon entrance -> entrance POI ->
    embedded coords -> mob-drop sources -> species group), cached per (uid,
    hint). A unit that exists only in an instance stops at its entrance; a
    unit the instances reuse that ALSO spawns in the open world returns every
    world spawn plus the ONE entrance coord, and only that coord carries
    `is_dungeon` so the map draws a single gate next to the normal dots. A card
    opened FROM a dungeon tab is the exception: it plots that dungeon's pin
    alone, because the mob's world spawns belong to its zone card (see
    `dungeon_card` below). World mobs fall through to embedded spawns and drop
    sources. The returned coords are shared; callers must treat them as
    read-only.

    `dungeon_hint` is the dungeon this occurrence belongs to (the card's
    `dungeon_name`/`type`). A mob shared across several dungeons is emitted by
    the compiler as one entry per dungeon, but `enemies_data()` collapses them
    to a single uid row (last one wins). Re-selecting the matching per-dungeon
    entry here keeps the pin on the dungeon the user actually clicked.

    `zone_hint` is the zone tab the card sits in ('Z1'..'Z4', baked into the
    card's own compiled entry — never the currently open tab, so a cross-region
    search result keeps its own region). `enemies_data()`
    also collapses a mob the game lists under several zone tabs into one row, so
    a shared mob (`Swarowl_Bat_Z4W`: a Z4 world spawn, and a member of the
    Gustwind Canyon dungeon) refilled its dungeon card from the world scan
    with those open-world spawns. The tab's own order entry keeps only its
    zone's rows, so a card reads that and stays empty when its zone has no
    recorded spawn rather than borrowing another region's.
    """
    item = enemies_data().get(uid)
    if not item:
        return (), "", False

    from . import dungeons
    d_mobs = dungeons.dungeon_unit_ids()

    # Dungeon mobs can live in multiple dungeons; each raw_codex Bosses entry
    # carries its own baked entrance. Pick the one matching the clicked card.
    # Membership decides, not the flag: a unit the instance reuses but that
    # also spawns in the open world (Bear_Z4W) has no `is_dungeon` row flag
    # any more, yet its per-dungeon entries still name the dungeon.
    if dungeon_hint and (item.get("is_dungeon") or item.get("is_rift")
                         or uid in d_mobs):
        for e in codex_order().get("Bosses") or []:
            if e.get("id") == uid and (e.get("dungeon_name") == dungeon_hint
                                        or e.get("type") == dungeon_hint):
                item = e
                break

    # Vendor NPC cards (the Mount Tamer) are todo placeholders with no coords
    # of their own — resolve their shop spots from the items they sell BEFORE
    # the todo short-circuit below, so the Stable Master card plots Perina
    # Wann's real positions instead of 'No Map Locations'.
    v_name = _VENDOR_NPC_UNITS.get(uid)
    if v_name:
        spots, _n = _vendor_name_coords().get(v_name, ((), v_name))
        if spots:
            title = f"Vendor: {v_name}" if len(spots) == 1 \
                else f"Vendor: {v_name} ({len(spots)} Locations)"
            return spots, title, False

    # todo/unreleased entries have no locations by definition — short-circuit
    # before the fallback chain burns time on steps that can never succeed.
    # Achievement-awarded items still report their source as the title (e.g.
    # 'Achievement · Bestiary of Skover Island') so the UI shows where they
    # come from instead of a blank 'No Map Locations'.
    if ((item.get("kind") or "").lower() in _NO_LOC_KINDS
            and not is_vendor_item(item)):
        ach = item.get("achievement")
        if ach and ach.get("name"):
            return (), f"Achievement · {ach['name']}", bool(item.get("is_rift"))
        if is_shop_item(item):
            return (), "Cash Shop", bool(item.get("is_rift"))
        return (), "", bool(item.get("is_rift"))

    d_title = ""
    is_rift = bool(item.get("is_rift"))
    coords: list[dict] = []

    # 1. Vendor NPCs (shop items). codex.json emits `vendor_npc` as a LIST of
    # NPC dicts (or a single dict) — normalize both shapes so vendor pins work.
    v_raw = item.get("vendor_npcs") or item.get("vendor_npc") or []
    if isinstance(v_raw, dict):
        v_list = [v_raw]
    elif isinstance(v_raw, list):
        v_list = v_raw
    else:
        v_list = []
    if v_list:
        for v_npc in v_list:
            if isinstance(v_npc, dict) and "x" in v_npc and "y" in v_npc:
                coords.append({"x": v_npc["x"], "y": v_npc["y"]})
        if coords:
            v_name = v_list[0].get("name", "Shop NPC") if isinstance(v_list[0], dict) else "Shop NPC"
            if len(coords) == 1:
                d_title = f"Vendor: {v_name}"
            else:
                # The same NPC often sells from several map spots (codex.json
                # repeats the vendor once per location). Keep the NPC name then;
                # only say "Vendors (N Locations)" when different NPCs are mixed.
                v_names = {v.get("name", "Shop NPC") for v in v_list if isinstance(v, dict)}
                d_title = (f"Vendor: {v_name}" if len(v_names) <= 1
                           else f"Vendors ({len(coords)} Locations)")

    # 2. Chests (world chest / vault drops). `chest_loc` is a dict,
    # `chest_locs` a list — normalize both.
    if not coords:
        c_raw = item.get("chest_locs") or item.get("chest_loc") or []
        if isinstance(c_raw, dict):
            c_list = [c_raw]
        elif isinstance(c_raw, list):
            c_list = c_raw
        else:
            c_list = []
        if c_list:
            for c_loc in c_list:
                if isinstance(c_loc, dict) and "x" in c_loc and "y" in c_loc:
                    # `is_chest` tags the pin, not the card: an item that is BOTH
                    # a chest roll and a mob drop (step 5) plots its mob spawns
                    # too, and only this coord may wear the chest sprite.
                    coords.append({"x": c_loc["x"], "y": c_loc["y"],
                                   "is_chest": True})
            if coords:
                c_id = item.get("chest_id") or (c_list[0].get("id") if isinstance(c_list[0], dict) else None) or item.get("chest_name") or "World Chest"
                if c_id in _RIFT_REWARD_LABELS:
                    d_title = _RIFT_REWARD_LABELS[c_id]
                else:
                    d_title = f"Chest: {c_id}" if len(coords) == 1 else f"Chests ({len(coords)} Locations)"

    # 3. Dungeon entrance: the baked `dungeon_loc`, else the entrance POI.
    # A unit the instances reuse can ALSO spawn in the open world (`Bear_Z4W`
    # has 15 world spawns, `Swarowl_Bat_Z4W` 13). Resolving those to the
    # entrance alone dropped every dot, and tinting them all with the card's
    # dungeon flag painted the gate sprite over every one. Both spawn sets
    # are real, so a mixed unit returns its world spawns PLUS the ONE
    # entrance pin — only that pin carries `is_dungeon`; a unit that exists
    # only in an instance returns the entrance alone. dungeons.json
    # membership is the authority — some world mobs (Sparkling variants,
    # patrol dogs) carry a stale is_dungeon flag but are NOT in it.
    in_dungeon = bool(is_rift or uid in d_mobs or item.get("dungeon_loc"))
    world = _valid_coords(item.get("coords") or item.get("locations") or [])
    zone_scoped = False
    if zone_hint:
        for e in codex_order().get(zone_hint) or []:
            if isinstance(e, dict) and e.get("id") == uid:
                # The tab's own recorded spawns (possibly none) — never the
                # merged row's, which is another tab's region. The fallback
                # chain below must not refill it either (a mob-drop source or
                # a species sibling would paint another zone's dots again).
                world = _valid_coords(e.get("coords") or e.get("locations") or [])
                zone_scoped = True
                break

    # A card opened from a dungeon tab plots THAT dungeon's pin and nothing
    # else. The open-world spawns belong to the mob's zone card, and mixing
    # them in scatters dots across other regions: Mountain Core reuses the
    # world mob `Elemental_Z2W_Lava`, whose 29 spawns sit in
    # Z2_Azuram_Mound_Cave, so the level-22 Z4 dungeon card painted another
    # region entirely. The hint is always passed by the map wrapper, so it
    # counts only when it names a real dungeon AND this unit is one of its
    # members — a zone card ('Bagon', 'FireGolems') keeps its world spawns.
    dungeon_card = bool(dungeon_hint) and dungeon_hint in _dungeon_card_names()         and bool(in_dungeon or item.get("type") == dungeon_hint
                 or item.get("dungeon_name") == dungeon_hint)
    entrance: list[dict] = []
    d_name = ""
    if in_dungeon and not coords:
        d_info = dungeons.unit_to_dungeon_map().get(uid)
        # The per-dungeon entry (selected by the click hint) is the source of
        # truth for the name — unit_to_dungeon_map is last-wins for shared mobs.
        d_name = item.get("dungeon_name") or item.get("type") or ""

        # ...and it is the source of truth for the DUNGEON as well. A boss two
        # dungeons share (`Yetina` heads BOTH Yetina's Den and Crystalline
        # Galleries) collapses to whichever row loaded last, so this map's id
        # and in-game name belonged to the SIBLING dungeon — and those are
        # entrance-POI search keys below. The Yetina's Den row therefore
        # matched Crystalline Galleries' gate, and the Dungeon List showed two
        # rows tracking one entrance. Resolve the clicked dungeon by its own
        # name so only ITS POI can match; a dungeon the world scan has no
        # entrance for then resolves to no location instead of borrowing one.
        if dungeon_hint:
            hinted = dungeons.get_dungeon_info(dungeon_hint)
            if hinted is not None:
                d_info = hinted

        d_loc = item.get("dungeon_loc")
        if isinstance(d_loc, dict) and "x" in d_loc and "y" in d_loc:
            entrance = [dict(d_loc)]
        else:
            d_type = d_name
            d_id = (d_info.get("id") if d_info else "") or ""
            d_ig = (d_info.get("ingame_name") if d_info else "") or ""

            if not is_rift:
                is_rift = bool(d_info and (d_info.get("entrance_zone") == "Rifts" or d_info.get("is_rift"))) or \
                          "rift" in d_name.lower() or "rift" in d_type.lower()

            # The DUNGEON's own name is what its entrance POI is called
            # ('Yetina's Den'), while the card's `type` is the species
            # ('Bagon'). Without it a boss-only dungeon could never match its
            # entrance and the boss stayed sourceless on the map.
            d_own = (d_info.get("name") if d_info else "") or ""
            search_keys = [d_name, d_own, d_id, d_ig, d_type]
            if "hive" in d_name.lower() or "hive" in d_ig.lower() or "bee" in d_name.lower():
                search_keys.extend(["bee", "hive", "hivetree"])

            d_pois, rift_pois = _dungeon_pois()
            for p in d_pois:
                p_name_clean = (p.get("name") or "").lower().replace(" ", "").replace("_", "")
                p_act_clean = (p.get("activity") or "").lower().replace(" ", "").replace("_", "")
                matched = False
                for k in search_keys:
                    if not k: continue
                    k_clean = k.lower().replace(" ", "").replace("_", "")
                    if k_clean and (k_clean in p_name_clean or k_clean in p_act_clean or p_name_clean in k_clean or p_act_clean in k_clean):
                        entrance = [{"x": p["x"], "y": p["y"]}]
                        d_title = d_name or p.get("name") or "Dungeon Entrance"
                        matched = True
                        break
                if matched:
                    break

            # Rift mobs: fall back to all general rift-entrance POIs
            if not entrance and is_rift and rift_pois:
                entrance = [{"x": rp["x"], "y": rp["y"]} for rp in rift_pois]
                d_title = d_name or "Rift Entrance"

        # Only the entrance pin wears the gate sprite; the world spawns of a
        # mixed unit stay ordinary dots.
        for c in entrance:
            c["is_dungeon"] = True

    # A unit that exists ONLY inside an instance must never reach the mob-drop
    # / species-group fallbacks below (steps 5 and 6). Those answer "whose
    # spawns does this belong to", and on a dungeon card they smear the whole
    # species family across the open world: Mountain Core's
    # `Bagon_Heavy_Z4D_Book` fell through that way and resolved to 74 pins
    # titled "Heavy Mobs (5 Species)" — the id's own group prefix matched
    # against every 'Heavy' mob in the sheet. The card's dungeon simply has no
    # entrance POI recorded yet, which is not a reason to invent 74.
    dungeon_only = is_dungeon_only_unit(uid, in_dungeon, world)

    # Entrance lookup failed (no baked loc, no POI match): fall through to the
    # normal chain below so the mob isn't left sourceless — unless it is
    # dungeon-only, which has no other source to fall back to.
    is_dung_mob = False
    if entrance:
        if world and not is_rift and not dungeon_only and not dungeon_card:
            coords = list(world) + entrance
            d_title = ""          # it has real spawns — the label counts them
        else:
            coords = entrance
            d_title = d_title or d_name or "Dungeon Entrance"
            is_dung_mob = True
    elif dungeon_only or dungeon_card:
        # No entrance known yet (a dungeon the world scan has not caught):
        # report no location rather than the mob's spawns in other regions or
        # every species sibling's.
        is_dung_mob = True

    # A zone card's pins are its own tab's recorded spawns (the embedded
    # `coords` row is the merged one — `enemies_data()` keeps one uid row for
    # every tab the game lists the mob under, so it answers with whichever
    # section merged last).
    if zone_scoped and not coords:
        coords = list(world)

    # 4. Embedded spawn coords (wild mobs & critters). A chest drop whose own
    # card also carries mob spawns (Siagarta WorldChest 66 rolls the `Swarowl`
    # table the 27 droppers roll) keeps the chest pin and adds those spawns
    # beside it — the chest alone left the Meropsian Featherbeak's card with
    # one pin and no mob spawns. Chest-only items still resolve to the chest.
    chest_only = bool(coords) and all(c.get("is_chest") for c in coords)
    if (not coords or chest_only) and not is_dung_mob and not zone_scoped:
        raw_c = item.get("coords") or item.get("locations") or []
        if chest_only:
            coords.extend(_valid_coords(raw_c))
        else:
            coords = _valid_coords(raw_c)

    # 5. Mob-drop sources (mob_id / drop_mob / mob_name / drops_from)
    if not coords and not is_dung_mob and not zone_scoped:
        mob_targets = []
        if item.get("mob_id"): mob_targets.append(item["mob_id"])
        if item.get("drop_mob"): mob_targets.append(item["drop_mob"])
        if item.get("mob_name"): mob_targets.append(item["mob_name"])
        df_list = item.get("drops_from") or []
        if isinstance(df_list, list):
            for df_entry in df_list:
                m_id = df_entry.get("id") if isinstance(df_entry, dict) else df_entry
                if m_id and m_id not in mob_targets:
                    mob_targets.append(m_id)
        if not mob_targets:
            # The compiled card names the droppers for most mob drops, but the
            # sheet's drop index is the fuller record — a glider whose card
            # names only its dungeon still drops from a boss.
            mob_targets.extend(_item_drop_unit_ids(uid))

        if mob_targets:
            # The soulstone demon bosses have no embedded spawn coords — plot
            # their summon spot from poi_locs instead, so the pins land on the
            # soulstones you actually fight rather than falling through to the
            # species-group fuzzy match (which painted every species sibling).
            ss_spawns = _soulstone_spawns()
            entrances = _boss_drop_entrances()
            for m_target in mob_targets:
                m_info = enemies_data().get(m_target, {})
                m_coords = _valid_coords(m_info.get("coords") or []) if m_info else []
                if not m_coords:
                    ss = ss_spawns.get(m_target)
                    if ss:
                        # The coord carries the boss name so the map can label
                        # the pin (Ariana Grandemon, Baphometal, ...) instead of
                        # leaving the summon spot anonymous.
                        m_coords = [{"x": ss["x"], "y": ss["y"],
                                     "name": ss["name"]}]
                if not m_coords:
                    # An instance boss has no world spawn: fall back to that
                    # boss's dungeon entrance, the pin wearing the gate sprite.
                    ent = entrances.get(m_target)
                    if ent:
                        m_coords = [dict(ent)]
                if m_coords:
                    coords.extend(m_coords)
                    if not d_title:
                        d_title = f"Mob Drop: {m_info.get('name') or m_target}"

    # 6. Species-group fallback (mounts/gliders dropping from mob families) —
    # cached per group so this is a dict hit, not a scan. Only for items that
    # name no droppers and have no premium source: an item that explicitly
    # lists its drop mobs (drops_from/mob_id/...) must never paint every
    # species sibling — the Niflelian Skunk used to pin all 7 'Skunk'-named
    # entities because its 4 soulstone droppers had no coords — and a shop /
    # early-access item has no mob sources at all (its `group` is just the
    # Collection species-family header, not a drop family).
    if not coords and not is_dung_mob and not zone_scoped and not (
            item.get("drops_from") or item.get("mob_id")
            or item.get("drop_mob") or item.get("mob_name")
            or is_shop_item(item)):
        group_name = item.get("group") or ""
        if not group_name and "_" in uid:
            parts = uid.split("_")
            group_name = parts[1] if len(parts) > 1 else parts[0]
        if group_name and len(group_name) >= 3 and not _ZONE_TAG_RE.match(group_name):
            grp_coords, matched = _group_mob_coords(group_name)
            if grp_coords:
                coords.extend(grp_coords)
                m_label = matched[0] if len(matched) == 1 else f"{group_name} Mobs ({len(matched)} Species)"
                d_title = f"Mob Drop: {m_label}"

    # Cash-shop items have no world pins; name their source instead of
    # leaving the card at a blank 'No Map Locations'.
    if not coords and not d_title and is_shop_item(item):
        d_title = "Cash Shop"
    return tuple(coords), d_title, is_rift


_PET_SPECIES = ("Rabbit", "Sheep", "Squirrel", "Horse", "Lizard", "Frog",
                "Ladybug", "Turtle", "StinkBug", "Goat")


def _pet_display_type(entry: dict, uid: str) -> str:
    """Display grouping for a pet card: the compiled `group` (species family),
    else the ID prefix (e.g. 'Frog' from 'Frog_Blue'). Keeps the Pets tab
    grouped by species instead of one flat 'Critter' section."""
    grp = entry.get("group")
    if grp:
        return grp
    if "_" in uid:
        prefix = uid.split("_")[0]
        # Strip "Spark" prefix if it's attached to the species (SparkHorse -> Horse)
        if prefix.startswith("Spark") and len(prefix) > 5 and prefix[5:6].isupper():
            prefix = prefix[5:]
        if prefix:
            return prefix
    for species in _PET_SPECIES:
        if species in uid:
            return species
    return entry.get("type") or "Critter"


def _dungeon_rosters() -> list[tuple[dict, list[str], str]]:
    """(dungeon row, its mobs, the name to group them under) per roster.

    A roster is never dropped because its row names nothing: the game-file
    rift arena (`POI_Rift_02`) has no name, no boss, no zone and no level,
    yet its units are the rift gates' roster. It is attributed to the named
    rift rows, which ARE that arena — never to a guessed gate. A nameless row
    with no rift to hang it on keeps a readable label made from its own id,
    so its mobs still list instead of vanishing with the name.
    """
    from . import dungeons

    rows = dungeons.load_dungeons()
    rifts = [d for d in rows if d.get("name") and d.get("entrance_zone") == "Rifts"]
    out: list[tuple[dict, list[str], str]] = []
    for d in rows:
        owner = d
        dname = d.get("name")
        if not dname:
            # An unnamed row that states its entrance IS that dungeon's row
            # (`Z4_POI_Boss_BagonKing_1` shares Yet'Ibear's Throne's
            # entrance), so it belongs to the named row at the same entrance
            # rather than to a label made up from its id.
            zone = d.get("entrance_zone")
            same = [r for r in rows
                    if zone and r.get("name") and r.get("entrance_zone") == zone]
            if len(same) == 1:
                owner = same[0]
                dname = owner.get("name")
            elif (d.get("id") or "").startswith("POI_Rift") and rifts:
                owner = rifts[0]
                dname = owner.get("name")
            else:
                dname = names.poi_label(d.get("id") or "")
                if not dname:
                    continue
        # A row that also lists its own boss as a mob (the game-file
        # `BagonKing` row does) must not add a second, mob card next to the
        # boss card; the arena's boss is the rift row's boss for the same
        # reason once attributed.
        boss = owner.get("boss_id")
        mobs = [m for m in d.get("mobs") or [] if m and m != boss]
        # Keep a named dungeon that states a boss so its boss card stays even
        # when every "mob" it lists is that boss (`Egglektra's Nest` lists no
        # mobs at all).
        if mobs or (dname and boss):
            out.append((owner, mobs, dname))
    return out


@lru_cache(maxsize=16)
def units_by_region(region_id: str, ingame_order: bool = True) -> list[dict]:
    """All codex units in a region, with details, sorted by natural game order.

    Cached: the returned entries are shared across calls, so callers must treat
    them as read-only (pure-data contract).
    """
    from . import dungeons
    e_data = enemies_data()
    comp_data = {r["id"]: r for r in col.items("companions")}
    order_data = codex_order()
    d_mobs = dungeons.dungeon_unit_ids()

    # --- STRICT IN-GAME SEQUENCE ---
    # Build the list from compiled raw_codex data.
    if region_id == "Z0":
        order_entries = []
        for k in ("Z0", "Mounts", "Gliders"):
            val = order_data.get(k)
            if isinstance(val, list):
                order_entries.extend(val)
    else:
        order_entries = order_data.get(region_id)
        if not order_entries and order_data:
            for k, v in order_data.items():
                if k == region_id or k.startswith(f"{region_id} ") or k.startswith(f"{region_id}("):
                    order_entries = v
                    break

    if ingame_order and order_entries:
        if isinstance(order_entries, list) and order_entries and isinstance(order_entries[0], dict):
            if region_id == "Bosses":
                # One boss can guard two dungeons (Yet'Ina: Crystalline
                # Galleries + Yetina's Den), so the compiled order carries
                # one boss entry per dungeon. Keep the best row for each
                # boss id: the one with a baked entrance location, then the
                # higher level. Keeping the first row picked the entrance-less
                # Yetina's Den row, so the boss card had no map location and
                # could not track.
                best_boss: dict[str, dict] = {}
                for e in order_entries:
                    if not e.get("is_boss"):
                        continue
                    uid = e.get("id")
                    rank = (1 if e.get("dungeon_loc") else 0, e.get("level") or 0)
                    cur = best_boss.get(uid)
                    if cur is None or rank > (1 if cur.get("dungeon_loc") else 0,
                                              cur.get("level") or 0):
                        best_boss[uid] = e
                order_entries = [
                    e for e in order_entries
                    if not e.get("is_boss") or best_boss.get(e.get("id")) is e]
            out = []
            seen = set()
            for entry in order_entries:
                uid = entry['id']
                if uid in seen: continue
                # The catalog only calls a companion obtainable when the data
                # shows how (world spawn, pet-shop item, shop/EA id); the rest
                # are unreleased variants (the IceCrab "Little Crab" family),
                # which are not Collection cards.
                if region_id == "Pets" and is_unreleased(entry):
                    continue
                seen.add(uid)
                info = e_data.get(uid, {})
                # A dump row can carry the bare id as its name (a cloned
                # placement the dump never named); the unit sheet's resolved
                # name is the readable one there.
                nm = entry.get("name")
                if not nm or nm == uid:
                    nm = info.get("name")
                if not nm or nm == uid:
                    # Never print a raw id a label could spell out.
                    nm = names.unit_name(uid)
                # A dump row can also carry the bare id as its icon (`X_2`),
                # which names no sprite: the base unit's art is the real key.
                icon = entry.get("icon") or info.get("icon")
                if not icon or icon == uid:
                    icon = clone_base_id(uid) or uid
                item = {
                    **entry,
                    "name": nm,
                    "icon": icon,
                    "coords": entry.get("coords") or entry.get("locations") or [],
                    # The dump row states the badge flags only sometimes:
                    # BagonKing's row carries `is_elite` but not `is_boss`,
                    # so Yet'Ibear's Throne's card drew the silver elite
                    # border while the unit sheet calls it the dungeon's
                    # boss (`isBoss: true`).
                    "is_boss": bool(entry.get("is_boss",
                                            units.is_boss(uid))),
                    # Dungeon-ONLY, not "appears in a dungeon": a world unit the
                    # instances reuse (Bear_Z4W, Swarowl_Bat_Z4W) keeps its
                    # open-world spawns and must not carry the gate marker.
                    "is_dungeon": entry.get("is_dungeon", is_dungeon_only_unit(
                        uid, uid in d_mobs,
                        entry.get("coords") or entry.get("locations")))
                }
                # Pets group by species (compiled `group` or the ID prefix)
                if region_id == "Pets":
                    item["type"] = _pet_display_type(entry, uid)
                out.append(item)
            if region_id == "Bosses":
                # Union the dungeon rosters. The dump's own order can lack a
                # mob the roster places (a spawner-only unit the dump never
                # showed, `Kobold_Ratsar_Caster`), and iterating only the
                # order dropped that mob from this list entirely. It still
                # belongs to its dungeon, so it keeps a card with the best
                # name and art the data actually has.
                for d, mobs, dname in _dungeon_rosters():
                    for mid in mobs:
                        if mid in seen:
                            continue
                        seen.add(mid)
                        info = e_data.get(mid, {})
                        nm = info.get("name")
                        if not nm or nm == mid:
                            nm = names.unit_name(mid)
                        out.append({
                            "id": mid, "name": nm, "type": dname,
                            "icon": info.get("icon") or clone_base_id(mid) or mid,
                            "is_boss": False,
                            "is_elite": info.get("isElite", False),
                            "is_critter": False,
                            "level": d.get("level", 99),
                            "is_rift": d.get("entrance_zone") == "Rifts",
                            "drops_spark": units.drops_spark(mid),
                            "coords": info.get("coords", []),
                            "is_dungeon": is_dungeon_only_unit(
                                mid, True, info.get("coords")),
                        })
            return out

        # Legacy string-based order
        # Build a searchable map of EVERYTHING in the catalog
        catalog = {}
        for uid, info in e_data.items():
            nm = info.get("name") or names.unit_name(uid) or ""
            nm_low = nm.lower()
            entry = {
                "id": uid, "name": nm,
                "icon": info.get("icon") or uid,
                "is_boss": units.is_boss(uid), "is_elite": info.get("isElite", False),
                "is_critter": info.get("isCritter", False),
                "drops_spark": units.drops_spark(uid),
                "coords": info.get("coords", []),
                "is_dungeon": is_dungeon_only_unit(uid, uid in d_mobs,
                                                   info.get("coords"))
            }
            if nm_low: catalog[nm_low] = entry
            catalog[uid.lower()] = entry

        for uid, cinfo in comp_data.items():
            nm = cinfo.get("name") or names.unit_name(uid) or ""
            nm_low = nm.lower()
            entry = {
                "id": uid, "name": nm,
                "icon": cinfo.get("icon") or uid,
                "is_boss": units.is_boss(uid), "is_elite": False,
                "is_critter": True,
                "drops_spark": units.drops_spark(uid),
                "coords": cinfo.get("coords", []),
                "is_dungeon": is_dungeon_only_unit(uid, uid in d_mobs,
                                                   cinfo.get("coords"))
            }
            if nm_low: catalog[nm_low] = entry
            catalog[uid.lower()] = entry

        out = []
        seen = set()
        for target in order_entries:
            t_low = target.lower()
            match = None
            if t_low in catalog:
                match = catalog[t_low]
            else:
                # Fuzzy fallback: does any key contain the target string?
                for k, v in catalog.items():
                    if t_low in k:
                        match = v
                        break

            if match and match["id"] not in seen:
                out.append(match)
                seen.add(match["id"])

        return out

    # --- STANDARD LOGIC (ONLY IF INGAME_ORDER IS OFF OR SPECIAL TAB) ---
    if region_id == "Z0":
        # Automatic catch-all for anything not classified in the main regions + Mounts & Gliders
        out = []
        seen_names = set()
        
        # Add Mounts & Gliders to Others
        for cat in ("mounts", "gliders"):
            for r in col.items(cat):
                nm = r.get("name") or r["id"]
                if nm and nm.lower() not in seen_names:
                    seen_names.add(nm.lower())
                    out.append({
                        "id": r["id"],
                        "name": nm,
                        "type": cat.capitalize(),
                        "icon": r.get("icon") or r["id"],
                        "is_boss": False,
                        "is_elite": False,
                        "is_critter": True,
                        "coords": [],
                        "is_dungeon": False
                    })

        u_regions = unit_regions()
        all_main_ids = set()
        for rid in (*zone_region_ids(), "Bosses", "Pets"):
            region_entries = order_data.get(rid, [])
            if isinstance(region_entries, dict):
                for tp_list in region_entries.values():
                    for entry in tp_list: all_main_ids.add(entry["id"])
            else:
                for entry in region_entries:
                    if isinstance(entry, dict): all_main_ids.add(entry["id"])

        for uid, rid in u_regions.items():
            if rid == "Z0" and uid not in all_main_ids:
                info = e_data.get(uid, {})
                nm = info.get("name") or names.unit_name(uid)
                if not nm or nm.lower() in seen_names: continue
                seen_names.add(nm.lower())
                out.append({
                    "id": uid, "name": nm,
                    "type": info.get("type") or "Misc",
                    "icon": info.get("icon") or uid,
                    "is_boss": units.is_boss(uid),
                    "is_elite": info.get("isElite", False),
                    "is_critter": info.get("isCritter", False),
                    "coords": info.get("coords", []),
                    "is_dungeon": is_dungeon_only_unit(uid, uid in d_mobs,
                                                       info.get("coords"))
                })
        return sorted(out, key=lambda x: (x.get("type") or "", x["name"].lower()))

    if region_id == "Bosses":
        out = []
        # Deduped per (id, dungeon name): a roster row is emitted once per
        # dungeon it belongs to (a shared mob really is in both), while the
        # rift arena's roster is the rift rows' own roster attributed here.
        seen_bosses = set()
        seen_mobs = set()
        for d, mobs, dname in _dungeon_rosters():
            if d.get("entrance_zone") == "Rifts" and not dname.lower().startswith("rift"):
                dname = f"Rift {dname}"

            # Boss
            bid = d.get("boss_id")
            if bid and (bid, dname) not in seen_bosses:
                seen_bosses.add((bid, dname))
                info = e_data.get(bid, {})
                nm = d.get("boss_name") or info.get("name") or names.unit_name(bid)
                out.append({
                    "id": bid,
                    "name": nm,
                    "type": dname,
                    "is_boss": True,
                    "is_elite": False,
                    "is_critter": False,
                    "level": d.get("level", 99),
                    "is_rift": d.get("entrance_zone") == "Rifts",
                    "drops_spark": units.drops_spark(bid),
                    # Dungeon-ONLY: a unit the instance reuses but the open
                    # world also spawns keeps its spawn dots and gets the
                    # gate added as one extra pin by the entrance resolver.
                    "coords": info.get("coords", []),
                    "is_dungeon": is_dungeon_only_unit(bid, True, info.get("coords"))
                })
            
            # Mobs
            for mid in mobs:
                if (mid, dname) in seen_mobs:
                    continue
                seen_mobs.add((mid, dname))
                info = e_data.get(mid, {})
                nm = info.get("name")
                if not nm or nm == mid:
                    # Never print a raw id a label could spell out; a unit
                    # with no row at all (`OgreHuman_Z1W_Claws`) still gets
                    # a readable label instead of a blank.
                    nm = names.unit_name(mid)
                out.append({
                    "id": mid,
                    "name": nm,
                    # The enemies manifest carries the card's art (a derived
                    # clone row points at its base unit's icon), so pass it on
                    # instead of letting the card key the atlas by the raw id
                    # and paint an empty tile.
                    "icon": info.get("icon") or clone_base_id(mid) or mid,
                    "type": dname,
                    "is_boss": False,
                    "is_elite": info.get("isElite", False),
                    "is_critter": False,
                    "level": d.get("level", 99),
                    "is_rift": d.get("entrance_zone") == "Rifts",
                    "drops_spark": units.drops_spark(mid),
                    "coords": info.get("coords", []),
                    "is_dungeon": is_dungeon_only_unit(mid, True, info.get("coords"))
                })
        return out

    if region_id in ("Mounts", "Gliders"):
        cat_key = region_id.lower()
        items = col.items(cat_key)
        out = []
        for r in items:
            out.append({
                "id": r["id"],
                "name": r.get("name") or r["id"],
                "type": region_id,
                "icon": r.get("icon") or r["id"],
                "is_boss": False,
                "is_elite": False,
                "is_critter": True,
                "coords": [],
                "is_dungeon": False
            })
        return sorted(out, key=lambda x: x["name"].lower())

    u_regions = unit_regions()
    # Cache for companion data
    comp_data = {r["id"]: r for r in col.items("companions")}
    
    out = []
    seen_names = set()
    
    # Iterate over all known units that have been assigned to a region
    for uid, rid in u_regions.items():
        if rid == region_id:
            info = e_data.get(uid, {})
            # Same rule as the ordered path: unreleased pets are not
            # Collection cards.
            if region_id == "Pets" and is_unreleased(info):
                continue

            # Prefer or fallback to companion catalog data if it's a companion
            cinfo = comp_data.get(uid)
            if cinfo:
                # Merge: companion catalog has better icons for the UI
                info = {**info, **cinfo}

            nm = info.get("name")
            # If name is missing or is just the ID, try the smarter resolver
            if not nm or nm == uid:
                nm = names.unit_name(uid)

            if nm:
                if nm.lower() in seen_names:
                    continue
                seen_names.add(nm.lower())

            # Use species (from ID prefix) as the primary type for Pets to group them
            tp = info.get("type")
            if region_id == "Pets":
                if "_" in uid:
                    prefix = uid.split("_")[0]  # e.g. 'Rabbit' from 'Rabbit_Yellow'
                    # Strip "Spark" prefix if it's attached to the species name (e.g. SparkHorse -> Horse)
                    if prefix.startswith("Spark") and prefix[5:6].isupper():
                        prefix = prefix[5:]
                    tp = prefix
                else:
                    # Fallback for IDs without underscores (like 'YellowRabbits')
                    tp = info.get("subtype") or tp
                    for species in ["Rabbit", "Sheep", "Squirrel", "Horse", "Lizard", "Frog"]:
                        if species in uid:
                            tp = species
                            break

            out.append({
                "id": uid,
                "name": nm,
                "type": tp,
                "icon": info.get("icon") or uid,
                "is_boss": units.is_boss(uid),
                "is_elite": info.get("isElite", False),
                "is_critter": region_id == "Pets" or info.get("isCritter", False),
                "drops_spark": units.drops_spark(uid),
                "coords": info.get("coords", []),
                "is_dungeon": is_dungeon_only_unit(uid, uid in d_mobs,
                                                   info.get("coords"))
            })
            
    # Sort primarily by type for pets and bosses, otherwise by name
    if region_id in ("Pets", "Bosses"):
        # Group by type (species/dungeon), then boss first, then alphabetical by name
        return sorted(out, key=lambda x: (x["type"] or "", not x.get("is_boss", False), x["name"].lower()))

    # Sort primarily by name, secondarily by ID
    return sorted(out, key=lambda x: (x["name"].lower(), x["id"]))
