"""Chest-orb gold-orb grouping: burst matching, persistence, list rows,
and the grouping tick (headless, no game).

The matcher (`core.chest_orb_groups`) is pure, so most tests feed it fake
live elements. The tick test drives `OverlayManager._chest_orb_group_tick`
with a fake model/settings, and the list tests build the real
`ChestOrbListView` on the fake settings the codex tests use.
"""
from __future__ import annotations

import os
import pathlib
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6 import QtCore, QtWidgets  # noqa: E402

from farever_companion.core import chest_orb_groups as g  # noqa: E402
from farever_companion.core.chest_resolver import is_event_orb_id  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


REAL_BASE = "W1_Siagarta_ChestOrb_12"
REAL_CHEST = REAL_BASE + "_Chest_1"
REAL_ORB1 = REAL_BASE + "_Orb_1"
REAL_ORB2 = REAL_BASE + "_Orb_2"
REAL_ORB3 = REAL_BASE + "_Orb_3"

BASE = "Z1_World_Greenlands_ChestOrb_1"
START = BASE + "_StartOrb_1"
ORB1 = BASE + "_Orb_1"
ORB2 = BASE + "_Orb_2"
ORB3 = BASE + "_Orb_3"


def _el(eid, x=0.0, y=0.0, z=0.0, state="Enabled"):
    return SimpleNamespace(elem_id=eid, x=x, y=y, z=z, state=state)


# --- matcher ---------------------------------------------------------------

def test_classifier_sanity_for_fixture_ids():
    assert is_event_orb_id(START) and is_event_orb_id(ORB1)
    assert not is_event_orb_id(BASE)


def test_opened_chest_vanishing_is_an_opening():
    prev = [_el(START, 10, 10, 5)]
    assert g.opened_chests(prev, [], (12.0, 10.0, 5.0)) == [
        {"id": START, "x": 10.0, "y": 10.0, "z": 5.0, "how": "vanished"}]
    # No player position at all: a vanish is never an open (item 5).
    assert g.opened_chests(prev, []) == []
    assert g.opened_chests(prev, [], None) == []


def test_vanish_far_from_player_is_not_an_opening():
    # An orb leaving the read range vanishes far from the player. Arming a
    # watch from that attached the next pre-existing gold orb that loaded
    # nearby (Bug 1: a child before any chest was opened).
    prev = [_el(START, 900, 900, 5)]
    assert g.opened_chests(prev, [], (100.0, 100.0, 5.0)) == []
    # An opened STATE read live still counts at any distance.
    cur = [_el(START, 900, 900, 5, "Opened")]
    assert g.opened_chests(prev, cur, (100.0, 100.0, 5.0))[0]["how"] == "state"


def test_opened_chest_turning_opened_state_is_an_opening():
    prev = [_el(START, 10, 10, 5, "Enabled")]
    cur = [_el(START, 10, 10, 5, "Opened")]
    assert g.opened_chests(prev, cur)[0]["id"] == START


def test_start_orb_disabled_before_run_is_not_an_opening():
    # Disabled is a start orb's pre-run state: present and Disabled this
    # tick must not read as "opened".
    prev = [_el(START, 10, 10, 5, "Enabled")]
    cur = [_el(START, 10, 10, 5, "Disabled")]
    assert g.opened_chests(prev, cur) == []


def test_collectible_orb_turning_done_is_not_an_opening():
    prev = [_el(ORB1, 0, 0, 0, "Enabled")]
    cur = [_el(ORB1, 0, 0, 0, "Disabled")]
    assert g.opened_chests(prev, cur) == []


def test_new_gold_orbs_only_new_and_not_done():
    prev = [_el(START)]
    cur = [_el(START), _el(ORB1, 1, 0, 0), _el(ORB2, 2, 0, 0, "Disabled")]
    assert [o["id"] for o in g.new_gold_orbs(prev, cur)] == [ORB1]


def test_end_chest_closed_to_locked_is_an_opening():
    # Real game data: the end chest reads Closed before open and Locked
    # after, at the same spot. Locked counts ONLY as that transition,
    # at any player distance.
    prev = [_el(REAL_CHEST, 10, 10, 5, "Closed")]
    cur = [_el(REAL_CHEST, 10, 10, 5, "Locked")]
    out = g.opened_chests(prev, cur, (900.0, 900.0, 5.0))
    assert out == [{"id": REAL_CHEST, "x": 10.0, "y": 10.0, "z": 5.0,
                    "how": "locked"}]
    # Other accepted opened states still count for the end chest.
    cur2 = [_el(REAL_CHEST, 10, 10, 5, "Opened")]
    assert g.opened_chests(prev, cur2)[0]["how"] == "state"
    # Locked at start with NO named orb live opens nothing: the state
    # alone is not proof (a plain locked world chest reads the same).
    first_seen = [_el(REAL_CHEST, 10, 10, 5, "Locked")]
    assert g.opened_chests(first_seen, cur) == []
    # Locked at start WITH named orbs already live counts (the orbs
    # prove the open - the chest was opened before the app started).
    with_orbs = first_seen + [_el(REAL_ORB1, 20, 10, 5)]
    out2 = g.opened_chests([], with_orbs)
    assert out2 == [{"id": REAL_CHEST, "x": 10.0, "y": 10.0, "z": 5.0,
                     "how": "locked-at-start"}]
    # A chest read Closed at start never counts, even with named orbs.
    closed_with = [_el(REAL_CHEST, 10, 10, 5, "Closed"),
                   _el(REAL_ORB1, 20, 10, 5)]
    assert g.opened_chests([], closed_with) == []
    # Still Closed: not opened.
    assert g.opened_chests(prev, prev) == []
    # Already done last tick: not a new opening.
    assert g.opened_chests(cur, cur) == []


def test_activity_named_orb_at_200m_attaches():
    # Real game data: burst orbs land 94 m / 113 m / 180 m out (and
    # further). Distance and floor do not apply to a name link.
    watches = [{"id": REAL_CHEST, "x": 0.0, "y": 0.0, "z": 0.0,
                "until": float("inf")}]
    far = {"id": REAL_ORB3, "x": 200.0, "y": 0.0, "z": -40.0}
    assert g.match_new_orbs([far], watches) == [(REAL_BASE, far)]
    assert g.match_why(far, watches) == "activity-name"
    assert g.offer_rejection(far, watches) == ""
    # A foreign near orb keeps the near-open fallback rule.
    foreign = {"id": BASE.replace("ChestOrb_1", "ChestOrb_9") + "_Orb_1",
               "x": 5.0, "y": 0.0, "z": 0.0}
    assert g.match_new_orbs([foreign], watches) == [(REAL_BASE, foreign)]
    assert g.match_why(foreign, watches) == "near-open"


def test_match_within_radius_and_same_floor_only():
    # A FOREIGN orb (different activity) still needs 15 m + same floor.
    # Pairs carry the chest's activity BASE id (the key the static index,
    # the saved groups and the list lookup all use).
    watches = [{"id": START, "x": 0.0, "y": 0.0, "z": 0.0, "until": 9e9}]
    near = {"id": ORB1, "x": 10.0, "y": 0.0, "z": 1.0}
    far = {"id": BASE.replace("ChestOrb_1", "ChestOrb_9") + "_Orb_2",
           "x": 40.0, "y": 0.0, "z": 0.0}
    below = {"id": BASE.replace("ChestOrb_1", "ChestOrb_8") + "_Orb_3",
             "x": 5.0, "y": 0.0, "z": -20.0}
    pairs = g.match_new_orbs([near, far, below], watches)
    assert pairs == [(BASE, near)]


def test_match_same_activity_orb_at_any_distance_or_z():
    # The game names its burst orbs after the chest (`..._ChestOrb_1_Orb_1`
    # under a `..._ChestOrb_1_StartOrb_1` watch), so the id link beats the
    # 15 m / same-floor scatter guess: a burst orb landing far out or on
    # another z still joins its own chest (Bug 2).
    watches = [{"id": START, "x": 0.0, "y": 0.0, "z": 0.0, "until": 9e9}]
    far = {"id": ORB2, "x": 40.0, "y": 0.0, "z": 0.0}
    below = {"id": ORB3, "x": 5.0, "y": 0.0, "z": -20.0}
    assert g.match_new_orbs([far, below], watches) == [(BASE, far), (BASE, below)]
    # A foreign orb still needs range + floor.
    foreign_far = {"id": BASE.replace("ChestOrb_1", "ChestOrb_9") + "_Orb_1",
                   "x": 40.0, "y": 0.0, "z": 0.0}
    assert g.match_new_orbs([foreign_far], watches) == []
    assert g.offer_rejection(foreign_far, watches).startswith("too far")
    assert g.offer_rejection(far, watches) == ""


def test_match_two_orbs_not_forced_to_three():
    watches = [{"id": START, "x": 0.0, "y": 0.0, "z": 0.0, "until": 9e9}]
    orbs = [{"id": ORB1, "x": 3.0, "y": 0.0, "z": 0.0},
            {"id": ORB2, "x": -3.0, "y": 0.0, "z": 0.0}]
    assert len(g.match_new_orbs(orbs, watches)) == 2


def test_child_done_by_state_and_by_close_absence():
    live = {ORB1: _el(ORB1, state="Disabled")}
    assert g.child_done({"id": ORB1, "x": 1, "y": 1, "z": 0}, live)
    child = {"id": ORB2, "x": 100.0, "y": 100.0, "z": 0.0,
             "_px": 100.0, "_py": 100.0}
    assert g.child_done(child, {})          # vanished under our feet
    far = {"id": ORB3, "x": 900.0, "y": 900.0, "z": 0.0,
           "_px": 100.0, "_py": 100.0}
    assert not g.child_done(far, {})        # out of range: no opinion


def test_clean_groups_drops_garbage():
    assert g.clean_groups(None) == {}
    assert g.clean_groups("nope") == {}
    # A group saved under the start orb's own id (the old tick) is
    # normalised to the activity base the Chest / Orb list looks up.
    assert g.clean_groups({START: [{"id": ORB1, "x": 1, "y": 2}]}) == {
        BASE: [{"id": ORB1, "x": 1.0, "y": 2.0, "z": 0.0}]}
    assert g.clean_groups({START: [{"x": 1}], "": [],
                           BASE: "junk"}) == {}


def test_tick_far_vanish_arms_no_watch_and_no_child():
    # Bug 1 shape: the start orb unloads far away, then a pre-existing
    # gold orb of its chain loads beside the player's old spot. No real
    # open happened, so no watch and no child may appear.
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    fill = BASE.replace("ChestOrb_1", "ChestOrb_9") + "_Orb_1"
    mgr = _manager(settings, tracker,
                   [_el(START, 100, 103, 5), _el(fill, 500, 500, 5)])
    mgr.model._xyz = (900.0, 900.0, 5.0)          # player far away
    mgr._chest_orb_group_tick("Mage")
    mgr.model._elements = [_el(fill, 500, 500, 5)]   # START unloaded
    mgr._chest_orb_group_tick("Mage")
    assert mgr._orb_group_watches == []
    mgr.model._elements = [_el(fill, 500, 500, 5), _el(ORB1, 103, 100, 5)]
    mgr._chest_orb_group_tick("Mage")
    assert settings._groups == {}


