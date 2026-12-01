"""Unit tests on synthetic bytes: no save file and no game file needed."""
import os
import struct
import tempfile
import unittest
from unittest import mock
import uuid
from pathlib import Path

from hfwsave import MissingBlock, decoder, equipment, ggds, inventory, progress, rebuild


def fake_save(body, refs=(), types=(), strtab=b"\0"):
    """A Save object around raw bytes, without the container and schema parsing."""
    sv = decoder.Save.__new__(decoder.Save)
    sv.b = bytes(body)
    sv.r2g = dict(refs)
    sv.types = list(types)
    sv.tid = {t["name"]: n for n, t in enumerate(sv.types)}
    sv.strtab = strtab
    sv.fieldless = set()
    sv.used = bytearray(len(sv.b))
    sv.outer = []
    sv.lz4, sv.name_entries = [], []
    sv.bad_refs = 0
    sv.strict = False
    sv.stack, sv.fail_at, sv.owner, sv.soft_errors = [], None, None, []
    return sv


REF = bytes([0, 0])
GUID = uuid.UUID(int=0x1234).hex


class Container(unittest.TestCase):
    def write(self, data):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "manualsave0.dat"
        path.write_bytes(data)
        return path

    def save_bytes(self, title=b"Some Quest - Level 20 - 15:29:16", magic=b"GGDS", png=b""):
        body = b"HRZ2-PCR test".ljust(64, b"\0")
        head = bytearray(ggds.BODY_OFFSET)
        struct.pack_into("<4sIIII", head, 0, magic, 1, 0, len(body), len(png))
        head[0x14:0x14 + len(title)] = title
        head[0x94:0x94 + 11] = b"Manual Save"
        return bytes(head) + body + png

    def test_header(self):
        h = ggds.read_header(self.write(self.save_bytes()))
        self.assertEqual((h["quest"], h["level"], h["playtime_s"]), ("Some Quest", 20, 15 * 3600 + 29 * 60 + 16))
        self.assertEqual((h["kind"], h["body_size"]), ("Manual Save", 64))

    def test_header_without_level(self):
        h = ggds.read_header(self.write(self.save_bytes(b"Some Quest - Boss Battle Autosave - 1:02:03")))
        self.assertEqual(h["note"], "Boss Battle Autosave")
        self.assertNotIn("level", h)

    def test_not_a_save(self):
        with self.assertRaises(ValueError):
            ggds.read_header(self.write(self.save_bytes(magic=b"NOPE")))

    def test_thumbnail_and_listing(self):
        png = b"\x89PNG-stub"
        path = self.write(self.save_bytes(png=png))
        self.assertEqual(ggds.thumbnail(path), png)
        self.assertEqual([s["file"] for s in ggds.saves(path.parent)], ["manualsave0.dat"])

    def test_varint(self):
        self.assertEqual(ggds.varint(b"\x05", 0), (5, 1))
        self.assertEqual(ggds.varint(b"\x81\x34\x12", 0), (0x1234, 3))
        self.assertEqual(ggds.varint(b"\x82\x78\x56\x34\x12", 0), (0x12345678, 5))

    def test_player_position(self):
        body = bytes(0x200) + struct.pack("<3d", 1.234, -5.0, 400.5)
        self.assertEqual(ggds.player_position(body), [1.23, -5.0, 400.5])


