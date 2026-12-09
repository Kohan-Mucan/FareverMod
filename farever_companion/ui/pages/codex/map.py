"""Interactive Zone Spawn Map canvas widget for the Codex page."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets
from ... import theme
from ....data import icons
from .... import constants as APP_C
from .... import paths


# The vendor pin's sprite, in the order to try. `shop` is the one shop sprite
# the atlas ships; `npc` - the plain person - is the honest substitute if that
# ever stops resolving, because a vendor IS an NPC and the pin still has to say
# "someone stands here" rather than nothing.
#
# The chain this replaced was `shop` -> `currency` -> `vendor`, and it could
# never have fired: the atlas has never had `currency` or `vendor`
# (`atlas.find_entry("minimap", name)` is None for both), and the
# `isNull()` test guarding each attempt could not fire either - `icons.marker`
# never returns None or a null pixmap, it degrades a missing asset to a bare
# accent dot by design. Two phantom fallbacks plus an unreachable guard meant a
# renamed atlas sheet would silently turn every vendor pin into a gold dot.
_VENDOR_SPRITES = ("shop", "npc")


def _first_resolvable_marker(names: tuple[str, ...], size: int,
                             accent: str) -> QtGui.QPixmap | None:
    """`icons.marker` for the first of `names` the SHIPPED atlas really has.

    The choice is made against the atlas (`icons.atlas_sprite_resolvable` - the
    same check the Entity HUD's gatherable rows use for exactly this reason),
    never by testing the pixmap `marker` hands back: that is never null, so a
    chain built on it can only ever take its first branch. Returns None when
    not one name resolves, which lets the caller draw its plain pin knowingly
    instead of drawing a dot it believes is a sprite.
    """
    for name in names:
        if icons.atlas_sprite_resolvable("minimap", name):
            return icons.marker(name, size, accent=accent)
    return None


class CodexZoneMapCanvas(QtWidgets.QWidget):
    """Interactive Zone Spawn Map canvas widget for the Codex page."""
    def __init__(self, model, settings, parent=None):
        super().__init__(parent)
        self.model = model
        self.s = settings
        self.selected_mob_name = ""
        self.selected_coords = []
        self.map_pixmap = None
        self.fog_pixmap = None
        self.pins = []
        # Where each drawn pin landed, in widget pixels: a click asks this
        # list which pin it hit (the drawing is the only thing that knows).
        self._pin_hits = []
        # Set by the Codex page: `fn(pin)` on a left click that hits a pin
        # (track it), and on a right click that hits it (stop tracking it).
        self.on_pin_clicked = None
        self.on_pin_right_clicked = None
        self._load_map_texture()
        self.setMouseTracking(True)

    def _load_map_texture(self):
        try:
            p_dir = paths.assets_dir() / "map"
            candidates = list(p_dir.glob("map.webp")) + list(p_dir.glob("map.png"))
            if candidates:
                candidates.sort(key=lambda x: x.stat().st_size, reverse=True)
                pm = QtGui.QPixmap(str(candidates[0]))
                if not pm.isNull():
                    self.map_pixmap = pm

            fog_path = p_dir / "fog.webp"
            if fog_path.exists():
                fog_pm = QtGui.QPixmap(str(fog_path))
                if not fog_pm.isNull():
                    self.fog_pixmap = fog_pm
        except Exception:
            self.map_pixmap = None
            self.fog_pixmap = None

    def set_selected_mob(self, name: str | None, coords: list[dict], item: dict | None = None):
        self.selected_mob_name = name or ""
        item = item or {}

        is_chest = bool(item.get("chest_loc") or item.get("chest_locs"))
        is_vendor = bool(item.get("vendor_npc") or item.get("vendor_npcs"))
        is_rift = bool(item.get("is_rift"))
        is_dung = bool(item.get("is_dungeon") and not is_rift and not is_vendor and not is_chest)

        # A chest drop that also names its droppers (WorldChest 66 rolls the
        # Swarowl table the mobs themselves roll) keeps the gold chest pin for
        # its own coord only; the mob spawn pins read as ordinary spawns.
        chest_only = is_chest and not (
            item.get("drops_from") or item.get("mob_id")
            or item.get("drop_mob") or item.get("mob_name"))

        if chest_only:
            m_col = QtGui.QColor(theme.GOLD)
        elif is_vendor:
            m_col = QtGui.QColor(theme.ACCENT)
        elif is_rift:
            m_col = QtGui.QColor(theme.KIND_COLOR.get("rift", "#a855f7"))
        elif is_dung:
            m_col = QtGui.QColor(theme.KIND_COLOR.get("dungeon", "#7c3aed"))
        elif item.get("is_boss"):
            m_col = QtGui.QColor(theme.GOLD)
        elif item.get("is_critter") or item.get("type") in ("Companion", "Pet"):
            m_col = QtGui.QColor(theme.KIND_COLOR.get("companion", "#7aa2f7"))
        else:
            m_col = QtGui.QColor(theme.DANGER)

        self.pins = []
        for c in (coords or []):
            # A coord that carries its own name (soulstone summon spots) labels
            # its pin on the map — everything else stays anonymous to avoid
            # painting the same spawn-mob name dozens of times.
            pin_name = c.get("name") or name or ""
            # A coord can override the card's dungeon flag: a unit that both
            # spawns in the open world and sits in an instance resolves to its
            # world spawns PLUS one entrance coord flagged `is_dungeon`, so
            # only the gate pin wears the dungeon sprite.
            pin_dung = bool(c.get("is_dungeon", is_dung))
            # The resolver tags a chest coord so a mixed card can plot one
            # chest next to the mob spawns that drop the same item.
            pin_chest = bool(c.get("is_chest", chest_only))
            self.pins.append({
                "x": c.get("x", 0),
                "y": c.get("y", 0),
                "z": c.get("z", 0),
                "color": QtGui.QColor(theme.GOLD) if pin_chest else m_col,
                "name": pin_name,
                "show_label": bool(c.get("name")),
                "is_dungeon": pin_dung,
                "is_rift": is_rift,
                "is_vendor": is_vendor,
                "is_chest": pin_chest
            })
        self.update()

    def set_multi_pins(self, label: str, pins: list[dict]):
        self.selected_mob_name = label or ""
        self.pins = pins or []
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        w, h = self.width(), self.height()

        # Dark Base Background
        p.fillRect(self.rect(), QtGui.QColor("#0a0f12"))

        if not self.map_pixmap or self.map_pixmap.isNull():
            p.setPen(QtGui.QPen(QtGui.QColor(theme.BORDER), 1))
            p.drawRect(0, 0, w - 1, h - 1)
            return

        map_w = self.map_pixmap.width()
        map_h = self.map_pixmap.height()

        # Fill the canvas instead of letterboxing it. The texture is square
        # (2816x2816) while the pane is not, so a pure "fit" left a wide fog
        # band on the short axis and the map read as small inside its own
        # panel. Scale by the LARGER ratio and let the overflow crop, capped so
        # the playable MAP_BOUNDS rectangle — the area every pin is plotted
        # inside — is never cut off. Only the sea margin around the world can
        # be cropped, and the map grows to cover the pane in both directions.
        scale_fit = min(w / map_w, h / map_h)
        scale = max(w / map_w, h / map_h)
        map_bounds = getattr(APP_C, "MAP_BOUNDS", None)
        if map_bounds:
            try:
                x1, y1, x2, y2 = map_bounds
                world_w = abs(x2 - x1) * getattr(APP_C, "MAP_SCALE", 0.444780)
                world_h = abs(y2 - y1) * getattr(APP_C, "MAP_SCALE", 0.444780)
                if world_w > 0 and world_h > 0:
                    scale = min(scale, w / world_w, h / world_h)
            except (TypeError, ValueError):
                pass
        scale = max(scale, scale_fit)
        target_w = map_w * scale
        target_h = map_h * scale
        ox = (w - target_w) / 2.0
        oy = (h - target_h) / 2.0

        target_rect = QtCore.QRectF(ox, oy, target_w, target_h)

        # 1. Draw the map texture into that rect (aspect preserved; anything
        # past the widget edge is clipped). Drawn straight from the source
        # pixmap with the smooth transform rather than pre-scaling a 2816px
        # copy of it on every paint.
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        p.drawPixmap(target_rect, self.map_pixmap,
                     QtCore.QRectF(self.map_pixmap.rect()))

        # 2. Draw Fog Overlay matching minimap.py for empty margins and void bounds
        fog_pm = getattr(self, "fog_pixmap", None)
        if fog_pm and not fog_pm.isNull():
            p.save()
            fog_brush = QtGui.QBrush(fog_pm)
            p.setBrush(fog_brush)
            p.setPen(QtCore.Qt.NoPen)

            # Outer margins (outside target_rect)
            outer_path = QtGui.QPainterPath()
            outer_path.addRect(self.rect())
            outer_path.addRect(target_rect)
            outer_path.setFillRule(QtCore.Qt.OddEvenFill)
            p.drawPath(outer_path)

            # Void area outside MAP_BOUNDS
            map_bounds = getattr(APP_C, "MAP_BOUNDS", None)
            if map_bounds:
                try:
                    x1, y1, x2, y2 = map_bounds
                    scale_val = getattr(APP_C, "MAP_SCALE", 0.444780)
                    
                    px1 = ox + (((x1 + getattr(APP_C, "X_OFFSET", 1960.731)) * scale_val) / map_w) * target_w
                    py1 = oy + (((y1 + getattr(APP_C, "Y_OFFSET", 1757.164)) * scale_val) / map_h) * target_h
                    px2 = ox + (((x2 + getattr(APP_C, "X_OFFSET", 1960.731)) * scale_val) / map_w) * target_w
                    py2 = oy + (((y2 + getattr(APP_C, "Y_OFFSET", 1757.164)) * scale_val) / map_h) * target_h

                    inner_path = QtGui.QPainterPath()
                    inner_path.addRect(target_rect)
                    inner_path.addRect(QtCore.QRectF(px1, py1, max(0.0, px2 - px1), max(0.0, py2 - py1)))
                    inner_path.setFillRule(QtCore.Qt.OddEvenFill)
                    p.drawPath(inner_path)
                except Exception:
                    pass
            p.restore()

        # Subtle dark overlay for contrast
        p.fillRect(target_rect, QtGui.QColor(0, 0, 0, 80))

        # Border around container
        p.setPen(QtGui.QPen(QtGui.QColor(theme.BORDER), 1))
        p.drawRect(0, 0, w - 1, h - 1)

        if not getattr(self, "pins", None):
            return

        x_off = getattr(APP_C, "X_OFFSET", 1960.731)
        y_off = getattr(APP_C, "Y_OFFSET", 1757.164)
        scale = getattr(APP_C, "MAP_SCALE", 0.444780)

        # Plot mob spawn pins relative to centered map bounds
        try:
            dungeon_pm = icons.marker("dungeon", 22, accent=theme.KIND_COLOR.get("dungeon", "#7c3aed"))
        except Exception:
            dungeon_pm = None

        try:
            rift_pm = icons.marker("rift", 22, accent=theme.KIND_COLOR.get("rift", "#a855f7"))
        except Exception:
            rift_pm = None

        try:
            vendor_pm = _first_resolvable_marker(_VENDOR_SPRITES, 22,
                                                 theme.GOLD)
        except Exception:
            vendor_pm = None

        try:
            chest_pm = icons.marker("chest", 22, accent=theme.GOLD)
        except Exception:
            chest_pm = None

        self._pin_hits = []
        for pin in self.pins:
            wx, wy = pin.get("x", 0), pin.get("y", 0)
            main_col = pin.get("color", QtGui.QColor(theme.DANGER))
            glow_col = QtGui.QColor(main_col)
            glow_col.setAlpha(80)
            is_dung = pin.get("is_dungeon", False)
            is_rift = pin.get("is_rift", False)
            is_vend = pin.get("is_vendor", False)
            is_chst = pin.get("is_chest", False)

            ix = (wx + x_off) * scale
            iy = (wy + y_off) * scale

            # Convert full map pixel coordinate to static widget space
            px = ox + (ix / map_w) * target_w
            py = oy + (iy / map_h) * target_h
            self._pin_hits.append((px, py, pin))

            if is_rift and rift_pm and not rift_pm.isNull():
                p.drawPixmap(int(px - rift_pm.width() / 2), int(py - rift_pm.height() / 2), rift_pm)
            elif is_dung and dungeon_pm and not dungeon_pm.isNull():
                p.drawPixmap(int(px - dungeon_pm.width() / 2), int(py - dungeon_pm.height() / 2), dungeon_pm)
            elif is_vend and vendor_pm and not vendor_pm.isNull():
                p.drawPixmap(int(px - vendor_pm.width() / 2), int(py - vendor_pm.height() / 2), vendor_pm)
            elif is_chst and chest_pm and not chest_pm.isNull():
                p.drawPixmap(int(px - chest_pm.width() / 2), int(py - chest_pm.height() / 2), chest_pm)
            else:
                pt = QtCore.QPointF(px, py)

                # Soft Outer Translucent Radial Aura
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QBrush(glow_col))
                p.drawEllipse(pt, 7.0, 7.0)

                # Crisp Core Marker with Dark Outline
                p.setPen(QtGui.QPen(QtGui.QColor(10, 15, 18, 220), 1.5))
                p.setBrush(QtGui.QBrush(main_col))
                p.drawEllipse(pt, 3.8, 3.8)

            # Named pins (the soulstone summon spots resolve with their boss
            # name) draw a small label under the marker so the pin isn't
            # anonymous — everything else stays unlabeled to avoid clutter.
            if pin.get("show_label"):
                lbl = pin.get("name") or ""
                if lbl:
                    f = QtGui.QFont(self.font())
                    f.setPixelSize(10)
                    f.setBold(True)
                    p.setFont(f)
                    fm = p.fontMetrics()
                    tw = fm.horizontalAdvance(lbl)
                    bh = fm.height() + 2
                    bx = px - tw / 2 - 3
                    by = py + 9
                    p.setPen(QtCore.Qt.NoPen)
                    p.setBrush(QtGui.QColor(10, 15, 18, 205))
                    p.drawRoundedRect(QtCore.QRectF(bx, by, tw + 6, bh), 3, 3)
                    p.setPen(QtGui.QPen(QtGui.QColor(main_col)))
                    p.drawText(QtCore.QRectF(bx, by, tw + 6, bh),
                               QtCore.Qt.AlignCenter, lbl)

    def pin_at(self, pos, radius: float = 10.0):
        """The pin drawn nearest `pos`, or None when the click missed them all."""
        best, best_d = None, radius
        for px, py, pin in getattr(self, "_pin_hits", ()):
            d = ((px - pos.x()) ** 2 + (py - pos.y()) ** 2) ** 0.5
            if d <= best_d:
                best, best_d = pin, d
        return best

    def mousePressEvent(self, e):
        """Left click tracks a pin; right click stops tracking it.

        The left click never clears a track: clicking the spot the needle
        already points at, just to look at it, used to drop the track.
        """
        if e.button() in (QtCore.Qt.LeftButton, QtCore.Qt.RightButton):
            pin = self.pin_at(e.position())
            if pin is not None:
                name = ("on_pin_clicked" if e.button() == QtCore.Qt.LeftButton
                        else "on_pin_right_clicked")
                cb = getattr(self, name, None)
                if cb is not None:
                    cb(pin)
                    e.accept()
                    return
        super().mousePressEvent(e)
