"""Item-page list support: row roles, display constants, quick-tab sync,
the matched-stat tag delegate, flow layout, and the stat-card builder.
The Drops From body lives in drops.py and the UPGRADE LADDER matrix in
upgrades_matrix.py, so each file stays under the line budget.
"""
from __future__ import annotations

import sys
from functools import lru_cache

from PySide6 import QtCore, QtGui, QtWidgets

from ... import theme
from ...layout import CardScroll, FlowLayout, FlowRow, WrapLabel, clear_layout
from ....data import items as idata
from ....data import names
from ....rules import RARITY_RANK
from ..tile_delegate import paint_accent_header, paint_tag_chips

# Re-exported from ui/layout.py because the item page's siblings and the tests
# import them THROUGH here (`from .support import FlowLayout`), which is exactly
# what a linter cannot see: without __all__ the four read as unused imports.
# clear_layout is imported for this module's own use and stays out of the list.
__all__ = ["CardScroll", "FlowLayout", "FlowRow", "WrapLabel"]


# toggle / marker glyphs shared by the items pages — the right chevron (a
# collapsed row that opens to the right, like the In Recipes drawer), the
# down/up triangles for expand/collapse blocks (▾ on a collapsed header
# invites expansion, ▴ on an expanded one invites collapse), and the ◆
# that marks rift-acquired gear
GLYPH_RIGHT = "▸"
GLYPH_DOWN = "▾"
GLYPH_UP = "▴"
GLYPH_RIFT = "◆"

#: The items tables' one mono stack: the Enchants rows and the Trades card's
#: gift list paint their figures through this string.
MONO_CSS = f'font-family:"{theme.MONO_FONT}","Consolas";'


# the dungeon factions, in the Dungeons tab's canonical order, with their
# emoji — shared by that tab's faction chips and the Enchants page's
# Infusions columns. heroic_infusions() sorts alphabetically (Crimson ends
# up second there), so the DISPLAY order is this tuple's job, not the data
# layer's, and a faction from a future patch lands after these instead of
# vanishing. Nightling is the 2026 patch's Demon faction: the Infusion pool
# derives it from the item ids (it is literally named "Nightling" there),
# while the Dungeons tab reads its gear group under the item sheet's id
# "Demon" — both spellings map to the same blood-drop glyph and slot.
FACTION_ORDER = ("Bee", "Kobold", "Manfish", "Crimson", "Demon",
                 "Nightling")
FACTION_EMOJI = {"Bee": "🐝", "Kobold": "⛏", "Manfish": "🐟",
                 "Crimson": "🍷", "Demon": "🩸", "Nightling": "🩸",
                 "Swarowl": "🪶", "Bagon": "🐻"}

# item-sheet faction id -> the name the game shows. The 2026 patch renamed
# the Demon faction to Nightling (its infusion patterns and set pieces read
# "Nightling"), but the item sheet still keys the gear by "Demon", so the
# data key and the display name are kept apart here.
FACTION_LABEL = {"Demon": "Nightling"}


def faction_label(name: str) -> str:
    """Display name for a faction key ("Demon" -> "Nightling")."""
    return FACTION_LABEL.get(name, name)


def faction_rank(name: str) -> int:
    """Sort key for FACTION_ORDER; any faction the tuple doesn't know
    ranks last."""
    return (FACTION_ORDER.index(name) if name in FACTION_ORDER
            else len(FACTION_ORDER))


# --- quick gear-category tabs -------------------------------------------
# tab label -> category value: the app speaks "Jewelry" (the main page's
# equipment-tab name) where the data layer calls the category "Accessory".
# "@dungeon" is not a data category — the Dungeons tab swaps in the faction
# accordion view instead of the item list. "@items" is the same kind of
# sentinel: the Items tab shows every non-gear catalog row, so the quick
# category carries no meaning there (the matcher switches on it).
# The Jewelry tab is the Accessory category's one view: a lookup table over
# every ring/neck/trinket (items/jewelry_table.py), so that category has no
# tile grid of its own. The page picks the view from the category value.
# "@weapons_table" and "@armor_table" are the Weapons and Armor views
# (items/weapons_table.py, items/armor_table.py), sortable tables replacing
# the old tile tabs. Neither sentinel is a data category.
QUICK_TABS = (("Weapons", "@weapons_table"), ("Armor", "@armor_table"),
              ("Jewelry", "Accessory"), ("Dungeons", "@dungeon"))
# the Items tab's sentinel quick-category value — every NON-gear catalog row
ITEMS_TAB = "@items"
CAT_LABEL = {"Accessory": "Jewelry"}   # category display names

#: The Quick categories that show a TABLE in place of the tile grid. Both
#: tables take the page's own search box and class / type / rating chips, so
#: the tab code has ONE path for a table tab (`is_table_tab`, `active_table`).
TABLE_TABS = ("@weapons_table", "Accessory", "@armor_table")

#: Each table tab's table widget attribute name on the items page.
TABLE_VIEW_ATTRS = {"@weapons_table": "_items_weapons_table",
                    "Accessory": "_items_jewelry_table",
                    "@armor_table": "_items_armor_table"}
#: Every Quick category that swaps in its own view (the tables + Dungeons).
_VIEW_BY_CATEGORY = dict(TABLE_VIEW_ATTRS, **{"@dungeon": "_items_dungeon_view"})

#: A table tab's real data category, for the gates that read `category()`.
#: The Weapons and Armor tables filter on their own data category.
_TABLE_CATEGORY = {"@weapons_table": "Weapons", "@armor_table": "Armor"}


def is_table_tab(category: str) -> bool:
    """True when this Quick category swaps the tile list for a table."""
    return category in TABLE_TABS


def filter_category(category: str) -> str:
    """The data category a tab filters on ('@armor_table' -> 'Armor')."""
    return _TABLE_CATEGORY.get(category, category)


