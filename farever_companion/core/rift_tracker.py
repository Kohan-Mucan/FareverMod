"""Rift Schedule & Active State Tracker.

Rifts spawn on an hourly schedule starting at :00 of every hour.
A 15-minute warning window opens at :45 of every hour.
A 2-minute closing window runs from :00 to :02 of every hour.
Calculates state and countdowns using local clock & POI geo data.
Integrates live Announcements for accurate out-of-range info.
"""
from __future__ import annotations

import time
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING
from ..data import names
from ..geo import pois as geo_pois

if TYPE_CHECKING:
    from .model import LiveModel

log = logging.getLogger(__name__)

@dataclass
class RiftStatus:
    state: str                 # "ACTIVE", "WARNING", "COUNTDOWN", "CLOSING"
    secs_until_start: int       # seconds until :00 start time
    secs_until_warning: int     # seconds until :45 warning time
    formatted_time: str         # human-readable timer text
    status_label: str           # clean header/badge text (e.g. "RIFT IN 14m 20s")
    rift_name: str = ""         # Specific Rift name (e.g. "Abandoned Mines")
    poi_x: float | None = None
    poi_y: float | None = None
    poi_z: float | None = None
    in_range: bool = False
    at_any_rift: bool = False


# ── LCG
MASK32 = 0xFFFFFFFF
SIGN32 = 0x80000000

def _i32(x: int) -> int:
    x &= MASK32
    return x - 0x100000000 if x & SIGN32 else x

def _u32(x: int) -> int:
    return x & MASK32

def _mul32(a: int, b: int) -> int:
    return _i32(a * b)

def _add32(a: int, b: int) -> int:
    return _i32(a + b)

def _xor32(a: int, b: int) -> int:
    return _i32(a ^ b)

def _or32(a: int, b: int) -> int:
    return _i32(a | b)

def _shl32(a: int, n: int) -> int:
    return _i32(a << n)

def _shr32(a: int, n: int) -> int:
    return a >> n

def _ushr32(a: int, n: int) -> int:
    return (_u32(a) >> n)

def _hxd_hash(n: int, seed: int | None = None) -> int:
    seed = 5381 if seed is None else seed
    n = _i32(n)
    n = _mul32(n, 3432918353)
    n = _or32(_shl32(n, 15), _ushr32(n, 17))
    n = _mul32(n, 461845907)
    seed = _xor32(seed, n)
    seed = _or32(_shl32(seed, 13), _ushr32(seed, 19))
    n = _add32(_mul32(seed, 5), 3864292196)
    n = _xor32(n, _shr32(n, 16))
    n = _mul32(n, 2246822507)
    n = _xor32(n, _shr32(n, 13))
    n = _mul32(n, 3266489909)
    n = _xor32(n, _shr32(n, 16))
    return n

# The rift entrances the hourly LCG indexes.
#
# ALL THREE COUNT. Obral Summit's `POI_Rift_Entrance_2` (Z4_Almaz_LowMountain)
# was held out of the predictor because the rift had not been seen opening
# there. The report that the last two rifts were the new zone retired that
# hold-out, so the list is three long again.
#
# THE ORDER IS DERIVED, not read out of the game - and the report fixes only
# half of it:
#
#   * Two rifts "in a row" can only share a zone where two NEIGHBOURING hours
#     land on the same LCG residue. The last three boundaries
#     (2026-12-04 08:00/09:00/10:00 UTC) all give residue 1, so the report puts
#     the Z4 gate at INDEX 1. Of the six possible orders exactly two satisfy
#     that: (E1, E2, E3) and its mirror (E3, E2, E1) - the new gate sits in the
#     middle either way, so the middle slot is evidence, not a guess.
#   * The tie-break is history. Before the Z4 gate was released the two known
#     gates predicted in the order `poi_locs` lists them, (E1 Tiocha, then E3
#     Talitha), and were not reported wrong - which is why the Z4 row was held
#     out and not the algorithm. Keeping E1 before E3 gives (E1, E2, E3), which
#     is also the entrance-id numbering.
#
# So the only doubt left is the MIRROR IMAGE (Tiocha and Talitha swapped) -
# never the middle slot.
#
# IF A RIFT LANDS ON A ZONE THIS ORDER PREDICTS WRONG, REORDER THIS ONE TUPLE
# and nothing else, by what the miss says:
#   * predicted Tiocha, saw Talitha (or the reverse): swap Entrance_1 and
#     Entrance_3, leave Entrance_2 alone.
#   * predicted the new zone and it opened elsewhere, or predicted another zone
#     and it opened at the new one: the middle slot itself is wrong, so the
#     ordering assumption needs revisiting rather than a swap.
# Every prediction reads this tuple (Entity HUD, sidebar widget, the upcoming
# list, and the Rift Predictor tool's `--next`/`--json`), the modulo follows its
# length, and the live world-event slot still overrides the prediction once the
# game announces where the rift is.
_RIFT_GATE_IDS: tuple[str, ...] = (
    "POI_Rift_Entrance_1",
    "POI_Rift_Entrance_2",
    "POI_Rift_Entrance_3",
)

