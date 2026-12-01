# Research notes

Everything that was tried on Horizon Forbidden West saves, including dead ends, so that you do not have to repeat
it. The resulting format is in [FORMAT.md](FORMAT.md), the current numbers in [STATUS.md](STATUS.md).
All offsets, addresses and observations refer to the **PC version 1.5.80.0** (build string `HRZ2-PCR 80/9966125`).

## Overview

| Problem | State |
|---|---|
| Compression / encryption | none (only the map reveal tiles are LZ4) |
| GUID references | solved |
| Field names and types | solved: schema embedded in every save |
| Custom serialization | solved for the blocks listed in [FORMAT.md](FORMAT.md) |
| Fog of war | solved |
| Object index and ref list around the schema | structure solved |
| "6 unknown bytes" before `PlayerRestoreState` | structure solved: `"player"` + 2 bytes |
| Runtime ids (discovery, loot containers, equipment) | rules solved; some ids unresolved |
| Streaming block in the header | **open** |
| Name index, pre-schema refs, trailer | structure solved (hash: CRC32C variant) |
| Byte-exact round trip | works on 441 / 441, with map tile streams and two unparsed blocks copied |
| Fixed start | **not parsed** |
| Start of FactDatabase / SceneManager | found by search, **open** |
| Meaning of several fields | **open** |
| Custom map markers | not found in the save |

## Techniques that paid off

- **Test pairs:** save, do exactly one thing, save, write down what you did.
- **Resolve GUID references before diffing** (see below).
- **Diff decoded trees, not bytes,** once a decoder exists: changed facts with names, changed fog pixels, differing
  fields per system.
- **Keep every distinct save.** Auto and quick saves get overwritten. Saves of one playthrough are nearly identical
  and compress extremely well when packed together. Rerun all of them after every decoder change.
- **Join against the game data.** A local database of the game's data objects (GUID, type, fields, texts,
  references) turns "unknown GUID" into a named fact, item or quest.
- **Strict mode** instead of trusting a coverage number.
- **Try the primitives you already know on every unknown byte first:** string offset, GUID reference, compact int,
  count + list. Do this before looking for a counter that matches a number or inventing a meaning.
- **List every unparsed range** instead of reporting only a percentage.

The binary diff used early on works per section and re-synchronizes on 24-byte windows that are unique in the second
file; a generic diff library was not practical for these blobs.

## Container

| Observation | Conclusion |
|---|---|
| large parts of the body look uniformly random | not compression or encryption: a table of deduplicated 16-byte GUIDs, so nothing repeats |
| two saves a minute apart: per changed GUID group, count +1 and exactly one inserted 16-byte id | proof of the above |
| the u32 at 0x008 (`0x0644f4a9`) | identical in every save, so not a checksum; meaning unknown |
| text at 0x014 looks like a region name | wrong: it is the **tracked quest** |
| `PlayerRestoreState.WorldTransform` | equals the header position; autosaves keep the last save point, not the live position |

## GUID references

A reference is 2 bytes `(index, bucket)` into the save's own GUID table. **The raw bytes shift whenever a GUID is
inserted**, so a byte diff of the object section is full of false changes. Resolved, they are stable. Most are
identical to object GUIDs in the game archives. HZD reads the same thing as an i16 `(table << 8) | index`,
-1 = null.

## Object stream and schema

### Dead ends

| Tried | Result |
|---|---|
| pattern search for item records (`00 81 92 00 \| ref \| 07 \| n`) | first version paired each count with the **previous** item's ref: counts right, items off by one. The ref comes after the count |
| splitting objects by a chain of rising object ids | works only for part of the stream; guessed boundaries lose upgrade levels, count sold (buy back) items as owned and miss the stash |
| assuming the type bytes come from an engine type registry that is not in the save | wrong: they index the schema embedded in the same save |
| reading `81 92 00` as an opaque marker | it is an empty string: `00` + string table offset |
| treating 0x82 as the 4-byte integer prefix in the object stream | the object stream uses `80` + i32 (seen for values > 32767); `82` never occurs there |

### The embedded schema