def built_view(page, name: str):
    """A Gear swap-in view widget if it has been built, else None.

    The Jewelry/Armor tables, the Dungeons view and the Items pool view are
    built on first use (page._items_ensure_view), so a hide/show pass must
    not read them through getattr(page, name): the page's __getattr__ would
    build them just to hide them.
    """
    return getattr(page, "__dict__", {}).get(name)


def active_table(page):
    """The table widget the current Quick category shows, or None."""
    name = TABLE_VIEW_ATTRS.get(getattr(page, "_items_category", ""), "")
    return built_view(page, name) if name else None


def sync_table_chips(page) -> None:
    """Show the active table's own slot-chip row (Jewelry's Ring / Neck /
    Trinket, Armor's slots) and hide the other's.

    The row is hosted in the page's filter panel under the quick tabs, so
    Clear all stays after every filter. Tables built without a page host
    the row inside themselves and need no show/hide here.
    """
    cat = getattr(page, "_items_category", "")
    for name, want_cat in (("_items_jewelry_table", "Accessory"),
                           ("_items_armor_table", "@armor_table")):
        tbl = built_view(page, name)
        row = getattr(tbl, "_chips_row", None)
        if row is None or not getattr(tbl, "_chips_row_hosted", False):
            continue
        row.setVisible(cat == want_cat)


def sync_type_chips_box(page) -> None:
    """Show the shared gear-type chip row only where it owns the filters.

    Weapons and the tile tabs show it. The Armor and Jewelry tables carry
    their own slot / Ring-Neck-Trinket chip rows above the table, so the
    shared row hides on those two tabs and the chips never double up.
    """
    box = getattr(page, "_items_type_chips_box", None)
    if box is None:
        return
    cat = getattr(page, "_items_category", "")
    want = bool(cat) and cat not in ("Accessory", "@armor_table")
    if box.isHidden() == want:
        box.setVisible(want)

# The Gear page's top-level tab strip. Loadout is gated, not deleted: the
# scoring model behind it is being rebuilt against the character skill /
# talent tree (docs/LOADOUT_REDESIGN.md), and the current one is a stat sum
# with a phrase list bolted on, which cannot see a class's token economy —
# a Mage's Spark gauge, a Warrior's Rage, a Priest's Prayers — and so cannot
# tell a build that works from one that starves.
#
# The gate follows the devicons precedent (`nav_registry.dev_icons_enabled`):
# present in a dev checkout, absent in a frozen build, one flag to reverse.
# The code, its ~2.2k lines and its tests all stay exactly where they are,
# so the rebuild starts from a warm checkout rather than a cold one. The page
# body is already lazy (`_items_ensure_loadout`), so an unreachable tab costs
# nothing at runtime either way.
# Merchants is NOT here. It started as a sixth top-level tab, which was two
# levels of navigation for a question the Items page already owns — what does
# each vendor stock — and it made the strip wide enough to crowd the tabs a
# player actually uses. It is now a chip in the Items tab's own category row
# (`@merchants` in `_page_all_items_view`), where it filters like Unreleased
# does, and the per-vendor view it holds is unchanged.
GEAR_TABS = ("Gear", "Items", "Loadout", "Enchants", "Farm")


def gear_tabs() -> tuple[str, ...]:
    """The Gear page's tab strip, Loadout included only where it is
    reachable. See `GEAR_TABS` for why it is gated rather than removed."""
    if loadout_enabled():
        return GEAR_TABS
    return tuple(t for t in GEAR_TABS if t != "Loadout")


def loadout_enabled() -> bool:
    """True when the Loadout tab is reachable. A dev checkout always has it;
    a frozen build never does. A build flag overrides, so the tab can be
    forced OFF in a dev run without editing code (the tab is under rewrite
    and a stale one is worse than none)."""
    import os
    flag = os.environ.get("FAREVER_LOADOUT", "").strip().lower()
    if flag in ("0", "off", "false", "no"):
        return False
    if flag in ("1", "on", "true", "yes"):
        return True
    return not getattr(sys, "frozen", False)# jewelry slots read as Ring / Neck / Trinket rather than the raw
# 'GearFinger' style ids — used for the type chips and sub-sections
_SLOT_LABELS = {"GearFinger": "Ring", "GearNeck": "Neck",
                "GearTrinket": "Trinket"}


def slot_label(t: str) -> str:
    return _SLOT_LABELS.get(t, names.humanize(t))


def pool_row_label(item: dict) -> str:
    """The text a tile row shows for an item.

    Uses `cache_display_name` for boxes so colliding sheet names stay distinct
    in lists. A box's own page still shows its sheet name. Other item types
    keep their own name.
    """
    from ....data.items import sources

    iid = item.get("id") or ""
    if iid and iid in sources.heroic_cache_spec():
        return sources.cache_display_name(iid)
    return item.get("name") or iid


# weapon variants -> family: all axes / swords / maces share one chip so
# the chip row stays short (Fighter's 10 weapon types collapse to 4)
_WEAPON_FAMILIES = {"Axe": "Axes", "GreatAxe": "Axes",
                     "DualAxes": "Axes", "Sword": "Swords",
                     "GreatSword": "Swords", "DualSwords": "Swords",
                     "Mace": "Maces", "GreatMace": "Maces",
                     "DualMaces": "Maces"}


def type_family(t: str) -> str:
    """The family key a weapon type belongs to (filtering and chips use
    families)."""
    return _WEAPON_FAMILIES.get(t, t)


def family_label(t: str) -> str:
    """Display label for a type's family ('DualAxes' -> 'Axes')."""
    return _WEAPON_FAMILIES.get(t, slot_label(t))


def class_type_map() -> dict[str, set[str]]:
    """Class -> gear families visible to it: equipable + universal ones."""
    items = idata.items()
    universal = {type_family(it.get("type")) for it in items
                 if idata.is_gear(it) and not it.get("classes")}
    out: dict[str, set[str]] = {}
    for cls in idata.gear_classes():
        usable = {type_family(it.get("type")) for it in items
                  if cls in (it.get("classes") or [])}
        out[cls] = usable | universal
    return out


