"""
Round trip check: write a decoded save back **in memory** and compare it with the original, byte for byte.

This is a proof tool for the decoder, not a save editor: nothing is ever written to disk.

The encoder never sees the original bytes. It gets the model (decoded values only, see model()) and the opaque
blocks listed in OPAQUE, which are copied unchanged because nothing reads or can reproduce them yet. Everything else
has to come out of the decoded values, so a value that was read wrongly or dropped shows up as a difference.

    report = verify(path)       # {"identical", "size", "first_difference", "opaque": {name: bytes}}
"""
import struct

from . import decoder, ggds

# every byte range that is copied instead of rebuilt, with the reason
OPAQUE = {
    "fixed start": "bytes between the build string and the object stream: not parsed",
    "streaming strategy data": "block in the object header: not parsed",
    "map tile LZ4 streams": "decoded, but compressing the pixels again need not give the same bytes",
    "thumbnail": "PNG image behind the body, if the file has one",
}


# --- primitives (inverse of decoder.Save.uv / .v / ggds.varint) -------------------------------------------------
def uv(x):
    if x < 0x80:
        return bytes([x])
    return b"\x81" + x.to_bytes(2, "little") if x <= 0xFFFF else b"\x80" + x.to_bytes(4, "little")


def sv_int(x):
    """signed compact int: one byte unless that byte would be one of the prefixes 80..82"""
    if -125 <= x <= 127:
        return bytes([x & 0xFF])
    if -32768 <= x <= 32767:
        return b"\x81" + x.to_bytes(2, "little", signed=True)
    return b"\x80" + x.to_bytes(4, "little", signed=True)


def table_count(x):
    if x < 0x80:
        return bytes([x])
    return b"\x81" + x.to_bytes(2, "little") if x <= 0xFFFF else b"\x82" + x.to_bytes(4, "little")


# --- the model: what the encoder is allowed to know -------------------------------------------------------------
def model(result):
    """Strict decode result -> decoded values only (no reference to the original bytes)."""
    if not result["ok"]:
        raise ValueError(f"strict decode failed: {result['error']}")
    sv = result["save"]
    groups = ggds.guid_table(sv.b)
    return {"header": sv.header, "tree": result["tree"], "guid_groups": [[u.hex() for u in g] for g in groups],
            "types": [{"name": t["name"], "fields": [dict(f) for f in t["fields"]]} for t in sv.types],
            "names": list(sv.name_entries), "string_table_size": len(sv.strtab)}


def opaque_blocks(result):
    """-> {name: bytes or list of bytes} for the entries of OPAQUE that are part of the body"""
    sv = result["save"]
    start = sv.sec["objects"][0]
    stream = next((a, z) for a, z, why in result["holes"] if why.startswith("streaming"))
    return {"fixed start": sv.b[len(sv.header["build"].encode()) + 1:start],
            "streaming strategy data": sv.b[stream[0]:stream[1]],
            "map tile LZ4 streams": list(sv.lz4)}