def test_tick_groups_keyed_by_base_so_list_finds_children():
    # The saved group must sit under the id the static chest row carries,
    # or remaining_items (groups.get(c.chest_id)) never shows the children.
    from farever_companion.geo import chests as geo_chests
    if not any(c.chest_id == BASE for c in geo_chests.load_chests()):
        pytest.skip("fixture chest not in the static index")
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [_el(START, 100, 103, 5)])
    mgr._chest_orb_group_tick("Mage")
    mgr.model._elements = [_el(ORB1, 103, 100, 5)]
    mgr._chest_orb_group_tick("Mage")
    page = _ListPage(_ListSettings(settings._groups))
    row = _chest_row(page)
    assert row["expandable"] is False and row["children"] == []
    group = _group_row(page)
    assert group["expandable"] is True
    assert [c["id"] for c in group["children"]] == [ORB1]


def test_tick_real_chest_closed_locked_then_far_orbs_attach(
        tmp_path, monkeypatch):
    # The live report shape: chest Closed, then Locked in place; the
    # three burst orbs appear far out. They attach same tick, keyed by
    # the activity base, and the dev log names the rules.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [])
    mgr.model._chests = [_el(REAL_CHEST, 100, 103, 5, "Closed")]
    mgr._chest_orb_group_tick("Mage")
    assert settings._groups == {}
    mgr.model._chests = [_el(REAL_CHEST, 100, 103, 5, "Locked")]
    mgr.model._elements = [_el(REAL_ORB1, 194, 103, 5),
                           _el(REAL_ORB2, 213, 103, 40),
                           _el(REAL_ORB3, 280, 103, -30)]
    mgr._chest_orb_group_tick("Mage")
    kids = settings._groups[REAL_BASE]
    assert [k["id"] for k in kids] == [REAL_ORB1, REAL_ORB2, REAL_ORB3]
    text = pathlib.Path(log_path).read_text(
        encoding="utf-8", errors="replace")
    assert f"OPEN detected chest={REAL_CHEST}" in text and "how=locked" in text
    assert f"ORB accepted id={REAL_ORB1} chest={REAL_BASE} why=activity-name" in text
    assert f"ORB accepted id={REAL_ORB3} chest={REAL_BASE} why=activity-name" in text


def test_tick_chest_locked_at_start_groups_named_orbs(tmp_path, monkeypatch):
    # The chest was opened before the app started: it reads Locked from
    # the first tick, with its three named orbs already in the world.
    # No Closed -> Locked moment happens while the app runs, yet all
    # three orbs attach at once, at any distance and floor. A chest
    # that reads Closed instead groups nothing.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [])
    mgr.model._chests = [_el(REAL_CHEST, 100, 103, 5, "Closed")]
    mgr.model._elements = [_el(REAL_ORB1, 194, 103, 5),
                           _el(REAL_ORB2, 213, 103, 40),
                           _el(REAL_ORB3, 280, 103, -30)]
    mgr._chest_orb_group_tick("Mage")        # Closed at start: nothing
    assert settings._groups == {}
    # New scene, chest already Locked from the first tick (no Closed
    # seen while the app runs) - reset the session memory first.
    mgr._reset_orb_groups()
    mgr._orb_group_profile = None
    mgr.model._chests = [_el(REAL_CHEST, 100, 103, 5, "Locked")]
    mgr._chest_orb_group_tick("Mage")        # Locked at start: all attach
    kids = settings._groups[REAL_BASE]
    assert [k["id"] for k in kids] == [REAL_ORB1, REAL_ORB2, REAL_ORB3]
    text = pathlib.Path(log_path).read_text(
        encoding="utf-8", errors="replace")
    assert f"OPEN detected chest={REAL_CHEST}" in text \
        and "how=locked-at-start" in text, text
    assert f"ORB accepted id={REAL_ORB3} chest={REAL_BASE}" in text \
        and "why=activity-name" in text, text


def test_tick_unopened_real_chest_never_shows_a_child():
    # False-positive guard with the real ids: the chest never opens, so
    # a same-activity orb loading nearby must not attach (no watch).
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [])
    mgr.model._chests = [_el(REAL_CHEST, 100, 103, 5, "Closed")]
    mgr._chest_orb_group_tick("Mage")
    mgr.model._elements = [_el(REAL_ORB1, 103, 100, 5)]
    mgr._chest_orb_group_tick("Mage")
    assert settings._groups == {}
    assert mgr._orb_group_watches == []


def test_dev_log_lines_for_open_and_each_offered_orb(tmp_path, monkeypatch):
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [_el(START, 100, 103, 5)])
    mgr._chest_orb_group_tick("Mage")
    foreign = BASE.replace("ChestOrb_1", "ChestOrb_9") + "_Orb_1"
    mgr.model._elements = [_el(ORB1, 103, 100, 5), _el(foreign, 500, 100, 5)]
    mgr._chest_orb_group_tick("Mage")
    text = pathlib.Path(log_path).read_text(encoding="utf-8", errors="replace")
    assert "OPEN detected" in text and START in text
    assert f"ORB accepted id={ORB1}" in text
    assert f"ORB rejected id={foreign}" in text and "too far" in text
    # Without the dev start the same tick writes nothing.
    monkeypatch.delenv("FAREVER_DEV_CRASH_LOG")
    mgr.model._elements = [_el(ORB2, 104, 100, 5)]
    mgr._chest_orb_group_tick("Mage")
    text2 = pathlib.Path(log_path).read_text(encoding="utf-8", errors="replace")
    assert text2 == text


# --- persistence -----------------------------------------------------------

def test_groups_round_trip_and_old_profile_loads(tmp_path, monkeypatch):
    monkeypatch.setenv("FAREVER_MODDATA_DIR", str(tmp_path))
    from farever_companion.config import Settings
    from farever_companion.config import profdb

    a = Settings()
    assert a.get_chest_orb_groups("Mage") == {}
    groups = {START: [{"id": ORB1, "x": 1.0, "y": 2.0, "z": 3.0},
                      {"id": ORB2, "x": 4.0, "y": 5.0, "z": 6.0}]}
    assert a.set_chest_orb_groups(groups, "Mage") is True
    assert a.set_chest_orb_groups(groups, "Mage") is False   # no change
    a.flush_all_profile_writes()

    data = profdb.read_profile_dict_from_db("Mage")
    # Saved under the activity base id (clean_groups normalises on write).
    assert data["chest_orb_groups"] == {
        BASE: [{"id": ORB1, "x": 1.0, "y": 2.0, "z": 3.0},
               {"id": ORB2, "x": 4.0, "y": 5.0, "z": 6.0}]}

    b = Settings.load()
    assert b.get_chest_orb_groups("Mage") == data["chest_orb_groups"]
    # An old profile with no groups key loads as empty groups.
    assert b.get_chest_orb_groups("Oldtimer") == {}
    # Groups never enter settings.json.
    assert "chest_orb_groups" not in b._serialized_settings()


# --- tick end-to-end -------------------------------------------------------

class _GroupSettings:
    """Minimal settings surface `OverlayManager._chest_orb_group_tick`
    reads: groups storage + track fields."""

    def __init__(self):
        self._groups = {}
        self.track_kind = ""
        self.track_id = ""

    def get_chest_orb_groups(self, profile=None):
        return self._groups

    def set_chest_orb_groups(self, groups, profile=None):
        from farever_companion.core.chest_orb_groups import clean_groups
        cleaned = clean_groups(groups)
        if cleaned == self._groups:
            return False
        self._groups = cleaned
        return True


class _FakeModel:
    def __init__(self, elements, xyz=(100.0, 100.0, 5.0)):
        self._elements = list(elements)
        self._chests = []
        self._xyz = xyz

    def live_chest_orbs(self):
        return list(self._elements)

    def live_chests(self):
        return list(self._chests)

    def player_xyz(self):
        return self._xyz

    def player_profile(self):
        return "Mage"


class _FakeTracker:
    def __init__(self, settings):
        self._s = settings
        self.tracked = []
        self.group_children = []

    def set_group_children(self, children):
        self.group_children = list(children or [])

    def track(self, kind, key, addr=None):
        if kind == "chest_orb":
            kind = "chest"
        self._s.track_kind, self._s.track_id = kind, key
        self.tracked.append((kind, key))



def _manager(settings, tracker, elements):
    from farever_companion.ui.overlay_manager import OverlayManager
    mgr = OverlayManager.__new__(OverlayManager)
    QtCore.QObject.__init__(mgr)
    mgr.s = settings
    mgr.tracker = tracker
    mgr.model = _FakeModel(elements)
    mgr._reset_orb_groups()
    return mgr


def test_tick_opens_attaches_and_takes_no_target():
    # Opening a chest groups its burst orbs but NEVER takes a target: no
    # target on a live open, and collecting an orb moves nothing.
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [_el(START, 100, 103, 5)])

    mgr._chest_orb_group_tick("Mage")            # seed tick: no opening yet
    assert settings._groups == {}

    # Chest opened (start orb gone); its 3 gold orbs burst out nearby.
    mgr.model._elements = [_el(ORB1, 103, 100, 5), _el(ORB2, 110, 100, 5),
                           _el(ORB3, 100, 112, 5)]
    mgr._chest_orb_group_tick("Mage")
    kids = settings._groups[BASE]   # keyed by the static base id, not START
    assert [k["id"] for k in kids] == [ORB1, ORB2, ORB3]
    assert tracker.tracked == []                 # nothing was taken
    assert settings.track_id == ""

    # Collect ORB1 (reads Disabled): the group shrinks, no target appears.
    mgr.model._elements = [_el(ORB1, 103, 100, 5, "Disabled"),
                           _el(ORB2, 110, 100, 5), _el(ORB3, 100, 112, 5)]
    mgr._chest_orb_group_tick("Mage")
    assert [k["id"] for k in settings._groups[BASE]] == [ORB2, ORB3]
    assert settings.track_id == ""

    # A hand pick stays exactly where it was.
    tracker.track("pos", "9,9,9|Npc|npc1")
    mgr.model._elements = [_el(ORB2, 110, 100, 5, "Disabled"),
                           _el(ORB3, 100, 112, 5)]
    mgr._chest_orb_group_tick("Mage")
    assert [k["id"] for k in settings._groups[BASE]] == [ORB3]
    assert settings.track_id == "9,9,9|Npc|npc1"


def test_tick_groups_but_never_tracks():
    # No setting governs the tick any more: it groups the orbs and
    # never takes a target.
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [_el(START, 100, 103, 5)])
    mgr._chest_orb_group_tick("Mage")
    mgr.model._elements = [_el(ORB1, 103, 100, 5)]
    mgr._chest_orb_group_tick("Mage")
    assert ORB1 in {k["id"] for k in settings._groups[BASE]}
    assert settings.track_id == ""
    assert tracker.tracked == []


def test_tick_leaves_a_fresh_hand_pick_put():
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [_el(START, 100, 103, 5)])
    mgr._chest_orb_group_tick("Mage")
    tracker.track("pos", "9,9,9|Npc|npc1")       # picked just now
    mgr.model._elements = [_el(ORB1, 103, 100, 5)]
    mgr._chest_orb_group_tick("Mage")
    assert ORB1 in {k["id"] for k in settings._groups[BASE]}
    assert settings.track_id == "9,9,9|Npc|npc1"


# --- Chest / Orb list rows ---------------------------------------------------

class _ListSettings:
    hud_accent = "#38bdf8"
    track_kind = ""
    track_id = ""

    def __init__(self, groups=None):
        self._done = set()
        self._tracked_saved = set()
        self._groups = groups or {}

    def is_done(self, pid, profile=None):
        return pid in self._done

    def get_poi_done(self, profile=None):
        return sorted(self._done)

    def get_poi_tracked(self, profile=None):
        return sorted(self._tracked_saved)

    def is_tracked(self, pid, profile=None):
        return pid in self._tracked_saved

    def set_poi_tracked(self, pid, want, profile=None):
        if want:
            self._tracked_saved.add(pid)
        else:
            self._tracked_saved.discard(pid)
        return want

    def get_chest_orb_groups(self, profile=None):
        return self._groups

    def set_chest_orb_groups(self, groups, profile=None):
        self._groups = groups or {}
        return True