_CACHED_RIFT_POIS = None
_CACHED_RIFT_GATES = None

def _get_rift_pois():
    global _CACHED_RIFT_POIS
    if _CACHED_RIFT_POIS is None:
        _CACHED_RIFT_POIS = [p for p in geo_pois.load_pois() if p.sub_kind == "rift"]
    return _CACHED_RIFT_POIS

def _rift_gates():
    """The gates the hourly LCG picks from, in `_RIFT_GATE_IDS` order.

    A gate this build's data does not carry is skipped rather than narrowing
    the modulo (a wrong count shifts every hour), and a gate the list has not
    heard of yet (a future patch's fourth entrance) still counts - it is
    appended by id so the index stays deterministic.
    """
    global _CACHED_RIFT_GATES
    if _CACHED_RIFT_GATES is None:
        by_id = {p.id: p for p in _get_rift_pois() if p.id}
        ordered = [by_id.pop(gid) for gid in _RIFT_GATE_IDS if gid in by_id]
        ordered.extend(by_id[gid] for gid in sorted(by_id))
        _CACHED_RIFT_GATES = ordered
    return _CACHED_RIFT_GATES

def predict_rift_zone_id(timestamp: float) -> str | None:
    """Predicts hourly rift zone ID using the game's exact hxd.Rand LCG algorithm."""
    import math
    boundary = int(math.floor((timestamp + 900.0) / 3600.0)) * 3600
    seed = _i32(boundary)
    seed2 = _hxd_hash(seed, None)
    if seed == 0: seed = 1
    if seed2 == 0: seed2 = 1
    
    s1 = _i32(36969 * (seed & 65535) + _shr32(seed, 16))
    s2 = _i32(18000 * (seed2 & 65535) + _shr32(seed2, 16))
    combined = _i32((s1 << 16) + s2) & 0x3FFFFFFF
    
    gates = _rift_gates()
    if not gates:
        return None
    idx = combined % len(gates)
    return gates[idx].zone or gates[idx].id


def split_rift_zone(raw: str | None) -> tuple[str, str]:
    """`(entrance_poi_id, zone_id)` from a world-event rift name.

    The live slot names the entrance POI, not the zone: `POI_Rift_Entrance_3`
    on its own, and `POI_Rift_Entrance_3@Z1_Enripit_Falls` on the builds that
    append the zone. Feeding either to the zone lookup humanized it into
    "POI Rift Entrance 3", so the HUD read "Rift · POI Rift Entrance 3
    Starting In" while the rift page (which saw the chat zone) said "Talitha
    Falls". Split the entrance id off and let the `@` zone resolve like any
    other - the entrance id is only good for matching its own POI row.
    """
    s = (raw or "").strip()
    if not s:
        return "", ""
    head, sep, tail = s.partition("@")
    if sep:
        if head.strip().upper().startswith("POI_"):
            return head.strip(), tail.strip()
        return "", s
    if s.upper().startswith("POI_"):
        return s, ""
    return "", s