def family_counts(cls: str = "", only: bool = False, rarities=(),
                  rating: str = "", mode: str = "gear") -> dict[str, int]:
    """Family -> gear item count for the type chips, mirroring the gear-tab
    matcher (class, Only, the rarity buttons, rating). `mode` mirrors
    _items_match's gear gate: "items" (the Items tab) inverts it — non-gear
    rows plus the Crafting-category cloth/leather mats the gear tab drops."""
    out: dict[str, int] = {}
    for it in idata.items():
        if mode == "items":
            if idata.is_gear(it) \
                    and idata.category(it.get("type")) != "Crafting":
                continue
        elif not idata.is_gear(it) \
                or idata.category(it.get("type")) == "Crafting":
            continue
        if is_hidden_shop_item(it):
            continue              # the shop stock the list never carries
        if not is_listable_item(it):
            continue              # codex-only rows the list never carries
        if not rarity_passes(it.get("id") or "", rarities):
            continue
        if rating and rating not in idata.gear_ratings(it.get("id") or ""):
            continue
        classes = it.get("classes") or []
        if classes:
            if cls and cls not in classes:
                continue         # not usable by the picked class
            if only and cls and len(classes) > 1:
                continue         # Only: dual-class gear drops out
        fam = type_family(it.get("type"))
        out[fam] = out.get(fam, 0) + 1
    return out
# compact stat names for the upgrade-gain chips / search tags — short
# forms keep the step cells narrow
CHIP_SHORT = {
    "Armor Penetration": "A.Pen", "Magic Penetration": "M.Pen",
    "Critical": "Crit", "Fervor": "Fervor", "Health": "HP",
    "Dexterity": "Dex", "Strength": "Str", "Faith": "Faith",
    "Intelligence": "Int", "Vitality": "Vit", "Parry": "Parry",
    "Armor": "Armor", "Spirit": "Spirit", "Will": "Will"}
# list-row roles (single source of truth for the page and its helpers)
ID_ROLE = QtCore.Qt.UserRole          # item id on every data row
HEADER_ROLE = QtCore.Qt.UserRole + 1  # category section rows
CAT_ROLE = QtCore.Qt.UserRole + 2     # category on every list row
TAG_ROLE = QtCore.Qt.UserRole + 3     # matched-stat labels for tag chips
TYPE_HEADER_ROLE = QtCore.Qt.UserRole + 4  # type sub-section rows
TYPE_ROLE = QtCore.Qt.UserRole + 5         # item type on data + header rows

HEADER_CLASS_ROLE = QtCore.Qt.UserRole + 8  # per-class count on a header


def max_item_level(it: dict) -> int:
    """The item's max iLevel — its fully upgraded value at the level it can
    actually reach. Drives the jewelry sort and tile badge."""
    fixed = idata.item_fixed_level(it)
    lvl = fixed if fixed else idata.item_scale_max_level(it.get("id") or "")
    path = idata.upgrade_path(
        it, level=lvl,
        rarity=idata.item_display_rarity(it.get("id") or ""))
    return path[-1] if path else 0


# Re-exported from the shared rule module (same ascending ranks catalog uses).
_RARITY_RANK = RARITY_RANK


def rarity_rank(rarity: str) -> int:
    """Numeric rarity order for rarity comparisons (Common 0 ..
    Legendary 4)."""
    return _RARITY_RANK.get(rarity or "", 0)


# the Rarity buttons (the pinned row above the list): multi-select EXACT
# match - Rare means only Rare, Epic means only Epic. The default
# (Rare + Epic) shows those two tiers and hides Common/Uncommon (see
# rarity_passes and ItemFiltersMixin._items_toggle_rarity).
# Every tier the gear data holds gets a button where the tab has it
# (ascending): Common is the starter clothes plus one practice sword, so it
# only appears on Weapons/Armor — Jewelry and the dungeon pools have none.
# Rare is the tier at rest — the default look. Legendary gets a button for
# the Weapons projection only: no gear in the catalog rolls it, so anywhere
# else it could never filter anything.
RARITY_BUTTONS = ("Common", "Uncommon", "Rare", "Epic", "Legendary")
# Rare + Epic is the default: every gear list opens showing those two
# tiers, while Uncommon/Common stay hidden.
RARITY_DEFAULT = frozenset({"Rare", "Epic"})

@lru_cache(maxsize=1)
def weapon_tier_rarities() -> tuple[str, ...]:
    """The tiers the WEAPONS surfaces may offer, DERIVED from the game's rows.

    A weapon is the one gear family whose tier is decided when it is GRANTED,
    not by which row you look at: armor has a separate Epic row per piece,
    while a weapon's row carries a single rarity and a BOX decides the rung it
    comes out at (`data/items.obtainable_tiers` — the Hero Weapon Cache rolls
    Epic..Legendary). So this is the union of what every catalog weapon can
    actually be handed out at, in ladder order.

    This replaced a flat ("Rare", "Epic", "Legendary") that every tab offered
    to every weapon: the rungs now come from `idata.obtainable_tiers`, so a
    vendor-only piece stays Rare-only while every boss-dropped weapon reads
    up to Legendary (the sheet's `generationChance` roll, scaled by each
    dungeon's difficulties) — an Epic reading of the wrong weapon is a claim
    no row supports.
    """
    seen: set[str] = set()
    for it in idata.items():
        if idata.category(it.get("type")) == "Weapons":
            seen.update(idata.obtainable_tiers(it.get("id") or ""))
    return tuple(sorted(seen, key=rarity_rank))


def weapon_tiers(item_id: str) -> tuple[str, ...]:
    """The tiers ONE weapon may be read at: its own obtainable set.

    Anything that is not a weapon answers with its display rarity, so a caller
    can ask for the readable tiers of any id without a category check first.
    """
    it = idata.item(item_id) or {}
    if idata.category(it.get("type")) == "Weapons":
        return idata.obtainable_tiers(item_id)
    own = idata.item_display_rarity(item_id)
    return (own,) if own else ()


