"""Headless proof for the Dec-2026 DamageInfo fix (core/damage.py).

Mirrors the live autopsy exactly: a ui.comp.DamageDisplay whose `dmg` field
(declared st.skill.DamageInfo, slot 0x4e0) points at a DamageInfo payload
with amount f64@0x20, target u64@0x10, critical @0x38. Asserts the reader
adopts the payload and decodes the hit instead of dropping it as bad_hdr.
"""
from __future__ import annotations

from farever_companion.core.damage import DamageReader
from farever_companion.core.hl import Hl
from tests.fakemem import FakeProc, HeapBuilder

DISP = "ui.comp.DamageDisplay"
RES = "st.skill.DamageResult"
INFO = "st.skill.DamageInfo"


def _info_world():
    proc = FakeProc()
    b = HeapBuilder(proc)
    b.make_type(RES)  # result gate type still exists on the build
    b.make_type(INFO, fields={"skill": 0x08, "target": 0x10, "amount": 0x20, "critical": 0x38},
                  field_types={"skill": "String"})
    b.make_type(DISP, fields={"dmg": 0x4e0}, field_types={"dmg": INFO})
    foe = b.make_instance("ent.Foe", size=0x100)
    info = b.make_instance(INFO, size=0x100)
    proc.put_u64(info + 0x08, b.make_string("Sword_Base_Attack"))
    proc.put_f64(info + 0x20, 777.5)
    proc.put_u64(info + 0x10, foe)
    proc.write(info + 0x38, b"\x01")
    disp = b.make_instance(DISP, size=0x500)
    proc.put_u64(disp + 0x4e0, info)
    return proc, {"info": info, "foe": foe, "disp": disp}


def test_damageinfo_payload_decodes():
    proc, addrs = _info_world()
    r = DamageReader(proc, Hl(proc), my_hero=None)
    assert r.find_type() is not None
    assert r.find_result_type() is not None
    assert r.refresh_ranges() >= 1
    evs = r.poll()
    assert len(evs) == 1, f"diag={r._diag}"
    ev = evs[0]
    assert abs(ev.amount - 777.5) < 1e-6
    assert ev.target_addr == addrs["foe"]
    assert ev.crit is True
    assert ev.kill is False
    assert ev.skill == "Sword_Base_Attack"  # String right on the payload
    assert r._diag["ok"] == 1
    assert r._diag["bad_hdr"] == 0