class RiftTracker:
    def __init__(self, model: LiveModel | None = None):
        self.model = model
        self._was_in_rift = False

    def _resolve_rift_info(self, ann_zone_id: str | None = None) -> tuple[str, str, str, float | None, float | None, float | None, bool, bool]:
        """Resolves active Rift name and position from scene memory, chat announcements, or LCG prediction."""
        subzone = ""
        main_zone = ""
        px, py, pz = None, None, None
        in_range = False
        at_any_rift = False

        is_attached = self.model is not None and getattr(self.model, "proc", None) is not None
        if is_attached:
            try:
                pbase = self.model.player_addr
                for e in self.model.scene.elements(pbase):
                    eid = (e.elem_id or "").lower()
                    estate = (e.state or "").lower()
                    if "rift_entrance" in eid or "riftportal" in eid:
                        at_any_rift = True
                        if estate in ("pendingevent", "enabled", "active", "waiting"):
                            px, py, pz = e.x, e.y, e.z
                            in_range = True
                            break

                if not ann_zone_id:
                    live_zone = self.model.scene.get_live_worldevent_rift_zone(pbase)
                    if live_zone:
                        ann_zone_id = live_zone
            except Exception:
                pass

        ann_poi_id, ann_zone_id = split_rift_zone(ann_zone_id)

        if not ann_zone_id and not ann_poi_id:
            now_ts = time.time()
            struct_utc = time.gmtime(now_ts)
            curr_min = struct_utc.tm_min
            target_ts = now_ts + (3600 - (curr_min * 60 + struct_utc.tm_sec)) if curr_min >= 3 else now_ts
            ann_zone_id = predict_rift_zone_id(target_ts)

        def clean_name(n: str | None) -> str:
            if not n: return ""
            if n.lower().startswith("rift "):
                return n[5:].strip()
            return n

        def resolve_id(tid: str | None) -> str | None:
            if not tid: return None
            res = names.zone_name(tid)
            if res:
                return res
            for prefix in ("Z1_", "Z2_", "Z3_", "Z4_"):
                pre_tid = f"{prefix}{tid}"
                res = names.zone_name(pre_tid)
                if res:
                    return res
            return names.humanize(tid)

        resolved_name = clean_name(resolve_id(ann_zone_id)) if ann_zone_id else ""

        r_pois = _get_rift_pois()
        matched_poi = None

        if in_range and px is not None and py is not None and r_pois:
            matched_poi = min(r_pois, key=lambda p: p.dist2d(px, py))
        elif (ann_poi_id or ann_zone_id) and r_pois:
            if ann_poi_id:
                for p in r_pois:
                    if (p.id or "").lower() == ann_poi_id.lower():
                        matched_poi = p
                        break
            target = (ann_zone_id or ann_poi_id).lower()
            for p in r_pois:
                p_zone = (p.zone or "").lower()
                p_id = (p.id or "").lower()
                if target == p_zone or target in p_id:
                    matched_poi = p
                    break
            if not matched_poi:
                for p in r_pois:
                    p_zone = (p.zone or "").lower()
                    if target in p_zone or p_zone in target:
                        matched_poi = p
                        break

        if matched_poi:
            px, py, pz = matched_poi.x, matched_poi.y, matched_poi.z
            p_zone_id = matched_poi.zone
            is_krisomal = "krisomal" in (ann_zone_id or p_zone_id or "").lower()
            subzone = resolved_name or clean_name(resolve_id(p_zone_id)) or matched_poi.name or ("Outer Ruins of Tiocha" if is_krisomal else "Talitha Falls")
            subzone = clean_name(subzone)
            main_zone = "Krisomal" if is_krisomal else "Enripit"
        elif resolved_name:
            subzone = resolved_name
            res_lower = (ann_zone_id or resolved_name).lower()
            if "krisomal" in res_lower or "tiocha" in res_lower or "z2_" in res_lower:
                main_zone = "Krisomal"
            else:
                main_zone = "Enripit"
        
        return subzone, subzone, main_zone, px, py, pz, in_range, at_any_rift


    def get_status(self) -> RiftStatus:
        now_ts = time.time()
        struct_utc = time.gmtime(now_ts)
        curr_min = struct_utc.tm_min
        curr_sec = struct_utc.tm_sec
        secs_into_hour = curr_min * 60 + curr_sec
        secs_until_start = 3600 - secs_into_hour

        state_str = "CLOSING" if curr_min < 3 else ("WARNING" if curr_min >= 45 else "SCHEDULED")

        ann = None
        ann_zone = None
        is_attached = self.model is not None and getattr(self.model, "proc", None) is not None
        # Same guard as game_state._rift_of: never start the cold GameApp
        # search from this tick. The announcement poll itself locates
        # the player, which is the cold path - the background worker
        # owns it until a player is located.
        located = is_attached and getattr(self.model, "player_addr", None) is not None
        if state_str != "SCHEDULED" and located:
            ann = self.model.announcements.update()
            ann_zone = ann.zone_id if ann else None

        in_rift = False
        if is_attached:
            # Read the model live, NOT through core.game_state: this call is the
            # source the per-tick snapshot's own `rift_status()` is built from,
            # so consuming the snapshot here would close the loop.
            try:
                in_rift = self.model.is_in_rift()
            except Exception:
                in_rift = False

        if in_rift and not self._was_in_rift:
            if self.model and self.model.announcements:
                self.model.announcements.clear()
                ann = None
                ann_zone = None
        self._was_in_rift = in_rift

        if in_rift:
            rift_name, subzone, main_zone, px, py, pz, in_range, at_any_rift = self._resolve_rift_info(ann_zone)
            return RiftStatus(
                state="ACTIVE",
                secs_until_start=0,
                secs_until_warning=0,
                formatted_time="LIVE",
                status_label=subzone or "Rift",
                rift_name=subzone or "Rift",
                poi_x=px, poi_y=py, poi_z=pz,
                in_range=in_range,
                at_any_rift=at_any_rift
            )

        def _fmt_time(total_secs: int) -> str:
            m = total_secs // 60
            s = total_secs % 60
            if m > 0 and s > 0: return f"{m}m {s}s"
            elif m > 0: return f"{m}"
            else: return f"{s}s"

        rift_name, subzone, main_zone, px, py, pz, in_range, at_any_rift = self._resolve_rift_info(ann_zone)

        formatted = _fmt_time(180 - secs_into_hour) if curr_min < 3 else _fmt_time(secs_until_start)

        prefix = f"Rift · {subzone}" if subzone else "Rift"
        if state_str == "WARNING":
            status_label = f"{prefix} Starting In"
        elif state_str == "CLOSING":
            status_label = f"{prefix} Closing In"
        else:
            status_label = f"{prefix}" if subzone else "Rift out of active time"

        return RiftStatus(
            state=state_str,
            secs_until_start=secs_until_start,
            secs_until_warning=max(0, (45 * 60) - secs_into_hour),
            formatted_time=formatted,
            status_label=status_label,
            rift_name=subzone or "Rift",
            poi_x=px, poi_y=py, poi_z=pz,
            in_range=in_range,
            at_any_rift=at_any_rift
        )