Every save carries a type list with type, category and name of each field. The type byte of an object is its index in
that list. Field order and types agree with odradek's `types.json`, which also supplies enum sizes and names.
One generic reader then covers most of the file.

Traps:

- type indices differ between saves (56, 57 and 58 types seen): always look types up by name
- the string offset of the first type name (`FactDatabase`) differs between saves; hard-coding it breaks some saves
- `WorldTransform` has three variants. Reading it as a fixed 60 bytes broke the horse state and hid the whole player
  state
- an older 2024 build (`38/9660601`) carries a schema too, with partly different types, and reads with the same
  decoder. Facts in these notes were established on the current build unless stated otherwise

## Custom blocks

| Block | Notes and traps |
|---|---|
| FactDatabase | largest block (about 100 KB in an early save, with about 1,900 contexts). Contexts are game objects or runtime ids. All fact GUIDs resolve in the game data |
| lists after the facts | `(ref, compact int, u8)`: the int is mostly -1; early saves have 2-byte values (`81` + i16), which crashed a first version that assumed one byte |
| WorldEncounterManager, MenuBadgeManager | no schema fields. Misread, the following bytes decode as a character progression state; because systems come in schema order, the walker then **silently skips economy, inventory and player** |
| any custom list | check the length against the file size: during a resync, garbage lengths made runs take minutes |
| QuestSystem tail | see below |
| map reveal | not in the schema. u8 n + n LZ4 blocks + points. Decompressing to exactly side x side bytes is also the proof that the position is right |

### QuestSystem tail: a wrong solution that passed every test

1. One save had a stray `00` before the next system. It could have been a byte of the last entry, an additional list
   or a separator. One sample cannot decide this.
2. A series (no job / workbench job created / tracked / abandoned) gave a layout with a trailing u8 on two entry
   types. **It passed all 97 saves available.**
3. With 323 saves, 17 failed strict mode. Part of that was the tail: the "extra byte" was really the count of
   an empty list, and what had been read as list 0 is the machine list of the one active job.
