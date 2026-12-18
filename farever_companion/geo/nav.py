"""Navigation math for the compass needle (pure, headless).

Same frame conventions as the minimap: world heading is an atan2 angle
(0 = +x, CCW) and north is low world-Y. `phi` is the minimap's view rotation
(pi/2 - camera yaw when rotating with the camera, 0 = north-up).
"""
from __future__ import annotations

import math

from ..constants import CAM_YAW_SIGN, CAM_YAW_OFFSET


def view_phi(cam_yaw: float | None, heading: float | None) -> float:
    """View rotation so the look direction points up. Prefer the free-look
    camera yaw (mouse orbit); fall back to the movement heading; 0 = north-up.
    Heading is a world atan2 (0=+x, CCW) and north is -y, so facing-up is
    phi = pi/2 + heading (the north-up Y flip in the projection carries the
    sign)."""
    if cam_yaw is not None:
        return math.pi / 2 - (CAM_YAW_SIGN * cam_yaw + CAM_YAW_OFFSET)
    if heading is not None:
        return math.pi / 2 + heading
    return 0.0


# --- engine-camera projection (h3d.Camera.m, row-vector convention) --------
# The exact way the game maps world -> screen. When the matrix reads, the
# needle/ring project through it directly and none of the yaw/pitch heuristics
# below are needed.

def clip_xy(M, x: float, y: float, z: float):
    """Homogeneous clip -> (ndc_x, ndc_y, w), with NO camera-plane check.

    The one place the raw matrix indexes are read for a perspective divide.
    Callers that must still place a point past the plane (the compass track
    line to a target behind you) use this directly: with w < 0 the divide
    mirrors the point through the screen centre, so a behind point comes
    back flipped unless the caller handles the sign (see
    `clamped_target_xy`). None only when w is (near) zero - the point sits
    on the plane itself.
    """
    w = x * M[3] + y * M[7] + z * M[11] + M[15]
    if abs(w) <= 1e-6:
        return None
    cx = x * M[0] + y * M[4] + z * M[8] + M[12]
    cy = x * M[1] + y * M[5] + z * M[9] + M[13]
    return (cx / w, cy / w, w)


def project(M, x: float, y: float, z: float):
    """World point -> (ndc_x, ndc_y, w) through a 4x4 view-proj matrix given
    as a flat row-major list of 16 (heaps: p' = [x y z 1] * M). NDC is [-1,1],
    y up. None when the point is at/behind the camera plane."""
    c = clip_xy(M, x, y, z)
    if c is None or c[2] <= 1e-6:
        return None
    return c


def screen_xy(ndc_x: float, ndc_y: float, width: float, height: float):
    """NDC ([-1,1], y up) -> window pixels. The one NDC-to-screen
    conversion, so callers do not re-spell the flip formulas."""
    return ((ndc_x + 1) / 2 * width, (1 - ndc_y) / 2 * height)


def needle_xy(M, x: float, y: float, z: float, width: float, height: float):
    """Front-of-camera world point -> window pixels, or None past the
    plane. The compass needle/ring drawing point (see `project`)."""
    p = project(M, x, y, z)
    if p is None:
        return None
    return screen_xy(p[0], p[1], width, height)


def clamped_target_xy(M, x: float, y: float, z: float, width: float,
                      height: float, margin: float = 24.0):
    """World point -> window pixels clamped to the window edge, for a
    target that may sit BEHIND the camera. Front points land where they
    project; behind points (w < 0, mirrored by the divide) are flipped
    back first, so the result points the way the target lies: down-screen
    for a target behind you, left or right as it sits. None only on the
    camera plane itself (`clip_xy`). No screen-size work beyond the
    clamp - the margin is the caller's inset from each edge."""
    c = clip_xy(M, x, y, z)
    if c is None:
        return None
    nx, ny, w = c
    if w < 0:
        nx, ny = -nx, -ny
    sx, sy = screen_xy(nx, ny, width, height)
    return (min(max(sx, margin), max(margin, width - margin)),
            min(max(sy, margin), max(margin, height - margin)))