# Default lead-time chime selection (minutes before the :00 spawn).
RIFT_DING_DEFAULT = (15, 10, 5, 1)


def parse_rift_ding(raw) -> list[int]:
    """Selected rift lead times (minutes) from the stored setting.

    Tolerates every shape ever written: None (default), the legacy "off" /
    "all" strings, a single "15" / "15m" string, and lists/tuples/sets of
    ints or "Nm" strings. "all" means every lead time including Live (0);
    "off" / empty disables. Unparseable input falls back to the default.
    """
    if raw is None:
        return list(RIFT_DING_DEFAULT)
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low == "off":
            return []
        if low == "all":
            return [0, 1, 5, 10, 15]
        try:
            return [int(low.replace("m", "").strip())]
        except ValueError:
            return list(RIFT_DING_DEFAULT)
    try:
        return sorted({int(str(x).replace("m", "").strip()) for x in raw})
    except (TypeError, ValueError):
        return list(RIFT_DING_DEFAULT)


def rift_summary() -> dict:
    """Standalone next-rift predictor summary. Pure clock + LCG algorithm —
    zero memory reads, works while the game is closed.

    Returns {"state", "color", "label", "zone", "status", "formatted",
             "follow_zone", "follow_in"} for the settings rift tab and the
    sidebar rift widget.
    """
    tracker = RiftTracker(None)
    st = tracker.get_status()

    # Active / Next Rift with timer combined on one line
    if st.state in ("ACTIVE", "CLOSING"):
        label = "Active Rift"
        status = "LIVE NOW" if st.state == "ACTIVE" else f"Closing in {st.formatted_time}"
        color = "#EF5350"  # Red during active / closing window
    elif st.state == "WARNING":
        label = "Next Rift"
        status = f"Starting in {st.formatted_time}"
        color = "#66BB6A"  # Green during 15m warning window
    else:
        label = "Next Rift"
        status = f"Starts in {st.formatted_time}"
        color = "#4FC3F7"  # Default Cyan

    # Following Rift (the hour after the upcoming one)
    now_ts = time.time()
    struct_utc = time.gmtime(now_ts)
    secs_into_hour = struct_utc.tm_min * 60 + struct_utc.tm_sec
    secs_until_current_window = 3600 - secs_into_hour if struct_utc.tm_min >= 3 else 0

    following_ts = now_ts + secs_until_current_window + 3600
    fol_secs = int(following_ts - now_ts)
    fol_m = fol_secs // 60
    fol_h = fol_m // 60
    fol_timer_str = f"{fol_h}h {fol_m % 60}m" if fol_h > 0 else f"{fol_m}m"

    fol_zone_raw = predict_rift_zone_id(following_ts)
    fol_name = names.zone_name(fol_zone_raw) or names.humanize(fol_zone_raw) if fol_zone_raw else "Unknown"
    if fol_name.lower().startswith("rift "):
        fol_name = fol_name[5:].strip()

    return {"state": st.state, "color": color, "label": label,
            "zone": st.rift_name or "Unknown", "status": status,
            "formatted": st.formatted_time,
            "secs_until": st.secs_until_start,
            "follow_zone": fol_name, "follow_in": fol_timer_str}


