"""Pure painting / hit-test helpers for the minimap canvas.

Kept out of `minimap.py` so that overlay stays under the UI line budget.
Every function takes the canvas (`cv`) explicitly and reads its state
(`_pois`, `_pan_*`, `_scale()`, `_phi()`, ...); nothing here knows about the
overlay window itself.
"""
from __future__ import annotations

import math

from PySide6 import QtCore, QtGui

from .. import theme
from ... import constants as C
from ...data import icons, names, units as udata
from ...geo import gatherables as geo_gatherables, orbs as geo_orbs, pois as geo_pois, zones as geo_zones

# Set to True to use player SVGs instead of dots for group members.
USE_HERO_SVGS = False

# POI kinds that can land twice on the same world spot — a static database
# entry plus its live scene element (orbs, checkpoints vs static respawns,
# gatherables in both lists). Kinds map to a family so cross-kind doubles
# (checkpoint over obelisk/respawn) are caught too; kinds NOT listed here
# (enemy / spark_enemy / hero_* / companion / pos) keep stacking because
# several live units can legitimately share one position.
DEDUP_FAMILIES = {
    "chest": "chest", "recipe": "chest",
    "orb": "orb", "chest_orb": "orb",
    "obelisk": "respawn", "respawn": "respawn", "checkpoint": "respawn",
    "dungeon": "dungeon", "rift": "dungeon",
    "flower": "gather", "ore": "gather",
    "petshop": "vendor", "mountshop": "vendor", "vendor": "vendor",
    "soulstone": "soulstone", "activity": "activity",
}

# --- map-image pixel transform ---------------------------------------------
_MAP_PM = None
_MAP_TRIED = False


def map_pixmap():
    """Detect which map asset to use. Prefer 'map.webp', then 'map.png'."""
    global _MAP_PM, _MAP_TRIED
    if not _MAP_TRIED:
        _MAP_TRIED = True
        try:
            from ... import paths
            QtGui.QImageReader.setAllocationLimit(1024)
            p_dir = paths.assets_dir() / "map"
            candidates = list(p_dir.glob("map.webp")) + list(p_dir.glob("map.png"))
            if candidates:
                candidates.sort(key=lambda x: x.stat().st_size, reverse=True)
                pm = QtGui.QPixmap(str(candidates[0]))
                if not pm.isNull():
                    _MAP_PM = pm
        except Exception:
            _MAP_PM = None
    return _MAP_PM


def draw_map(cv, p, cx, cy, scale, phi):
    pm = map_pixmap()
    if pm is None:
        return
    s, A = scale, C.MAP_SCALE
    cosf, sinf = math.cos(phi), math.sin(phi)
    u0, w0 = -C.X_OFFSET - cv._px, C.Y_OFFSET + cv._py
    t = QtGui.QTransform(s * cosf / A, -s * sinf / A, s * sinf / A, s * cosf / A,
                         cx + s * cosf * u0 - s * sinf * w0,
                         cy - s * sinf * u0 - s * cosf * w0)
    p.save()
    p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
    p.setTransform(t, True)
    p.drawPixmap(0, 0, pm)
    if C.MAP_BOUNDS:
        try:
            from ... import paths
            fog_p = (paths.assets_dir() / "map" / "fog.webp") if (paths.assets_dir() / "map" / "fog.webp").exists() else ((paths.assets_dir() / "map" / "fog.png") if (paths.assets_dir() / "map" / "fog.png").exists() else None)
            if fog_p:
                fog_pm = QtGui.QPixmap(str(fog_p))
                if not fog_pm.isNull():
                    x1, y1, x2, y2 = C.MAP_BOUNDS
                    px1, py1, px2, py2 = (x1 + C.X_OFFSET) * A, (y1 + C.Y_OFFSET) * A, (x2 + C.X_OFFSET) * A, (y2 + C.Y_OFFSET) * A
                    path = QtGui.QPainterPath()
                    path.addRect(QtCore.QRectF(0, 0, pm.width(), pm.height()))
                    path.addRect(QtCore.QRectF(px1, py1, px2 - px1, py2 - py1))
                    path.setFillRule(QtCore.Qt.OddEvenFill)
                    p.setBrush(QtGui.QBrush(fog_pm))
                    p.setPen(QtCore.Qt.NoPen)
                    p.drawPath(path)
        except Exception:
            pass
    p.restore()


