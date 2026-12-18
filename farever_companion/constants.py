"""Single source of truth for App Globals, Calibration, and Engine Offsets.

Every magic number lives here exactly once so a concept has one name and one
value. Includes HashLink memory offsets, UI/Minimap calibration, and global
feature flags.
"""
from __future__ import annotations

# --- Branding & Versioning -------------------------------------------------
VERSION = "0.4.3"
APP_NAME = "FareverMod"


# --- HashLink runtime object model -----------------------------------------
# instance[+0] -> hl_type*; hl_type[+0]=kind(i32); hl_type[+8] -> hl_type_obj*.
HOBJ = 11            # hl_type kind: object
HSTRUCT = 21         # hl_type kind: struct
USER_MIN = 0x10000           # plausible user-space pointer range (is_ptr guard)
USER_MAX = 0x7FFFFFFFFFFF

# hl_type_obj fields
TO_NAME = 0x10       # -> name (uchar*, UTF-16LE, null-terminated)
TO_SUPER = 0x18      # -> super (hl_type*)
TO_FIELDS = 0x20     # -> fields (hl_obj_field[])
TO_GLOBALVAL = 0x38  # -> &globals_data slot (the type's static $Class object)
TO_RUNTIME = 0x48    # -> hl_runtime_obj* (rt; computed lazily by the HL runtime)
FIELD_STRIDE = 0x18  # sizeof(hl_obj_field) on 64-bit

# hl_runtime_obj (the type's resolved layout): used to look up a field's byte
# offset by name. fields_indexes[i] is the offset of the i-th field in global
# (super-first) order, so own fields are the last `hl_type_obj.nfields` entries.
# nfields(@0x08) and size(@0x10) are stable, but the fields_indexes pointer slot
# moved between builds (seen at 0x28, not the upstream 0x20), so it's auto-detected
# from these candidates: the right slot points at an int[nfields] array that starts
# at HL_WSIZE (8) and strictly ascends. Confirmed live 2026-06-04 (slot 0x28).
RT_NFIELDS = 0x08        # total field count incl. inherited (i32)
RT_SIZE = 0x10           # instance size in bytes (i32; sanity-bounds an offset)
RT_FI_CANDIDATES = (0x28, 0x20, 0x30, 0x18, 0x38)  # fields_indexes slot, tried in order
HL_WSIZE = 8             # word size; first field sits right after the hl_type* at 0

# ArrayObj[+8]=length(i32); ArrayObj[+0x10] -> NativeArray
NA_SIZE_OFF = 0x10   # NativeArray size (i32)
NA_DATA_OFF = 0x18   # NativeArray data (8B object pointers)

# --- Combat Bridge HashLink Function Indexes (functions_ptrs[]) ----------
# In HashLink VM bytecode, every method call is dispatched through functions_ptrs[findex].
# These findexes are resolved from hlboot.dat analysis and hooked by dps_bridge.
HL_FINDEX_INFLICT_DAMAGE = 13072     # ent.Unit.onInflictDamage(dealer, dr)
HL_FINDEX_PLAY_HIT_HEAL_FX = 12951   # ent.Unit.playHitHealFX(target, hitData)
HL_FINDEX_SET_HEALTH = 20682        # ent.UnitAttributes.set_health(val)
# st.Player.notifyUnitKilled__impl(this : st.Player, unitId : String) — a
# client-side per-death notification carrying ONLY the killed unit's id
# (no killer / no DamageResult), which confirms a boss defeat host-side by uid.
#
# NOT the bridge's kill witness any more (2026-09-30): it armed with full OKs
# and never fired once across a session that really produced a kill, while
# ent.Foe.onDie fired in the same millisecond. The death hook now reads the
# dying unit's own id and sends the identical uid-only payload. Kept as the
# documented findex for this function; nothing reads it.
HL_FINDEX_NOTIFY_KILLED = 46193      # st.Player.notifyUnitKilled__impl(this, unitId)

# The game-side name per armed findex: the DLL reports the method it armed
# (`onInflictDamage findex 4932 -> OK`) but never the type it belongs to, and
# the companion speaks the type-qualified name in its "damage pipeline live"
# Activity Log line (core/dps_bridge.BridgeSource). Deliberately NOT a mirror of
# the hooks manifest: a findex the DLL arms that is unknown here is still named
# by its own wire text, never by a guess from this table.
HL_FINDEX_NAMES = {
    HL_FINDEX_INFLICT_DAMAGE: "ent.Unit.onInflictDamage",
    HL_FINDEX_PLAY_HIT_HEAL_FX: "ent.Unit.playHitHealFX",
    HL_FINDEX_SET_HEALTH: "ent.UnitAttributes.set_health",
}

# Static anchors in fmt.hdll to locate functions_ptrs table
HL_ANCHOR_JPG_DECODE = 52194        # fmt_jpg_decode
HL_ANCHOR_PNG_DECODE = 52195        # fmt_png_decode
HL_ANCHOR_INFLATE_INIT = 52198      # fmt_inflate_init
HL_ANCHOR_INFLATE_BUF = 52199       # fmt_inflate_buffer

