"""UI structural guards: utility helpers, mixin/inheritance audit, and
open_overlay persistence hygiene."""
import ast
import io
import os
import pathlib
import sys
import tokenize
from collections.abc import Callable
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6 import QtWidgets  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402

from farever_companion import paths  # noqa: E402
from farever_companion.data import codex, icons, raw_data  # noqa: E402
from farever_companion.data.items import sources  # noqa: E402
from farever_companion.ui.page_history import PageHistory  # noqa: E402
from farever_companion.ui.pages.codex.card import CodexUnitCard  # noqa: E402
from tests import affected  # noqa: E402
from tests.qt_helpers import destroy, destroy_panel  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from build_tools import launcher_check  # noqa: E402


def _path_exists(fn) -> bool:
    try:
        return fn().exists()
    except Exception:
        return False


# data-dependent groups keep their own skip conditions so one missing
# bundle never skips the others
_NEEDS_DROPS_DATA = pytest.mark.skipif(
    not _path_exists(paths.item_drops_path),
    reason="requires bundled data (assets/data/item_drops.json)")
_NEEDS_ATLAS = pytest.mark.skipif(
    not _path_exists(paths.atlas_dir),
    reason="requires bundled atlas sprites (assets/atlas)")


@pytest.fixture(scope="module", autouse=True)
def _qapp():
    """One offscreen QApplication for the whole module (QPixmap + widgets
    need one)."""
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_the_turn_cues_paint_as_mirrored_chevrons(_qapp):
    """The row cues must paint real chevrons, not a missing-glyph box.

    The bundled row font (Roboto Condensed) carries no U+25xx glyph, and a
    typed stroke fell through to whichever system symbol font Qt picked.
    The cue is now PAINTED (`_CueMarker`) as two round-capped strokes, so
    this pins that « and » are mirrored (left never paints like right) and
    that a row with no cue paints nothing. The height column's ▲/▼ is
    pinned by the height-column test above (the needle still types its
    arrow from `theme.SYMBOL_FONT`, so the fallback stays in the QSS).
    """
    from PySide6 import QtGui, QtWidgets

    from farever_companion.ui import theme

    theme.load_fonts()
    assert theme.SYMBOL_FONT in theme.QSS
    if theme.SYMBOL_FONT not in QtGui.QFontDatabase.families():
        # an offscreen Qt font DB holds no system fonts; a Windows app does
        import os
        windir = os.environ.get("WINDIR", r"C:\Windows")
        loaded = QtGui.QFontDatabase.addApplicationFont(
            os.path.join(windir, "Fonts", "seguisym.ttf"))
        if loaded < 0:
            import pytest
            pytest.skip(f"{theme.SYMBOL_FONT} is not installed on this machine")
    sym_fm = QtGui.QFontMetrics(QtGui.QFont(theme.SYMBOL_FONT))
    for code in (0x25B2, 0x25BC, 0x25C0, 0x25B6):
        assert sym_fm.inFontUcs4(code)

    app = QtWidgets.QApplication.instance()
    app.setStyleSheet(theme._build_qss())

    def cue_ink(value):
        """(mask bytes, ink width, ink height) of the row's painted cue."""
        from farever_companion.ui.overlays.entity_rows import (
            RowSpec, _EntityRow)
        row = _EntityRow(24)
        row.apply(RowSpec(None, None, "#ffffff", "Target", "#ffffff",
                          value=value), 24)
        row.ensurePolished()
        img = row.cue.grab().toImage().convertToFormat(
            QtGui.QImage.Format_ARGB32)
        out = bytearray()
        xs, ys = [], []
        for y in range(img.height()):
            b = memoryview(img.constScanLine(y)).cast("B")
            for x in range(img.width()):
                on = b[x * 4 + 3] > 80
                out.append(1 if on else 0)
                if on:
                    xs.append(x)
                    ys.append(y)
        w = max(xs) - min(xs) + 1 if xs else 0
        h = max(ys) - min(ys) + 1 if ys else 0
        return bytes(out), w, h

    from farever_companion.ui.overlays.entity_rows import dist_text
    left = cue_ink(dist_text(80.0, -1.5707963267948966))
    right = cue_ink(dist_text(80.0, 1.5707963267948966))
    assert left[0] and any(left[0]), "a cue painted nothing"
    assert right[0] and any(right[0]), "a cue painted nothing"
    # « and » are the same strokes mirrored, so one never paints like the
    # other; a row with no cue paints nothing at all
    assert left[0] != right[0]
    assert not any(cue_ink(dist_text(80.0))[0])


def test_the_marker_gets_its_own_fixed_spot(_qapp):
    """The cue sits in its own fixed-width label RIGHT of the number, kept
    even when empty (empty, not hidden — a hidden widget leaves the layout),
    so a cue appearing cannot push the right-aligned digits."""
    from PySide6 import QtCore

    from farever_companion.ui.overlays.entity_rows import (
        CUE_WIDTH, RowSpec, _EntityRow, dist_text)

    def make(value):
        row = _EntityRow(24)
        row.apply(RowSpec(None, None, "#ffffff", "Target", "#ffffff",
                          value=value), 24)
        return row

    level = make(dist_text(80.0))
    turn = make(dist_text(80.0, 1.5707963267948966))
    assert level.value.text() == turn.value.text()
    assert level.value.text() == "80m"
    assert level.cue.width() == turn.cue.width() == CUE_WIDTH
    assert turn.cue.text() == "\u00bb" and level.cue.text() == ""
    # rich text, not auto-detect: the value carries the cue's `<font>` tag,
    # and auto-detect would drop that tag
    assert level.value.textFormat() == QtCore.Qt.RichText
    assert turn.value.textFormat() == QtCore.Qt.RichText


# --- loc shim: unknown locations resolve from the compiled shim -----------
@_NEEDS_DROPS_DATA
def test_loc_shim_carries_mob_locs_and_poi_locs():
    """raw_data.py must be freshly compiled: poi_locs was always there,
    mob_locs is the compiled world-spawn index the Items page reads."""
    assert raw_data.DATA.get("poi_locs"), \
        "raw_data.py is stale — re-run compiler.py (missing poi_locs)"
    mobs = raw_data.DATA.get("mob_locs")
    assert mobs, \
        "raw_data.py is stale — re-run compiler.py (missing mob_locs)"
    assert len(mobs) > 1000
    # rows are pruned to the fields the runtime reads
    assert {"unit", "units", "zone"} <= set(mobs[0])


@_NEEDS_DROPS_DATA
def test_unknown_location_resolution_works_without_loose_json(monkeypatch):
    """With the JSON paths dead (frozen build), soulstone + world-mob rows
    still resolve from the compiled shim."""

    def _boom(*_a, **_k):
        raise OSError("no loose JSON in the frozen build")

    monkeypatch.setattr(paths, "poi_locs_path", _boom)
    monkeypatch.setattr(paths, "mob_locs_path", _boom)
    for fn in (sources._poi_rows, sources._mob_loc_rows,
               sources._soulstone_pois, sources._mob_spawn_zones,
               sources._mob_spawn_zones_normalized,
               sources._resolve_unknown_loc):
        fn.cache_clear()

    # soulstone demon bosses -> their summon-spot zone (poi_locs from shim)
    rows = sources.resolve_drops("DemonGearUpgradeRare_CritToAP")
    by_src = {r["source"]: r["loc"] for r in rows}
    assert by_src["Ariana Grandemon"] == "West Majoram Bridge"
    assert by_src["Baphometal"] == "Isle of Flowers"
    # world-mob variant -> its spawn zones (mob_locs from shim)
    merged = {r["source"]: r for r in sources.merge_drops("Cloth_Z1")}
    assert merged["Kobold Overseer"]["locs"] == ["Gorgon's Hollow"]


# --- page history: back/forward semantics ---------------------------------
def _make() -> tuple[PageHistory, list[str], Callable[[str], None]]:
    """History wired to a fake page switcher that records what was opened."""
    h: PageHistory
    visited: list[str] = []

    def select(key: str) -> None:
        current = visited[-1] if visited else None
        visited.append(key)
        h.record(current, key)

    h = PageHistory(select)
    return h, visited, select


def test_fresh_navigation_builds_back_stack():
    h, visited, nav = _make()
    nav("overlays")
    nav("entity")
    nav("codex")
    assert visited == ["overlays", "entity", "codex"]
    assert h._back == ["overlays", "entity"]


def test_same_page_navigation_is_not_recorded():
    h, visited, nav = _make()
    nav("a")
    nav("a")             # same page: not pushed onto back history
    h.back("a")          # nothing to go back to
    assert visited == ["a", "a"]


def test_back_then_forward_round_trips():
    h, visited, nav = _make()
    nav("a")
    nav("b")
    nav("c")

    h.back("c")
    assert visited[-1] == "b"
    h.back("b")
    assert visited[-1] == "a"
    h.forward("a")
    assert visited[-1] == "b"
    h.forward("b")
    assert visited[-1] == "c"
    h.forward("c")       # nothing to go forward to
    assert visited[-1] == "c"


def test_new_navigation_clears_forward_history():
    h, visited, nav = _make()
    nav("a")
    nav("b")
    h.back("b")
    nav("c")             # fresh jump invalidates the forward stack
    h.forward("c")
    assert visited[-1] == "c"


def test_back_and_forward_do_not_clear_each_other():
    h, visited, nav = _make()
    nav("a")
    nav("b")
    h.back("b")          # forward: [b]
    assert visited[-1] == "a"
    h.forward("a")       # back: [a], forward: []
    assert visited[-1] == "b"
    h.back("b")          # forward: [b] again
    assert visited[-1] == "a"


# --- QSS scan: stylesheet brace balance (pure AST, no Qt) -----------------
ROOT = pathlib.Path(__file__).resolve().parent.parent / "farever_companion"