def projection_rungs(item_id: str, read_tier: str | None) -> tuple[str, ...]:
    """The rungs to MARK on a tile that is being READ above the tier the game
    hands the piece out at: its own drop tier up to `read_tier`, or () when the
    reading is not above it.

    Boss gear is why this exists. A boss weapon drops authored Rare but rolls
    Rare/Epic/Legendary from its dungeon, so reading its chip at max IS the
    drop — the bands state the rungs the game can hand it out at, left to
    right, framed in the rung it is read at. A chip at a single rung (a
    vendor-only piece) carries that one band and looks exactly like the data.
    The Dungeons tab always reads at each weapon's max rung, so its boss
    chips wear the full ladder; the WEAPONS tab's projection reading marks
    the same way wherever it reads above the drop.
    """
    ladder = weapon_tier_rarities()
    own = weapon_tiers(item_id) if item_id else ()
    if not read_tier or not own:
        return ()
    if read_tier not in ladder or own[0] not in ladder:
        return ()
    low, high = ladder.index(own[0]), ladder.index(read_tier)
    return tuple(ladder[low:high + 1]) if high > low else ()

def rarity_passes(item_id: str, rarities=()) -> bool:
    """Tier gate shared by the browse matcher, the type-chip counts, the
    rarity counts and the Dungeons tab. EXACT multi-select — Rare passes
    only Rare, Epic only Epic. An empty set means no tier gate at all. Every category filters on its real tiers, jewelry
    included — its Uncommon pieces have a button of their own.

    WEAPONS filter on what the game can HAND THEM OUT at rather than on the
    row's own rarity: the row is single-rarity, so a display-Rare weapon a box
    grants at Epic is Epic here, and a boss weapon whose dungeon cannot roll
    above Rare cannot pass an Epic chip at all."""
    if not rarities:
        return True
    if idata.category((idata.item(item_id) or {}).get("type")) == "Weapons":
        return bool(set(idata.obtainable_tiers(item_id)) & set(rarities))
    return idata.item_display_rarity(item_id) in rarities

@lru_cache(maxsize=None)
def category_item_ids(category: str, mode: str = "gear") -> tuple[str, ...]:
    """The item ids a Quick category actually carries: the browse tabs'
    listable gear rows, or the faction drop pools the Dungeons tab renders.
    Backs both the Rarity buttons and their counts.
    An empty category — the active Quick tab clicked off, when the list shows
    every tab at once — carries the whole equipment pool, so the Rarity
    buttons keep real counts there instead of reading '· 0'.
    The Items tab (mode="items") carries the complement: every listable row
    the gear tab drops — non-gear catalog rows keyed off their broad
    category, plus the two cloth/leather mats that are gear-typed but
    Crafting-category (the gear tab is equipment only)."""
    category = _TABLE_CATEGORY.get(category, category)
    if mode == "items":
        ids: list[str] = []
        for it in idata.items():
            iid = it.get("id") or ""
            if is_hidden_shop_item(it) or not is_listable_item(it):
                continue
            if idata.is_gear(it) \
                    and idata.category(it.get("type")) != "Crafting":
                continue
            if category and category != "@items" \
                    and idata.category(it.get("type")) != category:
                continue
            ids.append(iid)
        return tuple(ids)
    if category == "@dungeon":
        ids: list[str] = []
        for g in idata.dungeon_drop_groups():
            ids.extend(g["shared"])
            ids.extend(idata.epic_pieces(g))
            for b in g["bosses"]:
                ids.extend(b["weapons"])
        return tuple(dict.fromkeys(i for i in ids if i))
    out: list[str] = []
    for it in idata.items():
        iid = it.get("id") or ""
        if not idata.is_gear(it) or is_hidden_shop_item(it) \
                or not is_listable_item(it):
            continue
        cat = idata.category(it.get("type"))
        if cat == "Crafting":
            continue              # the gear tab is equipment only
        if category and cat != category:
            continue
        out.append(iid)
    return tuple(out)


@lru_cache(maxsize=None)
def category_rarities(category: str, mode: str = "gear") -> frozenset[str]:
    """The rarities the current tab's items actually roll — the Rarity
    buttons don't carry dead tiers (no gear in the catalog is Legendary, so
    that button would filter nothing anywhere). A tier absent here cannot
    match any row. This is also the snap source of truth for the filter."""
    return frozenset(idata.item_display_rarity(i)
                     for i in category_item_ids(category, mode))


def rarity_tab_key(category: str) -> str:
    """Saved-choice key for a Gear tab: its category value, with the empty
    (all-gear) view keyed as '@all'."""
    return category or "@all"


def rarity_choice_for_tab(saved, category: str,
                          mode: str = "gear") -> set[str]:
    """The Rarity buttons' tier set to show on a tab from a saved choice.

    No saved choice (None) gives the plain default, Rare + Epic, exactly as
    before. A saved choice only keeps tiers the tab's items actually carry.
    If that leaves no tier selected (an empty list, unknown names, or only
    tiers this tab has none of), fall back to Rare + Epic restricted to the
    tab's tiers; if those are absent too, the highest tier the tab carries.
    A tab with no tiers at all gives the plain default.
    """
    if saved is None:
        return set(RARITY_DEFAULT)
    tiers = set(category_rarities(category, mode))
    pick = {r for r in saved
            if isinstance(r, str) and r in RARITY_BUTTONS and r in tiers}
    if pick:
        return pick
    fallback = set(RARITY_DEFAULT) & tiers
    if fallback:
        return fallback
    if tiers:
        return {max(tiers, key=rarity_rank)}
    return set(RARITY_DEFAULT)


