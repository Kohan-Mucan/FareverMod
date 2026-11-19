"""Auto-detect collected secret orbs from the live scene.

World orbs never despawn client-side, and their `currentVisualState` flaps
with chunk activation - useless. The reliable signal (captured through a live
collection 2026-06-07): the glow-fx pointer. An uncollected orb carries
`currentFx` at any loaded distance (seen set at 260m); collecting it nulls
the fx instantly while the state stays 'Enabled'. So: collected = loaded
RedOrb_World element with no fx. Marking is debounced over two consecutive
observations because fx can spawn a tick late on chunk load. The same
confirmation un-does a mark in the other direction: an orb that keeps its
glow on two consecutive ticks is live, so a persisted mark on it is wrong
(the new-placement mis-credits, or a respawned orb). One glow tick only
pends - a single stale/late read must never wipe progress - and an untrusted
(null) read is no opinion at all.

A dark read only counts as collected for an orb that GLOWED EARLIER this
session (same rule the dungeon-orb gather uses): an fx-less first sight is no
opinion, not a collection. The 2026-11 Z4 placements carry `currentFx == 0`
from the start, so first-sight marking ticked 285/287/289/293/296/298/299/302
as collected while the game showed every one of them Enabled - no other
placement is within 30 m of them, so it was their own read, not a neighbour.
Pure logic; the caller feeds observations and applies the additions/removals.
"""
from __future__ import annotations

LIVE_PREFIX = "RedOrb_World"


class FxSync:
    def __init__(self) -> None:
        self._pending: set[str] = set()      # fx-less once; confirm next tick
        self._glow_pending: set[str] = set() # glowing once; confirm next tick
        self._seen_glow: set[str] = set()    # glowed at least once this session

    def update(self, live: list[tuple[str, bool]], done: set[str]
               ) -> tuple[list[str], list[str]]:
        """Return ``(newly collected, no longer collected)`` orb IDs.

        ``live`` is ``[(orb_id, fx_present)]`` for loaded RedOrb_World
        elements and ``done`` is the persisted collected set. Both directions
        are confirmed twice (one read can be stale while a chunk loads):
        dark twice = collected, glowing twice = live. A single glowing tick on
        a marked orb only pends it, so one lying read can never wipe a
        collection; the caller may drop the mark once the second glow lands.

        Dark only marks an orb that has glowed earlier in this session: an
        element whose fx never appears (the new Z4 placements read
        `currentFx == 0` while enabled) would otherwise be ticked as collected
        the moment it loads.
        """
        mark: list[str] = []
        unmark: list[str] = []
        seen_dark: set[str] = set()
        seen_glow: set[str] = set()
        for oid, fx in live:
            if fx:
                seen_glow.add(oid)
                self._seen_glow.add(oid)
                self._pending.discard(oid)
                if oid not in done:
                    self._glow_pending.discard(oid)
                    continue
                # Marked, yet the glow is still there on a second read: the
                # mark is wrong (a collected neighbour's read was credited to
                # this id, or the orb respawned). One glow only pends.
                if oid in self._glow_pending:
                    unmark.append(oid)
                else:
                    self._glow_pending.add(oid)
                continue
            seen_dark.add(oid)
            self._glow_pending.discard(oid)
            if oid in done or oid not in self._seen_glow:
                # Marked already, or the fx has never been seen for it: a
                # first-sight dark read is no opinion (see module docstring).
                self._pending.discard(oid)
                continue
            if oid in self._pending:
                mark.append(oid)
            else:
                self._pending.add(oid)
        self._pending &= seen_dark
        self._glow_pending &= seen_glow
        return mark, unmark
