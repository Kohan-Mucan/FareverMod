"""The Entity HUD's distance value carries the tracker's «/» turn cue.

Above/below is the row's own height column (`level_dz`), so the value
never repeats it; the compass needle's frame still says which way to turn,
so a row points left or right like the map's needle.

The marker is the guillemet `«` / `»`, painted as two chevron strokes.
The bundled row font (Roboto Condensed) carries no U+25xx glyph — every
other small redistributable font with them is hundreds of KB — so the row
labels list the system `theme.SYMBOL_FONT` as a family fallback instead of
shipping one. `test_ui_utils` pins the render; this file checks the text,
the colour and the marker's own fixed spot.
"""
import math

from farever_companion.ui import theme
from farever_companion.ui.nav_needle import COL_LEVEL
from farever_companion.ui.overlays.entity_rows import (
    LEVEL_LEFT, LEVEL_RIGHT, dist_text, hud_view_phi, side_bearing,
    split_marker)

HEAD = "80m"


def _cell(marker, col):
    return f'<font color="{col}">&nbsp;{marker}</font>'


def test_dist_text_keeps_the_number_then_the_turn_cue():
    assert dist_text(80.0) == HEAD
    assert dist_text(80.0, math.pi / 2) == HEAD + _cell("»", COL_LEVEL)
    assert dist_text(80.0, -math.pi / 2) == HEAD + _cell("«", COL_LEVEL)
    # above/below belongs to the height column, never to the value
    assert "▲" not in dist_text(80.0) and "▼" not in dist_text(80.0)


def test_split_marker_parts_the_number_from_the_cue():
    """The part the row parses into its own label: the number keeps the
    row's colour, the marker takes the needle's colour."""
    head, marker, col = split_marker(dist_text(80.0, math.pi / 2))
    assert (head, marker, col) == (HEAD, "»", COL_LEVEL)
    assert split_marker(dist_text(80.0, -math.pi / 2)) == (
        HEAD, "«", COL_LEVEL)
    assert split_marker(dist_text(80.0)) == (HEAD, "", "")
    assert split_marker("plain 12m") == ("plain 12m", "", "")


def test_the_digits_never_move_when_a_cue_appears():
    """The number is the same text with or without a cue — the cue has
    its own reserved spot, so nothing can push the digits."""
    right = split_marker(dist_text(80.0, math.pi / 2))[0]
    left = split_marker(dist_text(80.0, -math.pi / 2))[0]
    level = split_marker(dist_text(80.0))[0]
    assert right == left == level == HEAD


def test_the_turn_cue_takes_the_needle_level_colour():
    """The «/» takes the needle's level green, not the row's colour (which
    still paints the distance itself)."""
    assert COL_LEVEL == "#4ade80"
    assert f'color="{COL_LEVEL}"' in dist_text(80.0, math.pi / 2)


def test_the_switch_gates_the_cue():
    """Off means off: a caller that computes bearings (`side_bearing` from
    `hud_view_phi`) passes None when the switch is off, and then the row
    draws NO turn cue — a cue staying on screen after switching off reads
    as a broken switch."""
    assert dist_text(80.0, None) == HEAD
    # on: the same bearing value brings the cue back
    assert dist_text(80.0, math.pi / 2) == HEAD + _cell("»", COL_LEVEL)


def test_side_cue_turns_like_the_needle():
    """East is to the right, west to the left, ahead is nothing."""
    assert side_bearing(0.0, 0.0, 0.0, 10.0, 0.0) == math.pi / 2
    assert side_bearing(0.0, 0.0, 0.0, -10.0, 0.0) == -math.pi / 2
    assert dist_text(80.0, math.pi / 2) == HEAD + _cell("»", COL_LEVEL)
    assert dist_text(80.0, -math.pi / 2) == HEAD + _cell("«", COL_LEVEL)


def test_side_cue_stays_quiet_ahead_and_behind():
    """Dead ahead (and straight behind, where left/right flips) draws no cue,
    and a row with no bearing keeps the plain distance."""
    assert dist_text(80.0, math.radians(5.0)) == HEAD
    assert dist_text(80.0, math.pi) == HEAD
    assert dist_text(80.0, None) == HEAD
    # switch off -> no cue at all (None); a row with no position -> no
    # side cue, but that is not the switch, so the level marker survives
    assert side_bearing(None, 0.0, 0.0, 10.0, 0.0) is None
    assert side_bearing(0.0, None, 0.0, 10.0, 0.0) is not None


def test_the_row_marker_mode_gates_the_view_read():
    """One setting (`hud_row_markers`) for both HUDs: a mode that draws no
    direction returns no phi, so no row computes a bearing (and the Dungeon
    HUD follows the Entity HUD), while the one that does still reads it."""
    class _S:
        hud_row_markers = "Distance + Height"

    class _Model:
        def camera_yaw(self):
            return 0.0

        def player_heading(self):
            return None

        def view_matrix(self):
            return None

    class _Host:
        s = _S()
        model = _Model()

    host = _Host()
    assert hud_view_phi(host, None) is not None
    host.s.hud_row_markers = "Distance"
    assert hud_view_phi(host, None) is None
    host.s.hud_row_markers = "Distance + Height"
    assert hud_view_phi(host, None) is not None
    # no game attached -> no cue either
    host.model = None
    assert hud_view_phi(host, None) is None


def test_every_cue_is_a_supported_glyph():
    """The cues are the guillemets, and the system symbol font is the
    fallback the labels ask for (the paint + metrics live in
    `test_ui_utils`): the bundled row font has no U+25xx glyph."""
    assert (LEVEL_LEFT, LEVEL_RIGHT) == (" «", " »")
    for marker in (LEVEL_LEFT, LEVEL_RIGHT):
        assert marker.strip() in ("«", "»")
    # the labels really ask the system symbol font for a fallback
    assert theme.SYMBOL_FONT
    assert theme.SYMBOL_FONT in theme.QSS