def rarity_counts(cls: str = "", only: bool = False, rating: str = "",
                  category: str = "", ids=None) -> dict[str, int]:
    """Rarity -> row count for the Rarity buttons ('Rare · 311'): how many
    rows have that EXACT tier, once the class / Only / rating
    chips are applied. Each button counts only its own tier.
    `ids` overrides the category's pool — the Dungeons tab counts the
    active faction's drops, not every faction's."""
    out: dict[str, int] = {}
    for iid in (category_item_ids(category) if ids is None else ids):
        it = idata.item(iid) or {}
        classes = it.get("classes") or []
        if classes:
            if cls and cls not in classes:
                continue         # not usable by the picked class
            if only and cls and len(classes) > 1:
                continue         # Only: dual-class gear drops out
        if rating and rating not in idata.gear_ratings(iid):
            continue
        if idata.category(it.get("type")) == "Weapons":
            # a weapon reads through every rung the game can hand it out at
            # ('Epic · 4' = four weapons can come out Epic), not its single
            # row rarity
            tiers = idata.obtainable_tiers(iid)
        else:
            tiers = (idata.item_display_rarity(iid),)
        if not any(tiers):
            continue                  # no tier in the data: no button counts it
        for rar in dict.fromkeys(tiers):
            if rar:
                out[rar] = out.get(rar, 0) + 1      # exact tier only
    return out


def type_header_label(typ: str, count: int) -> str:
    """Type section text: 'SWORD · 12' (one section per gear type)."""
    base = slot_label(typ).upper()
    return f"{base} · {count}" if count else base


# the item tables' stat-chip labels: a long name would wrap a narrow column
STAT_SHORT = {"Armor Penetration": "ArPen", "Magic Penetration": "MaPen",
              "Critical": "Crit", "Vitality": "Vita"}


def table_level(it: dict) -> int:
    """The level the gear tables read a piece at: its max drop level.

    Crafted gear reads its fixed craft level; world-drop jewelry reads
    the top WorldLoot level (the highest WorldLoot mob's level +2, capped);
    other zone and vendor gear reads its authored drop level (the tier
    the piece is actually found at); dungeon gear reads the game cap,
    because a dungeon's Veteran and Heroic runs drop the piece at the
    cap whatever its Normal level is; gear with no source at all (the
    starter clothes) reads level 1.

    The gear card's scale slider is NOT this rule: it still opens on the
    game cap for every piece it shows.
    """
    fixed = idata.item_fixed_level(it)
    if fixed:
        return fixed
    # Faction loot (the dungeon sets, the Z4 sets, the Demon set) comes
    # out of the faction / rift pools, so it reads at the cap. A "Craft"
    # faction is the craft pool, not a dungeon: it keeps its own level.
    faction = it.get("faction") or ""
    if faction != "Craft" and (faction or idata.item_is_dungeon_gear(
            it.get("id") or "")):
        return idata.GEAR_LEVEL
    # World-drop jewelry rolls from WorldLoot, not at its authored tier.
    if (idata.category(it.get("type") or "") == "Accessory"
            and not idata.recipe(it.get("id") or "")
            and it.get("drops")):
        return idata.world_drop_max_level()
    lvl = it.get("level")
    if isinstance(lvl, int) and lvl >= 1:
        return min(lvl, idata.GEAR_LEVEL)
    if it.get("drops"):
        return idata.GEAR_LEVEL      # player-scale caches roll at your level
    return 1


def stat_map(it: dict) -> dict[str, float]:
    """A gear piece's stat lines at its own level, keyed by the short label.

    Shared by the Jewelry and Armor tables so both read the same numbers
    through the same loader (`gear_stats`).

    The level is the piece's max drop level (`table_level`): a crafted
    piece's fixed craft level, the cap for dungeon/faction gear and
    world-drop jewelry (WorldLoot rolls up to the highest WorldLoot mob's
    level +2, L34), else the authored drop level for other world gear,
    else level 1
    for gear with no source at all.

    Repeated labels sum, never overwrite: `stat_rows` can hand back the same
    stat twice, and a dict build would keep only the last one.
    """
    lvl = table_level(it)
    gs = idata.gear_stats(it, lvl) or {}
    rows = idata.stat_rows(gs.get("stats")) or idata.own_stats(it) or []
    out: dict[str, float] = {}
    for r in rows:
        key = STAT_SHORT.get(r["label"], r["label"])
        out[key] = out.get(key, 0) + r["value"]
    return out


def chip_style(color: str, size: int = 11) -> str:
    """A value chip's stylesheet: tinted background, matching border,
    rounded corners. Shared by the Enchants page's signed stat cells and
    rarity trades."""
    return (f"color:{color};font-family:\"{theme.MONO_FONT}\", "
            "\"Consolas\", monospace;"
            f"font-size:{size}px;font-weight:700;"
            f"background:{theme.with_alpha(color, 25)};"
            f"border:1px solid {theme.with_alpha(color, 90)};"
            "border-radius:3px;padding:1px 5px;")


# --- tile-grid sizing -------------------------------------------------
# icon-above-name tiles (the codex look); type headers are full-width items
# whose huge width makes the icon grid wrap to a fresh row (the classic
# grouped-icon-view trick: a header wider than the viewport takes its line)
TILE_W = 74             # tile width — 5 fit per row in the list column
TILE_ICON = 64        # icon size inside the tile (matches setIconSize)
TILE_TEXT_MAX = 4       # hard cap — longer names elide instead of growing
# header class-line font: fixed PIXEL size (DPI-independent)
_CLASS_FONT_PX = 11
HEADER_W = 3000         # header width — wider than any viewport
HEADER_H = 26           # header row height (single-line: title only)
HEADER_EXTRA_CLASS = 20 # extra height for the per-class count line


def tile_height(name: str, font: QtGui.QFont | None = None) -> int:
    """Tile height: icon + the wrapped name (1-4 lines), measured with
    QTextLayout so the count never clips the last line."""
    f = font or QtWidgets.QApplication.font()
    fm = QtGui.QFontMetrics(f)
    avail = TILE_W - 12 - 4     # 6px padding each side, minus safety
    tl = QtGui.QTextLayout(name or "", f)
    tl.beginLayout()
    lines = 0
    while True:
        ln = tl.createLine()
        if not ln.isValid():
            break
        ln.setLineWidth(avail)
        lines += 1
    tl.endLayout()
    lines = min(max(lines, 1), TILE_TEXT_MAX)
    return TILE_ICON + 6 + lines * fm.lineSpacing() + 16