class _ListModel:
    def player_profile(self):
        return None

    def player_xyz(self):
        return (0.0, 0.0, 0.0)


class _ListPage:
    def __init__(self, settings):
        self.s = settings
        self.model = _ListModel()
        self.overlay_mgr = SimpleNamespace(tracker=None)
        self._codex_chest_orb_kind = lambda: "chests"
        self._codex_tracked_only = False
        self._dungeon_zone = "All"

    def _is_chest_orb_tracked(self, item):
        return item["id"] in self.s._tracked_saved

    def _track_chest_orb(self, item):
        pass

    def _toggle_chest_orb_saved_tracked(self, item):
        return False

    def _mark_chest_orb_done(self, item):
        self.s._done.add(item["id"])

    def _refresh_codex_grid(self):
        pass


def _chest_row(page):
    from farever_companion.ui.pages.codex.chest_orb_list import remaining_items
    return next(it for it in remaining_items(page, {"chest"})
                if it["id"] == BASE)


def _group_row(page):
    from farever_companion.ui.pages.codex.chest_orb_list import remaining_items
    return next(it for it in remaining_items(page, {"chest"})
                if it["id"] == "group:" + BASE)


def test_remaining_items_carries_grouped_children():
    from farever_companion.geo import chests as geo_chests
    if not any(c.chest_id == BASE for c in geo_chests.load_chests()):
        pytest.skip("fixture chest not in the static index")
    page = _ListPage(_ListSettings(
        {BASE: [{"id": ORB1, "x": 1.0, "y": 1.0, "z": 0.0}]}))
    # The chest row stays plain; its orbs live on their own group row.
    assert _chest_row(page)["expandable"] is False
    group = _group_row(page)
    assert [c["id"] for c in group["children"]] == [ORB1]
    # A collected child never shows; with none left the group row goes.
    page.s._done.add(ORB1)
    assert _chest_row(page)["expandable"] is False
    assert not [it for it in _all_rows(page) if it["id"].startswith("group:")]


def _all_rows(page):
    from farever_companion.ui.pages.codex.chest_orb_list import remaining_items
    return remaining_items(page, {"chest"})


def test_view_expands_chest_and_toggle_collapses():
    from farever_companion.geo import chests as geo_chests
    from farever_companion.ui.pages.codex.chest_orb_list import ChestOrbListView
    if not any(c.chest_id == BASE for c in geo_chests.load_chests()):
        pytest.skip("fixture chest not in the static index")
    page = _ListPage(_ListSettings(
        {BASE: [{"id": ORB1, "x": 1.0, "y": 1.0, "z": 0.0},
                {"id": ORB2, "x": 2.0, "y": 2.0, "z": 0.0}]}))
    view = ChestOrbListView(page)
    kids = {c.item["id"] for c in view._child_cells}
    assert kids == {ORB1, ORB2}                # auto-expanded on attach
    gid = "group:" + BASE
    cell = view._expandable_cells[gid]
    assert cell._expand_lbl.text() == "▾"
    view.toggle_chest(gid)                     # tap collapses
    assert gid in page._codex_collapsed_chests
    view2 = ChestOrbListView(page)
    assert view2._child_cells == []
    assert view2._expandable_cells[gid]._expand_lbl.text() == "▸"


# --- chest row click: the chest itself until a real open --------------------

class _ClickTracker:
    """Toggle tracker: first click tracks, second click untracks."""

    def __init__(self):
        self._target = None

    def is_tracked(self, kind, key):
        return self._target == (kind, key)

    def toggle(self, kind, key):
        self._target = None if self.is_tracked(kind, key) else (kind, key)


class _ClickPage:
    """The real CodexMapUiMixin click handler on fake settings/tracker."""

    def __init__(self, settings, tracker):
        from farever_companion.ui.pages.codex.map_ui import CodexMapUiMixin
        self._mixin = CodexMapUiMixin
        self.s = settings
        self.model = _ListModel()
        self.overlay_mgr = SimpleNamespace(tracker=tracker)

    def _track_chest_orb(self, item):
        return self._mixin._track_chest_orb(self, item)

    def _chest_track_key(self, item):
        return self._mixin._chest_track_key(self, item)

    def _saved_set_tracked(self, pid, want, profile):
        return self._mixin._saved_set_tracked(self, pid, want, profile)

    def _codex_profile(self):
        return self._mixin._codex_profile(self)

    def _codex_map_canvas(self):
        return None

    def _codex_info_label(self):
        return None


def test_chest_row_click_no_open_tracks_chest_only_no_child(tmp_path, monkeypatch):
    # No open, no groups: clicking the chest row (real Chest Orb 12 ids)
    # sets the CHEST itself as the target and creates no child, no "1".
    from farever_companion.data import names
    from farever_companion.ui.tracker import is_goldorb_track_key
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _ListSettings()          # nothing opened, no groups
    tracker = _ClickTracker()
    page = _ClickPage(settings, tracker)
    item = {"kind": "chest", "id": REAL_BASE,
            "label": names.chest_label(REAL_BASE, "WorldActivity"),
            "x": 100.0, "y": 103.0, "z": 5.0, "children": [],
            "expandable": False}
    assert item["label"] == "Under the Makeshift Camp"   # no trailing " 1"
    page._track_chest_orb(item)
    assert tracker._target is not None
    kind, key = tracker._target
    assert kind == "chest"                       # filed as a chest, not a child
    assert key.endswith("|" + REAL_BASE)         # the chest itself
    assert REAL_ORB1 not in key and "_Orb_" not in key
    assert not is_goldorb_track_key(key)         # HUD/minimap must not call it goldorb
    assert settings._groups == {}                # click created no child/group
    text = pathlib.Path(log_path).read_text(encoding="utf-8", errors="replace")
    assert f"row={REAL_BASE}" in text and "what=chest" in text, text
    # The goldorb classifier reads the id shape only.
    assert not is_goldorb_track_key(f"1,2,3|Chest Orb 12|{REAL_BASE}")
    assert not is_goldorb_track_key(f"1,2,3|Chest Orb 12|{REAL_CHEST}")
    assert is_goldorb_track_key(f"1,2,3|x|{REAL_ORB1}")


# --- tick fault guard + end-chest key + rewritten clock ----------------------


def test_tick_exception_is_caught_logged_and_next_tick_runs(tmp_path, monkeypatch):
    # A fault inside the tick (here: the live read raises) must not reach
    # the 1 Hz orb tick: it is caught, logged, and the NEXT tick works.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [_el(START, 100, 103, 5)])

    class _BoomModel(_FakeModel):
        def __init__(self, elements):
            super().__init__(elements)
            self._fail = True

        def live_chest_orbs(self):
            if self._fail:
                raise RuntimeError("scene read blew up")
            return list(self._elements)

    mgr.model = _BoomModel([_el(START, 100, 103, 5)])
    mgr._chest_orb_group_tick("Mage")          # must not raise
    text = pathlib.Path(log_path).read_text(encoding="utf-8", errors="replace")
    assert "TICK ERROR" in text and "scene read blew up" in text, text
    # No torn fatal header in a dev-log line any more.
    assert "fatal exception" not in text, text
    # The next tick runs and groups as usual.
    mgr.model._fail = False
    mgr._chest_orb_group_tick("Mage")            # seed
    mgr.model._elements = [_el(ORB1, 103, 100, 5)]
    mgr._chest_orb_group_tick("Mage")            # open + attach
    assert REAL_BASE not in settings._groups
    assert ORB1 in {k["id"] for k in settings._groups[BASE]}


def test_tick_end_chest_open_saved_under_base_and_listed(tmp_path, monkeypatch):
    # Open seen on the end chest (..._ChestOrb_12_Chest_1): the group is
    # saved under the activity BASE at save time, and remaining_items
    # (which looks up the static row id, REAL_BASE) lists the child.
    from farever_companion.ui.pages.codex.chest_orb_list import remaining_items
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    # A settings store that never normalises on write, so only the tick's
    # own save-time base key can put the group under REAL_BASE.
    settings.set_chest_orb_groups = (lambda groups, profile=None:
                                     settings._groups.update(groups) or True)
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [])
    mgr.model._chests = [_el(REAL_CHEST, 100, 103, 5, "Closed")]
    mgr._chest_orb_group_tick("Mage")
    mgr.model._chests = [_el(REAL_CHEST, 100, 103, 5, "Locked")]
    mgr.model._elements = [_el(REAL_ORB1, 194, 103, 5)]
    mgr._chest_orb_group_tick("Mage")
    assert REAL_CHEST not in settings._groups
    assert [k["id"] for k in settings._groups[REAL_BASE]] == [REAL_ORB1]
    page = _ListPage(_ListSettings(settings._groups))
    row = next(it for it in remaining_items(page, {"chest"})
               if it["id"] == REAL_BASE)
    assert row["expandable"] is False and row["children"] == []
    group = next(it for it in remaining_items(page, {"chest"})
                 if it["id"] == "group:" + REAL_BASE)
    assert [c["id"] for c in group["children"]] == [REAL_ORB1]
    # Event-only logging: no per-tick TICK line any more. The open, the
    # accept and the group save each wrote one line; quiet ticks add none.
    text = pathlib.Path(log_path).read_text(encoding="utf-8", errors="replace")
    assert "TICK watch=" not in text, text
    assert f"OPEN detected chest={REAL_CHEST}" in text, text
    assert f"GROUP {REAL_BASE}=" in text, text
    assert "fatal exception" not in text, text
    n_lines = len(text.splitlines())
    mgr.model._chests = [_el(REAL_CHEST, 100, 103, 5, "Locked")]
    mgr.model._elements = []
    mgr._orb_group_watches = []
    mgr._chest_orb_group_tick("Mage")            # no watch: no new line
    text2 = pathlib.Path(log_path).read_text(encoding="utf-8", errors="replace")
    # Dropping the watch removes the marker set: one MARKERS line, no more.
    assert len(text2.splitlines()) == n_lines + 1, text2
    assert "MARKERS n=0" in text2, text2
    mgr._chest_orb_group_tick("Mage")            # still nothing new
    text3 = pathlib.Path(log_path).read_text(encoding="utf-8", errors="replace")
    assert len(text3.splitlines()) == n_lines + 1, text3


def test_child_row_click_still_tracks_the_child():
    # Only a gold_orb child row (attached after a real open) may track a child.
    from farever_companion.data import names
    settings = _ListSettings()
    tracker = _ClickTracker()
    page = _ClickPage(settings, tracker)
    item = {"kind": "gold_orb", "id": REAL_ORB1,
            "label": names.goldorb_label(REAL_ORB1),
            "x": 194.0, "y": 103.0, "z": 5.0}
    page._track_chest_orb(item)
    kind, key = tracker._target
    assert kind == "chest_orb" and key.endswith("|" + REAL_ORB1)


# --- watch leak + grouped child survives the gone check -------------------