# --- GameObject / unit layout ----------------------------------------------
# ent.Hero / ent.Foe / ent.interactible.* share the ent.GameObject layout, so
# the same offsets read the player, enemies and interactibles.
OFF_GAMELAYER = 0x70
OFF_OWNER = 0x4e0             # ent.GameObject -> owner (ptr)
OFF_POS = 0xb0               # ent.GameObject -> world pos (f64[3])
OFF_HEADING = 0xc8           # ent.GameObject -> rotationZ (f64)
OFF_UNITID = 0x258           # ent.GameObject -> unitId (String); the game's
                              # own type declares the field as `kind`
# NOTE: the native combat bridge resolves unit names inside the game and sends
# only the string, from THIS SAME slot (OFF_UNITID in
# GameFiles/Farever/hooks/hook/bridge_core.h). Keep the two in step, and treat a
# disagreement as a defect: on 2026-10-01 the bridge read a skills list at a
# neighbouring slot, so every fight it archived that day was named "Enemy" while
# this reader resolved the same units' ids perfectly. tests/test_native_hook_core.py
# now fails when the two values differ, and the bridge counts its own misses on
# the wire (heartbeat `unnamed`), which is the live signal that this slot moved.
OFF_UATTR = 0x3e0            # ent.GameObject -> attributes (ptr)
OFF_LEVEL_UNIT = 0x3e8       # ent.GameObject -> level (i32)
UNIT_BLOCK = 0x530

# st.GameLayer arrays
OFF_UNITS_ARR = 0x150
OFF_ELEMS_ARR = 0x148
# st.GameLayer.entities: world entities incl. activity objects placed outside
# mainActivity (live 2026-12-18: Z4_Event / Snowflakes Realms holds
# `st.activity.Snowball` here while mainActivity is null). Reflected as
# "entities" first in Scene, this constant is the fallback.
OFF_ENTITIES_ARR = 0x138
OFF_WORLDEVENTS_ARR = 0x120
OFF_MAIN_ACTIVITY = 0xf0
OFF_CONFIG = 0xd0
# st.event.WorldEvents -> currentEvents (hxbit.ArrayProxyData of live events).
# The rift-zone read walks it through the SHARED proxy unwrap (inspect), so this
# only names the slot; the array hop and the NativeArray layout are constants in
# their own right (OFF_STATUS_PROXY_ARRAY, NA_SIZE_OFF, NA_DATA_OFF).
OFF_WORLDEVENTS_CURRENT = 0x98
# A live event's own zone-name String, tried in order. A list because the field
# moved with the event classes and no single slot is authoritative.
OFF_WORLDEVENTS_NAME_SLOTS = (0x100, 0xF4, 0xEC, 0xB0)

# ent.Hero specific fields
# NOTE: the ent.Hero -> st.Player slot DRIFTS between builds. As of the
# 2026-08-24 diag (target_20260824_000021.log): field_offset("ownerPlayer")
# = 0x10 and field_offset("player") = 0x4C0 both hold a live st.Player while
# this legacy fixed 0x498 holds garbage. Resolve via reflection with runtime
# class verification (LiveModel.player_name / _hero_player_ptr) - never trust
# a single hardcoded offset.
# ent.Hero -> st.Player. 0x10 is the live value: field_offset("ownerPlayer")
# returns 0x10 and it holds a live st.Player (2026-08-24 diag, re-proved
# 2026-10-01). It used to be 0x498 here, kept out of CALIBRATION_MAP because
# the scan "returned 0x10" - which was read as a wrong answer rather than the
# right one, so a known-good slot sat next to a known-bad one for weeks.
# The bridge read 0x10 throughout and named every hit correctly.
OFF_HERO_OWNERPLAYER = 0x10
# ent.Hero -> st.Player, the other candidate. Both can hold a live st.Player on
# a given build; the bridge tries each in turn and accepts the first that does.
OFF_HERO_PLAYER = 0x4e0
# The pre-0x4e0 address, kept so a bridge built against an older game still
# finds the pointer. Never preferred when 0x4e0 works.
OFF_HERO_PLAYER_LEGACY = 0x4d8
# ent.Hero -> name (String).
OFF_HERO_NAME = 0x520
OFF_HERO_ISCOMBAT = 0x2b0
# Game-authoritative combat fields on ent.Unit (ent.Hero inherits them).
# These DRIFT between builds (v0.5.5 moved the block +8: isInCombat 680,
# combatStartTime 696), so the reader (PlayerLocator.combat_state) resolves
# them by field name via reflection FIRST and uses these constants only as a
# fallback. Values below follow the 2026-08-24 calibration (isInCombat at
# 0x2B0); field spacing is stable across observed builds: isInCombat (1B,
# padded) +16 -> combatStartTime (f64) +8 -> combatEndTime (f64) +8 ->
# lastCombatSkillEnd (f64) +8 -> combatId (i32).
OFF_HERO_COMBAT_START = 0x2c0  # ent.Unit.combatStartTime (f64, engine seconds)
OFF_HERO_COMBAT_END = 0x2c8    # ent.Unit.combatEndTime (f64, engine seconds)
OFF_HERO_COMBAT_ID = 0x2d8     # ent.Unit.combatId (i32, monotonic fight id)
OFF_FOE_OWNER = 0x78          # ent.Foe/pet -> owner (Hero/Player) - FIXED: DO NOT CALIBRATE


