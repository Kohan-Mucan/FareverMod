"""Auto-detect collected secret orbs from the live scene.

The glow-fx pointer is the reliable signal; `currentVisualState` flaps with
chunk activation. Marking is debounced over two consecutive observations
because fx can spawn a tick late on chunk load, and an untrusted read is no
opinion. A dark read only counts for an orb that glowed earlier this session,
except an exact `Disabled` state. Pure logic; the caller feeds observations
and applies the changes. Detail: docs/GAME_NOTES.md.
"""
from __future__ import annotations

LIVE_PREFIX = "RedOrb_World"


class FxSync:
    def __init__(self) -> None:
        self._pending: set[str] = set()      # fx-less once; confirm next tick
        self._glow_pending: set[str] = set() # glowing once; confirm next tick
        self._seen_glow: set[str] = set()    # glowed at least once this session

    def update(self, live: list[tuple[str, bool, str]], done: set[str]
               ) -> tuple[list[str], list[str]]:
        """Return ``(newly collected, no longer collected)`` orb IDs.

        ``live`` is ``[(orb_id, fx_present, element_state, dist)]`` for
        loaded RedOrb_World elements and ``done`` is the persisted
        collected set. Both directions are confirmed twice (one read can
        be stale while a chunk loads): dark twice = collected, glowing
        twice = live. A single glowing tick on a marked orb only pends
        it, so one lying read can never wipe a collection; the caller
        may drop the mark once the second glow lands.

        Dark only marks an orb that has glowed earlier in this session,
        except an exact `Disabled` state: that is the orb's own collected
        state, read directly, so it marks at any loaded range without glow
        history. Detail: docs/GAME_NOTES.md.
        """
        mark: list[str] = []
        unmark: list[str] = []
        seen_dark: set[str] = set()
        seen_glow: set[str] = set()
        for oid, fx, state, dist in live:
            reported = (state or "").strip().lower() == "disabled"
            if fx:
                seen_glow.add(oid)
                self._seen_glow.add(oid)
                self._pending.discard(oid)
                if oid not in done:
                    self._glow_pending.discard(oid)
                    continue
                # Marked, yet the glow is still there on a second read: the
                # mark is wrong (a collected neighbour's read was credited to
                # this id, or the orb respawned), unless the game itself
                # still reports the orb Disabled. One glow only pends.
                if reported:
                    self._glow_pending.discard(oid)
                    continue
                if oid in self._glow_pending:
                    unmark.append(oid)
                else:
                    self._glow_pending.add(oid)
                continue
            seen_dark.add(oid)
            self._glow_pending.discard(oid)
            if oid in done:
                self._pending.discard(oid)
                continue
            if reported or oid in self._seen_glow:
                if oid in self._pending:
                    mark.append(oid)
                else:
                    self._pending.add(oid)
            else:
                # Never glowed and the game does not report it Disabled:
                # a first-sight dark read is no opinion.
                self._pending.discard(oid)
        self._pending &= seen_dark
        self._glow_pending &= seen_glow
        return mark, unmark
