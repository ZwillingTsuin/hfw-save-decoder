# Status (v0.3.1)

Test set: 458 saves from the PC version: 443 of game version 1.5.80.0 (build `80/9966125`) and 15 of an older build
from 2024 (`38/9660601`); manual, quick, auto and other automatic saves. The saves are not part of the repository.

| Measure | Result |
|---|---|
| saves decoded | 458 / 458 |
| saves passing strict mode | 458 / 458 |
| normal mode: all core blocks present, values equal to strict mode | 458 / 458 |
| object section parsed | min 99.0 %, median 99.7 %, max 99.8 % |
| whole body parsed | min 99.5 %, median 99.8 %, max 99.9 % |
| decoded objects match the save's own object index | 458 / 458 |
| **rebuilt byte for byte from the decoded values** (with the copied blocks below) | **458 / 458** |

"Parsed" means a decoder actually read the bytes without an error. It does not mean that every value is understood.
Version 0.1.0 counted some bytes as explained that nothing read (and did not list two unread regions); its body
percentages are not comparable.

## Round trip: what is copied

The save is written back in memory and compared byte for byte
([how, and what this does not prove](FORMAT.md#round-trip)). These blocks are copied instead of rebuilt:

| Copied unchanged | Size per save | Why |
|---|---|---|
| LZ4 streams of the map tiles | 4,791 to 11,864 bytes (median 10,710) | decoded; recompressing need not match |
| streaming strategy data | 501 to 2,231 bytes (median 617) | not parsed |
| fixed start behind the build string | 476 bytes | not parsed |
| thumbnail | the PNG at the end of the file (the test copies have none) | image |

**Copied in total: 5,885 to 13,093 bytes per save (median 11,824)**; over all 458 test saves 5,265,049 of 301,314,702
bytes. So **at least 97.99 % of every test file (median 98.24 %) is written from decoded values.**
Separately, saves taken straight from the game's save folder, with their thumbnails, were rebuilt identically as whole
files.

**Bytes that are not parsed** are therefore only the fixed start and the streaming strategy data. (Earlier states of
this project also left the name index entries, a few bytes before the type count and trailer `b` unread; version
0.1.0 counted some unread bytes as explained.) `python cli.py <save> --coverage` shows both lists for any save.

## Decoded

- file header, thumbnail, player position
- the GUID table and the embedded schema
- the object index (all objects by type), the pre-schema refs and the ref list behind the schema
- the name index (hash function known) and both trailer values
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
2. **Fixed start** (476 bytes): has had little attention so far.
3. **Two searched start points:** the FactDatabase and the SceneManager list are located by search instead of being
   read from the structure in front of them.
4. **Unknown meaning:** the ref list behind the schema, the pre-schema refs, the order of the name index, the two bytes of the player key block, the two lists after
   the facts, most of the world clock block, WorldEncounterManager's timed entries, MenuBadgeManager's other lists,
   the small map tiles and the map points, one byte per spawn entry in the quest system tail.
5. **Not stored or not found:** custom map markers (setting and removing them changes no decoded field).
6. **Runtime ids** (fact contexts, loot containers) are computed by the game. The rule is known and documented in
   [RESEARCH.md](RESEARCH.md#runtime-ids), but not every id resolves yet, and the package does not map them to places
   because that needs data from the game files.
7. **Several active jobs** have only been seen in saves of the older build (two saves with four jobs each).
8. `profile.dat` has never been examined.

Suggestions for closing these gaps: [RESEARCH.md](RESEARCH.md#open-problems-and-next-steps).

## Not tested

- saves written by game builds other than the two above. Of the older build only 15 saves were available; **meanings**
  were verified on the current build only
- PlayStation saves, and PC copies from stores other than the one the test set came from
- content the test playthrough has not reached: new content may bring unknown enum values or custom blocks. The
  normal decoder then reports a gap; strict mode reports the failing block and offset

A report of a failing save is useful: run `python cli.py <save> --strict` and include its output. It contains the
quest title, the block name and an offset. Do not post the save itself unless you are comfortable sharing it.
