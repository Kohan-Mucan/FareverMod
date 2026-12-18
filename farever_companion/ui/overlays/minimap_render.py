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
from ...config.store import dev_launch
from ...core import game_state
from ...core.scene import is_picked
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
    "checkpoint": "goldorb", "orb": "orb", "activity": "box",
    "dungeon": "dungeon", "respawn": "respawnpoint", "recipe": "recipe",
    "chest_orb": "goldorb", "rift": "rift", "spark_enemy": "swords",
    "petshop": "npc", "mountshop": "npc", "vendor": "npc",
    "soulstone": "soulstone",
    # A plain tracked position (an NPC or a codex-card mob) has no POI sprite of
    # its own; the `npc` atlas marker is the neutral waypoint art. (It used to
    # fall through to a 'map-pin' glyph, which neither this atlas nor the UI
    # icons carry, so the waypoint drew a bare dot / blank tile.)
    "pos": "npc",
    # Player-placed food (feast / cauldron): same neutral marker as a
    # tracked position, and it clears at 10 m on arrival.
    "food": "npc",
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
DONE_MARKER = {"chest": "chestopen", "orb": "orbdone", "activity": "activity_check"}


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


# PVE Flag Run event markers (the `skills` sheet in the bundled atlas — same
# PNGs as the unpacked Snowfight folder). The game rolls a bonus pickup's
# buff when the pickup spawns, so the map reads the rolled step from the
# pickup's SkillObject (scene.pve_flag_run_bonus_types) and draws that buff's
# marker: emoji for Speed/Gigantic, the eye-off glyph for Stealthed, the
# game's Spring status icon for Spring. A pickup whose step cannot be read
# shows the game's golden snow pile under the plain "Bonus pickup" label.
_PVE_FLAG_RUN_BONUS_LABELS = {
    "speed": "Bonus: Speed-up",
    "giant": "Bonus: Gigantic",
    "invisibility": "Bonus: Stealthed",
    "spring": "Bonus: Spring",
}

_PVE_FLAG_RUN_GAME_ICONS = {
    "pve_flag_run_snow": "SnowPile_Simple",
    # A pickup whose rolled bonus cannot be read yet: the golden snow pile.
    "pve_flag_run_bonus": "SnowPile_Golden",
    # Spring bonus: the game's own Spring status art.
    "pve_flag_run_bonus_spring": "Snowball_Activity_Spring_Status",
    # Capture flags: the game's team banner shields (same art the Snowfight
    # folder carries as TeamRed / TeamBlue). The painted flag below is only
    # the fallback when the atlas has no such art.
    "pve_flag_run_flag_red": "TeamRed",
    "pve_flag_run_flag_blue": "TeamBlue",
}

# Bonus markers drawn as emoji: the Footprints glyph the player-inspect page
# uses for the Feet slot (👣) for the speed-up buff, the flexed arm for
# Gigantic.
_PVE_FLAG_RUN_EMOJI = {
    "pve_flag_run_bonus_speed": "\U0001F463",   # 👣 footprints (player-inspect Feet glyph)
    "pve_flag_run_bonus_giant": "\U0001F4AA",   # 💪
}


def pve_flag_run_bonus_marker(bonus_type: str | None) -> tuple[str, str]:
    """(POI kind, label) for a bonus pickup with the rolled bonus `bonus_type`.

    Unknown/None (step not readable) gives the plain "?" marker kind.
    """
    t = (bonus_type or "").lower()
    if t in _PVE_FLAG_RUN_BONUS_LABELS:
        return f"pve_flag_run_bonus_{t}", _PVE_FLAG_RUN_BONUS_LABELS[t]
    return "pve_flag_run_bonus", "Bonus pickup"