_MARKER = {
    "chest": "chest", "flower": "flower", "ore": "ore", "obelisk": "obelisk",
    "checkpoint": "goldorb", "orb": "orb", "activity": "activity",
    "dungeon": "dungeon", "respawn": "respawnpoint", "recipe": "recipe",
    "chest_orb": "goldorb", "rift": "rift", "spark_enemy": "swords",
    "petshop": "npc", "mountshop": "npc", "vendor": "npc",
    "soulstone": "soulstone",
    # A plain tracked position (an NPC or a codex-card mob) has no POI sprite of
    # its own; the `npc` atlas marker is the neutral waypoint art. (It used to
    # fall through to a 'map-pin' glyph, which neither this atlas nor the UI
    # icons carry, so the waypoint drew a bare dot / blank tile.)
    "pos": "npc",
    # The local player's last death has no entry here: it is NOT the atlas's
    # flat red skull cell. `poi_pixmap` hands it the Entity HUD row's own
    # marker (`icons.last_death_marker`), so both surfaces show one piece of
    # art.
}

# A marker far above or below the player is on another floor, and at full
# strength it read as if it stood on the player's own level. Full strength
# up to `FADE_START_M`, then a straight drop to `FADE_MIN` at `FADE_END_M`.
FADE_START_M = 100.0
FADE_END_M = 300.0
FADE_MIN = 0.2


def poi_fade(pz, zp) -> float:
    """Opacity for a marker at height `zp`, seen from the player at `pz`.

    1.0 within `FADE_START_M` of the player's level, then a straight drop,
    and never below `FADE_MIN`. An unread height does not fade.
    """
    if pz is None or zp is None:
        return 1.0
    dz = abs(float(zp) - float(pz))
    if dz <= FADE_START_M:
        return 1.0
    if dz >= FADE_END_M:
        return FADE_MIN
    drop = (dz - FADE_START_M) / (FADE_END_M - FADE_START_M)
    return 1.0 - drop * (1.0 - FADE_MIN)


# Done-state (collected) sprite names for markers that have a distinct
# collected look. Single source of truth so the Entity HUD, the minimap
# (Dungeon HUD) and the dev icon preview all stay in sync when a name changes.
DONE_MARKER = {"chest": "chestopen", "orb": "orbdone"}


def done_marker(name: str) -> str:
    """Return the collected/done sprite name for `name` (or `name` unchanged)."""
    return DONE_MARKER.get(name, name)


def tracked_pos_poi(tid: str) -> tuple[float, float, float, str, str]:
    """Split a tracked position key ('x,y,z|label[|unit_id]') into the minimap
    POI fields (x, y, z, label, poi_id).

    A codex card's Track key carries the unit id last; keeping it (rather than
    a placeholder) is what lets `poi_pixmap` draw the mob's own sprite. An NPC
    key carries its poi id there instead and keeps the neutral marker.
    """
    coords, _, rest = tid.partition("|")
    lbl, _, unit_id = rest.partition("|")
    x, y, z = (float(v) for v in coords.split(","))
    return x, y, z, lbl, unit_id or "tracked_pos"