def prewarm_tiles(parent=None, batch: int = 160) -> QtCore.QTimer | None:
    """Warm the Items page's tile icons off the critical path, chunked so
    startup never blocks on them. Returns the driving timer (None when
    there's nothing to warm); the caller keeps it alive."""
    from ....data import icons
    from ....data import items as idata
    from ... import theme
    items = [it for it in idata.items() if is_listable_item(it)]
    if not items:
        return None
    timer = QtCore.QTimer(parent)
    timer.setInterval(0)
    idx = 0

    def _tick():
        nonlocal idx
        end = min(idx + batch, len(items))
        for it in items[idx:end]:
            iid = it["id"]
            rar = idata.item_display_rarity(iid)
            icons.tile("item", iid, TILE_ICON, theme.rarity_color(rar))
        idx = end
        if idx >= len(items):
            timer.stop()

    timer.timeout.connect(_tick)
    timer.start()
    return timer


# The one sentence both the tile badge and the row tooltip use (see
# sources.item_unreleased — the reason line is the single source of truth).
UNRELEASED_TIP = ("UNRELEASED — the game ships this piece but no loot table, "
                  "recipe or vendor hands it out yet.")
# The synthetic section unreleased gear is filed under — never a real gear
# type. Those pieces get ONE bar at the end of a tab's grid instead of
# sitting inside their type's section: a weapon no table, recipe or vendor
# hands out is not part of that type's live list, and mixing it in made the
# main grid read as if the data had drops for it.
UNRELEASED_TYPE = "@unreleased"
UNRELEASED_HEADER = "UNRELEASED"


class TileDelegate(QtWidgets.QStyledItemDelegate):
    """Paints the item tile grid: type headers as full-width accent bars,
    item tiles as the codex-style icon-above-name, with the matched-stat
    chips at the tile's top-right on search results and an UNRELEASED mark
    along the bottom edge of gear the game does not hand out yet."""

    def paint(self, painter, option, index):
        if index.data(TYPE_HEADER_ROLE):
            segs = index.data(HEADER_CLASS_ROLE) or ()
            paint_accent_header(painter, option, index.data() or "", segs)
            return
        opt = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = option.widget
        style = widget.style() if widget else QtWidgets.QApplication.style()
        style.drawControl(QtWidgets.QStyle.CE_ItemViewItem, opt, painter,
                          widget)
        tags = index.data(TAG_ROLE) or ()
        if tags:
            paint_tag_chips(painter, option, tags, CHIP_SHORT)
        iid = index.data(ID_ROLE)
        if iid and idata.item_unreleased(iid):
            _paint_unreleased(painter, option)


# the tile's inner padding (QListWidget::item) — the icon starts this far
# inside the item rect, so the mark's band is pinned to the icon's own edge
_TILE_PAD = 4


def _paint_unreleased(painter, option) -> None:
    """The tile's UNRELEASED mark: a plate across the BOTTOM EDGE OF THE ICON.

    It used to be a caption on the tile's bottom edge, which is where a
    short name's single line runs — the two overlapped. The icon band is the
    one strip the name can never reach: the name always starts below the
    icon, and the plate is clipped to the icon's width.
    """
    w = min(option.rect.width(), TILE_ICON)
    h = 13
    x = option.rect.left() + (option.rect.width() - w) // 2
    y = option.rect.top() + _TILE_PAD + TILE_ICON - h
    plate = QtCore.QRect(x, y, w, h)
    f = QtGui.QFont(option.font)
    f.setPixelSize(8)
    f.setBold(True)
    painter.save()
    painter.setPen(QtCore.Qt.NoPen)
    band = QtGui.QColor(theme.PANEL)
    band.setAlpha(225)
    painter.setBrush(band)
    painter.drawRect(plate)
    painter.setFont(f)
    painter.setPen(QtGui.QColor(theme.GOLD))
    painter.drawText(plate, QtCore.Qt.AlignCenter, "UNRELEASED")
    painter.restore()




def quick_pick(page, text: str, record_history: bool = True) -> None:
    """Quick-tab click: set gear category filter and scroll list to top."""
    _quick_pick_inner(page, text, record_history)