class Primitives(unittest.TestCase):
    def test_signed_and_unsigned_ints(self):
        sv = fake_save(b"\x07\xff\x81\x00\x80\x80\x00\x00\x01\x00\x81\x00\x80")
        self.assertEqual(sv.v(0), (7, 1))
        self.assertEqual(sv.v(1), (-1, 2))
        self.assertEqual(sv.v(2), (-32768, 5))
        self.assertEqual(sv.v(5), (65536, 10))
        self.assertEqual(sv.uv(10), (32768, 13))

    def test_string_table(self):
        sv = fake_save(b"\x00\x01\x00\x03", strtab=b"\0abc\0")
        self.assertEqual(sv.value("String", 0), ("abc", 2))
        sv.strict = True
        with self.assertRaises(ValueError):             # offset 3 is inside a string
            sv.value("String", 2)

    def test_guid_references(self):
        sv = fake_save(b"\xff\xff" + REF + b"\x09\x09", refs={REF: GUID})
        self.assertEqual(sv.value("GGUUID", 0), (None, 2))
        self.assertEqual(sv.value("GGUUID", 2), (GUID, 4))
        self.assertEqual(sv.value("GGUUID", 4), ("?0909", 6))
        self.assertEqual(sv.bad_refs, 1)
        sv.strict = True
        with self.assertRaises(ValueError):
            sv.value("GGUUID", 4)

    def test_array_and_fixed(self):
        sv = fake_save(b"\x02\x01\x02" + struct.pack("<f", 1.5))
        self.assertEqual(sv.value("Array_uint8", 0), ([1, 2], 3))
        self.assertEqual(sv.value("float", 3), (1.5, 7))
        with self.assertRaises(ValueError):
            fake_save(b"\x7f\x00").value("Array_uint8", 0)

    def test_strict_rejects_nan(self):
        sv = fake_save(struct.pack("<f", float("nan")))
        sv.strict = True
        with self.assertRaises(ValueError):
            sv.value("float", 0)

    def test_enum_from_types_json(self):
        sv = fake_save(b"\x03\x00\x00\x00")
        size = decoder.rtti()["EQuestState"]["size"]
        self.assertEqual(sv.value("EQuestState", 0), ("Succeeded", size))

    def test_world_transform(self):
        self.assertEqual(fake_save(b"\x01").value("WorldTransform", 0), (None, 1))
        data = b"\x02" + struct.pack("<4f3d", 0, 0, 0, 1, 1.0, 2.0, 3.0)
        value, end = fake_save(data).value("WorldTransform", 0)
        self.assertEqual((value["Position"], value["Rotation"], end), ((1.0, 2.0, 3.0), (0.0, 0.0, 0.0, 1.0), 41))

    def test_object_with_schema(self):
        types = [{"name": "Thing", "fields": [{"type": "uint32", "name": "Count", "category": ""}]}]
        sv = fake_save(b"\x05\x01\x00\x2a", types=types)       # id 5, 01, type 0, Count 42
        self.assertEqual(sv.obj(0), ({"_type": "Thing", "Count": 42, "_id": 5}, 4))
        self.assertEqual(sum(sv.used), 4)


class Blocks(unittest.TestCase):
    def test_lz4(self):
        # token 0x35: 3 literals, match length 5+4 at offset 3
        self.assertEqual(decoder.lz4_block(b"\x35abc\x03\x00", 12), b"abcabcabcabc")
        with self.assertRaises(ValueError):
            decoder.lz4_block(b"\x35abc\x09\x00", 12)

    def test_facts(self):
        record = REF + struct.pack("<I", 6)
        lists = [b"", REF + struct.pack("<i", -7), b"", REF + b"\x01", b"", b""]
        record += b"".join(struct.pack("<I", 1 if x else 0) + x for x in lists)
        sv = fake_save(b"\x01" + record, refs={REF: GUID})
        out, end = decoder.facts(sv, 0)
        self.assertEqual(out[GUID]["int"], [(GUID, -7)])
        self.assertEqual(out[GUID]["bool"], [(GUID, 1)])
        self.assertEqual(end, len(sv.b))

    def test_map_reveal(self):
        pixels = bytes(256)                                    # one 16 x 16 tile, all dark
        packed = b"\xf0\xf1" + pixels                          # LZ4: 15 + 241 literals, no match
        data = bytes([1, 3, 190, 16]) + b"\x81" + len(packed).to_bytes(2, "little") + packed
        data += b"\x00" + b"\x00\x00"
        block, end = decoder.map_reveal(fake_save(data), 0, decompress=True)
        self.assertEqual(block["Tiles"], [[3, 190, 16, pixels]])
        self.assertEqual(end, len(data))