# st.GameLayer.config -> st.player.InstanceLobby {activityId:String, difficulty:I32}.
# The GameLayer.config slot drifted (0xCC current, 0xD0/0xC8 on older builds) and
# the InstanceLobby layout replaced the old st.Config (boxed difficulty @ +0x08,
# mapId @ +0x10).  The reader discovers the config slot by field name "config"
# first; these constants are only the calibrated fallback and the candidate lists
# scanned when reflection is off.
#
# LIVE 2026-09-20 (dmode probe, all three modes, log dmode_20260920_222855):
#   * the reflected `config` slot points at a NON-config object (class reads
#     empty) and 0xCC is a null slot — the value-validated SCAN is the working
#     resolver (scene._config now remembers its last hit, so reads stay stable);
#   * difficulty is the BOXED Null<Int> at config+0x08: 0=Normal, 1=Veteran,
#     2=Heroic (the app's token for rung 1 is "hard")
#     (the "plain I32 @ 0xC4" claim is DEAD: reads 507/32766);
#   * the config SLOT itself is not stable (scan hit 0x7f0/0x568/0x430 per
#     zone) — never pin a single constant for it, the scan + memory handles it;
#   * activityId String @ 0xAC confirmed ('R1_POI_Boss_Ratsar', 'World/W1_Siagarta').
OFF_CONFIG_DIFFICULTY = 0x08  # st.Config/InstanceLobby -> difficulty (boxed Null<Int>; 0/1/2 = Normal/Veteran/Heroic)
OFF_CONFIG_MAPID = 0x10       # legacy st.Config -> mapId String
OFF_RIFT_BOOL = 0xf8          # st.GameLayer.isRift (bool)
# OFF_TIME_SERVERNOW = 0x9b     # serverNow timestamp offset (FIXME: Scanner failed)
OFF_WORLD_MAPID = 0xb8        # st.GameLayer.serverName / world map id
OFF_BOX_VALUE = 0x08          # boxed Null<Int> -> i32 value
OFF_LAST_HEROIC = 0x198  # st.GameLayer.lastHeroic (live-verified 2026-09-20, dmode probe: 0x188 reads garbage, reflection resolves lastHeroic@0x190; reads 01 during a HEROIC run, 00 in Normal/Veteran)
CONFIG_SCAN_BYTES = 0x800     # how far into GameLayer to hunt the config pointer

OFF_CONFIG_CANDIDATES = [0xcc, 0xc8, 0xd0]  # ALL DEAD on 2026-09-20 (null / TimeState / garbage) — kept as fallbacks; the validated scan resolves
OFF_CONFIG_MAPID_CANDIDATES = [0xac, 0xb0, 0x10]  # 0xAC = InstanceLobby.activityId (live-confirmed 2026-09-20)
OFF_CONFIG_DIFF_CANDIDATES = [0xc4, 0x08, 0x164]  # 0x08 = difficulty (boxed, 0/1/2, live-confirmed); the 0xC4 plain-I32 claim is DEAD on this build

# --- Native bridge layout (the DLL's own copies) --------------------------
# hook/bridge_core.h reads these, and the build GENERATES its #defines from
# this file (gen_bridge_offsets.py -> hook/bridge_offsets.h) so there is one
# number per field rather than a C copy that silently goes stale. Everything
# here moves with a patch, which is the whole reason the calibrator can update
# it: what it cannot SEE, it cannot fix.
#
# st.skill.DamageResult - one instance per hit, the record the damage detour
# is handed. The layout was reflected live 2026-10-01.
OFF_DR_BASESKILL = 0x8        # -> st.skill.BaseSkill
OFF_DR_TARGET = 0x30          # -> ent.Unit
OFF_DR_AFFINITY = 0x38        # -> String: Physical / Magic / Raw / Water / ...
OFF_DR_AMOUNT = 0x58          # f64
OFF_DR_HITCOUNT = 0x60        # i32 (aligned layout, 2026-12-04 dump)
OFF_DR_KILL = 0x70            # bool
OFF_DR_CRITICAL = 0x71        # bool
#
# The ALIGNED layout above (HashLink lays a Bool in ONE byte, so pointers and
# F64 are 8-aligned) is the only layout these values come from. Whole struct:
#
#   skill 0x08 (BaseSkill*)   serverSource 0x20   weakSource 0x28
#   target 0x30 (GameObject*)   affinity 0x38 (String*)   effect 0x40 (I32)
#   blocker 0x48 (String*)   stepIdx 0x50   _amount 0x58 (F64)
#   _hitCount 0x60 (I32)   _block 0x68 (F64)   _kill 0x70 (Bool)
#   _critical 0x71 (Bool)   _threatMultiplier 0x78 (F64)   log 0x80
#   ctx 0x88 (SkillContext*)   instigator 0x90 (GameObject*)
#
# Where it comes from, since the obvious source turned out to be wrong:
#
# * dps_metadata.json was regenerated 2026-12-04 from the INSTALLED hlboot.dat
#   (sha256 f197d9e1..., the parse the findex manifest is generated from),
#   and lists exactly these numbers. gen_bridge_offsets.py --gate keeps this
#   file, that dump and bridge_offsets.h in step.
# * live reflection on 2026-10-01 resolved _amount at 0x58.
# * the 2026-12-04 patch appended `log` (before ctx) and `instigator` (last):
#   nothing before _amount moved, so these values describe the installed build.
#
# The 2026-08-04 numbers (Hlboot Decompiled/data/classes.json: _amount 0x50,
# _hitCount 0x58, _block 0x5c, _kill 0x64, _critical 0x68) are NOT a layout
# of this struct. That folder's own extractor lays fields out PACKED with
# Bool = 4 and no alignment, and a packed derivation reproduces that file
# byte for byte. That agreement says the derivation reproduces the old tool's
# rule - it says nothing about the game, whose Bool is one byte wide. An
# earlier note here claimed that agreement PROVED the packed numbers were the
# game's layout; it does not, and do not cite it as evidence again.
#
# Also settled 2026-12-04: the offsets were never what kept damage at zero.
# ent.Unit.onInflictDamage (findex 13001) has ZERO callers in the installed
# hlboot, and neither does ent.Foe.onReceiveDamage (20076) - the damage detour
# is never invoked, so no DamageResult is ever handed to it. The hit path is
# ent.Unit.clientReceiveHit -> ent.Unit.playHitHealFX (findex 12882), whose
# st.skill.HitData carries amount 0x20, skill 0x08, target 0xb8, kill 0xd0,
# affinity 0xd8 and the DamageResult at 0x100. A meter that reads damage from
# onInflictDamage reads a function the game does not call, whatever offsets
# it uses.
#
# Do not hand-edit these values to guess at a patch: reflect them live
# (scratch/reflect_dr_offsets.py prints the game's own field offsets), or
# re-run FareverPal/ai/workspace/dps_fix/regenerate_dps_metadata.py (aligned
# rule) and check DamageResult against it. Values here feed
# gen_bridge_offsets.py -> bridge_offsets.h.