def _pve_flag_run_marker_pixmap(kind, size):
    """Pixmap for a PVE Flag Run event marker (bonus pickup, flags, snow pile).

    Snow piles, the golden bonus pile, the Spring buff and the Red/Blue
    capture flags use the game's own icons (SnowPile_Simple, SnowPile_Golden,
    Snowball_Activity_Spring_Status, TeamRed, TeamBlue). The speed-up and
    Gigantic buffs draw an emoji (footprints, flexed arm); Stealthed draws
    the app's eye-off glyph. Any marker whose art is missing uses the
    painted shape below (a red/blue flag, a gold "?" disc, a white dot).
    """
    sz = max(8, int(size))
    emoji = _PVE_FLAG_RUN_EMOJI.get(kind)
    if emoji:
        pm = icons.emoji_pixmap(emoji, sz)
        if pm is not None and not pm.isNull():
            return pm
    if kind == "pve_flag_run_bonus_invisibility":
        pm = icons.ui_icon("eye-off", theme.ACCENT, sz)
        if pm is not None and not pm.isNull():
            return pm
    icon_name = _PVE_FLAG_RUN_GAME_ICONS.get(kind)
    if icon_name and icons.has_icon("skills", icon_name):
        pm = icons.pixmap("skills", icon_name, sz)
        if pm is not None and not pm.isNull():
            return pm
    pm = QtGui.QPixmap(sz, sz)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    try:
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        bg = QtGui.QColor(theme.BG)
        c = sz / 2.0
        if kind == "pve_flag_run_bonus" or kind.startswith("pve_flag_run_bonus_"):
            # Bonus type not readable (or its icon is missing): gold "?" disc.
            p.setPen(QtGui.QPen(bg, max(1.0, sz * 0.08)))
            p.setBrush(QtGui.QColor(theme.GOLD))
            p.drawEllipse(QtCore.QPointF(c, c), sz * 0.40, sz * 0.40)
            # Draw the "?" as strokes, so it never depends on a font glyph.
            qr = sz * 0.17
            path = QtGui.QPainterPath()
            path.moveTo(c - qr, c - sz * 0.12)
            path.cubicTo(c - qr, c - sz * 0.40, c + qr, c - sz * 0.40,
                         c + qr, c - sz * 0.12)
            path.cubicTo(c + qr, c + sz * 0.02, c, c + sz * 0.02,
                         c, c + sz * 0.16)
            qpen = QtGui.QPen(QtGui.QColor("#101218"), max(1.2, sz * 0.11),
                              QtCore.Qt.SolidLine, QtCore.Qt.RoundCap,
                              QtCore.Qt.RoundJoin)
            p.setPen(qpen)
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(path)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor("#101218"))
            p.drawEllipse(QtCore.QPointF(c, c + sz * 0.30), sz * 0.07, sz * 0.07)
        elif kind in ("pve_flag_run_flag_red", "pve_flag_run_flag_blue"):
            col = QtGui.QColor("#ef4444" if kind == "pve_flag_run_flag_red"
                               else theme.BLUE)
            pole_x = c - sz * 0.18
            p.setPen(QtGui.QPen(col, max(1.6, sz * 0.11),
                                QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawLine(QtCore.QPointF(pole_x, sz * 0.18),
                       QtCore.QPointF(pole_x, sz * 0.84))
            p.setPen(QtGui.QPen(bg, max(1.0, sz * 0.08)))
            p.setBrush(col)
            p.drawPolygon(QtGui.QPolygonF([
                QtCore.QPointF(pole_x, sz * 0.18),
                QtCore.QPointF(sz * 0.80, c),
                QtCore.QPointF(pole_x, c)]))
        elif kind == "pve_flag_run_snow":
            p.setPen(QtGui.QPen(bg, max(1.0, sz * 0.08)))
            p.setBrush(QtGui.QColor("#dbeafe"))
            p.drawEllipse(QtCore.QPointF(c, c), sz * 0.27, sz * 0.27)
    finally:
        if p.isActive():
            p.end()
    return pm


_PVE_FLAG_RUN_MARKERS = frozenset(
    {"pve_flag_run_bonus", "pve_flag_run_flag_red", "pve_flag_run_flag_blue", "pve_flag_run_snow"}
    | {f"pve_flag_run_bonus_{t}" for t in _PVE_FLAG_RUN_BONUS_LABELS})


_PVE_FLAG_RUN_TEAM_COLOR = {"red": "#ef4444", "blue": theme.BLUE}


# Local player's active buffs on the map: (part of the buff kind name, icon
# id). The status art for the event buffs lives in the bundled skills atlas
# under these names; any other buff whose kind is a bundled skills icon is
# drawn with its own art.
_PVE_FLAG_RUN_BUFF_ICONS = (
    ("flagbearer", "FlagBearer"),
    ("speedbonus", "Snowball_Activity_SpeedBonus_Status"),
    ("speed", "Snowball_Activity_SpeedBonus_Status"),
    ("gigantic", "Snowball_Activity_Gigantic"),
    ("giant", "Snowball_Activity_Gigantic"),
    ("invisib", "Snowball_Activity_Invisible_Status"),
    ("spring", "Snowball_Activity_Spring_Status"),
    ("snowpile", "SnowPile_Simple_Status"),
)
_PVE_FLAG_RUN_MAX_BUFFS = 8


def pve_flag_run_buff_icon(kind: str | None) -> str | None:
    """Icon id for one buff kind name, or None when no art is known."""
    k = str(kind or "").strip()
    if not k or k == "?":
        return None
    low = k.lower()
    for token, icon_id in _PVE_FLAG_RUN_BUFF_ICONS:
        if token in low:
            return icon_id
    if icons.has_icon("skills", k):
        return k
    return None


def pve_flag_run_player_buffs(model) -> list[str]:
    """Icon ids of the local player's active buffs, in show order."""
    out: list[str] = []
    if model is None:
        return out
    try:
        from ...core import inspect as insp
        buffs = insp.hero_buffs(model.proc, model.hl, model.player_addr)
    except Exception:
        return out
    for b in buffs or []:
        icon_id = pve_flag_run_buff_icon(b.get("kind"))
        if icon_id and icon_id not in out:
            out.append(icon_id)
        if len(out) >= _PVE_FLAG_RUN_MAX_BUFFS:
            break
    return out


def draw_pve_flag_run_buffs(cv, p, w: int, h: int) -> None:
    """Row of the local player's active buff icons, bottom centre of the map."""
    ids = getattr(cv, "_pve_flag_run_buffs", None) or []
    if not ids:
        return
    sz = max(14, int(getattr(cv.s, "minimap_icon_size", 20)))
    gap = 3
    total = len(ids) * sz + (len(ids) - 1) * gap
    x = (w - total) / 2.0
    y = h - sz - 10
    p.save()
    p.setClipping(False)
    for icon_id in ids:
        pm = icons.pixmap("skills", icon_id, sz)
        if pm is not None and not pm.isNull():
            cxm, cym = x + sz / 2.0, y + sz / 2.0
            p.setPen(QtGui.QPen(QtGui.QColor(theme.BORDER), 1.0))
            p.setBrush(QtGui.QColor(11, 14, 20, 200))
            p.drawEllipse(QtCore.QPointF(cxm, cym), sz / 2.0 + 1.5, sz / 2.0 + 1.5)
            p.drawPixmap(int(x), int(y), pm)
        x += sz + gap
    p.restore()


def draw_pve_flag_run_carrier(p, cx: float, cy: float, size: int,
                              flag_icon: str) -> None:
    """Bright ring plus the carried flag's banner badge on the local
    player's own marker while the player carries a flag."""
    fs = max(12, int(size * 0.85))
    badge = icons.pixmap("skills", flag_icon, fs)
    if badge is None or badge.isNull():
        return
    r = size / 2.0 + 4.0
    p.save()
    p.setBrush(QtCore.Qt.NoBrush)
    p.setPen(QtGui.QPen(QtGui.QColor("#0b0e14"), 5.0))
    p.drawEllipse(QtCore.QPointF(cx, cy), r, r)
    p.setPen(QtGui.QPen(QtGui.QColor(theme.TEXT), 2.5))
    p.drawEllipse(QtCore.QPointF(cx, cy), r, r)
    bx, by = cx + r * 0.78, cy - r * 0.78
    p.setPen(QtGui.QPen(QtGui.QColor(theme.TEXT), 1.5))
    p.setBrush(QtGui.QColor("#0b0e14"))
    p.drawEllipse(QtCore.QPointF(bx, by), fs / 2.0 + 2.0, fs / 2.0 + 2.0)
    p.drawPixmap(int(round(bx - badge.width() / 2.0)),
                 int(round(by - badge.height() / 2.0)), badge)
    p.restore()


def _pve_flag_run_carried_flag(team: str) -> str | None:
    """Banner icon of the flag a player of `team` carries (the ENEMY flag)."""
    if team == "red":
        return "TeamBlue"
    if team == "blue":
        return "TeamRed"
    return None


def pve_flag_run_player_pixmap(team: str, size: int, has_flag: bool = False):
    """Tinted person glyph for a PVE Flag Run team player (Red or Blue).

    A dark outline is painted behind the glyph so it reads over the black
    event map and over the other event markers. With `has_flag` the carrier
    gets a bright white ring around the glyph AND the enemy flag's team
    banner as a big badge on a dark disc at the bottom-right, so the flag
    carrier is easy to spot. Falls back to None when the glyph cannot be
    loaded; the caller then draws its plain team dot.
    """
    col = _PVE_FLAG_RUN_TEAM_COLOR.get(team)
    if not col:
        return None
    pm = icons.ui_icon("player", col, max(12, int(size * 1.15)))
    if pm is None or pm.isNull():
        return None
    gw = pm.width()
    badge = None
    pad = 0
    if has_flag:
        flag_icon = _pve_flag_run_carried_flag(team)
        if flag_icon:
            fs = max(12, int(gw * 0.72))
            badge = icons.pixmap("skills", flag_icon, fs)
            if badge is not None and badge.isNull():
                badge = None
        if badge is not None:
            pad = badge.width() // 2 + 3
    out = QtGui.QPixmap(gw + 2 * pad, gw + 2 * pad)
    out.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(out)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    sil = _dark_silhouette(pm)
    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1),
                   (-1, -1), (1, 1), (-1, 1), (1, -1)):
        p.drawPixmap(pad + dx, pad + dy, sil)
    p.drawPixmap(pad, pad, pm)
    if badge is not None:
        c = pad + gw / 2.0
        r = gw / 2.0 + 2.0
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QColor("#0b0e14"), 4.5))
        p.drawEllipse(QtCore.QPointF(c, c), r, r)
        p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 2.0))
        p.drawEllipse(QtCore.QPointF(c, c), r, r)
        bw = badge.width()
        bx = pad + gw - 1.0
        by = pad + gw - 1.0
        p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 1.5))
        p.setBrush(QtGui.QColor("#0b0e14"))
        p.drawEllipse(QtCore.QPointF(bx, by), bw / 2.0 + 2.0, bw / 2.0 + 2.0)
        p.drawPixmap(int(round(bx - bw / 2.0)), int(round(by - bw / 2.0)), badge)
    p.end()
    return out


