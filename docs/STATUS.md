# Status (v0.2.0)

Test set: 441 saves from one playthrough on the PC version, game version 1.5.80.0 (manual, quick, auto and other
automatic saves). The saves are not part of the repository.

| Measure | Result |
|---|---|
| saves decoded | 441 / 441 |
| saves passing strict mode | 441 / 441 |
| object section parsed | min 99.0 %, median 99.7 %, max 99.8 % |
| whole body parsed | min 99.1 %, median 99.5 %, max 99.6 % |
| decoded objects match the save's own object index | 441 / 441 |

"Parsed" means a decoder actually read the bytes without an error. It does not mean that every value is understood.
Version 0.1.0 counted some bytes as explained that nothing read (and did not list two unread regions); its body
percentages are not comparable.

## Bytes that are not parsed

| Where | Size per save |
|---|---|
| name index entries | 2,040 to 2,264 bytes |
| streaming strategy data (header) | 501 to 2,231 bytes (median 617) |
| fixed start, after the build string | 476 bytes |
| between object index and type count | 7 or 10 bytes |
| trailer `b` | 4 bytes |

`python cli.py <save> --coverage` lists them for any save.

## Decoded

- file header, thumbnail, player position
- the GUID table and the embedded schema
- the object index (all objects by type) and the ref list behind the schema
- FactDatabase (quest flags, trophy progress, collectables, statistics, discovery state)
- quests: state, times, sections, objectives, tracking
- merchants, loot containers, rolled loot
- player: inventory and stash, upgrade levels, socketed mods, equipment, skills and level, tools, medicine pouch
- challenge states (completed, medal, best time)
- the list of world entities with saved state
- map reveal tiles, including the fog of war

**Meanings verified in game** (test series with screenshots): fog of war, quest tracking, inventory and stash
amounts, medicine pouch, skill points and bought skills, the "new" badges of skills, machine scan and kill counters,
player position. Other field names come from the save's own schema and are very likely right, but have not all been
checked one by one.

**Output is GUIDs, not names.** Names of items, quests and places live in the game files. This package does not
read them and ships none of them.

## Known gaps

1. **Streaming strategy data** in the header: format open. There is an unproven but strong lead, see
   [RESEARCH.md](RESEARCH.md#streaming-block-open).
2. **Other unparsed bytes:** name index entries, fixed start, the bytes before the type count, trailer `b` (table
   above). They have had little or no attention so far.
3. **Two searched start points:** the FactDatabase and the SceneManager list are located by search instead of being
   read from the structure in front of them.
4. **Unknown meaning:** the ref list behind the schema, the two bytes of the player key block, the two lists after
   the facts, most of the world clock block, WorldEncounterManager's timed entries, MenuBadgeManager's other lists,
   the small map tiles and the map points, one byte per spawn entry in the quest system tail.
5. **Not stored or not found:** custom map markers (setting and removing them changes no decoded field).
6. **Runtime ids** (fact contexts, loot containers) are computed by the game. The rule is known and documented in
   [RESEARCH.md](RESEARCH.md#runtime-ids), but not every id resolves yet, and the package does not map them to places
   because that needs data from the game files.
7. **Quest system tail with two active jobs** has never been observed; strict mode would fail if the assumed layout
   is wrong.
8. `profile.dat` has never been examined.

Suggestions for closing these gaps: [RESEARCH.md](RESEARCH.md#open-problems-and-next-steps).

## Not tested

- saves written by other game versions. Saves from an older 2024 version have **no embedded schema** and are **not
  supported**
- PlayStation saves, and PC copies from stores other than the one the test set came from
- content the test playthrough has not reached: new content may bring unknown enum values or custom blocks. The
  normal decoder then reports a gap; strict mode reports the failing block and offset

A report of a failing save is useful: run `python cli.py <save> --strict` and include its output. It contains the
quest title, the block name and an offset. Do not post the save itself unless you are comfortable sharing it.