# st.skill.BaseSkill - how a hit that has no live dealer still gets credited.
#
# ownerPlayer is a st.Player*, NOT a hero: the hero is that player's own
# st.Player.hero field, so the two offsets below must be used as a pair.
# Live 2026-12-04: owner (0x148) came back empty for the player's own skills,
# so every hit was dropped as `src: 'Enemy'` and the meter showed rows with
# no damage - ownerPlayer + hero is what resolves the caster.
OFF_BASESKILL_OWNER_PL = 0x10  # -> st.Player, the skill's player (re-derived)
OFF_BASESKILL_KIND = 0xb8      # -> String, the skill name sent on the wire
# Live-verified 2026-12-04: the caster hero sits at 0x150, one pointer
# past the packed layout's 0x148 (which holds a non-hero object) - so the
# packed walk alone credited nobody and every outgoing hit was dropped.
OFF_BASESKILL_OWNER = 0x150    # -> ent.GameObject, the skill's owner unit

# st.Player.hero -> ent.Hero, the unit that player controls. A skill's
# caster is BaseSkill.ownerPlayer + OFF_PLAYER_HERO (see the note above).
OFF_PLAYER_HERO = 0x160

# st.skill.HitData, and the health field on ent.UnitAttributes (the set_health
# hook reads it to decide a death).
OFF_HITDATA_BASESKILL = 0x8
# st.skill.HitData - handed to ent.Unit.playHitDamage (the DAMAGE branch
# of ent.Unit.clientReceiveHit, src/ent/Unit.hx:934) and to
# playHitHealFX (:936). Aligned, from the 2026-12-19 hlboot dump
# (Hlboot Decompiled/data/classes.json): amount 0x20 (F64), skill 0x8
# (BaseSkill*), target 0xb0 (GameObject*), hitCount 0xb8 (I32), kill
# 0xd0 (Bool), affinity 0xd8 (String*), effectKind 0xe0 (I32), result
# 0x100 (st.skill.HitResult enum). The Dec-19 game build moved target
# from 0xb8 -> 0xb0 (0xb8 is hitCount now), so the old value read an
# I32 as a pointer and every healed/hit target fell back to the unit.
# There is NO crit field in HitData - the critical flag lives on the
# DamageResult toDamage() builds - so the bridge sends c=0 rather than
# guessing an offset. Generated into bridge_offsets.h by
# gen_bridge_offsets.py, never hand-edited there.
OFF_HITDATA_AMOUNT = 0x20
OFF_HITDATA_TARGET = 0xb0
OFF_HITDATA_KILL = 0xd0
OFF_HITDATA_AFFINITY = 0xd8
OFF_HITDATA_EFFECT_KIND = 0xe0
# ent.UnitAttributes.health (f64). The Dec-19 game build moved it 0xf0 ->
# 0x48 (72); the old 0xf0 read past the 208-byte struct, so unit_health()
# returned garbage and every hit measured a 0 HP drop -> 0.0 dmg.
OFF_UA_HEALTH = 0x48
# ent.Unit/ent.Hero -> ent.UnitAttributes, whose health is OFF_UA_HEALTH.
# The bridge reads a hit's HP across the game's own damage branch: the drop
# IS the damage, because HitData.amount is only a modifier bundle.
OFF_UNIT_ATTR = 0x3e0

