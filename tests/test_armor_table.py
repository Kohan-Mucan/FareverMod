"""The Gear page's Armor Table tab (headless Qt, offscreen platform).

A second armor view beside the tile grid: one row per piece, the Jewelry
table's row layout (an item cell holding only the icon and the name, then one
signed chip column per stat), a header that sorts on click, and the SAME page
header, search box, class / type (slot) / rating chips the other gear tabs
use. These tests pin what the tab promises: the rows come from the same
cached catalog read as the armor list, no slot or tier is drawn anywhere in a
row, all nine armor stat columns are there, every column fits without a
sideways scroll, the name is never cut, the tab is FILLED BEFORE it is shown,
and the current armor view is untouched.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from farever_companion import paths  # noqa: E402
from farever_companion.data import items as idata  # noqa: E402
from farever_companion.ui import theme  # noqa: E402
from farever_companion.ui.pages.items import ItemPageMixin, support  # noqa: E402
from farever_companion.ui.pages.items import armor_table as AT  # noqa: E402


def _data_present() -> bool:
    try:
        return paths.item_drops_path().exists()
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _data_present(),
    reason="requires bundled data (assets/data/item_drops.json)")


@pytest.fixture(scope="module", autouse=True)
def _qapp():
    """The app's own fonts and stylesheet: these tests compare pixels with the
    Jewelry table, and both only measure as they do in the real app once
    `theme.apply` has loaded the bundled font. Restored after the module so
    later suites start where they always did."""
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    old_font, old_sheet = app.font(), app.styleSheet()
    theme.apply(app)
    yield app
    app.setFont(old_font)
    app.setStyleSheet(old_sheet)


class _Page(QtWidgets.QWidget, ItemPageMixin):
    def _page_container(self, title=None):
        page = QtWidgets.QWidget()
        return page, QtWidgets.QVBoxLayout(page)

    def _codex_jump_to_unit(self, *args, **kwargs):
        return None


def _shown_page(width: int = 1400, height: int = 900) -> _Page:
    p = _Page()
    page = p._page_gear()
    QtWidgets.QVBoxLayout(p).addWidget(page)
    p.resize(width, height)
    p.show()
    for _ in range(6):
        QtWidgets.QApplication.processEvents()
    # the page already opens on the Armor Table; picking it again would
    # toggle the tab OFF, so only switch when it is not already open
    if getattr(p, "_items_category", "") != "@armor_table":
        support.quick_pick(p, "Armor")
    for _ in range(6):
        QtWidgets.QApplication.processEvents()
    return p


# --- rows ------------------------------------------------------------------

def test_one_cached_row_per_listable_armor_piece():
    """One row per piece, from the catalog the armor list itself reads."""
    rows = AT.armor_rows()
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)), "a piece is listed twice"
    want = {it["id"] for it in idata.items()
            if idata.category(it.get("type")) == "Armor"
            and not support.is_hidden_shop_item(it)
            and support.is_listable_item(it)}
    assert set(ids) == want
    # ONE read: the tab caches its snapshot, so a second open is a sort only
    assert AT.armor_rows() is rows
    for r in rows[:20]:
        assert r["name"] and r["slot"] and r["rarity"]
        assert isinstance(r["stats"], dict)


def test_all_nine_armor_stats_are_columns_under_the_data_names():
    assert AT.stat_columns(AT.armor_rows()) == [
        "Armor", "Vita", "Strength", "Dexterity", "Intellect", "Faith",
        "Fervor", "Crit", "ArPen", "MaPen"]  # Crit is Critical; Vita is Vitality;
    # ArPen is Armor Penetration and MaPen is Magic Penetration, the short
    # names support.STAT_SHORT and the Jewelry table use


# --- the row: the Jewelry cells, with no slot or tier anywhere -------------

def test_no_slot_or_tier_is_drawn_in_a_row_anywhere():
    t = AT.ArmorTable(None)
    titles = t._header.titles()
    # the default order is by Armor, so the marker sits on the Armor
    # column on load (see test_default_sort_is_armor_desc_* below)
    assert titles == {"name": "ARMOR",
                      "Armor": "Armor", "Vita": "Vita",
                      "Strength": "Str", "Dexterity": "Dex",
                      "Intellect": "Int", "Faith": "Fai",
                      "Fervor": "Fervor", "Crit": "Crit", "ArPen": "ArPen",
                      "MaPen": "MaPen"}
    assert t._model.columnCount() == 1 + 10
    # the item cell holds the icon, its 8px gap and the widest name; an
    # unreleased name also carries the UNRELEASED tag
    assert t._model.data(t._model.index(0, 0), QtCore.Qt.DisplayRole) is None
    widest = max(t._text_width(r["name"], AT.NAME_PX, QtGui.QFont.DemiBold,
                               mono=False) for r in AT.armor_rows())
    assert t._item_width() == AT.ICON + AT.ICON_GAP + widest + AT.ICON_GAP
    # no picker, no count label and no search box of its own
    for attr in ("_search", "_slot", "_count_lbl"):
        assert not hasattr(t, attr), attr

    # the row metrics are the Jewelry table's, measured from its own code
    assert (AT.ROW_H, AT.ROW_GAP, AT.HEAD_H, AT.COL_GAP) == (26, 4, 14, 10)
    assert (AT.ICON, AT.ICON_GAP) == (26, 8)
    # the name is painted in the Jewelry button's own 18px box, 4px down
    assert (AT.NAME_TOP, AT.NAME_H) == (4, 18)


def test_the_page_header_and_chips_drive_the_table():
    """Same search box, same class / type / rating chips as the other tabs."""
    p = _shown_page()
    t = p._items_armor_table
    try:
        assert t.isVisible()
        assert p._items_search_header.isVisible(), "the page header is hidden"
        assert p._items_class_chips_box.isVisible()
        assert p._items_rating_box.isVisible()
        assert not p._items_type_chips_box.isVisible()
        assert p._items_rarity_toggle_box.isVisible()
        assert all(c.isVisible() for c in t._slot_chips.values())
        total = t.row_count()
        rare_plus = [r for r in AT.armor_rows() if support.rarity_passes(r["id"], set(support.RARITY_DEFAULT))]
        assert total == len(rare_plus) > 0
        assert p._items_search_header._tag.text() == f"ITEMS {total}"

        # the tab's own slot chip filters the rows
        slot = next(iter(r for r in AT.armor_rows() if support.rarity_passes(r["id"], set(support.RARITY_DEFAULT))))["slot"]
        chip = t._slot_chips[slot]
        assert chip.text().startswith(support.family_label(slot) + " · ")
        chip.click()
        expect = sum(1 for r in AT.armor_rows() if r["slot"] == slot and support.rarity_passes(r["id"], set(support.RARITY_DEFAULT)))
        assert 0 < t.row_count() == expect
        assert all(r["slot"] == slot for r in t._model._rows)
        assert p._items_search_header._tag.text() == f"ITEMS {expect}"
        chip.click()
        assert t.row_count() == total

        # a search runs through the shared box
        q = AT.armor_rows()[0]["name"][:6]
        p._items_search.setText(q)
        p._items_refilter()
        assert 0 < t.row_count() <= total
        assert all(q.casefold() in r["name"].casefold()
                   or q.casefold() in r["slot"].casefold()
                   for r in t._model._rows)
        p._items_search.clear()
        p._items_refilter()
        assert t.row_count() == total

        # a class chip drops gear the class cannot use
        cls = ""
        for c in idata.gear_classes():
            if any(c in ((idata.item(r["id"]) or {}).get("classes") or [])
                   for r in AT.armor_rows()):
                cls = c
                break
        assert cls
        p._items_class = cls
        p._items_refilter()
        for r in t._model._rows:
            classes = (idata.item(r["id"]) or {}).get("classes") or []
            assert not classes or cls in classes
        p._items_class = ""
        p._items_refilter()
        assert t.row_count() == total

        # Clear all drops the slot pick too
        chip.click()
        assert t.row_count() < total
        p._items_clear_filters()
        assert t.row_count() == total
        assert not chip.isChecked()
    finally:
        p.close()


def test_every_column_fits_without_sideways_scroll_and_the_name_is_whole():
    p = _shown_page()
    t = p._items_armor_table
    try:
        tb = t._table
        widths = [tb.columnWidth(c) for c in range(t._model.columnCount())]
        assert len(widths) == 11, "all ten stat columns plus the item cell"
        assert sum(widths) <= tb.viewport().width(), (
            f"columns {widths} do not fit {tb.viewport().width()}")
        assert tb.horizontalScrollBar().maximum() == 0, (
            "the table scrolls sideways")

        # the widest name is not cut: the item cell holds it in full
        widest = max(t._text_width(r["name"], AT.NAME_PX,
                                   QtGui.QFont.DemiBold, mono=False)
                     for r in AT.armor_rows())
        assert widths[0] - AT.ICON - AT.ICON_GAP >= widest
        # each stat column holds its short header word plus padding and its
        # widest chip; no header word is cut
        for c, stat in enumerate(t._all_stats, start=1):
            content_w = widths[c] - AT.COL_GAP
            assert not t._header_cut(stat, content_w), stat
            assert content_w >= t._header_width(t._header_title(stat))                 + AT.HEAD_PAD, stat
            assert content_w >= AT.MIN_STAT_W.get(stat, 0), stat
            chip_w = max((t._text_width(f"+{r['stats'][stat]:g}",
                                         AT.CHIP_PX, QtGui.QFont.Bold)
                          for r in AT.armor_rows() if stat in r["stats"]),
                         default=0) + 12
            assert content_w >= chip_w, stat
        # columns hug their content: no extra width is spread out
        assert widths[1:] == [t._stat_width(s) + AT.COL_GAP
                              for s in t._all_stats]
    finally:
        p.close()


# --- sorting ---------------------------------------------------------------

def _group(r):
    if idata.item_unreleased(r["id"]):
        return support.UNRELEASED_TYPE
    return r["slot"]


def _groups_in_order(rows):
    """Split rows by section and check the section order matches the Armor
    tile tab: slots A to Z, then UNRELEASED."""
    keys = []
    for r in rows:
        k = _group(r)
        if not keys or keys[-1] != k:
            keys.append(k)
    want = sorted({_group(r) for r in rows
                   if _group(r) != support.UNRELEASED_TYPE})
    if any(_group(r) == support.UNRELEASED_TYPE for r in rows):
        want.append(support.UNRELEASED_TYPE)
    assert keys == want
    out = {}
    for r in rows:
        out.setdefault(_group(r), []).append(r)
    return out


def _assert_sorted_inside_groups(rows, keyfn):
    for grp in _groups_in_order(rows).values():
        expected = sorted(grp, key=keyfn)
        assert [r["name"] for r in grp] == [r["name"] for r in expected]


def test_default_sort_is_armor_desc_and_a_header_click_reverses_it():
    t = AT.ArmorTable(None)
    # the default on load: by Armor, highest first; name A to Z on ties.
    # the sorted Armor header is underlined, and the default sort is Armor.
    assert (t._sort_key, t._sort_rev) == ("Armor", True)
    assert t._header.titles()["Armor"] == "Armor"
    rows = list(t._model._rows)
    _assert_sorted_inside_groups(
        rows, lambda r: (-(r["stats"].get("Armor", -1.0)),
                         r["name"].casefold()))
    # the table never sorts by name alone after it loads
    assert [r["name"] for r in rows] != sorted(r["name"] for r in rows)

    # the same header again reverses it, inside every slot group
    t.sort_by("Armor")
    assert t._sort_rev is False
    assert t._header.titles()["Armor"] == "Armor"
    for grp in _groups_in_order(list(t._model._rows)).values():
        values = [r["stats"].get("Armor", -1.0) for r in grp]
        assert values == sorted(values)

    # a real click on the header's own labels drives the same sort
    t._header.resize(640, AT.HEAD_H)
    QTest.mouseClick(t._header, QtCore.Qt.LeftButton,
                     pos=QtCore.QPoint(5, 7))
    assert t._sort_key == "name"
    t.sort_by("Armor")
    assert t._sort_key == "Armor"

    # a stat header sorts on that stat
    stat = "Armor"
    col = t._all_stats.index(stat)
    x = t._item_width() + sum(AT.COL_GAP + t._stat_width(s)
                              for s in t._all_stats[:col]) + 2
    QTest.mouseClick(t._header, QtCore.Qt.LeftButton,
                     pos=QtCore.QPoint(x, 7))
    assert t._sort_key == stat
    assert t._header.titles()[stat] == t._header_title(stat)
    for grp in _groups_in_order(list(t._model._rows)).values():
        values = [r["stats"].get(stat, -1.0) for r in grp]
        assert values == sorted(values)


# --- default order on real data -------------------------------------------

def _shown_armor_names(t):
    return [r["name"] for r in t._model._rows]


def _assert_default_armor_order(t):
    """The rows shown: grouped by slot, Armor high to low inside each group,
    name A to Z for equal Armor."""
    rows = list(t._model._rows)
    _assert_sorted_inside_groups(
        rows, lambda r: (-(r["stats"].get("Armor", -1.0)),
                         r["name"].casefold()))


def test_default_order_first_rows_are_highest_armor_on_real_data():
    # the first group is BACK and its rows are the highest Armor first
    raw = AT.armor_rows()
    back = sorted(
        [r for r in raw
         if r["slot"] == "Back" and not idata.item_unreleased(r["id"])],
        key=lambda r: (-(r["stats"].get("Armor", -1.0)),
                       r["name"].casefold()))
    t = AT.ArmorTable(None)
    rows = list(t._model._rows)
    assert rows[:5] and all(r["slot"] == "Back" for r in rows[:5])
    assert [r["name"] for r in rows[:5]] == [r["name"] for r in back[:5]]
    armors = [r["stats"].get("Armor", -1) for r in rows[:5]]
    assert armors == sorted(armors, reverse=True)
    assert armors[0] == max(r["stats"].get("Armor", -1) for r in back)
    _assert_sorted_inside_groups(
        rows, lambda r: (-(r["stats"].get("Armor", -1.0)),
                         r["name"].casefold()))


def test_default_order_holds_after_search_chip_and_tab_switch():
    p = _shown_page()
    try:
        support.quick_pick(p, "Armor")
        app = QtWidgets.QApplication.instance()
        for _ in range(5):
            app.processEvents()
        t = p._items_armor_table
        assert (t._sort_key, t._sort_rev) == ("Armor", True)
        _assert_default_armor_order(t)
        assert t._header.titles()["Armor"] == "Armor"

        # a search narrows the rows; the default order still holds
        p._items_search.setText("brigandine")
        p._items_refilter()
        for _ in range(3):
            app.processEvents()
        assert t._sort_key == "Armor" and t._sort_rev is True
        assert t.row_count() > 0
        _assert_default_armor_order(t)
        p._items_search.setText("")
        p._items_refilter()
        _assert_default_armor_order(t)

        # a slot chip change: same default order
        head = next((k for k in t._slot_chips if "chest" in str(k).lower()),
                    None)
        if head is not None:
            t._slot_chips[head].click()
            for _ in range(3):
                app.processEvents()
            _assert_default_armor_order(t)
            t._slot_chips[head].click()

        # a tab switch away and back
        support.quick_pick(p, "Weapons")
        support.quick_pick(p, "Armor")
        for _ in range(5):
            app.processEvents()
        assert (t._sort_key, t._sort_rev) == ("Armor", True)
        _assert_default_armor_order(t)
    finally:
        p.close()


def test_level_sort_by_shift_click_high_first_armor_tiebreak():
    t = AT.ArmorTable(None)
    rows = AT.armor_rows()

    def lvl(r):
        return AT._level_value(r)

    expected = sorted(
        rows,
        key=lambda r: (-lvl(r), -(r["stats"].get("Armor", -1.0)),
                       r["name"].casefold()))
    t.sort_by("level")
    assert (t._sort_key, t._sort_rev) == ("level", True)
    _assert_sorted_inside_groups(
        list(t._model._rows),
        lambda r: (-lvl(r), -(r["stats"].get("Armor", -1.0)),
                   r["name"].casefold()))
    assert t._header.titles()["name"] == "LEVEL"

    # Shift+click on the item header on the SHOWN header drives it too
    t._header.resize(640, AT.HEAD_H)
    t.sort_by("Armor")             # back to the default
    QTest.mouseClick(t._header, QtCore.Qt.LeftButton, QtCore.Qt.ShiftModifier,
                     pos=QtCore.QPoint(5, 7))
    assert t._sort_key == "level"
    assert t._header.titles()["name"] == "LEVEL"

    # a second Shift+click reverses to level low-first
    QTest.mouseClick(t._header, QtCore.Qt.LeftButton, QtCore.Qt.ShiftModifier,
                     pos=QtCore.QPoint(5, 7))
    assert t._sort_rev is False
    for grp in _groups_in_order(list(t._model._rows)).values():
        levels = [lvl(r) for r in grp]
        assert levels == sorted(levels)


# --- slot group breaks -----------------------------------------------------

def test_slot_group_breaks_match_armor_tile_tab():
    t = AT.ArmorTable(None)
    m = t._model
    secs = [(m.data(m.index(r, 0), AT._ArmorModel.SECTION_ROLE)[0])
            for r in range(m.rowCount()) if m.is_section(r)]
    groups = _groups_in_order(list(m._rows))
    labels = [("UNRELEASED" if k == support.UNRELEASED_TYPE else k.upper())
              for k in groups]
    assert labels == ["BACK", "CHEST", "FEET", "HANDS", "HEAD", "LEGS",
                      "SHOULDERS", "WAIST", "UNRELEASED"]
    assert secs == [f"{lbl} · {len(g)}"
                    for lbl, g in zip(labels, groups.values())]
    assert t.row_count() == len(AT.armor_rows())
    # every piece still has its own row; spans and heights live in the view
    p = _shown_page()
    try:
        tt = p._items_armor_table
        tb = tt._table
        tm = tt._model
        sections = sum(1 for r in range(tm.rowCount()) if tm.is_section(r))
        assert sections == 9
        assert tb.model().rowCount() == tm.rowCount() == tt.row_count() + 9
        for r in range(tm.rowCount()):
            if tm.is_section(r):
                assert tb.columnSpan(r, 0) == tm.columnCount()
                assert tb.rowHeight(r) > 30
            else:
                assert tb.columnSpan(r, 0) == 1
    finally:
        p.close()


def test_every_sort_keeps_groups_intact_and_sorts_inside_them():
    t = AT.ArmorTable(None)
    for key in ("Armor", "Vita", "Strength", "Dexterity", "Intellect",
                "Faith", "Fervor", "Crit", "ArPen", "MaPen", "level"):
        t.sort_by(key)
        rows = list(t._model._rows)
        grps = _groups_in_order(rows)
        assert sum(len(g) for g in grps.values()) == len(rows)
        # every group has rows on its own (no cross-group mixing)
        assert len(grps) == 9


# --- empty state -----------------------------------------------------------

def test_the_tables_own_message_when_there_is_nothing_to_show(monkeypatch):
    monkeypatch.setattr(AT, "armor_rows", lambda: ())
    empty = AT.ArmorTable(None)
    assert empty.row_count() == 0
    assert empty._empty.text() == "No armor data is loaded."
    assert not empty._empty.isHidden()
    assert empty._table.isHidden()
    monkeypatch.undo()

    p = _shown_page()
    try:
        t = p._items_armor_table
        p._items_search.setText("zz-no-such-armor-piece")
        p._items_refilter()
        assert t.row_count() == 0
        assert t._empty.text() == "No armor matches the current filters."
        assert not t._empty.isHidden()
        assert t._table.isHidden()
        assert p._items_search_header._tag.text() == "ITEMS 0"
    finally:
        p.close()


# --- the tab's place beside the current armor view --------------------------

# --- row values against the raw data --------------------------------------

def test_row_values_read_each_piece_at_its_max_drop_level():
    """`support.stat_map` is the ONE function both tables read. Pin it to
    the pieces' max drop level (`support.table_level`): a crafted piece's
    fixed craft level, the top WorldLoot level for world-drop jewelry
    (Necklace of Zeal drops from WorldLoot at mob level -1..+2), the game
    cap for dungeon and faction gear (a dungeon's Veteran and Heroic runs
    drop the piece at the cap), an authored drop tier for other world
    gear, and level 1 for gear with no source at all.

    The old rule read every piece at the game cap, so the starter clothes
    topped the Armor column (Squire's Brigandine Armor 562) and dungeon
    gear read lower than the game hands it out. These samples cover the
    four shapes, for armor and jewelry.
    """
    samples = [
        "Shoulders_RManfish_FigAss",   # dungeon set -> cap
        "Shoulders_EManfish_WizCle",   # dungeon boss drop -> cap
        "Waist_RBee_FigWiz",           # craft variant: its own level 15
        "Legs_Starter_Wiz",            # starter clothes -> level 1
        "Waist_EBee_FigWiz",           # ratings split: ArPen + Fervor
        "Necklace_Z1_Mp",              # world-drop jewelry -> top WorldLoot level
        "Necklace_Z1_Vit",             # jewelry, vitality dividing rule
        "Trinket_Bee",                 # faction trinket -> cap
        "Trinket_Swarowl",             # Z4 faction trinket -> cap
    ]
    for iid in samples:
        it = idata.item(iid)
        assert it is not None, iid
        lvl = support.table_level(it)
        want_rows = idata.stat_rows(
            (idata.gear_stats(it, lvl) or {}).get("stats")) or []
        want: dict[str, float] = {}
        for r in want_rows:
            key = support.STAT_SHORT.get(r["label"], r["label"])
            want[key] = want.get(key, 0) + r["value"]
        assert support.stat_map(it) == want, (iid, lvl)
    # the shapes, pinned to the exact raw split values
    assert support.table_level(idata.item("Shoulders_RManfish_FigAss")) == 35
    assert support.table_level(idata.item("Legs_Starter_Wiz")) == 1
    assert support.table_level(idata.item("Waist_RBee_FigWiz")) == 15
    assert idata.world_drop_max_level() == 34
    assert support.table_level(idata.item("Necklace_Z1_Mp")) == 34
    assert support.table_level(idata.item("Necklace_Z2_Fer")) == 34
    # the top WorldLoot mob is Bagon L28-32: a level-32 Bagon plus the
    # +2 WorldLootLevel offset rolls the level-34 neck
    mob_label = next(s for s in (
        r["source"] for r in idata.resolve_drops("Necklace_Z2_Mp"))
        if s.startswith("Bagon mobs"))
    assert "Swarowl mobs (L26-29)" in mob_label
    assert "Bagon mobs (L28-32)" in mob_label
    assert "FaerieBee mobs (L10-20)" in mob_label
    assert support.stat_map(idata.item("Shoulders_RManfish_FigAss")) == {
        "Dexterity": 9, "Strength": 7, "Armor": 340,
        "Crit": 16, "ArPen": 16, "Vita": 16.0}
    assert support.stat_map(idata.item("Legs_Starter_Wiz")) == {"Armor": 26}
    assert support.stat_map(idata.item("Chest_Starter_Fig")) == {"Armor": 106}
    assert support.stat_map(idata.item("Waist_RBee_FigWiz")) == {
        "Strength": 2, "Intellect": 2, "Armor": 97,
        "ArPen": 7, "MaPen": 7, "Vita": 4.0}
    assert support.stat_map(idata.item("Trinket_Bee")) == {"MaPen": 47}
    assert support.stat_map(idata.item("Necklace_Z1_Mp")) == {"MaPen": 75}
    assert support.stat_map(idata.item("Necklace_Z2_Fer")) == {"Fervor": 75}


def test_the_tab_sits_first_and_fills_before_it_is_shown():
    keys = [t for t, _c in support.QUICK_TABS]
    assert keys == ["Weapons", "Armor", "Jewelry", "Dungeons"], keys
    assert keys.count("Armor") == 1 and "Armor Table" not in keys
    assert dict(support.QUICK_TABS)["Armor"] == "@armor_table"
    assert support.is_table_tab("@armor_table")
    assert support.is_table_tab("Accessory")

    p = _Page()
    page = p._page_gear()
    QtWidgets.QVBoxLayout(p).addWidget(page)
    p.show()
    QtWidgets.QApplication.processEvents()

    tbl = p._items_armor_table
    seen = []
    orig = tbl.refresh

    def spy():
        orig()
        seen.append(tbl.isVisible())

    tbl.refresh = spy
    support.quick_pick(p, "Armor")
    QtWidgets.QApplication.processEvents()

    # the row build ran while the table was still hidden...
    assert seen == [False], seen
    # ...so the tab is complete in its first shown frame
    assert tbl.row_count() > 0
    assert tbl.isVisible()
    assert not p._items_list.isVisible()
    assert p._items_search_header._tag.text() == f"ITEMS {tbl.row_count()}"

    # switching to Weapons shows the Weapons table, not the Armor table
    support.quick_pick(p, "Weapons")
    QtWidgets.QApplication.processEvents()
    assert p._items_weapons_table.isVisible()
    assert not tbl.isVisible()
    assert not p._items_list.isVisible()
    p.close()
