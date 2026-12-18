"""Read-only activity completion state from live game memory.

`st.player.Progress.activities` is an `hxbit.MapData` whose `map` is a
`haxe.ds.StringMap` (HashLink `hl_bytes_map`) of activity id -> `hxbit.ObjProxy`
(completedOnce bool at +0x14). Ids absent from the map are undiscovered, so
they count as not done. Pure read, no writes; any fault returns None.
"""
from __future__ import annotations

import struct
import time

from .hl import is_ptr
from ..constants import OFF_HERO_OWNERPLAYER

_TTL_S = 2.0
_FAIL_KEEP_S = 10.0
_MAX_STR_CHARS = 128


def _read_utf16z(proc, addr: int, max_chars: int = _MAX_STR_CHARS):
    raw = proc.try_read(addr, max_chars * 2)
    if not raw:
        return None
    out = []
    for i in range(0, len(raw) - 1, 2):
        ch = struct.unpack_from("<H", raw, i)[0]
        if ch == 0:
            break
        out.append(chr(ch))
    return "".join(out)


class ActivityProgressReader:
    """Caches the live {id: completed_once} map for a couple of seconds."""

    def __init__(self, proc, hl, locator):
        self.proc = proc
        self.hl = hl
        self.locator = locator
        self._cache = None
        self._at = 0.0

    def states(self):
        """{activity_id: completed_once} or None when the read fails."""
        now = time.monotonic()
        if self._cache is not None and now - self._at < _TTL_S:
            return self._cache
        try:
            res = self._read()
        except Exception:
            res = None
        if res is None:
            if self._cache is not None and now - self._at < _FAIL_KEEP_S:
                return self._cache
            return None
        self._cache, self._at = res, now
        return res

    def _read(self):
        hero = self.locator.locate()
        if not hero:
            return None
        hl, proc = self.hl, self.proc
        player = hl.ptr(hero + OFF_HERO_OWNERPLAYER)
        if not player:
            return None
        off = hl.field_offset(hl.ptr(player), "progress")
        if off is None:
            return None
        progress = hl.ptr(player + off)
        if not progress:
            return None
        off = hl.field_offset(hl.ptr(progress), "activities")
        if off is None:
            return None
        md = hl.ptr(progress + off)
        if not md:
            return None
        # hxbit.MapData keeps the Dyn cell (type, StringMap ptr) at +0x30.
        raw = proc.try_read(md + 0x30, 0x10)
        if not raw:
            return None
        _typ, sm = struct.unpack("<QQ", raw)
        if not is_ptr(sm):
            return None
        raw = proc.try_read(sm, 0x10)
        if not raw:
            return None
        h = struct.unpack_from("<Q", raw, 8)[0]
        if not is_ptr(h):
            return None
        # hl_bytes_map: cells, nexts, entries, values, lfree(16), ncells,
        # nentries, maxentries.
        raw = proc.try_read(h, 0x40)
        if not raw or len(raw) < 0x3c:
            return None
        cells, nexts, _entries, values = struct.unpack_from("<4Q", raw, 0)
        ncells, nentries, maxentries = struct.unpack_from("<3i", raw, 0x30)
        if not (0 < maxentries <= 100000 and 0 < ncells <= 100000
                and 0 <= nentries <= maxentries
                and is_ptr(cells) and is_ptr(nexts) and is_ptr(values)):
            return None
        ksize = 1 if maxentries < 128 else 4
        cb = proc.try_read(cells, ncells * ksize)
        nb = proc.try_read(nexts, maxentries * ksize)
        vb = proc.try_read(values, maxentries * 16)
        if cb is None or nb is None or vb is None:
            return None
        fmt = "<b" if ksize == 1 else "<i"
        out = {}
        for i in range(ncells):
            c = struct.unpack_from(fmt, cb, i * ksize)[0]
            steps = 0
            while c >= 0 and c < maxentries and steps <= nentries + 1:
                steps += 1
                kp, val = struct.unpack_from("<QQ", vb, c * 16)
                key = _read_utf16z(proc, kp) if is_ptr(kp) else None
                if key and is_ptr(val):
                    b = proc.try_read(val + 0x14, 1)
                    if b:
                        out[key] = b[0] != 0
                c = struct.unpack_from(fmt, nb, c * ksize)[0]
        return out if out else None
