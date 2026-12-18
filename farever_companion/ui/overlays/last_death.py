"""The local player's last death: one state machine for every surface.

The Entity HUD's LAST DEATH row and the minimap's skull mark the same corpse,
so they record it, zone-lock it and clear it the same way. Only the drawing
differs, which is why a surface overrides one hook instead of the rules.
"""

from __future__ import annotations

import math

from ...config.model import LAST_DEATH_CLEAR_RANGE
from ...core import game_state
from ..nav_needle import LEVEL_DZ


class LastDeathMixin:
    """Remembers where the local player died, for `self.model` and `self.s`.

    The edge is the DPS tracker's own wipe marker (`last_local_death_m`), never
    an HP re-read, so a death is never invented here. Opening a surface
    mid-session takes the current marker as the baseline, so an older corpse is
    not drawn at the player's feet; a bigger marker is a new death, recorded
    where the player stands then. Leaving the zone drops it, so a corpse left
    behind cannot read as a live marker somewhere else.

    Walking within `LAST_DEATH_CLEAR_RANGE` of it dismisses it exactly as a
    right click does. That clear fires only on an APPROACH, and only on the
    corpse's own floor: it is by definition where the player stood when they
    died, so a bare distance test would dismiss every death on the tick it
    was remembered - seeing it from further out, or from the floor above or
    below it, arms the clear instead.
    """

    _death_m = None      # the wipe marker already seen (the baseline)
    _death_xyz = None    # the corpse spot
    _death_zone = None   # the zone it is in (the corpse stays there)
    _death_far = False   # seen from outside the clear range: an approach clears

    def _last_death_hook(self) -> None:
        """A dismissal happened: the surface hides or repaints its own view."""

    def _forget_last_death(self) -> None:
        """Drop the spot (a dismissal, or a corpse left in another zone)."""
        self._death_xyz = self._death_zone = None
        self._death_far = False

    def _last_death_key(self) -> str:
        """The corpse's tracker key (`x,y,z|label`), or "" when there is none.

        Its own kind ("death", not "pos"): `entity_gather` re-adds a tracked
        `pos` waypoint to the WAYPOINT list, which would duplicate the row.
        """
        spot = self._death_xyz
        if not spot:
            return ""
        return f"{spot[0]:.1f},{spot[1]:.1f},{spot[2]:.1f}|Last death"

    def _dismiss_last_death(self) -> None:
        """Drop the corpse: a right click, or walking up to it."""
        self._forget_last_death()
        # The marker is the dismissal's own record on `Settings`, shared by
        # both surfaces (one click or one approach drops the row AND the
        # skull), and it comes from the model - the tracker's copy can lag a
        # tick. Only a NEW death (a bigger marker) brings them back.
        dps = getattr(self.model, "dps", None)
        self.s.dismiss_last_death(
            float(getattr(dps, "last_local_death_m", 0.0) or 0.0))
        self._last_death_hook()

    def _ignore_instance_death(self) -> None:
        """A death inside a dungeon/rift is not a world corpse: never record
        it, and dismiss its marker so no surface picks it up after leaving."""
        try:
            marker = float(getattr(getattr(self.model, "dps", None),
                                   "last_local_death_m", 0.0) or 0.0)
        except Exception:
            return
        self._death_m = marker
        self._forget_last_death()
        try:
            self.s.dismiss_last_death(marker)
        except Exception:
            pass

    def _track_last_death(self, zone_id, xyz) -> None:
        try:
            marker = float(getattr(getattr(self.model, "dps", None),
                                   "last_local_death_m", 0.0) or 0.0)
        except Exception:
            return
        if self._death_m is None:            # opened mid-session: baseline only
            self._death_m = marker
            return
        try:
            in_inst = bool(game_state.in_instance(self.model))
        except Exception:
            in_inst = False
        if in_inst:
            if marker != self._death_m or self._death_xyz is not None:
                self._ignore_instance_death()
            return
        if self.s.last_death_dismissed(marker):
            self._death_m = marker
            self._forget_last_death()
            return
        if marker > self._death_m:           # a NEW death: this is the corpse
            self._death_xyz = tuple(xyz) if xyz else None
            self._death_zone = zone_id
            self._death_far = False
        self._death_m = marker
        if self._death_xyz is not None and self._death_zone != zone_id:
            self._forget_last_death()
            return
        if self._death_xyz is not None and xyz is not None:
            near = math.hypot(self._death_xyz[0] - xyz[0],
                              self._death_xyz[1] - xyz[1])
            # `LEVEL_DZ` is the needle's own same-level threshold: the
            # floor above the corpse is not the corpse, however few
            # metres away in plan it is.
            level = (len(xyz) < 3 or len(self._death_xyz) < 3
                     or abs(self._death_xyz[2] - xyz[2]) <= LEVEL_DZ)
            if near > LAST_DEATH_CLEAR_RANGE or not level:
                self._death_far = True       # out there: an approach can clear
            elif self._death_far:
                self._dismiss_last_death()