def _quick_pick_inner(page, text: str, record_history: bool = True) -> None:
    cat = dict(QUICK_TABS)[text]
    old_cat = getattr(page, "_items_category", "")
    if record_history and old_cat != cat:
        hist = getattr(page, "_items_category_history", None)
        if hist is None:
            hist = page._items_category_history = []
        for t, c in QUICK_TABS:
            if c == old_cat:
                hist.append(t)
                break
    page._items_category = "" if page._items_category == cat else cat
    # the Rarity buttons restore the saved choice of the tab being entered
    load_rarity = getattr(page, "_items_load_rarity_choice", None)
    if callable(load_rarity):
        load_rarity(page._items_category)
    if page._items_category != old_cat:
        # a type chip belongs to the category it was picked under
        page._items_type_filter.clear()
        for chip in getattr(page, "_items_type_chips", {}).values():
            if chip.isChecked():
                silent = getattr(chip, "set_checked_silent", None)
                if callable(silent):
                    silent(False)
                else:
                    try:
                        chip.blockSignals(True)
                        chip.setChecked(False)
                    finally:
                        chip.blockSignals(False)
        # a table's own slot pick belongs to the tab it was made on
        for tname in ("_items_jewelry_table", "_items_armor_table"):
            tb = built_view(page, tname)
            if tb is not None and hasattr(tb, "reset_filters"):
                tb.reset_filters()
        # switching Quick tabs: clear the card the old tab put on the
        # right side (item card, dungeon faction card or boss card), so the
        # new tab opens with a clean pane. Clearing _dg_pane_state makes
        # Dungeons rebuild its card on entry instead of keeping an empty one.
        show = getattr(page, "_items_show", None)
        if callable(show):
            show(None)
        page._dg_pane_state = ""
    # build the tab's own view the first time the tab is opened: the page
    # creates only the Weapons table (the default tab) up front
    view = _VIEW_BY_CATEGORY.get(page._items_category)
    if view is not None:
        page._items_ensure_view(view)
    sync_quick_tabs(page)
    sync_type_chips_box(page)
    sync_table_chips(page)
    # the Dungeons tab swaps the faction accordion in place of the tile list;
    # the Jewelry tab swaps its lookup table in the same slot. The accordion
    # is filled while hidden and shown only once: showing it first and then
    # letting ensure_card re-render the boss list and the detail pane
    # painted the Dungeons tab twice on every switch.
    on = page._items_category == "@dungeon"
    table = is_table_tab(page._items_category)
    # ONE path for a table tab: keep both tables hidden while the filter pass
    # fills the active one, then show it. The table is complete in its first
    # shown frame, and there is no second build once it is on screen. Both
    # tables take the page's own search box and chips, so neither carries
    # controls of its own.
    #
    # Order matters for the flash: _items_rebuild_filters (which calls
    # _items_update_chips) must run BEFORE any view is shown. Showing the
    # list first forces a layout pass at the OLD chip heights (the next
    # paint draws that old-height frame), and the chip sync that follows
    # then resizes everything again — the visible second frame on every
    # switch. Running the chip sync while every content view is hidden
    # lets the box measure the new heights in one pass; the views are
    # shown only once, at the final sizes. (setVisible and the chip sync
    # themselves queue no paint while the views stay hidden.)
    for name in ("_items_jewelry_table", "_items_armor_table",
                 "_items_weapons_table"):
        w = built_view(page, name)
        if w is not None:
            w.setVisible(False)
    page._items_list.setVisible(False)
    dv = built_view(page, "_items_dungeon_view")
    if dv is not None:
        dv.setVisible(False)
    # the type chips carry the new tab's counts (a table tab's are all-tier),
    # and this is what shows or hides them for the tab
    page._items_rebuild_filters()
    page._items_refilter()
    # a Dungeon view's accordion is filled while hidden (fill-on-show in
    # dungeon_view.py calls ensure_card; doing it here, before the show,
    # keeps the boss list and the detail card in the first shown frame)
    if on and dv is not None:
        dv.ensure_card()
        dv.setVisible(True)
    elif table:
        tbl = active_table(page)
        if tbl is not None:
            tbl.setVisible(True)
    elif not on:
        page._items_list.setVisible(True)
    # dev-only Armor Table layout variants: hide/show the detail card on
    # the two table tabs (and push the variant into the Armor Table)
    from . import table_layout
    table_layout.sync_detail(page)
    if hasattr(page, "_items_list"):
        page._items_list.scrollToTop()
    # Force the pending layout pass NOW, before the click returns: the
    # chip sync above only posts a LayoutRequest, and the paint queued
    # by the click can run BEFORE that request lands, drawing the
    # previous tab's heights once (the visible second frame on every
    # switch). Measured: plain activate() on every layout still leaves
    # the box at the old height, because the parent QVBoxLayout keeps
    # its cached size until a visibility change inside it forces the
    # recalculation — which is exactly what sync_detail's
    # setVisible on the detail scroll does. Flushing the posted layout
    # events (sendPostedEvents for LayoutRequest) after that visibility
    # change settles the box to the new heights in this same handler,
    # so the queued paint draws only the final sizes.
    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.LayoutRequest)


def sync_quick_tabs(page) -> None:
    """Check the quick tab matching the current category and view, else none."""
    if not hasattr(page, "_items_quick"):
        return
    cat = getattr(page, "_items_category", "")
    for text, c in QUICK_TABS:
        if c == cat:
            page._items_quick.setCurrentText(text)
            return
    page._items_quick.clear()


def rebuild_filter_chips(box: QtWidgets.QWidget, lay, active: list,
                         on_clear, clear_all: bool = False) -> None:
    """Rebuild the removable filter-chip row: one chip per active filter
    plus a Clear all link. `active` is [(control, label, value)]; the row
    hides itself when nothing is active unless `clear_all`."""
    # No-op when the row already shows exactly this: deleting and
    # recreating the chip buttons on every refilter queues a deferred
    # layout pass that repaints the page a second time per switch.
    sig = tuple((id(e[0]), e[1], e[2]) for e in active) + (("__all__",) if clear_all else ())
    if getattr(box, "_chip_row_sig", None) == sig and lay.count():
        return
    box._chip_row_sig = sig
    clear_layout(lay)
    for entry in active:
        combo, label, val = entry[0], entry[1], entry[2]
        chip = QtWidgets.QPushButton(f"{label.upper()} · {val}  ×")
        chip.setCursor(QtCore.Qt.PointingHandCursor)
        chip.setStyleSheet(
            f"QPushButton {{ background: {theme.with_alpha(theme.ACCENT, 16)}; "
            f"color: {theme.TEXT}; border: 1px solid {theme.with_alpha(theme.ACCENT, 55)}; "
            "border-radius: 4px; padding: 3px 9px; font-size: 10px; font-weight: 600; }\n"
            f"QPushButton:hover {{ background: {theme.with_alpha(theme.ACCENT, 32)}; }}")

        def _clear_chip(_, ctl=combo):
            if hasattr(ctl, "setCurrentIndex"):
                ctl.setCurrentIndex(0)
            else:
                ctl.clear()

        chip.clicked.connect(_clear_chip)
        lay.addWidget(chip)
    if clear_all:
        clear = QtWidgets.QPushButton("Clear all")
        clear.setCursor(QtCore.Qt.PointingHandCursor)
        clear.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {theme.MUTED}; "
            "border: 0; padding: 3px 6px; font-size: 10px; font-weight: 600; }\n"
            f"QPushButton:hover {{ color: {theme.ACCENT}; }}")
        clear.clicked.connect(on_clear)
        lay.addWidget(clear)
    box.setVisible(bool(active) or clear_all)