def poi_pixmap(cv, kind, label, size, done=False, tracked=False, poi_id=None):
    if USE_HERO_SVGS and kind.startswith("hero_"):
        return icons.ui_icon("player", theme.HERO.get(kind.split("_", 1)[1], theme.TEXT), size)

    if kind == "death":
        # The corpse skull is the Entity HUD's LAST DEATH row marker itself:
        # the game's white skull with red eyes on its black keyline
        # (`icons.last_death_marker`), so the map's skull and the row's icon
        # cannot drift apart. It used to be the atlas's flat RED skull cell
        # ("skull") with a red ring around it.
        return icons.last_death_marker(size)

    if kind == "pos" and poi_id and icons.has_icon("Units", poi_id):
        # A codex-card mob waypoint: its own sprite in an enemy-style
        # outline, like the `enemy` markers (the map shows WHICH mob it is).
        col = (theme.GOLD if udata.is_boss(poi_id)
               else theme.SILVER if udata.is_elite(poi_id)
               else theme.DANGER)
        return icons.outlined("Units", poi_id, size, col, border=1)

    if kind in ("enemy", "companion", "spark_enemy") and label:
        sheet = "collection" if kind == "companion" else "Units"
        if not icons.has_icon(sheet, label):
            other_sheet = "Units" if sheet == "collection" else "collection"
            if icons.has_icon(other_sheet, label):
                sheet = other_sheet
        if icons.has_icon(sheet, label):
            is_special = False
            if kind == "companion":
                # the one shared Spark predicate (this dot had its own spelling
                # test, so it disagreed with the HUD row for the same unit)
                is_spark = udata.is_spark_variant(label)
                col = theme.GOLD if is_spark else theme.GOOD
                is_special = is_spark
            elif kind == "spark_enemy":
                col, is_special = "#a855f7", True
            else:  # regular enemy
                col = theme.DANGER
                if udata.is_boss(label):
                    col, is_special = theme.GOLD, True
                elif udata.is_elite(label):
                    col, is_special = theme.SILVER, True

            if (kind == "enemy" or kind == "spark_enemy") and not tracked and not is_special:
                return icons.pixmap(sheet, label, size)
            # Clean 1px outline for tracked/special mobs
            return icons.outlined(sheet, label, size, col, border=1)

    # Determine accent for outlines on other items
    accent = None
    is_gather = kind in ("flower", "ore")

    if tracked and not is_gather:
        # Gatherables keep their own baked-in art when tracked — the track
        # state is shown as a halo circle in minimap.py instead.
        if kind in ("chest",):
            accent = theme.CHEST
        else:
            accent = cv.s.hud_accent or theme.ACCENT

    if kind in ("flower", "ore") and label:
        m_name = geo_gatherables.get_icon_name(label)
        if not icons.has_icon("minimap", m_name):
            m_name = "ore" if kind == "ore" else "flower"

        # Use marker style for gatherables (glow/accent) instead of thick solid outline
        pm = icons.marker(m_name, size, accent=accent if (not done or tracked) else None)
        if pm:
            return pm

    name = _MARKER.get(kind)
    if name:
        m_name = done_marker(name) if (done and name in DONE_MARKER) else name
        # Apply thin gold border to all uncollected chests as requested; the
        # shop vendors (pet/mount) render the `npc` person marker with their
        # ring taken from the KIND table. The `shop` ($) marker is kept for
        # cash-shop badges and filters. Soulstone summon points always carry
        # their magenta outline so they read as click-to-summon markers even
        # when untracked.
        if kind == "soulstone":
            eff_accent = theme.KIND_COLOR.get("soulstone", theme.ACCENT)
        elif kind == "rift":
            eff_accent = theme.KIND_COLOR.get("rift", "#a855f7")
        elif not done and kind == "chest":
            eff_accent = theme.GOLD
        elif not done and kind in ("petshop", "mountshop", "vendor"):
            # The three shop families are three colours here, from the one table
            # the Codex NPC directory also reads (`codex.npc_list._role_accent`),
            # so a vendor kiosk, a pet-shop kiosk and a mount-tamer kiosk are told
            # apart on the map and in the directory the same way. This used to
            # hard-code GOLD for all three, which read as one shop kind wearing
            # three labels.
            eff_accent = theme.KIND_COLOR.get(kind, theme.GOLD)
        else:
            eff_accent = accent
        pm = icons.marker(m_name, size, accent=eff_accent)
        if pm:
            return pm

    glyph = {"chest": "box", "obelisk": "radio", "checkpoint": "radio", "flower": "flower", "ore": "ore", "enemy": "swords", "orb": "broadcast", "activity": "box", "dungeon": "dungeon", "rift": "rift", "companion": "heart", "recipe": "box", "chest_orb": "broadcast", "soulstone": "gem"}.get(kind)
    return icons.ui_icon(glyph, theme.KIND_COLOR.get(kind, theme.TEXT), size) if glyph else None


