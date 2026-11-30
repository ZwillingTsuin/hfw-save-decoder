# Status (v0.1.0)

Test set: 441 saves from one playthrough on the PC version, game version 1.5.80.0 (manual, quick, auto and other
automatic saves). The saves are not part of the repository.

| Measure | Result |
|---|---|
| saves decoded | 441 / 441 |
| saves passing strict mode | 441 / 441 |
| object section explained | min 99.0 %, median 99.7 %, max 99.8 % |
| whole body explained | min 98.4 %, median 98.7 %, max 98.8 % |

"Explained" means read by a decoder without an error. It does not mean that every value is understood. For the
whole body, the structural sections (schema, string table, name index, GUID table, trailer) and the fixed start
count as explained once they parse.

## Decoded

- file header, thumbnail, player position
- the GUID table and the embedded schema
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

1. **Streaming strategy data** in the header (about 500 to 2200 bytes): format open. The HZD layout is a strong hint
   (tile-based streaming strategy with (GUID, GUID) and (GUID, u8, GUID) lists) but does not fit as is. Observed:
   4-byte entries whose second value is often one of a few numbers (0, 38, 76, 332).
2. **6 bytes before PlayerRestoreState**: `00 | 81 xx 00 | 04 (rarely 06) | 01`. The number lies between 175 and
   206 and grows slowly; in one test series it was 16 higher while a workbench job existed. It matches no count of quests, object
   ids, merchants or loot containers.
3. **Two searched start points:** the FactDatabase and the SceneManager list are located by search instead of being
   read from the structure in front of them.
4. **Unknown meaning:** the two lists after the facts, most of the world clock block, WorldEncounterManager's timed
   entries, MenuBadgeManager's other lists, the small map tiles and the map points, one byte per spawn entry in the
   quest system tail.
5. **Not stored or not found:** custom map markers (setting and removing them changes no decoded field).
6. **Runtime ids** (fact contexts, loot containers) are computed by the game. The rule is known and documented in
   [RESEARCH.md](RESEARCH.md#runtime-ids), but not every id resolves yet, and the package does not map them to places
   because that needs data from the game files.
7. **Quest system tail with two active jobs** has never been observed; strict mode would fail if the assumed layout
   is wrong.

Suggestions for closing these gaps: [RESEARCH.md](RESEARCH.md#open-problems-and-next-steps).

## Not tested

- saves written by other game versions. Saves from an older 2024 version have **no embedded schema** and are **not
  supported**
- PlayStation saves, and PC copies from stores other than the one the test set came from
- content the test playthrough has not reached: new content may bring unknown enum values or custom blocks. The
  normal decoder then reports a gap; strict mode reports the failing block and offset

A report of a failing save is useful: run `python cli.py <save> --strict` and include its output. It contains the
quest title, the block name and an offset. Do not post the save itself unless you are comfortable sharing it.