def test_two_ticks_same_locked_chest_one_watch_one_open_line(
        tmp_path, monkeypatch):
    # Fault 1 (2026-12-11 run.log): a Locked end chest re-armed a watch
    # every tick - 159 copies, one OPEN line per tick. Two ticks with the
    # same open chest must keep ONE watch entry and ONE OPEN line.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [])
    mgr.model._chests = [_el(REAL_CHEST, 100, 103, 5, "Locked")]
    mgr.model._elements = [_el(REAL_ORB1, 103, 100, 5)]
    mgr._chest_orb_group_tick("Mage")        # first tick: watch opens
    assert [w["id"] for w in mgr._orb_group_watches] == [REAL_CHEST]
    mgr._chest_orb_group_tick("Mage")        # second tick, same chest
    assert [w["id"] for w in mgr._orb_group_watches] == [REAL_CHEST]
    text = pathlib.Path(log_path).read_text(
        encoding="utf-8", errors="replace")
    assert text.count(f"OPEN detected chest={REAL_CHEST}") == 1, text
    assert sum(1 for ln in text.splitlines()
               if "OPEN detected" in ln
               and "how=locked-at-start" in ln) == 1, text
    # No per-tick line, and the watch itself holds one copy of the chest.
    assert "TICK watch=" not in text, text
    assert [w["id"] for w in mgr._orb_group_watches].count(REAL_CHEST) == 1


def test_grouped_child_not_cleared_by_needle_gone_check():
    # Fault 2: the needle tick's "target is gone" check cleared a
    # hand-tracked burst child that still sits in its saved group. With
    # the child in the group, _target() must keep resolving it (the
    # player even stands ON its spot - the arrival clear must not fire);
    # once the group no longer holds it, the gone check wins again.
    from farever_companion.ui.tracker import TrackController
    from farever_companion.ui.overlays.entity_gather import (
        _target_in_saved_group)

    class _Settings:
        show_compass = True
        opacity = 1.0
        track_kind = ""
        track_id = ""
        groups = {REAL_BASE: [{"id": REAL_ORB1, "x": 0.0, "y": 0.0,
                               "z": 0.0}]}

        def save(self):
            pass

        def get_entity_hidden_units(self, profile=None):
            return []

        def get_companion_hidden_units(self, profile=None):
            return []

        def get_chest_orb_groups(self, profile=None):
            return self.groups

    class _Model:
        player_addr = 0x1234

        def player_xyz(self):
            return (0.0, 0.0, 0.0)          # standing on the child spot

        def view_matrix(self):
            return None

        def camera_yaw(self):
            return 0.0

        def camera_pitch(self):
            return 0.0

        def player_heading(self):
            return 0.0

        def player_profile(self):
            return "Mage"

        def units(self):
            return []

        def is_in_dungeon_or_rift(self):
            return self.inside

    key = "0.0,0.0,0.0|Gold Orb 1|%s" % REAL_ORB1
    s = _Settings()
    assert _target_in_saved_group(s, "Mage", key) is True
    model = _Model()
    model.inside = False
    tr = TrackController(s)
    tr.set_model(model)
    try:
        tr.track("chest_orb", key)
        assert tr._target() is not None      # held in its group: valid
        model.inside = True                  # zoned in: gone for a waypoint
        assert tr._target() is not None      # still held: child survives
        s.groups = {}                        # group no longer holds it
        assert _target_in_saved_group(s, "Mage", key) is False
        assert tr._target() is None          # truly gone: gone check wins
    finally:
        tr.shutdown()


def test_expand_only_tap_writes_chest_track_line(tmp_path, monkeypatch):
    # Fault 3: the expand-only chest-row tap wrote nothing. It must now
    # write one [chest-track] line naming the row, what=chest, the
    # target it left alone, and live= - and change no target.
    from farever_companion.ui.pages.codex.chest_orb_list import (
        ChestOrbListView)
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _ListSettings(
        {BASE: [{"id": ORB1, "x": 1.0, "y": 1.0, "z": 0.0}]})
    page = _ListPage(settings)
    tracker = _ClickTracker()
    tracker.changed = SimpleNamespace(connect=lambda fn: None)
    tracker._target = ("chest_orb", "1,1,0|Gold|%s" % ORB1)
    page.overlay_mgr = SimpleNamespace(tracker=tracker)
    settings.track_id = tracker._target[1]
    view = ChestOrbListView(page)
    view.toggle_chest(BASE)                  # the expand-only tap
    text = pathlib.Path(log_path).read_text(
        encoding="utf-8", errors="replace")
    assert "[chest-track]" in text, text
    assert f"row={BASE}" in text and "what=chest" in text, text
    assert "action=expand-only" in text, text
    assert tracker._target == ("chest_orb", settings.track_id)


def test_locked_at_start_and_live_open_take_no_target(
        tmp_path, monkeypatch):
    # The point of a chest already open at start is the orbs expanding
    # under its row, not the waypoint: the group is built but NO target
    # is taken, and an existing target is left exactly as it was. A live
    # open (the chest opens while the app runs) takes no target either.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)

    # Case 1: locked at start, no target held -> still none afterwards.
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [
        _el(REAL_ORB1, 103, 100, 5), _el(REAL_ORB2, 110, 100, 5),
        _el(REAL_ORB3, 100, 112, 5)])
    mgr.model._chests = [_el(REAL_CHEST, 100, 103, 5, "Locked")]
    mgr._chest_orb_group_tick("Mage")
    kids = settings._groups[REAL_BASE]
    assert [k["id"] for k in kids] == [REAL_ORB1, REAL_ORB2, REAL_ORB3]
    assert tracker.tracked == []            # nothing was tracked
    assert settings.track_id == ""
    text = pathlib.Path(log_path).read_text(
        encoding="utf-8", errors="replace")
    assert "how=locked-at-start" in text, text
    assert "AUTO-TRACK child=" not in text, text

    # Case 2: locked at start while a hand pick is held -> untouched.
    settings.track_kind, settings.track_id = "pos", "9,9,9|Npc|npc1"
    mgr._reset_orb_groups()
    mgr._orb_group_profile = None
    settings._groups = {}
    mgr._chest_orb_group_tick("Mage")
    assert settings.track_id == "9,9,9|Npc|npc1"
    assert [k["id"] for k in settings._groups[REAL_BASE]] == \
        [REAL_ORB1, REAL_ORB2, REAL_ORB3]

    # Case 3: a live open groups the orbs and takes no target either.
    settings2 = _GroupSettings()
    tracker2 = _FakeTracker(settings2)
    mgr2 = _manager(settings2, tracker2, [_el(START, 100, 103, 5)])
    mgr2._chest_orb_group_tick("Mage")        # seed tick
    mgr2.model._elements = [_el(ORB1, 103, 100, 5),
                            _el(ORB2, 110, 100, 5),
                            _el(ORB3, 100, 112, 5)]
    mgr2._chest_orb_group_tick("Mage")        # chest opens live
    assert settings2.track_id == ""           # nothing taken
    assert [k["id"] for k in settings2._groups[BASE]] == [ORB1, ORB2, ORB3]


def test_no_auto_track_line_on_a_live_open(tmp_path, monkeypatch):
    # Auto-tracking was removed: a live open writes no AUTO-TRACK line,
    # only the open, the accepted orbs, the group and the markers.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [_el(START, 100, 103, 5)])
    mgr._chest_orb_group_tick("Mage")
    mgr.model._elements = [_el(ORB1, 103, 100, 5), _el(ORB2, 110, 100, 5)]
    mgr._chest_orb_group_tick("Mage")        # attaches, takes nothing
    text = pathlib.Path(log_path).read_text(
        encoding="utf-8", errors="replace")
    assert "AUTO-TRACK" not in text, text
    assert "ORB accepted" in text and "MARKERS n=2" in text, text
    assert tracker.tracked == []


def test_tracker_clear_writes_reason_line(tmp_path, monkeypatch):
    # Fault 3: one dev line whenever the tracker target is cleared,
    # with the reason and where it came from.
    from farever_companion.ui.tracker import TrackController
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)

    class _Settings:
        show_compass = True
        opacity = 1.0
        track_kind = ""
        track_id = ""

        def save(self):
            pass

        def get_entity_hidden_units(self, profile=None):
            return []

        def get_companion_hidden_units(self, profile=None):
            return []

    tr = TrackController(_Settings())
    try:
        tr.track("chest", "0.0,0.0,0.0|Gold|%s" % REAL_ORB1)
        tr.clear(reason="needle-target-gone")
        text = pathlib.Path(log_path).read_text(
            encoding="utf-8", errors="replace")
        assert "[chest-track]" in text, text
        assert "CLEAR reason=needle-target-gone" in text, text
        assert REAL_ORB1 in text, text
    finally:
        tr.shutdown()


def test_sixty_quiet_ticks_write_no_lines(tmp_path, monkeypatch):
    # Event-only logging: after the open tick, 60 unchanged ticks while
    # the watch is open must add no line at all (the old code wrote one
    # TICK line per tick). The watch keeps one entry per chest.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [])
    mgr.model._chests = [_el(REAL_CHEST, 100, 103, 5, "Closed")]
    mgr.model._elements = [_el(REAL_ORB1, 103, 100, 5),
                           _el(REAL_ORB2, 110, 100, 5),
                           _el(REAL_ORB3, 100, 112, 5)]
    mgr._chest_orb_group_tick("Mage")        # seed: Closed, nothing yet
    assert not pathlib.Path(log_path).exists() or \
        pathlib.Path(log_path).read_text(
            encoding="utf-8", errors="replace").strip() == ""
    mgr.model._chests = [_el(REAL_CHEST, 100, 103, 5, "Locked")]
    mgr._chest_orb_group_tick("Mage")        # the live open: event lines
    path = pathlib.Path(log_path)
    assert path.exists()
    n_after_open = len(path.read_text(
        encoding="utf-8", errors="replace").splitlines())
    assert n_after_open >= 1
    for _ in range(60):
        mgr._chest_orb_group_tick("Mage")    # nothing changes
    text = path.read_text(encoding="utf-8", errors="replace")
    assert len(text.splitlines()) == n_after_open, text
    assert "TICK watch=" not in text, text
    assert text.count(f"OPEN detected chest={REAL_CHEST}") == 1, text
    assert [w["id"] for w in mgr._orb_group_watches] == [REAL_CHEST]


def test_live_open_takes_orbs_that_were_already_live(tmp_path, monkeypatch):
    # The real 2026-12-11 01:07:03 session: the three burst orbs sat in the
    # live read (not collectible) BEFORE the chest opened, so they were not
    # "new" on the opening tick and nothing was offered - the chest row
    # showed no orbs. A live open must take its own activity's live orbs
    # even when they were already in the read last tick.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [
        _el(REAL_ORB1, 1019.7, -1772.9, 396.8, "Disabled"),
        _el(REAL_ORB2, 1130.7, -1758.9, 399.8, "Disabled"),
        _el(REAL_ORB3, 1001.7, -1920.9, 423.2, "Disabled")])
    mgr.model._chests = [_el(REAL_CHEST, 1072.2, -1785.4, 315.0, "Closed")]
    mgr._chest_orb_group_tick("Mage")          # seed: orbs live, chest shut
    assert settings._groups == {}
    # Player opens the chest: Closed -> Locked, the orbs become collectible.
    mgr.model._chests = [_el(REAL_CHEST, 1072.2, -1785.4, 315.0, "Locked")]
    mgr.model._elements = [
        _el(REAL_ORB1, 1019.7, -1772.9, 396.8, "Enabled"),
        _el(REAL_ORB2, 1130.7, -1758.9, 399.8, "Enabled"),
        _el(REAL_ORB3, 1001.7, -1920.9, 423.2, "Enabled")]
    mgr._chest_orb_group_tick("Mage")          # the live open
    kids = [k["id"] for k in settings._groups.get(REAL_BASE, [])]
    assert kids == [REAL_ORB1, REAL_ORB2, REAL_ORB3], settings._groups
    text = pathlib.Path(log_path).read_text(encoding="utf-8", errors="replace")
    assert f"ORB accepted id={REAL_ORB1}" in text, text
    assert f"GROUP {REAL_BASE}=[" in text, text