def add_soulstone_pois(cv, pois, p_area):
    """Append soulstone summon-point markers (the `minimap_soulstones` layer).

    Soulstone_Demon_1..8 are clickable world nodes that consume a Soulstone
    item and spawn one of the 8 demon bosses; static, no distance limit so
    the map can pan to them like dungeons/obelists."""
    if not getattr(cv.s, "minimap_soulstones", True):
        return
    for p in geo_pois.load_pois():
        if p.sub_kind != "soulstone":
            continue
        if p_area and geo_zones.get_area_id(p.zone) != p_area:
            continue
        cv._add_poi(pois, p.x, p.y, p.z, "soulstone", p.name or p.id, p.id, max_dist=0)


# The bare player arrow's share of the caller's 1.5x footprint: 1.3/1.5,
# i.e. the 1.3x-the-POI-icon size the map drew it at before the marker had
# styles. The disc styles spend the full footprint on their ring.
BARE_ARROW_SCALE = 1.3 / 1.5


def _dark_silhouette(pm: QtGui.QPixmap) -> QtGui.QPixmap:
    """`pm`'s own alpha shape painted flat dark, for an outline behind it.

    The bare arrow has no disc to separate it from a pack of mob markers, so
    the sprite is drawn once as a dark silhouette (a pixel larger in every
    direction) and then in its own colours on top: an outline the art does
    not carry.

    Built per call and NOT cached: `pixmap_cropped` returns a fresh pixmap
    each repaint (so a cacheKey cache would grow at frame rate), and a
    module-level pixmap outliving the QGuiApplication crashes on teardown.
    It is one 30-ish pixel tile, once per map repaint.
    """
    sil = QtGui.QPixmap(pm.size())
    sil.fill(QtCore.Qt.transparent)
    sp = QtGui.QPainter(sil)
    sp.drawPixmap(0, 0, pm)
    sp.setCompositionMode(QtGui.QPainter.CompositionMode_SourceIn)
    sp.fillRect(sil.rect(), QtGui.QColor("#0b0e14"))
    sp.end()
    return sil


def draw_player_marker(cv, p, cx: float, cy: float, fwd: float, size: int) -> bool:
    """Draw the local player's marker.

    Two shapes, each in two styles:

    * "Pointer" / "Arrow" — the shape alone: no disc, no circle.
    * "Pointer Ring" / "Arrow Ring" — the same shape on the dark disc with
      the accent ring.

    "Pointer" is a painted chevron with a dark keyline, "Arrow" the custom
    sprite from the minimap atlas. A plain arrow wears a dark silhouette
    behind it (the sprite has no outline of its own). Anything unrecognised
    (the removed "Dot", an older build's value, the retired "... Highlight"
    names) draws the bare shape it names — the pointer for a name that says
    neither.

    `fwd` is the screen-space heading. False only when the "Arrow" sprite
    cannot be loaded (the caller's plain dot fallback then draws).
    """
    style = str(getattr(cv.s, "minimap_player_marker", "Arrow") or "Arrow")
    style = style.casefold().replace("_", " ")
    arrow_style = style.startswith("arrow") or style in ("sprite", "game")
    # A ring is the ONLY thing that draws a circle; every other name is the
    # shape alone (the pale-disc "Highlight" styles are gone).
    bare = "ring" not in style
    accent = QtGui.QColor(cv.s.hud_accent or theme.ACCENT)
    # ONE radius for both shapes: the sprite and the chevron then paint the
    # same footprint, so switching style never changes how much map the
    # player's own marker covers
    r = size / 2 + 1
    p.save()
    p.translate(cx, cy)
    p.rotate(90.0 - math.degrees(fwd))
    if not bare:
        disc = QtGui.QColor(theme.BG)
        disc.setAlpha(170)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(disc)
        p.drawEllipse(QtCore.QPointF(0.0, 0.0), r, r)
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(accent, 2))
        p.drawEllipse(QtCore.QPointF(0.0, 0.0), r, r)
    if arrow_style:
        # The atlas sprite keeps wide transparent margins, so it is trimmed
        # first: inside the disc it drew as a speck, not the player.
        #
        # `size` is the caller's 1.5x-POI footprint (that is the disc's
        # diameter). The BARE arrow keeps the size the map always drew it at,
        # 1.3x the POI icon = 1.3/1.5 of `size`: with no disc around it, 1.5x
        # plus the silhouette behind it read as oversized (the custom arrow
        # looked bigger than it ever had).
        arrow = icons.pixmap_cropped("minimap", "arrow",
                                     int(size * (BARE_ARROW_SCALE if bare else 0.95)))
        if arrow is None or arrow.isNull():
            p.restore()
            return False
        x = int(-arrow.width() / 2)
        y = int(-arrow.height() / 2)
        if bare:
            # an 8-direction dark outline, so a bare sprite still reads on
            # a map full of red mob markers
            sil = _dark_silhouette(arrow)
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1),
                           (-1, -1), (1, 1), (-1, 1), (1, -1)):
                p.drawPixmap(x + dx, y + dy, sil)
        p.drawPixmap(x, y, arrow)
        p.restore()
        return True
    # A bare chevron has no ring to tell it apart, so it is drawn a size up
    # (still inside the same footprint as the disc versions).
    k = 1.18 if bare else 1.0
    half = size * 0.34 * k
    tip = size * 0.46 * k
    base = size * 0.30 * k
    notch = size * 0.08 * k
    path = QtGui.QPainterPath()
    path.moveTo(0.0, -tip)
    path.lineTo(half, base)
    path.lineTo(0.0, notch)
    path.lineTo(-half, base)
    path.closeSubpath()
    p.setPen(QtGui.QPen(QtGui.QColor("#0b0e14"), 2.5 if bare else 2))
    p.setBrush(accent)
    p.drawPath(path)
    p.restore()
    return True