def _const_parts(node):
    """Constant string parts of a setStyleSheet argument: plain strings and
    f-string literal segments. Returns None when the arg is a runtime
    expression (variable / non-string), which this scan can't inspect."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        consts, has_placeholder = [], False
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                consts.append(v.value)
            else:
                has_placeholder = True
        # placeholders hold colors/numbers — their runtime values never
        # contain braces, so the literal parts must balance on their own
        return consts
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _const_parts(node.left), _const_parts(node.right)
        if left is None or right is None:
            return None
        return left + right
    return None


def _literal_segments(src: str, arg) -> list[tuple[bool, str]]:
    """(is_fstring, text Qt receives) for each string literal in a
    setStyleSheet argument, in source order.

    Python fuses an f-string with the plain strings it is implicitly
    concatenated with into ONE ast.Constant — `f"a {{" "b }}"` is the single
    value `a {b }}` — so the AST alone can no longer say which literal had
    its braces escaped. Tokenizing keeps each literal's own prefix: an
    f-string segment arrives with its escapes already collapsed
    (FSTRING_MIDDLE), a plain segment arrives literally, doubled braces
    and all."""
    out: list[tuple[bool, str]] = []
    lines = src.splitlines()

    def col(lineno: int, byte_col: int) -> int:
        """Character column for an AST column (the AST counts UTF-8 bytes,
        the tokenizer counts characters — a `·` earlier on the line would
        shift every column after it)."""
        line = lines[lineno - 1] if 0 < lineno <= len(lines) else ""
        return len(line.encode("utf-8")[:byte_col].decode("utf-8", "ignore"))

    start = (arg.lineno, col(arg.lineno, arg.col_offset))
    end = (arg.end_lineno, col(arg.end_lineno, arg.end_col_offset))
    # absent before 3.12, where an f-string is one raw STRING token
    f_start = getattr(tokenize, "FSTRING_START", None)
    f_mid = getattr(tokenize, "FSTRING_MIDDLE", None)
    f_end = getattr(tokenize, "FSTRING_END", None)
    depth = 0
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.start < start or tok.end > end:
            continue
        if tok.type == f_start:
            depth += 1
        elif tok.type == f_mid:
            out.append((True, tok.string))
        elif tok.type == f_end:
            depth -= 1
        elif tok.type == tokenize.STRING and not depth:
            raw = tok.string
            prefix = raw[:len(raw) - len(raw.lstrip("rRbBuUfF"))]
            body = raw[len(prefix):]
            quote = body[:3] if body[:3] in ("'''", '\"\"\"') else body[:1]
            text = body[len(quote):-len(quote)]
            if "f" in prefix.lower():
                # pre-3.12 tokenizes an f-string as one raw STRING
                out.append((True, text.replace("{{", "{").replace("}}", "}")))
            else:
                out.append((False, text))
    return out


def _stylesheet_calls(src: str):
    """(lineno, const_parts, segments) per setStyleSheet call in `src`
    whose argument is a string-literal concatenation."""
    out = []
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return out
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute)
                and func.attr == "setStyleSheet"):
            continue
        parts = _const_parts(node.args[0])
        if parts is not None:
            out.append((node.lineno, parts,
                        _literal_segments(src, node.args[0])))
    return out


def _set_style_sheet_args():
    """(path, lineno, const_parts, segments) for every setStyleSheet call
    whose arg is a string-literal concatenation."""
    out = []
    for path in sorted(ROOT.rglob("*.py")):
        if "tmp" in path.parts:
            continue
        src = path.read_text(encoding="utf-8")
        out.extend((path, lineno, parts, segs)
                   for lineno, parts, segs in _stylesheet_calls(src))
    return out


def _brace_faults(segments) -> list[str]:
    """Faults in the one sheet Qt receives from implicit-concatenation
    segments: unbalanced braces, or a `{{`/`}}` still in it. Every segment
    is joined the way Python concatenates them, so a brace pair fused across
    a segment boundary (one segment's rule close + a plain segment's `{`/`}`)
    is judged on the joined sheet, not on each fragment."""
    sheet = "".join(text for _is_f, text in segments)
    faults = []
    if sheet.count("{") != sheet.count("}"):
        faults.append(f"unbalanced braces: {sheet[:130]!r}")
    for pair in ("{{", "}}"):
        if pair in sheet:
            faults.append(f"doubled {pair!r} reached Qt: {sheet[:130]!r}")
    return faults


def test_all_set_style_sheet_strings_are_brace_balanced():
    """Every literal-argument setStyleSheet in the app reaches Qt balanced
    and without doubled braces — the regression that spammed 'Could not
    parse stylesheet' for every CRAFTED tag in the In Recipes drawer.

    The sheet is judged as Qt receives it: an f-string rule implicitly
    concatenated with a plain-string rule is ONE sheet (the AST fuses them
    into a single Constant), so a segment that lost its `f` leaves doubled
    braces in the joined sheet even where the fragments look balanced."""
    calls = _set_style_sheet_args()
    assert calls, "no setStyleSheet calls found — scan is broken?"
    for path, lineno, _parts, segments in calls:
        faults = _brace_faults(segments)
        assert not faults, f"{path}:{lineno}: {'; '.join(faults)}"


def test_no_plain_string_doubled_braces():
    """A plain (non-f-string) segment must never carry `{{`/`}}`: f-strings
    collapse theirs for Qt, so a plain segment that still has them sends
    them through doubled, and doubled braces are never valid QSS (the
    CRAFTED tag bug was exactly this: a plain segment ending in `;}}`).
    Each literal is read by its own prefix, which the fused AST loses."""
    for path, lineno, _parts, segments in _set_style_sheet_args():
        for is_f, seg in segments:
            if is_f:
                continue
            for pair in ("{{", "}}"):
                assert pair not in seg, \
                    f"{path}:{lineno}: plain-string {pair!r} in stylesheet " \
                    f"segment: {seg[:100]!r}"


def test_brace_scan_reads_each_concatenated_segment():
    """The fused-AST blind spot, on synthetic sources: `f"..." "..."` is one
    ast.Constant, so the scan re-reads each literal's own prefix. A brace
    pair fused across the boundary (a rule close in one segment glued to a
    plain segment's `{`/`}`) breaks Qt while the AST part counts balance,
    and a plain segment's `}}` is reported as a plain-string fault."""
    def _r(gold):
        return ("def _r(self, gold):\n"
                "    btn = object()\n"
                "    btn.setStyleSheet(\n"
                f"{gold})\n")

    fused = _r(
        '        f"QFrame#X {{ color:{gold}; }}"\n'
        '        "}{ QFrame#X:hover { border: 0; }"')
    (_lineno, parts, segments), = _stylesheet_calls(fused)
    joined = "".join(parts)
    assert joined.count("{") == joined.count("}"), joined   # old check: clean
    # every f-string piece before the last, which is the plain segment
    assert segments[-1] == (False, "}{ QFrame#X:hover { border: 0; }"), segments
    assert all(is_f for is_f, _ in segments[:-1]), segments
    faults = _brace_faults(segments)
    assert faults and "}}" in faults[0], faults

    plain_doubled = _r(
        '        f"QFrame#X {{ color:{gold}; }}"\n'
        '        "QFrame#X:hover {{ border: 0; }}"')
    (_, _, doubled_segments), = _stylesheet_calls(plain_doubled)
    faults = _brace_faults(doubled_segments)
    assert faults and "{{" in faults[0], faults

    # the fix: the plain segment becomes an f-string, so Qt gets singles
    fixed = _r(
        '        f"QFrame#X {{ color:{gold}; }}"\n'
        '        f"QFrame#X:hover {{ border: 0; }}"')
    (_, _, fixed_segments), = _stylesheet_calls(fixed)
    assert not _brace_faults(fixed_segments), fixed


# --- icon cropping: trim-to-content on real atlas sprites ----------------
def _opaque_area(pm) -> int:
    """Number of pixels with alpha > 8 in a pixmap (its visible content)."""
    img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
    w, h = img.width(), img.height()
    n = 0
    for y in range(h):
        row = memoryview(img.constScanLine(y)).cast("B")
        for x in range(w):
            if row[4 * x + 3] > 8:
                n += 1
    return n


def _raw_bytes(pm) -> bytes:
    return bytes(pm.toImage().constBits())


@_NEEDS_ATLAS
def test_cropped_sprite_never_loses_content():
    """Trimming may only enlarge a sprite, never shrink it.

    This used to assert SpongeBlob grew to twice its area, which held only
    while that atlas cell shipped with wide transparent margins. The current
    atlas packs the sprite to the cell edge (bbox 63x64 of 64), so
    `pixmap_cropped` takes its "already fills the cell" path and the two
    renders are equal. The contract that still matters is that no sprite
    loses visible pixels, whichever packing the atlas has.
    """
    for name in ("SpongeBlob", "Gatsbee", "Nepsilon"):
        plain = icons.pixmap("Units", name, 64)
        cropped = icons.pixmap_cropped("Units", name, 64)
        assert _opaque_area(plain) > 0, name
        assert _opaque_area(cropped) >= _opaque_area(plain), name


@_NEEDS_ATLAS
def test_full_fill_sprite_is_unchanged():
    """Nepsilon fills its whole cell — trimming must be a no-op."""
    plain = icons.pixmap("Units", "Nepsilon", 64)
    cropped = icons.pixmap_cropped("Units", "Nepsilon", 64)
    assert _opaque_area(cropped) == _opaque_area(plain)


@_NEEDS_ATLAS
def test_trim_stays_within_frame():
    """Cropped content is scaled to fit (aspect preserved) and centred — never
    larger than the frame and never placed outside it."""
    pm = icons.pixmap_cropped("Units", "SpongeBlob", 64)
    img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
    w, h = img.width(), img.height()
    minx, miny, maxx, maxy = w, h, -1, -1
    for y in range(h):
        row = memoryview(img.constScanLine(y)).cast("B")
        for x in range(w):
            if row[4 * x + 3] > 8:
                minx = min(minx, x)
                maxx = max(maxx, x)
                miny = min(miny, y)
                maxy = max(maxy, y)
    # content stays within the canvas bounds (with the frame itself)
    assert minx >= 0 and miny >= 0 and maxx < w and maxy < h
    # aspect ratio preserved: content bbox is at least as wide as tall and vice
    # versa after KeepAspectRatio scaling (within rounding)
    bw, bh = maxx - minx + 1, maxy - miny + 1
    src = icons._content_bbox("Units", "SpongeBlob")
    assert abs(bw / bh - src[2] / src[3]) < 0.06


@_NEEDS_ATLAS
def test_tile_trim_flag_only_changes_a_sprite_that_floats():
    """tile(trim=True) differs from tile(trim=False) exactly when the sprite
    has margins to remove, and stays byte-identical when it fills its cell.

    The expectation is read from the sprite's own content bbox, so a repacked
    atlas picks the right branch instead of failing on a name whose packing
    changed (SpongeBlob used to float; it now fills the cell).
    """
    for name in ("SpongeBlob", "Gatsbee", "Nepsilon"):
        raw = icons.pixmap("Units", name, 64)
        bb = icons._content_bbox("Units", name)
        floats = bool(bb) and (bb[2] < raw.width() * 0.97
                               or bb[3] < raw.height() * 0.97)
        plain = icons.tile("Units", name, 24, "#fbbf24", trim=False)
        trim = icons.tile("Units", name, 24, "#fbbf24", trim=True)
        same = _raw_bytes(trim) == _raw_bytes(plain)
        # A floating sprite must change, a full-fill sprite must not.
        assert same != floats, (name, bb, floats)


# --- the mount/glider id families resolve to a sheet that HAS the art ------
def _sprite_pixels(pm, thr: int = 200) -> int:
    """Pixels of a tile that can only come from a drawn SPRITE.

    A `tile()` that found no art is still a painted square: its accent wash is
    alpha 46 and its border 140, so nothing in a placeholder ever reaches 200.
    Counting the high-alpha pixels is therefore the honest test for "the row
    drew a picture", which is what the HUD user sees.
    """
    img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
    n = 0
    for y in range(img.height()):
        row = memoryview(img.constScanLine(y)).cast("B")
        for x in range(img.width()):
            if row[4 * x + 3] > thr:
                n += 1
    return n


@_NEEDS_ATLAS
def test_placeholder_tile_never_reaches_sprite_alpha():
    """Calibration for the test below: an id with no art anywhere paints the
    bare square and tops out below the sprite threshold, so a high-alpha pixel
    really does mean a picture was drawn."""
    assert _sprite_pixels(icons.tile("item", "NoSuchItem_ZZZ", 28, "#4ADE80")) == 0


@_NEEDS_ATLAS
def test_both_mount_id_shapes_resolve_to_the_collection_sheet():
    """Two mount/glider id shapes are in the shipped sheets and they do NOT
    share a shape: the ITEM family `Mount_Wolf_01` (underscore) and the mount
    UNIT family the game spawns in the world, `MountWolf_01` / `MountGoat_03`
    (no underscore — see `assets/data/unit.json`).

    The family test used to require the underscore, so every unit-family mount
    mapped to the gear sheet, which has no sprite for it, and its Entity HUD
    row drew a bare placeholder square — both the loot rows and the companion
    rows render their icon through this one resolver.
    """
    from farever_companion.data import atlas

    for iid in ("Mount_Wolf_01", "Glider_Bat_Demon",      # the item family
                "MountWolf_01", "MountGoat_03"):          # the unit family
        assert icons.map_icon_sheet(iid) == "collection", iid
        assert atlas.find_entry("collection", iid) is not None, iid


@_NEEDS_ATLAS
def test_every_mount_id_the_atlas_carries_draws_a_sprite():
    """The whole family, walked out of the ATLAS rather than a hand list, so a
    new mount id shape is a red test instead of a silently icon-less row.

    For every sprite the sheets actually hold under a mount/glider name, the
    resolver must name a sheet that owns it AND the tile must paint real art —
    the placeholder square tops out below the sprite alpha, which is what the
    HUD user saw instead of an icon.
    """
    from farever_companion.data import atlas

    keys = {k for entries in atlas.data().values() for k in entries}
    ids = sorted(k for k in keys if k.lower().startswith(("mount", "glider")))
    assert len(ids) > 100, f"the mount/glider art is gone: {len(ids)} ids"

    for iid in ids:
        sheet = icons.map_icon_sheet(iid)
        assert icons.has_icon(sheet, iid), f"{iid} -> {sheet!r} holds no art"
        assert _sprite_pixels(icons.tile(sheet, iid, 28, "#4ADE80")) > 0, \
            f"{iid} -> {sheet!r} drew the bare placeholder square"


# --- the weapon rung mark: one tile for a weapon that drops at several rungs --
def _ring_samples(pm):
    """The ring's colours around the tile, clockwise from just inside the
    top-left corner — read where `icons.rung_mark` paints, never inside the
    frame."""
    img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
    size = img.width()
    pts = ([(x, 1) for x in range(2, size - 2, 3)]
           + [(size - 2, y) for y in range(2, size - 2, 3)]
           + [(x, size - 2) for x in range(size - 3, 1, -3)]
           + [(1, y) for y in range(size - 3, 1, -3)])
    return [img.pixelColor(x, y) for x, y in pts]


def _nearest_rarity(color) -> str:
    """Which rung a sampled pixel is closest to (a ring pixel can sit midway
    between two stops, so it is not always exactly a palette colour)."""
    from farever_companion.ui import theme

    best, dist = "", None
    for rung in ("Rare", "Epic", "Legendary"):
        want = QColor(theme.rarity_color(rung))
        d = ((color.red() - want.red()) ** 2
             + (color.green() - want.green()) ** 2
             + (color.blue() - want.blue()) ** 2)
        if dist is None or d < dist:
            best, dist = rung, d
    return best


def _weapon_ids() -> list:
    from farever_companion.data import items as idata

    return [it["id"] for it in idata.items()
            if idata.category(it.get("type")) == "Weapons"]


def test_the_rung_mark_follows_what_the_game_can_hand_a_weapon_out_at():
    """DERIVED, never a list: a weapon wears the mark exactly when a container
    can hand that id out above its own rarity (`obtainable_tiers`)."""
    from farever_companion.data import items as idata

    weapons = _weapon_ids()
    assert len(weapons) > 20, f"the weapon rows are gone: {len(weapons)}"
    marked = sorted(w for w in weapons if icons.weapon_rungs(w))
    reachable = sorted(w for w in weapons if len(idata.obtainable_tiers(w)) > 1)
    assert marked == reachable
    assert marked, "no weapon can come out above Rare: the mark is dead code"
    for wid in marked:
        assert icons.weapon_rungs(wid) == idata.obtainable_tiers(wid)


def test_a_weapon_that_only_ever_drops_rare_keeps_the_plain_tile():
    """Most of the catalog is Rare everywhere the game hands it out, so those
    weapons must not grow a mark (nor a second colour)."""
    from farever_companion.data import items as idata

    rare_only = [w for w in _weapon_ids()
                 if len(idata.obtainable_tiers(w)) == 1]
    assert rare_only, "every weapon can now drop above Rare - check the data"
    for wid in rare_only:
        assert icons.weapon_rungs(wid) == (), wid


def test_a_non_weapon_or_an_unknown_id_never_wears_the_mark():
    from farever_companion.data import items as idata

    non_weapon = next(it["id"] for it in idata.items()
                      if idata.category(it.get("type")) != "Weapons")
    for iid in (non_weapon, "NoSuchItem_ZZZ", ""):
        assert icons.weapon_rungs(iid) == (), iid


def test_the_mark_paints_one_continuous_ring_through_every_rung():
    """The frame is ONE blend, not bands: every rung appears on the ring,
    every pixel of it is opaque, and neighbouring samples read different
    colours — the flat blocks it replaced repeated one exact colour along
    each edge."""
    rungs = ("Rare", "Epic", "Legendary")
    ring = _ring_samples(icons.rung_mark(64, rungs))
    assert {_nearest_rarity(c) for c in ring} == set(rungs)
    assert all(c.alpha() == 255 for c in ring)
    names = [c.name() for c in ring]
    assert len(set(names)) > len(names) * 0.6, (len(set(names)), len(names))


def test_a_multi_rung_weapon_wears_its_ring_around_its_art():
    """The user-facing claim: the tile the app draws for such a weapon states
    its rungs on the frame — a ring on EVERY edge, where the plain tile has
    only its 1px rarity border — and the sprite keeps its own colours under
    it."""
    from farever_companion.ui import theme

    wid = next(w for w in _weapon_ids() if icons.weapon_rungs(w))
    accent = theme.rarity_color("Rare")
    marked = icons.tile("item", wid, 64, accent)
    plain = icons.tile("item", wid, 64, accent, rungs=())
    assert marked.toImage() != plain.toImage(), "the ring never reached the tile"
    mark_img, plain_img = marked.toImage(), plain.toImage()
    # one pixel inside each edge: the ring's paint, where the plain tile has
    # its own border or its wash
    for x, y in ((32, 1), (1, 32), (62, 32), (32, 62)):
        assert mark_img.pixelColor(x, y) != plain_img.pixelColor(x, y), (x, y)
    assert {_nearest_rarity(c) for c in _ring_samples(marked)} == {
        "Rare", "Epic", "Legendary"}


def test_the_rungs_hook_marks_whatever_reading_the_caller_states():
    """`rungs=` is how a caller that KNOWS the reading marks it — the Dungeons
    tab's per-row tier switch reads a Rare-only boss weapon at Epic, and the
    tile then says so."""
    from farever_companion.ui import theme

    accent = theme.rarity_color("Epic")
    pm = icons.tile("item", "DA_Water", 64, accent, rungs=("Rare", "Epic"))
    assert {_nearest_rarity(c) for c in _ring_samples(pm)} == {"Rare", "Epic"}
    # one rung is not a reading: a single value marks nothing
    plain = icons.tile("item", "DA_Water", 64, accent, rungs=("Epic",))
    assert plain.toImage() == icons.tile("item", "DA_Water", 64, accent,
                                         rungs=()).toImage()


def test_a_tile_without_rungs_has_no_mark():
    """Control for the test above: the same code path on an item with no rungs
    leaves the tile one flat wash, so a coloured ring really is the mark."""
    pm = icons.tile("item", "NoSuchItem_ZZZ", 64, "#4ADE80")
    ring = _ring_samples(pm)
    assert len({(c.red(), c.green(), c.blue()) for c in ring}) == 1, ring


def test_the_mark_is_painted_once_and_cached():
    """`tile` is lru_cached, so the mark rides the cache that already exists:
    the same request hands back the same pixmap instead of repainting."""
    from farever_companion.ui import theme

    wid = next(w for w in _weapon_ids() if icons.weapon_rungs(w))
    accent = theme.rarity_color("Rare")
    assert icons.tile("item", wid, 32, accent) is icons.tile("item", wid, 32, accent)
    assert icons.weapon_rungs(wid) is icons.weapon_rungs(wid)


# --- launcher check: console-script shim classification -------------------
def test_stale_shim_signature_is_broken():
    """Silent nonzero exit is the stale-shim signature."""
    status, detail = launcher_check.classify("pytest", 1, "", False)
    assert status == "broken"
    assert "silent" in detail


def test_clean_exit_is_ok():
    status, _ = launcher_check.classify("pytest", 0, "pytest 9.0.3", False)
    assert status == "ok"


def test_clean_exit_without_output_is_ok():
    status, detail = launcher_check.classify("pyi-tool", 0, "", False)
    assert status == "ok"
    assert detail == "clean exit"


def test_nonzero_with_output_is_warn_not_broken():
    """Tools that reject --help (e.g. lrelease, qmlimportscanner) print an
    error and exit nonzero — the shim ran the real tool, so this is a warn,
    not a launcher failure."""
    status, detail = launcher_check.classify(
        "pyside6-lrelease", 1, 'lrelease: Invalid argument: "--help"', False
    )
    assert status == "warn"
    assert "unsupported" in detail


def test_traceback_is_warn_not_broken():
    """A traceback means the shim launched python and ran the entry point;
    the breakage (if any) is upstream, not the launcher."""
    status, _ = launcher_check.classify(
        "crashtest", 1, "Traceback (most recent call last):\n  ...", False
    )
    assert status == "warn"


def test_still_running_is_ok():
    """GUI tools stay alive in their event loop — launched == launcher works."""
    status, detail = launcher_check.classify("pyside6-designer", None, "", True)
    assert status == "ok"
    assert "still running" in detail


def test_probe_args_version_tools():
    assert launcher_check.probe_args("pytest") == ["--version"]
    assert launcher_check.probe_args("pip3.14") == ["--version"]
    assert launcher_check.probe_args("pygmentize") == ["-V"]


def test_probe_args_default_help():
    assert launcher_check.probe_args("pyi-makespec") == ["--help"]


def test_probe_args_native_qt_tools():
    """GUI-subsystem Qt tools are probed with plain --help; the offscreen
    platform is provided via the environment (see verify_assets.py), not the
    command line, so tools with strict arg parsing aren't tripped up."""
    assert launcher_check.probe_args("pyside6-rcc") == ["--help"]
    assert launcher_check.probe_args("pyside6-qmlimportscanner") == ["--help"]


def test_pyside6_launchers_are_never_probed():
    """All pyside6-* tools open windows / modal help dialogs when launched,
    so they must be static-only — never executed by the check."""
    assert launcher_check.is_static_only("pyside6-designer")
    assert launcher_check.is_static_only("pyside6-rcc")
    assert launcher_check.is_static_only("pyside6-uic")
    assert launcher_check.is_static_only("pyside6-qmlcachegen")
    assert not launcher_check.is_static_only("pytest")
    assert not launcher_check.is_static_only("pyinstaller")
    assert not launcher_check.is_static_only("pip3.14")


def test_wrapped_target_resolution(tmp_path):
    scripts = tmp_path / "Scripts"
    pyside = tmp_path / "Lib" / "site-packages" / "PySide6"
    assert launcher_check.wrapped_target("pyside6-designer", scripts) == (
        pyside / "designer.exe"
    )
    assert launcher_check.wrapped_target("pyside6-rcc", scripts) == (
        pyside / "rcc.exe"
    )
    assert launcher_check.wrapped_target("pyside6-deploy", scripts) == (
        pyside / "scripts" / "deploy.py"
    )
    assert launcher_check.wrapped_target("pyside6-qtpy2cpp", scripts) == (
        pyside / "scripts" / "qtpy2cpp.py"
    )
    assert launcher_check.wrapped_target("pyside6-genpyi", scripts) == (
        pyside / "support" / "generate_pyi.py"
    )
    assert launcher_check.wrapped_target("pytest", scripts) is None
    assert launcher_check.wrapped_target("pyi-makespec", scripts) is None


# --- soulstone badge: demon-boss mounts render the gem --------------------
def _card(uid: str) -> CodexUnitCard:
    """The Collection card for `uid` (Z0 merges mounts/gliders) or the first
    matching row anywhere, so the badge test uses the data the UI renders."""
    for rid in ("Z0", "Mounts", "Gliders"):
        for it in codex.units_by_region(rid, ingame_order=True):
            if it["id"] == uid:
                return CodexUnitCard(uid, it, 0, 1)
    raise AssertionError(f"{uid} not found in codex regions")


# the Niflelian-family mounts/gliders drop from the 4 soulstone demon bosses
_SOULSTONE_IDS = ("Mount_Skunk_06", "Mount_Crab_Demonic",
                  "Glider_Bat_Demon", "Glider_FlyingFish_Demon")


def test_soulstone_drop_predicate_matches_demon_mounts():
    """is_soulstone_drop is True exactly for the soulstone-farmed items."""
    for uid in _SOULSTONE_IDS:
        assert codex.is_soulstone_drop(_card(uid).data), uid
    # a plain mob-drop mount (Ponogian Skunk drops from Skunk_Z1W_FS) and a
    # vendor mount are not soulstone drops
    assert not codex.is_soulstone_drop(_card("Mount_Skunk_05").data)
    assert not codex.is_soulstone_drop(_card("Mount_Goat_06").data)


def test_soulstone_cards_show_gem_instead_of_sword():
    """Soulstone-farmed mounts badge the magenta gem; the plain mob sword
    never doubles up in the same slot."""
    for uid in _SOULSTONE_IDS:
        card = _card(uid)
        assert not card.soulstone_ico.isHidden(), uid      # gem shown
        assert card.mob_ico.isHidden(), uid                # sword suppressed


def test_plain_mob_drop_card_keeps_sword_badge():
    """A regular mob-dropped mount keeps the sword badge and shows no gem."""
    card = _card("Mount_Skunk_01")   # Primevallean Skunk (plain mob drop)
    assert not card.mob_ico.isHidden()
    assert card.soulstone_ico.isHidden()


def test_source_badge_slot_gives_priority_to_the_achievement():
    """One source badge per slot: Mount_Skunk_05 is BOTH an achievement
    reward (Valley of the Eternal Dungeons) and a mob drop, so the slot shows
    the achievement and the sword stays off — the same rule the vendor case
    pins. It gained that reward after the plain-mob case above was written,
    which is why that case uses a drop with no achievement on it."""
    card = _card("Mount_Skunk_05")
    assert not card.achievement_ico.isHidden()
    assert card.mob_ico.isHidden()
    assert card.soulstone_ico.isHidden()


def test_vendor_mount_shows_neither_mob_badge():
    """A vendor-sold mount (Niflelian Goat) carries neither the sword nor the
    gem — its vendor badge takes the source slot."""
    card = _card("Mount_Goat_06")
    assert card.mob_ico.isHidden()
    assert card.soulstone_ico.isHidden()


def test_soulstone_tooltip_names_the_source():
    """The card tooltip surfaces the soulstone source alongside the drop
    count, mirroring the badge ('Dropped by 4 Mobs (Soulstones)')."""
    tip = _card("Mount_Skunk_06").toolTip()
    assert "Dropped by 4 Mobs (Soulstones)" in tip
    tip = _card("Mount_Skunk_05").toolTip()
    assert "Dropped by 4 Mobs" in tip and "Soulstones" not in tip


def test_card_tooltip_skips_visible_state_and_click_hints():
    """The card already shows its name, badges, and hidden state (eye-off
    icon + dimming), so the hover tooltip drops the Status line and the
    left/right-click hints — it keeps the raw id plus drop/achievement info."""
    tip = _card("Mount_Skunk_06").toolTip()
    assert tip.startswith("ID: Mount_Skunk_06"), tip
    assert "Status" not in tip, tip
    assert "Left-click" not in tip and "Right-click" not in tip, tip
    assert "Dropped by 4 Mobs (Soulstones)" in tip
    # a hidden card conveys its state visually — no Status line needed
    card = _card("Mount_Skunk_06")
    card.active = False
    card.set_active(False)
    tip = card.toolTip()
    assert "Status" not in tip, tip
    assert "Hidden" not in tip, tip


def test_cosmetic_font_warning_filter(capsys):
    """The startup message handler drops Qt's cosmetic
    'QFont::setPointSize: Point size <= 0' warning (the app QSS sets
    font-size in px, so every widget font has pointSize -1 and Qt's
    Windows font resolution can internally call setPointSize(-1)) and the
    benign 'QWindowsWindow::setGeometry: Unable to set geometry' clamp
    noise (a top-level window first shown smaller than its layout minimum;
    Windows clamps it and the window displays fine), and forwards every
    other message to stderr."""
    import farever_companion.app as m
    from PySide6 import QtCore

    prev = QtCore.qInstallMessageHandler(m._filter_cosmetic_qt_warnings)
    try:
        QtCore.qWarning(
            "QFont::setPointSize: Point size <= 0 (-1), "
            "must be greater than 0")
        QtCore.qWarning(
            "QFont::setPointSizeF: Point size <= 0 (-1), "
            "must be greater than 0")
        assert "setPointSize" not in capsys.readouterr().err
        QtCore.qWarning(
            "QWindowsWindow::setGeometry: Unable to set geometry "
            "200x64+960+456 on QWidgetWindow on \"AW2725DM\". "
            "Resulting geometry: 200x160+960+456")
        assert "setGeometry" not in capsys.readouterr().err
        # unrelated warnings still reach stderr
        QtCore.qWarning("QPainter::setRenderHint: Painter not active")
        assert "Painter not active" in capsys.readouterr().err
    finally:
        QtCore.qInstallMessageHandler(prev)


# ======================================================================
# test_ui_layering
# ======================================================================

import ast
import pathlib

import pytest

PKG_DIR = pathlib.Path(__file__).resolve().parents[1] / "farever_companion"
UI_DIR = PKG_DIR / "ui"

# 800 when control_panel.py was 799; the v0.3.3 craft/loot/codex commit
# grew it past that with real shell code (self-update installer, brand
# tinting, mouse-back nav). Raised to 1200 on 2026-10-06 (see the budget note in AGENTS.md): at
# 840 the cap had stopped being a god-object guard and become a split
# TARGET. Every file it pushed a fragment out of was left 650-840 lines,
# so those fragments (68-630 lines, ONE consumer each) existed only to
# hold the number down, and each paid for itself with delegates, mid-file
# imports and re-export shims pointing back at its own owner. 1200 clears
# the largest single-concern file the app has (the Run Timer window with
# its render + diagnostics halves, 1063) and is still ~40% under the
# 2045-line god-object it was split from. What must stay split still is:
# settings (5226) and the dummy/test family (1950) are separate concerns,
# not budget artifacts.
MAX_UI_LINES = 1200

# Dev-only tools that never ship, exempt from the budget the SHIPPED ui has to
# meet. EMPTY on purpose: the one entry this ever held (the icon/overlay preview
# gallery) now lives outside the package entirely, in build_tools/dev/, loaded by
# file path via nav_registry.load_dev_page - so no ui file needs an exemption for
# it, and a frozen build cannot reach it at all. Add a file here ONLY when it
# provably cannot load in a frozen build.
DEV_ONLY_FILES = ()

# Everything under ui/ except the dev-only tools above.
UI_FILES = [p for p in sorted(UI_DIR.rglob("*.py"))
            if p.name not in DEV_ONLY_FILES]

# The memory layer (matched on the dotted tail so relative and absolute imports
# both count). Pages drive self.model; they never touch these directly.
# game_attach.py owns the session lifecycle (it may import Proc) and is exempt.
FORBIDDEN_TAILS = (
    "core.proc", "core.hl", "core.scene", "core.attributes",
    "core.player",
)
PAGE_FILES = sorted((UI_DIR / "pages").glob("*.py")) + \
    sorted((UI_DIR / "pages" / "codex").glob("*.py")) + \
    sorted((UI_DIR / "pages" / "items").glob("*.py")) + \
    sorted((UI_DIR / "pages" / "craft").glob("*.py"))


def test_dev_pages_live_outside_the_shipped_package():
    """A dev-only page must not sit inside `farever_companion/` again.

    Inside the package it would need the line-budget exemption above, would be
    one `import` away from shipping, and would have to be git-ignored to stay
    local — the state this moved out of. The app finds it by path instead, and
    a frozen build finds nothing (which is what hides the nav item).
    """
    from farever_companion.ui.nav_registry import dev_page_path

    assert DEV_ONLY_FILES == ()
    assert not (UI_DIR / "pages" / "devicons.py").exists()
    path = dev_page_path("devicons")
    if path is not None:            # a checkout without build_tools/dev/ is fine
        assert path.parent.name == "dev" and path.parent.parent.name == "build_tools"
        assert path.is_file()
    assert dev_page_path("nonesuch") is None


@pytest.mark.parametrize("path", UI_FILES, ids=lambda p: p.name)
def test_ui_file_under_line_budget(path):
    n = len(path.read_text(encoding="utf-8").splitlines())
    assert n <= MAX_UI_LINES, (
        f"{path.relative_to(UI_DIR)} is {n} lines (budget {MAX_UI_LINES}). "
        "Move a coherent concern out (a page mixin under ui/pages/, or a "
        "standalone module beside it) rather than letting one file reabsorb it. "
        "Shared widget libraries and overlays split the same way - the budget "
        "measures one file, not one concern.")


def test_dev_only_exemptions_still_exist():
    """A renamed or deleted dev-only file must not leave a silent exemption
    behind - the budget would quietly stop covering whatever replaced it."""
    names = {p.name for p in UI_DIR.rglob("*.py")}
    for name in DEV_ONLY_FILES:
        assert name in names, (
            f"{name} is exempted from the UI line budget but no longer exists "
            "- update DEV_ONLY_FILES")


@pytest.mark.parametrize("path", PAGE_FILES, ids=lambda p: p.name)
def test_pages_do_not_import_memory_layer(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    targets = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            targets.add(mod)
            targets.update(f"{mod}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Import):
            targets.update(a.name for a in node.names)
    offenders = [t for t in targets if any(t.endswith(tail) for tail in FORBIDDEN_TAILS)]
    assert not offenders, (
        f"{path.name} imports the memory layer {sorted(offenders)}; pages read "
        "from LiveModel (self.model) only.")


# ======================================================================
# small single-consumer UI modules
# ======================================================================

# A tiny module with one consumer is not a ban, it is a census.
#
# Measured 2026-10-06: 149 modules under `ui/`, and 95 of them are imported
# by exactly ONE other module. That shape is normal here - a page package
# composes its own facets (`settings/__init__.py` builds one settings mixin
# per file) and `control_panel.py` assembles the pages - so "more than one
# consumer" cannot be the rule. What is NOT normal is doing that while ALSO
# sitting far under the line budget: then the only thing that put the code in
# its own file was a mechanical split. `ui/pages/items/family_glyphs.py` (now
# folded away) was exactly that - 19 lines, one real consumer, filed under the
# package that did not use it, and its own docstring claimed a second consumer
# that existed only as a dead `# noqa: F401` re-export in the parent.
#
# So the modules below are the acknowledged small single-consumer ones, each
# with the reason it is a concern of its own. A NEW module that lands in this
# shape is red until it gains a second consumer, folds into the module that
# imports it, or records its reason here. The importer count comes from
# tests/affected.py (re-export aware), so this census and the narrowed test
# run share ONE definition of "who imports this".
# Deliberately NOT derived from MAX_UI_LINES: that is a god-object guard (a
# size CEILING for one file), this is a fragment test (a size FLOOR for a
# module nobody else needs) - deriving one from the other makes raising the
# ceiling silently widen the census, which is what happened when the cap
# went to 1200 and this became 171.
_FRAGMENT_LINE_CAP = 120

_SMALL_SINGLE_CONSUMER_OK = {
    "farever_companion/ui/pages/log.py":
        "one page mixin - control_panel composes one per NAV entry",
    "farever_companion/ui/pages/craft/tiles.py":
        "the craft recipe-list delegate, split from craft/detail.py at "
        "the budget",
    "farever_companion/ui/shutdown.py":
        "the ordered teardown (save the fight, then stop the workers) split "
        "from control_panel.py at the 840-line budget",
    "farever_companion/ui/pages/items/enchants_conv_gifts.py":
        "the Trades card's gift list - a column of its own beside the "
        "twelve-pair matrix, split from enchants_rows.py at the budget",
    "farever_companion/ui/pages/combat_paint.py":
        "the dev-only open-summary paint counter for the DPS Analysis "
        "page, split from combat_page.py at the budget",
}


@pytest.fixture(scope="module")
def small_single_consumer_ui_modules():
    """{ui module path: sorted consumers} for the modules under the fragment
    cap that at most one other module imports."""
    texts = affected._project_sources()
    importers = affected.module_importers(texts)
    found = {}
    for rel, text in texts.items():
        if not rel.startswith("farever_companion/ui/") or not rel.endswith(".py"):
            continue
        if len(text.splitlines()) >= _FRAGMENT_LINE_CAP:
            continue
        module = affected._module_name(rel)
        consumers = importers.get(module, set()) - {module}
        if len(consumers) <= 1:
            found[rel] = sorted(consumers)
    return found


def test_small_ui_modules_with_one_consumer_are_registered(
        small_single_consumer_ui_modules):
    """A small single-consumer module is an accidental split until it says
    otherwise: give it a second consumer, fold it into its only importer, or
    register why it is a concern of its own."""
    unregistered = sorted(p for p in small_single_consumer_ui_modules
                          if p not in _SMALL_SINGLE_CONSUMER_OK)
    assert not unregistered, (
        "these UI modules are under {} lines and at most one module imports "
        "them, so nothing but a mechanical split explains the file: {}. Move "
        "each into the file that imports it (or give it a second consumer), or "
        "add it to _SMALL_SINGLE_CONSUMER_OK with the reason it is a concern "
        "of its own.".format(_FRAGMENT_LINE_CAP, unregistered))


def test_registered_small_single_consumer_ui_modules_still_qualify(
        small_single_consumer_ui_modules):
    """Both directions: an entry with no reason is a silent exemption, and a
    stale entry must not outlive the module it excuses."""
    for rel, reason in sorted(_SMALL_SINGLE_CONSUMER_OK.items()):
        assert reason.strip(), f"{rel} is registered with no reason"
        assert rel in small_single_consumer_ui_modules, (
            f"{rel} no longer qualifies - it gained a consumer, moved, or grew "
            f"past {_FRAGMENT_LINE_CAP} lines - so drop its entry")


# ======================================================================
# test_open_overlays_hygiene
# ======================================================================

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from farever_companion import config
from farever_companion.config import Settings


@pytest.fixture()
def moddata(tmp_path, monkeypatch):
    monkeypatch.setenv("FAREVER_MODDATA_DIR", str(tmp_path))
    (tmp_path / "dps").mkdir(exist_ok=True)
    return tmp_path


def test_every_hud_overlay_declares_where_it_exists():
    """One placement row per HUD window, checked in both directions.

    A registered window with no row is a window whose placement nobody wrote —
    which is how the dummy HUD spent a release appearing inside dungeons — and
    a row with no window is a rule that can never run. The old loop kept this
    same knowledge as code: a tuple here, an `if key == "dps"` there, an
    `if key == "dummy"` after it.
    """
    from farever_companion.ui.overlay_manager import HUD_OVERLAYS
    from farever_companion.ui.overlay_rules import HUD_PLACES

    undeclared = [k for k in HUD_OVERLAYS if k not in HUD_PLACES]
    assert not undeclared, (
        f"HUD_OVERLAYS keys with no HUD_PLACES row: {undeclared}. Every window "
        f"must declare where it exists; one without a row silently inherits "
        f"whatever the loop happens to do for unknown keys.")
    ghost = [k for k in HUD_PLACES if k not in HUD_OVERLAYS]
    assert not ghost, (
        f"HUD_PLACES rows for keys that are not HUD_OVERLAYS: {ghost}. A row "
        f"nothing can ask about reads as coverage while gating nothing.")


def test_every_setting_a_place_row_names_actually_exists():
    """The other half of a row being real: its flags are read with
    `getattr(settings, name, default)`, so a typo'd name is not a crash — it is
    a gate that never fires and never says so. That is the same "quietly
    differs from its neighbours" failure the rows exist to prevent, one field
    deep, so the names are checked against their real homes: the boolean
    Settings fields, and the legacy `open_overlay_<key>` aliases.
    """
    from dataclasses import fields

    from farever_companion.config.model import Settings
    from farever_companion.config.store import _PROP_MAP
    from farever_companion.ui.overlay_rules import HUD_PLACES

    fields_named = {f.name for f in fields(Settings)}
    broken = []
    for key, place in HUD_PLACES.items():
        for name in (place.instances_only, place.dummy_auto):
            if name is not None and name not in fields_named:
                broken.append(f"{key}: {name!r} is not a Settings field")
        if place.card is not None and place.card not in _PROP_MAP:
            broken.append(f"{key}: {place.card!r} has no persisted alias")
    assert not broken, (
        f"HUD_PLACES rows naming settings that do not exist: {broken}. Each "
        f"would read its fallback forever — a row that looks declared while "
        f"gating nothing.")


def test_one_table_decides_where_each_hud_exists():
    """The whole placement spec, read the way the loop reads it.

    Every assertion below used to be a hand-written branch in
    `overlay_manager._combat_tick` (Rule D's tuple, Rule E's `if key == "dps"`,
    Rule F's `if key == "dummy"`) — three neighbours answering one question
    three ways. As rows they can be compared at a glance, and the answers that
    differ now say why.
    """
    from farever_companion.ui.overlay_rules import (hud_allowed_places,
                                                    hud_build_anywhere,
                                                    hud_instance_only,
                                                    hud_place_hidden,
                                                    hud_rule_owns_showing)

    def hidden(key, s, *, inside=False, dummy=False):
        return hud_place_hidden(s, key, in_instance=inside, at_dummy=dummy)

    class _S:
        open_overlay_dungeon = True
        open_overlay_speedrun = True
        open_overlay_dummy = False
        dps_dummy_auto = True
        dps_instances_only = False

    s = _S()

    # the instance-only pair: nowhere but an instance, and the card must be on
    for key in ("dungeon", "speedrun"):
        assert hud_instance_only(key) is True
        assert hud_rule_owns_showing(key) is True      # the rule opens it, not a click
        assert hidden(key, s) is True
        assert hidden(key, s, dummy=True) is True
        assert hidden(key, s, inside=True) is False
    # "may this be SEEN here" is not "must this EXIST here". The Run Timer
    # declares the second: RUN starts on a proven outside -> inside edge and
    # nothing else, so its HIDDEN ticks out in the world are the only witness
    # of the outside half — drop it from the staggered build and the window is
    # created on the very tick the edge has already passed, which is a clock
    # that can never start. The Dungeon HUD's off-screen ticks do no work, so
    # it keeps the ordinary drop-when-out-of-place rule.
    assert hud_build_anywhere("speedrun") is True
    assert hud_build_anywhere("dungeon") is False
    assert hud_build_anywhere("dps") is False
    assert hidden("speedrun", s) is True             # ...and it is still hidden

    s.open_overlay_dungeon = False                     # card off: never resurrected
    assert hidden("dungeon", s) is True
    assert hidden("dungeon", s, inside=True) is True
    s.open_overlay_dungeon = True

    # entity/map exist everywhere but an instance (Rule C, now a row rather
    # than a `key in ("map", "entity")` test the tick wrote twice): a dungeon
    # hides them, and the user's own card click is what shows them
    for key in ("entity", "map"):
        assert hud_instance_only(key) is False
        assert hud_rule_owns_showing(key) is False
        assert hidden(key, s) is False
        assert hidden(key, s, dummy=True) is False
        assert hidden(key, s, inside=True) is True

    # the meter: everywhere while "Instances Only" is off
    assert hud_rule_owns_showing("dps") is False
    assert hidden("dps", s) is False
    assert hidden("dps", s, inside=True) is False
    assert hidden("dps", s, dummy=True) is False

    # ...narrowed to instances when it is on. No dummy logic: the bench is
    # the Test Dummy HUD's seat, so the meter stays hidden at a dummy whether
    # that board is up or not.
    s.dps_instances_only = True
    assert hidden("dps", s) is True                    # open world, no dummy
    assert hidden("dps", s, inside=True) is False      # a dungeon or a rift
    assert hidden("dps", s, dummy=True) is True        # the bench it keeps no longer...
    s.open_overlay_dummy = True                        # ...either way
    assert hidden("dps", s, dummy=True) is True
    s.open_overlay_dummy = False
    s.dps_instances_only = False

    # the dummy HUD: the bench and nowhere else, never an instance
    assert hidden("dummy", s, dummy=True) is True      # card off
    s.open_overlay_dummy = True
    assert hud_rule_owns_showing("dummy") is True
    assert hidden("dummy", s, dummy=True) is False
    assert hidden("dummy", s) is True                  # open world, no dummy
    assert hidden("dummy", s, dummy=True, inside=True) is True
    assert hidden("dummy", s, inside=True) is True

    # Auto On off: an ordinary overlay outside an instance — the instance half
    # of the row is not that toggle's to give away
    s.dps_dummy_auto = False
    assert hidden("dummy", s) is False
    assert hidden("dummy", s, dummy=True) is False
    assert hidden("dummy", s, inside=True) is True
    s.dps_dummy_auto = True

    # PVE Flag Run zone: the PVE Flag Run HUD and its dedicated map show when
    # their card is on, for everyone (release builds too). The Entity HUD, the
    # normal minimap and other HUDs stay hidden.
    assert hidden("pve_flag_run", s) is True
    assert hud_place_hidden(s, "pve_flag_run", in_instance=False, at_dummy=False,
                            in_pve_flag_run=True) is True
    s.open_overlay_pve_flag_run = True
    assert hud_place_hidden(s, "pve_flag_run", in_instance=False, at_dummy=False,
                            in_pve_flag_run=True) is False
    s.open_overlay_pve_flag_run = False
    assert hud_place_hidden(s, "dungeon", in_instance=False, at_dummy=False,
                            in_pve_flag_run=True) is True
    assert hud_place_hidden(s, "entity", in_instance=False, at_dummy=False,
                            in_pve_flag_run=True) is True
    # The normal minimap is hidden in the zone: the dedicated map replaces it.
    assert hud_place_hidden(s, "map", in_instance=False, at_dummy=False,
                            in_pve_flag_run=True) is True
    # The dedicated PVE Flag Run map: card off = hidden, card on = shown in
    # the zone only.
    assert hud_place_hidden(s, "pve_flag_run_map", in_instance=False, at_dummy=False,
                            in_pve_flag_run=True) is True
    s.open_overlay_pve_flag_run_map = True
    assert hud_place_hidden(s, "pve_flag_run_map", in_instance=False, at_dummy=False,
                            in_pve_flag_run=True) is False
    assert hud_place_hidden(s, "pve_flag_run_map", in_instance=False, at_dummy=False) is True
    s.open_overlay_pve_flag_run_map = False
    # The event lobby behaves the same: entity and map hidden, dedicated map
    # appears there too.
    assert hud_place_hidden(s, "entity", in_instance=False, at_dummy=False,
                            in_pve_flag_run=True, in_pve_flag_run_lobby=True) is True
    assert hud_place_hidden(s, "map", in_instance=False, at_dummy=False,
                            in_pve_flag_run=True, in_pve_flag_run_lobby=True) is True
    s.open_overlay_pve_flag_run_map = True
    assert hud_place_hidden(s, "pve_flag_run_map", in_instance=False, at_dummy=False,
                            in_pve_flag_run=True, in_pve_flag_run_lobby=True) is False
    s.open_overlay_pve_flag_run_map = False

    # a key with no row has no placement opinion: the needles, anything the
    # menu rules judge on their own
    assert hud_allowed_places(s, "compass") is None
    assert hud_rule_owns_showing("compass") is False
    assert hidden("compass", s) is False
    assert hidden("compass", s, inside=True) is False


def test_at_training_dummy_reads_the_tracker_and_the_setting():
    """The gate's dummy half is the tracker's own radius verdict: it must pass
    the CONFIGURED radius (dps_dummy_range) through, answer False without a
    tracker, and never raise on a half-shaped one — an unreadable radius is
    never evidence of being at a dummy."""
    from farever_companion.ui.overlay_rules import (_at_training_dummy,
                                                    DUMMY_RANGE_M)

    class _T:
        def __init__(self, dist):
            self._d = dist
            self.seen = None

        def dummy_within(self, rng):
            self.seen = rng
            return self._d is not None and self._d <= rng

    class _M:
        def __init__(self, t):
            self.dps = t

    class _S:
        dps_dummy_range = 15

    near = _T(12.0)
    assert _at_training_dummy(_M(near), _S()) is True
    assert near.seen == 15                      # the setting, not the default
    assert _at_training_dummy(_M(_T(40.0)), _S()) is False
    assert _at_training_dummy(_M(None), _S()) is False         # no tracker
    assert _at_training_dummy(None, _S()) is False             # detached model

    class _Broken:
        def dummy_within(self, rng):
            raise RuntimeError("read failed")

    assert _at_training_dummy(_M(_Broken()), _S()) is False
    assert _at_training_dummy(_M(object()), _S()) is False     # no predicate

    # a settings double with no such field falls back to the module default
    fallback = _T(4.0)
    assert _at_training_dummy(_M(fallback), object()) is True
    assert fallback.seen == DUMMY_RANGE_M == 10.0


def test_every_hud_overlay_has_persistence_mapping():
    """A HUD_OVERLAYS key without a _PROP_MAP alias would still be toggled in
    the UI, but request() would silently fail to persist its intent (the
    hasattr check in OverlayManager.request skips it) — the silent-drop half
    of the combat leak."""
    from farever_companion.ui import overlay_manager

    for key in overlay_manager.HUD_OVERLAYS:
        if key == "devscanner":
            continue   # dev tool: deliberately not persisted
        alias = f"open_overlay_{key}"
        assert alias in config._PROP_MAP, (
            f"{alias} has no persistence mapping; toggling it would not "
            f"survive a restart")
        target, sub = config._PROP_MAP[alias]
        assert target == "open_overlays"
        assert sub == key
        assert sub in config.OPEN_STATE_OVERLAYS


def test_hud_embeds_render_at_their_in_game_size(moddata):
    """A dev HUD tab must show the overlay at the size it takes in game.

    Each HUD tab re-parents the REAL overlay into the page's body layout,
    which had nothing constraining it — so Qt handed the widget the whole
    body and every HUD rendered full-bleed (measured 2026-09-25: the SpeedRun
    HUD, 330x200 in game, and the Entity HUD both came out 1376x822). The page
    pins the size the overlay reports for itself and sits it top-left, like
    the floating window sits on the game.
    """
    from farever_companion.ui.nav_registry import load_dev_page

    dev = load_dev_page("devicons")
    if dev is None:
        pytest.skip("no build_tools/dev/devicons.py in this checkout")

    from tests.qt_helpers import drain_deleted

    page = dev.DevIconsPage(None, Settings.load())
    page.resize(1400, 900)
    page.show()
    drain_deleted()
    try:
        for label, attr in (("Entity HUD (1:1)", "_entity_hud"),
                            ("Dungeon HUD (1:1)", "_dungeon_hud"),
                            ("Top DPS HUD (1:1)", "_dps_hud"),
                            ("Run Timer HUD (1:1)", "_speedrun_hud")):
            page._mode_cb.setCurrentText(label)
            for _ in range(6):
                QtWidgets.QApplication.processEvents()
            hud = getattr(page, attr)
            size = hud.ingame_size()
            assert hud.minimumWidth() == hud.maximumWidth() == size.width()
            assert hud.minimumHeight() == hud.maximumHeight() == size.height()
            # not full-bleed: the body layout can no longer stretch it
            assert size.width() < page._body.width() // 2
            # top-left, where the floating window sits
            assert hud.mapTo(page, hud.rect().topLeft()).x() < 40
    finally:
        dev._remove_dev_patches()      # leave no global patch behind
        destroy(page)


def test_speedrun_dev_tab_freezes_its_clock_and_walks_both_scenarios(moddata):
    """The SpeedRun preview must stop ticking, and must show BOTH states.

    One live tick is a full re-render — every label re-styled, then a fit
    resize — so the overlay's 50 ms poll repainted the whole tab forever, which
    reads as flashing. The preview now freezes once its scripted fight is over
    (the last frame stays on screen) and re-opening the tab replays it. The
    scenarios alternate per OPEN, not per _refresh: the HUD is rebuilt on every
    entry, so a counter on the instance never advanced and the finished "kill"
    state could never be seen.
    """
    from farever_companion.ui.nav_registry import load_dev_page

    dev = load_dev_page("devicons")
    if dev is None:
        pytest.skip("no build_tools/dev/devicons.py in this checkout")

    from tests.qt_helpers import drain_deleted

    page = dev.DevIconsPage(None, Settings.load())
    page.resize(1400, 900)
    page.show()          # the HUD's tick starts a run only while it is visible
    drain_deleted()
    try:
        page._mode_cb.setCurrentText("Run Timer HUD (1:1)")
        drain_deleted()
        hud = page._speedrun_hud
        assert hud._scenario == "running"
        assert hud._poll.isActive()                  # live while simulating
        # drain the scripted beats, then the settle timer's own freeze
        while hud._beats:
            hud._beat()
        assert hud._settle.isActive()                # freeze is scheduled
        hud._freeze_clocks()
        assert not hud._poll.isActive()              # …and stops the re-render
        assert "clocks frozen" in hud.scenario_label()
        # the digits are the frozen mid-fight frame
        assert hud.time_lbl.text() != "00:00.000"
        # re-opening the tab replays the other scenario, live again
        page._mode_cb.setCurrentText("Entity HUD (1:1)")
        page._mode_cb.setCurrentText("Run Timer HUD (1:1)")
        drain_deleted()
        hud = page._speedrun_hud
        assert hud._scenario == "kill"
        assert hud._poll.isActive()
        # the scripted beats are real timers (700 + 900 ms) and the kill is
        # detected by the live tick, so let wall-clock time pass
        import time
        deadline = time.monotonic() + 2.8      # 700 + 900 ms beats, then settle
        while time.monotonic() < deadline:
            QtWidgets.QApplication.processEvents()
        # the kill ended the run, and the short post-finish settle froze it:
        # a finished run has nothing left to watch
        assert hud.timer.last is not None
        assert not hud._poll.isActive()
        # the finished state rendered: gold NEW BEST + its LAST row
        assert "NEW BEST" in hud.time_sub.text()
        assert "LAST" in hud.time_sub.text()
    finally:
        dev._remove_dev_patches()
        destroy(page)


def test_prop_map_covers_exactly_the_declared_keys():
    """The declared open-state key set and the alias table must agree — an
    alias with no key means dead persistence; a key with no alias means an
    unpersistable toggle."""
    mapped = {sub for target, sub in config._PROP_MAP.values()
              if target == "open_overlays"}
    assert mapped == set(config.OPEN_STATE_OVERLAYS)


def test_load_strips_combat_without_experimental(moddata):
    (moddata / "settings.json").write_text(json.dumps({
        "open_overlays": ["entity", "combat"],
    }), encoding="utf-8")
    assert "combat" not in Settings.load().open_overlays
    # the experimental branch that once admitted this key no longer exists


def test_load_strips_unknown_leftover_keys(moddata):
    """A removed/renamed overlay key must never resurrect its window."""
    (moddata / "settings.json").write_text(json.dumps({
        "open_overlays": ["entity", "legacy_radar", "combat"],
    }), encoding="utf-8")
    assert Settings.load().open_overlays == ["entity"]


def test_load_strips_combat_even_under_experimental(moddata, monkeypatch):
    """The dev combat readout was removed outright ("remove old combat state
    dev"), which also deleted the FAREVER_EXPERIMENTAL branch that used to let
    its leftover flag through — so the env var must no longer resurrect it."""
    monkeypatch.setenv("FAREVER_EXPERIMENTAL", "1")
    (moddata / "settings.json").write_text(json.dumps({
        "open_overlays": ["entity", "combat"],
    }), encoding="utf-8")
    assert "combat" not in Settings.load().open_overlays


def test_hygiene_does_not_touch_healthy_settings(moddata):
    (moddata / "settings.json").write_text(json.dumps({
        "open_overlays": ["dps", "entity", "map"],
    }), encoding="utf-8")
    assert Settings.load().open_overlays == ["dps", "entity", "map"]


def test_roundtrip_preserves_user_intent(moddata):
    s = Settings()
    s.open_overlay_entity = True
    s.open_overlay_dps = True
    s.open_overlay_map = False
    s.open_overlay_speedrun = True
    s.save()
    s2 = Settings.load()
    assert s2.open_overlay_entity is True
    assert s2.open_overlay_dps is True
    assert s2.open_overlay_speedrun is True
    assert s2.open_overlay_map is False


def test_activity_log_never_touches_the_widget_from_a_capture_thread(moddata):
    """A log line from a capture thread must be queued, never written to the
    widget from that thread.

    The bridge's UDP loop (first ten hits, then a health line every 50 events),
    the DLL-free scanner and the drain canary all call log() from their own
    threads, and ControlPanel.log appends to a QPlainTextEdit. That off-thread
    append is what corrupted Qt's state and faulted later inside an unrelated
    allocation — the reported access violation in QThread.__init__, mid-fight.
    """
    import threading
    import time

    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel
    from tests.qt_helpers import drain_deleted

    cp = ControlPanel(Settings())
    try:
        view = QtWidgets.QPlainTextEdit()
        cp.log_view = view                      # the log page's widget
        seen = []                               # (line, thread name)
        real = view.appendPlainText

        def spy(line):
            seen.append((str(line), threading.current_thread().name))
            return real(line)

        view.appendPlainText = spy
        worker = threading.Thread(target=cp.log,
                                  args=("bridge: live events streaming",),
                                  name="fake-bridge-ipc")
        worker.start()
        worker.join(5)
        # The worker thread must not have touched the widget at all ...
        assert seen == []
        # ... and the line still lands, on the GUI thread, once the loop spins.
        for _ in range(50):
            QtWidgets.QApplication.processEvents()
            if seen:
                break
            time.sleep(0.02)
        assert seen, "queued log line never reached the Activity Log"
        assert seen[0][1] == "MainThread"
        assert "bridge: live events streaming" in seen[0][0]
    finally:
        try:
            cp.attach_ctl.stop()
        except Exception:
            pass
        destroy_panel(cp)
        drain_deleted()


def test_overlay_window_close_syncs_card_and_setting(moddata):
    """Closing an overlay window must uncheck its card in the same pass.

    _on_closed used to sync_cards() BEFORE flipping the setting to False,
    so the card re-synced to the stale True while the disk went OFF — the
    window looked enabled until the next launch, when it rebuilt as OFF
    and the user had to "turn it back on"."""
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel
    from tests.qt_helpers import drain_deleted

    import types
    s = Settings()
    s.open_overlay_entity = True
    s.save()
    cp = ControlPanel(s)
    try:
        cp.overlay_mgr.open_startup_overlays()
        drain_deleted()
        # Startup only records intent now (no pre-locate builds): simulate
        # the locate, then drain the staggered restore synchronously.
        assert cp.overlay_mgr.overlays.get("entity") is None
        assert "entity" in cp.overlay_mgr._pending_opens
        cp.overlay_mgr.model = types.SimpleNamespace(
            player_addr=0x1234,
            # Default Settings opens the minimap too; its 33 ms canvas timer
            # reads these. The real model answers None at the menu, which the
            # canvas handles as "Waiting for player" — a stub without them
            # crashed refresh_fast the first time the timer landed inside
            # this test's event-loop window (order-dependent failure).
            player_xyz=lambda: None,
            player_heading=lambda: 0.0)
        cp.overlay_mgr.on_located(True)
        cp.overlay_mgr._drain_stagger_sync()
        drain_deleted()
        cards = cp.overlay_mgr.cards.get("entity", [])
        assert cards and cards[0].isChecked() is True
        ov = cp.overlay_mgr.overlays.get("entity")
        assert ov is not None
        # on_located clears the pre-locate deferral set once the player
        # resolves: an X-close after that is a real user intent-off,
        # not a lifecycle close, so it must persist.
        assert "entity" not in cp.overlay_mgr._pending_opens
        ov.close()
        drain_deleted()
        assert s.open_overlay_entity is False
        assert cards[0].isChecked() is False
        assert "entity" not in Settings.load().open_overlays
    finally:
        # Stop the attach watcher + join its locate worker: timers keep
        # ticking after close() and a worker in flight at interpreter exit
        # aborts the process ("destroyed while still running").
        try:
            cp.attach_ctl.stop()
        except Exception:
            pass
        destroy_panel(cp)
        drain_deleted()


def test_devicons_nav_respects_show_devicons(moddata):
    """_refresh_nav_visibility must not force the Dev Icons nav item visible.

    The item is owned by _apply_sidebar_element_visibility (show_devicons +
    the dev gate); the generic not-in-disabled_pages rule used to re-show it
    on every refresh, making the Settings -> Pages toggle decorative."""
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel
    from tests.qt_helpers import drain_deleted

    for on, hidden in ((False, True), (True, False)):
        s = Settings()
        s.show_devicons = on
        s.save()
        cp = ControlPanel(s)
        try:
            drain_deleted()
            cp._refresh_nav_visibility()
            di = cp._nav_items.get("devicons")
            assert di is not None
            assert di.isHidden() is hidden
        finally:
            try:
                cp.attach_ctl.stop()
            except Exception:
                pass
            destroy_panel(cp)
            drain_deleted()


def test_settings_audit_logs_saves_and_abnormal_loads(moddata, monkeypatch):
    """Every settings.json write leaves a forensic line (state + call path)
    in settings_audit.log, and a missing/corrupt file at startup leaves a
    load line — while a healthy load stays a pure read with no log I/O.

    Opt-in: normal runs write no log files into the user's moddata folder, so
    a debug session (or this test) asks for the audit explicitly.
    """
    monkeypatch.setenv("FAREVER_SESSION_AUDIT", "1")

    from farever_companion.config import Settings

    log_path = moddata / "settings_audit.log"
    s = Settings()
    s.open_overlay_dps = True
    s.save()
    log = log_path.read_text(encoding="utf-8")
    assert " save " in log and "'dps'" in log and "by=" in log

    (moddata / "settings.json").unlink()
    s2 = Settings.load()          # missing file -> defaults + load line
    assert s2.open_overlay_dps is False
    log = log_path.read_text(encoding="utf-8")
    assert " load " in log and "missing" in log

    s2.open_overlay_dps = True
    s2.save()                     # file exists again from here on
    healthy_stamp = log_path.stat().st_mtime_ns
    Settings.load()               # healthy load: pure read, untouched log
    assert log_path.stat().st_mtime_ns == healthy_stamp

    for _ in range(310):          # bounded: oldest lines roll off
        s.open_overlay_map = not s.open_overlay_map
        s.save()
    assert len(log_path.read_text(encoding="utf-8").splitlines()) <= 300


def test_request_same_value_never_rewrites_settings(moddata):
    """Startup restore re-requests the persisted intent; when nothing changed
    that must not touch the disk — a full-file save from a stale copy is what
    let a second instance's launch wipe another's toggles."""
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel
    from tests.qt_helpers import drain_deleted

    s = Settings()
    s.open_overlay_entity = True
    s.open_overlay_speedrun = False
    s.save()
    before = (moddata / "settings.json").read_bytes()
    cp = ControlPanel(s)
    try:
        drain_deleted()
        cp.overlay_mgr.request("entity", True)    # already on: no write
        cp.overlay_mgr.request("speedrun", False)  # already off: no write
        drain_deleted()
        assert (moddata / "settings.json").read_bytes() == before
        assert s.open_overlay_entity is True
        assert s.open_overlay_speedrun is False
    finally:
        try:
            cp.attach_ctl.stop()
        except Exception:
            pass
        destroy_panel(cp)
        drain_deleted()


def test_persist_geometry_no_change_never_rewrites_settings(moddata):
    """Teardown paths persist geometry on every close; with nothing moved
    that must be a no-op or a stale copy rewrites newer disk state."""
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel
    from tests.qt_helpers import drain_deleted

    import types
    s = Settings()
    s.open_overlay_entity = True
    s.save()
    cp = ControlPanel(s)
    try:
        drain_deleted()
        cp.overlay_mgr.open_startup_overlays()
        drain_deleted()
        # Startup defers builds until locate: simulate it, then drain the
        # staggered restore synchronously.
        cp.overlay_mgr.model = types.SimpleNamespace(
            player_addr=0x1234,
            player_xyz=lambda: None,      # minimap timer: at-menu state
            player_heading=lambda: 0.0)
        cp.overlay_mgr.on_located(True)
        cp.overlay_mgr._drain_stagger_sync()
        drain_deleted()
        ov = cp.overlay_mgr.overlays.get("entity")
        assert ov is not None
        ov.persist_geometry()                     # first: may store position
        stamp = (moddata / "settings.json").stat().st_mtime_ns
        ov.persist_geometry()                     # second: nothing moved
        assert (moddata / "settings.json").stat().st_mtime_ns == stamp
    finally:
        try:
            cp.attach_ctl.stop()
        except Exception:
            pass
        destroy_panel(cp)
        drain_deleted()


def test_locate_does_not_burst_build_overlays(moddata):
    """located_changed must not build overlay windows itself.

    The Overlays page's handler used to request every enabled HUD
    synchronously on locate — the all-at-once burst in the same tick as the
    locate + DPS engine start. Post-locate restore is staggered through
    overlay_mgr.on_located (one overlay per tick); this handler must build
    nothing."""
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel
    from tests.qt_helpers import drain_deleted

    s = Settings()
    s.open_overlay_entity = True
    s.open_overlay_map = True
    s.open_overlay_dps = True
    s.save()
    cp = ControlPanel(s)
    try:
        drain_deleted()
        cp._set_overlay_cards_enabled(True)
        drain_deleted()
        assert cp.overlay_mgr.overlays.get("entity") is None
        assert cp.overlay_mgr.overlays.get("map") is None
        assert cp.overlay_mgr.overlays.get("dps") is None
        assert cp.overlay_mgr.overlays.get("dummy") is None
    finally:
        try:
            cp.attach_ctl.stop()
        except Exception:
            pass
        destroy_panel(cp)
        drain_deleted()


def _pan_canvas():
    """A bare _Canvas over a fake, movable player (no window, no timers)."""
    import types
    from farever_companion.config import Settings
    from farever_companion.ui.overlays.minimap import _Canvas

    s = Settings()
    pos = [[0.0, 0.0, 0.0]]
    model = types.SimpleNamespace(
        player_xyz=lambda: tuple(pos[0]),
        player_heading=lambda: 0.0,
        camera_yaw=lambda: 0.0,
        view_matrix=lambda: None,
    )
    return _Canvas(model, s), pos


def test_minimap_user_pan_survives_movement_when_snap_is_off(moddata):
    """Snap OFF is the opt-out: a right-drag pan is the user's explicit
    placement, so walking must not move it. Only TRACKER pans (pan_to)
    auto-clear on movement then; right-double-click re-centres by hand."""
    import types
    from PySide6 import QtCore

    canvas, pos = _pan_canvas()
    try:
        canvas.s.minimap_snap_player = False
        assert canvas._read_player() is True
        # User pan: sticks across movement.
        canvas._pan_x, canvas._pan_y = 50.0, -30.0
        canvas._tracking_pan = False
        canvas._pan_anchor = (0.0, 0.0)
        pos[0] = [10.0, 0.0, 0.0]
        assert canvas._read_player() is True
        assert (canvas._pan_x, canvas._pan_y) == (50.0, -30.0)
        # Tracker pan: clears on movement (re-centre on the character).
        canvas._tracking_pan = True
        canvas._pan_anchor = (0.0, 0.0)
        pos[0] = [20.0, 0.0, 0.0]
        assert canvas._read_player() is True
        assert (canvas._pan_x, canvas._pan_y) == (0.0, 0.0)
        # Right-double-click: manual re-centre of a user pan.
        canvas._pan_x, canvas._pan_y = 50.0, -30.0
        canvas._tracking_pan = False
        ev = types.SimpleNamespace(button=lambda: QtCore.Qt.RightButton)
        canvas.mouseDoubleClickEvent(ev)
        assert (canvas._pan_x, canvas._pan_y) == (0.0, 0.0)
    finally:
        canvas.deleteLater()


def test_minimap_pan_snaps_back_to_the_player_by_default(moddata):
    """Snap ON (the default): a panned view re-centres as soon as the player
    walks off the spot it was set from. The map used to stay panned for the
    rest of the session, which read as "the minimap does not follow me"."""
    canvas, pos = _pan_canvas()
    try:
        assert canvas.s.minimap_snap_player is True
        assert canvas._read_player() is True
        canvas._pan_x, canvas._pan_y = 50.0, -30.0
        canvas._tracking_pan = False
        canvas._pan_anchor = (0.0, 0.0)
        pos[0] = [10.0, 0.0, 0.0]
        assert canvas._read_player() is True
        assert (canvas._pan_x, canvas._pan_y) == (0.0, 0.0)
        # A pan placed while standing still is kept until the player moves.
        canvas._pan_x, canvas._pan_y = 40.0, -20.0
        canvas._pan_anchor = (10.0, 0.0)
        assert canvas._read_player() is True
        assert (canvas._pan_x, canvas._pan_y) == (40.0, -20.0)
    finally:
        canvas.deleteLater()


def test_entity_hud_tracks_the_last_death_like_the_minimap():
    """The HUD's LAST DEATH row follows the same wipe marker as the skull:
    the pre-overlay death is a baseline, a newer marker is a new corpse, the
    zone lock drops a corpse left behind, and the switch (off by default)
    gates tracking entirely."""
    import types

    from farever_companion.config import Settings
    from farever_companion.ui.overlays.entity_gather import EntityGatherMixin
    from farever_companion.ui.overlays.entity_render import EntityRenderMixin

    class _Host(EntityGatherMixin, EntityRenderMixin):
        pass

    s = Settings()
    assert s.entity_last_death is False      # off by default
    host = _Host()
    host.s = s
    host.model = types.SimpleNamespace(
        dps=types.SimpleNamespace(last_local_death_m=0.0))
    host._death_m = host._death_xyz = host._death_zone = None
    host._sel = None
    # the overlay's own group, which a dismissal hides. The real overlay owns
    # it (`entity_overlay.EntityOverlay.death_box`); this host only needs the
    # one method the mixin calls.
    host.death_box = types.SimpleNamespace(hide=lambda: None)

    host._track_last_death("Z1", (1.0, 2.0, 3.0))
    assert host._death_xyz is None           # switch off: nothing tracked
    s.entity_last_death = True
    host._track_last_death("Z1", (1.0, 2.0, 3.0))
    assert host._death_xyz is None           # opened mid-session: baseline
    host.model.dps.last_local_death_m = 5.0
    host._track_last_death("Z1", (4.0, 5.0, 6.0))
    assert host._death_xyz == (4.0, 5.0, 6.0)
    assert host._death_zone == "Z1"
    # standing on the corpse is a plain 0m row: there is no distance rule
    spec = host._last_death_spec((10.0, 0.0, 0.0), 0.0, 0.0, 24)
    assert spec is not None and spec.icon_pixmap is not None
    # the GAME's marker, not the bundled flat-red cell: white skull, red eyes
    img = spec.icon_pixmap.toImage()
    white = red = 0
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            if c.alpha() < 150:
                continue
            white += c.red() > 200 and c.green() > 200 and c.blue() > 200
            red += c.red() > 120 and c.green() < 90 and c.blue() < 100
    assert white > 40 and red > 4
    # the mask is built ONCE per size: the row asks on every HUD refresh and
    # the build is an alpha scan plus a flood fill
    from farever_companion.data import icons as icon_data

    icon_data.last_death_marker.cache_clear()
    first = icon_data.last_death_marker(24)
    assert icon_data.last_death_marker(24) is first
    assert icon_data.last_death_marker.cache_info().misses == 1
    # RIGHT CLICK dismisses it: this corpse is done, so the row stays gone
    assert spec.right_cb is not None
    spec.right_cb()
    assert host._death_xyz is None
    # one dismissal for both surfaces: the minimap reads the same marker
    assert s.last_death_dismissed(5.0) is True
    assert s.last_death_dismissed(5.5) is False   # a NEW death is not it
    host._track_last_death("Z1", (4.0, 5.0, 6.0))
    assert host._last_death_spec((200.0, 0.0, 0.0), 0.0, 0.0, 24) is None
    # ... but the NEXT death is a new row
    host.model.dps.last_local_death_m = 6.0
    host._track_last_death("Z1", (7.0, 8.0, 9.0))
    assert host._last_death_spec((200.0, 0.0, 0.0), 0.0, 0.0, 24) is not None
    # the corpse stays behind: leaving its zone drops the row
    host._track_last_death("Z2", (9.0, 9.0, 9.0))
    assert host._death_xyz is None
    assert host._last_death_spec((0.0, 0.0, 0.0), 0.0, 0.0, 24) is None
    # walking up to the corpse clears it, exactly as a right click does - but
    # only on an APPROACH: the corpse is where the player stood at death, so
    # the read at the moment of dying is 0m from it
    host.model.dps.last_local_death_m = 7.0
    host._track_last_death("Z1", (7.0, 8.0, 9.0))
    assert host._death_xyz == (7.0, 8.0, 9.0)    # 0m from it: not an approach
    host._track_last_death("Z1", (7.0, 108.0, 9.0))      # seen from 100m out
    assert host._death_xyz is not None
    host._track_last_death("Z1", (7.0, 9.0, 40.0))       # 1m out, 31m above
    assert host._death_xyz is not None                   # that is another floor
    host._track_last_death("Z1", (7.0, 57.0, 9.0))       # 49m, same level
    assert host._death_xyz is None
    assert s.last_death_dismissed(7.0) is True


def test_minimap_marks_the_last_death_at_the_corpse(moddata):
    """The radar's skull follows the DPS tracker's own wipe marker (never an
    HP re-read), takes a pre-overlay death as the baseline, keeps the zone so
    a corpse left behind in another zone is not drawn, and is dismissed on a
    right click by the SAME shared marker the HUD's LAST DEATH row sets."""
    import types
    from farever_companion.config import Settings
    from farever_companion.ui.overlays.minimap import _Canvas

    model = types.SimpleNamespace(
        player_xyz=lambda: (0.0, 0.0, 0.0),
        player_heading=lambda: 0.0,
        camera_yaw=lambda: 0.0,
        view_matrix=lambda: None,
        dps=types.SimpleNamespace(last_local_death_m=0.0),
    )
    canvas = _Canvas(model, Settings())
    try:
        canvas._px, canvas._py, canvas._pz = 1.0, 2.0, 3.0
        canvas._track_last_death("Z1")
        # opened mid-session: the old marker is the baseline, no skull yet
        assert canvas._death_xyz is None
        model.dps.last_local_death_m = 5.0
        canvas._track_last_death("Z1")
        assert canvas._death_xyz == (1.0, 2.0, 3.0)
        assert canvas._death_zone == "Z1"
        # the same marker again is not a second death
        canvas._px, canvas._py, canvas._pz = 9.0, 9.0, 9.0
        canvas._track_last_death("Z1")
        assert canvas._death_xyz == (1.0, 2.0, 3.0)
        # a newer marker is a new corpse: the skull moves to it
        model.dps.last_local_death_m = 9.0
        canvas._px, canvas._py, canvas._pz = 40.0, 50.0, 60.0
        canvas._track_last_death("Z2")
        assert canvas._death_xyz == (40.0, 50.0, 60.0)
        assert canvas._death_zone == "Z2"
        # the right click drops it, and the SAME corpse stays dropped
        canvas._dismiss_last_death()
        assert canvas._death_xyz is None
        canvas._track_last_death("Z2")
        assert canvas._death_xyz is None
        # a HUD row dismissal is the same rule: one shared marker, so the
        # map drops the corpse the row dropped (here marker 9.0)
        canvas.s.dismiss_last_death(9.0)
        model.dps.last_local_death_m = 10.0
        canvas._track_last_death("Z1")
        assert canvas._death_xyz is not None      # a NEWER death draws it
        canvas.s.dismiss_last_death(10.0)
        canvas._track_last_death("Z1")
        assert canvas._death_xyz is None
    finally:
        canvas.deleteLater()


def test_the_tracked_target_gets_a_thick_line_and_no_tick(_qapp):
    """The compass lives on the map, not in the row: the tracked target is the
    ONE marker with a dashed accent line and an arrowhead.

    The line has to read over a bright zone map (a thin accent dash vanished
    there), so it is drawn thick and over its own dark halo - and nothing
    rides the END of it any more: the up/down tick that lived beside the
    arrowhead only cluttered the pointer, and the height is in the rows' own
    height column anyway.
    """
    import types

    from PySide6 import QtGui

    from farever_companion.config import Settings
    from farever_companion.ui import theme
    from farever_companion.ui.overlays import minimap_render as render

    def near(c, want, tol=60):
        return (abs(c.red() - want.red()) < tol
                and abs(c.green() - want.green()) < tol
                and abs(c.blue() - want.blue()) < tol)

    def painted(bg=theme.BG):
        s = Settings()
        s.hud_accent = "#4ade80"
        cv = types.SimpleNamespace(s=s)
        img = QtGui.QImage(120, 120, QtGui.QImage.Format_ARGB32)
        img.fill(QtGui.QColor(bg))
        p = QtGui.QPainter(img)
        assert render.draw_track_line(cv, p, 20.0, 60.0, 100.0, 60.0, 24) is True
        p.end()
        return img

    accent = QtGui.QColor("#4ade80")
    up = painted()
    # the dashed line + arrowhead, in the accent colour
    assert sum(1 for x in range(120) for y in range(120)
               if up.pixelColor(x, y).alpha() > 150
               and near(up.pixelColor(x, y), accent)) > 90
    # THICK: at least 3px across, between the player and the arrowhead
    stroke = max(sum(1 for y in range(40, 81)
                     if up.pixelColor(x, y).alpha() > 150
                     and near(up.pixelColor(x, y), accent))
                 for x in range(40, 70))
    assert stroke >= 3

    # ...and the dashes sit on a dark halo, which is what keeps them readable
    # when the map underneath is bright (drawn here on white)
    bright = painted(bg="#ffffff")
    assert any(min(bright.pixelColor(x, y).getRgb()[:3]) < 120
               for x in range(40, 70) for y in range(40, 81))

    # the REVERSE head: accent paint fans out above/below the axis right
    # at the player end (the line starts at x=35; its own 3px stroke stays
    # within rows 59..61 there), where the forward head (at x=84) can
    # never reach
    head_zone = [(x, y) for x in range(30, 48) for y in range(40, 81)
                 if up.pixelColor(x, y).alpha() > 150
                 and near(up.pixelColor(x, y), accent)]
    assert head_zone
    assert any(not (59 <= y <= 61) for _x, y in head_zone)

    # NO TICK on the end: neither the danger red nor the cold blue appears
    for want in (QtGui.QColor(theme.DANGER), QtGui.QColor(theme.BLUE)):
        assert not any(up.pixelColor(x, y).alpha() > 200
                       and near(up.pixelColor(x, y), want, 30)
                       for x in range(120) for y in range(120))
    # the level dot is the accent colour here, so its SPOT is what tells it
    # apart: nothing accent-coloured below the line's own axis, beyond the
    # symmetric arrowheads at both ends (their paint ends at row 64)
    level = painted()
    assert not any(level.pixelColor(x, y).alpha() > 150
                   and near(level.pixelColor(x, y), accent)
                   for x in range(120) for y in range(69, 120))

    # a target under the player has no direction: no line, no head
    s = Settings()
    cv = types.SimpleNamespace(s=s)
    assert render.draw_track_line(cv, QtGui.QPainter(level), 20.0, 60.0,
                                  20.0, 60.0, 24) is False


def test_only_the_tracked_target_gets_the_compass_line(moddata):
    """The canvas wiring: `is_waypoint` picks the tracked marker alone, so a
    map with three chests and one tracked draws exactly one line."""
    from PySide6 import QtGui

    from farever_companion.ui import theme

    canvas, _pos = _pan_canvas()
    try:
        canvas.resize(240, 240)
        canvas.s.minimap_texture = False
        canvas.s.minimap_compass_labels = False
        canvas.s.minimap_icons = True
        canvas.s.hud_accent = "#4ade80"
        canvas.s.track_kind = "chest"
        canvas.s.track_id = "40.0,0.0,12.0|Chest|tracked"
        # (the canvas treats px == 0 as "no player yet", so stand off-centre)
        canvas._px, canvas._py, canvas._pz = 100.0, 100.0, 0.0
        canvas.s.track_id = "200.0,100.0,12.0|Chest|tracked"
        canvas._pois = [(200.0, 100.0, 12.0, "chest", "Chest", "tracked"),
                        (100.0, 140.0, 0.0, "chest", "Chest", "other1"),
                        (100.0, 60.0, 0.0, "chest", "Chest", "other2")]

        def render_map():
            img = QtGui.QImage(240, 240, QtGui.QImage.Format_ARGB32)
            img.fill(QtGui.QColor(theme.BG))
            canvas.render(img)
            return img

        def accent_pixels(img):
            want = QtGui.QColor("#4ade80")
            return sum(1 for x in range(240) for y in range(240)
                       if (c := img.pixelColor(x, y)).alpha() > 150
                       and abs(c.red() - want.red()) < 40
                       and abs(c.green() - want.green()) < 40)

        tracked = accent_pixels(render_map())
        canvas.s.track_kind, canvas.s.track_id = "", ""
        plain = accent_pixels(render_map())
        # the tracked map carries the line + head + tick; the plain one only
        # the player marker's own accent ring (a few hundred pixels at most)
        assert tracked > plain + 40
    finally:
        canvas.deleteLater()


def test_minimap_marks_only_the_locked_unit_instance():
    """One tracked unit id can have several live mobs: the map's waypoint is
    the instance the needle locked, never a far look-alike clamped at the map
    edge."""
    import types

    from farever_companion.core.scene import Entity
    from farever_companion.ui.overlays import minimap_render as render
    from farever_companion.ui.tracker import TrackController

    class _M:
        player_addr = 0x1000

        def player_xyz(self):
            return (0.0, 0.0, 0.0)

        def player_profile(self):
            return None

        def units(self):
            return units

    class _S:
        show_compass = False
        track_kind = "unit"
        track_id = "Wolf_Z1"
        show_spark_mobs = False

        def save(self):
            pass

        def get_entity_hidden_units(self, profile=None):
            return []

        def get_companion_hidden_units(self, profile=None):
            return []

    near = Entity(addr=0x2001, cls="ent.Foe", unit_id="Wolf_Z1",
                  x=10.0, y=0.0, z=0.0)
    far = Entity(addr=0x2002, cls="ent.Foe", unit_id="Wolf_Z1",
                 x=90.0, y=0.0, z=0.0)
    units = [near, far]
    s = _S()
    tr = TrackController(s)
    tr.set_model(_M())
    cv = types.SimpleNamespace(s=s, _tracker=tr)
    try:
        # The needle timer is off (show_compass false): the lock still resolves
        # to the nearest instance, so hiding the compass cannot desync the map.
        assert render.is_waypoint(cv, "enemy", "Wolf_Z1", f"e{near.addr}",
                                  10.0, 0.0, None) is True
        assert render.is_waypoint(cv, "enemy", "Wolf_Z1", f"e{far.addr}",
                                  90.0, 0.0, None) is False
        tr.track("unit", "Wolf_Z1", addr=far.addr)
        assert render.is_waypoint(cv, "enemy", "Wolf_Z1", f"e{far.addr}",
                                  90.0, 0.0, None) is True
        assert render.is_waypoint(cv, "enemy", "Wolf_Z1", f"e{near.addr}",
                                  10.0, 0.0, None) is False
    finally:
        tr.shutdown()


def test_minimap_halos_only_the_tracked_gather_node():
    """A tracked gatherable type marks ONE node on the map: the one the
    needle follows, never every node of that type."""
    import types

    from farever_companion.ui.overlays import minimap_render as render
    from farever_companion.ui.tracker import TrackController

    class _Node:
        def __init__(self, x, y):
            self.x, self.y, self.z = x, y, 0.0
            self.elem_id = "CopperOre_Large_Generic"
            self.addr = 0x3000 + int(x)

        def dist2d(self, x, y):
            return ((self.x - x) ** 2 + (self.y - y) ** 2) ** 0.5

    class _M:
        def player_xyz(self):
            return (0.0, 0.0, 0.0)

        def gatherables(self, *a, **k):
            return nodes

    class _S:
        show_compass = False
        track_kind = "gather"
        track_id = "CopperOre"
        show_gatherable_types = ["copperore"]
        gather_assist = False

        def save(self):
            pass

    nodes = [_Node(5.0, 0.0), _Node(30.0, 0.0)]
    s = _S()
    tr = TrackController(s)
    tr.set_model(_M())
    cv = types.SimpleNamespace(s=s, _tracker=tr)
    try:
        assert render.gather_type_tracked(
            cv, "ore", "CopperOre_Large_Generic", 5.0, 0.0) is True
        assert render.gather_type_tracked(
            cv, "ore", "CopperOre_Large_Generic", 30.0, 0.0) is False
    finally:
        tr.shutdown()


def test_the_height_column_reads_above_and_below_only(_qapp):
    """The reserved height column: `14m ▲` in the cold blue above, `9m ▼`
    in red below. Level paints NOTHING, and so does a row whose z could not
    be read — the green dot that used to mark level read as a mess of dots
    down the column and is gone. The metres are part of the reading, so an
    empty column can only mean "nothing above or below" or "unread"."""
    from PySide6 import QtGui

    from farever_companion.ui import theme
    from farever_companion.ui.overlays import entity_rows as er

    def painted(dz):
        col = er._HeightColumn()
        col.resize(er.height_width(), 24)
        col.set_level(dz)
        img = QtGui.QImage(er.height_width(), 24, QtGui.QImage.Format_ARGB32)
        img.fill(QtGui.QColor(theme.BG))
        col.render(img)
        return img

    def count(img, want, tol=30):
        return sum(1 for x in range(img.width()) for y in range(img.height())
                   if (c := img.pixelColor(x, y)).alpha() > 150
                   and abs(c.red() - want.red()) < tol
                   and abs(c.green() - want.green()) < tol
                   and abs(c.blue() - want.blue()) < tol)

    up = painted(14.0)
    # ▲ plus "14m": the triangle alone is under half of this
    blue = count(up, QtGui.QColor(theme.BLUE))
    assert blue > 45
    down = painted(-9.0)
    assert count(down, QtGui.QColor(theme.DANGER)) > 45
    # level paints NOTHING — the green dot is gone, and a reading under a
    # metre is still level
    for dz in (0.0, 0.4):
        level = painted(dz)
        assert count(level, QtGui.QColor(theme.GOOD)) == 0
        assert count(level, QtGui.QColor(theme.DANGER)) == 0
        assert count(level, QtGui.QColor(theme.BLUE)) == 0
    # an unread height paints nothing either: no arrow, no metres
    unread = painted(None)
    assert count(unread, QtGui.QColor(theme.DANGER)) == 0
    assert count(unread, QtGui.QColor(theme.BLUE)) == 0
    # the worst reading the column is sized for fits: `999m` never clips
    worst = painted(999.0)
    blue_999 = count(worst, QtGui.QColor(theme.BLUE))
    assert blue_999 > blue
    # and nothing prints taller than the cap: 4321 m reads as 999m
    assert count(painted(4321.0), QtGui.QColor(theme.BLUE)) == blue_999
    assert er.level_dz(12.0, -2.0) == 14.0
    assert er.level_dz(None, 0.0) is None


def test_every_row_reserves_the_height_column(_qapp):
    """The row carries the column, exactly the four glyphs `999m` + the arrow
    wide, so the distance digits never move and no capped height clips."""
    from PySide6 import QtGui

    from farever_companion.ui.overlays import entity_rows as er

    row = er._EntityRow(24)
    row.apply(er.RowSpec(None, None, "#c9a227", "Treasure Chest", "#f4ecd0",
                         value=er.dist_text(35.0, bearing=0.9),
                         level_dz=14.0), 24)
    # the column is measured for the row's own text size, not a fixed one
    px = QtGui.QFontInfo(row.value.font()).pixelSize()
    assert row.height_col.width() == er.height_width(px)
    # the cap is the worst reading the column can show, and it fits
    fm = QtGui.QFontMetrics(er.height_font(px))
    assert er.height_width(px) >= fm.horizontalAdvance("999m") + er.ARROW_WIDTH
    # a shorter reading sits inside the same column
    assert fm.horizontalAdvance("99m") < er.height_width(px) - er.ARROW_WIDTH
    assert row.height_col.isVisibleTo(row)
    assert row.height_col._dz == 14.0
    row.apply(er.RowSpec(None, None, "#c9a227", "Treasure Chest", "#f4ecd0",
                         value=er.dist_text(35.0, bearing=0.9),
                         level_dz=0.0), 24)
    assert row.height_col._dz == 0.0


def test_the_height_reads_with_a_space_before_its_arrow(_qapp):
    """`14m`, a SPACE, then ▲. Without the gap the metres ran straight into
    the triangle and the reading looked like `14m▲`."""
    from PySide6 import QtGui

    from farever_companion.ui import theme
    from farever_companion.ui.overlays import entity_rows as er

    # the widest reading the column can print still fits beside the arrow
    fm = QtGui.QFontMetrics(er.height_font())
    assert er.height_width() >= (fm.horizontalAdvance("999m")
                                 + er.ARROW_GAP + er.ARROW_WIDTH)
    assert er.ARROW_GAP >= 3

    col = er._HeightColumn()
    col.resize(er.height_width(), 22)
    col.set_level(14.0)
    img = col.grab().toImage().convertToFormat(QtGui.QImage.Format_ARGB32)
    width = img.width()
    # the reading's own colour: a bare widget's grab() paints the window
    # background too, so the ink is found by colour, never by alpha
    want = QtGui.QColor(theme.BLUE)      # a rise reads in the cold blue

    def ink(x, y) -> bool:
        c = img.pixelColor(x, y)
        return (abs(c.red() - want.red()) < 40
                and abs(c.green() - want.green()) < 40
                and abs(c.blue() - want.blue()) < 40)

    arrow_left = width - er.ARROW_INSET - er.ARROW_WIDTH / 2
    text_right = max(x for x in range(width) if x < arrow_left
                     for y in range(img.height()) if ink(x, y))
    assert arrow_left - text_right >= er.ARROW_GAP - 1


def test_the_row_marker_mode_owns_its_parts_and_gives_the_space_back(_qapp):
    """Each mode draws its own parts, and a part that is off is GONE, not an
    empty slot: the old on/off switch only emptied the cue's 12px, so the row
    still carried the blank it was supposed to drop."""
    from farever_companion.ui.overlays import entity_rows as er

    def row_for(mode):
        row = er._EntityRow(24)
        row.apply(er.RowSpec(None, None, "#c9a227", "Treasure Chest",
                             "#f4ecd0", value=er.dist_text(35.0, 0.9),
                             level_dz=14.0), 24, mode)
        row.layout().activate()
        return row

    full = row_for("Distance + Height")
    assert full.cue.isVisibleTo(full) and full.height_col.isVisibleTo(full)

    plain = row_for("Distance")
    assert not plain.cue.isVisibleTo(plain)
    assert not plain.height_col.isVisibleTo(plain)
    # both slots' width really came back to the row
    assert plain.minimumSizeHint().width() < full.minimumSizeHint().width()


def test_a_simple_marker_mode_narrows_the_window_not_the_distance(_qapp):
    """The parts a mode drops come out of the HUD's width, not the digits.

    Hiding the cue and height slots leaves them out of the row layout, and the
    right-aligned distance then slid into the height column's old spot (seen
    live: the metres column showed the distance) while the window kept its
    width. `hud_width_for_markers` subtracts exactly those slots and their
    gaps, so the distance column sits at the same place in every mode.
    """
    from farever_companion.config.model import ROW_MARKER_MODES
    from farever_companion.ui.overlays import entity_rows as er

    def value_right(mode, width):
        row = er._EntityRow(24)
        row.resize(width, 24)
        row.apply(er.RowSpec(None, None, "#c9a227", "Treasure Chest",
                             "#f4ecd0", value=er.dist_text(35.0, 0.9),
                             level_dz=14.0), 24, mode)
        row.layout().activate()
        return row.value.geometry().right()

    width = 500
    assert er.hud_width_for_markers(width, "Distance + Height") == width
    wide = er.marker_columns_width("Distance + Height")
    assert wide == 2 * er.ROW_SPACING + er.CUE_WIDTH + er.height_width()
    # Distance draws neither slot, so the window gives both back
    assert er.marker_columns_width("Distance") == 0
    assert er.hud_width_for_markers(width, "Distance") < width

    want = value_right("Distance + Height", width)
    for mode in ROW_MARKER_MODES:
        got = value_right(mode, er.hud_width_for_markers(width, mode))
        assert got == want, f"{mode} moved the distance to x={got}"


def test_a_sections_rows_follow_its_huds_row_marker_mode(_qapp):
    """The setting is the overlay's, and a section sits inside that overlay:
    the walk up the widget tree finds it, so both HUDs' rows follow the one
    shared switch without a per-call argument at every `fill()`."""
    import types

    from farever_companion.ui.overlays import entity_rows as er

    host = QtWidgets.QWidget()
    host.s = types.SimpleNamespace(hud_row_markers="Distance")
    lay = QtWidgets.QVBoxLayout(host)
    lay.setContentsMargins(0, 0, 0, 0)
    box = er._Section("CHESTS", "#c9a227")
    lay.addWidget(box)
    spec = er.RowSpec(None, None, "#c9a227", "Chest", "#f4ecd0",
                      value=er.dist_text(12.0, 0.3), level_dz=8.0)
    box.fill([spec], 24)
    row = box._pool[0]
    assert not row.cue.isVisibleTo(row)
    assert not row.height_col.isVisibleTo(row)
    host.s.hud_row_markers = "Distance + Height"
    box.fill([spec], 24)
    assert row.cue.isVisibleTo(row)
    assert row.height_col.isVisibleTo(row)


def test_the_height_column_reads_at_the_distance_size(_qapp):
    """The metres are the distance's neighbours on the same line, so they are
    painted at the row's own text size — a fixed smaller font made the height
    look like fine print, and `999m` has to fit the column that size."""
    from PySide6 import QtGui

    from farever_companion.ui import theme
    from farever_companion.ui.overlays import entity_rows as er

    app = QtWidgets.QApplication.instance()
    theme.load_fonts()
    app.setStyleSheet(theme._build_qss())
    row = er._EntityRow(24)
    row.apply(er.RowSpec(None, None, "#c9a227", "Chest", "#f4ecd0",
                         value=er.dist_text(35.0, 0.9),
                         level_dz=14.0), 24, "Distance + Height")

    px = QtGui.QFontInfo(row.value.font()).pixelSize()
    assert row.height_col._px == px
    assert (QtGui.QFontInfo(er.height_font(row.height_col._px)).pixelSize()
            == px)
    assert row.height_col.width() == er.height_width(px)


def test_the_value_then_the_cue_then_the_height_column_last(_qapp):
    """The row reads icon · name · distance · «/» cue · ▲/▼ column, and
    the order matters. The column used to sit BEFORE the distance behind
    a 70px number block, so the blank between them came out wider than
    the column itself. A future reorder (or a re-added reserve on the
    number) must fail here instead of quietly bringing that gap back."""
    from farever_companion.ui.overlays import entity_rows as er

    row = er._EntityRow(24)
    row.apply(er.RowSpec(None, None, "#c9a227", "Iron Node", "#f4ecd0",
                         value=er.dist_text(22.0, 0.9),
                         level_dz=14.0), 24)
    order = []
    for i in range(row.layout().count()):
        w = row.layout().itemAt(i).widget()
        order.append("name" if w is None else
                     "height" if w is row.height_col else
                     "value" if w is row.value else
                     "cue" if w is row.cue else
                     "icon" if w is row.icon_box else "other")
    assert order == ["icon", "name", "value", "cue", "height"]
    # the other half of that gap: the distance must not reserve a block,
    # so its digits hug the text instead of a wide empty field
    assert row.value.text() == "22m"
    assert row.value.minimumWidth() == 0


def test_a_wrapped_name_grows_instead_of_overlapping_its_sub(_qapp):
    """A long name in a narrow row wraps; it must take the height of the
    wrapped text, so its second line cannot paint over the sub below.
    Without that height the label kept ONE line while its text wrapped —
    a long boss name ran into its "★ REAL BOSS" sub in a narrow HUD —
    and a long value must still fit beside it, not be clipped."""
    from PySide6 import QtCore, QtWidgets

    from farever_companion.ui import theme
    from farever_companion.ui.overlays import entity_rows as er

    # the app's own fonts (the row's Mono value, the row's name font):
    # with Qt's defaults the value is twice as wide and nothing fits
    app = QtWidgets.QApplication.instance()
    theme.load_fonts()
    app.setStyleSheet(theme._build_qss())

    row = er._EntityRow(26)
    row.apply(er.RowSpec("Units", "Shaarlize", "#c9a227",
                         "Shaarlize the Corrupted", "#f4ecd0",
                         sub="★ REAL BOSS  ·  ◈ TRACKING",
                         value="HP 12,345 (67%)"), 26)
    holder = QtWidgets.QWidget()
    # 300px (the HUD's minimum) — at 340 the tighter 12px cue left the
    # name column wide enough for the boss name to sit on one line
    holder.setFixedWidth(300)
    lay = QtWidgets.QVBoxLayout(holder)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(row)
    holder.show()
    QtWidgets.QApplication.processEvents()
    fm = row.name.fontMetrics()
    wrapped = fm.boundingRect(QtCore.QRect(0, 0, row.name.width(), 10_000),
                              QtCore.Qt.TextWordWrap, row.name.text())
    assert wrapped.height() > fm.height()          # it really wraps here
    assert row.name.minimumHeight() >= wrapped.height()
    holder.adjustSize()
    QtWidgets.QApplication.processEvents()
    assert row.name.height() >= wrapped.height()
    assert row.sub.y() >= row.name.y() + row.name.height()
    # the long value stays whole beside it
    assert row.value.width() >= row.value.fontMetrics().horizontalAdvance(
        row.value.text())
    holder.deleteLater()


def test_a_markup_label_measures_as_text_not_as_its_tags(_qapp):
    """The rift card's label is markup (`<font color=…>`), and measuring it
    with `fontMetrics` counted the tags as words: the row came out about
    twice its real height and the card spread the name over a huge empty
    box. Markup must measure as the words it renders."""
    from PySide6 import QtCore, QtWidgets

    from farever_companion.ui import theme
    from farever_companion.ui.overlays import entity_rows as er

    app = QtWidgets.QApplication.instance()
    theme.load_fonts()
    app.setStyleSheet(theme._build_qss())

    words = "Rift · Outer Ruins of Tiocha Starting In"
    row = er._EntityRow(26)
    row.apply(er.RowSpec(None, None, "#C084FC",
                         f'<font color="#C084FC">{words}</font>', "#C084FC",
                         value="14m 31s", marker="rift", outlined=True,
                         font_size=16), 26)
    holder = QtWidgets.QWidget()
    holder.setFixedWidth(300)
    lay = QtWidgets.QVBoxLayout(holder)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(row)
    holder.show()
    QtWidgets.QApplication.processEvents()

    fm = row.name.fontMetrics()
    plain = fm.boundingRect(QtCore.QRect(0, 0, row.name.width(), 10_000),
                            QtCore.Qt.TextWordWrap, words).height()
    # the tags cost nothing: the label needs the height of its own words
    assert row.name.minimumHeight() == pytest.approx(plain, abs=4)
    assert row.name.minimumHeight() < plain + fm.height()
    holder.deleteLater()


def test_a_markup_row_measures_without_building_a_text_document(_qapp,
                                                               monkeypatch):
    """A markup row takes its height WITHOUT a new `QTextDocument`.

    The row is re-measured on every HUD refresh (350 ms), and the
    `QtGui.QTextDocument()` this used to build per label per refresh is the
    allocation the 2026-12-12 17:33 run.log access violation faulted on.
    The tag-stripped text measures the same height, so the crash site must
    stay gone: a future edit that re-adds the document fails here.
    """
    from farever_companion.ui.overlays import entity_rows as er

    def _no_document(*_a, **_k):
        raise AssertionError(
            "a markup row built a QTextDocument (the 2026-12-12 crash site)")

    monkeypatch.setattr(er.QtGui, "QTextDocument", _no_document)

    row = er._EntityRow(26)
    row.resize(300, 40)
    row.apply(er.RowSpec(None, None, "#C084FC",
                         '<font color="#C084FC">Rift · Outer Ruins</font>',
                         "#C084FC", sub="<font color=\"#888\">WRONG LOCATION</font>",
                         value="14m 31s", marker="rift", outlined=True), 26)
    assert row.name.minimumHeight() > 0
    assert row.sub.minimumHeight() > 0


def test_on_closed_lifecycle_close_never_persists_off(moddata):
    """A close the user never asked for (detach teardown tracked in
    _pending_opens) must not persist OFF — even past the 500 ms _detaching
    reset, when a late DeferredDelete used to save a stale OFF for every
    overlay at once."""
    from farever_companion.config import Settings
    from farever_companion.ui import overlay_manager as om

    s = Settings()
    s.open_overlay_entity = True
    s.save()
    before = (moddata / "settings.json").read_bytes()
    mgr = om.OverlayManager(s)
    try:
        mgr._pending_opens.add("entity")   # as close_all() does on detach
        mgr._detaching = False             # ...long after the reset fired
        mgr._on_closed("entity")
        assert s.open_overlay_entity is True
        assert (moddata / "settings.json").read_bytes() == before
    finally:
        mgr.deleteLater()


def test_on_closed_skips_save_while_app_tearing_down(moddata, monkeypatch):
    """Console close / Ctrl+C / logoff skips closeEvent, so no detach guard
    is ever armed — dying windows in that phase still must not persist OFF."""
    from farever_companion.config import Settings
    from farever_companion.ui import overlay_manager as om

    s = Settings()
    s.open_overlay_entity = True
    s.save()
    before = (moddata / "settings.json").read_bytes()
    mgr = om.OverlayManager(s)
    try:
        monkeypatch.setattr(
            "farever_companion.ui.overlay_manager._app_tearing_down",
            lambda: True)
        mgr._on_closed("entity")
        assert s.open_overlay_entity is True
        assert (moddata / "settings.json").read_bytes() == before
    finally:
        mgr.deleteLater()


def test_mouse_back_rejects_open_dialog():
    """When a QDialog is open, mouse back (XButton1) rejects/closes the dialog."""
    from PySide6 import QtCore, QtGui
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel

    s = Settings()
    cp = ControlPanel(s)
    dlg = QtWidgets.QDialog(cp)
    dlg.show()
    assert dlg.isVisible()

    ev = QtGui.QMouseEvent(
        QtCore.QEvent.MouseButtonPress,
        QtCore.QPointF(10, 10),
        QtCore.Qt.MouseButton.XButton1,
        QtCore.Qt.MouseButton.XButton1,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    handled = cp.eventFilter(dlg, ev)
    assert handled is True
    assert not dlg.isVisible()
    destroy_panel(cp)


def test_mouse_back_invokes_consume_pane_back_on_stacked_page():
    """When the active page widget provides consume_pane_back(), XButton1 invokes it."""
    from PySide6 import QtCore, QtGui
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel

    s = Settings()
    cp = ControlPanel(s)
    consumed = []
    cur = cp.stack.currentWidget()
    cur.consume_pane_back = lambda: (consumed.append(True) or True)

    ev = QtGui.QMouseEvent(
        QtCore.QEvent.MouseButtonPress,
        QtCore.QPointF(10, 10),
        QtCore.Qt.MouseButton.XButton1,
        QtCore.Qt.MouseButton.XButton1,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    handled = cp.eventFilter(cur, ev)
    assert handled is True
    assert consumed == [True]
    destroy_panel(cp)


def test_craft_recipe_jump_history_back():
    """In Craft page, jumping to a recipe material pushes to history and mouse back restores it."""
    from farever_companion.ui.pages.craft import CraftPageMixin

    class _Craft(QtWidgets.QWidget, CraftPageMixin):
        def _page_container(self, title=None):
            page = QtWidgets.QWidget()
            return page, QtWidgets.QVBoxLayout(page)

    c = _Craft()
    page = c._page_craft()
    assert hasattr(page, "consume_pane_back")
    c._craft_shown_id = "RecipeA"
    c._craft_jump_to_recipe("RecipeB")
    assert getattr(c, "_craft_recipe_history", []) == ["RecipeA"]
    res = page.consume_pane_back()
    assert res is True
    assert getattr(c, "_craft_recipe_history", []) == []


def test_craft_back_walks_its_tabs_before_leaving_the_page():
    """Mouse BACK inside Craft undoes a recipe jump first (covered above), then
    steps back through the page's own tab hops — Jobs -> Recipes. The nav
    history already records those hops (`_craft_tab_changed`), so the page
    consumes the press instead of letting the button leave Craft entirely,
    which is why back looked dead on the Jobs tab."""
    from farever_companion.ui.page_history import PageHistory
    from farever_companion.ui.pages.craft import CraftPageMixin

    class _Craft(QtWidgets.QWidget, CraftPageMixin):
        def _page_container(self, title=None):
            page = QtWidgets.QWidget()
            return page, QtWidgets.QVBoxLayout(page)

        def _current_page(self):
            return "craft:Jobs"

    picked = []
    c = _Craft()
    c._nav_history = PageHistory(picked.append)
    c._craft_recipe_history = []
    assert c._on_craft_pane_back() is False      # nothing behind it yet
    c._nav_history.record("craft:Recipes", "craft:Jobs")
    assert c._on_craft_pane_back() is True
    assert picked == ["craft:Recipes"]


def test_mouse_back_leaves_craft_for_the_tab_a_recipe_jump_came_from():
    """Clicking a food / enchant row on the Enchants tab jumps to its Craft
    recipe; mouse BACK must return to that tab. The craft page's own tab hop
    and recipe card are part of that one jump, so recording them made BACK
    undo a hop the user never made — it looked dead on Craft."""
    from PySide6 import QtCore, QtGui
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel

    cp = ControlPanel(Settings())
    # browse Craft first and leave it on another tab, with another card
    # open, so both of its stacks hold an entry for the jump to trip over
    cp._select_nav("craft")
    cp._craft_tabs.setCurrentText("Jobs")
    cp._craft_tab_changed("Jobs")
    cp._craft_jump_to_recipe("ElixirOfMinorDexterity")
    cp._select_nav("gear:Enchants")
    cp._items_open_in_craft("Cook_Demon_0")
    assert cp._current_page() == "craft:Recipes"

    ev = QtGui.QMouseEvent(
        QtCore.QEvent.MouseButtonPress,
        QtCore.QPointF(10, 10),
        QtCore.Qt.MouseButton.XButton1,
        QtCore.Qt.MouseButton.XButton1,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    assert cp.eventFilter(cp.stack.currentWidget(), ev) is True
    assert cp._current_page() == "gear:Enchants"
    destroy_panel(cp)


def test_settings_subtab_history_back():
    """Settings records subtab transitions in nav history."""
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel

    s = Settings()
    cp = ControlPanel(s)
    cp._select_nav("settings")
    cp._on_settings_tab("Layers")
    cp._on_settings_tab("DPS")
    assert "settings:layers" in cp._nav_history._back
    destroy_panel(cp)


def test_codex_tab_history_back():
    """Codex records tab transitions in nav history."""
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel

    s = Settings()
    cp = ControlPanel(s)
    cp._select_nav("codex")
    if hasattr(cp, "_codex_tabs"):
        cp._codex_active_tab = "Z1"
        cp._codex_tabs.setCurrentText("Dungeons")
        cp._codex_tab_changed(0)
        assert "codex:Z1" in cp._nav_history._back
    destroy_panel(cp)


def test_mouse_back_walks_ancestor_widgets_for_consume_pane_back():
    """When a deeply nested child widget is clicked, mouse back walks up ancestors
    to invoke consume_pane_back() on any parent widget."""
    from PySide6 import QtCore, QtGui
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel

    s = Settings()
    cp = ControlPanel(s)
    container = QtWidgets.QWidget(cp)
    nested_parent = QtWidgets.QWidget(container)
    child = QtWidgets.QPushButton(nested_parent)
    called = []
    nested_parent.consume_pane_back = lambda: (called.append(True) or True)

    ev = QtGui.QMouseEvent(
        QtCore.QEvent.MouseButtonPress,
        QtCore.QPointF(5, 5),
        QtCore.Qt.MouseButton.XButton1,
        QtCore.Qt.MouseButton.XButton1,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    handled = cp.eventFilter(child, ev)
    assert handled is True
    assert called == [True]
    destroy_panel(cp)


def test_codex_subview_history_back():
    """Codex records sub-view changes in nav history (e.g. Collection Chests/Orbs)."""
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel

    s = Settings()
    cp = ControlPanel(s)
    cp._select_nav("codex")
    if hasattr(cp, "_codex_tabs"):
        cp._codex_tabs.setCurrentText("Collection")
        cp._codex_tab_changed(0)
        cp._set_dungeon_view_mode("chests")
        assert any("Collection" in h for h in cp._nav_history._back)
    destroy_panel(cp)


def test_codex_npc_filter_lists_every_placed_npc():
    """The Other tab's 'NPC' chip swaps the card grid for the placed-NPC list
    (every npc/vendor/petshop placement), turns off the card-only chrome, and
    leaves cleanly. This is the ONLY surface for the plain world NPCs: the
    compiler used to drop those rows because nothing rendered them."""
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel
    from farever_companion.ui.pages.codex.npc_list import NpcListView, npc_rows

    cp = ControlPanel(Settings())
    try:
        cp._select_nav("codex")
        # the panel is never shown offscreen, so a widget reports its own
        # explicit visibility state through isHidden(), not isVisible()
        cp._codex_tabs._btns["Other"].click()
        QtWidgets.QApplication.processEvents()
        assert cp._others_sub_bar.isHidden() is False
        assert cp._others_sub_btns["NPC"].isHidden() is False

        cp._others_sub_btns["NPC"].click()
        QtWidgets.QApplication.processEvents()
        view = cp._codex_npc_list
        assert isinstance(view, NpcListView)
        assert 0 < view.row_count < len(npc_rows())
        # every placement is still reachable: the family rail is one at a time,
        # so the five family buttons plus the debug listing together list the
        # whole index - and this list is the only surface those rows have
        # anywhere in the app
        seen = set()
        for family in ("vendor", "petshop", "mountshop", "npc", "haydn"):
            view.show_family(family)
            seen |= {r["id"] for r in view.shown_rows()}
        view.toggle_debug()
        seen |= {r["id"] for r in view.shown_rows()}
        view.toggle_debug()
        assert seen == {r["id"] for r in npc_rows()}
        assert seen
        # the table is sized to its own rows and owns no scrollbar: the
        # codex grid already scrolls, so a nested bar would eat the wheel
        from PySide6 import QtCore
        assert view._table.rowCount() == view.row_count
        assert view._table.columnCount() == 6
        assert view._table.height() >= 30 * view.row_count
        assert view._table.verticalScrollBarPolicy() == \
            QtCore.Qt.ScrollBarAlwaysOff
        # card-only chrome is off while the list is up
        assert cp._btn_compact.isHidden() is True
        assert cp._source_legend_frame.isHidden() is True

        cp._others_sub_btns["All"].click()
        QtWidgets.QApplication.processEvents()
        assert getattr(cp, "_npc_list_mode", False) is False
        assert cp._source_legend_frame.isHidden() is False

        # leaving the tab drops the list; coming back lands on All, not NPC
        cp._others_sub_btns["NPC"].click()
        QtWidgets.QApplication.processEvents()
        assert getattr(cp, "_npc_list_mode", False) is True
        cp._codex_tabs.setCurrentText("Skover Island")
        cp._codex_tab_changed(0)
        QtWidgets.QApplication.processEvents()
        assert getattr(cp, "_npc_list_mode", False) is False
        assert cp._others_btn_group.checkedButton().text() == "All"
    finally:
        try:
            cp.attach_ctl.stop()
        except Exception:
            pass
        destroy_panel(cp)


def test_codex_npc_rail_filters_survive_leaving_and_reopening_the_tab(moddata):
    """The NPC directory's rail comes back the way it was left.

    The chip REBUILDS the view every time it is activated (`_render_npc_list`),
    so this is the wiring check: filter the rail, leave the Other tab, come back
    and the same buttons are still lit and the same rows are still listed. The
    state lives in settings.json through the same `s` + `hasattr` + `save()`
    path `codex_compact` uses, which is why this runs on a redirected config dir.
    """
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel

    cp = ControlPanel(Settings())
    try:
        cp._select_nav("codex")
        cp._codex_tabs._btns["Other"].click()
        QtWidgets.QApplication.processEvents()
        cp._others_sub_btns["NPC"].click()
        QtWidgets.QApplication.processEvents()
        view = cp._codex_npc_list
        from farever_companion.ui.pages.codex.npc_list import npc_rows
        rows = npc_rows()
        # a family that still has placements outside Z1, so the filtered view
        # still lists rows (the rail refuses to open onto a blank table)
        family = next(
            k for k in ("mountshop", "petshop", "npc", "vendor")
            if any(r["role"] == k and r["zone_tag"] != "Z1" for r in rows))
        view.rail_option("role", family).click()
        view.rail_option("zone", "Z1").click()
        left = {r["id"] for r in view.shown_rows()}
        assert left == {r["id"] for r in rows
                        if r["role"] == family and r["zone_tag"] != "Z1"}

        cp._others_sub_btns["All"].click()
        QtWidgets.QApplication.processEvents()
        cp._others_sub_btns["NPC"].click()
        QtWidgets.QApplication.processEvents()
        again = cp._codex_npc_list
        assert again is not view, "the chip rebuilds the list"
        assert {r["id"] for r in again.shown_rows()} == left
        assert again.family == family
        assert again.rail_option("role", family).isChecked()
        assert not again.rail_option("role", "vendor").isChecked()
        assert not again.rail_option("zone", "Z1").isChecked()
    finally:
        try:
            cp.attach_ctl.stop()
        except Exception:
            pass
        destroy_panel(cp)


def test_subtab_hops_record_history_and_back_returns_to_that_tab():
    """A sub-tab switch INSIDE a page is a navigation step: BACK returns to
    the tab you came from instead of jumping out of the page entirely.

    Gear was the one family that recorded nothing — it read the leaving tab
    off the strip, whose currentChanged fires after the clicked segment is
    already checked, so it always equalled the tab being moved to. Craft,
    Codex and Settings track their own active tab and were already right;
    they are pinned here so the four cannot drift apart again.
    """
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel

    cp = ControlPanel(Settings())
    try:
        # the strip is looked up per case, never captured up front: visiting
        # the other pages evicts these page trees (deleteLater), so a strip
        # captured early is an orphan that answers with its old tab
        strips = {"gear": lambda: cp._items_tabs,
                  "craft": lambda: cp._craft_tabs,
                  "codex": lambda: cp._codex_tabs,
                  "settings": lambda: cp._settings_tabs}
        cases = (("gear", "Loadout", "Items", "gear:Loadout"),
                 ("gear", "Enchants", "Farm", "gear:Enchants"),
                 ("craft", "Recipes", "Craft List", "craft:Recipes"),
                 ("codex", "Dungeons", "Collection", "codex:Dungeons"),
                 ("settings", "Layers", "Rift", "settings:layers"))
        for family, first, second, leaving in cases:
            cp._select_nav(family)          # rebuild the page if it was shed
            strip = strips[family]()
            strip._btns[first].click()
            strip._btns[second].click()
            assert leaving in cp._nav_history._back, (family, first, second)
            cp._nav_history.back(cp._current_page())
            # Codex carries a view level under the tab, so compare by prefix
            assert cp._current_page().startswith(leaving), \
                (family, first, second, cp._current_page())
            # ...and the strip really went back: BACK must not be a page-level
            # no-op that leaves the tab we were on lit
            strip = strips[family]()        # re-entering rebuilt it
            assert strip.currentText() == first, (family, first, second,
                                                  strip.currentText())
    finally:
        try:
            cp.attach_ctl.stop()
        except Exception:
            pass
        destroy_panel(cp)

def test_stray_defaults_instance_cannot_wipe_overlay_intent(moddata):
    """A process that never loaded settings.json must not assert overlay intent.

    Live 2026-09-19: a stray defaults instance saved `open_overlays=[]` and an
    empty `geometry` over a five-overlay list, so every HUD stopped restoring
    and the user saw their settings "turn off" again. Its junk list is never a
    dataclass default, so the per-field preserve loop above cannot see it —
    the intent keys need the first-save guard of their own.
    """
    import json

    from farever_companion.config import Settings

    good = {"open_overlays": ["dps", "dungeon", "entity", "map", "speedrun"],
            "geometry": {"entity": "40,40,350,111", "dps": "34,569,320,420"}}
    (moddata / "settings.json").write_text(json.dumps(good), encoding="utf-8")

    stray = Settings()                 # bare instance: never loaded the file
    stray.open_overlays = []           # what its own open/close cycle left
    stray.geometry = {}
    stray.save()

    on_disk = json.loads((moddata / "settings.json").read_text(encoding="utf-8"))
    assert on_disk["open_overlays"] == good["open_overlays"]
    assert on_disk["geometry"] == good["geometry"]


def test_first_save_owns_the_file_so_a_later_close_still_persists(moddata):
    """The guard covers one save only: an instance that has written the file
    owns it from then on, so closing an overlay must persist.

    Without the first-save-only gate the intent guard would freeze the overlay
    list for anything that did not start by loading settings.json — a fresh
    install could never turn a HUD off (caught by
    test_overlay_window_close_syncs_card_and_setting).
    """
    import json

    from farever_companion.config import Settings

    s = Settings()                     # bare: the guard is active for save #1
    s.open_overlays = ["entity", "map"]
    s.save()                           # writes, and this instance now owns it
    s.open_overlays = ["map"]          # the user closed entity
    s.save()

    on_disk = json.loads((moddata / "settings.json").read_text(encoding="utf-8"))
    assert on_disk["open_overlays"] == ["map"]


def test_the_combat_page_never_shows_a_rail_it_cannot_fit(monkeypatch, tmp_path):
    """The skills rail stays visible at every window width — never hidden.

    The rail used to auto-hide below a measured threshold so a narrow page
    would not clip the skills table's tail (the bug first reported as "the
    Avg Hit column is cut off"). Hiding the whole inspector to save the
    table was the wrong trade — a missing rail reads as broken — so the rule
    is now: the rail stays, and the narrow case scrolls horizontally inside
    the skills table instead of clipping. This sweeps the same widths the
    hide rule was pinned on and asserts the rail is up at every one of them,
    including 1180px, where it used to vanish.

    The measured threshold is still asserted stable: it is summed from the
    panes rather than read off the page, so it must not move as the window
    crosses it.
    """
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel
    from tests.qt_helpers import drain_deleted

    def spin(n=8):
        for _ in range(n):
            QtWidgets.QApplication.instance().processEvents()

    cp = ControlPanel(Settings())
    try:
        cp.resize(1180, 740)
        cp.show()
        spin()
        cp._select_nav("combat")
        spin()
        page = cp.stack.widget(cp._pages["combat"])

        needs = set()
        for win_w in (1400, 1360, 1340, 1300, 1220, 1180,
                      1220, 1300, 1340, 1400, 1600, 1920, 1180, 1400):
            cp.resize(win_w, 860)
            spin(10)
            needs.add(cp._cp_rail_min_page_width)
            assert not cp._cp_rail_container.isHidden(), (
                f"at a {win_w}px window the skills rail hid — it must stay")
        # One number, not two: the threshold is summed from the panes, so it
        # must not move with the window.
        assert len(needs) == 1, f"the threshold moved with the window: {needs}"
    finally:
        drain_deleted()
        cp.close()
        cp.deleteLater()
        spin()


def test_a_live_combat_refresh_does_not_resurrect_the_hidden_rail():
    """A 250ms refresh keeps the always-on rail up, even on a narrow page.

    The rail no longer hides for width (see the sweep test above), so the
    live tick and the damage-view render must both leave it shown at 1180px —
    the width where the old rule hid it. Driving the timer callback directly
    makes the trigger deterministic instead of a race.
    """
    from farever_companion.config import Settings
    from farever_companion.ui.control_panel import ControlPanel
    from tests.qt_helpers import drain_deleted

    def spin(n=8):
        for _ in range(n):
            QtWidgets.QApplication.instance().processEvents()

    cp = ControlPanel(Settings())
    try:
        cp.resize(1180, 740)
        cp.show()
        spin()
        cp._select_nav("combat")
        spin()
        page = cp.stack.widget(cp._pages["combat"])
        # Precondition: at this width the page is narrower than the measured
        # threshold — the exact case the old rule hid the rail for.
        cp._update_combat_rail_for_width()
        assert page.width() < cp._cp_rail_min_page_width
        assert not cp._cp_rail_container.isHidden(), \
            "precondition: the rail must stay up even at 1180px"

        # Neither the damage-view render nor the 250ms timer callback may
        # hide it.
        cp._render_combat_breakdown()
        assert not cp._cp_rail_container.isHidden(), \
            "a damage breakdown render hid the always-on rail"

        cp._refresh_combat_page_live()
        assert page.width() < cp._cp_rail_min_page_width
        assert not cp._cp_rail_container.isHidden(), \
            "the live refresh hid the always-on rail"
    finally:
        drain_deleted()
        cp.close()
        cp.deleteLater()
        spin()


def test_closing_the_app_saves_the_fight_that_was_still_in_progress(moddata):
    """A fight running when the user quits must not vanish.

    Every persist trigger the tracker owns is a fight ENDING (a kill, a wipe,
    the boss engaging, a manual Reset), so an unfinished fight had never
    reached disk: close the app mid-pull and that damage was simply gone when
    it came back up. closeEvent now archives it first - BEFORE the drain
    stops, since that is the moment the last event is gone - and labels it
    "App Closed" rather than a boss outcome, because the fight did not
    conclude and the archive must not claim it did.
    """
    import time

    from farever_companion.config import Settings
    from farever_companion.config.store import config_dir
    from farever_companion.core.damage_events import DamageEvent
    from farever_companion.core.dps_tracker import DpsTracker
    from farever_companion.ui.control_panel import ControlPanel
    from tests.dps_fakes import _FakeModel, _hero, _foe, BOSS, PA

    dps_dir = Path(config_dir()) / "dps"
    m = _FakeModel()
    tr = DpsTracker(m)
    tr.set_history_dir(dps_dir)
    m._units = [_hero(PA), _foe(BOSS, uid="Reblochonk", is_boss=True)]
    tr.update()

    tr.in_boss_fight = True
    tr.boss_session.target_name = "👑 Reblochonk"
    tr.boss_session.target_addr = BOSS
    m.damage.push(DamageEvent(amount=2500.0, skill="A", source_addr=PA,
                              target_addr=BOSS, t=time.time()))
    tr.update()
    assert tr.boss_session.group_damage == 2500.0
    assert not [p for p in dps_dir.rglob("*.json*")
                if p.name != "index.json"], "precondition: nothing on disk yet"

    cp = ControlPanel(Settings())
    try:
        # ControlPanel.model is a read-only view of the attach controller's
        # model, so the wiring goes where the real app puts it.
        cp.attach_ctl.model = _FakeModel()
        cp.attach_ctl.model.dps = tr
        cp._flush_dps_on_close()
    finally:
        tr._history_dir = None

    written = [p for p in dps_dir.rglob("*.json*") if p.name != "index.json"]
    assert written, "the in-progress fight was never written"
    from farever_companion.core import dps_archive
    sessions = dps_archive.read_sessions(written[0])
    assert any(abs(s.group_damage - 2500.0) < 1e-6 for s in sessions), \
        f"the live fight's damage is not in the archive: {written[0]}"
    assert any("App Closed" in (s.name or "") for s in sessions), \
        "an unfinished fight must not be filed as a boss outcome"


def test_closing_the_app_writes_no_activity_log_to_disk(moddata):
    """The Activity Log stays in RAM - nothing is written to moddata on exit.

    It used to be flushed to ``moddata/activity_log.txt`` on every quit, which
    was a per-session disk write for a file nobody read. The page still reads
    the in-memory deque; only the file is gone.
    """
    from farever_companion.config import Settings
    from farever_companion.config.store import config_dir
    from farever_companion.ui.control_panel import ControlPanel

    cp = ControlPanel(Settings())
    try:
        cp.log("Top DPS: archive the run before the window goes")
        cp.log("shutdown")
        assert cp._log_buffer, "the in-memory log must keep its lines"
        assert not hasattr(cp, "_write_activity_log_to_disk"), \
            "shutdown must not write the Activity Log to disk"
    finally:
        destroy_panel(cp)

    assert not (Path(config_dir()) / "activity_log.txt").exists(), \
        "a clean exit created moddata/activity_log.txt"


def test_finished_quest_auto_tracks_the_next_quest_only_when_toggle_is_on():
    """Auto-Track Next applies to quests too: with the toggle on a finished
    quest hands over to the next undone quest; with it off the tracker clears."""
    import types

    from farever_companion.config import Settings
    from farever_companion.geo import activities as geo_activities
    from farever_companion.ui.overlays.entity_gather import EntityGatherMixin

    class _Empty:
        def __iter__(self):
            return iter([])

        def __call__(self, *a, **k):
            return []

    class _Model:
        player_addr = 0

        def __getattr__(self, name):
            return _Empty()

        def live_chest_orbs(self):
            return []

    class _Tracker:
        locked_addr = None

        def __init__(self):
            self.tracked = []
            self.clears = []

        def track(self, kind, key, addr=None):
            self.tracked.append((kind, key))

        def clear(self, reason=""):
            self.clears.append(reason)

    class _Host(EntityGatherMixin):
        def _ranked_orbs(self, *a, **k):
            return []

        def _targets(self):
            return [("activity", a.id) for a in getattr(self, "_activities", [])]

    acts = geo_activities.undone(None, 0.0, 0.0, limit=4, done=[])
    assert len(acts) >= 2
    done_act = acts[0]

    def run(auto_on):
        s = Settings()
        s.show_activities = True
        s.show_gatherables = False
        s.minimap_gatherables = False
        s.auto_select_next_collectible = auto_on
        s.track_kind = "activity"
        s.track_id = geo_activities.track_key(done_act)
        h = _Host()
        h.s, h.model, h._sel = s, _Model(), None
        h._tracker = _Tracker()
        h._gather_data((0.0, 0.0, 0.0), "prof", [done_act.id],
                       400.0, 400.0, False, False)
        return h

    h = run(True)
    assert h._tracker.clears == []
    assert h._tracker.tracked and h._tracker.tracked[-1][0] == "activity"
    assert h._tracker.tracked[-1][1] == geo_activities.track_key(h._activities[0])
    assert h._sel == ("activity", h._activities[0].id)

    h = run(False)
    assert h._tracker.tracked == []
    assert h._tracker.clears == ["activity-done"]


def test_a_hidden_companion_never_returns_to_the_hud_list():
    """Hiding a companion through its collection entry must remove it from the
    HUD's COMPANIONS list. The tracked and selected re-adds run past the
    gather's own hide filter, so the final list is filtered again - the row a
    user hidden can never come back by staying selected."""
    import types

    from farever_companion.config import Settings
    from farever_companion.ui.overlays.entity_gather import EntityGatherMixin

    class _Empty:
        def __iter__(self):
            return iter([])

        def __call__(self, *a, **k):
            return []

    ent = types.SimpleNamespace(
        addr=4321, unit_id="Crab_Ice02", is_foe=True, is_hero=False,
        x=0.0, y=0.0, z=0.0, dist2d=lambda x, y: 5.0)

    class _Model:
        player_addr = 0
        dps = types.SimpleNamespace(last_local_death_m=0.0)

        def __getattr__(self, name):
            return _Empty()

        def units(self):
            return [ent]

        def nearest_companions(self, *a, **k):
            return [(ent, 5.0)]

    class _Host(EntityGatherMixin):
        def _ranked_orbs(self, *a, **k):
            return []

        def _targets(self):
            return []

    s = Settings.load()
    host = _Host()
    host.s, host.model, host._sel, host._tracker = s, _Model(), None, None
    s.toggle_companion_hidden("Crab_Ice02", False)

    def refresh() -> list:
        host._gather_data((0.0, 0.0, 0.0), "prof", [], 400.0, 400.0, False, False)
        host._force_selection_targets((0.0, 0.0, 0.0), "prof", [], 400.0)
        return [(e, d) for e, d in host._comps]

    assert [e.unit_id for e, _ in refresh()] == ["Crab_Ice02"]

    # Selected (the row the user clicked) - and now hidden through the entry.
    host._sel = ("comp", "4321")
    s.toggle_companion_hidden("Crab_Ice02", True)
    assert refresh() == []
    assert host._comps == []


def test_undiscovered_beacons_wear_a_thick_red_ring(_qapp):
    """A respawn point or an obelisk only works after it is discovered, but the
    marker art is the same either way - so an undiscovered one wears a thick
    red ring and a discovered one (marked done from the map) stays plain."""
    from PySide6 import QtGui

    from farever_companion.ui import theme
    from farever_companion.ui.overlays import minimap_render as render

    assert render.needs_discovered_ring("respawn", False) is True
    assert render.needs_discovered_ring("respawn", True) is False
    assert render.needs_discovered_ring("obelisk", False) is True
    assert render.needs_discovered_ring("obelisk", True) is False
    assert render.needs_discovered_ring("dungeon", False) is False

    img = QtGui.QImage(44, 44, QtGui.QImage.Format_ARGB32)
    img.fill(QtGui.QColor(0, 0, 0, 0))
    p = QtGui.QPainter(img)
    render.draw_undiscovered_ring(p, 22.0, 22.0, 15.0)
    p.end()

    red = QtGui.QColor(theme.DANGER)
    on_ring, inside = 0, img.pixelColor(22, 22).alpha()
    for x in range(44):
        for y in range(44):
            c = img.pixelColor(x, y)
            if c.alpha() > 200 and abs(c.red() - red.red()) < 40 \
                    and abs(c.green() - red.green()) < 40 \
                    and abs(c.blue() - red.blue()) < 40:
                on_ring += 1
    assert on_ring > 80          # a real, thick ring (2px around 15px radius)
    assert inside == 0           # outline only - never a filled disc


def test_the_ring_style_reads_over_a_pack_of_mobs(_qapp):
    """The RING style over a crowd: the game's own blue/yellow/red art is
    small and transparent at the edges, so that style adds a translucent
    dark disc for contrast and the accent ring, and stays the brightest
    marker on the map (it is drawn after every POI list)."""
    import types

    from PySide6 import QtGui

    from farever_companion.config import Settings
    from farever_companion.ui import theme
    from farever_companion.ui.overlays import minimap_render as render

    s = Settings()
    s.hud_accent = "#4ade80"
    s.minimap_player_marker = "Arrow Ring"
    cv = types.SimpleNamespace(s=s)

    mob = QtGui.QColor(theme.DANGER)
    img = QtGui.QImage(64, 64, QtGui.QImage.Format_ARGB32)
    img.fill(mob)                      # a mob-red map: the worst backdrop
    p = QtGui.QPainter(img)
    assert render.draw_player_marker(cv, p, 32.0, 32.0, 0.0, 24) is True
    p.end()

    accent = QtGui.QColor("#4ade80")
    ring = sum(1 for x in range(64) for y in range(64)
               if (c := img.pixelColor(x, y)).alpha() > 200
               and abs(c.red() - accent.red()) < 40
               and abs(c.green() - accent.green()) < 40
               and abs(c.blue() - accent.blue()) < 40)
    assert ring > 60                  # the accent ring is actually painted
    # the disc separates the arrow from the mob colour behind it: the centre
    # is opaque and no longer the flat mob red (the arrow art covers it)
    assert img.pixelColor(32, 32).alpha() == 255
    assert img.pixelColor(32, 32) != mob
    assert img.pixelColor(1, 1) == mob  # nothing painted outside the marker


def test_the_player_marker_offers_plain_and_ring_styles(_qapp):
    """The shapes are drawn WITHOUT a circle ("Pointer", "Arrow"); "... Ring"
    adds the dark disc + accent ring for a busy map. The pale-disc
    "Highlight" styles AND the plain dot are gone: an older build's "Dot", a
    retired "... Highlight" name, or any unknown value draws the bare shape
    its name points at, instead of nothing."""
    import types

    from PySide6 import QtGui

    from farever_companion.config import Settings
    from farever_companion.ui import theme
    from farever_companion.ui.overlays import minimap_render as render

    def render_style(style: str, size: int = 27):
        s = Settings()
        s.hud_accent = "#4ade80"
        s.minimap_player_marker = style
        cv = types.SimpleNamespace(s=s)
        img = QtGui.QImage(64, 64, QtGui.QImage.Format_ARGB32)
        img.fill(QtGui.QColor(theme.DANGER))       # a pack of mob markers
        p = QtGui.QPainter(img)
        assert render.draw_player_marker(cv, p, 32.0, 32.0, 1.5707963, size) is True
        p.end()
        return img

    def count(img, want, tol=40):
        return sum(1 for x in range(64) for y in range(64)
                   if (c := img.pixelColor(x, y)).alpha() > 200
                   and abs(c.red() - want.red()) < tol
                   and abs(c.green() - want.green()) < tol
                   and abs(c.blue() - want.blue()) < tol)

    # the shapes are the styles, so the sprite stays the default
    assert Settings().minimap_player_marker == "Arrow"
    # every shipped style is one the renderer knows (the cycle button walks
    # them by name)
    from farever_companion.ui.pages.settings.hud import SettingsHudMixin
    assert SettingsHudMixin.MARKER_STYLES == (
        "Pointer", "Arrow", "Pointer Ring", "Arrow Ring")

    accent = QtGui.QColor("#4ade80")
    mob = QtGui.QColor(theme.DANGER)

    def disc_below(img):
        """How light the disc is just under the shape (bare disc, no ink).

        The mob-red backdrop is itself pale, so a count of light pixels says
        nothing; this one spot is disc in every ringed style.
        """
        return min(img.pixelColor(32, 42).getRgb()[:3])

    # BARE: the shape alone. No disc, no ring - the mob backdrop survives
    # right beside it, which is the whole point of these styles.
    for style in ("Pointer", "Arrow", "Dot", "a value from an older build"):
        img = render_style(style)
        assert img.pixelColor(1, 1) == mob          # no circle painted
        assert img.pixelColor(32, 50) == mob        # nor under the shape
        assert img.pixelColor(32, 32) != mob        # but the marker IS there
    pointer = render_style("Pointer")
    assert count(pointer, accent) > 80              # the chevron is filled ink
    # it is drawn a size up (no ring to separate it from a busy map): its
    # tip reaches higher than the ringed chevron's does
    assert pointer.pixelColor(32, 20).alpha() == 255
    arrow = render_style("Arrow")
    # the arrow is the sprite itself, not the chevron
    assert arrow.pixelColor(32, 32) != pointer.pixelColor(32, 32)

    # RING: the same art on the dark disc with the accent ring
    for style in ("Pointer Ring", "Arrow Ring"):
        img = render_style(style)
        assert count(img, accent) > 60              # the ring is painted
        assert disc_below(img) < 130                # a DARK disc
        assert img.pixelColor(1, 1) == mob         # nothing outside the ring
    assert count(render_style("Pointer Ring"), accent) > 200

    # The pale-disc "Highlight" styles are GONE: an old saved name of one
    # draws the bare shape it names, never a pale disc.
    for style in ("Pointer Highlight", "Arrow Highlight"):
        img = render_style(style)
        assert img.pixelColor(1, 1) == mob
        assert img.pixelColor(32, 50) == mob
    assert render_style("Arrow Highlight").pixelColor(32, 32) == \
        render_style("Arrow").pixelColor(32, 32)

def test_an_opened_beacon_counts_as_discovered(_qapp):
    """The live element state is the discovery rule, not a hand-marked id.

    "Opened" is what an activated respawn point or obelisk reads, "Closed" an
    untouched one; the map's thick red ring is its only "not discovered yet"
    cue, so it has to follow the same answer.
    """
    from farever_companion.core.scene import (is_beacon_point,
                                              is_discovered_beacon)
    from farever_companion.ui.overlays import minimap_render as render

    class E:
        def __init__(self, eid, state, cls="ent.interactible.RespawnPoint"):
            self.elem_id, self.state, self.cls = eid, state, cls

    beacon = E("Z1_World_Greenlands_RespawnPoint_14", "Opened")
    assert is_discovered_beacon(beacon)
    assert not is_discovered_beacon(E(beacon.elem_id, "Closed"))
    assert not is_discovered_beacon(E(beacon.elem_id, None))
    assert render.needs_discovered_ring(
        "respawn", is_discovered_beacon(beacon)) is False
    assert render.needs_discovered_ring(
        "respawn", is_discovered_beacon(E(beacon.elem_id, "Closed"))) is True

    # An obelisk (fast travel) is the same kind of beacon: one activation, so
    # one discovery rule and one ring.
    obel = E("W1_Siagarta_Obelisk_4", "Opened", "ent.interactible.Obelisk")
    assert is_discovered_beacon(obel)
    assert not is_discovered_beacon(E(obel.elem_id, "Closed",
                                      "ent.interactible.Obelisk"))

    # a Refresher has no state and is no beacon at all
    refresher = E("Refresher_Generic", "Opened", "ent.interactible.Refresher")
    assert not is_beacon_point(refresher)
    assert not is_discovered_beacon(refresher)

    # Ascension points are RespawnPoint instances too and keep their own rules
    for eid in ("Z9_Ascension_Checkpoint_2", "Z9_Ascension_Finish_1",
                "Z9_Ascension_Start_1"):
        assert not is_beacon_point(E(eid, "Opened"))
        assert not is_discovered_beacon(E(eid, "Opened"))

def test_the_bare_arrow_keeps_the_size_the_map_always_drew_it(_qapp):
    """`size` is the 1.5x-POI footprint - the diameter of the disc styles.

    The BARE arrow keeps the 1.3x size the map always drew it at. It has no
    disc around it, so at the full 1.5x (plus the dark silhouette that makes
    it readable) the custom arrow read oversized next to every other marker.
    """
    import math
    import types

    from PySide6 import QtGui

    from farever_companion.config import Settings
    from farever_companion.ui import theme
    from farever_companion.ui.overlays import minimap_render as render

    icon = 24
    size = int(icon * 1.5)                  # what minimap.py hands the renderer
    s = Settings()
    s.hud_accent = "#4ade80"
    s.minimap_player_marker = "Arrow"
    img = QtGui.QImage(96, 96, QtGui.QImage.Format_ARGB32)
    img.fill(QtGui.QColor(theme.DANGER))     # a mob backdrop, so ink shows
    p = QtGui.QPainter(img)
    assert render.draw_player_marker(types.SimpleNamespace(s=s), p, 48.0, 48.0,
                                     math.pi / 2, size) is True
    p.end()
    mob = QtGui.QColor(theme.DANGER)
    ys = [y for y in range(96) for x in range(96) if img.pixelColor(x, y) != mob]
    ink = max(ys) - min(ys) + 1
    # 1.3x the icon, plus the silhouette's 1px on each side (and rounding)
    assert ink <= round(icon * 1.3) + 3, ink