_ACT_BY_ID = None


def _activity_by_id(aid):
    global _ACT_BY_ID
    if _ACT_BY_ID is None:
        try:
            from ...geo import activities as ga
            _ACT_BY_ID = {a.id: a for a in ga.load_activities()}
        except Exception:
            _ACT_BY_ID = {}
    return _ACT_BY_ID.get(aid)


def poi_pixmap(cv, kind, label, size, done=False, tracked=False, poi_id=None):
    if USE_HERO_SVGS and kind.startswith("hero_"):
        return icons.ui_icon("player", theme.HERO.get(kind.split("_", 1)[1], theme.TEXT), size)

    if kind in _PVE_FLAG_RUN_MARKERS:
        return _pve_flag_run_marker_pixmap(kind, size)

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
        sheet = "pets" if kind == "companion" else "Units"
        if not icons.has_icon(sheet, label):
            for other_sheet in (("Units", "collection") if sheet == "pets"
                                else ("pets", "collection")):
                if icons.has_icon(other_sheet, label):
                    sheet = other_sheet
                    break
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

    if kind == "activity" and poi_id:
        a = _activity_by_id(str(poi_id).split("|", 1)[-1])
        if a is not None:
            try:
                from ...geo import activities as geo_activities
                iname = (geo_activities.DONE_ICON if done
                         else geo_activities.activity_icon(a))
            except Exception:
                iname = "activity_check" if done else "activity_exclamation"
            eff_accent = (None if done else
                          theme.KIND_COLOR.get("activity", theme.ACCENT))
            pm = icons.marker(iname, size, accent=eff_accent)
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
        elif kind == "activity":
            eff_accent = theme.KIND_COLOR.get("activity", theme.ACCENT)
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