# --- encoder ----------------------------------------------------------------------------------------------------
class Encoder:
    def __init__(self, m):
        self.m = m
        self.types = m["types"]
        self.tid = {t["name"]: n for n, t in enumerate(self.types)}
        self.string_at = {name: off for off, name in m["names"]}
        self.ref_of = {}
        for bi, group in enumerate(m["guid_groups"]):
            if bi:
                for k, guid in enumerate(group):
                    self.ref_of[guid] = bytes([k, bi - 1])

    def ref(self, guid):
        return b"\xff\xff" if guid is None else self.ref_of[guid]

    def string(self, s):
        return b"\0" + uv(self.string_at[s])

    def value(self, t, x):
        if t == "GGUUID":
            return self.ref(x)
        if t in ("int", "int32", "int16", "int8"):
            return sv_int(x)
        if t in ("uint32", "uint16", "uint8"):
            return uv(x)
        if t in decoder.Save.FIXED:
            return struct.pack(decoder.Save.FIXED[t], x)
        if t == "bool":
            return bytes([x])
        if t == "String":
            return self.string(x)
        if t.startswith("StreamingRef_"):
            if isinstance(x, dict):
                return self.string(x["path"]) + self.ref(x["uuid"]) + bytes([x["flags"]])
            # the short form of the decoder: empty path; flags 07 when the reference is set, 00 when not
            return self.string("") + self.ref(x) + bytes([7 if x is not None else 0])
        if t.startswith("Array_"):
            return uv(len(x)) + b"".join(self.value(t[6:], y) for y in x)
        if t.startswith(("Ref_", "cptr_")):
            return self.obj(x)
        if t in self.tid:                                   # compound by value
            return bytes([self.tid[t]]) + self.fields(x)
        d = decoder.rtti()[t] if t != "WorldTransform" else None
        if d and d["kind"] == "enum":
            if isinstance(x, str):
                numbers = {v: k for k, v in decoder.ENUM_EXTRA.get(t, {}).items()}
                matches = {e["value"] for e in d["values"] if e["name"] == x}
                if len(matches) > 1:
                    raise ValueError(f"enum {t}: name {x} stands for several values")
                x = matches.pop() if matches else numbers[x]
            return (x % (1 << 8 * d["size"])).to_bytes(d["size"], "little")
        if t == "WorldTransform":
            if x is None:
                return b"\x01"
            if x["Rotation"] is None:
                return b"\x06" + struct.pack("<3d", *x["Position"])
            return b"\x02" + struct.pack("<4f", *x["Rotation"]) + struct.pack("<3d", *x["Position"])
        raise ValueError(f"no encoder for type {t}")

    def fields(self, o):
        t = self.types[self.tid[o["_type"]]]
        out = b"".join(self.value(f["type"], o[f["name"]]) for f in t["fields"])
        custom = CUSTOM.get(o["_type"])
        return out + custom(self, o) if custom else out

    def obj(self, o):
        if o is None:
            return b"\0"
        head = uv(o["_id"]) + b"\x01" if "_id" in o else b""
        return head + bytes([self.tid[o["_type"]]]) + self.fields(o)

    def objects(self, items):
        return uv(len(items)) + b"".join(self.obj(o) for o in items)

    def refs(self, items):
        return uv(len(items)) + b"".join(self.ref(g) for g in items)

    # --- blocks of the object section that are not schema objects ---
    def header(self, h, opaque):
        return (struct.pack("<I3d", h["Value0"], *h["Position"]) + b"\x02" + self.ref(h["Ref"]) + bytes([h["Flag"]])
                + struct.pack("<3d3dH", *h["Position2"], *h["Block3"], h["Value80"])
                + opaque["streaming strategy data"] + self.refs(h["SceneManager"]))

    def facts(self, db):
        contexts = [(c, rec) for c, rec in db.items() if c != "_tail"]
        out = [uv(len(contexts))]
        formats = {"int": "<i", "float": "<f", "vec": "<4f", "pos": "<3d"}
        for ctx, rec in contexts:
            out.append(self.ref(ctx) + struct.pack("<I", 6))
            for name, _ in decoder.FACT_LISTS:
                out.append(struct.pack("<I", len(rec[name])))
                for fact, val in rec[name]:
                    if name == "enum":
                        data = self.ref(val)
                    elif name == "bool":
                        data = bytes([val])
                    elif name in ("vec", "pos"):
                        data = struct.pack(formats[name], *val)
                    else:
                        data = struct.pack(formats[name], val)
                    out.append(self.ref(fact) + data)
        return b"".join(out)

    def fact_tail(self, t):
        return (uv(len(t["list1"])) + b"".join(self.ref(g) + sv_int(i) + bytes([x]) for g, i, x in t["list1"])
                + uv(len(t["list2"])) + b"".join(self.ref(g) + struct.pack("<3d", *pos) for g, pos in t["list2"]))

    def world_clock(self, c):
        return (self.ref(c["Ref"])
                + struct.pack("<QfQfIBffI", c["Time1"], c["Float1"], c["Time2"], c["HourOfDay"], c["Days"], c["Flag"],
                              c["Float2"], c["Float3"], len(c["Refs"]))
                + b"".join(self.ref(g) for g in c["Refs"]) + b"\0")

    def map_reveal(self, mr, streams):
        if len(streams) != len(mr["Tiles"]):
            raise ValueError("one LZ4 stream per tile expected")
        out = [bytes([len(mr["Tiles"])])]
        for (counter, slot, side, _), stream in zip(mr["Tiles"], streams):
            out.append(bytes([counter, slot]) + uv(side) + uv(len(stream)) + stream)
        out.append(bytes([len(mr["Points"])]))
        out += [struct.pack("<HB3d", key, flag, *xyz) for key, flag, xyz in mr["Points"]]
        out.append(struct.pack("<H", mr["Tail"]))
        return b"".join(out)

    # --- container ---
    def schema(self):
        """per type: name, u8 field count, then every field string with a 00 in front; entries are joined by 00
        (so the last one has none after it)"""
        entries = []
        for t in self.types:
            parts = [uv(self.string_at[f[k]]) for f in t["fields"] for k in ("type", "category", "name")]
            head = uv(self.string_at[t["name"]]) + bytes([len(t["fields"])])
            entries.append(head + b"".join(bytes(1) + x for x in parts))
        return bytes(1).join(entries)

    def string_table(self):
        table = bytearray(self.m["string_table_size"])
        for off, name in self.m["names"]:
            raw = name.encode()
            table[off:off + len(raw)] = raw
        return bytes(table)

    def body(self, opaque):
        tree = self.m["tree"]
        out = bytearray(self.m["header"]["build"].encode() + bytes(1) + opaque["fixed start"])
        special = {"Header": lambda v: self.header(v, opaque), "FactDatabase": self.facts, "FactTail": self.fact_tail,
                   "WorldClock": self.world_clock,
                   "PlayerKey": lambda v: self.string(v["Name"]) + bytes([v["Value0"], v["Value1"]]),
                   "MapReveal": lambda v: self.map_reveal(v, opaque["map tile LZ4 streams"])}
        # the strict tree keeps the order of the file: first the object section ...
        for name, v in tree.items():
            if name not in ("ObjectIndex", "PreSchemaRefs", "RefList"):
                out += special[name](v) if name in special else self.obj(v)
        objects_end = len(out)
        # ... then the object index, the schema and the tables
        index = tree["ObjectIndex"]
        out += uv(len(index))
        for e in index:
            out += self.string(e["Type"]) + uv(len(e["Ids"])) + b"".join(uv(i) for i in e["Ids"])
        pre = tree["PreSchemaRefs"]
        out += bytes([len(pre)]) + b"".join(bytes([e["Value"]]) + self.ref(e["Ref"]) for e in pre)
        out += bytes([len(self.types), 0]) + self.schema()
        out += uv(len(tree["RefList"])) + b"".join(self.string("") + self.ref(g) for g in tree["RefList"])
        table_header = len(out)
        out += b"\x01\x01\0\0\0" + struct.pack("<I", self.m["string_table_size"]) + self.string_table()
        out += struct.pack("<I", len(self.m["names"]))
        out += b"".join(struct.pack("<II", decoder.name_hash(name), off) for off, name in self.m["names"])
        for group in self.m["guid_groups"]:
            out += table_count(len(group)) + bytes.fromhex("".join(group))
        out += struct.pack("<II", objects_end - 0x200, table_header - 0x200)
        return bytes(out)