def test_empty_live_read_never_wipes_a_saved_group(tmp_path, monkeypatch):
    # The 2026-12-11 01:06:59 "GROUP " (empty) line: an empty live read
    # pruned every child and saved the empty dict, so the saved group and
    # its orbs were lost. An empty read is not proof of collection.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    settings._groups = {REAL_BASE: [
        {"id": REAL_ORB1, "x": 1019.7, "y": -1772.9, "z": 396.8},
        {"id": REAL_ORB2, "x": 1130.7, "y": -1758.9, "z": 399.8}]}
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [])       # live read is empty
    mgr.model._chests = []
    mgr._chest_orb_group_tick("Mage")
    mgr._chest_orb_group_tick("Mage")
    assert [k["id"] for k in settings._groups[REAL_BASE]] == [
        REAL_ORB1, REAL_ORB2]
    path = pathlib.Path(log_path)
    text = (path.read_text(encoding="utf-8", errors="replace")
            if path.exists() else "")
    assert "GROUP" not in text, text      # nothing saved, nothing logged


def test_busy_profile_read_does_not_abort_the_tick(tmp_path, monkeypatch):
    # A busy profile database must never crash the app or the tick, and
    # must never be overwritten with a guess.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    calls = {"n": 0}

    def _busy(profile=None):
        calls["n"] += 1
        raise RuntimeError("database is locked")

    settings.get_chest_orb_groups = _busy
    writes = []
    settings.set_chest_orb_groups = (lambda groups, profile=None:
                                     writes.append(groups) or True)
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [_el(REAL_ORB1, 103, 100, 5)])
    mgr.model._chests = [_el(REAL_CHEST, 100, 103, 5, "Locked")]
    mgr._chest_orb_group_tick("Mage")          # must not raise
    assert calls["n"] >= 1
    assert writes == []                         # never wrote a guess
    text = pathlib.Path(log_path).read_text(encoding="utf-8", errors="replace")
    assert "TICK ERROR" not in text, text


def test_three_orbs_from_one_chest_make_three_markers(tmp_path, monkeypatch):
    # The waypoint shows the burst orbs as THREE markers, one per orb at
    # its own position (the Entity HUD draws one row per entry), never one.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [
        _el(REAL_ORB1, 1019.7, -1772.9, 396.8),
        _el(REAL_ORB2, 1130.7, -1758.9, 399.8),
        _el(REAL_ORB3, 1001.7, -1920.9, 423.2)])
    mgr.model._chests = [_el(REAL_CHEST, 1072.2, -1785.4, 315.0, "Locked")]
    mgr._chest_orb_group_tick("Mage")          # open at start: no auto-track
    marks = tracker.group_children
    assert len(marks) == 3, marks
    assert {m["id"] for m in marks} == {REAL_ORB1, REAL_ORB2, REAL_ORB3}
    spots = {(round(m["x"], 1), round(m["y"], 1), round(m["z"], 1))
             for m in marks}
    assert spots == {(1019.7, -1772.9, 396.8), (1130.7, -1758.9, 399.8),
                     (1001.7, -1920.9, 423.2)}, spots
    assert tracker.tracked == []               # no auto-track at start
    text = pathlib.Path(log_path).read_text(encoding="utf-8", errors="replace")
    assert "MARKERS n=3" in text, text
    assert text.count("marker=yes") == 3, text
    # One orb collected: its marker goes, the other two stay.
    mgr.model._elements = [
        _el(REAL_ORB1, 1019.7, -1772.9, 396.8, "Disabled"),
        _el(REAL_ORB2, 1130.7, -1758.9, 399.8),
        _el(REAL_ORB3, 1001.7, -1920.9, 423.2)]
    mgr._chest_orb_group_tick("Mage")
    assert {m["id"] for m in tracker.group_children} == {REAL_ORB2, REAL_ORB3}
    # All three collected: the group goes and every marker with it.
    mgr.model._elements = [
        _el(REAL_ORB1, 1019.7, -1772.9, 396.8, "Disabled"),
        _el(REAL_ORB2, 1130.7, -1758.9, 399.8, "Disabled"),
        _el(REAL_ORB3, 1001.7, -1920.9, 423.2, "Disabled")]
    mgr._chest_orb_group_tick("Mage")
    assert tracker.group_children == []


def test_tracking_one_orb_keeps_the_other_two_markers():
    # Tapping one orb row tracks that orb; the group's other two markers
    # must stay published (they come from the group, not from the target).
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [
        _el(REAL_ORB1, 1019.7, -1772.9, 396.8),
        _el(REAL_ORB2, 1130.7, -1758.9, 399.8),
        _el(REAL_ORB3, 1001.7, -1920.9, 423.2)])
    mgr.model._chests = [_el(REAL_CHEST, 1072.2, -1785.4, 315.0, "Locked")]
    mgr._chest_orb_group_tick("Mage")
    tracker.track("chest_orb", "1019.7,-1772.9,396.8|Gold Orb 1|" + REAL_ORB1)
    mgr._chest_orb_group_tick("Mage")          # the tick republishes
    assert len(tracker.group_children) == 3


def test_gold_orb_group_absent_when_empty_one_row_per_orb_when_not():
    # The gold orbs are their OWN entity-list group (GOLD ORBS), not rows
    # under a chest or inside WAYPOINT. No orbs -> no group at all (no
    # header, no blank row). Three orbs -> three rows, each with its own
    # id and its own distance.
    from farever_companion.ui.overlays.entity_gather import gold_orb_rows
    from farever_companion.ui.overlays.entity_render import gold_orb_specs

    xyz = (1000.0, -1700.0, 300.0)
    assert gold_orb_rows([], xyz) == []          # absent when empty
    assert gold_orb_specs([], None, "#fff", *xyz, 0.0) == []

    children = [
        {"id": REAL_ORB1, "label": "Gold Orb 1", "x": 1019.7, "y": -1772.9,
         "z": 396.8},
        {"id": REAL_ORB2, "label": "Gold Orb 2", "x": 1130.7, "y": -1758.9,
         "z": 399.8},
        {"id": REAL_ORB3, "label": "Gold Orb 3", "x": 1001.7, "y": -1920.9,
         "z": 423.2},
    ]
    rows = gold_orb_rows(children, xyz)
    assert [r["id"] for r in rows] == [REAL_ORB1, REAL_ORB2, REAL_ORB3]
    dists = [round(r["dist"], 1) for r in rows]
    assert dists == sorted(dists) or len(set(dists)) == 3
    assert len(set(dists)) == 3                  # own distance each

    # The group's row list: one row per orb, named, with a distance.
    specs = gold_orb_specs(rows, None, "#fff", *xyz, 0.0)
    assert len(specs) == 3
    assert [sp.name for sp in specs] == ["Gold Orb 1", "Gold Orb 2",
                                         "Gold Orb 3"]
    assert all(sp.value for sp in specs)         # each shows its distance
    assert {sp.key for sp in specs} == {("static", REAL_ORB1),
                                       ("static", REAL_ORB2),
                                       ("static", REAL_ORB3)}

    # A malformed entry never crashes the build and never makes a blank row.
    assert gold_orb_rows([{"id": ""}, {"x": 1}, "junk"], xyz) == []


def test_tick_feeds_the_gold_orb_group_with_three_rows(tmp_path, monkeypatch):
    # End of the chain: the tick publishes the orbs, the gather turns them
    # into the group's rows. Empty group state -> no rows at all.
    from farever_companion.ui.overlays.entity_gather import gold_orb_rows
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [])
    mgr.model._chests = [_el(REAL_CHEST, 1072.2, -1785.4, 315.0, "Locked")]
    mgr._chest_orb_group_tick("Mage")            # nothing live yet
    assert gold_orb_rows(tracker.group_children,
                         mgr.model.player_xyz()) == []
    mgr.model._elements = [
        _el(REAL_ORB1, 1019.7, -1772.9, 396.8),
        _el(REAL_ORB2, 1130.7, -1758.9, 399.8),
        _el(REAL_ORB3, 1001.7, -1920.9, 423.2)]
    mgr._chest_orb_group_tick("Mage")            # the open
    rows = gold_orb_rows(tracker.group_children, mgr.model.player_xyz())
    assert len(rows) == 3
    assert {r["id"] for r in rows} == {REAL_ORB1, REAL_ORB2, REAL_ORB3}


def test_live_end_chest_and_base_make_one_row_named_for_the_base():
    # The live scene reads a ChestOrb activity TWICE: its base element
    # (..._ChestOrb_13, "Chest Orb 13") and its end chest
    # (..._ChestOrb_13_Chest_1, "Chest Orb 13 1"). The list must hold ONE
    # row for the activity, named for the base - never both.
    from farever_companion.core.chest_resolver import ChestRow
    from farever_companion.ui.overlays.entity_gather import (
        one_row_per_activity)
    from farever_companion.data import names

    base = "W1_Siagarta_ChestOrb_13"
    end = base + "_Chest_1"
    rows = [
        ChestRow(end, 12.0, "WorldActivity", 30, "Locked", True, 1.0, 2.0, 3.0),
        ChestRow(base, 14.0, "WorldActivity", 30, "Locked", True, 1.0, 2.0, 3.0),
        ChestRow("W1_Siagarta_ChestOrb_14", 40.0, "BagonActivity", 30,
                 "Closed", True, 9.0, 9.0, 3.0),
    ]
    out = one_row_per_activity(rows)
    ids = [c.chest_id for c in out]
    assert ids == [base, "W1_Siagarta_ChestOrb_14"], ids
    assert names.chest_label(out[0].chest_id, out[0].loot_table) == \
        "The Monastery's Spoils"             # no " 1" suffix
    # The input rows are not mutated.
    assert rows[0].chest_id == end
    # A bad row is skipped, never raised.
    assert one_row_per_activity([None, {"x": 1}]) == []


def test_pre_run_orb_state_keeps_the_saved_group(tmp_path, monkeypatch):
    # The 2026-12-11 01:36:39 "GROUP " (empty) line: the burst orbs were
    # live but in their not-collectible pre-run state while the chest was
    # still shut, and the prune read that state as "collected" and saved
    # an empty group. A done state counts only while the chest is OPEN.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    settings._groups = {REAL_BASE: [
        {"id": REAL_ORB1, "x": 1019.7, "y": -1772.9, "z": 396.8},
        {"id": REAL_ORB2, "x": 1130.7, "y": -1758.9, "z": 399.8},
        {"id": REAL_ORB3, "x": 1001.7, "y": -1920.9, "z": 423.2}]}
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [
        _el(REAL_ORB1, 1019.7, -1772.9, 396.8, "Disabled"),
        _el(REAL_ORB2, 1130.7, -1758.9, 399.8, "Disabled"),
        _el(REAL_ORB3, 1001.7, -1920.9, 423.2, "Disabled")])
    mgr.model._chests = [_el(REAL_CHEST, 1072.2, -1785.4, 315.0, "Closed")]
    mgr._chest_orb_group_tick("Mage")            # chest shut: no open yet
    assert [k["id"] for k in settings._groups[REAL_BASE]] == [
        REAL_ORB1, REAL_ORB2, REAL_ORB3]
    path = pathlib.Path(log_path)
    text = (path.read_text(encoding="utf-8", errors="replace")
            if path.exists() else "")
    assert "GROUP \n" not in text and not text.rstrip().endswith("GROUP"), text
    # With the chest open the orbs turn collectible and stay grouped.
    mgr.model._chests = [_el(REAL_CHEST, 1072.2, -1785.4, 315.0, "Locked")]
    mgr.model._elements = [
        _el(REAL_ORB1, 1019.7, -1772.9, 396.8, "Enabled"),
        _el(REAL_ORB2, 1130.7, -1758.9, 399.8, "Enabled"),
        _el(REAL_ORB3, 1001.7, -1920.9, 423.2, "Enabled")]
    mgr._chest_orb_group_tick("Mage")
    assert [k["id"] for k in settings._groups[REAL_BASE]] == [
        REAL_ORB1, REAL_ORB2, REAL_ORB3]
    # Now a done state IS a collection: that orb leaves the group.
    mgr.model._elements = [
        _el(REAL_ORB1, 1019.7, -1772.9, 396.8, "Disabled"),
        _el(REAL_ORB2, 1130.7, -1758.9, 399.8, "Enabled"),
        _el(REAL_ORB3, 1001.7, -1920.9, 423.2, "Enabled")]
    mgr._chest_orb_group_tick("Mage")
    assert [k["id"] for k in settings._groups[REAL_BASE]] == [
        REAL_ORB2, REAL_ORB3]