# HashLink String: a pointer to UTF-16 data plus its byte length.
OFF_STRING_BYTES = 0x8
OFF_STRING_LENGTH = 0x10

# interactible element fields
# 2026-09-18 drift audit (see ELEM_*_FIELDS in core/scene.py): OFF_ELEMID /
# OFF_ELEMSTATE / OFF_ELEM_FX all sit on ent.Element's layout and ALL drift
# together (OFF_ELEM_FX drifted in the 2026-09-18 patch and its garbage reads
# broke orb auto-marking). The scene now reflects each field per concrete type
# and keeps these values as the calibrated fallback — they are patched by the
# calibrator via CALIBRATION_MAP below.
OFF_ELEMID = 0x270
OFF_ELEMSTATE = 0x2a8
OFF_ELEM_FX = 0x2b8

# --- ent.interactible.LootDrop (dropped loot; confirmed live 2026-08-23) ----
# LootDrop extends ent.Interactible (NOT ent.Element) with its own fields:
# item@0x290 (st.Item*), count@0x298, players@0x2a0. All shifted +0x20 in the
# 2026-09-11 patch (were 0x270/0x278/0x280). DIFFERENT class layout from
# ent.Element -> drifts independently; loot_drops reflects per type and uses
# these as fallback (LOOT_*_FIELDS in core/scene.py).
OFF_LOOT_ITEM = 0x270         # LootDrop -> st.Item (ptr)
OFF_LOOT_COUNT = 0x278        # LootDrop -> stack count (i32)
OFF_LOOT_PLAYERS = 0x280      # LootDrop -> ArrayObj of players allowed to loot
OFF_ITEM_KIND = 0x78          # st.Item -> kind String (item id, 'MoteOfChaos')
                              # (moved 0x70 -> 0x78 in 2026-09-11 patch: dbStatePlayer inserted at 0x70)
                              # Reflected first (ITEM_KIND_FIELDS); constant is the fallback.

# --- foe aggro/target (CONFIRMED live 2026-08-23 rift, scan_160945.log) ----
# foe -> obj @ +0x2E8 -> hero @ +0x10 flipped Priest -> Warrior -> Mage with
# the probe's '*' TARGET CHANGED marker while other candidate paths stayed
# static — this IS the current-target field. Re-confirmed live 2026-08-24
# (target_20260824_000021.log): flips tracked a full rift fight.
OFF_FOE_TARGET_OBJ = 0x2E8    # foe -> aggro obj (ptr)
OFF_FOE_TARGET_HERO = 0x10    # aggro obj -> hated ent.hero (ptr)
OFF_FOE_TARGET_ALT = 0x50     # secondary aggro-object path seen in probes
OFF_FOE_TARGET_DIRECT = 0x738 # BIG-BOSS subclasses: direct ent.Foe slot ->
                              # hated ent.hero. Confirmed live 2026-08-24
                              # (devaggro_20260824_150659.log): DemonSuperElite_
                              # Fairy held 'Jmeza' here 120 ticks straight
                              # while her 0x2E8 aggro obj stayed empty.
                              # Regular foes are smaller than 0x738, harmless.
OFF_FOE_HATE_LIST = 0x098     # foe sub-object -> sliding THREAT TABLE (every
                              # player who generated hate; offsets drift as
                              # the array reshuffles, seen past 0x3F8)
OFF_FOE_RECENT_HATE = 0x1F0   # foe sub-object -> recent-hate list (the
                              # TrueClone's only live path; bosses populate
                              # it transiently around target swaps)
AGGRO_SWEEP_BYTES = 0x400     # how much of each aggro object to sweep (list
                              # entries slide past the old 0x180)
FOE_TARGET_HOLD_S = 5.0       # never-blank fallback: how long a foe's row
                              # keeps its last confirmed name when the LIVE
                              # read comes up empty (MAIN nulled between
                              # swings); a real retarget shows immediately