# The dashed line's width: it has to survive a bright zone map, where the
# old thin (1.4-1.5px) accent dash vanished. It grows with the marker size,
# from a 3px floor.
TRACK_LINE_WIDTH = 3.0
TRACK_LINE_DIVISOR = 8.0
TRACK_DASH = [2.6, 1.8]


def draw_track_line(cv, p, px: float, py: float, sx: float, sy: float,
                    size: int) -> bool:
    """Draw the compass from the player to the tracked target.

    The row cue can only say « / » (ahead/behind of where you face), and a flat
    glyph cannot honestly point down-left, so the direction lives here instead:
    a thick dashed line with an arrowhead at the target.

    The dashes are laid over a dark halo, so the line reads over a bright zone
    map as well as the dark one it was tuned on.

    A second line runs back: the same pair of points, drawn from the target
    to the player with its arrowhead at the player end. On the map it reads
    as the bearing back to yourself, and both heads stay visible - the two
    lines share the same dashes, so the forward head is drawn last, on top.

    Only the tracked marker gets this; every other marker keeps its own art.
    False when the target sits on top of the player (nothing to draw).
    """
    dx, dy = sx - px, sy - py
    if math.hypot(dx, dy) < max(14.0, size * 1.4):
        return False
    accent = QtGui.QColor(cv.s.hud_accent or theme.ACCENT)
    ang = math.atan2(dy, dx)
    ux, uy = math.cos(ang), math.sin(ang)
    hw = 6.0                            # full cue size, never shrunk
    gap = size / 2 + 4                   # stop short of the target's own sprite
    tip = QtCore.QPointF(sx - ux * gap, sy - uy * gap)
    start = QtCore.QPointF(px + ux * (size / 2 + 3), py + uy * (size / 2 + 3))
    p.save()
    p.setBrush(QtCore.Qt.NoBrush)
    width = max(TRACK_LINE_WIDTH, size / TRACK_LINE_DIVISOR)
    # the halo first: a dark edge under the accent dashes, so the line keeps
    # its contrast when the zone map under it is bright
    halo = QtGui.QPen(QtGui.QColor(0, 0, 0, 160), width + 2.2)
    halo.setCapStyle(QtCore.Qt.RoundCap)
    halo.setDashPattern(TRACK_DASH)
    p.setPen(halo)
    p.drawLine(start, tip)
    p.drawLine(tip, start)
    pen = QtGui.QPen(accent, width)
    pen.setCapStyle(QtCore.Qt.RoundCap)
    pen.setDashPattern(TRACK_DASH)
    p.setPen(pen)
    p.drawLine(start, tip)
    p.drawLine(tip, start)
    # arrowheads at BOTH ends: at the target (forward) and back at the
    # player (reverse). The forward head lands last, on top.
    for hx, hy, hx_u, hy_u in ((tip.x(), tip.y(), ux, uy),
                               (start.x(), start.y(), -ux, -uy)):
        backx, backy = hx - hx_u * hw * 2.0, hy - hy_u * hw * 2.0
        head = QtGui.QPainterPath()
        head.moveTo(hx, hy)
        head.lineTo(backx - hy_u * hw, backy + hx_u * hw)
        head.lineTo(backx + hy_u * hw, backy - hx_u * hw)
        head.closeSubpath()
        p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 160), 1.4))
        p.setBrush(accent)
        p.drawPath(head)
    p.restore()
    return True