def _hud_host(settings, model):
    """A minimal Entity HUD host: the gather mixin only, empty lists."""
    from farever_companion.ui.overlays.entity_gather import EntityGatherMixin

    class _Host(EntityGatherMixin):
        def _targets(self):
            return []

        def _track(self, *a, **k):
            return None

    h = _Host()
    h.s = settings
    h.model = model
    h._sel = None
    h._tracker = None
    for name in ("_static_pois", "_chests", "_loots", "_foods", "_enemies",
                 "_comps", "_group_members", "_orbs", "_gatherables",
                 "_spark_mobs", "_groups"):
        setattr(h, name, [])
    return h


class _ChestModel:
    """Just the parts of the model the chest build reads."""

    def __init__(self, rows, chests=None):
        self._rows = list(rows)
        self.chests = list(chests or [])

    def nearest_chests_merged(self, *a, **k):
        return list(self._rows)

    def loot_drops(self, *a, **k):
        return []

    def food_stations(self, *a, **k):
        return []

    def units(self):
        return []


def _hud_settings():
    from farever_companion.config import Settings
    st = Settings()
    st.show_chests = True
    st.entity_hide_collected = True
    st.chest_count = 12
    st.track_kind, st.track_id = "", ""
    st.is_done = lambda *a, **k: False      # no profile database in a test
    return st


def test_clean_start_builds_the_chest_group_with_no_open_chest():
    # The 2026-12-11 regression: the one-row-per-activity pass asked the
    # end-chest parser for the base of a PLAIN chest, which gives the zone
    # ("W1_Siagarta_Chest_1" -> "w1_siagarta"), so every chest in the zone
    # folded into one row named "W 1 Siagarta" and the group had no chests.
    from farever_companion.core.chest_resolver import ChestRow
    rows = [
        ChestRow("W1_Siagarta_Chest_1", 10.0, "T1", 5, None, False, 1, 2, 3),
        ChestRow("W1_Siagarta_Chest_2", 20.0, "T1", 5, None, False, 4, 5, 6),
        ChestRow("W1_Siagarta_Chest_3", 30.0, "T1", 5, None, False, 7, 8, 9),
    ]
    host = _hud_host(_hud_settings(), _ChestModel(rows))   # no live chest open
    host._force_selection_targets((0.0, 0.0, 0.0), "prof", [], 400.0)
    assert [c.chest_id for c in host._chests] == [
        "W1_Siagarta_Chest_1", "W1_Siagarta_Chest_2", "W1_Siagarta_Chest_3"]
    assert [c.dist for c in host._chests] == [10.0, 20.0, 30.0]


def test_end_chest_folds_into_its_base_and_plain_chests_stay():
    from farever_companion.core.chest_resolver import ChestRow
    rows = [
        ChestRow("W1_Siagarta_Chest_1", 10.0, "T1", 5, None, False, 1, 2, 3),
        ChestRow("W1_Siagarta_ChestOrb_13", 20.0, "T2", 5, None, False, 4, 5, 6),
        ChestRow("W1_Siagarta_ChestOrb_13_Chest_1", 25.0, "T2", 5, None,
                 True, 4, 5, 6),
        ChestRow("W1_Siagarta_Chest_2", 30.0, "T1", 5, None, False, 7, 8, 9),
    ]
    host = _hud_host(_hud_settings(), _ChestModel(rows))
    host._force_selection_targets((0.0, 0.0, 0.0), "prof", [], 400.0)
    # One row for the activity (named for the base), the plain chests intact.
    assert [c.chest_id for c in host._chests] == [
        "W1_Siagarta_Chest_1", "W1_Siagarta_ChestOrb_13",
        "W1_Siagarta_Chest_2"]


def test_entity_list_build_never_raises_when_a_chest_orb_is_tracked():
    # A hand-tracked burst orb: no waypoint row, no chest row, no raise.
    from farever_companion.core.chest_resolver import ChestRow
    st = _hud_settings()
    st.track_kind = "chest"
    st.track_id = f"1019.7,-1772.9,396.8|ChestOrb 13 Orb 1|{REAL_ORB1}"
    rows = [ChestRow("W1_Siagarta_Chest_1", 10.0, "T1", 5, None, False,
                     1, 2, 3)]
    host = _hud_host(st, _ChestModel(rows))
    host._force_selection_targets((0.0, 0.0, 0.0), "prof", [], 400.0)
    assert [c.chest_id for c in host._chests] == ["W1_Siagarta_Chest_1"]
    assert host._static_pois == []          # nothing in WAYPOINT
    # The same when the chest read itself fails: logged, empty, no raise.
    class _BadModel(_ChestModel):
        def nearest_chests_merged(self, *a, **k):
            raise OSError("profile busy")

    host2 = _hud_host(st, _BadModel([]))
    assert host2._force_selection_targets(
        (0.0, 0.0, 0.0), "prof", [], 400.0) is None
    assert host2._chests == []


# --- review fixes (V0.4.4): one test per item -----------------------------

def test_failed_clean_never_writes_empty_groups(tmp_path, monkeypatch):
    # Item 1: a failed clean must abort the write. The saved groups stay
    # exactly as they were; {} is never written as a fallback.
    monkeypatch.setenv("FAREVER_MODDATA_DIR", str(tmp_path))
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    from farever_companion.config import Settings
    import farever_companion.core.chest_orb_groups as _g

    st = Settings()
    good = {BASE: [{"id": ORB1, "x": 1.0, "y": 2.0, "z": 3.0}]}
    assert st.set_chest_orb_groups(good, "Mage") is True
    assert st.get_chest_orb_groups("Mage") == {BASE: good[BASE]}

    real_clean = _g.clean_groups

    def _boom(_raw):
        raise RuntimeError("clean blew up")

    _g.clean_groups = _boom
    try:
        assert st.set_chest_orb_groups({BASE: [
            {"id": ORB2, "x": 9.0, "y": 9.0, "z": 9.0}]}, "Mage") is False
    finally:
        _g.clean_groups = real_clean
    # Saved groups unchanged: the failed clean wrote nothing.
    assert st.get_chest_orb_groups("Mage") == {BASE: good[BASE]}
    lines = pathlib.Path(log_path).read_text(encoding="utf-8", errors="replace")
    assert "GROUP write skipped reason=clean-failed" in lines


def test_collected_tracked_orb_takes_no_new_target():
    # Item 2: no automatic target, ever. The chain walk is gone: a
    # collected tracked orb never hands the needle to the next orb.
    import farever_companion.ui.orb_groups_tick as tick_mod
    import farever_companion.ui.overlay_manager as om_mod
    assert not hasattr(tick_mod, "next_goldorb")
    assert not hasattr(om_mod, "next_goldorb")
    assert not hasattr(om_mod.OverlayManager, "_goldorb_tick")


def test_activity_watch_is_bounded_and_near_open_window_closes():
    # Item 3: ACTIVITY_WATCH_S is finite (300 s, one chest run) and the
    # near-open fallback stops once the 5 s open window has passed.
    assert g.ACTIVITY_WATCH_S == 300.0
    watch = {"id": START, "x": 0.0, "y": 0.0, "z": 0.0,
             "opened_at": 1000.0, "until": 1000.0 + g.ACTIVITY_WATCH_S}
    foreign = {"id": BASE.replace("ChestOrb_1", "ChestOrb_9") + "_Orb_1",
               "x": 5.0, "y": 0.0, "z": 0.0}
    # Inside the window the fallback still takes a near foreign orb.
    assert g.match_new_orbs([foreign], [watch], now=1002.0) == [(BASE, foreign)]
    assert g.match_why(foreign, [watch], now=1002.0) == "near-open"
    # After the window it never does, however close it lands.
    assert g.match_new_orbs([foreign], [watch], now=1006.0) == []
    assert g.match_why(foreign, [watch], now=1006.0) == ""
    assert "window" in g.offer_rejection(foreign, [watch], now=1006.0)
    # The activity-name rule ignores the window: a named orb still joins.
    own = {"id": ORB1, "x": 500.0, "y": 0.0, "z": -40.0}
    assert g.match_new_orbs([own], [watch], now=1200.0) == [(BASE, own)]


def test_watch_list_stays_bounded():
    # Item 3 (tick half): the watch list cannot grow one-per-chest all
    # session; expired watches drop out on the next tick.
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [_el(START, 100, 103, 5)])
    mgr._chest_orb_group_tick("Mage")
    mgr.model._elements = [_el(ORB1, 103, 100, 5)]
    mgr._chest_orb_group_tick("Mage")
    assert len(mgr._orb_group_watches) == 1
    # Expire the watch: it leaves the list on the following tick.
    for w in mgr._orb_group_watches:
        w["until"] = 0.0
    mgr._chest_orb_group_tick("Mage")
    assert mgr._orb_group_watches == []


def test_gone_child_pruned_when_chest_open_even_far_from_player():
    # Item 4 (core half): a gone child whose chest is open is collected
    # with no player distance at all; unknown chest keeps the 15 m rule.
    far_child = {"id": ORB1, "x": 900.0, "y": 900.0, "z": 0.0,
                 "_px": 0.0, "_py": 0.0}
    assert g.child_done(far_child, {}, chest_open=True) is True
    assert g.child_done(far_child, {}, chest_open=False) is False
    assert g.child_done(far_child, {}) is False


def test_tick_prunes_gone_child_with_empty_live_list_when_open():
    # Item 4 (tick half): empty live read + open chest -> the gone child
    # leaves its saved group. The player stands far away (outside 15 m).
    settings = _GroupSettings()
    settings._groups = {BASE: [{"id": ORB1, "x": 103.0, "y": 100.0, "z": 5.0},
                               {"id": ORB2, "x": 110.0, "y": 100.0, "z": 5.0}]}
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [_el(START, 100, 103, 5)])
    mgr._chest_orb_group_tick("Mage")          # seed; chest closed
    # Open the chest: start orb gone, player far away at (900, 900) is
    # covered by the state read below; here the open is a vanish near
    # the player, then the player walks off and every orb leaves range.
    mgr.model._elements = [_el(ORB1, 103, 100, 5), _el(ORB2, 110, 100, 5)]
    mgr._chest_orb_group_tick("Mage")          # vanish-open near player
    assert ORB2 in {k["id"] for k in settings._groups[BASE]}
    mgr.model._xyz = (900.0, 900.0, 5.0)        # player left read range
    mgr.model._elements = []                    # empty live read
    mgr._chest_orb_group_tick("Mage")           # open chest: gone = taken
    assert settings._groups.get(BASE, []) == []


