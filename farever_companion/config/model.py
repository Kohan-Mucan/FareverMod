"""The Settings dataclass: every user-facing field and the read/save path.

The per-profile accessors it carries are inherited from `profiles`; the paths,
audit trail and history helpers it calls come from `store`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields, asdict, MISSING

from ..runtime.persist import atomic_write_json, backup_corrupt

from .store import (
    ALL_GATHER_SIZES,
    ALL_GATHER_TYPES,
    _DICT_PROPS,
    _PROP_MAP,
    _categorize_companion,
    _collection_path,
    _group_settings_keys,
    _migrate_speedrun_history,
    _purge_nonsense_pbs,
    _restore_collection_from_backup,
    _settings_path,
    audit_settings_event,
    config_dir,
)

# World units. Walk this close to your own corpse and the last death is
# dismissed exactly as a right click dismisses it, so the Entity HUD's LAST
# DEATH row, the minimap's skull and the compass needle all clear on one
# number (the dismissal itself is the shared marker on `Settings`).
LAST_DEATH_CLEAR_RANGE = 50.0


from .profiles import _ProfileAccessors


# The row-marker modes, in the order the Settings cycle button walks them:
# the distance alone, then the distance with its «/» turn cue and the ▲/▼
# height column. ONE setting for both HUDs (the Entity HUD and the Dungeon
# HUD share `entity_rows`).
ROW_MARKER_MODES = ("Distance", "Distance + Height")
ROW_MARKER_DEFAULT = "Distance + Height"
# The one mode that has a turn cue, so the one that needs the live view
# rotation to know which way it points.
ROW_MARKER_CUE_MODES = frozenset({"Distance + Height"})
# Modes older builds offered, mapped to the nearest survivor so a saved file
# keeps the reading it had instead of resetting to the default.
RETIRED_ROW_MARKERS = {"Height": "Distance", "Arrow": "Distance + Height",
                       "Compass": "Distance + Height",
                       "Arrow + Height": "Distance + Height"}


def normalize_row_markers(value) -> str:
    """The mode `value` names, or the default for anything unrecognised.

    A value from a newer build, a hand-edit, a retired mode, or the retired
    `hud_turn_cues` boolean must never reach a row as something no reader
    understands, so an unknown token falls back to the default — the same
    way `core.updater.normalize_update_check` treats its stored booleans.
    """
    mode = str(value or "")
    mode = RETIRED_ROW_MARKERS.get(mode, mode)
    return mode if mode in ROW_MARKER_MODES else ROW_MARKER_DEFAULT


@dataclass
class Settings(_ProfileAccessors):
    # ===================== App / Core =====================
    app_options: list = field(default_factory=lambda: ["auto_attach", "auto_hide_menus", "snap_mouse_to_player"])
    ui_scale: float = 1.0
    opacity: float = 0.9
    hud_accent: str = "#38bdf8"
    icon_size: int = 28
    mouse_snap_rate: int = 500
    geometry: dict = field(default_factory=dict)
    # Sidebar extras and pinned shortcuts — compact list of active items only.
    sidebar_elements: list = field(default_factory=lambda: ["rift_box", "launch_button"])
    # Startup update check, one of `core.updater.UPDATE_CHECK_MODES`: "Always"
    # polls the release oracle even in a source run, "Packaged only" (default)
    # only where a downloaded release can be installed, "Never" opts out
    # everywhere - including in a packaged build, which is the opt-out that did
    # not exist while this was a boolean. Settings → Dev exposes the picker.
    # The literal is a copy of `updater.DEFAULT_UPDATE_CHECK` because this layer
    # must not import core at module import time (a frozen-app import cycle);
    # `test_the_update_check_default_matches_the_updater` pins the two together.
    # It is the CONSERVATIVE default on purpose: an unset source run — and the
    # test suite — must not touch the network unless a dev asks for it.
    check_updates: str = "Packaged only"

    # ===================== Gear page =====================
    # Last Rarity button choice per Gear tab: {tab: [tier, ...]}. There is
    # no control on the Settings page - the Rarity buttons themselves are
    # the control. A missing, empty or unavailable saved choice falls back
    # to Rare + Epic on load (see support.rarity_choice_for_tab).
    gear_rarity_by_tab: dict = field(default_factory=dict)

    # ===================== Codex =====================
    codex_options: list = field(default_factory=lambda: ["pets_compact"])
    # The NPC directory's rail filters (`ui/pages/codex/npc_list.py`). The family
    # buttons are ONE at a time, so the selected family is a plain string key and
    # the shipped default is the general vendor - `npc` (the plain world NPCs) is
    # one click away, never on by itself. The zones persist as the OFF set,
    # unlike every other *_options list here: a zone tag comes out of the GAME
    # DATA (`poi_locs`), so an ON list would open the tab with whatever a patch
    # adds already filtered out - the "a placement is simply gone" failure this
    # view exists to prevent. An empty OFF list (the default) means every zone is
    # on, and a tag nobody switched off stays on. `codex_npc_options` carries the
    # rail's one view button the usual ON way, because it is not data-derived:
    # `show_debug` lists the PTS debug placements and starts OFF (the shipped
    # default hides them).
    codex_npc_role: str = "haydn"
    codex_npc_zones_off: list = field(default_factory=list)
    codex_npc_options: list = field(default_factory=list)

    # ===================== Entity Overlay (HUD) =====================
    entity_layers: list = field(default_factory=lambda: ["chests", "loot", "companions", "orbs", "obelisks", "group_members"])
    entity_options: list = field(default_factory=lambda: ["hide_collected", "auto_select_next_collectible", "limit_by_zone"])
    entity_counts: dict = field(default_factory=lambda: {"chests": 4, "companions": 2, "enemies": 4, "gatherables": 4, "group": 5, "orbs": 4, "activities": 4})
    loot_filter: str = "Rare+"           # loot rarity floor (Off / All / Uncommon+ / Rare+ / Epic+ / Legendary)
    show_companions_debug: bool | int = False
    max_dist: float = 0.0
    entity_width: int = 350
    entity_font_size: int = 15
    # Enabled gatherable type keys (see ALL_GATHER_TYPES). Defaults to all.
    show_gatherable_types: list = field(default_factory=lambda: list(ALL_GATHER_TYPES))
    # Enabled node SIZE tiers per picker group - {"flowers": [...], "ore":
    # [...]} of ALL_GATHER_SIZES. The size row under each type row filters the
    # same nodes one tier down (see geo.gatherables.get_size_key). A missing
    # group, or a settings.json written before these rows existed, reads as
    # "every size on" rather than as an empty set that would hide the layer.
    show_gatherable_sizes: dict = field(
        default_factory=lambda: {"flowers": list(ALL_GATHER_SIZES),
                                 "ore": list(ALL_GATHER_SIZES)})
    # Entity HUD rift-timer card's own on/off (2026-09-19) — the section switch
    # the Dungeon HUD has as dungeon_show_rift. The `show_rift_timer` MODE
    # (Off / Active / Always) still applies on top, so the card shows only when
    # both say yes. Loot reuses the existing show_loot layer toggle.
    entity_show_rift: bool = True
    # World-map quests / activities in the Entity HUD and on the minimap.
    # Plain bools (not in the layer lists) so a saved settings file keeps
    # quests OFF in the HUD and OFF on the radar without a migration.
    show_activities: bool = False
    minimap_activities: bool = False
    # What every HUD row draws beside its distance (`ROW_MARKER_MODES`):
    # "Distance" is the number alone, "Distance + Height" adds the «/» turn
    # cue and the ▲/▼ metres column. ONE setting for both HUDs; a part that
    # is off gives its space back instead of leaving an empty slot.
    # The Entity HUD's own LAST DEATH row (the minimap's corpse skull as a
    # waypoint row). Off by default, like `minimap_last_death`: a corpse spot
    # is opt-in on both surfaces, not something the HUD adds on its own.
    entity_last_death: bool = False
    hud_row_markers: str = ROW_MARKER_DEFAULT
    # The compass needle's track line (SOURCE RUNS ONLY - see
    # ui.nav_needle): the minimap's dashed line-and-arrowhead cue, drawn from
    # the player to the tracked target in the needle's own window. A developer
    # aid, so the Overlays card offers the pill only in a Run.bat / run-log.bat
    # launch and the needle refuses to draw it in a packaged build.
    compass_track_line: bool = False
    # Targeting
    track_kind: str = ""
    track_id: str = ""

    # ===================== Minimap =====================
    minimap_layers: list = field(default_factory=lambda: ["spark_mobs", "chests", "obelisks", "orbs", "dungeons", "companions", "players", "soulstones"])
    minimap_options: list = field(default_factory=lambda: ["texture", "icons"])
    minimap_icon_size: int = 24
    minimap_size: int = 400
    minimap_zoom: float = 8.0
    minimap_shape: str = "Square"
    # The player's own marker on the radar: two shapes ("Pointer", the
    # painted chevron; "Arrow", the minimap atlas sprite), each either the
    # shape ALONE with no circle ("Pointer", "Arrow") or on the dark disc +
    # accent ring ("Pointer Ring", "Arrow Ring").
    minimap_player_marker: str = "Arrow"
    # Minimap N/E/S/W direction labels: their OWN toggle, independent of the
    # main compass needle (show_compass) — off hides the letters only.
    minimap_compass_labels: bool = True
    # Snap the radar back to the player. ON (default) re-centres a panned
    # view as soon as they walk off the spot it was panned from - a manual
    # right-drag pan used to stick for the whole session, which read as "the
    # minimap does not follow me". OFF keeps a pan where it was put (reading
    # a corner of the zone while walking); right-double-click still
    # re-centres by hand either way.
    minimap_snap_player: bool = True

    # ===================== Character =====================
    player_class: str = "Auto"
    level: int = 25

    # ===================== Rift =====================
    show_rift_timer: str = "Always"
    rift_ding: list = field(default_factory=lambda: ["15", "10", "5", "1"])
    rift_sound: str = "ding"

    # ===================== Dungeon =====================
    dungeon_layers: list = field(default_factory=lambda: ["orbs", "players", "loots", "rift_clone_track"])
    dungeon_options: list = field(default_factory=lambda: ["hide_collected"])
    dungeon_loot_filter: str = "Rare+"   # loot rarity floor: Off / All / Uncommon+ / Rare+ / Epic+ / Legendary
    # Per-section visibility (same pattern as the Entity HUD's show_* bools):
    # FOOD / RIFT schedule / BOSS / ENEMIES cards — the four sections that had
    # no toggle at all. Orbs / players / loots stay in dungeon_layers via the
    # existing dungeon_show_* props.
    dungeon_show_food: bool = True
    dungeon_show_rift: bool = True
    dungeon_show_boss: bool = True
    dungeon_show_enemies: bool = True

    # ===================== Speedrun =====================
    # There is no master switch any more: the run timer is ALWAYS automatic in a
    # dungeon or rift (zone-in start, auto stop on the kill, difficulty
    # detection, the boss split, PBs), and re-arm after a finish is always on.
    # "Auto Detect Boss Run" was removed 2026-09-21 — as an opt-in default it read
    # as "the timer is broken" rather than "the feature is off".
    # Saved "auto" / "auto_rearm" keys are stripped on load (see Settings.load).
    speedrun_options: list = field(default_factory=list)

    # ===================== DPS =====================
    dps_options: list = field(default_factory=list)
    dps_view: str = "damage"             # "damage", "healing", "both"
    dps_top_count: int = 8               # default top 8 DPS players
    heals_top_count: int = 2             # default top 2 healers
    # Solo-only meter view: while ungrouped in the open world, the DPS meter
    # and Combat page show the local player's parse only. Party members
    # always show when grouped, and dungeons/rifts always show everyone.
    dps_solo_only: bool = True
    # Pin the local player to the top of the DPS meter list, regardless of
    # their true rank (toggleable; default on).
    dps_pin_me: bool = True
    # Show the Top DPS overlay only inside a dungeon/rift (hidden in the
    # open world); default off = always show while the overlay is open.
    dps_instances_only: bool = True
    # Training-dummy radius, in metres, and whether the Test Dummy HUD puts
    # itself on screen at one. A dummy is exactly where you test a build, and it
    # lives in the open world, so the radius is what surfaces a board there (and
    # what starts, and ends, a dummy test). 0 = no distance cap. Defaults are
    # "close enough to be standing at it". Settings > DPS > Test Dummy.
    # Metres from the player that still count as "at the dummy". 10 m is the
    # default for a FRESH settings file only: an existing file keeps whatever
    # the user saved (theirs is 5 m), and the value never ends a test any more
    # - combat does that (see core/dps_dummy.dummy_in_range).
    dps_dummy_range: int = 10
    dps_boss_clear_range: int = 30
    dps_dummy_free: bool = False
    # Auto On: the Test Dummy HUD appears by itself while a dummy is in range
    # (Rule F). Off makes it an ordinary overlay — the user opens it from the
    # Overlays card and it stays up wherever they are — and the Top DPS meter
    # then keeps its own dummy exception, so one of the two always shows.
    dps_dummy_auto: bool = True
    # How long a dummy test runs before it ends itself, in seconds. The dummy
    # fight is the one encounter nothing in the scene concludes, and two runs of
    # different lengths are not comparable — a target length is what makes "the
    # same rotation, twice" mean anything, and it is the end signal the test
    # can reach without the player. 0 = free-running (Stop Test / walking away),
    # the pre-target behaviour. Settings > DPS > Test Dummy.
    dps_dummy_target: int = 60
    # How long a running dummy test may go with no hit before it ends itself and
    # re-arms, in seconds. The dummy keeps the game "in combat" at any range
    # inside its yard, so this is what lets a test the player has finished
    # reset without walking ~30 m away. 0 = never auto-end. Settings > DPS >
    # Test Dummy.
    dps_dummy_rearm: int = 5
    # Incoming damage, as a percentage of the test's own damage, above which a
    # dummy test is flagged as not a clean measurement. A dummy does not fight
    # back, so damage taken during a test is the rotation or the world walking
    # in — either way the DPS on screen is not the DPS of the build. 0 flags any
    # damage at all. Settings > DPS > Test Dummy.
    dps_dummy_taken_pct: int = 5
    # How many days of archived combat history to keep in moddata/dps, used by
    # the Combat page's "Clear Old Logs" button. 0 = keep everything, which is
    # the default on purpose: the logs are the player's record of their own
    # progress, and nothing is deleted until they ask for it.
    dps_log_keep_days: int = 0
    # How many most-recent DAYS the Combat page's Past Fights list draws on
    # first open, before its "Show all days" control reveals the rest. Counted
    # in days (not logs) because a player thinks in sessions. 0 = show every
    # day, matching the Keep-logs convention above. Settings > DPS > Combat DPS
    # Meter > Fights list window.
    dps_fights_recent_days: int = 7
    # Auto-reset the Top DPS meter when zoning into a dungeon/rift (the
    # open-world run is archived first); default on = current behavior.
    dps_auto_reset_zone: bool = True
    # Located DamageDisplay / DamageResult class pointers, cached after the
    # first successful calibration so an app restart against the same running
    # game skips the multi-minute type scan. Each is class-name-verified on
    # load (find_type / find_result_type) and re-scanned + re-persisted when
    # the game relaunches and the saved address goes stale.
    dmg_display_type: str = ""           # hex st.ui.DamageDisplay hl_type ptr
    dmg_result_type: str = ""            # hex st.skill.DamageResult hl_type ptr
    dps_mode: str = "injector"          # "proxy" (Option 1) | "injector" (Option 2) | "off" ("Don't use any")
    dps_proxy_dll: str = "dinput8.dll"  # pe_imports.PROXY_RECOMMENDED (winmm retired 2026-09-23)
    dps_hook_enabled: bool = True        # legacy mirror: True only when dps_mode == "injector"
    farever_game_dir: str = ""           # detected or user-specified path to Farever game folder

    # ===================== Layers / World (Settings → Layers) =====================
    layer_links: list = field(default_factory=list)  # per-row linked layer keys

    # ===================== Overlay Open States =====================
    open_overlays: list = field(default_factory=lambda: ["entity", "map", "dungeon"])
    # Per-overlay chrome for the Test Dummy HUD (bare / transparent), in the
    # same list-membership shape speedrun_options and dps_options use: the
    # Overlays card's toggles resolve through _PROP_MAP as `dummy_bare` /
    # `dummy_transparent` and round-trip through this list.
    dummy_options: list = field(default_factory=list)
    # HUD windows that were OPEN when DPS capture was switched off ("Don't use
    # any"). They are closed and locked while no engine records, and this list
    # is what "turn them back on" reads when Option 1/2 is picked again — so the
    # master switch remembers the choice it interrupted instead of silently
    # discarding it. Empty when there is nothing to restore.
    dps_hud_restore: list = field(default_factory=list)

    # ===================== Pages (Settings → Pages) =====================
    # Nav keys the user turned off: removed from the sidebar and never built.
    disabled_pages: list = field(default_factory=list)

    # ===================== Server / Pings =====================
    server_pings: list = field(default_factory=list)  # enabled region codes only
    server_custom_hosts: dict = field(default_factory=dict)

    # ===================== Caches / Heavy Data =====================
    dps_best: dict = field(default_factory=dict)
    # The remembered training-dummy test the next one is measured against (its
    # per-skill DPS), per profile. A reference, not a record: finishing a new
    # test replaces it. Carried in and out by the 1 Hz drain, since the rules
    # live in core/dps_dummy.py and core has no settings.
    dps_baseline: dict = field(default_factory=dict)
    # The best dummy test this character has ever run, per profile. A different
    # lifetime from `dps_baseline` (which every run replaces): the best is only
    # ever beaten, so a gear upgrade is measured against the ceiling the player
    # has actually reached rather than against whatever they happened to run
    # last. Carried by the same 1 Hz drain.
    dps_best_dummy: dict = field(default_factory=dict)
    speedrun_best: dict = field(default_factory=dict)
    speedrun_boss_best: dict = field(default_factory=dict)
    speedrun_history: list = field(default_factory=list)
    poi_done: list = field(default_factory=list)
    # Tracked-but-not-done POIs (the no-profile fallback list; per-character
    # lists live in the profile database as tracked rows - see
    # config.profiles.get_poi_tracked). An id here is never in poi_done.
    poi_tracked: list = field(default_factory=list)
    # Gold-orb groups for the no-profile fallback (mirrors poi_tracked):
    # {chest orb id: [{id, x, y, z}, ...]} of burst orbs attached to an
    # opened chest. Per-character groups live in the profile database as
    # one record (see config.profiles.get_chest_orb_groups).
    chest_orb_groups: dict = field(default_factory=dict)
    dungeon_orb_done: list = field(default_factory=list)
    entity_hidden_units: list = field(default_factory=list)
    pet_hidden_units: list = field(default_factory=list)
    mount_hidden_units: list = field(default_factory=list)
    glider_hidden_units: list = field(default_factory=list)
    # Fingerprint of the last state written to settings.json (None = never
    # written). save() compares against this and skips the disk write when
    # nothing actually changed — overlay timers / drag events / repeated UI
    # refreshes must not rewrite the file every time they fire.
    _saved_sig: str | None = field(default=None, init=False, repr=False)
    # In memory only, dropped from settings.json like every `_` field: the
    # wipe marker whose corpse the user dismissed. The Entity HUD's LAST
    # DEATH row and the minimap's skull both read it, so ONE right click
    # drops both instead of each surface keeping its own copy.
    _last_death_dismissed_m: float | None = field(
        default=None, init=False, repr=False)
    # True only for instances built by load() from a readable settings.json.
    # A bare Settings() holds every field at its dataclass default, so saving
    # one wholesale replaces the user's real settings with defaults — the
    # 2026-09-17 reset. save() uses this flag to keep the stored values
    # instead (see _preserve_stored_values).
    _loaded_from_disk: bool = field(default=False, init=False, repr=False)

    def dismiss_last_death(self, marker: float) -> None:
        """Dismiss the corpse at that wipe marker (in memory, both surfaces).

        A NEW death is a bigger marker, so it is not dismissed by this and
        comes back as a fresh row and skull.
        """
        self._last_death_dismissed_m = float(marker)

    def last_death_dismissed(self, marker: float) -> bool:
        """Was the corpse at `marker` right-clicked away? The Entity HUD's
        LAST DEATH row and the minimap's skull share this one answer.

        Exact match, not `<=`: the wipe marker can restart with a fresh
        process, and a dismissal must never swallow a LATER, smaller death.
        """
        gone = self._last_death_dismissed_m
        return gone is not None and abs(marker - float(gone)) < 1e-6

    @property
    def companion_hidden_units(self) -> list[str]:
        return sorted(set(self.pet_hidden_units + self.mount_hidden_units + self.glider_hidden_units))

    @companion_hidden_units.setter
    def companion_hidden_units(self, val: list[str]) -> None:
        p_list, m_list, g_list = [], [], []
        for u in (val or []):
            cat = _categorize_companion(u)
            if cat == "mounts": m_list.append(u)
            elif cat == "gliders": g_list.append(u)
            else: p_list.append(u)
        self.pet_hidden_units = sorted(set(p_list))
        self.mount_hidden_units = sorted(set(m_list))
        self.glider_hidden_units = sorted(set(g_list))

    def __getattr__(self, name: str):
        if name in _PROP_MAP:
            target_list, key = _PROP_MAP[name]
            return key in getattr(self, target_list, [])
        if name in _DICT_PROPS:
            target_dict, key, default_val = _DICT_PROPS[name]
            d = getattr(self, target_dict, None)
            raw = d.get(key, default_val) if isinstance(d, dict) else default_val
            try:
                return max(1, min(20, int(raw)))
            except (TypeError, ValueError):
                return default_val
        raise AttributeError(f"'Settings' object has no attribute '{name}'")

    def __setattr__(self, name: str, value):
        if name in _PROP_MAP:
            target_list, key = _PROP_MAP[name]
            lst = getattr(self, target_list, None)
            if lst is None:
                lst = []
                super().__setattr__(target_list, lst)
            s = set(lst)
            (s.add if bool(value) else s.discard)(key)
            super().__setattr__(target_list, sorted(s))
            return
        if name in _DICT_PROPS:
            target_dict, key, default_val = _DICT_PROPS[name]
            d = getattr(self, target_dict, None)
            if not isinstance(d, dict):
                d = {}
                super().__setattr__(target_dict, d)
            try:
                value = max(1, min(20, int(value)))
            except (TypeError, ValueError):
                value = default_val
            d[key] = value
            return
        super().__setattr__(name, value)

    def __post_init__(self):
        # Runtime-only cache of loaded profile progress lists
        self._profile_progress: dict[str, dict] = {}
        # (mtime_ns, size) of each progress file as last read/written by
        # this process: the cheap "did anyone else change it" check that
        # lets saves use the memory copy safely (see config/profiles.py).
        self._profile_stamps: dict[str, tuple] = {}
        # Last trusted copy per profile (deep copy of the cached dict at
        # each stamp remember): save_profile_data diffs against this so a
        # second copy's rows never read as this copy's deletions.
        self._profile_baselines: dict[str, dict] = {}
        # Deferred batch writes: {profile: [deadline, hold_cap]} for every
        # unflushed profile change - see _ProfileAccessors in
        # config/profiles.py (bursts land in one database write).
        self._profile_dirty: dict[str, list] = {}
        self._saved_sig: str | None = None

    @classmethod
    def load(cls) -> "Settings":
        p = _settings_path()
        existed = p.exists()
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            load_detail = "ok"
        except (OSError, json.JSONDecodeError):
            # A corrupt/unreadable file must never be silently overwritten by
            # the next save(): move it aside so it survives for recovery.
            backup_corrupt(p)
            data = {}
            load_detail = "missing" if not existed else "corrupt-kept-as-bak"
        known = {f.name for f in fields(cls)}
        inst = cls(**{k: v for k, v in data.items() if k in known})
        # Only a successful read counts as "this instance owns what is on
        # disk". A missing/corrupt file was moved aside by backup_corrupt,
        # so there is nothing left to protect and defaults may be written.
        inst._loaded_from_disk = load_detail == "ok"

        # Row markers replaced the old `hud_turn_cues` boolean (one switch
        # that only silenced the «/» cue and left its slot in the row). A file
        # that saved it loads into the mode it meant: ON drew the cue and the
        # ▲/▼ column, OFF only the distance, so OFF loads as Distance.
        # Anything else unknown is clamped, so a retired or newer token never
        # reaches a row.
        try:
            if "hud_row_markers" not in data and "hud_turn_cues" in data:
                inst.hud_row_markers = ("Distance + Height"
                                        if data["hud_turn_cues"]
                                        else "Distance")
            inst.hud_row_markers = normalize_row_markers(inst.hud_row_markers)
        except Exception:
            pass

        # Removed settings, stripped rather than left as flags that read as if a
        # feature still existed: "auto" (the Auto Detect master switch),
        # "auto_rearm" (the Re-arm toggle — re-arm is always on), "dummy_show"
        # (showing the HUD at a training dummy) and `hotkeys` (the global bindings).
        # The run timer is automatic now, it only shows inside an instance, and the
        # app binds no keys at all.
        try:
            stale = {"auto", "auto_rearm", "dummy_show"}
            opts = [k for k in inst.speedrun_options if k not in stale]
            if opts != inst.speedrun_options:
                inst.speedrun_options = opts
        except Exception:
            pass
        try:
            if inst.hotkeys:
                inst.hotkeys = {}
        except Exception:
            pass
        try:
            # The NPC directory's rail has one family selected at a time and
            # names every option for what it turns ON, so two old flags must not
            # survive a load: `haydn_only` (its `Only Haydn` toggle is the Haydn
            # family button now) and `hide_debug` (its replacement `show_debug`
            # has the opposite polarity, so a file that said "hide" must not
            # arrive with the dev rows showing).
            stale = {"haydn_only", "hide_debug"}
            opts = [k for k in inst.codex_npc_options if k not in stale]
            if opts != inst.codex_npc_options:
                inst.codex_npc_options = opts
        except Exception:
            pass

        # A proxy name that no longer ships must not survive a load as if it
        # were a choice: version.dll stopped shipping 2026-09-24 (code stays
        # ready in GameFiles/Farever/hooks; it is just not packed or offered).
        # Left alone, the saved name would silently fall back in the picker
        # (which clamps an unknown name to index 0) while the Install/Remove
        # paths kept honouring it - the UI would say dinput8.dll while the
        # installer kept copying version.dll. The shipped registry is the
        # source of truth, imported lazily: the config layer must not import the
        # core layer at module import time (a frozen-app import cycle).
        # The update check is a MODE now, not a boolean: a stored `true`/`false`
        # (or a token from a newer build, or a hand-edit) loads into the mode it
        # means rather than sitting in the field as something no reader
        # understands. Lazy import, like the proxy clamp below, because the
        # config layer must not import core at module import time.
        try:
            from ..core.updater import normalize_update_check
            inst.check_updates = normalize_update_check(inst.check_updates)
        except Exception:
            pass

        try:
            from ..core.pe_imports import PROXY_DLL_NAMES, PROXY_RECOMMENDED
            if inst.dps_proxy_dll not in PROXY_DLL_NAMES:
                inst.dps_proxy_dll = PROXY_RECOMMENDED
        except Exception:
            pass

        # Open-overlay hygiene strips unknown or removed overlay keys so a
        # stale settings entry cannot resurrect a window.
        try:
            known_overlays = {"entity", "map", "dungeon", "speedrun", "dps",
                              "dummy", "pve_flag_run", "pve_flag_run_map"}
            cleaned = [k for k in inst.open_overlays if k in known_overlays]
            if cleaned != inst.open_overlays:
                inst.open_overlays = cleaned
        except Exception:
            pass


        # Load collection data from collection.json (separate from settings.json)
        coll_path = _collection_path()
        coll_read_ok = False
        if coll_path.exists():
            try:
                coll_data = json.loads(coll_path.read_text(encoding="utf-8"))
                if isinstance(coll_data, dict):
                    inst.pet_hidden_units = coll_data.get("pets", [])
                    inst.mount_hidden_units = coll_data.get("mounts", [])
                    inst.glider_hidden_units = coll_data.get("gliders", [])
                    coll_read_ok = True
            except (OSError, json.JSONDecodeError):
                # preserve a corrupt file instead of clobbering it on save
                backup_corrupt(coll_path)
        if not coll_read_ok:
            # collection.json is MISSING or CORRUPT — never start with empty
            # lists: the very first save() would rewrite an empty file and
            # the wipe would stick (the load-empty -> save-empty loop that
            # made losses recur). Self-heal from the newest master backup
            # when it holds companion data. A valid-but-empty file (user
            # legitimately unhid everything) reads OK and is never touched.
            _restore_collection_from_backup(inst)

        # Migrate the old no-profile fallback file: hidden mobs toggled while
        # no character was attached used to live in progress_default.json.
        # Fold them into the global settings list and remove the file —
        # profile data is per-character only, collection is global.
        try:
            def_path = config_dir() / "progress_default.json"
            if def_path.exists():
                def_data = json.loads(def_path.read_text(encoding="utf-8"))
                merged = sorted(set(inst.entity_hidden_units)
                                | set(def_data.get("entity_hidden_units", [])))
                if merged != inst.entity_hidden_units:
                    inst.entity_hidden_units = merged
                inst.save()          # persist before deleting so nothing is lost
                def_path.unlink()
        except (OSError, json.JSONDecodeError):
            pass
        # Migrate per-character speedrun kill logs into the shared
        # cross-character history (speedrun_history.json). One source of
        # truth; PBs stay per-character. Once per data folder — Settings.load
        # is on the hot path and must not rescan every call.
        try:
            _migrate_speedrun_history(inst)
        except Exception:
            pass
        # Delete the Run Timer's sub-second records (the 00:00 boss-split bug)
        # from every profile file and the shared kill log. Once per data
        # folder; the floor is enforced on every write from here on.
        try:
            _purge_nonsense_pbs(inst)
        except Exception:
            pass
        # Baseline fingerprint = cleaned state as it stands right after load,
        # so an unchanged session never rewrites settings.json on its first
        # save() (the migration above may already have written).
        try:
            inst._saved_sig = json.dumps(inst._serialized_settings(),
                                         sort_keys=True, ensure_ascii=False)
        except Exception:
            inst._saved_sig = None
        # Audit only abnormal loads (missing/corrupt file): the hot path
        # (Settings.load() per hero-name lookup) must stay a pure read with
        # zero log I/O, while a fallback-to-defaults is exactly the event a
        # reset investigation needs to see.
        if load_detail != "ok":
            audit_settings_event("load", inst, load_detail)
        return inst

    def save_collection(self) -> None:
        """Write the in-memory companion lists to collection.json.

        Used by the backup self-heal to persist recovered state; companion
        toggles use a disk-merged write instead of this wholesale dump.
        """
        try:
            data = {
                "pets": sorted(set(self.pet_hidden_units)),
                "mounts": sorted(set(self.mount_hidden_units)),
                "gliders": sorted(set(self.glider_hidden_units))
            }
            # Wipe guard: an all-empty dump must never clobber a populated
            # collection.json (the only live copy), no matter the caller.
            if not any(data.values()):
                existing = {}
                cp = _collection_path()
                if cp.exists():
                    try:
                        existing = json.loads(cp.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        existing = {}
                if any(existing.get(k, []) for k in ("pets", "mounts", "gliders")):
                    return
            atomic_write_json(_collection_path(), data, compact_lists=True)
        except OSError:
            pass

    def _preserve_stored_values(self, serialized: dict) -> dict:
        """Keep stored settings this instance has no value of its own for.

        Two cases, both of which silently reset the user's settings before:

        1. **An instance that never loaded from disk** (a bare `Settings()`) —
           every field is at its dataclass default, so a wholesale save
           replaces the real file with defaults. On 2026-09-17 a test built a
           real `ControlPanel(Settings())`; the Settings page's own `_set()`
           then saved, and the live settings.json was left differing from
           fresh defaults in exactly one key (`farever_game_dir`). Where the
           file holds a non-default value and this instance is still at its
           default, the value on disk wins; anything this instance actually
           set is left alone.
        2. **Empty geometry** — overlay positions are only populated once an
           overlay restores or is dragged, and the first save of a session
           fires from the startup tracking clear. A session that has not
           placed an overlay yet must not delete the stored positions (that
           is an overlay jumping back to its default corner).

        Reads the file only when one of those can apply, and never raises:
        an unreadable file simply means nothing to preserve.
        """
        try:
            on_disk = json.loads(_settings_path().read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return serialized
        if not isinstance(on_disk, dict):
            return serialized
        merged = dict(serialized)
        if not self._loaded_from_disk:
            # Overlay INTENT is not a preference to merge field-by-field, so
            # the per-field loop below cannot see it: a stray instance's
            # `open_overlays` is whatever it opened and closed, never a
            # default, so the "still at default" test never fires and its
            # junk list wins (2026-09-19: a stray defaults save wrote `open=[]`
            # over a five-overlay list and the HUDs stopped restoring).
            #
            # Narrow on purpose: only the FIRST save of an instance that never
            # owned this file. Once it has saved, the file is its own and a
            # later save legitimately reflects its own intent — gating every
            # save instead would freeze the list for a first-run instance that
            # creates the file and then closes an overlay.
            if self._saved_sig is None:
                for intent in ("open_overlays", "geometry"):
                    stored_intent = on_disk.get(intent)
                    if stored_intent:
                        merged[intent] = stored_intent
            for f in fields(self):
                name = f.name
                if name.startswith("_") or name not in on_disk:
                    continue
                if f.default is not MISSING:
                    default = f.default
                elif f.default_factory is not MISSING:  # type: ignore[misc]
                    default = f.default_factory()        # type: ignore[misc]
                else:
                    continue
                if getattr(self, name, None) == default and on_disk[name] != default:
                    merged[name] = on_disk[name]
        stored_geo = on_disk.get("geometry")
        if not merged.get("geometry") and isinstance(stored_geo, dict) and stored_geo:
            merged["geometry"] = stored_geo
        return merged

    def save(self) -> None:
        """Persist settings.json ONLY when something actually changed.

        The cleaned in-memory state is fingerprinted against the last written
        state; unchanged saves (overlay timers, drag events, repeated UI
        refreshes) skip the disk write entirely.

        collection.json is deliberately NEVER written here. Companion hidden
        state persists only through toggle_companion_hidden(), which applies
        a disk-merged read-modify-write — so a settings save can never
        rewrite — or wipe — the collection from an in-memory copy.
        """
        serialized = self._serialized_settings()
        if not self._loaded_from_disk or not serialized.get("geometry"):
            # Rare paths only: a defaults instance, or one that has not
            # populated any overlay position yet.
            serialized = self._preserve_stored_values(serialized)
        sig = json.dumps(serialized, sort_keys=True, ensure_ascii=False)
        if sig == self._saved_sig:
            return                       # nothing changed — no disk write
        try:
            atomic_write_json(_settings_path(),
                              _group_settings_keys(serialized),
                              compact_lists=True)
        except OSError:
            return                       # keep the old sig so we retry later
        self._saved_sig = sig
        audit_settings_event("save", self,
                             "" if self._loaded_from_disk else "defaults-instance")

    def _serialized_settings(self) -> dict:
        """Current settings as a cleaned dict (drops runtime/legacy keys).

        Pure: does not mutate the instance, safe to call for fingerprinting.
        """
        serialized = {k: v for k, v in asdict(self).items()
                      if not k.startswith("_")}
        # Clean up server_pings if it was ever set as a dict
        if isinstance(self.server_pings, dict):
            serialized["server_pings"] = [k for k, v in self.server_pings.items() if v]
        # Keep settings.json clean by removing collection lists and per-character profile caches
        serialized.pop("pet_hidden_units", None)
        serialized.pop("mount_hidden_units", None)
        serialized.pop("glider_hidden_units", None)
        serialized.pop("companion_hidden_units", None)
        serialized.pop("dps_best", None)
        serialized.pop("dps_baseline", None)
        serialized.pop("dps_best_dummy", None)
        serialized.pop("speedrun_best", None)
        serialized.pop("speedrun_boss_best", None)
        serialized.pop("speedrun_history", None)
        serialized.pop("poi_done", None)
        serialized.pop("poi_tracked", None)
        serialized.pop("chest_orb_groups", None)
        serialized.pop("dungeon_orb_done", None)
        serialized.pop("entity_hidden_units", None)
        if not serialized.get("speedrun_corunners"):
            serialized.pop("speedrun_corunners", None)
        if not serialized.get("server_custom_hosts"):
            serialized.pop("server_custom_hosts", None)
        if not serialized.get("geometry"):
            serialized.pop("geometry", None)
        # Runtime tracking state is in-memory only — never persist to disk
        serialized.pop("track_kind", None)
        serialized.pop("track_id", None)
        # Remove empty strings/lists that don't need to be persisted when empty
        for k in ("show_companions_debug",
                  "dmg_display_type", "dmg_result_type"):
            if not serialized.get(k):
                serialized.pop(k, None)
        for k in ("combat_options", "disabled_pages", "layer_links", "server_pings"):
            if not serialized.get(k):
                serialized.pop(k, None)
        return serialized