def collect_pve_flag_run(cv, pois) -> None:
    """Fill `pois` with the PVE Flag Run players (team-tinted, flag badge)
    and event markers (bonus pickups, capture flags, snow piles), and set the
    canvas' team/flag maps, the local player's carried flag and buff icons."""
    cv._pve_flag_run_my_flag = None
    try:
        my_team = (cv.model.hero_team(cv.model.player_addr) or "").lower()
        if (my_team in ("red", "blue")
                and cv.model.hero_has_flag(cv.model.player_addr)):
            cv._pve_flag_run_my_flag = (
                "TeamBlue" if my_team == "red" else "TeamRed")
    except Exception:
        pass
    cv._pve_flag_run_buffs = pve_flag_run_player_buffs(cv.model)
    here = (cv._px, cv._py, cv._pz)
    for e, _d in cv.model.nearest_group_members(
            here, n=None, max_dist=0, use_2d=True):
        if e.addr == cv.model.player_addr:
            continue
        if not cv.model.hero_in_pve_flag_run_zone(e.addr):
            continue
        h_cls = (getattr(e, "hero_class", None)
                 or udata.resolve_hero_class(e.cls, e.unit_id) or "warrior").lower()
        poi_id = f"hero{e.addr}"
        if cv._add_poi(pois, e.x, e.y, e.z, f"hero_{h_cls}",
                       e.unit_id or "?", poi_id):
            try:
                team = (cv.model.hero_team(e.addr) or "").lower()
            except Exception:
                team = ""
            if team in ("red", "blue"):
                cv._pve_flag_run_team_by_poi[poi_id] = team
            try:
                has_flag = cv.model.hero_has_flag(e.addr)
            except Exception:
                has_flag = False
            if has_flag:
                cv._pve_flag_run_flag_by_poi[poi_id] = True
    # Event objects: bonus pickups, capture flags and uncollected snow
    # piles. The rolled bonus is read from the pickup's SkillObject.
    try:
        bt = cv.model.scene.pve_flag_run_bonus_types(cv.model.player_addr)
        for e in cv.model.scene.elements(cv.model.player_addr):
            eid = getattr(e, "elem_id", None) or ""
            if "Snowball" in eid and "Bonus" in eid:
                k, lbl = pve_flag_run_bonus_marker(bt.get(e.addr))
                cv._add_poi(pois, e.x, e.y, e.z, k, lbl,
                            f"pve_flag_run_bonus{e.addr}", max_dist=0)
            elif eid.startswith("CaptureFlag_Red"):
                cv._add_poi(pois, e.x, e.y, e.z, "pve_flag_run_flag_red",
                            "Red flag", f"pve_flag_run_flag_red{e.addr}", max_dist=0)
            elif eid.startswith("CaptureFlag_Blue"):
                cv._add_poi(pois, e.x, e.y, e.z, "pve_flag_run_flag_blue",
                            "Blue flag", f"pve_flag_run_flag_blue{e.addr}", max_dist=0)
            elif eid.startswith("SnowPile") and not is_picked(e):
                cv._add_poi(pois, e.x, e.y, e.z, "pve_flag_run_snow",
                            "Snow pile", f"pve_flag_run_snow{e.addr}", max_dist=0)
    except Exception:
        pass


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
    if cv.s.track_kind not in ("pos", "activity"):
        return None
    try:
        coords = cv.s.track_id.split("|", 1)[0].split(",")
        return (float(coords[0]), float(coords[1]))
    except (ValueError, IndexError):
        return None