def needs_discovered_ring(kind: str, done: bool) -> bool:
    """True for a beacon the player has NOT discovered yet.

    A respawn point and an obelisk (fast-travel teleport) only become usable
    after the player activates them once, and the map has to show that: the
    marker art is the same either way, so an undiscovered one wears a thick
    red ring and a discovered one (marked done from the map) keeps the plain
    marker.
    """
    return kind in ("respawn", "obelisk") and not done


def draw_undiscovered_ring(p, sx: float, sy: float, radius: float,
                           width: int = 2) -> None:
    """Draw the thick red ring an undiscovered beacon wears."""
    p.setPen(QtGui.QPen(QtGui.QColor(theme.DANGER), width))
    p.setBrush(QtCore.Qt.NoBrush)
    p.drawEllipse(QtCore.QPointF(sx, sy), radius, radius)


def soulstone_zone_text(p) -> str | None:
    """Subzone label for a soulstone POI (e.g. 'Isle of Flowers'), or None.
    More useful than the cost — every summon point costs exactly 1 of its
    own-named soulstone, so the zone is the info you actually navigate by."""
    if not p or not p.zone:
        return None
    return names.zone_name(p.zone) or p.zone


def draw_compass(cv, p, cx, cy, rad, phi):
    base_fsize, bsize = max(7, int(rad / 12) - 3), max(7, int(rad / 12) - 3) * 3
    r, f = rad - (base_fsize / 2 + 1), p.font()
    f.setBold(True)
    for lbl, w_ang, d_ang, col in [("N", -math.pi / 2, math.pi / 2, theme.TEXT), ("E", 0.0, 0.0, theme.TEXT), ("S", math.pi / 2, -math.pi / 2, theme.TEXT), ("W", math.pi, math.pi, theme.TEXT)]:
        facing = cv._heading is not None and abs((cv._heading - w_ang + math.pi) % (math.pi * 2) - math.pi) < math.radians(50)
        f.setPointSize(base_fsize + 2 if facing else base_fsize)
        p.setFont(f)
        lx, ly = cx + math.cos(d_ang + phi) * r, cy - math.sin(d_ang + phi) * r
        p.setPen(QtGui.QColor(0, 0, 0, 160))
        p.drawText(QtCore.QRectF(lx - bsize / 2 + 1, ly - bsize / 2 + 1, bsize, bsize), QtCore.Qt.AlignCenter, lbl)
        p.setPen(QtGui.QColor(cv.s.hud_accent) if facing else QtGui.QColor(col))
        p.drawText(QtCore.QRectF(lx - bsize / 2, ly - bsize / 2, bsize, bsize), QtCore.Qt.AlignCenter, lbl)


def track_pos(cv):
    if cv.s.track_kind != "pos":
        return None
    try:
        coords = cv.s.track_id.split("|", 1)[0].split(",")
        return (float(coords[0]), float(coords[1]))
    except (ValueError, IndexError):
        return None


