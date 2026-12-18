"""Paint counter for the DPS Analysis page's open summary.

The open summary used to count only the passes that FILL the board, the rail
and the stat strip. Those read one each while the player still saw the page
redraw, because a fill is not a paint and other things repaint a widget
without filling it (a resize, a style sheet). This counter watches the three
surfaces and counts one PAINT FRAME per surface per event-loop turn.

It is a dev instrument only. It installs its event filters only in a dev /
run-log run (`dev_mode()`), and the page removes them again once the summary
is written. Each new open puts them back. Outside a dev run this object is
inert and installs nothing.
"""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from ...core.bridge_log import dev_mode


class PaintCounter(QtCore.QObject):
    """Watch the board / rail / stat strip and count paint frames per surface."""

    def __init__(self, parent, surfaces: dict):
        super().__init__(parent)
        self._roots = {k: v for k, v in surfaces.items() if v is not None}
        self._watched = {}      # widget -> surface
        self._pending = set()   # surfaces painted in the current turn
        self.paints = {s: 0 for s in self._roots}
        self.active = False
        self.attach()

    def attach(self) -> bool:
        """Install the filters (dev runs only). True when they are in."""
        if self.active:
            return True
        if not dev_mode():
            return False
        self._watched.clear()
        for root, surface in ((v, k) for k, v in self._roots.items()):
            self._watch(root, surface)
        self.active = True
        return True

    def detach(self) -> None:
        """Remove every filter. The counts stay for the summary already read."""
        for widget in list(self._watched):
            # A watched child can be deleted while the page is open (dynamic
            # labels). The C++ object is gone then, so skip it instead of
            # raising "Internal C++ object already deleted".
            if not isValid(widget):
                continue
            try:
                widget.removeEventFilter(self)
            except RuntimeError:
                continue
        self._watched.clear()
        self._pending.clear()
        self.active = False

    def reset(self) -> None:
        """Start a new open: zero the counts and install the filters again."""
        self.paints = {s: 0 for s in self.paints}
        self._pending.clear()
        self.attach()

    def extra_repaints(self) -> int:
        """Paint frames after the first one, over the three surfaces."""
        return sum(max(0, n - 1) for n in self.paints.values())

    def _watch(self, widget, surface: str) -> None:
        if widget in self._watched:
            return
        self._watched[widget] = surface
        widget.installEventFilter(self)
        for child in widget.findChildren(QtWidgets.QWidget):
            self._watch(child, surface)

    def eventFilter(self, obj, ev):  # noqa: N802
        surface = self._watched.get(obj)
        if surface is None:
            return False
        if not isValid(obj):
            self._watched.pop(obj, None)
            return False
        kind = ev.type()
        if kind == QtCore.QEvent.ChildAdded:
            child = ev.child()
            if isinstance(child, QtWidgets.QWidget):
                self._watch(child, surface)
        elif kind == QtCore.QEvent.Paint and surface not in self._pending:
            self._pending.add(surface)
            # one frame: every paint of a surface in this turn is ONE repaint
            QtCore.QTimer.singleShot(0, self._flush)
        return False

    def _flush(self) -> None:
        for surface in self._pending:
            self.paints[surface] = self.paints.get(surface, 0) + 1
        self._pending.clear()
