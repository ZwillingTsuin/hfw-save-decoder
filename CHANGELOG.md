# Changelog

## 0.3.1 (2026-12-01)

Fixed

- Saves with **several active jobs** failed to decode (`varint 0xa0` in `QuestSystem`), taking the quests, the
  economy, the player state or the map with them. Each `GeneratedQuestSave` is followed by its own machine list; the
  lists are not stored together behind all jobs. With one job both readings give the same bytes. Found on two saves of
  an older build; the same layout applies to the current build.
- Normal mode could **lose whole blocks** that strict mode reads, for example the player state: a system whose first
  data byte is `01` was mistaken for an object header, and a block in the last four bytes of the object section was
  never read.
- Normal mode no longer reports gaps for bytes that it reads correctly in a second pass.
- `default_save_dir()` uses the Documents folder Windows reports, so a moved Documents folder (for example OneDrive)
  is found. `HFWSAVE_SAVE_DIR` still comes first, `~/Documents` last.

Added

- `decode()["missing"]`: core blocks that could not be read. The rest of the save stays usable.
- `hfwsave.MissingBlock` (a `KeyError`): the views raise it, naming the block, instead of failing with a bare key or
  returning something empty. `progress.quests()` no longer needs the quest representations.
- `Machines` on each `GeneratedQuestSave`; `ggds.documents_dir()`.

Changed

- The order of the systems in the normal mode tree can differ from 0.3.0. Their values do not.

## 0.3.0 (2026-11-30)

- Round trip check (`hfwsave.rebuild`): a decoded save is written back in memory and compared byte for byte.
- Decoded the name index (CRC32C variant), the pre-schema refs and both trailer values.
- Two header bytes that were read but not kept are now part of the tree.

## 0.2.0 (2026-11-30)

- Decoded the object index (with a completeness check), the ref list behind the schema and the player key block.
- Coverage counts only bytes that are really parsed.

## 0.1.0 (2026-11-30)

- First release: generic decoder based on the schema embedded in every save, strict mode, command line tool.
