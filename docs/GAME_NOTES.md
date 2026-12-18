# Farever game notes

Long provenance, patch history, cache/vendor notes and hand-recorded game
facts live in this one file. `AGENTS.md` names it as the central notes file;
source comments stay short and explain why the code works this way.

## Shiro James and the Medal-of-Glory vendor

- `unit.json` carries the Medal-of-Glory vendor as `MedalogGloryTrader`,
  display name "Shiro James", with his own trader model and portrait.
- `TODO_MOG_Merchant`, display name "Glory Merchant", is a separate placeholder
  unit on the generic `BaseNPC_01`. It is not Shiro James.
- An earlier note claimed the 2026 patch removed both and that Shiro now sells
  the Hero caches. `unit.json` contradicts that; the placeholders are still
  there.
- The Glory Merchant scan records the placed-NPC id `Glory_Merchant`. It
  matches no unit row.
- `sources.py` matches the vendor on his name as well as the id, because the
  scan writes `npc_sources.name` from the unit display name while the id may
  not carry it.
- `_mog_merchant_towns()` reads the towns from `npc_sources` in progression
  order. It is only for the vendor's own location, not for cache locations: a
  cache is a heroic boss drop, and listing hub towns for it sent the reader to
  the wrong place.

## Heroic / Hardmode cache tables

- The cache items carry no `drops[]` rows. The scan never captured the boss to
  cache edge. Contents come from the `HM_*` loot tables in the sheet.
- The link comes from `props.gainItem.lootTable` in the item sheet. The
  compiler prunes `props`, so the level range and `max_items` are kept by hand
  in `_HEROIC_CACHE_SPECS`.
- The compiler bakes the whole `gainItem` onto each container's drops row as
  `gain_item` (see `compiled_container_facts`). The cache contract tests in
  `tests/test_item_drops.py` check `table` / `level_min` / `level_max` /
  `max_items` against that copy.
- `rarity` is not stored in `_HEROIC_CACHE_SPECS`; it comes from the container
  item. The roll's rarity span also comes from the compiled `gainItem` clamp
  (`roll_rarity_min` / `roll_rarity_max`), read by `container_roll_span()`.
- Box mapping:

  | Item id | In-game name | Loot table | Notes |
  |---|---|---|---|
  | `HM_Gear_Cache_25` | Hero Gear Cache I | `HM_Items` | 24 Epic, fixed 25 |
  | `HM_Gear_Cache_35` | Hero Gear Cache II | `HM_Items` | 24 Epic, fixed 35 |
  | `HM_Weapon_Cache_25` | Hero Weapon Cache I | `WorldWeaponWithAffinity` | fixed 25 |
  | `HM_Weapon_Cache_35` | Hero Weapon Cache II | `WorldWeaponWithAffinity` | fixed 35 |
  | `HM_Demon_Cache_25` | Chaotic Gear Cache I | `HM_DemonGear` | 25 Epic, fixed 25 |
  | `HM_Demon_Cache_35` | Chaotic Gear Cache II | `HM_DemonGear` | 25 Epic, fixed 35 |
  | `Rift_Gear_Cache` | Chaotic Gear Cache I | `Rift_GearWithAffinity` | player scale 1-25 |
  | `Rift_Gear_Cache_35` | Chaotic Gear Cache II | `Rift_GearWithAffinity` | fixed 35 |
  | `Rift_Weapon_Cache` | Chaotic Weapon Cache I | `Rift_WeaponWithAffinity` | player scale 1-25 |
  | `Rift_Weapon_Cache_35` | Chaotic Weapon Cache II | `Rift_WeaponWithAffinity` | fixed 35 |
  | `Rift_Gift_Cache` | Chaotic Gift Cache I | `Demon_Leg_Upgrade` | player scale 1-25 |
  | `Rift_Gift_Cache_35` | Chaotic Gift Cache II | `Demon_Leg_Upgrade` | fixed 35 |

- The 2026-12 refresh split every box into an "I" (the original, level 25 or
  player scale 1-25) and a "II" fixed-35 variant that reuses the same loot
  table at the higher level. The sheet carries the numeral in the name now.
- Name collision: `Rift_Gear_Cache` and `HM_Demon_Cache_25` are both named
  "Chaotic Gear Cache I" in game, but they are different boxes: one is the
  Rare player-scale box Mira sells, the other the Epic fixed-25 set. The same
  collision exists for the level-35 "II" pair. Always resolve a box by item
  id, never by display name.