def _quest_save(e, o):
    states = ["Unavailable", "Available", "Completed", "Blocked"]
    return uv(len(o["Sections"])) + b"".join(
        e.ref(s["Section"]) + bytes([states.index(s["State"])]) + e.ref(s["Ref"]) + struct.pack("<f", s["Time"])
        for s in o["Sections"])


def _quest_tail(e, o):
    def pair(x):
        return e.ref(x[0]) + e.ref(x[1])

    writers = {"UpgradeJobs": lambda x: e.ref(x[0]) + e.value("StreamingRef_", x[1]),
               "TradingJobs": lambda x: pair(x) + e.value("StreamingRef_", x[2]),
               "Spawns3": lambda x: pair(x) + bytes([x[2]]), "Spawns5": lambda x: pair(x) + bytes([x[2]]),
               "Spawns6": lambda x: pair(x) + bytes([x[2]])}
    out = []                                    # the machine lists are written with their GeneratedQuestSave
    for name in ("UpgradeJobs", "List1", "TradingJobs", "Spawns3", "List4", "Spawns5", "Spawns6"):
        out.append(uv(len(o[name])) + b"".join(writers[name](x) for x in o[name]))
    return b"".join(out)


# inverse of decoder.CUSTOM
CUSTOM = {
    "GeneratedQuestSave": lambda e, o: uv(len(o["Machines"])) + b"".join(
        e.ref(x) + e.ref(y) for x, y in o["Machines"]),
    "QuestSystem": _quest_tail,
    "QuestSave": _quest_save,
    "Story": lambda e, o: e.objects(o["QuestSaves"]) + e.objects(o["Representations"]),
    "QuestRepresentationSave": lambda e, o: uv(len(o["Objectives"])) + b"".join(
        e.ref(x["Objective"]) + e.obj(x["Save"]) for x in o["Objectives"]),
    "CountdownTimerManager": lambda e, o: uv(len(o["Timers"])) + b"".join(
        e.ref(x["Key"]) + e.obj(x["Timer"]) for x in o["Timers"]),
    "HabitatSystem": lambda e, o: uv(len(o["Habitats"])) + b"".join(
        e.ref(g) + bytes([x]) for g, x in o["Habitats"]),
    "WorldEncounterManager": lambda e, o: struct.pack("<3d", *o["Position"]) + e.refs(o["Refs"])
    + uv(len(o["Timed"])) + b"".join(e.ref(g) + struct.pack("<Q", t) for g, t in o["Timed"]),
    "MenuBadgeManager": lambda e, o: e.refs(o["Refs"]) + uv(len(o["Lists"]))
    + b"".join(e.refs(x) for x in o["Lists"]) + b"\0\0",
}


def file_header(header, body_size):
    """The 0x194 bytes in front of the body"""
    return (struct.pack("<4sIIII", b"GGDS", header["version"], header["constant"], body_size, header["png_size"])
            + header["title"].encode().ljust(128, b"\0") + header["kind"].encode().ljust(256, b"\0"))


def first_difference(a, b):
    if a == b:
        return None
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))


def compare(result, path):
    """Rebuild a strictly decoded save and compare it with the file. Reads the file, writes nothing."""
    m, opaque = model(result), opaque_blocks(result)
    body = Encoder(m).body(opaque)
    built = file_header(m["header"], len(body)) + body
    with open(path, "rb") as f:
        original = f.read()
    thumbnail = original[ggds.BODY_OFFSET + result["save"].header["body_size"]:]
    built += thumbnail
    sizes = {name: sum(map(len, v)) if isinstance(v, list) else len(v) for name, v in opaque.items()}
    sizes["thumbnail"] = len(thumbnail)
    return {"identical": built == original, "size": len(original),
            "first_difference": first_difference(built, original), "opaque": sizes}


def verify(path):
    return compare(decoder.decode(path, strict=True), path)