def is_waypoint(cv, kind, label, poi_id, wx, wy, track_pos) -> bool:
    # A checkpoint is pinned as a plain position when it is clicked, so it
    # takes the position branch below and gains the ring and the map's
    # compass line like any other waypoint. A bare respawn point stays
    # unhighlighted.
    if kind == "respawn":
        return False
    tk, tid = cv.s.track_kind, cv.s.track_id
    if not tk or not tid:
        return False

    # 1. Unit/Hero tracking (ID-based)
    if tk in ("unit", "hero"):
        # Check if kind matches
        kind_match = (tk == "unit" and (kind in ("enemy", "companion", "spark_enemy"))) or \
                     (tk == "hero" and (kind == "hero" or kind.startswith("hero_")))
        if not kind_match or label != tid:
            return False

        # Only the instance the needle locked is the waypoint; look-alikes of
        # the same unit id stay plain markers (the line followed the farthest
        # one, often the edge-clamped pin).
        tr = getattr(cv, "_tracker", None)
        locked = None
        fn = getattr(tr, "tracked_instance_addr", None) if tr is not None else None
        if fn is not None:
            try:
                locked = fn(tk, tid)
            except Exception:
                locked = None
        if locked is not None:
            want = ((f"e{locked}", f"comp{locked}") if tk == "unit"
                    else (f"hero{locked}",))
            return poi_id in want

        # No live tracker / instance: fall back to the type's pins.
        return True

    # 2. Orb tracking (ID-based or position proximity)
    if tk == "orb":
        if kind == "orb":
            if poi_id == tid:
                return True
            o = geo_orbs.by_id().get(tid)
            if o and abs(wx - o.x) < 2.0 and abs(wy - o.y) < 2.0:
                return True

    # 3. Position-based tracking (everything else: Chests, Recipes, Gatherables, Static POIs)
    # These usually have coordinates in the track_id, e.g., "123.4,567.8,90.1|Chest Name"
    # NOTE: type-level gather tracking (display name only, no coords) deliberately
    # does NOT become a waypoint — otherwise every node of that type on the map
    # would clamp itself to the minimap edge.
    if tk in ("chest", "recipe", "chest_orb", "gather", "dungeon", "rift", "obelisk", "pos", "soulstone", "checkpoint"):
        if "|" in str(tid):
            try:
                coords_part = str(tid).split("|", 1)[0]
                coords = coords_part.split(",")
                if len(coords) >= 2:
                    tx, ty = float(coords[0]), float(coords[1])
                    # Tolerance for coordinate parsing/rounding
                    if abs(wx - tx) < 1.5 and abs(wy - ty) < 1.5:
                        if tk in ("chest", "recipe", "chest_orb") and kind in ("chest", "chest_orb", "recipe"):
                            return True
                        elif tk == "gather" and kind in ("flower", "ore"):
                            return True
                        elif tk == kind or tk == "pos":
                            return True
            except (ValueError, IndexError):
                pass

    # 4. Fallback for generic waypoints
    if tk == "pos" and track_pos:
        return abs(wx - track_pos[0]) < 1.0 and abs(wy - track_pos[1]) < 1.0

    return False


def gather_type_tracked(cv, kind: str, label: str,
                        wx: float | None = None, wy: float | None = None) -> bool:
    """True when this marker is the ONE node of a tracked gatherable type.

    A gatherable row click tracks a display name (and Gather Assist walks
    every ticked type); the tracker resolves one live node for it each tick.
    Only that node gets the green track halo, matching the compass needle -
    never every node of the type. Unlike real waypoints it never clamps to
    the minimap edge."""
    tk, tid = cv.s.track_kind, cv.s.track_id
    if tk != "gather" or not tid or "|" in str(tid):
        return False
    if kind not in ("flower", "ore"):
        return False
    from ..tracker import GATHER_NEXT
    gather_loop = (str(tid) == GATHER_NEXT)
    if not gather_loop and geo_gatherables.get_display_name(label) != tid:
        return False
    tr = getattr(cv, "_tracker", None)
    fn = getattr(tr, "tracked_gather_node", None) if tr is not None else None
    if fn is not None:
        try:
            node = fn(None if gather_loop else tid)
        except Exception:
            node = None
        if node is None or wx is None or wy is None:
            return False
        return math.hypot(wx - node[0], wy - node[1]) < 1.0
    # No tracker (bare test canvas): keep the type-level mark for a pin.
    return not gather_loop


_CLICK_PRIORITY = {
    # The corpse shares the chests' band, so the NEAREST of them wins the hit
    # (the left click never sees it; see `poi_at`).
    "death": 0, "orb": 0, "chest": 0, "recipe": 0,
    # The goldorb teleporter shares its spot with a plain orb marker, and
    # the click belongs to the goldorb: it ranks above every marker.
    "checkpoint": -1,
    "dungeon": 1, "rift": 1, "obelisk": 1, "soulstone": 1,
    "chest_orb": 2, "activity": 2,
    "flower": 3, "ore": 3,
    "enemy": 4, "spark_enemy": 4, "companion": 4,
    "hero": 5, "pos": 6,
}