def upcoming_rifts(count: int = 9, offset: int = 0) -> list[dict]:
    """List of upcoming hourly rift events, pure clock + LCG — no memory.

    Each entry: {"ts", "zone", "clock", "in"}. `clock` is the local 12-hour
    spawn time (e.g. "2:30 PM"), `in` a relative countdown string
    (e.g. "12m" / "1h 3m"). `offset` skips N future events (e.g. offset=1 skips
    the immediate next rift already highlighted in the hero header).
    """
    import math

    now = time.time()
    # First rift boundary at or after now (rifts spawn on the :00 each hour).
    base = int(math.ceil(now / 3600.0)) * 3600
    out = []
    for i in range(offset, offset + max(0, count)):
        ts = base + i * 3600
        zid = predict_rift_zone_id(ts)
        zname = names.zone_name(zid) or names.humanize(zid) if zid else "Unknown"
        if zname.lower().startswith("rift "):
            zname = zname[5:].strip()
        delta = int(ts - now)
        m = max(0, delta) // 60
        h = m // 60
        in_str = f"{h}h {m % 60}m" if h > 0 else f"{m}m"
        # Local 12-hour clock with AM/PM (strip the leading zero from %I).
        clock = time.strftime("%I:%M %p", time.localtime(ts)).lstrip("0")
        out.append({"ts": ts, "zone": zname, "clock": clock, "in": in_str})
    return out
