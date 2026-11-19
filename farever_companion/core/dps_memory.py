"""Memory-only capture: Option 3.

Reads the game's damage floaty numbers straight out of the process. No DLL, no
injection, nothing written into the game folder — it polls the ``DamageDisplay``
objects and decodes them, which means it is both slower and offset-sensitive.

That is exactly why it lives apart from the combat bridge in ``dps_bridge.py``:
a game update that moves a field offset must only ever touch *this* file. The
bridge (Options 1 & 2) shares none of this code.

Flow: locate the ``DamageDisplay`` / ``DamageResult`` types, map a range cluster
of live instances, then poll the cluster. ``poll()`` cannot decode a single
event until both of those are done, so this module drives the calibration itself
on the ``DERIVE_*`` cadences — full-process scans stay throttled, in-fight
re-maps follow pool page rotation.

This module stores no events: decoded events go to the ``emit`` callback the
coordinator passed in, and the coordinator owns the ring.

How the Dec-2026 game build broke this path (verified 2026-12-05 by diffing
V0.3.9 ``95b1aafd`` against HEAD - the cadences below did NOT regress):

* Payloads changed shape. Oct builds carried ``st.skill.DamageResult`` with a
  real skill object per hit, so every row decoded its exact name natively.
  The Dec build carries ``DamageInfo`` instead (see ``INFO_CLASS`` in
  ``damage.py``): the skill slot is null on real hits, there is no
  source/caster slot, and targets are server numeric IDs, not scene
  addresses (translated per batch in ``dps_tracker_tick``). Consequence:
  native names are gone - rows decode "?" and only the running-skill /
  window-match fallback names them, so fast rotations lump under one skill.
* Structs grew. ``UNIT_BLOCK`` 0x500 -> 0x530 (plus findex/anchor shifts the
  same season - see ``offsets_history.json``). A stale stride walks every
  unit off by 0x30 per index, so the locator never finds the hero and the
  fallback goes blind ("no hero addr") while the scene reads fine.
* The first poll after a (re-)anchor emits the pool's backlog in one batch -
  by design (``test_locate_and_poll_decode`` and
  ``test_forced_rehunt_is_one_shot`` pin it). It reads as one 0-duration
  burst; do NOT "fix" it by dropping that poll, and never divide by a
  just-opened clock (session ``duration`` is event-anchored and reads 0.0
  there on purpose).
* Unchanged since V0.3.9, byte for byte: the POLL_* and DERIVE_* cadences
  above. Slowness is floatie render lag plus the locate backoff on a cold
  start, not a timing regression - do not chase it in the cadences.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from .damage import FORCE_WIDE_TTL_S, DamageReader
from .hl import Hl
from .proc import ProcError

log = logging.getLogger(__name__)

# Poll cadence.
POLL_IN_COMBAT = 0.08       # s between polls while events flow
POLL_IDLE = 0.5             # s between polls in a lull

# Calibration cadences (how often the reader is allowed to re-derive).
DERIVE_LULL_S = 45          # re-derive cadence when nothing anchors
DERIVE_HEALTHY_S = 300      # re-derive cadence while events decode
DERIVE_STALE_S = 8          # re-derive cadence while displays sit undecoded
DERIVE_FIRST_S = 4          # first probe cadence before the first event ever
DERIVE_FAIL_MAX_S = 60      # blind-locate backoff cap (each failure doubles it)
DERIVE_SILENCE_S = 0.3      # silent this long -> map ran out of pages
DERIVE_HOT_S = 1.0          # in-fight re-map cadence (fresh pool page per hit)
DERIVE_HOT_WINDOW_S = 6.0   # still "in combat" this long after last event

# An idle-but-mapped reader reports "silent" instead of "live".
SILENT_AFTER_S = 5.0

START_SETTLE_S = 0.5        # let the app finish attaching before the first read


class MemorySource:
    """Option 3: the in-process damage-number scanner.

    Strictly DLL-free: this engine never imports, probes, or consults the
    combat bridge. ``emit`` is the coordinator's batch sink. ``hero_hint``
    returns the local hero address (owned by the tracker) so decoded hits on
    you flag as incoming; ``combat_hint`` returns True while the tracker
    considers a fight live (boss or dummy engaged), so re-derivation keeps
    its combat cadence even when the reader has gone deaf mid-fight — see
    _calibrate. ``active`` returns True while Option 3 is the selected
    capture (a coordinator-owned enabled flag, not DLL state — the loop
    parks itself otherwise, so switching to a bridge option never leaves
    two engines live).

    Exactly-one-engine-live is enforced by the coordinator
    (``dps_source.py`` starts/stops engines on mode switch); this loop
    never yields to a DLL stream.
    """

    def __init__(self, proc, emit: Callable[[list], None],
                 log_line: Callable[[str], None] | None = None,
                 type_hint: str | None = None,
                 result_type_hint: str | None = None,
                 hero_hint: Callable[[], int | None] | None = None,
                 combat_hint: Callable[[], bool] | None = None,
                 active: Callable[[], bool] | None = None,
                 **_legacy):
        self.proc = proc
        self.log_line = log_line
        self._emit = emit
        self._hero_hint = hero_hint
        self._combat_hint = combat_hint
        self._active = active

        self._stop = False
        self._started = False
        self._thread: threading.Thread | None = None
        self._redrive = False
        self._force_wide = ""   # pending forced re-hunt reason ("" = none)
        # Blind-window observability: monotonic timestamp + reason of the
        # earliest pending forced re-hunt request. When the wide sweep finally
        # runs, the elapsed time is the latency the user experienced as a
        # blank meter — logged once as `pool re-anchored in Xs (why)`.
        self._rehunt_requested_at = 0.0
        self._rehunt_why = ""

        self.reader: DamageReader | None = None
        self._type_hint = type_hint
        self._result_type_hint = result_type_hint

        # locate progress for the UI status line
        self._locate_attempts = 0
        # consecutive failed type locates (widens the next probe's wait)
        self._locate_fails = 0
        self._locate_running = False
        self._locate_started = 0.0
        self._damage_locate_done = False

        # stage timings
        self._started_at = 0.0
        self.calib_s = 0.0        # both type locates done
        self.map_s = 0.0          # first successful map duration
        self.map_started = 0.0    # monotonic while a map is in flight

        # last poll
        self._last_batch_n = 0
        self._last_event_ts = 0.0

        # Scanner-proven fallback (live 2026-12-05). Read-only.
        self._skill_slots = []
        self._slots_hero = 0
        self._slots_ts = 0.0
        self._fallback_hp = None

    # --- diagnostics --------------------------------------------------------
    def _emit_log(self, msg: str) -> None:
        log.info("[dps-memory] %s", msg)
        cb = self.log_line
        if cb is not None:
            try:
                cb(msg)
            except Exception:
                pass

    # --- scanner-proven skill/heal fallback ---------------------------------
    # Live 2026-12-05 (Skill_Name_Test, fighting a mob): the payload's own
    # skill slot is null on real hits, so every row reads "?" -> "Unknown".
    # The name lives on the caster: ent.Hero holds st.skill.* objects whose
    # BaseSkill.kind is the name and startTime/stopTime is the active window.
    # Slots are resolved once per hero (reflection); each poll then reads only
    # the two f64 windows. Heals that spawn no floatie (lifesteal, Prayer
    # procs) are caught as hero HP gains while a skill runs. Read-only memory;
    # no hook, no DLL, no native changes.
    # Scanner follow-ups (Skill_Name_Test, Farever/Offsets/skill_name_scan.py)
    # documented here, deliberately NOT coded (all too slow for the hot loop):
    # - Class skills can live off the loadout/player object, not ent.Hero:
    #   roots hero.loadout + hero.player swept 0x0..0x800 for st.skill.* with
    #   the same kind/start/stop read. Cut: full sweep per resolve hitches.
    # - st.skill.HitData.baseSkill.kind (baseSkill @0x8 -> kind String @0xb8)
    #   is the DLL's own name source and survives null payload skills, but
    #   finding live HitData needs a heap-wide qword hunt. Cut: too slow.
    # - UI naming: the game shows Judgment for Priest_Prayer_Life (skill
    #   desc: DivineIntervention freely activates Prayer: Life). Kept as the
    #   internal kind on purpose; no UI rename coded.
    _SKILL_HOLDER_FIELDS = ("attackSkills", "weaponSkills", "secondarySkill",
                            "attackComboSkill", "dashSkill", "queuedSkill",
                            "skillSlots", "skills", "tmpSkills",
                            "specialization")

    @staticmethod
    def _mem_u64(proc, addr):
        try:
            raw = proc.try_read(addr, 8)
        except Exception:
            return 0
        if not raw or len(raw) != 8:
            return 0
        return int.from_bytes(raw, "little")

    def _slots_ensure(self, dr):
        hero = getattr(dr, "my_hero", None)
        if not hero:
            return 0
        now = time.monotonic()
        if (hero == getattr(self, "_slots_hero", 0)
                and now - getattr(self, "_slots_ts", 0.0) < 60.0
                and getattr(self, "_skill_slots", None)):
            return hero
        slots = []
        try:
            hl = dr.hl
            proc = dr.proc
            htp = hl.ptr(hero)
            if not htp:
                return 0
            seen = set()
            for fname in self._SKILL_HOLDER_FIELDS:
                try:
                    off = hl.field_offset(htp, fname)
                except Exception:
                    off = 0
                if not off:
                    continue
                val = self._mem_u64(proc, hero + off)
                if not val:
                    continue
                try:
                    cls = hl.class_of(val) or ""
                except Exception:
                    cls = ""
                objs = []
                if cls.startswith("hl.types.Array"):
                    try:
                        length = hl.i32(val + 8)
                        data = hl.u64(val + 0x10)
                    except Exception:
                        length, data = 0, 0
                    if data and 0 < length < 64:
                        for i in range(length):
                            elem = self._mem_u64(proc, data + 0x18 + i * 8)
                            if elem:
                                objs.append(elem)
                elif cls:
                    objs.append(val)
                for obj in objs:
                    try:
                        ocls = hl.class_of(obj) or ""
                    except Exception:
                        ocls = ""
                    cands = [obj] if ocls.startswith("st.skill.") else []
                    if not cands:
                        try:
                            for soff in range(0, 0x200, 8):
                                sv = self._mem_u64(proc, obj + soff)
                                if not sv or sv in seen:
                                    continue
                                try:
                                    scls = hl.class_of(sv) or ""
                                except Exception:
                                    continue
                                if scls.startswith("st.skill."):
                                    cands.append(sv)
                        except Exception:
                            pass
                    for cand in cands:
                        if cand in seen:
                            continue
                        try:
                            stp = hl.ptr(cand)
                            kind = dr._string_at(cand, hl.field_offset(stp, "kind")) or ""
                            s_off = hl.field_offset(stp, "startTime") or 0
                            e_off = hl.field_offset(stp, "stopTime") or 0
                        except Exception:
                            continue
                        if kind:
                            seen.add(cand)
                            slots.append((cand, kind, s_off, e_off))
            # No blind hero sweep: holder fields only. The 0x700 walk
            # (224 pointers x class_of + reflection per hit) was the hitch;
            # every live skill hangs under a named holder field.
            self._skill_slots = slots
            self._slots_hero = hero
            self._slots_ts = now
        except Exception:
            pass
        return hero

    def _fallback_windows(self, dr):
        """[(kind, start, stop)] for every resolved skill slot. stop == 0.0
        means still running. One reader for the pick and the per-hit match
        below, so a poll does the 2-f64 slot reads once."""
        import struct as _struct

        out = []
        try:
            proc = dr.proc
            for obj, kind, s_off, e_off in (getattr(self, "_skill_slots", None) or []):
                try:
                    start = stop = 0.0
                    if s_off:
                        raw = proc.try_read(obj + s_off, 8)
                        if raw and len(raw) == 8:
                            start = _struct.unpack("<d", raw)[0]
                    if e_off:
                        raw = proc.try_read(obj + e_off, 8)
                        if raw and len(raw) == 8:
                            stop = _struct.unpack("<d", raw)[0]
                except Exception:
                    continue
                if not start or start <= 0:
                    continue
                out.append((kind, start, stop))
        except Exception:
            pass
        return out

    @staticmethod
    def _fallback_pick(windows):
        """The running skill (latest start), else the latest finished one."""
        running = ""
        running_start = 0.0
        best = ""
        best_start = 0.0
        try:
            for kind, start, stop in windows or ():
                if stop == 0.0:
                    if start > running_start:
                        running_start = start
                        running = kind
                elif start > best_start:
                    best_start = start
                    best = kind
        except Exception:
            pass
        return running or best

    @staticmethod
    def _fallback_clock_ok(windows):
        """True when skill windows read as wall-clock (matchable to hit times).

        Engine-uptime windows (small floats) can never hold a wall-clock hit
        time, so matching stays OFF there and every row keeps the running
        skill exactly as before. A skill used within the last hour proves the
        clock; anything older or stranger degrades to the old behavior, never
        to a wrong name."""
        try:
            now = time.time()
        except Exception:
            return False
        try:
            for _, start, _ in windows or ():
                if start > 1e9 and now - 3600.0 <= start <= now + 60.0:
                    return True
        except Exception:
            pass
        return False

    @staticmethod
    def _fallback_skill_for(windows, t, cur):
        """The skill whose window holds hit time t, else the running skill.

        Fixes the batch lump: a hit decoded late (floatie lag) while the next
        skill already runs no longer takes the new skill's name. No window
        holds t (instant skill, lag past its stop) -> cur, the old behavior.
        Latest start wins when windows overlap."""
        try:
            tt = float(t or 0.0)
        except Exception:
            return cur
        if tt <= 0.0:
            return cur
        pick = ""
        pick_start = 0.0
        try:
            for kind, start, stop in windows or ():
                if not start or start <= 0.0 or start > tt:
                    continue
                if stop and tt > stop:
                    continue
                if start >= pick_start:
                    pick_start = start
                    pick = kind
        except Exception:
            pass
        return pick or cur

    def _fallback_active(self, dr):
        try:
            return self._fallback_pick(self._fallback_windows(dr))
        except Exception:
            return ""

    def _fallback_hero_hp(self, dr, hero):
        import struct as _struct

        try:
            from ..constants import OFF_HEALTH, OFF_UATTR
        except Exception:
            OFF_UATTR, OFF_HEALTH = 0x3E0, 0xF0
        try:
            ua = self._mem_u64(dr.proc, hero + OFF_UATTR)
            if not ua:
                return None
            raw = dr.proc.try_read(ua + OFF_HEALTH, 8)
        except Exception:
            return None
        if not raw or len(raw) != 8:
            return None
        try:
            val = _struct.unpack("<d", raw)[0]
        except Exception:
            return None
        if val != val or abs(val) > 1e9:
            return None
        return val

    def _apply_skill_fallback(self, dr, evs):
        # Best-effort names for "?" events (live: the payload's own skill
        # slot is null on real hits). Outgoing "?" hits take the running
        # skill; heals with no floatie are synthesized from hero HP gains
        # while a skill runs. Approximation: a floatie decoded now belongs
        # to a skill cast a moment earlier, so rows are best-effort, not
        # exact -- exact per-hit names need the DLL path. This runs on the
        # Option 3 memory loop only. Read-only memory; no hook/DLL changes.
        try:
            hero = getattr(dr, "my_hero", None)
        except Exception:
            hero = None
        try:
            hp = self._fallback_hero_hp(dr, hero) if hero else None
        except Exception:
            hp = None
        prev = getattr(self, "_fallback_hp", None)
        if hp is not None:
            try:
                self._fallback_hp = hp
            except Exception:
                pass
        gained = (hp is not None and prev is not None and 0.5 <= hp - prev <= 1e6)
        needs_name = False
        if evs:
            for ev in evs:
                try:
                    sk = getattr(ev, "skill", "?") or "?"
                    if sk in ("?", "") and not getattr(ev, "incoming", False):
                        needs_name = True
                        break
                except Exception:
                    pass
        if not (needs_name or gained):
            # Hot path: 2 HP reads, nothing else.
            return evs
        try:
            self._slots_ensure(dr)
        except Exception:
            pass
        try:
            windows = self._fallback_windows(dr)
        except Exception:
            windows = []
        try:
            cur = self._fallback_pick(windows)
        except Exception:
            cur = ""
        wall_ok = self._fallback_clock_ok(windows)
        n_slots = len(getattr(self, "_skill_slots", None) or [])
        if not cur:
            if needs_name:
                self._fallback_diag(hero, n_slots, cur, 0)
            return evs
        floatie_heal = False
        stamped = 0
        if evs:
            for ev in evs:
                try:
                    if getattr(ev, "kind", "") == "heal":
                        # A heal WITH a floatie already decoded above: the HP
                        # gain is the same heal landing, not a second one.
                        # Floatie wins; HP-diff only covers heals that
                        # spawned no floatie at all.
                        floatie_heal = True
                    sk = getattr(ev, "skill", "?") or "?"
                    if sk in ("?", "") and not getattr(ev, "incoming", False):
                        if wall_ok:
                            try:
                                ev.skill = self._fallback_skill_for(
                                    windows, getattr(ev, "t", 0.0) or 0.0, cur)
                            except Exception:
                                ev.skill = cur
                        else:
                            ev.skill = cur
                        stamped += 1
                except Exception:
                    pass
        if needs_name:
            self._fallback_diag(hero, n_slots, cur, stamped)
        if not gained or floatie_heal:
            return evs
        try:
            from .damage_events import DamageEvent, K_HEAL

            evs.append(DamageEvent(amount=hp - prev, skill=cur, kind=K_HEAL,
                                   source_addr=hero or 0, target_addr=hero or 0,
                                   incoming=False, t=time.time()))
        except Exception:
            pass
        return evs

    def _fallback_diag(self, hero, n_slots, cur, stamped):
        # Why-no-name line for the "?" fallback, throttled: a blind run
        # otherwise looks exactly like a working idle one. Callsites gate
        # on needs_name (an outgoing "?" exists), so a line here always
        # means rows wanted a name. Read-only observability; stamps nothing.
        try:
            now_m = time.monotonic()
            if stamped > 0:
                if getattr(self, "_fallback_diag_live", False):
                    return
                self._fallback_diag_live = True
                self._fallback_diag_ts = now_m
                self._emit_log(
                    f"skill fallback live: {n_slots} slots, stamped {stamped}")
                return
            last = getattr(self, "_fallback_diag_ts", 0.0)
            if now_m - last < 15.0:
                return
            if not hero:
                reason = "no hero addr (tracker has not located you?)"
            elif n_slots == 0:
                reason = "hero set but 0 skill slots resolved"
            else:
                reason = f"{n_slots} slots but no running-skill window"
            self._fallback_diag_ts = now_m
            self._emit_log(f"skill fallback blind: {reason}")
        except Exception:
            pass

    # --- lifecycle ----------------------------------------------------------
    def start(self) -> None:
        # Restartable on purpose: the coordinator keeps exactly one engine
        # live, so switching capture modes stops this poller and starts it
        # again later. A live thread means already started.
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop = False
        self._started = True
        self._started_at = time.monotonic()
        self._emit_log("Memory scanner started (Option 3)")
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="dps-memory-poller")
        self._thread.start()

    def stop(self) -> None:
        self._stop = True
        self._redrive = True
        t = self._thread
        if t is not None:
            try:
                t.join(timeout=2.0)
            except Exception:
                pass
        self._thread = None

    def recalibrate(self) -> None:
        """Re-map the range cluster on the next loop pass."""
        self._redrive = True
        # New evidence (zone change, mode switch): retry the locate at the
        # base cadence instead of waiting out the blind backoff.
        self._locate_fails = 0

    def force_wide_rehunt(self, why: str = "") -> None:
        """Arm a blind rescue on the reader, bypassing the wide-sweep gate.
        Applied by the loop within one poll pass so a zone change re-anchors
        the cluster immediately instead of after the gate.

        The rescue keeps retrying while its sweeps find only objects the
        reader already holds (a zone-in sweep has no pool to find yet), and
        the request-to-anchor latency is logged to the Activity Log once a
        sweep actually re-anchors (`pool re-anchored in Xs (why)`) or the
        retries give up (`pool re-anchor FAILED after Xs (why)`), so a future
        blind window is visible instead of silent.
        """
        self._force_wide = why or "forced"
        # The pool moved, so a blind type locate deserves a fresh attempt.
        self._locate_fails = 0
        if self._rehunt_requested_at <= 0.0:
            self._rehunt_requested_at = time.monotonic()
        self._rehunt_why = self._force_wide

    @property
    def started(self) -> bool:
        return self._started

    def set_type_hint(self, hint: str) -> None:
        """Seed the DamageDisplay type pointer (ignored once live)."""
        hint = (hint or "").strip()
        if hint:
            self._type_hint = hint
            # A new hint is new evidence: probe at the base cadence again.
            self._locate_fails = 0
            dr = self.reader
            if dr is not None and dr._type_ptr is None:
                dr._type_hint = hint

    def set_result_type_hint(self, hint: str) -> None:
        """Seed the DamageResult type pointer (ignored once live)."""
        hint = (hint or "").strip()
        if hint:
            self._result_type_hint = hint
            dr = self.reader
            if dr is not None and dr._result_type_ptr is None:
                dr._result_type_hint = hint

    # --- reader -------------------------------------------------------------
    def ensure_reader(self) -> DamageReader:
        if self.reader is None:
            # Dedicated Hl: the bg poller's caches must not race the UI thread's.
            self.reader = DamageReader(self.proc, Hl(self.proc),
                                       type_hint=self._type_hint,
                                       result_type_hint=self._result_type_hint)
            # Cold Option 3 startup never launches the whole-process type
            # sweep. It becomes eligible when the poller reports a live fight.
            self.reader._allow_wide_type_scan = False
            self.reader._allow_wide_memory_scan = True
            self.reader._incremental_wide_scan = True
        return self.reader

    def located_pointers(self) -> tuple[int | None, int | None]:
        """(DamageDisplay type ptr, DamageResult type ptr); (None, None) until located."""
        dr = self.reader
        if dr is None:
            return None, None
        tp = getattr(dr, "type_ptr", None)
        if tp is None:
            tp = getattr(dr, "_type_ptr", None)
        return tp, getattr(dr, "_result_type_ptr", None)

    def diagnostics(self) -> dict:
        """Per-poll drop diagnostics from the reader (read by the UI)."""
        dr = self.reader
        if dr is not None:
            return dict(dr._diag)
        return {}

    # --- status -------------------------------------------------------------
    def status(self) -> str:
        """One of: noscan | off | locating | mapping | live | silent."""
        if not getattr(self.proc, "has_scan", True):
            return "noscan"
        if not self._started:
            return "off"
        dr = self.reader
        if dr is None or getattr(dr, "_type_ptr", None) is None:
            return "locating"
        if not getattr(dr, "_ranges_ready", False):
            return "mapping"
        if self._last_event_ts > 0.0 and \
                (time.monotonic() - self._last_event_ts) < SILENT_AFTER_S:
            return "live"
        return "silent"

    def locate_progress(self) -> str:
        """Type-locate status for the status line ("" while not locating)."""
        if not self._locate_running:
            return ""
        el = time.monotonic() - self._locate_started
        combat = self.combat_progress()
        prog = f"scan {self._locate_attempts + 1} · {el:.0f}s"
        return f"{prog} · {combat}" if combat else prog

    def combat_progress(self) -> str:
        """The game's OWN combat readout, beside the locate attempt.

        Live 2026-12-04: the in-game combat icon was ON while this reader sat
        at `locating`, so the question is whether combat ever reaches it or
        the PLAYER is not located at all (in which case
        `PlayerLocator.combat_state()` returns None and the wide sweep can
        never be allowed). Three answers, one token each:

          * `fight=on id=1234`  - the hero's `isInCombat` (0x2B0) and
            `combatId` (0x2D8) both read, so combat IS reaching the reader;
          * `fight=off id=0`    - read fine, the game itself says no fight
            (the icon and the meter disagree);
          * `hero=none`         - no located player, so `combat_state()` is
            None and no gate below can open.
        """
        from ..constants import OFF_HERO_ISCOMBAT, OFF_HERO_COMBAT_ID
        dr = self.reader
        hero = getattr(dr, "my_hero", None) if dr is not None else None
        if not hero:
            return "hero=none"
        try:
            on_raw = self.proc.try_read(hero + OFF_HERO_ISCOMBAT, 1)
            id_raw = self.proc.try_read(hero + OFF_HERO_COMBAT_ID, 4)
        except Exception:
            # A diagnostic must never be able to break the poll loop: any
            # read failure (ProcError included) reads as "unreadable".
            return "hero=unreadable"
        if on_raw is None or id_raw is None:
            return "hero=unreadable"
        on = bool(on_raw[0])
        ident = int.from_bytes(id_raw, "little", signed=True)
        return f"fight={'on' if on else 'off'} id={ident}"

    @property
    def damage_stale(self) -> bool:
        """Displays found but nothing decoded (stale offsets, not a quiet fight)."""
        d = self.diagnostics()
        return bool(d.get("displays") and not d.get("ok"))

    def had_events(self, window_s: float = SILENT_AFTER_S) -> bool:
        return self._last_event_ts > 0.0 and \
            (time.monotonic() - self._last_event_ts) < window_s

    @property
    def last_batch_n(self) -> int:
        """Displays decoded on the most recent poll."""
        return self._last_batch_n

    @property
    def mapping(self) -> bool:
        """True while the first range map is in flight."""
        return self.map_started > 0.0 and self.map_s <= 0.0

    # --- background loop ----------------------------------------------------
    def _refresh_timed(self, dr) -> int:
        """refresh_ranges() with the first-map duration recorded.

        Also closes the forced-re-hunt blind-window measurement: the reader's
        `_last_full_derive` advancing means the whole-RW sweep actually ran
        this pass, so the pending request's age is the re-anchor latency.
        """
        pre_derive = getattr(dr, "_last_full_derive", 0.0)
        self.map_started = time.monotonic()
        try:
            n = dr.refresh_ranges()
        finally:
            if self.map_s <= 0.0 and getattr(dr, "_ranges_ready", False):
                self.map_s = time.monotonic() - self.map_started
            self.map_started = 0.0
            post_derive = getattr(dr, "_last_full_derive", 0.0)
            if self._rehunt_requested_at > 0.0:
                now_m = time.monotonic()
                found = getattr(dr, "_last_sweep_hits", -1)
                armed_now = getattr(dr, "_force_wide_until", 0.0) > now_m
                age = now_m - self._rehunt_requested_at
                why = self._rehunt_why or "forced"
                # Only a sweep that FOUND displays is a re-anchor: a zone-in
                # sweep comes up empty whenever the new zone's pool does not
                # exist yet (a floaty is only created once something is hit),
                # and the rescue now retries -- claiming success on an empty
                # retry would report a recovery that never happened.
                if post_derive > pre_derive and found > 0:
                    self._emit_log(f"pool re-anchored in {age:.1f}s ({why})")
                    self._rehunt_requested_at = 0.0
                    self._rehunt_why = ""
                elif not armed_now and age > FORCE_WIDE_TTL_S:
                    # The rescue gave up (retry window closed) without ever
                    # anchoring: surface the blind window instead of the
                    # silence that made the 2026-09-19 dungeon pull invisible.
                    self._emit_log(f"pool re-anchor FAILED after {age:.1f}s "
                                   f"({why}) -- no displays found")
                    self._rehunt_requested_at = 0.0
                    self._rehunt_why = ""
        return n

    def _calibrate(self, dr, last_derive: float, now: float) -> float:
        """Drive type-locate + range-map on the DERIVE_* cadences; new last_derive."""
        try:
            _ddiag = dr._diag if isinstance(dr._diag, dict) else {}
        except Exception:
            _ddiag = {}
        stale = bool(_ddiag.get("displays") and not _ddiag.get("ok"))
        hot = ((now - self._last_event_ts) < DERIVE_HOT_WINDOW_S
               or (self._combat_hint is not None and self._combat_hint()))
        tp = dr._type_ptr
        if self._redrive:
            self._redrive = False
            last_derive = 0.0
        if tp is None or dr._result_type_ptr is None:
            if not self._locate_running:
                self._locate_running = True
                self._locate_started = now
            first = not self._damage_locate_done
            if first:
                # A blind locate backs off: every failed probe doubles the
                # next wait (4, 8, 16, 32, 60 s, capped), so a build whose
                # type the hunt cannot resolve stops re-running it every
                # probe. That flat 4 s retry is what filled the log with
                # "type NOT found this pass" and hitched the game.
                cadence = min(DERIVE_FAIL_MAX_S,
                              DERIVE_FIRST_S * (2 ** min(self._locate_fails, 8)))
            else:
                cadence = DERIVE_HOT_S if hot else DERIVE_LULL_S
            if now - last_derive >= cadence:
                last_derive = now
                self._locate_attempts += 1
                if tp is None:
                    dr.find_type()
                    tp = dr._type_ptr
                if tp is not None and dr._result_type_ptr is None:
                    dr.find_result_type()
                if tp is not None and dr._heal_type_ptr is None:
                    dr.find_heal_type()
                if dr._type_ptr is not None and dr._result_type_ptr is not None:
                    self._locate_running = False
                    self._damage_locate_done = True
                    self._locate_fails = 0
                    if self.calib_s <= 0.0 and self._started_at:
                        self.calib_s = now - self._started_at
                    # Map on the next tick: otherwise the fresh locate waits out
                    # the quiet LULL cadence (up to 45 s) before the first range
                    # map, which reads as "damage takes ages to show" cold.
                    last_derive = 0.0
                elif dr._type_ptr is None:
                    # The type itself is still unknown: back the next probe
                    # off. A missing RESULT type alone keeps the base
                    # cadence, because the type hunt is the expensive half.
                    self._locate_fails = min(self._locate_fails + 1, 16)
        elif not dr._ranges_ready:
            self._locate_running = False
            cadence = DERIVE_HOT_S if hot else (DERIVE_STALE_S if stale else DERIVE_LULL_S)
            if now - last_derive >= cadence:
                last_derive = now
                self._refresh_timed(dr)
        else:
            self._locate_running = False
            cadence = DERIVE_HOT_S if hot else DERIVE_HEALTHY_S
            if now - last_derive >= cadence:
                last_derive = now
                self._refresh_timed(dr)
        return last_derive

    def _apply_forced_rehunt(self, dr) -> None:
        """Consume a pending forced re-hunt onto the reader (loop step)."""
        if not self._force_wide:
            return
        why = self._force_wide
        self._force_wide = ""
        try:
            dr.force_wide_rehunt(why)
        except Exception:
            pass

    def _rehunt_now_if_armed(self, dr) -> None:
        """An armed re-hunt must not wait out the derive scheduler.

        The reader's arm only bypasses the sweep's INTERNAL rate gate; the
        scheduler in ``_calibrate`` decides when a sweep runs at all, and a
        reader whose ranges still look ready sits on the HEALTHY cadence —
        up to 300 s when the combat hint is off (trash pulls before boss
        engage). Live 2026-09-19: zone-in re-anchored only when some cadence
        happened to fire, so outgoing damage lagged 10 s+ into a pull while
        taken estimates (which need no reader) still showed — exactly the
        'dmg taken fast, dmg/skills slow' report. When the arm is live and
        the reader has its types located, sweep in THIS pass.

        A successful sweep consumes the arm, so this cannot loop. A sweep that
        finds nothing leaves the rescue armed, and `rescue_sweep_due()` is
        what keeps that from re-sweeping every pass: it stays false until the
        backed-off retry interval has elapsed.
        """
        try:
            due = getattr(dr, "rescue_sweep_due", None)
            armed = (bool(due()) if callable(due)
                     else getattr(dr, "_force_wide_until", 0.0) > time.monotonic())
        except Exception:
            return
        if armed and getattr(dr, "_type_ptr", None) is not None:
            try:
                self._refresh_timed(dr)
            except Exception:
                pass

    def _loop(self) -> None:
        """Poll the damage-number cluster while Option 3 owns the capture.

        DLL-free by construction: a leftover mapped DLL is the bridge's
        problem (it is stopped while this loop runs), so this loop never
        checks for, or yields to, a DLL stream.
        """
        time.sleep(START_SETTLE_S)
        dr = None
        last_derive = 0.0
        while not self._stop:
            # Only one capture may be live: park unless Option 3 is selected.
            if self._active is not None:
                try:
                    if not self._active():
                        time.sleep(1.0)
                        continue
                except Exception:
                    pass

            if dr is None:
                try:
                    dr = self.ensure_reader()
                except Exception as e:
                    log.debug("[dps-memory] Failed to initialize DamageReader: %s", e)
                    time.sleep(1.0)
                    continue

            # Pending forced re-hunt (zone change): arm the reader's one-shot
            # wide sweep so the very next derive re-anchors past the rate gate.
            self._apply_forced_rehunt(dr)

            # An armed re-hunt must not wait out the 8-45 s derive scheduler
            # (live 2026-09-19: zone-in + a maintenance derive minutes earlier
            # = the whole first pull's outgoing damage invisible while taken
            # estimates, which need no reader, still showed). Fire it NOW.
            self._rehunt_now_if_armed(dr)

            # Local-hero addr (tracker-owned) so decoded hits on you flag incoming.
            if self._hero_hint is not None:
                try:
                    new_hero = self._hero_hint()
                except Exception:
                    new_hero = None
                try:
                    if new_hero and new_hero != getattr(dr, "my_hero", None):
                        # New evidence (the player just located): the hero's
                        # type anchors the table hunt, so retry the locate at
                        # the base cadence instead of waiting out the blind
                        # backoff - which reads as "no data for 30 s" cold.
                        self._locate_fails = 0
                    dr.my_hero = new_hero
                except Exception:
                    pass

            # The tracker's fight state, so a COLD reader mid-fight rescues on
            # the short blind cadence instead of waiting out the 120 s
            # maintenance gate (same `note_combat` signal that already keeps
            # the derive cadence alive mid-fight).
            if self._combat_hint is not None:
                try:
                    dr.in_combat = bool(self._combat_hint())
                except Exception:
                    pass

            try:
                last_derive = self._calibrate(dr, last_derive, time.monotonic())
            except (ProcError, OSError):
                pass
            except Exception as e:
                log.debug("[dps-memory] Derive exception: %s", e)

            try:
                evs = dr.poll()
            except (ProcError, OSError):
                evs = []
            except Exception as e:
                log.debug("[dps-memory] Poll exception: %s", e)
                evs = []

            try:
                evs = self._apply_skill_fallback(dr, evs)
            except Exception:
                pass

            if evs:
                now_ev = time.monotonic()
                self._last_event_ts = now_ev
                self._last_batch_n = len(evs)
                self._emit(evs)

            in_combat = (time.monotonic() - self._last_event_ts) < 3.0 \
                if self._last_event_ts else False
            time.sleep(POLL_IN_COMBAT if in_combat else POLL_IDLE)