def poi_at(cv, pos, include_death: bool = False):
    """The pin under `pos`, or None.

    The corpse skull is skipped unless `include_death`: it is not a waypoint,
    and a left click must never start tracking it. The right click asks,
    because there the skull means "dismiss this death".
    """
    w, h, scale, phi = cv.width(), cv.height(), cv._scale(), cv._phi()
    cx, cy, square = w / 2, h / 2, cv.s.minimap_shape == "Square"
    rad_x, rad_y = (w / 2 - 4, h / 2 - 4) if square else (min(w, h) / 2 - 4, min(w, h) / 2 - 4)
    best, best_rank = None, None
    for poi in cv._pois:
        kind = poi[3]
        if kind == "death" and not include_death:
            continue
        # A checkpoint IS a waypoint: it is the goldorb teleporter
        # (ascension start point), so a left click must reach it. A goldorb
        # too: a chest_orb / TimerCollectRun orb pin is trackable since
        # 2026-12-09 (a live one was reported unreachable). A bare respawn
        # point stays unclickable.
        if kind == "respawn":
            continue
        if kind.startswith("hero_"):
            kind = "hero"
        dx, dy = cv._rel(poi[0], poi[1], scale, phi)
        dx_c, dy_c = dx + cv._pan_x, dy - cv._pan_y
        if square:
            k = min((rad_x - 4) / abs(dx_c) if dx_c != 0 else 1e9, (rad_y - 4) / abs(dy_c) if dy_c != 0 else 1e9)
            if k < 1.0:
                dx_c *= k
                dy_c *= k
        else:
            dist = math.hypot(dx_c, dy_c)
            if dist > rad_x - 4 and dist > 0:
                dx_c *= (rad_x - 4) / dist
                dy_c *= (rad_x - 4) / dist
        d = math.hypot(cx + dx_c - pos.x(), cy - dy_c - pos.y())
        if d < 25.0:
            rank = (_CLICK_PRIORITY.get(kind, 9), d)
            if best_rank is None or rank < best_rank:
                best, best_rank = poi, rank
    return best


def mark_done(cv, e):
    cx, cy, scale, phi, best, best_kind, bestd = cv.width() / 2, cv.height() / 2, cv._scale(), cv._phi(), None, None, 12.0
    for (wx, wy, _wz, kind, _l, poi_id) in cv._pois:
        dx, dy = cv._rel(wx, wy, scale, phi)
        sx, sy = cx + dx + cv._pan_x, cy - (dy - cv._pan_y)
        d = math.hypot(sx - e.position().x(), sy - e.position().y())
        if d < bestd and poi_id:
            best, best_kind, bestd = poi_id, kind, d
    if best:
        # Chest orbs are marked done by their base activity id (e.g.
        # ..._ChestOrb_3) so the render check in section 5 matches. Keep
        # the full elem id for the poi lookup below.
        done_id = best
        if best_kind == "chest_orb":
            for sep in ("_StartOrb_", "_startorb_", "_Orb_", "_orb_", "_Start_", "_start_"):
                if sep in best:
                    done_id = best.split(sep)[0]
                    break
        # Bare "FightStone" is the generic live id shared by every fight
        # chest — never mark it done (that would hide them all).  It should
        # have been resolved to …_FightStone_N by live_chests(); if it
        # wasn't, refuse.  ⛔ ORB-CHEST ACTIVITY LOGIC — DO NOT EDIT.
        if done_id.lower() == "fightstone":
            return
        profile = cv.model.player_profile()
        cv.s.toggle_done(done_id, profile)
        tr = cv._tracker
        if tr and cv.s.is_done(done_id, profile):
            if tr.is_tracked("orb", done_id):
                tr.clear(reason="minimap-done")
            elif cv.s.track_kind in ("pos", "chest", "gather") and cv.s.track_id:
                try:
                    tx, ty = (float(v) for v in cv.s.track_id.split("|", 1)[0].split(",")[:2])
                    p = next((p for p in cv._pois if p[5] == best), None)
                    if p and math.hypot(tx - p[0], ty - p[1]) < 1.0:
                        tr.clear(reason="minimap-done")
                except Exception:
                    pass
        cv.update()