def test_failed_live_read_never_prunes_but_real_empty_read_does(tmp_path, monkeypatch):
    # Item 4 follow-up: live_chest_orbs() returns None on a failed
    # scene read (ProcError) and [] on a scene that truly holds no
    # chest orbs. None must prune nothing and write nothing; [] under
    # an open chest still prunes the gone child.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [_el(START, 100, 103, 5)])
    mgr._chest_orb_group_tick("Mage")              # seed
    mgr.model._elements = [_el(ORB1, 103, 100, 5), _el(ORB2, 110, 100, 5)]
    mgr._chest_orb_group_tick("Mage")              # vanish-open + attach
    assert ORB1 in {k["id"] for k in settings._groups[BASE]}

    class _FailReadModel(_FakeModel):
        def live_chest_orbs(self):
            return None                            # failed read, not empty

    # The last real read, before the failed one: orb ids as the tick
    # stored them. The failed read must leave prev exactly as this.
    _prev_before = [getattr(e, "elem_id", None)
                    for e in mgr._orb_group_prev]
    assert _prev_before == [ORB1, ORB2]
    mgr.model = _FailReadModel([])
    mgr._chest_orb_group_tick("Mage")              # must prune nothing
    assert [k["id"] for k in settings._groups[BASE]] == [ORB1, ORB2]
    # prev was not overwritten by the failed read: it is still exactly
    # the last real read, so the next good tick compares against it.
    assert [getattr(e, "elem_id", None)
            for e in mgr._orb_group_prev] == _prev_before
    lines = pathlib.Path(log_path).read_text(encoding="utf-8", errors="replace")
    assert "GROUP read failed reason=scene-read-failed" in lines

    # A real empty read under the still-open chest prunes as before.
    mgr.model = _FakeModel([])
    mgr._chest_orb_group_tick("Mage")
    assert settings._groups.get(BASE, []) == []


def test_failed_read_never_prunes(tmp_path, monkeypatch):
    # Item 4 (guard half): when the saved groups cannot be read, the
    # tick prunes nothing and writes nothing.
    settings = _GroupSettings()
    settings._groups = {BASE: [{"id": ORB1, "x": 103.0, "y": 100.0, "z": 5.0}]}

    def _busy(profile=None):
        raise OSError("profile busy")

    settings.get_chest_orb_groups = _busy
    tracker = _FakeTracker(settings)
    mgr = _manager(settings, tracker, [_el(START, 100, 103, 5)])
    mgr._chest_orb_group_tick("Mage")
    mgr.model._elements = [_el(ORB1, 103, 100, 5, "Disabled")]
    mgr._chest_orb_group_tick("Mage")          # read fails: no prune, no write
    assert settings._groups == {BASE: [
        {"id": ORB1, "x": 103.0, "y": 100.0, "z": 5.0}]}


def test_vanish_with_no_player_position_is_not_an_open():
    # Item 5: player_xyz None -> a vanished orb is not an open.
    prev = [_el(START, 10, 10, 5)]
    assert g.opened_chests(prev, [], None) == []
    assert g.opened_chests(prev, []) == []


def test_hud_refresh_fault_is_guarded_and_keeps_last_list(tmp_path, monkeypatch):
    # Item 6: every _refresh caller is guarded. A fault inside the body
    # logs one line and leaves the last good lists on screen.
    log_path = str(tmp_path / "run.log")
    monkeypatch.setenv("FAREVER_DEV_CRASH_LOG", log_path)
    host = _hud_host(_hud_settings(), _ChestModel([]))
    sentinel = ["last-good"]
    host._chests = sentinel

    def _boom(*a, **k):
        raise RuntimeError("model read blew up")

    host._refresh_body = _boom
    host._refresh()                              # must not raise
    assert host._chests is sentinel              # last good list untouched
    lines = pathlib.Path(log_path).read_text(encoding="utf-8", errors="replace")
    assert "REFRESH skipped" in lines
    assert lines.count("REFRESH skipped") == 1


def test_hud_flush_passes_instant_and_never_rate_limits():
    # Item 7 (proper fix): the HUD path asks for instant flushes only.
    # There is no once-per-second rate limit any more - a busy database
    # fails the write at once and the orb tick retries it, instead of
    # one flush holding the HUD for seconds behind the lock.
    calls = []

    class _S:
        def flush_profile_on_switch(self, profile, instant=False):
            calls.append(("switch", instant))
            return []

        def flush_due_profile_writes(self, now=None, instant=False):
            calls.append(("due", instant))
            return []

        def get_poi_done_memory(self, profile):
            return []

        def sync_done_list_safe(self, profile, done_list):
            return False                        # stop the body right here

    host = _hud_host(_S(), _ChestModel([]))

    class _M:
        def player_xyz(self):
            return (0.0, 0.0, 0.0)

        def player_profile(self):
            return "Mage"

    host.model = _M()
    host._refresh_body()
    host._refresh_body()                         # back-to-back: both flush
    assert calls == [("switch", True), ("due", True),
                     ("switch", True), ("due", True)]
    assert not hasattr(host, "_hud_flush_at")


def test_tick_fields_exist_before_first_tick():
    # Item 7: all tick fields exist at construction, so any entry path
    # is safe before the first tick runs.
    from farever_companion.ui.overlay_manager import OverlayManager
    mgr = OverlayManager.__new__(OverlayManager)
    QtCore.QObject.__init__(mgr)
    # Construction (not _reset) must have set them: drive __init__ cheaply
    # by checking the class body ran - use a real manager with fakes via
    # the existing helper path instead.
    settings = _GroupSettings()
    tracker = _FakeTracker(settings)
    mgr2 = _manager(settings, tracker, [_el(START, 100, 103, 5)])
    for field in ("_orb_group_prev", "_orb_group_prev_chests",
                  "_orb_group_watches", "_orb_group_profile",
                  "_orb_group_quiet_since", "_orb_group_summary_at",
                  "_orb_group_marker_sig"):
        assert hasattr(mgr2, field), field
    # A tick entry with no prior _reset call must not raise.
    bare = OverlayManager.__new__(OverlayManager)
    QtCore.QObject.__init__(bare)
    bare.s = _GroupSettings()
    bare.tracker = _FakeTracker(bare.s)
    bare.model = _FakeModel([_el(START, 100, 103, 5)])
    bare._chest_orb_group_tick("Mage")           # no _reset_orb_groups first



def test_goldorb_row_click_tracks_the_orb():
    # A GOLD ORBS row click used to do nothing: the row's key is
    # ("static", orb_id), but _select's static branch searched only
    # _static_pois, where gold orbs never live. The map click worked
    # because it never routed through _select. The click must now set
    # the same coordinate target the minimap sets, and a second click
    # on the tracked row must clear it (toggle).
    from farever_companion.ui.overlays.entity_overlay import EntityOverlay

    host = EntityOverlay.__new__(EntityOverlay)
    calls = []

    class _Trk:
        def __init__(self):
            self.kind, self.key = "", ""

        def is_tracked(self, kind, key):
            kk = "chest" if kind == "chest_orb" else kind
            return bool(self.key) and self.kind == kk and self.key == key

        def track(self, kind, key, addr=None):
            calls.append(("TRACK", kind, key))
            self.kind, self.key = "chest" if kind == "chest_orb" else kind, key

        def clear(self, reason=""):
            calls.append(("CLEAR", reason))
            self.kind = self.key = ""

        def parent(self):
            return None

    host._tracker = _Trk()
    from types import SimpleNamespace
    host.s = SimpleNamespace(track_kind="", track_id="")
    host._chests = []
    host._group_members = []
    host._comps = []
    host._static_pois = []
    host._orbs = []
    host._spark_mobs = []
    host._enemies = []
    host._gatherables = []
    host._gold_orbs = [{"id": "W1_Siagarta_ChestOrb_15_Orb_1",
                        "label": "Chest Orb 15 Orb 1",
                        "x": 1924.9, "y": -2051.2, "z": 696.5, "dist": 10.0}]
    host._sel = None
    host._death_xyz = None
    host.s.entity_last_death = False
    host._refresh = lambda *a, **k: None
    host._pan_minimap_to_sel = lambda *a, **k: None
    host._scroll_to_selected = lambda *a, **k: None
    host._get_rift_mode = lambda: "Off"

    host._select("static", "W1_Siagarta_ChestOrb_15_Orb_1")
    assert calls == [("TRACK", "chest_orb",
                      "1924.9,-2051.2,696.5|Chest Orb 15 Orb 1|W1_Siagarta_ChestOrb_15_Orb_1")]
    # The row must also be a selectable target, or the next tick's
    # selection guard reads it as gone and clears the new target.
    assert ("static", "W1_Siagarta_ChestOrb_15_Orb_1") in host._targets()

    host._select("static", "W1_Siagarta_ChestOrb_15_Orb_1")
    assert calls[-1][0] == "CLEAR"


def test_missing_orb_row_does_not_clear_a_tracked_orb():
    # The selection guard cleared any tracked target whose row left the
    # list. Chests are exempt (WAYPOINT_KINDS); a world orb is not, so
    # an orb picked in the HUD vanished the first tick its row was not
    # re-listed (run.log: CLEAR reason=selection-gone kind=orb).
    from farever_companion.core.chest_resolver import ChestRow

    class _Host(_hud_host.__wrapped__ if hasattr(_hud_host, "__wrapped__") else object):
        pass

    settings = _hud_settings()
    settings.track_kind, settings.track_id = "orb", "RedOrb_World_313"
    clears = []

    class _Trk:
        def clear(self, reason=""):
            clears.append(reason)
            settings.track_kind = settings.track_id = ""

        def parent(self):
            return None

    rows = [ChestRow("W1_Siagarta_Chest_1", 10.0, "T1", 5, None, False, 1, 2, 3)]
    host = _hud_host(settings, _ChestModel(rows))
    from farever_companion.ui.overlays.entity_gather import EntityGatherMixin

    def _targets(self):
        t = [("orb", o.orb_id) for o, _ in self._orbs]
        t += [("chest", c.chest_id) for c in self._chests]
        return t

    host._targets = _targets.__get__(host)
    host._tracker = _Trk()
    host._sel = ("orb", "RedOrb_World_313")
    host._orbs = []          # the orb row is not re-listed this tick
    host._force_selection_targets((0.0, 0.0, 0.0), "prof", [], 400.0)
    assert clears == []
    assert settings.track_kind == "orb"
    assert settings.track_id == "RedOrb_World_313"