def target_on_screen(M, x: float, y: float, z: float, width: float,
                     height: float, margin: float = 24.0):
    """World point -> (screen_x, screen_y, on_screen) for an on-screen marker.

    A front point that lands inside the window keeps on_screen True and its
    exact pixel. A point behind the camera or outside the window falls back to
    `clamped_target_xy` (edge of the window, the way the target lies) with
    on_screen False. None only when the point sits on the camera plane.
    """
    p = project(M, x, y, z)
    if p is not None:
        sx, sy = screen_xy(p[0], p[1], width, height)
        if 0.0 <= sx <= width and 0.0 <= sy <= height:
            return sx, sy, True
    c = clamped_target_xy(M, x, y, z, width, height, margin)
    if c is None:
        return None
    return c[0], c[1], False


def ground_view_phi(M, px: float, py: float, pz: float) -> float | None:
    """The minimap/needle view rotation derived from the real camera matrix:
    the ground direction that maps to screen-up, via the screen-space jacobian
    of the projection around the player. Replaces the yaw-field heuristic."""
    p0 = project(M, px, py, pz)
    pe = project(M, px + 1.0, py, pz)
    pn = project(M, px, py + 1.0, pz)
    if p0 is None or pe is None or pn is None:
        return None
    # J maps world (dx, dy) -> screen ndc (du, dv)
    a, b = pe[0] - p0[0], pn[0] - p0[0]      # du/dx, du/dy
    c, d = pe[1] - p0[1], pn[1] - p0[1]      # dv/dx, dv/dy
    det = a * d - b * c
    if abs(det) < 1e-9:
        return None
    # world dir that maps to screen-up (0, +1) in ndc (y up)
    ux = -b / det
    uy = a / det
    # minimap frame: east = +x, north = -y; phi rotates that dir to the top
    alpha = math.atan2(-uy, ux)
    return math.pi / 2 - alpha


def live_view_phi(M=None, xyz=None, cam_yaw=None,
                  heading=None) -> float:
    """The live view rotation for this frame — the ONE phi call.

    Prefer the camera matrix's exact ground view (`ground_view_phi`) when the
    matrix and the player position both read; fall back to the free-look
    camera yaw / movement heading (`view_phi`). The tracker's needle, the
    minimap's rotation and the HUDs' «/» row cues all call this, instead of
    each spelling the matrix-or-fallback choice out itself — the tracker used
    to skip the matrix entirely, so its needle could turn differently from
    the map under the same camera.
    """
    phi = None
    if M is not None and xyz is not None and None not in xyz:
        phi = ground_view_phi(M, *xyz)
    if phi is not None:
        return phi
    return view_phi(cam_yaw, heading)


GROUND_SQUASH_DEFAULT = 0.55    # when the camera pitch can't be read
GROUND_SQUASH_MIN = 0.20        # never collapse to a line near the horizon
GROUND_SQUASH_MAX = 0.98


def ground_squash(pitch: float | None) -> float:
    """Ground-plane foreshortening from the camera tilt: looking straight down
    (|pitch| = pi/2) shows the ground as a circle (1.0), level with the horizon
    flattens it to ~0. |sin| keeps either sign convention correct."""
    if pitch is None:
        return GROUND_SQUASH_DEFAULT
    return max(GROUND_SQUASH_MIN, min(GROUND_SQUASH_MAX, abs(math.sin(pitch))))


def needle_angle(px: float, py: float, tx: float, ty: float, phi: float) -> float:
    """Screen angle (radians, clockwise from up) from the player at (px, py)
    toward the target at (tx, ty), in the rotated view frame: 0 = walk forward
    (target dead ahead), pi/2 = target to the right."""
    dx = tx - px
    dy = py - ty                      # north-up: low world-Y = up
    c, s = math.cos(phi), math.sin(phi)
    rx = dx * c - dy * s
    ry = dx * s + dy * c
    return math.atan2(rx, ry)