class OuterBlocks(unittest.TestCase):
    STRTAB = b"\x00player\x00Thing\x00"                       # offsets: "" = 0, player = 1, Thing = 8

    def test_player_key(self):
        sv = fake_save(b"\x00\x01\x04\x01", strtab=self.STRTAB)
        self.assertEqual(decoder.player_key(sv, 0), ({"Name": "player", "Value0": 4, "Value1": 1}, 4))
        for bad in (b"\x00\x08\x04\x01", b"\x00\x01\x05\x01", b"\x00\x01\x04\x00"):
            with self.assertRaises(ValueError):
                decoder.player_key(fake_save(bad, strtab=self.STRTAB), 0)

    def test_object_index(self):
        sv = fake_save(b"\x01\x00\x08\x02\x03\x05", strtab=self.STRTAB)
        self.assertEqual(decoder.object_index(sv, 0), ([{"Type": "Thing", "Ids": [3, 5]}], 6))
        self.assertEqual(sv.outer, [(0, 6)])
        with self.assertRaises(ValueError):             # the same id twice
            decoder.object_index(fake_save(b"\x01\x00\x08\x02\x03\x03", strtab=self.STRTAB), 0)

    def test_object_index_check(self):
        index = [{"Type": "Thing", "Ids": [3, 5]}, {"Type": "Story", "Ids": [1]}]
        tree = {"A": {"_type": "Thing", "_id": 3, "x": [{"_type": "Thing", "_id": 5}]},
                "B": {"_type": "QuestSystem", "_id": 1}}
        ok = {"missing": [], "extra": [], "renamed": []}
        self.assertEqual(decoder.check_object_index(index, tree), ok)
        del tree["A"]["x"]
        self.assertEqual(decoder.check_object_index(index, tree)["missing"], [5])
        tree["C"] = {"_type": "Other", "_id": 5}
        self.assertEqual(decoder.check_object_index(index, tree)["renamed"], [(5, "Thing", "Other")])
        tree["D"] = {"_type": "Thing", "_id": 9}
        self.assertEqual(decoder.check_object_index(index, tree)["extra"], [9])

    def test_type_count(self):
        sv = fake_save(b"\x02\x00", types=[{"name": "a", "fields": []}, {"name": "b", "fields": []}])
        sv.schema_at = 2
        self.assertEqual(decoder.type_count(sv), 0)
        sv.types.pop()
        with self.assertRaises(ValueError):
            decoder.type_count(sv)

    def test_ref_list(self):
        body = (b"\x01\x00\x00" + REF + bytes([1, 1, 0, 0, 0]) + struct.pack("<I", len(self.STRTAB)) + b"Always")
        sv = fake_save(body, refs={REF: GUID}, strtab=self.STRTAB)
        self.assertEqual(decoder.ref_list(sv, 0), ([GUID], 14))
        with self.assertRaises(ValueError):             # wrong string table size in the header
            decoder.ref_list(fake_save(body, refs={REF: GUID}, strtab=self.STRTAB + b"\x00"), 0)