- `player_scale`: the box rolls at the player's level (`level_min <
  level_max`), so the level is unknown until it drops.
- `template`: table row names are base templates, not the pieces received.
  `WorldWeaponWithAffinity` is the only one: its four rows are the level-4
  Rare craft-starter weapons (Glory, Dominion, Radiance, Credence), but the
  cache advertises an Epic world weapon at the box level. Without this flag
  the box renders as a Rare box.
- `via`: optional prose naming who hands the box over. Recorded sellers live
  in `_HEROIC_CACHE_VENDORS`; their prose is derived from that record. The
  three Rift boxes keep their Mira labels, and `cache_vendor()` independently
  recovers her from the sheet. Every `HM_` box has a recorded seller: Shiro
  James sells both tiers of the Hero Gear/Weapon Cache, and Mira sells both
  Epic Chaotic Gear Caches.

## Hero-cache vendor record (`_HEROIC_CACHE_VENDORS`)

- The shop UI uses the display ids "HeroGearCache" and "HeroWeaponCache" for
  `HM_Gear_Cache_25` and `HM_Weapon_Cache_25`.
- An older open-shop dump had a `ui.win.MerchantUI` over an
  `ent.interactible.Npc` with two rows: "Hero Gear Cache" x1 @ 100 and "Hero
  Weapon Cache" x1 @ 100, category General, iLevel 200, budgetScale 0.6551,
  scaledPrice 66.
- The Glory Merchant scan later recorded the same shop row, so
  `_recorded_cache_vendor` reads what the scan proves. Only the seller,
  currency and price stay in the hand table.
- UI scan 2026-12-17 (`merchant_npc_Glory_Merchant_flat.json`): the Z4 shop
  at (1426.2, -1409.9), title "Shiro James", lists `HM_Gear_Cache_35` (Hero
  Gear Cache II) and `HM_Weapon_Cache_35` (Hero Weapon Cache II) at 100 — the
  same price as the level-25 pair he already sold. Both level-35 Hero boxes
  are recorded there.
- UI scans 2026-12-17 (`merchant_npc_DemonicSoul_flat.json` in Z3 and
  `merchant_npc_Riftstalker_Mira_flat.json` in Z4, title "Mira, Demon
  Huntress"): Mira's live shop lists `HM_Demon_Cache_25` and
  `HM_Demon_Cache_35` (Chaotic Gear Cache I and II, the Epic HM boxes) at 10.
  Her gear caches have always cost 10 Nightblood, so both are recorded as
  Mira, Demon Huntress, 10 Nightblood. The same Z4 scan of
  `Riftstalker_Intendant` lists `HM_Demon_Cache_35` at 20; that counter is
  recorded in `_SCANNED_VENDOR_OFFERS` as a second seller, with the price
  only (the scan's currency was not readable).
- The record exists because the item sheet has `drops: []` for the whole
  `HM_` family, and the Hero Weapon Cache loot table holds level-4 Rare craft
  starters whose Guild Merchant rows describe the base weapon, not the box.
  Without the record the box showed UNRELEASED while a vendor sold it for 100
  medals.
- Currency: the shop charges through a `CurrencyCounter` the scanner never
  read, so the scan's `price` is a bare number. The 100 is provable; that those
  100 are medals is not. Do not read it as Nightblood or Demonic Souls. The
  same caveat applies to Mira's 10: the amount is scanned, the Nightblood
  currency is her established gear-cache price.
- Vendor: the scan records the id-shaped FName `Glory_Merchant`, which matches
  no unit row. `unit.json` has `MedalogGloryTrader` (Shiro James) and
  `TODO_MOG_Merchant` (Glory Merchant). Naming the seller from the scan's id
  would use the TODO stub, so the real trader keeps the name. The 2026-12-17
  dump's shop header reads "Shiro James", which confirms it. Revisit this
  string if a scan ever records a display name.
- The old MerchantUI sheet supplied the 100-medal amount. That sheet is gone,
  so the price is recorded here. `_recorded_cache_vendor` returns None when
  the price is missing; it does not invent a seller.

## Cache specs and display names (`_HEROIC_CACHE_SPECS`, `_CACHE_DISPLAY_NAME`)

- Both Hero Weapon Caches clamp their roll with
  `props.gainItem.rarity = {min: "Epic"}`. That is a floor, not a fixed rarity:
  an open can give Epic or any rung above it. The in-game Choose a Reward
  screen showed an Epic "Glory" beside a Legendary "Dominion" from one open.
  Every other box has no `rarity` on its `gainItem` and hands out the
  container's own rarity.
- The clamp is not stored in `_HEROIC_CACHE_SPECS`. The compiler bakes it onto
  the drops row as `roll_rarity_min`, and `container_roll_span()` reads it, so
  a patch can add or remove a clamp without editing the table.
- The 2026-12 "II" tier reuses the same loot tables at fixed level 35. The
  compiled `gain_item` confirms 35-35 for each one. The Rift pair stops being
  player scale; the 1-25 originals stay player scale.
- `_CACHE_DISPLAY_NAME` gives list-only names to boxes whose sheet names
  collide. The qualifier is ours, not the game's. The game still calls them
  "Chaotic Gear Cache I/II", which is what the item page shows. The Hero
  Gear/Weapon boxes need no qualifier because their "Hero" prefix already
  separates them.

## Unreleased boxes (`_unreleased_cache_ids`)

- A box is released when at least one piece inside it has a recorded drop row.
  Mira's Chaotic Gear Cache is released because its pieces name her and a
  Nightblood price.
- The `HM_` Hardmode boxes (the level-25 Demon box plus the three level-35
  boxes from the 2026-12 refresh) have no vendor, boss, chest or crate row on
  their 49 pieces. An earlier live check found a rift scene of 25 elements, all
  chests, portals, triggers or spawns, with zero NPCs.
- Since the 2026-12-17 UI scans every one of them has a recorded seller in
  `_HEROIC_CACHE_VENDORS`, so no box is unreleased today and the Items tab's
  Unreleased chip is not built. The machinery stays: a box with no recorded
  source is labelled UNRELEASED rather than given an invented source, and a
  box stops being unreleased the moment the data or a record names a seller.
- A recorded vendor in `_HEROIC_CACHE_VENDORS` counts as released and checked
  first. Otherwise a box with a known seller could still read UNRELEASED; the
  Hero Weapon Cache was once mislabelled that way.
- Use `resolve_drops`, not `merge_drops`, in this check. `merge_drops` appends
  the box row this function decides whether to append, which would recurse.
- For a template box, judge the box's own recorded sources, not its piece
  rows: the piece rows describe the base weapon. A drop/shop row on the
  container itself, or a vendor row attributed to the box's loot table, counts.

## Vendor lookup (`cache_vendor`, `cache_vendors`)

- A recorded seller in `_HEROIC_CACHE_VENDORS` wins. The sheet records no
  container at all, so the hand record is stronger evidence. Recorded towns
  come from `npc_sources` (`_recorded_vendor_towns`): Shiro James through
  `is_mog_source`, any other seller by display name.
- `_SCANNED_VENDOR_TOWNS` adds towns from live UI scans when no `npc_sources`
  row places the seller there. Each entry keeps the zone and the scan's
  `vendor_pos`; the town name comes from the zone, so towns sort in
  progression order (Z1 to Z4). Mira's Z4 hub (Saligos) comes from the
  `Riftstalker_Mira` scan position at (1446.5, -1459.3).
- `_SCANNED_VENDOR_OFFERS` records live-scanned sales whose price is known
  but whose currency is not readable: Rumi, Demon Huntress
  (`Riftstalker_Intendant`) stands in all four main towns (Z1/Z2/Z3 positions
  are the `Riftstalker_Intendant` placements in the W1_Siagarta gameplayData
  prefabs) and sells `HM_Demon_Cache_35` at 20, and Nelly Xyr (`Pilgrim_Intendant`) stands in all four main towns
  (Z1/Z2/Z4 positions are the `Pilgrim_Intendant` placements in the
  W1_Siagarta gameplayData prefabs) and sells `Mount_Goat_07`,
  `Glider_Crimson07`, `SparkCube`, `Mount_SnowPanther_04` and
  `Glider_Feather_Green` at 10,000 / 1,000. Major Frostbite
  (`MountIdle` scan, `Snowman_Event`) stands in all four main towns and sells
  `Mount_Bear_Beige` and `Mount_SnowPanther_06` at 1,000,
  `Glider_Bagon_Grey_01` and `Glider_CristalOwl_Brown_02` at 500, and the
  pet `Beetle_Ice_01` (Cyan Crystaleetle) at 2,000. The Z4
  offer is from the 2026-12-18 scan; the Z1/Z2/Z3 positions are the
  `Snowman_Event` placements in the W1_Siagarta gameplayData prefabs. The
  amount rides `shop_price` (rendered as the bare SHOP price); `cost` stays
  empty. Never fill in a currency the scan did not show.
- `npc_sources` only holds placed prefab shop nodes (`props.props.shop`).
  The faction quartermasters (`faction.json` `npcUnlock`:
  `Pilgrim_Intendant`, `Riftstalker_Intendant`) are unlocked NPCs with no
  static prefab shop row, so their stock appears only in live UI scans.
- Otherwise recover the seller indirectly: the scan never records the
  container (every box's own `drops` is empty), but it records the vendor's
  loot table on every item inside that table. Look for a piece of the box whose
  npc drop row names the box's own table. This is how Mira is found.
- A box can sit on more than one counter. `Rift_Gear_Cache` has Mira recovered
  from its pieces, and the scan recorded the Intendant selling the box itself.
  Both are true; `cache_vendor` reports the primary seller and `cache_vendors`
  returns every seller. `shop_price` is added for a recorded sale.

## Vendor stock and `mog_exchange()`

- Merchant stock comes from the drops index: it carries one npc row per
  (vendor, item, town) a shop sells, with the currency. The old
  `npc_shop.json` MerchantUI sheet duplicated those rows and could name no
  currency; it is gone, along with its resolution machinery.
- The Merchants view still needs per-vendor grouping ("what does each counter
  carry"), because a flat Drops From list interleaves two shops.
- Shiro James's stock uses item `drops[]` rows with `table=Shop` and a
  `BadgeOfGlory` cost, the same convention as Zoey's Spark Crystals at 100
  DemonicSoul and Mira's sigils at 5 Nightblood. An older capture may have shop
  rows with no costs, so unpriced rows are skipped rather than shown as
  invented listings. `()` means the stock is not recorded.


## Tracked unit/hero instance lock and gather node

- One tracked unit id can have several live instances. `TrackController`
  locks ONE instance in `_lock_addr`: an explicit click hard-locks that
  address; otherwise the nearest instance wins and the current lock stays
  while it is within 1.25x of the nearest (hysteresis). `_pick_unit_instance()`
  holds that rule; `tracked_instance_addr(kind, key)` and
  `is_tracked_instance(kind, key, addr)` expose it, and resolve with the needle
  timer off (`show_compass` false) so a hidden needle cannot desync the map.
- Every surface reads the same lock: the compass needle, the on-screen labels,
  the Entity/Dungeon HUD row distance and cue, and the minimap ring/line
  (`minimap_render.is_waypoint` accepts only the locked instance's pin).
- The minimap keeps the locked instance's pin on the map past the map range
  and draws the line to the waypoint marker nearest the player, so a farther
  look-alike clamped at the map edge cannot steal the line.
- A tracked gatherable is also ONE node: a row click tracks a TYPE (`gather`
  + display name) and Gather Assist walks every ticked type, but
  `_next_gatherable` picks one live node per tick with the same 1.25x
  hysteresis (`_gather_pick`). `tracked_gather_node()` exposes that pick (and
  resolves while the needle timer is off). The minimap halo
  (`gather_type_tracked`) marks only that node, and the Entity HUD gather row
  reads its spot, distance and turn cue. Type-level gather still never clamps
  to the map edge.
- `pos` waypoints still match any marker kind within tolerance at their spot
  (a tracked pin may share coordinates with a chest or other marker).


## Items UI cache and vendor notes

- Cache "Contains" section (`ui/pages/items/cache_box.py`): every compiled
  `LootableContainer` is rendered, not only the hand-specced Heroic/Rift boxes.
  The generic `container_spec` / `container_contents` also derive the starter
  "Mysterious Cache" from its compiled `gain_item`.
- A box rolls its contents. The Hero Gear Cache lists 25 pieces but an open
  yields at most 2, so the section header says "up to 2 per open".
- A template box's table holds level-4 Rare craft templates, not the piece you
  get. Those rows are marked `template`; the section says the weapon rolls to
  the box's rarity and level.
- Shiro James panel (`build_mog_vendor`): his consumable stock rides
  BadgeOfGlory-cost shop rows and is read by `mog_exchange()`. His Hero caches
  have no sheet drops rows, so they are read from the hand record: Hero Gear
  Cache I/II and Hero Weapon Cache I/II at 100 medals each (open-shop check
  2026-09-26; Z4 UI scan 2026-12-17 for the level-35 pair). Caches are listed
  as boxes (one click opens their pieces), not flattened into their pieces,
  the same way Mira's stock is shown in the Dungeons tab.
- Vendor gear header (`dungeon_render.py`): the old header said "VENDOR GEAR ·
  25 pieces · sold by Mira" and did not name the boxes. The title now keeps
  who and how much; the note under it names the boxes, because each box rolls
  its own table at the player's level.
- Vendor sprite lookup (`drops.py`, `cache_box.py`):
  - The mount/glider vendors are named by codex cards but carry no unit id;
    `_VENDOR_SPRITE_PREFIX` maps display names to the sprite ids the atlas
    keys on.
  - Shiro James's recorded shop rows carry no unit id, and the scanner key
    `Glory_Merchant` matches no unit. His display name is the only handle and
    maps to `MedalogGloryTrader_NPC`.
  - "Guild Merchant" is in the map for a different reason: the scanned
    vendor's game name ("Guild Merchant", from `WanderingMerchant`) shares no
    substring with the unit id the sprite map is keyed on.
  - Mira resolves by the `DemonHuntMira_*` prefix or her display name. A
    recorded sale with no unit id falls back to the display-name chain.
- Tile row labels (`support.py`, `pool_row_label`):
  - `item.json` gives "Chaotic Gear Cache" to both `Rift_Gear_Cache` and
    `HM_Demon_Cache_25`. The raw name hides the tier, contents and
    reachability difference; the Unreleased chip could name the box a vendor
    sells.
  - `cache_display_name` breaks the tie for lists only. A box's own item page
    still shows its game name.
  - Only boxes are renamed. Calling `cache_display_name` on every item turns
    every tile into a raw id and breaks matching for dungeon-set twins such as
    "Royal Chamber Helmet".
- Dungeon box vendor line (`dungeon_box.py`): show "via ..." only when `via` or
  `cache_vendor()` says the box has a seller. A box with no source must not
  get an invented one.


## Data source provenance notes

Moved out of `farever_companion/data/` source comments. The code keeps short
"why" comments; this section keeps the measurements and patch history.

### Shop offers and `shop.json`

- `codex._shop_ids()` and `sources.shop_item_ids()` derive shop items from the
  drops index: every shop offer is recorded as a vendor drop row on the item.
- The old `raw_shop` / `shop.json` plumbing was retired 2026-10-05. The dump
  never shipped that sheet, so `raw_shop` was a placeholder and every read
  fell back to the id pattern.
- `sources.shop_item_ids()` counts an item only when EVERY source is a
  `Shop`-table vendor row. A mount or glider sold at a counter carries a
  `Shop` row; Mira's `Rift_GearWithAffinity` pieces are a different table and
  stay ordinary gear. A piece a vendor sells and a boss also drops keeps its
  drops.
- The compiler derives the same set through `shop_item_ids_from_payload`.

### Dungeon run names and trash mobs

- `run_name_for_label()` keeps a boss name for a boss label and names the
  dungeon for a listed mob or a `trash=True` run. Live 2026-12-12: "Demanding
  Spa Guest" is a mob of Ismud's Hot Springs and used to title a whole run.
- `is_dungeon_mob()` exists because the sheets flag some dungeon mobs like
  bosses: an elite pack or champion spawn then opened a "boss fight". Live
  2026-12-12 in Ismud's Hot Springs, one live trash pack became 18 archived
  boss rows, one per death, because each death ended and re-opened the fight.
- The dungeon row decides: `boss_name` is the boss and every other listed name
  is a mob. A name that is one dungeon's boss and another's mob reads as boss
  (`dungeon_for_name` puts boss names in first). `is_dungeon_mob_id()` uses
  the same boss-first rule for raw ids.
- `declared_boss_id()` returns None for rifts because both share one entrance
  zone and the lookup could name the wrong boss; rift bosses are recognised
  by unit id instead. The function was restored 2026-10-03 after a concurrent
  edit dropped it while `core/model.py` and `core/dps_tracker_tick.py` still
  called it (an AttributeError on the zone read).

### Item icons and UI glyphs (`data/icons.py`)

- The paper-doll tile's stronger tint was added 2026-09-26 (`item_tile(...,
  strong=True)`): the standard tile is 46/140 alpha (18%/55%); the stronger
  values are roughly double, so a pale `Common` accent is visible on the
  near-black paper-doll cell.
- Measured 2026-09-26: dark consumable art had glyph luminance 0.36-0.42
  against the cell's 0.12, next to a Rare sword's 0.61. Only Player Inspect
  asks for the stronger tint; raising it globally would change the loot table
  and both HUDs.
- `ui_icon()` returns a NULL pixmap for a missing or invalid glyph since
  2026-09-26. It used to return a transparent non-null pixmap, so every
  caller's `isNull()` test read as a hit: the Player Inspect class avatars
  were blank boxes and callers' fallbacks never ran.
- `brand_icon()`'s only consumer was the account row's brand button, removed
  with the account feature on 2026-09-27. `trim_caches` still clears it, and
  the glyph stays for future sidebar branding.

### Equipment slots and two-handed rule (`data/items/labels.py`)

- `_EQUIP_SLOTS` is the itemType sheet's `Slot_*` order, verified against a
  live read on 2026-09-15: every filled row landed on its game slot (0/1
  weapons, 2 offhand, 3 head, 4 neck, 7 back, 12/14 fingers, 13 trinket,
  21 consumable 4, 29 mount). That lets an empty slot still be named.
- A later patch (2026-12-13) put `Slot_WeaponTemporary` at index 2, making
  the table 31 long and shifting every slot from offhand onward by one:
  offhand 3, head 4, rings 13/15, trinket 14, consumable 4 at 22, glider 29,
  mount 30. A tile that kept an old index would name and draw the wrong slot.
- The trailing `Slot_None` is a sentinel after the real slots, so index 31
  means "no slot".
- `is_two_handed()` is best-effort (2026-09-26): most weapon rows carry no
  `hands` flag, so it falls back to the type name. Player Inspect does NOT use
  it and draws an empty off-hand dim instead; a wrong guess there could dim
  or lock a valid slot. It only decides whether the loadout planner offers an
  off-hand. It lives in `data/items/labels.py` so the planner does not import
  the Items dialog; `loadout_weapons.is_2h_weapon` re-exports it.

### Gear upgrades, ranks and costs

- `catalog.py`: the gear-upgrade system grants every weapon the
  `<Type>_Upgrade` skill ("Weapon Upgraded") at each upgrade rank; no item row
  references it. All 20 weapon types state it two ways:
  - attribute path: a per-rank `affixes` ladder keyed to the skill's rank.
    Example: Axe / DualAxes / GreatAxe CritChance +1..+5%; Fists / Book
    Physical / Magic Mastery +4..+8%; Spear / Scepter Armor / Spell
    Penetration +4..+8%; Staff Cooldown Reduction +2..+6%.
  - effect path: no affix; a script effect whose number is in `vars` and
    grows through `props.rankOverride` entries (minRank -> vars, cumulative).
    Example: Sword / GreatSword / DualSwords 4..8% double-attack; Mace /
    DualMaces / GreatMace 4..8% stun; Daggers / Bow / Crescent 8..16% damage;
    Halos 4..8% cooldown; Thrown 4..8% crit; Shield 5..13% damage reduction.
- Audited 2026-09-15 over all 20 types: both paths are value(rank) for ranks
  1..5 and agree rank for rank. The affix path keys one value to one rank
  (first entry is `maxRank: 1`); the effect path starts at rank 1 in `vars`
  with cumulative rankOverride entries from minRank 2..5. One rank rule serves
  both; nothing branches on `kind`.
- Granted rank is NOT the gear upgrade level. On 2026-09-15 a Cheese Moon
  tooltip at +3 read Critical Chance 2% (Rare) / 3% (Epic) / 4% (Legendary):
  the sheet ladder's ranks 2 / 3 / 4. Rarity caps ranks (Rare 3 / Epic 4 /
  Legendary 5 from `rarity.json`) and shifts the granted rank; see
  `stats.granted_rank`.
- `constant.json`'s `GearUpgrades > SkillUnlockLevel` is 3, the only rank-ish
  value in gear-upgrade data (`WeaponSkill_MaxRank` 3 and
  `WeaponKills_PerSkillRankPoint` 20 belong to the weapon-skill ladder). Every
  rarity column the card draws sits at that rarity's cap, at or past +3, so
  the gate hides no shown value. The sheets carry no per-rarity rank map, so
  `granted_rank`'s cap-minus-one stays calibrated from the game.
  `ai/workspace/buffy/weapon_upgrade_probe.py` re-reads CritChance live per
  upgrade step if a patch moves it.
- `stats.granted_rank()` was calibrated 2026-09-15 and settled by reading the
  granted skill directly: `GreatAxe_Upgrade` and `GreatSword_Upgrade` returned
  `internalRank=4` with `originItem` rarity `Legendary` and upgradeLevel 5.
  Legendary's cap is 5, so rank 4 is cap minus one. A level-driven rule would
  say 5. `ai/workspace/buffy/upgrade_rank_probe.py` re-reads the triple
  (kind / internalRank / originItem rarity+upgradeLevel).
- `stats.py` level cap is 35 since the 2026-11 Obral Summit patch; it was 25
  through Z3. Every loadout-side read defaults to the cap so endgame previews
  are not understated; the Items gear slider uses the same number.
- `sources.upgrade_locked()`: all armor (Chest, Legs, Head, Feet, Waist,
  Hands, Shoulders, Back) and all jewelry (Ring, Neck, Trinket) render
  base-only. Weapons upgrade at Rare/Epic/Legendary. Armor's Epic +1..+4 path
  is authored in the rarity sheet but live 2026-10-05 confirmed "epic gear
  cant be upgraded yet"; showing those step gains would advertise upgrades
  players cannot buy. Jewelry only drops at its authored zone-tier level.
  Boss drops, faction crates, vendor caches (such as Smile of the Demolisher
  from Chaotic Gear Cache) and town sales all obey the same lock. When Epic
  armor upgrades ship, narrow this back to the own-rarity check.

### Upgrade cost measurements (`_MEASURED_UPGRADES`)

Measured live on 2026-09-26. The sheet's `base x level^levelExponent` does
not match the game, and no single power law reproduces the readings:

- CRYSTAL is exact and level-independent: it matched the sheet base array
  (0,0,0,3,15) to the unit at every step and level, so `base[rank - 1]` is the
  right indexing, early zero-cost steps are real, and values are per-step.
- DUST and SHARD keep the shipped per-step ratio (measured dust:shard tracks
  the sheet's 6.00 / 4.50 / 4.00 at every measured level); only the scale is
  wrong.
- A step charges several materials at once: rare +2 is dust AND shard; epic
  +4 adds crystal.
- There is a per-rarity multiplier the shipped cost path ignores: Epic about
  1.21x Rare, Legendary about 1.34x Rare.
- The level term is real but not a power law. The 20->25 ratio differs per
  step (1.293 / 1.287 / 1.275 for rare +1/+2/+3), and epic +3 goes 12->14 by
  only 1.053 while 14->25 goes by 1.798.
- Rows are keyed (rarity, step, level). Levels between two measured ones are
  interpolated log-linearly (held-out check: predicting epic +3 at level 14
  from 12 and 25 is within 8.6%, while the sheet formula is off by 57%).
  Outside the measured range the sheet formula is used and the caller is told.
- Measured coverage: Rare at levels 20 and 25; Epic at 12, 14 and 25;
  Legendary only at 25. Rows list materials in game order, omitting zero-cost
  materials.
- Re-measuring steps are in `docs/UPGRADE_COSTS.md` (local note): how to read
  a step off the live upgrade panel, which rows and tests change, and the
  validation tests.

### Worn iLevel, rarity band and Critical Chance

- `_WORN_ILEVEL_BONUS`: measured 2026-09-26 against game tooltips. With the
  sheet's Rare 10 / Epic 30 / Legendary 50, `upgrade_path` puts a level-25
  Legendary at +5 on iLevel 350, but the worn piece reads 360. Four pieces
  pinned the split:

  | piece | gems | solved iLevel | rarity | exact |
  |---|---|---|---|---|
  | Silhouette of Almaz (Staff) | +5 | 360 | Legendary | yes |
  | Twin Fangs of Ratsar (Daggers) | +5 | 360 | Legendary | yes |
  | Cheese Moon (Axe) | +5 | 360 | Legendary | yes |
  | Ghost Clams of the Low Tide | +4 | 320 | Epic | yes |

  Epic at +4 is exact with no bonus (250 + 30 + 40 = 320); only Legendary
  needs +10. Cheese Moon's Dex 30 + Str 25 and ArPen 51 + Crit 51 matched the
  model's rows. The original measurement read 380/340 on older data; the
  level-35 sheet moved rarity bonuses down by 20.
- Suspected root cause, deliberately left local: at measurement the game's
  Legendary rarity_ilevel was 10 above the compiled sheet (80 vs 70); the
  current sheet carries 50 and this local +10 keeps worn-piece maths on the
  measured curve. A global fix would move the Items planner and every
  Legendary upgrade ladder.
- `_effective_rarity()`: `core/inspect._read_item` reads live rarity and falls
  back to authored rarity. Every worn piece measured on 2026-09-26 is authored
  Rare while worn at +5 (Legendary); the fallback cost a staff at iLevel 310 /
  84 Critical instead of 360 / 102. The upgrade rank floors the band: +5 can
  only be Legendary, +4 can only be Epic or better. The later of read and
  floor wins, so a read can promote but not demote.
- `equipped_stats()`: before this, totals and the piece panel passed only
  level and rarity to `gear_stats`, so a maxed piece was costed at +0 (69
  Critical instead of 102, about a 32% undercount). Rank steps are expressed
  as level steps (upgrade_ilevel 10) plus `_WORN_ILEVEL_BONUS`.
- `CRIT_CHANCE_DIVISOR = 19.0`: measured against the character sheet on
  2026-09-26 (before the level-35 data update); no shipped sheet holds a
  divisor, and the live process computes it when drawing. Three readings:
  naked 6.0% (0 rating), weapon off 13.6% (144.4 implied), fully geared 19.4%
  (254.6 implied). Both absolute readings solve to the same divisor and the
  difference matches the staff's Critical rating. One-decimal rounding bounds
  the divisor to [18.80, 19.13]; 19 is the only round value (18 predicts 6.1,
  20 predicts 5.5).
- The base is not zero: naked level 25 reads 6.0%, so the rule is additive.
  It is class-independent: Mage (Int 40 / Dex 34) and Rogue (Int 34 / Dex 40)
  swapped primaries and both read 6.0%. Only level 25 is measured; another
  level returns None rather than an extrapolated number.
- `_CLASS_ROLES`: user-confirmed against the live game on 2026-09-28 —
  Warrior or Rogue cannot heal, mage can; mage or Rogue cannot tank, only
  Warrior can; every class damages. The sheets cannot supply this: 4 Fighter
  and 2 Assassin weapons carry healing text (GA_Demon "heal yourself for 50%
  of the damage dealt", Sword_Swarm "Hive Bite ... healing you and all
  nearby allies", Crescent "Bloom: all damage you deal heals allies") — self-
  heals and damage-to-heal conversions on a damage kit, not healers.
  `weapon_role_fit` still scans text; this table decides whether the role is
  offered.

### Effect sentence wording (`data/items/catalog.py`)

- Settled 2026-09-15 by comparing every candidate with the game's own text:
  resolving the sheet sentence at the granted rank reproduces the game's
  sentence verbatim for all 12 effect types
  (`ai/workspace/buffy/compare_trait_vs_game.py` prints 12/12).
- A `(Rare)` label added a word the game never prints; the game's strings
  carry no rarity token. An earlier `X%` placeholder hid a number the game
  states. Rarity is shown by colour only. The affix path is unaffected.

### Weapon summons (`data/skills.py`)

- Scoping to weapon summons was requested live 2026-10-03: "why is it talking
  about pet, i only want weapon summons".
- A bare "summon" substring also matches boss encounter scripts —
  `Ulserous_Summon`, `Phrixes_Demon_Summon`, `Faerie_Demon_Summon`,
  `Cleodora_ChampionSummon`. Tagging those told the player their summon hit
  the boss, which is false: they are the fight's spawn.
- `SummonBee_*` and `Summon_Imp_Auto` are weapon-summon families whose weapon
  is absent from the shipped item catalog, so they are named explicitly.

### Rift bosses and unit-table gaps (`data/units.py`)

- The unit table (530 rows) and dungeon table (14 rows) predate this season's
  Rift encounters. Live ids can then resolve to nothing: no unit row, no
  display name, `is_boss` false. The boss fight then had no independent
  signal; `dungeon_boss` derives from this function, so the gap cost the DPS
  meter its boss row and the Run Timer its boss kill. Live 2026-10-01 a rift
  fight split into mob rows and the run never finished when the boss died.
- `Asuna` has no CDB row but the live scene spawns her. `Nightking_Maat_Demon`
  is the underscored asset id for `DemonSuperElite` ("Nightking Maat Demon");
  the scene may send either spelling.
- `is_known_unit()` gates `is_boss`'s engine fallback to units the data layer
  has never heard of. When the CDB knows the unit, its verdict is final: Lost
  City of Mayda's trash crab uses the `ent.boss.Crabgantua` prefab, and the
  class alone promoted a dungeon mob to boss, swallowing pre-boss pulls into
  a boss fight that never split (live 2026-10-02). Every `ent.boss.*` unit in
  the shipped table is already a boss by `is_boss`.

### Infusion patterns (`data/items/sources.py`)

- The 2026 patch added the Infusion System: "you can loot Infusion recipes at
  the end of Heroic Instances". Every heroic boss has its own `*_LT2` loot
  table with exactly one InfusionPattern entry (proba 1.0) plus a 1%
  mount/glider drop. The boss-to-pattern map is derived from those tables.

### Map props, gatherables and orbs (`geo/`)

- 2026-09-11 data regen:
  - `geo/gatherables.py`: added 18 instance nodes
    (`Z1_POI_Dungeon_KoboldsMines`, `Z2_POI_Dungeon_ManfishAbyss`). Their
    instance-local coordinates overlap the overworld minimap, so instance
    nodes stay out of the static overworld index.
  - `geo/orbs.py`: added about 40 instance placements to
    `orb_positions.json` (`Z1_POI_Beehive_RedOrb_*`,
    `R1_POI_KoboldsMines_RedOrb*`, `Flamethrower_Kobolds_redOrb_*`, bare
    `RedOrb` spawners), taking the index from 284 to 324. Only
    `RedOrb_World_*` prefab placements are kept.
  - `geo/pois.py`: reclassified interior props (`DungeonExit_*`,
    `POI_Dungeon_*_CheckpointZone_*`, `BeeHive_HoneyStackPlatform*`,
    `Rift_Gate_*`, `Rift_Bonus_Chest_*`, `Monolith_*`, ...) as
    `dungeon`/`rift`, taking those kinds from 14 rows (12 dungeon + 2 rift)
    to 243. Their overlapping coordinates plastered the minimap with icons.
    A real entrance names the activity it opens or has a display name.
- `geo/orb_sync.py` (collected world orbs):
  - `currentVisualState` flaps with chunk activation, so it is not useful.
    The glow-fx pointer was captured through a live collection 2026-06-07:
    uncollected orbs carry `currentFx` at any loaded distance (seen at 260 m);
    collecting nulls it immediately while state stays Enabled.
  - Marking is debounced over two observations because fx can spawn a tick
    late on chunk load. An orb that glows twice un-marks a persisted mark;
    one glow tick only pends so a stale read cannot wipe progress. An
    untrusted read is no opinion.
  - Dark only marks an orb that glowed earlier this session. The 2026-11 Z4
    placements carry `currentFx == 0` from the start; first-sight marking
    ticked 285/287/289/293/296/298/299/302 as collected while the game showed
    all Enabled.
  - Live scan 2026-12-10: 14 collected orbs 52-157 m out read
    Disabled+dark and stayed unmarked under a 30 m gate; every live orb read
    Enabled+fx, and fx-less Z4 placements read Enabled. So exact `Disabled`
    marks at any loaded range without glow history.
- `geo/orbs.py` resolution: id-first matters because position matching credited
  an fx-less collected orb to the nearest static placement, marking a new id
  done (for example `RedOrb_World_299`, 2026-11 additions) and hiding a live
  orb.

## UI game-data provenance notes

Moved out of UI source comments. Pure layout and bug-fix history stays with
its UI code.

### Party buffs and stats (`ui/pages/party_rows.py`, `party_stats.py`, `party_page.py`)

- Live 2026-09-15: a character carrying two statuses named the axe's
  `Axe_Boomerang_Skill_Passive_Status` correctly ("Bloodrage Aura") but named
  an elixir's shared `ItemStatus` as "Minor Alchemist Cauldron", the first
  cauldron in the sheet that declares it. The live row carried
  `ElixirOfDexterity_Z2`, so the granting item comes first. 48 items share
  `ItemStatus`.
- Live probes 2026-09-16: the status duration field is frozen (2784.43 s
  stayed 2784.43 for 20+ s; 8.43 s stayed 8.43 for 40+ s). It is the effect's
  total duration, not a countdown; the game stores no remaining time.
- Live 2026-09-15: a pet is an `ent.Foe` whose `owner_addr` is the inspected
  hero. `is_player_owned` alone is not enough because another player's pet of
  the same species is also player-owned.
- `party_stats.py` shows Critical Chance under Critical rating because the
  sheet shows that number; the conversion is measured (see
  `stats.crit_chance_pct`) and the row is absent when the level has no
  measured base.
- Party sprite tile (2026-09-26, Water Infusion buff row): an atlas cell is
  opaque and a third of the skills sheet is dark. At 22 px,
  `Shield_OrbitWater_P_StatusBlockBuffed` has corner RGB(10,25,59) (luma 23)
  against card PANEL #1b2024 (luma 32); only 5% of that cell is bright, and
  217 of 652 skill cells average under luma 90. The standard accent tile
  plus 1 px border at 55% gives the sprite a frame, and `trim=True` fills
  small sprites. The fallback glyph uses the same accent.
- Buff row icon (`party_page._party_buff_row`): use the granting item's
  sprite first (for example `Whetstone_Status` -> Whetstone item sprite). For
  a shared status, use the live item that granted it; the sheet's own
  `ItemStatus` answer would pick one arbitrary item's sprite. Then try the
  buff id on the skills sheet. The parenthetical goes on its own line under
  the name; the name is elided to one line. Each row is its own Card matching
  the other cards.
- Raw status id: it is the sheet's key, not information about the hero, so it
  is not printed under the buff row and not shown as a tooltip. The refresh
  loop removed it 2026-09-26.

### Secret orbs and gatherables (`ui/overlays/dungeon_overlay.py`, `entity_gather.py`)

- `dungeon_overlay._refresh_dg_orbs()` (2026-09-19): "dungeon Hide Collected
  does nothing" was fixed by trusting the game's own element state —
  `Enabled` = up, `Disabled` = collected (see `docs/CHEST_ORB_LOGIC.md`,
  verified live). It is read every tick and needs no history. The `currentFx`
  glow remains the second signal for orbs whose state cannot be read.
- 2026-09-18 hardening for "red collected orbs keep coming back": read the
  fx pointer only when the reflected offset and plausible pointer check pass.
  A garbage read at the drifted hardcoded slot read True for every orb and
  un-did the persisted done list one tick at a time. Untrusted reads are no
  opinion; two consecutive trusted live reads are needed to un-mark an orb;
  a vanish near the orb's last position is the fallback. The disk delta
  re-reads the file first.
- `entity_gather.py` gatherables: a row must be an id the gatherable tables
  name because the scene's `is_gatherable` also catches other interactibles.
  Live 2026-12-07: a Rogue's thrown dagger (`Rogue_Dagger`) split to base
  name "Rogue" and showed as a plant row wearing a player class.
- `entity_gather.py` world orbs: session memory of seen glow is class-level
  so it survives ticks; the old per-tick local set could never mark an orb
  that loaded already dark (collected in an earlier session). Live-verified
  2026-12-10: 24 already-collected orbs in range read dark.
- Live scan 2026-12-10: 14 collected orbs 52-157 m out read Disabled+dark and
  stayed uncollected under glow-history-only marking. The exact `Disabled`
  state marks at any loaded range, matching `dungeon_overlay` and FxSync.

### Recipe scroll footer (`ui/pages/items/detail.py`)

- Reported live 2026-12-13: the recipe scroll footer is named after the
  crafted piece because the sheets give the scroll no readable name of its own
  (it reads as its raw id), so the line says "Ring of Yet'Aylor Swift
  Scroll". It is the same line the Craft page card footer draws.
