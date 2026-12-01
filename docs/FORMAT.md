# Horizon Forbidden West save format (PC)

Tested with game version 1.5.80.0 (the build string in the save reads `HRZ2-PCR 80/9966125`). Offsets are hex unless
they are byte counts. All numbers are little endian. "Verified" means checked against what the game showed; names of
fields that are not in the embedded schema are this project's own, and some are guesses (marked as such).

## File

| Offset | Content |
|---|---|
| 0x000 | `GGDS`, u32 version (1), u32 `0x0644f4a9` (the same in every save, not a checksum), u32 body size, u32 PNG size |
| 0x014 | title, char[128]: `<tracked quest> - Level <n> - h:mm:ss`, or `... - Boss Battle Autosave - h:mm:ss` |
| 0x094 | kind, char[256]: `Manual Save`, `Quick Save`, `Autosave`, `Boss Battle Autosave` |
| 0x194 | body (body size bytes) |
| end | PNG thumbnail, 480 x 270 (only a stub in quick saves) |

The first part of the title is the **tracked quest**, not the region.

Nothing is compressed or encrypted, except the tiles of the map reveal block (LZ4).

## Body

Offsets are relative to the start of the body.

| Section | Where | What |
|---|---|---|
| fixed start | 0x000 | build string, then bytes that are **not parsed** |
| objects | 0x1fc .. `a` + 0x200 | the object stream. The player position (3 x f64) sits at 0x200 |
| object index | directly after | list of all objects by type (below) |
| pre-schema refs | | u8 n, n x (u8, reference) |
| type count | | u8 number of types, `00` |
| schema | | type list (below) |
| ref list | | count x reference (below), then `01 01 00 00 00`, u32 string table size (0x2000) |
| string table | | NUL-separated type, field and value strings |
| name index | | u32 n, n x (u32 hash, u32 string offset) |
| GUID table | .. end - 8 | 16-byte GUIDs in count-prefixed groups |
| trailer | last 8 bytes | u32 `a`, u32 `b` (below) |

`ggds.sections()` locates the string table by its first-used strategy name
(`AlwaysLoadedStreamingStrategyInstance`); the u32 before it is its size.

## Compact integers

| Reading | Rule |
|---|---|
| unsigned (counts, ids, string offsets) | byte < 0x80: the value; `81` + u16; `80` + u32 |
| signed | `81` + i16; `80` + i32; any other single byte is an i8 (`ff` = -1) |
| GUID table counts | byte < 0x80: the value; `81` + u16; `82` + u32 (assumed, never seen) |

## GUID table and references

257 groups (the first is empty), each `count` + count x 16 bytes. It parses exactly to the end of the section.