# --- DPS runtime result layout -------------------------------------------
# st.skill.DamageResult is an object: fields are relative to the object base.
# These were the PACKED walk (Bool 4, Dyn 16, no alignment), the same layout
# error the bridge had: it read BaseSkill.owner 0x148 and ent.Unit.attr 0x3C4
# where the runtime has 0x150 and 0x3E0. Option 3 therefore read the wrong
# slots. The reader now resolves every one of these fields by NAME from the
# game's own runtime offset table (hl_runtime_obj field indexes), which IS the
# aligned layout - live-verified anchors: UnitAttributes.health 0xF0,
# HitData.target 0xB8, HitData.amount 0x20, BaseSkill.owner 0x150. A field
# reflection cannot resolve now stays unresolved instead of reading a stale
# offset, so these stay None rather than guessing a layout.
# TWO value sets describe two different channels and both live in this file:
#
#   * the DLL/hit channel reads HL_FINDEX_* + the st.skill.HitData offsets
#     (amount 0x20, skill 0x08, target 0xB8, the DamageResult at 0x100);
#   * the memory reader walks a ui.comp.DamageDisplay floaty to its
#     st.skill.DamageResult payload, and reads THESE offsets.
#
# The memory set is the aligned layout regenerated 2026-12-04 from the
# INSTALLED hlboot.dat (the same dump gen_bridge_offsets.py --gate compares
# against). It is not a guess at a layout, so it does not stay None: with
# None the reader has no fallback when reflection cannot locate the type.
OFF_DPS_RESULT_TARGET = 0x30
OFF_DPS_RESULT_AMOUNT = 0x58
OFF_DPS_RESULT_KILL = 0x70
OFF_DPS_RESULT_CRITICAL = 0x71
OFF_DPS_RESULT_SERVER_SOURCE = 0x20
OFF_DPS_RESULT_BASE_SKILL = 0x08
# DamageResult.affinity -> the game's own per-hit damage type (hl String).
# Optional by design: reflection resolves the name on a build that still has
# it, and a renamed/nulled field just leaves hits untagged instead of dropping
# them. Deliberately NOT in the weapon-affinity set (data/items/labels.py) --
# live hits carry Raw/Chaos/mechanic tags that no weapon sheet names.
OFF_DPS_RESULT_AFFINITY = 0x38
OFF_DPS_SKILL_OWNER = 0x150
# st.skill.HitData -> casting skill (heal attribution path in the bridge).
OFF_HITDATA_SKILL = 0x08
# ent.Foe pet attribution (pet hits resolve to owner hero; bridge uses these).
OFF_FOE_SUMMON_OWNER = 0x4f0      # ent.Foe -> summon owner (Hero/GameObject)
OFF_FOE_SUMMON_SKILL = 0x4f8      # ent.Foe -> summon source skill (BaseSkill)
# --- Buffs / statuses (walk hero+OFF_HERO_STATUSES -> proxy+0x28 -> Status) --
OFF_HERO_STATUSES = 0x1f0         # ent.Hero/ent.Unit/ent.Foe -> statuses (hxbit.ArrayProxyData)
OFF_STATUS_PROXY_ARRAY = 0x28     # hxbit.ArrayProxyData -> array (the Status objects); the
                                  # readers try this slot first and then scan the proxy's
                                  # head for any pointer shaped like a HashLink array, so a
                                  # patch that moves the field costs a search, not the buffs
OFF_STATUS_KIND = 0xb8            # st.skill.Status -> kind String (buff id)
OFF_STATUS_STACKS = 0x1d8         # st.skill.Status -> stacks (i32)
OFF_STATUS_DURATION = 0x158       # st.skill.Status -> duration (f64)
OFF_STATUS_ITEM = 0x100           # st.skill.Status -> originItem (st.Item*; real source item)
# --- Equipped gear (walk hero+OFF_HERO_LOADOUT -> ... -> Gear) ---------------
OFF_HERO_LOADOUT = 0x4f0          # ent.Hero -> loadout (st.Loadout)
OFF_LOADOUT_EQUIPMENT = 0x80      # st.Loadout -> equipment (st.Equipment)
OFF_EQUIPMENT_CONTENT = 0x80      # st.Equipment -> content (ArrayObj of st.item.Gear*; index = gear slot)
OFF_GEAR_KIND = 0x78              # st.item.Gear -> kind String (gear id)
OFF_GEAR_LEVEL = 0x98             # st.item.Gear -> level (i32)
# --- Placed consumables (food): consumable+OFF_CONSUMABLE_SKILL -> BaseSkill --
OFF_CONSUMABLE_SKILL = 0x270      # st.skill.object.WorldConsumable -> skill (BaseSkill)
OFF_CONSUMABLE_UID = 0x20         # WorldConsumable -> __uid (i64, unique per placed item)
# --- ui.GameUI -> open windows ---------------------------------------------
# ui.GameUI.windows is the ArrayObj of open ui.win.BaseWindow instances; the menu
# gate (model.menu_windows) walks it to decide whether a game menu covers the
# HUD. Its slot drifts between builds: the 2026-09-11 patch inserted `stutters`
# after `fpsGraph`, pushing `additionalTips` 0x88 -> 0x90 and `windows` 0x90 ->
# 0x98. The OLD hardcoded 0x90 then read the (normally empty) tips array, so NO
# menu ever registered and the overlays stayed up over open menus. The reader
# resolves the offset by field name at runtime; this constant is only the
# fallback for when reflection is unavailable (hlboot.dat: windows @0x90 on the
# Aug-4 build, @0x98 on the Sep-11 build).
OFF_UI_WINDOWS = 0x98

# ui.comp.DamageDisplay / ui.comp.HealDisplay -> DamageResult/reference payload.
# Reflection-only: the packed 0x4e0 is not the field's slot.
OFF_DPS_DISPLAY_DAMAGE = 0x4e0
OFF_DPS_SKILL_ID = 0xB8
OFF_DPS_DISPLAY_TYPE_NAME = "ui.comp.DamageDisplay"
OFF_DPS_HEAL_DISPLAY_TYPE_NAME = "ui.comp.HealDisplay"
OFF_DPS_RESULT_TYPE_NAME = "st.skill.DamageResult"
OFF_DPS_INFO_TYPE_NAME = "st.skill.DamageInfo"
# Dec-2026 build: ui.comp.DamageDisplay.dmg now points at a DamageInfo
# payload (verified live: amount f64@0x20, target u64@0x10, crit @0x38).
OFF_DPS_INFO_AMOUNT = 0x20
OFF_DPS_INFO_TARGET = 0x10
OFF_DPS_INFO_CRITICAL = 0x38
# Dec-2026 build: DamageInfo target/source are SERVER NUMERIC ids, not scene
# addrs (live hunt 2026-12-04: foe id 23390435 at its scene object +0x20,
# hero id 23390039 at the hero object +0x20). The tracker translates each
# batch through this slot before its addr-keyed routing runs.
OFF_SCENE_UNIT_ID = 0x20


