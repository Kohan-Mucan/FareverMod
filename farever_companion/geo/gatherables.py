"""Static gatherable node positions (Ores, Plants)."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

@dataclass(frozen=True)
class GatherableNode:
    name: str
    x: float
    y: float
    z: float
    world: str = "W1_Siagarta"

# Shared mappings for gatherable names and icons
_DISPLAY_NAME_MAPPING = {
    "r2plant": "Lavendula",
    "r2plant1": "Lavendula",
    "r2plant2": "Lavendula",
    "r2plant3": "Lavendula",
    "r2plantrare": "Lavendula",
    "madrigold": "Madrigold",
    "zealotus": "Zealotus",
    "lavendula": "Lavendula",
    "ancientthyme": "AncientThyme",
    "copperore": "CopperOre",
    "tinore": "TinOre",
    "tungstene": "Tungstene",
    # Z4 (Obral Summit) types, registered under their canonical keys so
    # the picker prints a name instead of the bare lowercase key.
    "everweiss": "Everweiss",
    "arnica": "Arnica",
    "tulipear": "Tulipear",
    "peppermint": "Peppermint",
    "birdock": "Birdock",
    "iron": "IronOre",
    "ironore": "IronOre",
    "chrome": "Chrome",
    "frostite": "Frostite",
}

_ICON_MAPPING = {
    "lavendula": "lavendula",
    "madrigold": "madrigold",
    "ancientthyme": "ancientthyme",
    "copperore": "copperore",
    "tinore": "tinore",
    "tungstene": "tungstene",
    # Technical name mappings
    "r2plant": "lavendula",
    "r2plant1": "lavendula",
    "r2plant2": "lavendula",
    "r2plant3": "lavendula",
    "r2plantrare": "lavendula",
}

_GATHER_TYPE_KEYS = {
    "lavendula": "lavendula",
    "r2plant": "lavendula",
    "r2plant1": "lavendula",
    "r2plant2": "lavendula",
    "r2plant3": "lavendula",
    "r2plantrare": "lavendula",
    "madrigold": "madrigold",
    "zealotus": "zealotus",
    "ancientthyme": "ancientthyme",
    "copperore": "copperore",
    "tinore": "tinore",
    "tungstene": "tungstene",
    # Z4 (Obral Summit). `Iron` is the same ore as `IronOre`, so the two
    # bases share one key (like the `R2Plant*` bases share `lavendula`).
    "everweiss": "everweiss",
    "arnica": "arnica",
    "tulipear": "tulipear",
    "peppermint": "peppermint",
    "birdock": "birdock",
    "iron": "ironore",
    "ironore": "ironore",
    "chrome": "chrome",
    "frostite": "frostite",
}

# The live scene names a plant by its ITEM (`BirdockPetal`), the static node
# table by its NODE (`Birdock_Large`), and it is one plant either way.
_PETAL = "petal"


def get_base_name(label: str) -> str:
    """The label's base name: before any `_` suffix, and without the item
    spelling's `Petal` (`BirdockPetal` -> `Birdock`), so one plant has one base
    name - and one type key, icon and colour - from either source.
    """
    base = label.split('_')[0]
    return base[:-len(_PETAL)] if base.lower().endswith(_PETAL) else base

def get_display_name(label: str) -> str:
    """Get human-readable display name for a gatherable label."""
    base_name = get_base_name(label)
    base_lower = base_name.lower()
    return _DISPLAY_NAME_MAPPING.get(base_lower, base_name)

def get_icon_name(label: str) -> str:
    """Get icon file name for a gatherable label."""
    base_name = get_base_name(label)
    base_lower = base_name.lower()
    return _ICON_MAPPING.get(base_lower, base_lower)

def get_type_key(label: str) -> str | None:
    """Get the canonical gatherable type key for filtering (e.g. "lavendula").

    Used by the overlays together with Settings.show_gatherable_types to decide
    whether a node of this type should be shown.
    """
    base_name = get_base_name(label)
    base_lower = base_name.lower()
    return _GATHER_TYPE_KEYS.get(base_lower)


# Type keys that are ORE rather than plants. It lives beside the key table
# so registering a type is one edit, not three.
_ORE_TYPES = frozenset({
    "copperore", "tinore", "tungstene", "ironore", "chrome", "frostite",
})


def is_ore(label: str | None) -> bool:
    """Is this node ore (an ore-orb) rather than a plant?

    Answered from the type key rather than from how the id happens to be
    spelled. The minimap and the Entity HUD each tested the label for
    'ore'/'tungstene'/'tin'/'copper', which cannot see `Chrome_Rare`,
    `Frostite_Rare` or `Iron_Small` - the Z4 ores drew the flower sprite
    and were tinted as plants. An unknown label keeps that text test, so a
    node the tables do not carry still reads as ore when its name says
    ore.
    """
    key = get_type_key(label)
    if key:
        return key in _ORE_TYPES
    text = (label or "").lower()
    return any(word in text for word in ("ore", "tungstene", "tin", "copper"))


# Which node SIZE a label declares, and whether that size is ticked in
# Settings > Layers > Herbs & Ores. The tier is in the node's own name -
# `CopperOre_Small_Generic`, `TinOre_Large_1`, the older `Iron_Big` - and a
# name with no tier token (`Tungstene_4`, `Chrome_Rare`) is the game's plain
# node, which the picker offers as Medium. `_SIZE_TOKENS` carries every
# spelling the scene scan and the placement table use.
_SIZE_TOKENS = {
    "small": "small",
    "medium": "medium", "mid": "medium",
    "large": "large", "big": "large",
}


def get_size_key(label: str | None) -> str:
    """The size tier a gatherable label declares (small / medium / large)."""
    for token in (label or "").lower().split("_")[1:]:
        key = _SIZE_TOKENS.get(token)
        if key:
            return key
    return "medium"


def size_group(label: str | None) -> str:
    """The picker group whose size row governs this node (flowers / ore)."""
    return "ore" if is_ore(label) else "flowers"


def is_size_enabled(settings, label: str | None) -> bool:
    """Whether this node's size tier is ticked in Settings > Layers.

    Read by the same three surfaces that already consult
    `show_gatherable_types` (the HUD, the minimap and Gather Assist), so a
    size row hides a node everywhere at once. A settings object without the
    dict - the test doubles, and any settings.json saved before the size rows
    existed - means every size is on: a node must never vanish just because
    the key is missing.
    """
    groups = getattr(settings, "show_gatherable_sizes", None)
    if not isinstance(groups, dict):
        return True
    allowed = groups.get(size_group(label))
    if allowed is None:
        return True
    return get_size_key(label) in allowed

# The static index is the OVERWORLD node map — it exists to plot fixed nodes
# out in the world. Nodes inside an instanced dungeon are read live from the
# scene (`model.gatherables`) when that instance is loaded, so they must not
# enter this index. The 2026-09-11 data regen added 18 instance nodes
# (Z1_POI_Dungeon_KoboldsMines, Z2_POI_Dungeon_ManfishAbyss) whose instance-
# local coordinates overlap the overworld minimap. Dungeon prefabs name their
# world `..._POI_Dungeon_...`; overworld nodes carry the world prefab
# (e.g. 'W1_Siagarta').
_INSTANCE_WORLD_MARKERS = ("_POI_", "Dungeon")


@lru_cache(maxsize=4096)
def node_zone(node: GatherableNode) -> str | None:
    """The area id a static node stands in (`geo.zones.resolve_zone`).

    Cached because `resolve_zone` is a nearest-anchor scan, and the gather
    loop asks about every table node of a type at once. A node standing in
    the PLAYER'S area should be in the scene scan; when it is not, it has
    been picked - see `TrackController._next_gatherable`.
    """
    from . import zones as geo_zones
    return geo_zones.resolve_zone(node.x, node.y, node.z)


def is_overworld_node(world: str | None) -> bool:
    """False for a node whose `world` is a dungeon instance, not the overworld."""
    w = world or ""
    return not any(m in w for m in _INSTANCE_WORLD_MARKERS)


@lru_cache(maxsize=1)
def load_nodes() -> list[GatherableNode]:
    """Load all static OVERWORLD nodes from compiled raw data."""
    from ..data import cdb
    nodes = []
    for entry in cdb.lines("gatherable_locs"):
        world = entry.get("world", "W1_Siagarta")
        if not is_overworld_node(world):
            continue
        nodes.append(GatherableNode(
            name=entry["name"],
            x=float(entry["x"]),
            y=float(entry["y"]),
            z=float(entry["z"]),
            world=world
        ))
    return nodes
