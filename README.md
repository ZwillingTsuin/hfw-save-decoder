# hfw-save-decoder

A read-only decoder for **Horizon Forbidden West (PC)** save files, written in Python with the standard library
only. It turns a `.dat` save into a tree of named objects and fields: quests, facts, inventory, equipment, skills,
loot containers, challenges and the fog of war.

It never writes to a save. It is not a save editor.

## Quick start

Nothing to install. Developed and tested with Python 3.13 on Windows; older versions are not tested.

```
git clone <this repository>
cd hfw-save-decoder

python cli.py --list                      # saves in the default folder
python cli.py manualsave0                 # header and coverage
python cli.py path/to/save.dat --tree     # outline of the decoded tree (--depth, --max-items)
python cli.py path/to/save.dat --json tree.json
python cli.py path/to/save.dat --strict   # structure proof, exit code 1 on failure
python examples/summary.py path/to/save.dat
```

As a library:

```python
import hfwsave
from hfwsave import inventory, progress

header = hfwsave.read_header(path)        # title, kind, level, play time
tree = hfwsave.decode(path)["tree"]
tree["PlayerRestoreState"]                # the decoded objects, field names from the save's own schema
inventory.items(tree)                     # [{"guid", "count", "level", "in"?}]
progress.quests(tree)                     # [{"guid", "state", "tracked", ...}]
```

The result identifies items, quests and places by **GUID**. Their names live in the game files, which this project
neither reads nor ships.

## Where the saves are

```
Documents\Horizon Forbidden West Complete Edition\<user id>\*.dat
```

`manualsave*`, `quicksave*`, `autosave*`, `courtesysave*`, `preencountersave*` (`profile.dat` is not a game save).
The folder is found in this order: the environment variable `HFWSAVE_SAVE_DIR`; the Documents folder that Windows
reports (so a Documents folder moved to OneDrive or another drive works); `~/Documents`. Of the last two, the one in
which the game's folder exists counts. `--save-dir` overrides all of it. Working on a copy is a good habit.

A decoded tree and a save's thumbnail are your personal data. Think before you share them.

## What you can read

| Area | What you get |
|---|---|
| Header | save title and kind, level, play time, thumbnail, player position |
| Quests | state of every quest, objectives, sections, times, which quest is tracked |
| Facts | the game's fact database: quest flags, trophy progress, collectables, statistics, discovered places |
| Inventory | inventory and stash with amounts, upgrade levels of weapons and outfits, socketed mods |
| Player | equipped gear, skills and skill points, level, tools, medicine pouch |
| World | looted containers and rolled loot, merchants, challenge results (medal, best time), entities with saved state |
| Map | revealed map tiles and the fog of war |

Every save contains an index of all its objects. The decoder checks that what it read matches that index exactly.
A round trip check writes each save back in memory from the decoded values and compares it byte for byte; a few named
blocks are copied unchanged ([details](docs/FORMAT.md#round-trip)).

Verified against the game with in-game screenshots: fog of war, quest tracking, inventory and stash amounts,
medicine pouch, skill points and bought skills, machine scan and kill counters, player position. The other field
names come from the save's own embedded schema.

## What you cannot read (yet)

- **No names, only GUIDs.** Items, quests and places come out as GUIDs. Their names are in the game files, which
  this project does not read; for readable names you need your own lookup from the game data.
- **No save editing.** It never writes a file. The round trip check rebuilds a save in memory only to test the
  decoder.
- **Two blocks are not parsed:** the streaming data in the header and most of the fixed bytes at the start.
  `--coverage` lists them, together with everything the round trip has to copy.
- **Some parsed data has no known meaning:** most of the world clock, some timed world encounters and menu badge
  lists, a list of references behind the schema, small map tiles and map points.
- **Custom map markers** were not found in the save.
- **Runtime ids** (some fact contexts, loot containers) are computed by the game; not all of them resolve yet.
- **Tested on PC only:** 443 saves of game version 1.5.80.0 and 15 of an older 2024 build. All 458 decode, pass
  strict mode and rebuild byte for byte; 99.5 to 99.9 % of the whole body is parsed. Meanings of fields were checked
  on 1.5.80.0 only. Saves without an embedded schema are not supported; other builds and PlayStation saves were never
  tried.
- **If a block cannot be read,** the rest of the save is still decoded: `decode()["missing"]` names the absent blocks
  (the CLI prints them), and the views raise `hfwsave.MissingBlock` instead of returning an empty result.

Numbers and the full list of gaps: [docs/STATUS.md](docs/STATUS.md).

## Documentation

- [docs/FORMAT.md](docs/FORMAT.md): the file format
- [docs/RESEARCH.md](docs/RESEARCH.md): what we tried, what worked and what did not, runtime ids, suggested next steps
- [docs/STATUS.md](docs/STATUS.md): what works, numbers, gaps
- [CHANGELOG.md](CHANGELOG.md): changes per version

## Layout

```
hfwsave/ggds.py        container: header, position, thumbnail, sections, GUID table
hfwsave/decoder.py     generic decoder, custom blocks, strict mode
hfwsave/rebuild.py     round trip check: writes a decoded save back in memory and compares
hfwsave/inventory.py   inventory, stash, upgrade levels
hfwsave/equipment.py   equipped gear
hfwsave/progress.py    quests, loot containers, facts
hfwsave/blocks.py      MissingBlock: the error for a block that was not decoded
hfwsave/data/          types.json (from odradek)
cli.py, examples/, tests/
```

## Tests

```
python -m unittest
```

The unit tests use synthetic bytes. No save files are in the repository. To also run the decoder over your own
saves (copies), set `HFWSAVE_TEST_SAVES` to a folder before running the tests: every save must decode and pass
strict mode. `HFWSAVE_REFERENCE` can name a second implementation to compare against, see
`tests/test_equivalence.py`.

## Development

The reverse engineering and the code were done with AI assistance (Claude, through Claude Code), directed by the
author, who also made the in-game test series and screenshots used for verification. Strict mode and the tests can be
run on your own saves.

## Credits

- **[odradek](https://github.com/ShadelessFox/odradek)** by ShadelessFox (successor of Decima Workshop):
  `hfwsave/data/types.json` is its Horizon Forbidden West type dump
  (`odradek-game-hfw/src/main/resources/types.json`, retrieved 2026-11-26), included unmodified under GPL-3.0.
  The decoder relies on it for enum sizes and names.
- **[HZDCoreEditor](https://github.com/Nukem9/HZDCoreEditor)** by Nukem9: its Horizon Zero Dawn save reader was a
  reference for the order of some blocks.

## License

[GPL-3.0](LICENSE).

## Disclaimer

An unofficial fan project, not affiliated with, endorsed by or connected to Guerrilla Games or Sony Interactive
Entertainment. Horizon Forbidden West is a trademark of its owners. The repository contains no game assets and no
save files.