# --- *Attributes struct ----------------------------------------------------
# Current Health (f64). Validated live 2026-05-25; reflected per attributes
# type first since 2026-09-18 (attributes.health_offset) — same drift risk as
# the element fields, now with the constant as calibrated fallback.
OFF_HEALTH = 0x48     # *Attributes.health -> current Health (f64); Dec-19 build moved it 0xF0 -> 0x48

# --- st.Player struct ------------------------------------------------------
OFF_PLAYER_NAME = 0xc0
OFF_PLAYER_GROUP = 0x118
OFF_PLAYER_ISME = 0x170
OFF_PLAYER_SYSTEM_CLIENT = 0x180  # st.Player -> chatClient (renamed to systemClient)

# --- st.player.ChatClient struct (the chat history moved one object down) ----
# Read live on 2026-10-01, and against the bytecode type table, because the
# 2026-09 comment here was wrong twice over:
#
#   * there is no `st.player.SystemClient` in this build. The class is
#     `st.player.ChatClient`, and it is exactly {player, chat};
#   * it has no `history` field. This slot is `chat`.
#
# So the value below no longer addresses `history` at all - it is the chat
# subsystem pointer, and reading it as a message array is how announcements went
# dead without a word in the log. The messages live one object down, on the chat
# subsystem's own class (the type table shows a `history` member beside
# `spamHistory` and `resetHistory`); announcement_reader.py now walks
# client -> .chat -> .history resolving BOTH HOPS BY NAME, so this constant is no
# longer read there at all.
#
# It is kept only for the calibrator, and only as the record of what the slot
# used to be. Re-deriving a value here by hand is how it drifted in the first
# place: rename the field and the number still looks plausible.
OFF_SYSTEM_CLIENT_HISTORY = 64  # st.player.ChatClient.chat - NOT history

# --- st.player.ChatMessage struct (renamed to SystemMessage) ----------------
# Logic and Display strings are now found via OFF_SYSTEM_MESSAGE_BRUTE_SCAN
# due to Dynamic Object (Kind 15) layout variation.
OFF_SYSTEM_MESSAGE_SENDER_SLOTS = (0x18, 0x20, 0x28) # slots to check for Player/User ptrs
OFF_SYSTEM_MESSAGE_BRUTE_SCAN = [
    8, 16, 24, 32, 40, 48, 56, 64, 72, 80, 88, 96, 104, 112, 120, 128
]

# --- Minimap & Navigation Calibration --------------------------------------
# Map-image pixel transform (px = (world + offset) * scale).
X_OFFSET = 2543.801
Y_OFFSET = 3491.416
MAP_SCALE = 0.443967
MAP_BOUNDS = (-2091.333, -3260.017, 3404.397, 2624.132)
# World-units of fog that eats into the map from MAP_BOUNDS inward, so the
# map's outer band / tile seams melt into fog instead of a hard edge.
FOG_MARGIN = 180.0

# camera-yaw -> view rotation calibration (sign flips orbit direction, offset
# aligns "up" with the camera's forward).
CAM_YAW_SIGN = -1.0
CAM_YAW_OFFSET = 0.0


