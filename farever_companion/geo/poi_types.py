"""POI type classifier: what kind of thing a done-list id is.

The done lists are flat id lists (`poi_done` mixes chests, world orbs,
beacons, dungeons, rifts...). The database stores each row's type in the
`poi_type` column (see config/profdb) so a profile can filter and count
by type, but the plain list reads keep returning ids only - every older
reader (minimap, codex, backup merge) stays untouched.

Classification is flyweight and lazy: `classify_poi_id` reads the game's
static indexes (geo.chests / geo.pois / geo.orbs) on first use and caches
the verdict per id. It runs at WRITE time in the profile flush (config/
profiles.py) - never on a per-tick read - and falls back to cheap id
-shape rules when an index is unavailable, so a row always gets a type
even without game data loaded.

Type words (stored in the database, shown in the Data tab):
  chest            a chest marker (load_chests)
  chest_companion  a loot-carrying reward chest the marker list dedupes
                   away (`..._ChestOrb_20_Chest_1`, bare `FightStone`)
  orb              a world secret orb (`RedOrb_World_*`)
  obelisk          an obelisk (kept distinct from respawn: codex rows
                   name them apart, so the filter can too)
  respawn          a respawn point
  dungeon / rift / soulstone / npc / vendor / petshop / mountshop
                   a poi_locs row of that sub_kind
  poi              a poi_locs row with no (or an unknown) sub_kind
  unknown          no index knows this id (kept in the list regardless)

`beacon` is a filter alias for obelisk+respawn, never a stored word.
"""

from __future__ import annotations

import re
from functools import lru_cache

UNKNOWN_TYPE = "unknown"
UNKNOWN_ZONE = "Other"

_ZONE_TAG_RE = re.compile(r"(?i)z(\d+)(?:_|$)")
_UNIT_ZONE_RE = re.compile(r"(?i)(?:^|[_-])z(\d+)(?:w(?:_|$)|_|$)")

@lru_cache(maxsize=None)
def _index() -> dict[str, str]:
    """{id: type} from the static game indexes, built once per process.

    Lazy imports, one section at a time: a missing/broken index leaves
    its ids to the shape rules below instead of failing the classifier.
    """
    out: dict[str, str] = {}
    try:
        from . import chests as _chests
        for c in _chests.load_chests():
            out.setdefault(c.chest_id, "chest")
        for cid in _chests._index():
            out.setdefault(cid, "chest_companion")
    except Exception:
        pass
    try:
        from . import pois as _pois
        for p in _pois.load_pois():
            out.setdefault(p.id, p.sub_kind or "poi")
    except Exception:
        pass
    try:
        from . import orbs as _orbs
        for o in _orbs.load_orbs():
            out.setdefault(o.orb_id, "orb")
    except Exception:
        pass
    return out


def _shape_type(item_id: str) -> str:
    """Type from the id's own shape, when no index knows it."""
    if item_id.startswith("RedOrb_World"):
        return "orb"
    if "FightStone" in item_id or "_Chest_" in item_id:
        return "chest_companion"
    if "Chest" in item_id:
        return "chest"
    if "Orb" in item_id:
        return "orb"
    if "Rift" in item_id:
        return "rift"
    if "Soulstone" in item_id:
        return "soulstone"
    if "Obelisk" in item_id:
        return "obelisk"
    if "Respawn" in item_id:
        return "respawn"
    if "Dungeon" in item_id:
        return "dungeon"
    return UNKNOWN_TYPE


@lru_cache(maxsize=None)
def _classify(s: str) -> str:
    t = _index().get(s)
    if t:
        return t
    return _shape_type(s)


def classify_poi_id(item_id) -> str:
    """The type word for one done-list id (`unknown` when nothing knows it)."""
    s = str(item_id or "")
    return _classify(s) if s else UNKNOWN_TYPE


def classify_poi_ids(ids) -> dict[str, str]:
    """{id: type} for a done list (deduped, blanks dropped)."""
    return {i: classify_poi_id(i) for i in _clean(ids)}


def _id_zone_tag(item_id: str) -> str:
    """Zone tag from the id's own shape ('Z1_...' / '..._Z4W_...')."""
    try:
        from ..data.dungeons import zone_tag_from_zone_id
        t = zone_tag_from_zone_id(item_id)
    except Exception:
        t = None
    if t:
        return t
    m = _UNIT_ZONE_RE.search(item_id or "")
    return f"Z{m.group(1)}" if m else UNKNOWN_ZONE