def test_collected_goldorb_steps_to_next_orb_in_same_chest_set():
    # A collected tracked gold orb must step to the next orb in its OWN
    # chest set (the GOLD ORBS list, same activity base) - never to a
    # chest, a world orb, or an orb from another chest. Gold orbs track
    # as kind "chest", so the step runs before the plain waypoint
    # restore, and it is not gated by auto_select_next_collectible.
    from farever_companion.core.chest_resolver import ChestRow

    settings = _hud_settings()
    settings.track_kind = "chest"
    settings.track_id = (
        "1613.3,-506.6,314.3|ChestOrb 13 Orb 2|"
        "W1_Siagarta_ChestOrb_13_Orb_2")
    settings.auto_select_next_collectible = False
    settings.is_done = lambda *a, **k: False
    settings.get_chest_orb_groups = lambda *a, **k: {
        "W1_Siagarta_ChestOrb_13": [
            {"id": "W1_Siagarta_ChestOrb_13_Orb_3", "x": 1600.8,
             "y": -398.8, "z": 317.3}]}

    tracked = []
    clears = []

    class _Trk:
        def track(self, kind, key, addr=None):
            tracked.append((kind, key))
            settings.track_kind = "chest" if kind == "chest_orb" else kind
            settings.track_id = key

        def clear(self, reason=""):
            clears.append(reason)
            settings.track_kind = settings.track_id = ""

        def parent(self):
            return None

    rows = [ChestRow("W1_Siagarta_Chest_1", 10.0, "T1", 5, None, False,
                     1, 2, 3)]
    host = _hud_host(settings, _ChestModel(rows))
    host._tracker = _Trk()

    def _track(kind, key, addr=None, force=False):
        tracked.append((kind, key))
        settings.track_kind = "chest" if kind == "chest_orb" else kind
        settings.track_id = key

    host._track = _track
    # Orb_2 was collected: it left the GOLD ORBS list, Orb_3 remains.
    host._gold_orbs = [
        {"id": "W1_Siagarta_ChestOrb_13_Orb_3",
         "label": "ChestOrb 13 Orb 3", "x": 1600.8, "y": -398.8,
         "z": 317.3, "dist": 12.0}]
    host._sel = ("static", "W1_Siagarta_ChestOrb_13_Orb_2")

    def _targets(self):
        t = [("chest", c.chest_id) for c in self._chests]
        t += [("static", o["id"]) for o in self._gold_orbs]
        return t

    host._targets = _targets.__get__(host)
    host._force_selection_targets((1600.0, -400.0, 317.0), "prof", [], 400.0)
    assert host._sel == ("static", "W1_Siagarta_ChestOrb_13_Orb_3")
    assert tracked == [
        ("chest_orb",
         "1600.8,-398.8,317.3|ChestOrb 13 Orb 3|"
         "W1_Siagarta_ChestOrb_13_Orb_3")]
    assert clears == []


def test_collected_timer_orb_steps_to_next_orb_in_same_chain():
    # A time trial (TimerCollectRun) orb never sits in the GOLD ORBS
    # list, so the chest step found no next row and the needle stayed on
    # the taken orb. The step must read the live event orbs: same base,
    # collected one gone/done, lowest orb number, start orb never picked,
    # never another chain. A still-live tracked orb must NOT step (it has
    # no HUD row, so its selection looks gone every tick).
    from farever_companion.core.chest_resolver import ChestRow

    base = "W1_Siagarta_TimerCollectRun_13"
    settings = _hud_settings()
    settings.track_kind = "chest"
    settings.track_id = (
        f"2027.4,-731.2,137.5|TimerCollectRun 13 Orb 1|{base}_Orb_1")
    settings.auto_select_next_collectible = False
    settings.is_done = lambda *a, **k: False
    settings.get_chest_orb_groups = lambda *a, **k: {}

    tracked = []
    clears = []

    class _Trk:
        def clear(self, reason=""):
            clears.append(reason)
            settings.track_kind = settings.track_id = ""

        def parent(self):
            return None

    rows = [ChestRow("W1_Siagarta_Chest_1", 10.0, "T1", 5, None, False,
                     1, 2, 3)]
    model = _ChestModel(rows)
    live = [
        _el(base + "_StartOrb_1", 2000.0, -700.0, 130.0),
        _el(base + "_Orb_1", 2027.4, -731.2, 137.5),
        _el(base + "_Orb_2", 2060.2, -771.6, 148.8),
        _el(base + "_Orb_3", 2049.7, -802.1, 161.8),
        _el("W1_Siagarta_TimerCollectRun_9_Orb_1", 100.0, 100.0, 0.0),
    ]
    model.live_chest_orbs = lambda *a, **k: list(live)
    host = _hud_host(settings, model)
    host._tracker = _Trk()

    def _track(kind, key, addr=None, force=False):
        tracked.append((kind, key))
        settings.track_kind = "chest" if kind == "chest_orb" else kind
        settings.track_id = key

    host._track = _track
    host._gold_orbs = []          # a time trial burst is never a GOLD ORBS row
    host._sel = ("static", base + "_Orb_1")
    host._targets = lambda: [("chest", "W1_Siagarta_Chest_1")]

    # Orb_1 still live: no step, no clear - the needle stays on it.
    host._force_selection_targets((2000.0, -700.0, 130.0), "prof", [], 400.0)
    assert host._sel == ("static", base + "_Orb_1")
    assert tracked == [] and clears == []
    assert settings.track_id.endswith(base + "_Orb_1")

    # Orb_1 collected (gone from the live read): step to Orb_2 of the
    # same chain - not the start orb, not TimerCollectRun_9.
    live = [e for e in live if e.elem_id != base + "_Orb_1"]
    model.live_chest_orbs = lambda *a, **k: list(live)
    host._force_selection_targets((2060.0, -771.0, 148.0), "prof", [], 400.0)
    assert host._sel == ("static", base + "_Orb_2")
    assert tracked == [
        ("chest_orb",
         f"2060.2,-771.6,148.8|Race by the Falls Orb 2|{base}_Orb_2")]
    assert clears == []

    # Last orb of the chain taken (dead element still in the read):
    # clear, never keep pointing at the taken spot.
    tracked.clear()
    settings.track_kind = "chest"
    settings.track_id = (
        f"2060.2,-771.6,148.8|TimerCollectRun 13 Orb 2|{base}_Orb_2")
    host._sel = ("static", base + "_Orb_2")
    model.live_chest_orbs = lambda *a, **k: [
        _el(base + "_Orb_2", 2060.2, -771.6, 148.8, "Disabled")]
    host._force_selection_targets((2060.0, -771.0, 148.0), "prof", [], 400.0)
    assert host._sel is None
    assert tracked == []
    assert clears == ["goldorb-chain-done"]



# --- Codex Quests list: reopen / rebuild freshness --------------------------

class _QuestModePage:
    """Minimal host for `_set_dungeon_view_mode`: one grid count, one counter."""

    def __init__(self, count=0):
        from farever_companion.ui.pages.codex.grid import CodexGridMixin

        class Host(CodexGridMixin):
            pass

        self._h = Host()
        h = self._h
        h._chest_orb_kind = "quests"
        h._collection_sub = "quests"
        h._dungeon_list_mode = False
        h._soulstones_mode = False
        h._npc_list_mode = False
        h._rep_list_mode = False
        h._codex_tabs = SimpleNamespace(currentText=lambda: "Collection")
        h._nav_history = SimpleNamespace(_restoring=False, record=lambda *a: None)
        h._codex_grid = SimpleNamespace(count=lambda: self._count)
        self._count = count
        self.refreshes = 0
        h._refresh_codex_grid = self._refresh

    def _refresh(self, reset_scroll=False):
        self.refreshes += 1
        self._count = 3

    def __getattr__(self, name):
        return getattr(self._h, name)


def test_reopening_the_same_quests_view_refreshes_when_forced():
    """The HUD Quests link asks for the view by name. When the codex page is
    still on Quests, that request must still rebuild the rows: a quest marked
    done in the Entity HUD leaves the old rows otherwise."""
    page = _QuestModePage(count=3)
    page._set_dungeon_view_mode("quests")
    assert page.refreshes == 0                 # plain same-mode click: no-op
    page._set_dungeon_view_mode("quests", force=True)
    assert page.refreshes == 1


def test_reopening_after_the_page_was_evicted_renders_the_list():
    """Page eviction deletes the grid but keeps the mode flag. Rebuilding
    the page leaves an empty grid; the same-mode guard used to skip the
    refresh and show a blank Quests list."""
    page = _QuestModePage(count=0)
    page._set_dungeon_view_mode("quests")
    assert page.refreshes == 1


def test_quest_mark_done_removes_the_row_in_place():
    """Right-clicking a quest row removes just that row: no grid rebuild,
    no redraw/flicker, and the remaining rows keep their widgets."""
    from farever_companion.ui.pages.codex.chest_orb_list import ChestOrbListView
    page = _ListPage(_ListSettings())
    page._codex_chest_orb_kind = lambda: "quests"
    page._track_quest = lambda item: None
    page._refresh_codex_grid = lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("mark done must not rebuild the grid"))
    view = ChestOrbListView(page)
    assert view._tracked_only_btn is None
    before = view.row_count
    assert before > 2
    item = view._cells[0].item
    kept = [c.item["id"] for c in view._cells[1:]]
    assert view.remove_quest_cell(item["id"]) is True
    assert view.row_count == before - 1
    assert [c.item["id"] for c in view._cells] == kept
    assert view.remove_quest_cell(item["id"]) is False


def test_quest_rows_can_all_be_removed_one_by_one():
    """Marking rows off after a zone header was already torn down must not
    touch the deleted header (the second right-click used to crash)."""
    from farever_companion.ui.pages.codex.chest_orb_list import ChestOrbListView
    page = _ListPage(_ListSettings())
    page._codex_chest_orb_kind = lambda: "quests"
    page._track_quest = lambda item: None
    view = ChestOrbListView(page)
    ids = [c.item["id"] for c in view._cells]
    for qid in ids:
        assert view.remove_quest_cell(qid) is True
    assert view.row_count == 0 and view._cells == []
    assert view.remove_quest_cell(ids[0]) is False


def test_quests_done_view_lists_done_quests_and_restores_on_click():
    """The Quests list has a Done toggle; done rows show there and a single
    click (left or right) restores the quest."""
    from PySide6 import QtTest
    from farever_companion.ui.pages.codex.chest_orb_list import ChestOrbListView
    page = _ListPage(_ListSettings())
    page._codex_chest_orb_kind = lambda: "quests"
    page._track_quest = lambda item: None
    page._codex_quests_done_view = True
    page._set_quests_done_view = lambda on: None
    qid = "Z1_World_Greenlands_Elite_21"
    page.s._done.add(qid)
    view = ChestOrbListView(page)
    assert view._tracked_only_btn is None
    assert view._quests_done_btn.text().startswith("Done (1")
    assert view.row_count == 1
    cell = view._cells[0]
    assert cell.item["id"] == qid and cell.item.get("done") is True
    restored = []
    page._restore_quest_done = restored.append
    view.show()
    QtTest.QTest.mouseClick(cell._name_lbl, QtCore.Qt.LeftButton)
    assert [it["id"] for it in restored] == [qid]


def test_last_hidden_chip_shows_a_done_quest_after_a_hidden_unit():
    """A hidden unit/pet earlier in the session left the chip's local
    `kind` unset when a quest was next marked done (UnboundLocalError)."""
    from types import SimpleNamespace
    from farever_companion.ui.pages.codex.settings import CodexSettingsMixin

    class _Lbl:
        def __init__(self):
            self.text = ""
        def setText(self, t):
            self.text = t
        def setStyleSheet(self, *a):
            pass
        def setVisible(self, v):
            self.vis = v
        def setToolTip(self, t):
            self.tip = t

    class _Icon(_Lbl):
        def set_marker(self, *a):
            self.marker = a
        def set_outlined(self, *a):
            pass

    class Host(CodexSettingsMixin):
        def __init__(self):
            self.s = SimpleNamespace(
                get_entity_hidden_units=lambda p: ["u1"],
                get_companion_hidden_units=lambda p: [],
                get_poi_done=lambda p: ["Q1"])
            self.model = SimpleNamespace(player_profile=lambda: None)
            self._last_hidden_unit = ("u1", "Wolf")
            self._last_hidden_chest_orb = ("Q1", "A Quest", "quest")
            self._lh_icon = _Icon()
            self._lh_title = _Lbl()
            self._lh_name = _Lbl()
            self._last_hidden_frame = _Lbl()

    h = Host()
    h._update_last_hidden_widget()
    assert h._last_hidden_uid == "Q1"
    assert h._lh_name.text == "A Quest"
    assert h._last_hidden_frame.vis is True