class RoundTrip(unittest.TestCase):
    def test_compact_ints_are_the_inverse_of_the_decoder(self):
        for x in (0, 1, 127, 128, 255, 65535, 65536, 2 ** 32 - 1):
            self.assertEqual(fake_save(rebuild.uv(x)).uv(0)[0], x)
        for x in (0, 127, 128, -1, -125, -126, -128, 32767, -32768, 32768, -32769):
            data = rebuild.sv_int(x)
            self.assertEqual(fake_save(data).v(0), (x, len(data)))
        for x in (0, 127, 128, 65535):
            self.assertEqual(ggds.varint(rebuild.table_count(x), 0)[0], x)

    def test_name_hash(self):
        self.assertEqual(decoder.name_hash(""), 0)
        self.assertEqual(decoder.name_hash("EHackedBehaviorMode"), 0x56437406)      # a pair read from a save

    def test_values(self):
        e = rebuild.Encoder({"types": [], "names": [(1, "abc"), (0, "")], "guid_groups": [[], [GUID]]})
        self.assertEqual(e.value("GGUUID", GUID), REF)
        self.assertEqual(e.value("GGUUID", None), bytes([255, 255]))
        self.assertEqual(e.value("String", "abc"), bytes([0, 1]))
        self.assertEqual(e.value("Array_uint8", [1, 2]), bytes([2, 1, 2]))
        self.assertEqual(e.value("EQuestState", "Succeeded")[0], 3)

    def test_pre_schema_refs(self):
        sv = fake_save(bytes([1, 4, 0, 0, 1, 0]), refs={REF: GUID})
        sv.schema_at = 6                                    # type count and 00 sit in front of the schema
        self.assertEqual(decoder.pre_schema_refs(sv, 0), ([{"Value": 4, "Ref": GUID}], 4))
        sv.schema_at = 7
        with self.assertRaises(ValueError):
            decoder.pre_schema_refs(sv, 0)

    def test_name_index(self):
        strtab = bytes([0]) + b"abc" + bytes([0])

        def build(hash_value):
            body = struct.pack("<III", 2, 0, 0) + struct.pack("<II", hash_value, 1)
            sv = fake_save(body, strtab=strtab)
            sv.sec = {"name_index": (0, len(body))}
            return sv

        self.assertEqual(decoder.name_index(build(decoder.name_hash("abc"))), [(0, ""), (1, "abc")])
        with self.assertRaises(ValueError):
            decoder.name_index(build(decoder.name_hash("abd")))

    def test_trailer(self):
        sv = fake_save(bytes(0x300) + struct.pack("<II", 5, 0x40))
        self.assertEqual(decoder.trailer(sv, 0x240), (5, 0x40))
        with self.assertRaises(ValueError):
            decoder.trailer(sv, 0x241)


class GeneratedQuests(unittest.TestCase):
    """Each active job is followed by its own machine list."""
    OTHER = bytes([1, 0])

    def sv(self, data):
        refs = {REF: GUID, self.OTHER: "b" * 32}
        return fake_save(data, refs=refs, types=[{"name": "GeneratedQuestSave", "fields": []}])

    def test_two_jobs_each_with_a_list(self):
        # two jobs one after the other: object header, then count x (ref, ref)
        data = bytes([5, 1, 0, 1]) + REF + self.OTHER + bytes([7, 1, 0, 0])
        sv = self.sv(data)
        first, p = sv.obj(0)
        second, end = sv.obj(p)
        self.assertEqual(first["Machines"], [[GUID, "b" * 32]])
        self.assertEqual((second["Machines"], second["_id"], end), ([], 7, len(data)))
        encoder = rebuild.Encoder({"types": sv.types, "names": [], "guid_groups": [[], [GUID], ["b" * 32]]})
        encoder.ref_of = {GUID: REF, "b" * 32: self.OTHER}
        self.assertEqual(encoder.obj(first) + encoder.obj(second), data)

    def test_absurd_list_length_is_rejected(self):
        with self.assertRaises(ValueError):
            self.sv(bytes([5, 1, 0, 0x81, 0xFF, 0x7F])).obj(0)