def collect_activities(cv, pois, p_area=None) -> None:
    """Plot undone world-map quests on the radar when the layer is on."""
    s = cv.s
    if not getattr(s, "minimap_activities", False):
        return
    try:
        from ...geo import activities as geo_activities, zones as geo_zones
        count = int(getattr(s, "activity_count", 4) or 4)
        done = getattr(cv, "_done_ids", None)
        if done is None:
            done = s.get_poi_done(cv.model.player_profile())
        rows = geo_activities.undone(None, cv._px, cv._py, limit=0, done=done)
        if p_area:
            rows = [a for a in rows
                    if not a.zone or geo_zones.get_area_id(a.zone) == p_area]
        for a in rows[:count]:
            cv._add_poi(pois, a.x, a.y, a.z, "activity", a.name, a.id, max_dist=0)
    except Exception:
        pass


def is_waypoint(cv, kind, label, poi_id, wx, wy, track_pos) -> bool:
    # A checkpoint is pinned as a plain position when it is clicked, so it
    # takes the position branch below and gains the ring and the map's
    # compass line like any other waypoint. A bare respawn point stays
    # unhighlighted.
    if kind == "respawn":
        return False
    if not dev_launch():
        # PVE Flag Run tracking is a developer aid only: a packaged build
        # never shows or follows a tracked marker there.
        if getattr(cv, "_zone_only", False):
            return False
        try:
            if cv.model is not None and game_state.in_pve_flag_run_zone(cv.model):
                return False
        except Exception:
            pass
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

    # 2b. Tracked activity following a live trial orb: match by activity id.
    if tk == "activity" and kind == "activity" and "|" in str(tid):
        aid = str(tid).rsplit("|", 1)[-1]
        if poi_id == "activity_live|" + aid:
            return True

    # 3. Position-based tracking (everything else: Chests, Recipes, Gatherables, Static POIs)
    # These usually have coordinates in the track_id, e.g., "123.4,567.8,90.1|Chest Name"
    # NOTE: type-level gather tracking (display name only, no coords) deliberately
    # does NOT become a waypoint — otherwise every node of that type on the map
    # would clamp itself to the minimap edge.
    if tk in ("chest", "recipe", "chest_orb", "gather", "dungeon", "rift", "obelisk", "pos", "soulstone", "checkpoint", "activity"):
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
    if tk in ("pos", "activity") and track_pos:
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
        if best_kind == "activity" and "|" in done_id:
            done_id = done_id.split("|", 1)[-1]
        elif best_kind == "chest_orb":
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