4. The corrected layout ([FORMAT.md](FORMAT.md#questsystem-tail)) reads old and new saves. All spawn entries
   resolve to spawn point objects in the game data.

5. **That was still wrong.** The machine lists are not part of the tail: **every job is followed by its own list.**
   With one job, "list behind the job" and "first list of the tail" are the same bytes, so every available save agreed.
   It showed on 2024 saves with four jobs at once, which failed with `varint 0xa0`: the second job was expected where
   the first job's list stood. A decoder with the old rule would also fail on a current save with two jobs.

Lesson: when a rule has only ever been tested with a count of 0 or 1, its position relative to the counted things is
untested.

The normal decoder skips an unreadable tail by finding the first position where the four following field-less
systems decode back to back under strict checks, so that one wrong assumption there does not lose the player state.

## Normal mode lost blocks that strict mode read

On several early saves strict mode passed, yet the resyncing normal mode returned no player state at all. Nothing had
noticed: tests compared the two modes only where both had a result.

| Cause | Fix |
|---|---|
| the walker told "header" from "bare type byte" by looking for `01` after the first byte; a system whose first data byte is `01` was read as a header | after `QuestSystem`, read every system as a bare type byte, as strict mode does |
| the last walk stopped 4 bytes before the end of the object section; very early saves have a whole block there | walk to the real end |
| gap reports and ghost objects of the first walk survived after the second walk had read the same bytes properly | drop everything the first walk met from the map block on |

The tests now require for **every** save that normal mode has all core blocks, returns the same values as strict mode
and contains no system that strict mode does not.

## Header before the facts (open)

Known layout: see [FORMAT.md](FORMAT.md#header-before-the-facts). What else was observed:

| Observation / attempt | Result |
|---|---|
| test pairs with a single action | useless here: thousands of bytes change and the length changes, because lists of runtime entities get re-sorted |
| SceneManager list | every runtime fact context of a save (2,297 in one measured save) is in it: it is the list of world entities with state |
| finding the SceneManager list | take the **earliest** list that ends exactly at the facts; later hits are two ref bytes inside it that look like a count |
| streaming data | 4-byte entries (two u16, or two refs); the second value is often one of a few numbers (0, 38, 76, 332, ...); then `(ref, u8)` entries |
| further structure seen | after 26 zero bytes: 7 u32 values that were the same in all saves examined at that time (90, 40, 184, 109, 189, 151, 24), then lists of `(ref, ref)` with a repeated second ref and sorted lists of runtime ids |
| HZD grammar: strategy type name + GUID + data; tile based strategy = n x (GUID, GUID), then n x (GUID, u8, GUID) | does **not** fit as is: the second value is not always a valid GUID reference |

## Streaming block: open

See "Header before the facts" above for what was observed.

**Lead, not proven (found after the notes above):** the second value of the 4-byte entries looks like a **string
table offset of a strategy type name**.

- every string table contains four strategy type names that the schema never uses, at the same offsets in all 441
  saves: `AlwaysLoaded...` 0, `GraphProgram...` 38, `AreaBased...` 76, `TileBased...StreamingStrategyInstance` 111
- the frequent second values 0, 38 and 76 are exactly the first three of these offsets
- the "332" noted above is `4c 01`: probably offset 76 followed by a separate byte `01`, not a number of its own
- matches of these offsets come in runs by strategy (AlwaysLoaded, GraphProgram, AreaBased), with TileBased followed
  by other data, then further shorter runs
- **not** explained by this: the seven u32 values at the start (90, 40, 184, ...). They are not string offsets: 40
  and 90 point into the middle of a name

If this holds, the block is a list of (strategy name, reference) pairs with extra data per strategy, close to what
HZD does. Next: parse it as such in every save, settle the order within a pair and the role of the extra byte, and
find the counts that delimit the runs.

## Name index, pre-schema refs, trailer

| Question | How it was solved |
|---|---|
| name index hash | the empty string has hash 0, so start and final XOR had to cancel. Candidates tested against all (hash, string) pairs of one save: CRC32C with start 0 and no final XOR matched **140 of 271**, every other candidate at most 1. Half matching pointed at one bit: the **top bit is cleared**. Then 117,581 / 117,581 over all saves |
| 7 or 10 bytes before the type count | tried the known primitives: `1 + 3n` bytes = u8 count, n x (u8, reference). All references resolve |
| trailer `b` | compared with every landmark over all saves: its distance to the string table is constant (521), so with the same `0x200` base as `a` it is the start of the string table header |

The candidates that were tried and failed for the hash: zlib CRC32, CRC32C with the usual start and final values,
with and without the terminating NUL, FNV-1, FNV-1a, MurmurHash3-32 with seeds 0 and 42.

## Round trip

Writing a save back from the decoded values found what no read test could:

| Found by the round trip | Detail |
|---|---|
| a value that was marked as read but thrown away | 2 bytes in the object header |
| a wrong idea of the schema layout | the decoder tolerated an optional `00`; the real rule is "a `00` in front of every field string, entries separated by `00`" |

After those two fixes all test saves came out identical. Make the encoder **blind to the original bytes** (it only
gets decoded values and a named list of copied blocks), otherwise the test proves little. And check that it can fail:
changing a single decoded value (an item amount, the hour of day, one id in the object index, ...) must change the
output. Limits of the proof: [FORMAT.md](FORMAT.md#round-trip).

## Solved late: three blocks and a lesson

All three were checked on 441 saves.

| Block | What it is | Why it was missed |
|---|---|---|
| "6 unknown bytes" `00 81 xx 00 04 01` | `String "player"`, u8, u8 | `xx` was read as a number that "grows over the playthrough" (175 to 217) and was correlated with quest, object, merchant and container counts. It is the **string table offset** of `player`, which moves when strings are added (for example while a workbench job exists) |
| 3 to 7 KB after the objects | object index: type name, count, object ids | the coverage number did not count it, but it was never **listed** as a gap |
| 1 to 2 KB after the schema | count x (empty string, reference), up to the string table header | the same |

The 98.7 % "body explained" of the first version hid both regions in its remaining 1.3 %, and counted the fixed start
as explained although nothing read it.

The object index is worth knowing about early: it lists every object id with its type, so it **proves for every
single save that no object was missed or invented**.

## Strict mode findings

The normal decoder resyncs after errors, which is robust but hides misreads. Reading strictly (no search, raise on
implausible values, [checks](FORMAT.md#strict-mode)) found:

| Finding | Symptom before the fix |
|---|---|
| the object section ends at `trailer.a + 0x200`, not `+ 0x1fc` | last challenge's best time cut off |
| top-level systems after QuestSystem have no object id | `0a 01` ("one timer") read as an object header, 23 bytes lost |
| third `WorldTransform` variant `06` (position only, bit-equal to the header position) | one save failed |
| "ghost object" in 23 saves | a resync hit inside compressed map data looked like a valid object |
| `EActivityMedalType` 0 is not named in the type dump | running or unrewarded trials failed |

When writing such checks: do not loosen one to make a save pass.

## Verified meanings

| Test | Observation |
|---|---|
| sell and buy | shard amount equals the on-screen number at each step |
| medicine pouch | `StoredSegmentCount` 2 -> 3, screen shows 3/10 |
| buy three skills one by one | skill points 4 -> 2 -> 1 -> 0; `BoughtPerks` gains the three skills; MenuBadge list 13 too |
| track / untrack a quest | one `Tracked` flag and the tracked quest history change |
| walk into unexplored area without discovering anything | only map tile slot 190 changes: 14 pixels brighter, directly south of the campfire. 52 of 56 save positions lie on revealed pixels |
| scan a machine | collectable facts and a trophy counter rise (not for the Apex variant) |
| kill two machines | three global integer facts rise by 2 |
| open a small supply chest | stash amounts grow by the content; one loot container becomes empty |
| upgrade levels of ammo pouches | equal the game's own ammo capacity facts in all saves |
| loot containers over time | an entry appears when you come close (loot gets rolled); no entry disappears, no empty one refills. Machine loot is not in this list |
| discovery states over time | "discovered" never goes back |
| trophy facts | values only appear and grow; a missing fact was never set; they agree with rules computed from quests and level |

**Falsified:** the world points in the map reveal block are not custom map markers (unchanged when markers are set or
removed). Markers change no decoded field.

Hunting ground trials: while running or unrewarded, the highest medal is 0; the reward sets it. A stopped attempt
removes its state from the list. Fighting pit states only hold a best time; retries leave no trace.

## Runtime ids

Discovery states, loot containers and other world state are keyed by ids that exist in **no** game file. They are
version 3 (MD5 based) UUIDs. The input GUIDs come from the game data, so this is not part of the package.

### The rules

```
v3(a, b) = MD5(a || b)            a, b: 16 raw bytes, same byte order as in the save
           then  h[6] = (h[6] & 0x0F) | 0x30
                 h[8] = (h[8] & 0x3F) | 0x80
```

For an object with GUID `u` inside nested prefab instances (`ScenePrefabInstance`, also `PrefabInstance`),
outermost first: `x = v3(outer, v3(inner, u))`. Outside of prefabs, `x = u`.

| Rule | Runtime id | `u` is |
|---|---|---|
| discovery state of a place | `v3(x, 16aa950a-6762-45ff-9ea8-418d51f19741)` | the landmark: `DiscoverableArea.DiscoverableObject` (also markers / spawn points of a place) |
| placed entity, incl. loot containers | `v3(963c1d4d-08d0-4b71-bd2a-e5b60f72800b, x)` | an `EntityPlaceHolder` |
| spawn point entity | `v3(705a08a7-7680-4303-bbf6-bbbf58fc1359, x)` | a spawn point |
| object in a prefab instance | `x` | any object |
| static object with state | `u` | the object itself (scenes, activity medals, global contexts) |
| equipped item | `v3(81096d2d-ee66-4ef6-b74c-ea5fbd8293af, u)` | `InventoryItemRestoreState.ObjectUUID` (see `hfwsave/equipment.py`) |

Note the argument order: the constant comes **second** for discovery and **first** for the others.

The equipment constant was found differently: it is the only 16-byte value in the data sections of the executable
that explains all 17 equip ids seen in the test saves. **That brute force over the data sections is cheap and worth
trying for any other `v3(constant, id)` relation.**

### Discovery state and loot

The discovery state is the enum fact `c4873a8d-a6a0-4824-a8ab-75f2b59aa5f1` in the context given by the first rule:

| Value | Meaning |
|---|---|
| `e4f599c9-6240-44f2-bded-b8d74f74c8d9` | indicated (shown as "?") |
| `04896e2c-e73b-48bd-bb9b-8a8016605114` | discovered |
| no entry | unknown |

(GUIDs written in the byte order of the decoder's hex output.)

A loot container is an `EntityPlaceHolder` whose `EntityResource` has a `LootComponentResource`. In
`LootContainerStates` an empty item list means looted.

### Measured

Computed offline from the game data, without a running game:

- all five pairs known from test saves are reproduced
- all rules together: 2,642 of 3,100 runtime ids of one save (1,332 placed entities, 911 of 1,020 discovery
  contexts, 310 spawn points, 84 static, 5 plain prefab objects)
- unresolved: 94 ids of **version 4** (random, created at runtime) and 364 of version 3, including 109 discovery
  contexts
- in a later save, 780 of 886 loot containers have a match among the containers placed on a map
- distance between computed position and player in test pairs: 1.7 to 13 m (85 m for an outpost that is discovered
  on approach)

Traps when matching ids to map positions:

- the same template GUID occurs in many prefabs: use the **full instance chain**. Matching without checking the
  computed position put some places up to 8 km off
- matching by distance alone is unreliable: unrelated things often share a spot
- a prefab that stands in several places yields several places from one `DiscoverableArea`
- field workbenches share one id and cannot be told apart

### What did not work

| Tried | Result |
|---|---|
| XOR, MD5, SHA1, `uuid3`, MurmurHash3-x64-128 over 1-3 GUIDs of instance, scene, inner objects and collection chain; raw, little endian and text forms, with separators; checked against known pairs | no hit (the right inputs include a constant that is only in the executable) |
| finding the id next to its object in process memory | no world object stores its runtime id |
| MD5 over the GUIDs reachable from three campfire instances in memory (named pointers up to depth 2, 141-423 candidates each, raw / LE / hex text / UUID text, version bits masked) | about 1.3 million attempts, no hit |
| HZDCoreEditor source | no derivation (the code only creates random GUIDs) |

### How it was found

**1. Memory, read only.** The process was opened with `PROCESS_VM_READ | PROCESS_QUERY_LIMITED_INFORMATION` only
(no writing, no injection, no debugger). No anti-cheat process was observed. About 14 GB were readable. All 20
searched ids from the loaded save were present, in raw byte order, in two places:

- lookup tables with 32-byte entries: `GUID (16) | pointer to TypedFactValueContainer<GGUUID> (8) | u32 | 0`.
  The container has six sub-containers, matching the six fact lists of the save
- unaligned copies in sorted GUID lists (the save image)

No object points to the container. So the game computes the id when needed and looks it up in the table; **reading
ids from memory cannot give the mapping.**

**2. Naming code through RTTI.** The executable has MSVC RTTI: `vtable[-1]` -> Complete Object Locator, `+12` = RVA
of the type descriptor, name at `+16`. Every object in memory can be named this way.

Layouts seen on the way:

| Object | Offsets |
|---|---|
| `ScenePrefabInstance` | `+0x08` own GUID, `+0x20` position (3 x f64), `+0x70` ObjectCollection, `+0xa0` the prefab's Scene |
| `PrefabInstance` | `+0x88` parent instance, `+0x90` GUID |
| `DiscoverableArea` copies inside prefabs | static GUID at `+0x188`, pointers to `Scene` and `DiscoverableAreaResource`. One prefab's area existed 237 times, each with the same static GUID |

**3. Disassembly.** The code of the loaded image is not encrypted. Steps: find MD5 by its constants, find every place
that applies `and 0x0f / or 0x30` (UUID version 3), map those places to functions through `.pdata`, name the
functions through RTTI. Disassembler: [capstone](https://www.capstone-engine.org/).

| RVA | What |
|---|---|
| `0xf4590` | MD5 transform |
| `0x11b1d0` | `v3(a, b)` over two GUIDs |
| `0x11b2b0` | the same over data of any length |
| `0x907f30` | loads the constant of the placed entity rule (`lea rdx, [rip+X]` before hashing) |
| `0x907f60` | loads the constant of the spawn point rule |
| `0x137b3b0` | `EnabledState@DiscoverableAreaInstance` (structure from `+0x1f0`): builds the discovery context |

Live check of the discovery rule: 581 of 2,760 `EnabledState` objects in memory produced an id present in the save.

## Getting names from the game files

The decoder returns GUIDs. These notes are a starting point for turning them into names; none of this code is part of
the package. [odradek](https://github.com/ShadelessFox/odradek) is the tool to start with.

- `LocalCacheWinGame/package/**/package.00.*.core` (also `dlc/`, `patch/`) are **DSAR** containers: `DSAR`,
  u32 `0x10003`, u32 chunk count, u32 header size, u64 total size; then 32-byte chunk entries (u64 uncompressed
  offset, u64 compressed offset, u32 sizes, u8 type). Type 3 = LZ4 block, 256 KB chunks.
- An object definition starts with `GUID, 01, u32 length, u32 crc, type name\0`. Save GUIDs are the same bytes. Item
  references in saves point to `InventoryItemResource` objects.
- Localized text objects: GUID + 25 x (u16 length + UTF-8), in a fixed language order that starts with English.
- `streaming_graph.core` indexes all object groups (GUID -> group, type, spans in the package files). Type hashes are
  the low 64 bits of `murmur3_x64_128("00000001_" + type name, seed 42)`. Every span starts on an object GUID, and
  patch spans come first within a group.

## Prior art

| Project | What it gave |
|---|---|
| [odradek](https://github.com/ShadelessFox/odradek) / Decima Workshop | engine types: `types.json`, used by this decoder |
| [HZDCoreEditor](https://github.com/Nukem9/HZDCoreEditor) (Horizon Zero Dawn, same engine) | **fit:** compact integers; GUID references; block order before the facts (mount handle, streaming strategy manager, scene manager); block order after them; WorldEncounterManager and MenuBadgeManager layouts, which had been found independently; a 256 x 256 exploration bitmap = HFW's fog tile. **Do not fit:** the streaming strategy grammar; HZD has 4 fact lists where HFW has 6; HZD run-length encodes the bitmap, HFW uses LZ4. **Missing:** any derivation of runtime GUIDs |

No format here should be taken over from HZD without checking it against HFW saves.

## Open problems and next steps

Ordered from what looks cheapest. These are suggestions, not tested results.

1. **Streaming block.** Follow the string offset lead above, using only the data. Test pairs do not help here. If
   the data is not enough, find the serializer of the streaming strategy classes through RTTI and read the write code
   (`types.json` has the classes, but no fields for the `...Instance` types).
2. **Fixed start** (476 bytes). With it and the streaming block parsed, the round trip copies only the map tile
   streams, and the two **searched start points** can be turned into cross-checks.
3. **Meanings** of the blocks that are parsed but not understood: the ref list, the pre-schema refs (and why the
   first player key byte is twice their count), the order of the name index.
4. **An LZ4 compressor that reproduces the game's streams** would remove the last copied block that is not an image.
5. **Unresolved runtime ids.** Look at the remaining call sites of `v3`. Try the data section brute force described
   above for constants. Other possibilities: constants stored in game data, other nesting forms, scenes that a
   reference walk over the game data does not reach.
6. **Several active jobs on the current build.** The layout was derived from older saves; one current save with two
   jobs would confirm it.
7. **More unknown meanings** (player key bytes, world clock fields, lists after the facts, encounter timers, other menu badge lists, small
   map tiles and map points, the byte per spawn entry): one-action test pairs, compared as decoded trees.
8. **Names:** see the section above.
9. **Other versions and platforms** beyond the two builds above are untested. `python cli.py <save> --strict` shows the first block and offset
   where a layout differs.