class Robustness(unittest.TestCase):
    def test_system_starting_with_a_01_byte_is_not_read_as_a_header(self):
        types = [{"name": "QuestSystem", "fields": []},
                 {"name": "Thing", "fields": [{"type": "uint32", "name": "N", "category": ""}]}]
        sv = fake_save(bytes([1, 1]), types=types)          # type byte 1, first data byte 1
        self.assertEqual(decoder._system(sv, 0), ({"_type": "Thing", "N": 1}, 2))

    def test_missing_blocks_are_named_not_hidden(self):
        for view, name in ((progress.quests, "QuestSystem"), (progress.loot_containers, "EconomyManagerRestoreState"),
                           (progress.fact_values, "FactDatabase"), (inventory.items, "PlayerRestoreState"),
                           (equipment.slots, "PlayerRestoreState")):
            with self.assertRaises(MissingBlock) as caught:
                view({})
            self.assertEqual(caught.exception.block, name)
            self.assertIn(name, str(caught.exception))
        self.assertTrue(issubclass(MissingBlock, KeyError))
        with self.assertRaises(MissingBlock):
            inventory.items({"PlayerRestoreState": {"ComponentRestoreStates": []}})

    def test_quests_without_representations(self):
        quest = {"QuestResourceUUID": GUID, "State": "Succeeded", "StartTime": 1, "LastProgressTime": 2,
                 "RunState": "Running", "Sections": []}
        got = progress.quests({"QuestSystem": {"Story": {"QuestSaves": [quest]}}})
        self.assertEqual((got[0]["state"], got[0]["tracked"], got[0]["objectives"]), ("Succeeded", False, []))


class SaveFolder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.moved, self.home = self.root / "OneDrive" / "Documents", self.root / "home"
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(ggds.SAVE_DIR_ENV, None)

    def default(self, documents):
        with mock.patch.object(ggds, "documents_dir", return_value=documents):
            return ggds.default_save_dir()

    def test_order(self):
        in_moved = self.moved / ggds.GAME_FOLDER
        in_home = self.home / "Documents" / ggds.GAME_FOLDER
        self.assertEqual(self.default(self.moved), in_moved)            # neither exists: what Windows says
        self.assertEqual(self.default(None), in_home)
        in_home.mkdir(parents=True)
        self.assertEqual(self.default(self.moved), in_home)             # only ~/Documents has the folder
        in_moved.mkdir(parents=True)
        self.assertEqual(self.default(self.moved), in_moved)            # both: Windows wins
        os.environ[ggds.SAVE_DIR_ENV] = str(self.root / "elsewhere")
        self.assertEqual(self.default(self.moved), self.root / "elsewhere")

    def test_documents_dir(self):
        found = ggds.documents_dir()
        if os.name == "nt":
            self.assertIsInstance(found, Path)
            self.assertTrue(found.is_absolute())
        else:
            self.assertIsNone(found)


class TreeViews(unittest.TestCase):
    def test_inventory_levels_and_mods(self):
        mod = {"Resource": "mod", "Amount": 1, "RuntimeDataStates": []}
        bow = {"Resource": "bow", "Amount": 1, "RuntimeDataStates": [
            {"_type": "ItemUpgradeRuntimeDataRestoreState", "UpgradePathIndex": 1},
            {"_type": "ModdableItemRuntimeDataRestoreState", "SocketedModificationItemStates": [mod, None]}]}
        tree = {"PlayerRestoreState": {"ComponentRestoreStates": [
            {"_type": "InventoryRestoreState", "InventoryItems": [bow, None]}]}}
        self.assertEqual(inventory.items(tree), [{"guid": "bow", "count": 1, "level": 2},
                                                 {"guid": "mod", "count": 1, "level": None, "in": "bow"}])

    def test_equipment(self):
        slot_id = equipment.equip_id(GUID)
        self.assertEqual(uuid.UUID(slot_id).version, 3)
        tree = {"PlayerRestoreState": {"ComponentRestoreStates": [
            {"_type": "InventoryRestoreState", "InventoryItems": [{"ObjectUUID": GUID, "Resource": "bow"}]},
            {"_type": "EquipmentSlotRestoreState", "EquippedItemUUIDs": [slot_id, None], "CurrentItems": [slot_id]}]}}
        self.assertEqual(equipment.slots(tree), [{"slot": 0, "item": "bow", "active": True}])

    def test_fact_values(self):
        tree = {"FactDatabase": {"ctx": {"bool": [("f", 1)]}, "_tail": {}}}
        self.assertEqual(progress.fact_values(tree), {"f": [("ctx", "bool", 1)]})


if __name__ == "__main__":
    unittest.main()
