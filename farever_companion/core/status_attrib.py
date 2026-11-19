"""Shared-party-buff status damage: who is actually carrying the buff.

A skill like Wingsabers' ``DS_Bladeleaf_Skill2`` (Swarmstrike Accord) is
cast once and applies its ``..._Status`` id to every party member in range.
The bridge then stamps each buffed player's boosted chunks with that status
skill and credits them to the STATUS OWNER (the buff's caster), because the
chunk's ``dealer`` is the skill object and the C++ non-hero dealer branch
(``bridge_core.h`` around the ``OFF_BASESKILL_OWNER`` fallback) names the
skill's hero owner rather than the carrier. The caster's row reads ~30k
when that is really the whole party's bonus and they did ~2k of it.

Only party-wide buffs appear under the local hero arrays, so the gate on
"sid is a live buff on the carriers" also isolates Accord-style buffs from
bleeds/DoTs (those live on enemy status arrays and never show here).

This module only ANSWERS that question (``status_kind_carriers``); marking
the derived row is the tracker's job. The per-event evidence log it used to
append - ``moddata/dps/status_attrib.jsonl``, written in ``log``/``split``/
``est`` modes - is gone: nothing read it, it had no size cap, and it appended
once per derived-status hit, which made it the heaviest per-fight write in a
party run.
"""
from __future__ import annotations


def status_kind_carriers(proc, hl, heroes) -> dict[str, list[tuple[str, bool]]]:
    """Walk every hero's live statuses once -> `{status_kind: [(name, is_me)]}`.

    Covers the event path per drain rather than per event because the walk
    is one hero-statuses array read per hero and a batched fight's chunks
    all credit the same instant. Unreadable / no proc / no statuses means
    an empty map -- the caller falls back to today's attribution.
    """
    from . import inspect as hero_inspect
    snap = {}
    for addr, (name, is_me, *_rest) in list(heroes.items()):
        try:
            for b in hero_inspect.hero_buffs(proc, hl, addr):
                kind = b.get("kind")
                if not kind or kind == "?":
                    continue
                # One entry per PLAYER, not per Status object: a hero can hold
                # several live instances of one kind (every re-cast of a party
                # buff leaves its own), and a split that counted them would
                # hand one player several shares.
                members = snap.setdefault(kind, [])
                if any(m[0] == name for m in members):
                    continue
                members.append((name, is_me, b.get("_addr")))
        except Exception:
            continue
    return snap