# --- Calibrator Haxe Class & Field Mapping Metadata -------------------------
# Maps Haxe class names -> Haxe field names -> constants.py variable names.
# Used by the Calibrator GUI to scan and patch offsets without requiring a separate JSON.
# IMPORTANT: Sensitive offsets (like ownerPlayer) are excluded to prevent miscalibration.
CALIBRATION_MAP = {
    "ent.Hero": {
        "player": "OFF_OWNER",
        "posx": "OFF_POS",
        "rotationZ": "OFF_HEADING",
        "kind": "OFF_UNITID",
        "name": "OFF_HERO_NAME",
        # ownerPlayer and player are BOTH calibrated now. ownerPlayer sat out
        # of this map for weeks on the belief that the scan's 0x10 was a wrong
        # answer; it was the right one, and the 0x498 that replaced it was the
        # value that actually held garbage. Re-proved live 2026-10-01.
        "ownerPlayer": "OFF_HERO_OWNERPLAYER",
        "attr": "OFF_UATTR",
        "_level": "OFF_LEVEL_UNIT",
        "gameLayer": "OFF_GAMELAYER",
        "layer": "OFF_GAMELAYER",
        # `player` is mapped above as OFF_OWNER; OFF_HERO_PLAYER is the same address
        # under the bridge's own name, and both are 0x4e0 on this build.
        "isInCombat": "OFF_HERO_ISCOMBAT",
        "combatStartTime": "OFF_HERO_COMBAT_START",
        "combatEndTime": "OFF_HERO_COMBAT_END",
        "combatId": "OFF_HERO_COMBAT_ID",
        "loadout": "OFF_HERO_LOADOUT"
    },
    "st.GameLayer": {
        "units": "OFF_UNITS_ARR",
        "interactibles": "OFF_ELEMS_ARR",
        "worldEvents": "OFF_WORLDEVENTS_ARR",
        "mainActivity": "OFF_MAIN_ACTIVITY",
        "config": "OFF_CONFIG",
        "isRift": "OFF_RIFT_BOOL",
        "serverName": "OFF_WORLD_MAPID",
        "lastHeroic": "OFF_LAST_HEROIC"
    },
    "st.Time": {
    },
    "st.Player": {
        "name": "OFF_PLAYER_NAME",
        "group": "OFF_PLAYER_GROUP",
        "isMe": "OFF_PLAYER_ISME",
        "chatClient": "OFF_PLAYER_SYSTEM_CLIENT",
        "hero": "OFF_PLAYER_HERO"
    },
    # `history` is declared by the CHAT SUBSYSTEM's class, one object below
    # st.player.ChatClient - see OFF_SYSTEM_CLIENT_HISTORY above. The old keys
    # named st.player.ChatClient / st.player.SystemClient, and neither declares
    # that field in this build, so a scan pointed at them could never resolve it.
    # NOTE: taken from the bytecode type table; the first calibrator run against
    # a live session is what confirms it, exactly as that constant's value did.
    "st.player.$ChatClient": {
        "history": "OFF_SYSTEM_CLIENT_HISTORY"
    },
    "st.player.ChatMessage": {
    },
    "ent.Element": {
        "kind": "OFF_ELEMID",
        "currentVisualState": "OFF_ELEMSTATE",
        "currentFx": "OFF_ELEM_FX"
    },
    "ent.interactible.Chest": {
        "kind": "OFF_ELEMID",
        "currentVisualState": "OFF_ELEMSTATE",
        "currentFx": "OFF_ELEM_FX"
    },
    "ent.interactible.LootDrop": {
        "item": "OFF_LOOT_ITEM",
        "count": "OFF_LOOT_COUNT",
        "players": "OFF_LOOT_PLAYERS"
    },
    "ent.Attributes": {
        "hp": "OFF_HEALTH",
        "life": "OFF_HEALTH",
        "health": "OFF_HEALTH"
    },
    # NOTE: "ent.Attributes" is an alias only — no such type exists in hlboot
    # (live scan resolves it via the hero's attr pointer). The concrete type
    # is ent.UnitAttributes; this key is what the offline bytecode scan needs.
    "ent.UnitAttributes": {
        "hp": "OFF_HEALTH",
        "life": "OFF_HEALTH",
        "health": "OFF_HEALTH"
    },
    "st.Config": {
        "difficulty": "OFF_CONFIG_DIFFICULTY",
        "mapId": "OFF_CONFIG_MAPID"
    },
    "st.player.InstanceLobby": {
        "activityId": "OFF_CONFIG_MAPID",
        "difficulty": "OFF_CONFIG_DIFFICULTY",
    },
    "ui.GameUI": {
        "windows": "OFF_UI_WINDOWS"
    },
    "ui.comp.DamageDisplay": {
        "dmg": "OFF_DPS_DISPLAY_DAMAGE"
    },
    "ui.comp.HealDisplay": {
        "dmg": "OFF_DPS_DISPLAY_DAMAGE"
    },
    "st.skill.DamageResult": {
        # NOTE: field was "baseSkill" until the 2026-09-11 patch renamed it
        # to "skill" (via parent st.skill.BaseSkillAccess). Keep both so the
        # offline scan matches old and new hlboot builds (both sit at 0x08).
        "baseSkill": "OFF_DPS_RESULT_BASE_SKILL",
        "skill": "OFF_DPS_RESULT_BASE_SKILL",
        "serverSource": "OFF_DPS_RESULT_SERVER_SOURCE",
        "target": "OFF_DPS_RESULT_TARGET",
        "_amount": "OFF_DPS_RESULT_AMOUNT",
        "_kill": "OFF_DPS_RESULT_KILL",
        "_critical": "OFF_DPS_RESULT_CRITICAL",
        "affinity": "OFF_DPS_RESULT_AFFINITY"
    },
    "st.skill.BaseSkill": {
        "kind": "OFF_DPS_SKILL_ID",
        "owner": "OFF_DPS_SKILL_OWNER",
    },
    "st.skill.HitData": {
        "skill": "OFF_HITDATA_SKILL"
    },
    "ent.Foe": {
        "summonOwner": "OFF_FOE_SUMMON_OWNER",
        "summonSourceSkill": "OFF_FOE_SUMMON_SKILL"
    },
    "st.skill.Status": {
        "kind": "OFF_STATUS_KIND",
        "stacks": "OFF_STATUS_STACKS",
        "duration": "OFF_STATUS_DURATION",
        "originItem": "OFF_STATUS_ITEM"
    },
    "st.skill.object.WorldConsumable": {
        "skill": "OFF_CONSUMABLE_SKILL"
    },
    "st.Loadout": {
        "equipment": "OFF_LOADOUT_EQUIPMENT"
    },
    "st.Equipment": {
        "content": "OFF_EQUIPMENT_CONTENT"
    },
    "st.item.Gear": {
        "kind": "OFF_GEAR_KIND",
        "level": "OFF_GEAR_LEVEL"
    }
}