def _norm_zone(tag) -> str:
    s = str(tag or "").strip()
    if not s or s == "Z0":
        return UNKNOWN_ZONE
    m = _ZONE_TAG_RE.match(s)
    return f"Z{m.group(1)}" if m else s


@lru_cache(maxsize=1)
def _zone_places() -> dict[str, tuple[str | None, tuple | None]]:
    """{id: (zone_tag_or_None, (x, y, z)|None)} from the static indexes.

    A known tag (orb region, POI zone) wins outright; a position-only
    place (a chest) is resolved to its nearest zone anchor on demand
    in `poi_zone_of`, so listing a profile never scans the world."""
    out: dict[str, tuple[str | None, tuple | None]] = {}

    def _put(cid, tag, xyz):
        if cid and cid not in out:
            out[cid] = (_norm_zone(tag) if tag else None, xyz)

    try:
        from . import orbs as _orbs
        for o in _orbs.load_orbs():
            tag = o.region if re.fullmatch(r"(?i)z\d+", o.region or "") else o.zone
            _put(o.orb_id, tag, (o.x, o.y, o.z))
    except Exception:
        pass
    try:
        from . import pois as _pois
        for p in _pois.load_pois():
            _put(p.id, p.zone, (p.x, p.y, p.z))
    except Exception:
        pass
    try:
        from . import chests as _chests
        for c in _chests.load_chests():
            _put(c.chest_id, None, (c.x, c.y, c.z))
        # Reward companions the marker list dedupes away still carry a
        # world position in the raw sheet; boss loot chests sit on
        # their POI's spot (the poi_locs `chest_ids` list).
        for m in _chests._chest_markers():
            wp = m.get("world_pos") or {}
            if wp.get("x") is not None and wp.get("y") is not None:
                _put(m.get("chest_id") or m.get("id"),
                     m.get("zone"),
                     (float(wp["x"]), float(wp["y"]), float(m.get("z", 0.0))))
        for m in _chests._poi_markers():
            wp = m.get("world_pos") or {}
            if wp.get("x") is None or wp.get("y") is None:
                continue
            xyz = (float(wp["x"]), float(wp["y"]), float(m.get("z", 0.0)))
            for cid in (m.get("chest_ids") or []) + [m.get("id")]:
                _put(cid, m.get("zone"), xyz)
    except Exception:
        pass
    return out


@lru_cache(maxsize=1)
def _zone_anchor_tags():
    """The static zone anchors with their zone tags (see geo/zones), or
    None when anchors cannot load. `poi_zone_of` resolves a position-only
    place against these anchors directly, so listing a profile never
    scans the whole world per chest."""
    try:
        from .zones import load_anchors
        from ..data.dungeons import zone_tag_from_zone_id
        anchors = load_anchors()
        if not anchors:
            return None
        out = []
        for ax, ay, az, azone in anchors:
            tag = zone_tag_from_zone_id(azone or "")
            if tag:
                out.append((ax, ay, az, _norm_zone(tag)))
        return tuple(out) or None
    except Exception:
        return None


@lru_cache(maxsize=None)
def poi_zone_of(item_id) -> str:
    """The zone tag ('Z1'..'Z4') a done-list id stands in, or 'Other'.

    Index hit first (orb region, POI zone, chest position resolved
    against the nearest zone anchor), then the id's own shape
    (`Z1_...`, `..._Z4W_...`). Answers are cached per id: the Data
    tab asks for every saved row on each filter change, and the
    position lookup is a full anchor scan, so repeat asks must be
    cheap. Never raises."""
    s = str(item_id or "")
    if not s:
        return UNKNOWN_ZONE
    try:
        place = _zone_places().get(s)
    except Exception:
        place = None
    if place:
        tag, xyz = place
        if tag:
            return tag
        if xyz:
            anchors = _zone_anchor_tags()
            if anchors:
                x, y, z = xyz
                best_tag = None
                best_sq = float("inf")
                for ax, ay, az, atag in anchors:
                    d = (ax - x) ** 2 + (ay - y) ** 2 + (az - z) ** 2
                    if d < best_sq:
                        best_sq = d
                        best_tag = atag
                if best_tag:
                    return best_tag
    return _id_zone_tag(s)


def _clean(ids) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for x in ids or []:
        if x is None:
            continue
        s = str(x)
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out
