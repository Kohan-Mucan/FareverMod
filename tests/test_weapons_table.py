"""The Gear page's Weapons table tab (headless Qt, offscreen platform).

The Weapons tab is a table built from the same design as the Armor table:
every weapon in one sortable row, grouped by weapon family, with the short
stat headers and chips that hug their columns.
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
from farever_companion.ui.pages.items import weapons_table as WT  # noqa: E402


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
    return p


def test_one_cached_row_per_listable_weapon_piece():
    rows = WT.weapon_rows()
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)) == 46
    assert WT.weapon_rows() is rows
    want = {it["id"] for it in idata.items()
            if idata.category(it.get("type")) == "Weapons"
            and not support.is_hidden_shop_item(it)
            and support.is_listable_item(it)}
    assert set(ids) == want
    for r in rows[:20]:
        assert r["name"] and r["slot"] and r["rarity"]
        assert isinstance(r["stats"], dict)


def test_weapon_columns_use_the_same_short_headers():
    t = WT.WeaponsTable(None)
    titles = t._header.titles()
    assert titles == {"name": "WEAPON",
                      "Armor": "Armor", "Vita": "Vita",
                      "Strength": "Str", "Dexterity": "Dex",
                      "Intellect": "Int", "Faith": "Fai",
                      "Fervor": "Fervor", "Crit": "Crit", "ArPen": "ArPen",
                      "MaPen": "MaPen"}
    assert t._model.columnCount() == 11
    assert WT.stat_columns(WT.weapon_rows()) == [
        "Armor", "Vita", "Strength", "Dexterity", "Intellect", "Faith",
        "Fervor", "Crit", "ArPen", "MaPen"]


def test_weapon_rows_group_by_family_and_sort_inside_groups():
    t = WT.WeaponsTable(None)
    assert (t._sort_key, t._sort_rev) == ("name", True)
    m = t._model
    secs = [m.data(m.index(r, 0), m.SECTION_ROLE)[0]
            for r in range(m.rowCount()) if m.is_section(r)]
    assert secs == ["AXES · 5", "BOOK · 3", "BOW · 2", "CRESCENT · 2",
                    "DAGGERS · 3", "FISTS · 2", "HALOS · 2", "KATANA · 1",
                    "MACES · 5", "SCEPTER · 3", "SHIELD · 5", "SPEAR · 2",
                    "STAFF · 4", "SWORDS · 5", "THROWN · 2"]
    assert m.rowCount() == 46 + 15

    def families(rows):
        out = {}
        for r in rows:
            out.setdefault(WT._group_key(r), []).append(r)
        return out

    for grp in families(list(m._rows)).values():
        names = [r["name"].casefold() for r in grp]
        assert names == sorted(names)

    t.sort_by("Fervor")
    assert t._sort_key == "Fervor"
    for grp in families(list(m._rows)).values():
        vals = [r["stats"].get("Fervor", -1.0) for r in grp]
        assert vals == sorted(vals, reverse=True)

    t._header.resize(640, WT.HEAD_H)
    t.sort_by("name")
    QTest.mouseClick(t._header, QtCore.Qt.LeftButton, QtCore.Qt.ShiftModifier,
                     pos=QtCore.QPoint(5, 7))
    assert t._sort_key == "level"
    assert t._header.titles()["name"] == "LEVEL"


def test_weapon_table_fits_and_headers_are_not_cut():
    p = _shown_page()
    t = p._items_weapons_table
    try:
        assert t.isVisible() and not p._items_list.isVisible()
        assert p._items_search_header._tag.text() == f"ITEMS {t.row_count()}"
        tb = t._table
        widths = [tb.columnWidth(c) for c in range(t._model.columnCount())]
        assert len(widths) == 11
        assert sum(widths) <= tb.viewport().width()
        assert tb.horizontalScrollBar().maximum() == 0
        widest = max(t._text_width(r["name"], WT.NAME_PX,
                                   QtGui.QFont.DemiBold, mono=False)
                     for r in WT.weapon_rows())
        assert widths[0] - WT.ICON - WT.ICON_GAP >= widest
        for c, stat in enumerate(t._all_stats, start=1):
            content_w = widths[c] - WT.COL_GAP
            assert not t._header_cut(stat, content_w), stat
            assert content_w >= t._header_width(t._header_title(stat)) \
                + WT.HEAD_PAD, stat
            chip_w = max((t._text_width(f"+{r['stats'][stat]:g}",
                                         WT.CHIP_PX, QtGui.QFont.Bold)
                          for r in WT.weapon_rows() if stat in r["stats"]),
                         default=0) + 12
            assert content_w >= chip_w, stat
        for r in range(t._model.rowCount()):
            if t._model.is_section(r):
                assert tb.columnSpan(r, 0) == t._model.columnCount()
        p._items_search.setText("zz-no-such-weapon")
        p._items_refilter()
        assert t.row_count() == 0
        assert t._empty.text() == "No weapons match the current filters."
    finally:
        p.close()


def test_opening_dungeons_clears_an_item_card_from_another_tab():
    p = _shown_page()
    try:
        # seed the Dungeons card so a stale stamp would skip its redraw
        support.quick_pick(p, "Dungeons")
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
        p._items_dungeon_view._pick("Kobold")
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
        support.quick_pick(p, "Weapons")
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
        item_ids = {"Weapons": "Sword_Craft",
                    "Armor": "Chest_Z1U1_Fig",
                    "Jewelry": "Finger_Z4R_Craft_Fer"}
        for tab, iid in item_ids.items():
            support.quick_pick(p, tab)
            for _ in range(4):
                QtWidgets.QApplication.processEvents()
            p._items_show_id(iid)
            for _ in range(4):
                QtWidgets.QApplication.processEvents()
            assert p._items_shown_id == iid
            support.quick_pick(p, "Dungeons")
            for _ in range(4):
                QtWidgets.QApplication.processEvents()
            assert p._items_category == "@dungeon"
            assert p._items_shown_id is None
            assert p._dg_pane_state == "boss"
            labels = [w.text() for w in p._items_detail.findChildren(
                QtWidgets.QLabel) if w.text()]
            item_name = (idata.item(iid) or {}).get("name") or iid
            assert not any(item_name == txt for txt in labels), labels
            assert any("Dungeons" in txt for txt in labels), labels
            support.quick_pick(p, "Weapons")
            for _ in range(4):
                QtWidgets.QApplication.processEvents()
    finally:
        p.close()


def test_leaving_dungeons_clears_the_detail_card():
    p = _shown_page()
    try:
        support.quick_pick(p, "Dungeons")
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
        p._items_dungeon_view._pick("Kobold")
        for _ in range(4):
            QtWidgets.QApplication.processEvents()
        assert p._items_shown_id is None
        assert p._items_detail_lay.count() > 1
        for tab in ("Weapons", "Armor", "Jewelry"):
            support.quick_pick(p, "Dungeons")
            for _ in range(4):
                QtWidgets.QApplication.processEvents()
            p._items_dungeon_view._pick("Kobold")
            for _ in range(4):
                QtWidgets.QApplication.processEvents()
            support.quick_pick(p, tab)
            for _ in range(4):
                QtWidgets.QApplication.processEvents()
            assert p._items_category != "@dungeon"
            assert p._items_shown_id is None
            labels = [w.text() for w in p._items_detail.findChildren(
                QtWidgets.QLabel) if w.text()]
            assert any("Select an item" in txt for txt in labels), labels
    finally:
        p.close()