# mounts/gliders and the two collection critters live in the Codex
# Collection tab — the Items list doesn't carry them (they have no
# drops/recipes here; the codex card is the info)
CODEX_ONLY_TYPES = frozenset({"Mount", "GearGlider", "Collection"})


def in_codex_collection(typ: str | None) -> bool:
    """True for a type that lives in the Codex Collection tab instead of the
    Items list: mounts, gliders and the collection critters."""
    return (typ or "") in CODEX_ONLY_TYPES


def is_hidden_shop_item(it: dict) -> bool:
    """THE BROWSE-LIST SHOP CONTRACT: True for a shop row the Items lists
    keep OUT. Every browse list reaches the shop rule through this function
    and nowhere else (`family_counts`, both `category_item_ids` branches and
    `_items_match`).

        hidden(item)  ==  is_shop_item(id)
                          and not (is_gear(item) and has_drops(id))

    The rule is deliberately NOT "is a shop item". That reading was safe only
    while the shop set came from the never-shipped `shop.json` (so `_shop_ids()`
    was empty and only ids literally containing `_shop` were caught — the
    premium store pieces). Wiring the set to the drops index's real shop-ONLY
    rows widened `is_shop_item` to "a counter sells it with no other source",
    and under the old rule that swept up ordinary EQUIPMENT: the Guild
    Merchant's starter and town weapons (`Sword_Craft` "Glory", `Shield_Craft`
    "Dominion", 1000/2000 GOLD). Nine of them silently vanished from the
    Weapons tab.

    The invariant that must survive ANY future change to where the shop source
    comes from: **equipment with a real source is never hidden.** So the
    lists keep sourced vendor gear and drop only the NON-equipment shop stock
    (sigils, caches, tokens, recipe rows — the Codex groups those under
    "Shop") and equipment the scan found NO source for (`Back_Shop` "Farseeker
    Cloak", the premium piece `no_source_reason` already explains).

    `tests/test_items_shop_gate.py` is the contract's guard: it fails if any
    other module under `ui/pages/items/` derives the shop gate again, and it
    holds the equipment invariant against a shop source that matches EVERY
    item — so widening the shop set can never silently drop gear once more.
    """
    iid = str(it.get("id") or "")
    if not idata.is_shop_item(iid):
        return False
    return not (idata.is_gear(it) and idata.has_drops(iid))


def is_enchant_item(it: dict) -> bool:
    """True for items owned by the Enchants tab: the enchant scrolls
    (ScrollOf*), the Jeweller gem augments (Cut stones, Cursed Eyes) and
    the demon-gear conversions (DemonGearUpgrade*). Other augment families
    stay on the Items list."""
    iid = str(it.get("id") or "")
    if iid.startswith(("ScrollOf", "DemonGearUpgrade")):
        return True
    return iid in {g["item"] for g in idata.gem_augments()}


def enchant_depth(stat: str) -> int:
    """How many enchant-database items touch a stat (scrolls, gems,
    conversions), for the gear page's ENCHANTS chips."""
    n = sum(1 for r in idata.enchant_scrolls() if r["stat"] == stat)
    n += sum(1 for c in idata.corrupted_scrolls()
             if stat in (c["stat"], c["penalty"]))
    n += sum(1 for g in idata.gem_augments() if stat in g["stats"])
    # one count per trade, not per gift family: the Corrupted and
    # Blighted ids are the same twelve conversions at two magnitudes
    n += len({(c["source"], c["target"])
              for c in idata.enchant_conversions()
              if stat in (c["source"], c["target"])})
    return n


@lru_cache(maxsize=None)
def _listable(item_id: str) -> bool:
    """Cached per-id core of is_listable_item — the build checks every
    item up to three times and the catalog is static. Drops truthiness
    uses has_drops, never the copy-returning shown_drops."""
    it = idata.item(item_id) or {}
    if in_codex_collection(it.get("type")):
        return False
    if is_enchant_item(it):
        return False            # the Enchants tab owns these
    if (it.get("type") or "") == "Currency" \
            and not idata.has_drops(item_id):
        # currency counters that never drop — except the Medal of Glory,
        # the Heroic instances' completion reward (the 2026 patch): it is
        # a real farmable goal, not a wallet counter, and its card carries
        # the acquisition note (heroic clears -> MoG vendor in the hubs)
        if item_id != "BadgeOfGlory":
            return False
    if item_id.startswith("LP_"):
        return False            # Lost Package scan rows — no name or info
    nm = it.get("name") or ""
    if nm == item_id or (nm.startswith("[") and nm.endswith("]")):
        # raw-id placeholder name — keep when the row has drops/recipes, or
        # when it is SHIPPED gear the game does not hand out yet: its tile
        # carries the UNRELEASED mark and its card the reason line, so it has
        # real info even before the sheet gets a name (the Z4 weapons land
        # here for a patch or two). WEAPONS only: the raw-id armor rows are
        # unreachable scan artifacts the list has always dropped, and they
        # would bury the weapon tab. `Test` rows stay out — dev fixtures.
        if ("Test" not in item_id and idata.is_gear(it)
                and idata.category(it.get("type")) == "Weapons"
                and idata.item_unreleased(item_id)):
            return True
        if not (idata.has_drops(item_id) or idata.recipe(item_id)
                or idata.recipe_unlocked_by(item_id)):
            return False
    return True


def is_listable_item(it: dict) -> bool:
    """True when the Items list should carry the catalog row: gear, mats
    and consumables with real info to show. False for codex-only types,
    enchant items, currency counters that never drop, and unreachable scan
    artifacts with raw-id names and no acquisition data."""
    return _listable(it.get("id") or "")