A reference in the object stream is **2 bytes `(index, bucket)`** and means `groups[1 + bucket][index]`. `ff ff` is
null. The raw two bytes change between saves whenever a GUID is inserted in front of them, so compare saves only
after resolving. Most GUIDs are the same bytes as object GUIDs in the game files. Others are runtime ids of world
entities; how the game computes them is described in [RESEARCH.md](RESEARCH.md#runtime-ids).

It looks random (uniform bytes, no repeats) only because every id appears once.

## Embedded schema

Every save describes its own types. The type list starts at the string offset of `FactDatabase` followed by
`00 00`. Each entry:

```
name (string offset), u8 field count
per field:  00, type, 00, category, 00, name    (three string offsets)
entries are separated by 00
```

The reference save has 58 types; older saves of the same game version have 56 or 57.

- **The type byte in an object header is the index into this list.** Indices differ between saves, so always look
  types up by name.
- Field order and field types match odradek's `types.json`. The decoder needs that file for enum sizes and names.

## Values

| Schema type | Encoding |
|---|---|
| `GGUUID` | 2-byte reference |
| `int`, `int32`, `int16`, `int8` | signed compact int |
| `uint32`, `uint16`, `uint8` | unsigned compact int |
| `uint64`, `int64`, `float`, `double` | fixed size |
| `bool` | u8 |
| enum | fixed size from `types.json` |
| `String` | `00` + string table offset |
| `StreamingRef_*` | String + reference + u8 flags (`07` when set) |
| `Array_T` | count + elements |
| `Ref_T`, `cptr_T` | object |
| compound by value | type byte + fields |
| `WorldTransform` | u8: `01` not set; `02` quaternion 4 x f32 + position 3 x f64; `06` position only |

An **object** is `id, 01, type byte, fields`, or `00` for a null pointer. Some objects are only `type byte, fields`
(no id): `QuestSystem.Story` and every top-level system after `QuestSystem`.

### Enums

`EActivityMedalType` has the value 0 in saves although the type dump only names 1..3. It means "no medal yet": a
hunting ground trial that is running, or won but not yet rewarded.

## Object section, in order

| Block | Notes |
|---|---|
| header | see below |
| FactDatabase | custom serialization |
| fact tail | two short lists, meaning unknown |
| world clock | not in the schema |
| QuestSystem | schema fields + custom tail |
| HabitatSystem | no schema fields: n x (ref, u8) |
| CountdownTimerManager | no schema fields: n x (ref, object) |
| WorldEncounterManager | no schema fields |
| MenuBadgeManager | no schema fields |
| EconomyManagerRestoreState | merchants, loot containers, rolled loot, seeds |
| player key | `String "player"`, u8 (`04` or `06`), u8 `01` |
| PlayerRestoreState | components: inventory, equipment, progression, tools, stash, ... |
| map reveal | not in the schema |
| ChallengeManagerRestoreState | challenge states; ends exactly at the section end |

Top-level systems appear in the order of the schema's type list. After `QuestSystem` each one is a bare type byte
followed by its fields. **Do not tell the two object forms apart by looking for the `01` of a header:** the first data
byte of a system can be `01` as well. The object section ends at `a` + 0x200; very early saves finish with a block
that lies entirely in its last four bytes.

The two bytes after `"player"` are not understood. The raw bytes of this block differ between saves only because the
string table offset of `player` does.

### Header before the facts

```
u32 | 3 x f64 player position | object handle (02) | ref (ff ff = none) | u8 | 3 x f64 position
| 24 bytes (zero, or a third position) | 2 bytes | streaming strategy data | SceneManager
```

The **streaming strategy data** (about 500 to 2200 bytes) is not decoded. **SceneManager** is a count followed by
that many references and ends exactly where the facts start; it lists the world entities that have saved state. The
decoder finds it as the earliest such list. The overall order follows what
[HZDCoreEditor](https://github.com/Nukem9/HZDCoreEditor) documents for Horizon Zero Dawn; the HFW details differ.

### FactDatabase

The game's global fact store: quest flags, trophy progress, collectables, statistics.

```
count, then per context:  context ref | u32 6 | 6 lists, each u32 count + entries
  0 enum:  fact ref, enum entry ref
  1 int:   fact ref, i32
  2 float: fact ref, f32
  3 bool:  fact ref, u8
  4 vec:   fact ref, 4 x f32
  5 pos:   fact ref, 3 x f64
```

A context is a game object (global context, trophy system, collectable manager, ...) or a runtime entity id.
A fact that is missing was never set (false / 0).

The first context is found by searching for a record count followed by exactly that many well-formed records.

**Fact tail:** count x (ref, signed compact int, u8), then count x (ref, 3 x f64).

**World clock:** `ref | u64 | f32 | u64 | f32 hour of day (0..24) | u32 | u8 | 2 x f32 | count | count x ref | 00`.
Only the hour is certain; the u32 is probably the in-game day.

### QuestSystem

`Story` holds one `QuestSave` per quest (quest, state, start and progress times, run state) and one representation
per quest (tracked flag, objectives). Two custom parts:

- QuestSave: count x (section ref, u8 state `0 Unavailable, 1 Available, 2 Completed, 3 Blocked`, ref, f32)
- representation: count x (objective ref, QuestObjectiveSave object)

#### Generated quests

`DynamicQuestManager.Saves` holds one `GeneratedQuestSave` per active job. **Each one is followed by its own list**
before the next job starts:

```
GeneratedQuestSave (schema fields) | count k | k x (machine entity resource, generated id)
```

These are the machines the job asks for. With a single job this cannot be told apart from one list stored behind all
jobs; saves with several jobs at once show the interleaving. (Seen with four jobs in two saves of the older build.)
The decoder keeps the list on the job (`Machines`) and repeats all of them in `QuestSystem["JobMachines"]`.

#### QuestSystem tail

After the schema fields come seven counted lists:

| List | Entries |
|---|---|
| 0 upgrade jobs | job quest id, StreamingRef to the inventory item |
| 1 | empty in every save so far |
| 2 trading jobs | generated quest id, transaction requirements, StreamingRef to the trading definition |
| 3, 5, 6 | (spawn point, owner, u8): spawn points a quest script holds |
| 4 | empty in every save so far |

### WorldEncounterManager and MenuBadgeManager

- WorldEncounterManager: 3 x f64 (the player position) | count x ref | count x (ref, u64). The timed entries look
  like encounter cooldowns (unverified).
- MenuBadgeManager: count x ref | k lists of refs (14 in all test saves) | two counts, both 0. Probably the "new"
  badges of the menus; list 13 receives each newly bought skill (verified).

### PlayerRestoreState

Its components are normal schema objects. Verified meanings:

| What | Field (`ComponentRestoreStates[...]`) |
|---|---|
| carried items and stash | `InventoryRestoreState`, `InventoryOverflowRestoreState` (`Resource`, `Amount`) |
| item upgrade level | `ItemUpgradeRuntimeDataRestoreState.UpgradePathIndex` (0-based, -1 = none) |
| socketed coils and weaves | `ModdableItemRuntimeDataRestoreState.SocketedModificationItemStates` |
| sold items (not owned) | `BuyBackRestoreState` |
| skills | `AvailablePerkPoints`, `BoughtPerks` |
| medicine pouch | `StoredSegmentCount` |
| equipped gear | `EquipmentSlotRestoreState`, see `hfwsave/equipment.py` |

`PlayerRestoreState.WorldTransform` equals the header position. Autosaves keep the position of the last save point.

### Map reveal (fog of war)

```
u8 n | n x ( u8 counter | u8 slot | side | length | LZ4 block -> side x side 8-bit pixels )
u8 m | m x ( u16 key | u8 flag | 3 x f64 world position ) | u16
```

There are 87 tiles in all test saves: 86 of 16 x 16 and one of 256 x 256. **Slot 190, the 256 x 256 tile, is the fog
of war: 64 m per pixel, the image's top-left corner is world (-8192, 8192), world y grows towards the top**
(verified: walking south of a campfire brightens exactly the pixels there). The other tiles and the points are not
explained; the points are not the player's map markers.

## Blocks around the schema

### Object index

Starts exactly where the object stream ends.

```
count (38 in a recent save), then per entry:  String type name | count k | k x object id (unsigned compact int)
```

It lists **every object that has an id**, grouped by type. In all test saves the listed ids are exactly the ids of
the decoded objects, each once, with the same type name. The one exception, the same in every save: id 1 is listed
as `Story` and decodes as `QuestSystem`. This makes it a completeness check that comes with every save.

### Pre-schema refs and type count

```
u8 n | n x ( u8 value | reference ) | u8 number of types | 00
```

In the test saves n is 2 or 3 and the values are 2, 4 and 6. The same three GUIDs appear in all of them (the third
only when n is 3), every one of them resolves; what they are is unknown. Observed, not explained: the first byte of
the player key block was always 2 x n (4 in 365 saves, 6 in 76).

### Schema layout

Per type: name (string offset), u8 field count, then every field string (type, category, name; three per field) with
a `00` in front of it. Entries are separated by `00`; there is none after the last one. This is the layout the round
trip writes, and it reproduces every test save.

### Ref list

Starts after the last schema entry.

```
count (141 to 395) | count x ( String ""  | reference ) | 01 01 00 00 00 | u32 string table size
```

Every reference resolves to a GUID. What the list is for is unknown.

### String table and name index

The string table has a fixed size (`0x2000`), is zero where unused, and holds one empty string between other strings
(offset 146 in the test saves), which all empty `String` values point to. The name index has **one entry per string,
the empty one included**:

```
u32 n | n x ( u32 hash | u32 string offset )
hash = CRC32C (Castagnoli) of the string, start value 0, no final XOR, top bit cleared
```

Verified on 117,581 entries of 441 saves, without exception. The order of the entries is not explained.

### Trailer

Both values are counted from `0x200`: `a` + `0x200` is the end of the object section, `b` + `0x200` is the start of
the string table header (the `01 01 00 00 00` behind the ref list).

## Strict mode

`decode(path, strict=True)` reads from the FactDatabase to the end of the object section without any search. Every
block must start where the previous one ended. It raises on:

- an unresolved reference
- a non-finite float
- an unknown enum value
- a string offset that is not the start of a string
- an unknown `WorldTransform` flag
- an array longer than the file
- a compound type byte that does not match the schema
- a duplicate fact context
- a wrong block order or a wrong end
- a player key block with other values than those above
- an object index that does not list exactly the decoded objects, or lists one under another type
- a type count that does not match the schema
- a ref list that does not end exactly at the string table header
- pre-schema refs that do not fill the space before the type count
- a name index with a wrong hash, a duplicate or missing string, or a string table that holds anything else
- a trailer `b` that does not point to the string table header

`holes` reports the unparsed range inside the object section: the streaming strategy data. **It is not the only
unparsed range of a file:** `coverage()["unread"]` (normal mode) lists every one, including the fixed start.

What strict mode does **not** prove: the starts of the FactDatabase and of the SceneManager list are still found by
search; ints, bools and bytes have no plausibility check; and reading a field correctly says nothing about what it
means.

## Round trip

`hfwsave.rebuild.verify(path)` decodes a save in strict mode, writes it back **in memory** and compares. The encoder
does not get the original bytes: only the decoded values and these blocks, which are copied unchanged:

| Copied | Why |
|---|---|
| fixed start behind the build string | not parsed |
| streaming strategy data | not parsed |
| LZ4 streams of the map tiles | decoded, but compressing again need not give the same bytes |
| thumbnail | PNG image behind the body |

A round trip shows that nothing was dropped or changed on the way from bytes to values. It does **not** show that the
values are cut correctly (two bytes read as one 16-bit number would pass) or that their meaning is right. A few
things are written by convention rather than from a stored value: constant bytes such as the `02` object handle in
the header, the `u32 6` of each fact context and the two zero counts of the menu badge manager, the shortest form of
every compact integer, and the flags byte of a `StreamingRef` with an empty path (`07` if the reference is set,
`00` if not). If a save did any of these differently, the round trip would fail on it. The order of the name index
entries and of the GUID groups is kept as read.
