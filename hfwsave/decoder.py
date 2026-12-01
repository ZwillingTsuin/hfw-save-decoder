"""
Generic Horizon Forbidden West save decoder. Read-only.

The save embeds its own serialization schema (in the body, right before the string table): a list of types, each
`name-string, field count, 00` + per field `type-string 00 category-string 00 name-string` (strings are compact
varint offsets into the string table, entries separated by 00). The type byte in an object header
(`varint id, 01, type u8`) is the index into that list. Field order and types match odradek's types.json.

Types with no schema fields (FactDatabase, Story, ...) or with extra data after their fields use custom
serialization; those are decoded by the handlers in CUSTOM. Format description: docs/FORMAT.md.

    from hfwsave import decode
    result = decode(path)                  # {"save", "tree", "gaps", "coverage"}
    proof = decode(path, strict=True)      # {"ok", "chain", "holes", "tree", "error", ...}

Besides the object stream the tree holds "PlayerKey", "ObjectIndex" (the save's own list of all objects, used as a
completeness check), "PreSchemaRefs" and "RefList". hfwsave.rebuild writes a strictly decoded save back in memory.
"""
import json
import math
import struct
from pathlib import Path

from . import ggds as g

TYPES_JSON = Path(__file__).resolve().parent / "data" / "types.json"
_TYPES = None


def rtti():
    global _TYPES
    if _TYPES is None:
        _TYPES = json.loads(TYPES_JSON.read_text(encoding="utf-8"))
    return _TYPES


# enum values the save holds that the RTTI does not name. Only values proven by save series:
# EActivityMedalType 0 = no medal yet (RTTI names only 1..3): a hunting ground trial that is running, or just won
# but not yet rewarded (docs/FORMAT.md "Enums")
ENUM_EXTRA = {"EActivityMedalType": {0: "None"}}

# top-level systems with no schema fields (all data custom)
FIELDLESS_SYSTEMS = ("HabitatSystem", "CountdownTimerManager", "WorldEncounterManager", "MenuBadgeManager")


class Save:
    def __init__(self, path):
        self.header, self.b = g.read_body(path)
        b = self.b
        self.sec = g.sections(b)
        i = b.find(b"AlwaysLoadedStreamingStrategyInstance")
        self.strtab = b[i:i + struct.unpack_from("<I", b, i - 4)[0]]
        self.r2g = {}
        for bi, grp in enumerate(g.guid_table(b)):
            if bi:
                for k, u in enumerate(grp):
                    self.r2g[bytes([k, bi - 1])] = u.hex()
        self.schema_at, self.schema_end, self.types = self._schema()
        self.tid = {t["name"]: n for n, t in enumerate(self.types)}
        self.fieldless = {self.tid[n] for n in FIELDLESS_SYSTEMS if n in self.tid}
        self.used = bytearray(len(b))   # 1 = byte explained by a decoded field (reliable in the object section)
        self.outer = []                 # (start, end) of parsed blocks behind the object section
        self.lz4 = []                   # compressed streams of the map tiles, in file order (for rebuild.py)
        self.name_entries = []          # [(string offset, name)] in the order of the name index
        self.bad_refs = 0
        self.strict = False             # plausibility checks raise instead of passing garbage through
        self.stack = []                 # (object offset, type, field) of the value being read
        self.fail_at = None             # copy of the stack at the first error
        self.owner = None               # fields of the object whose custom data is being read
        self.soft_errors = []           # non-strict: (start, end, why) of custom data skipped by a resync

    def ref(self, r, p):
        """Resolve a 2-byte ref that is not read through value() (custom layouts). -> GUID or None"""
        u = self.r2g.get(r)
        if u is None and self.strict and r != bytes([0xff, 0xff]):
            raise ValueError(f"unresolved ref {r.hex()} at {p}")
        return u

    def finite(self, vals, p):
        if self.strict and not all(math.isfinite(x) for x in vals):
            raise ValueError(f"non-finite number {vals} at {p}")
        return vals

    # --- primitives -------------------------------------------------------------------------------------
    def name(self, off):
        t = self.strtab
        if not (0 <= off < len(t)) or (off and t[off - 1]):
            return None
        return t[off:t.find(b"\0", off)].decode("utf-8", "replace")

    def v(self, p):
        """Signed compact int: 0x81 + i16; 0x80 + i32; any other byte is an i8 (0xff = -1)."""
        c = self.b[p]
        if c < 0x80 or c > 0x82:
            return c - 256 if c > 0x7f else c, p + 1
        if c == 0x81:
            return int.from_bytes(self.b[p + 1:p + 3], "little", signed=True), p + 3
        if c == 0x80:
            return int.from_bytes(self.b[p + 1:p + 5], "little", signed=True), p + 5
        raise ValueError(f"varint {c:#x} at {p}")

    def uv(self, p):
        """Unsigned compact int (string offsets, counts, ids)."""
        c = self.b[p]
        if c < 0x80:
            return c, p + 1
        if c == 0x81:
            return int.from_bytes(self.b[p + 1:p + 3], "little"), p + 3
        if c == 0x80:
            return int.from_bytes(self.b[p + 1:p + 5], "little"), p + 5
        raise ValueError(f"varint {c:#x} at {p}")

    def mark(self, a, z):
        self.used[a:z] = b"\1" * (z - a)

    # --- schema -----------------------------------------------------------------------------------------
    def _schema(self):
        b = self.b
        # first type: "FactDatabase" (string offset as varint), 0 fields; the offset differs between saves
        off = self.strtab.find(b"\0FactDatabase\0") + 1
        enc = bytes([off]) if off < 0x80 else b"\x81" + off.to_bytes(2, "little")
        start = b.find(enc + b"\x00\x00", self.sec["table2"][0]) if off > 0 else -1
        if start < 0 or self.name(self.uv(start)[0]) != "FactDatabase":
            raise ValueError("schema start not found")
        p, types = start, []
        while True:
            q = p
            try:
                o, q = self.uv(q)
                n = self.name(o)
                nf = b[q]
                if n is None or b[q + 1] != 0:
                    break
                q += 2
                fields = []
                for k in range(nf):
                    parts = []
                    for j in range(3):
                        x, q = self.uv(q)
                        if self.name(x) is None:
                            raise ValueError
                        parts.append(self.name(x))
                        if not (k == nf - 1 and j == 2):
                            if b[q] != 0:
                                raise ValueError
                            q += 1
                    fields.append({"type": parts[0], "category": parts[1], "name": parts[2]})
            except (ValueError, IndexError):
                break
            types.append({"name": n, "fields": fields, "at": p})
            p = q
            if b[p] == 0:
                p += 1
        return start, p, types

    # --- values -----------------------------------------------------------------------------------------
    FIXED = {"float": "<f", "double": "<d", "uint64": "<Q", "int64": "<q"}

    def value(self, t, p, depth=0):
        """Decode one value of schema type name t at p -> (value, p)."""
        b = self.b
        if t == "GGUUID":
            r = b[p:p + 2]
            if r == b"\xff\xff":
                return None, p + 2
            u = self.r2g.get(r)
            if u is None:
                if self.strict:
                    raise ValueError(f"unresolved ref {r.hex()} at {p}")
                self.bad_refs += 1
                u = "?" + r.hex()
            return u, p + 2
        if t in ("int", "int32", "int16", "int8"):
            return self.v(p)
        if t in ("uint32", "uint16", "uint8"):
            return self.uv(p)
        if t in self.FIXED:
            f = self.FIXED[t]
            x = struct.unpack_from(f, b, p)[0]
            if t in ("float", "double"):
                self.finite((x,), p)
            return x, p + struct.calcsize(f)
        if t == "bool":
            return b[p], p + 1
        if t == "String":                            # u8 0 + offset into the string table
            if b[p]:
                raise ValueError(f"string flag {b[p]:#x} at {p}")
            o, p = self.uv(p + 1)
            s = self.name(o)
            if s is None and self.strict:
                raise ValueError(f"string offset {o} is not a string start (before {p})")
            return s, p
        if t.startswith("StreamingRef_"):          # path string + uuid + u8 flags (07 when set)
            s, p = self.value("String", p)
            r, p = self.value("GGUUID", p)
            return ({"path": s, "uuid": r, "flags": b[p]} if s or b[p] not in (0, 7) else r), p + 1
        if t.startswith("Array_"):
            n, p = self.uv(p)
            if n > len(b) - p:                          # every element takes at least one byte
                raise ValueError(f"array of {n} at {p} runs past the end")
            et = t[6:]
            out = []
            for _ in range(n):
                x, p = self.value(et, p, depth + 1)
                out.append(x)
            return out, p
        if t.startswith(("Ref_", "cptr_")):
            return self.obj(p, depth + 1)
        if t in self.tid:                               # compound by value: bare type byte + fields
            if self.strict and b[p] != self.tid[t]:
                raise ValueError(f"compound {t}: type byte {b[p]} instead of {self.tid[t]} at {p}")
            self.mark(p, p + 1)
            return self.fields(b[p], p + 1, depth + 1)
        d = rtti().get(t)
        if d and d["kind"] == "enum":
            n = d["size"]
            x = int.from_bytes(b[p:p + n], "little")
            names = {e["value"]: e["name"] for e in d["values"]}
            names.update(ENUM_EXTRA.get(t, {}))
            if self.strict and x not in names:
                raise ValueError(f"enum {t}: unknown value {x} at {p}")
            return names.get(x, x), p + n
        if t == "WorldTransform":   # u8 01 = not set; 02 = quaternion 4 x f32 + position 3 x f64; 06 = position only
            if b[p] == 1:
                return None, p + 1
            if b[p] == 6:           # one case so far (PlayerRestoreState): position bit-equal to the header position
                return {"Position": self.finite(struct.unpack_from("<3d", b, p + 1), p + 1), "Rotation": None}, p + 25
            if b[p] != 2:
                raise ValueError(f"WorldTransform flag {b[p]:#x} at {p}")
            rot = self.finite(struct.unpack_from("<4f", b, p + 1), p + 1)
            pos = self.finite(struct.unpack_from("<3d", b, p + 17), p + 17)
            return {"Position": pos, "Rotation": rot}, p + 41
        raise ValueError(f"no decoder for type {t} at {p}")

    def fields(self, tid, p, depth=0):
        t = self.types[tid]
        out = {"_type": t["name"]}
        for f in t["fields"]:
            a = p
            self.stack.append((a, t["name"], f["name"]))
            try:
                out[f["name"]], p = self.value(f["type"], p, depth)
            except Exception:
                self.fail_at = self.fail_at or list(self.stack)
                raise
            finally:
                self.stack.pop()
            self.mark(a, p)
        h = CUSTOM.get(t["name"])
        if h:
            a = p
            self.owner = out                # the fields just read (QuestSystem's tail needs the job count)
            self.stack.append((a, t["name"], "(custom data)"))
            try:
                extra, p = h(self, p, depth)
            except Exception:
                self.fail_at = self.fail_at or list(self.stack)
                raise
            finally:
                self.stack.pop()
            self.mark(a, p)
            out.update(extra)
        return out, p

    def obj(self, p, depth=0):
        """Object with header `varint id, 01, type`; `00` = null pointer."""
        a = p
        if self.b[p] == 0:
            self.mark(p, p + 1)
            return None, p + 1
        oid, p = self.uv(p)
        # bare type byte, no id: QuestSystem.Story and every top-level system after QuestSystem. The field-less
        # ones must not be read as a header: their data can start with a count of 1 (`0a 01` = one timer)
        if self.b[p] != 1 or (depth == 0 and self.b[a] in self.fieldless):
            tid = self.b[a]
            self.mark(a, a + 1)
            o, p = self.fields(tid, a + 1, depth)
            return o, p
        tid = self.b[p + 1]
        self.mark(a, p + 2)
        o, p = self.fields(tid, p + 2, depth)
        o["_id"] = oid
        return o, p


# --- custom serialization (types whose data is not fully described by the schema) ---------------------
def _objlist(sv, p, depth):
    n, p = sv.uv(p)
    out = []
    for _ in range(n):
        o, p = sv.obj(p, depth + 1)
        out.append(o)
    return out, p


def _story(sv, p, depth):
    qs, p = _objlist(sv, p, depth)
    rs, p = _objlist(sv, p, depth)
    return {"QuestSaves": qs, "Representations": rs}, p


def _questrep(sv, p, depth):
    n, p = sv.uv(p)
    out = []
    for _ in range(n):
        k, p = sv.value("GGUUID", p)
        o, p = sv.obj(p, depth + 1)
        out.append({"Objective": k, "Save": o})
    return {"Objectives": out}, p


def _questsave(sv, p, depth):
    n, p = sv.uv(p)
    secs = []
    for _ in range(n):
        s, p = sv.value("GGUUID", p)
        st = ["Unavailable", "Available", "Completed", "Blocked"][sv.b[p]]
        r, p = sv.value("GGUUID", p + 1)
        f = sv.finite(struct.unpack_from("<f", sv.b, p), p)[0]
        p += 4
        secs.append({"Section": s, "State": st, "Ref": r, "Time": f})
    return {"Sections": secs}, p


def _timers(sv, p, depth):
    n, p = sv.uv(p)
    out = []
    for _ in range(n):
        k, p = sv.value("GGUUID", p)
        o, p = sv.obj(p, depth + 1)
        out.append({"Key": k, "Timer": o})
    return {"Timers": out}, p


def _habitat(sv, p, depth):
    n, p = sv.uv(p)
    out = []
    for _ in range(n):
        k, p = sv.value("GGUUID", p)
        out.append([k, sv.b[p]])
        p += 1
    return {"Habitats": out}, p


def _refs(sv, p):
    n, p = sv.uv(p)
    if p + 2 * n > len(sv.b):                        # garbage tried during resync: refs never raise by themselves
        raise ValueError(f"ref list of {n} at {p} runs past the end")
    out = []
    for _ in range(n):
        r, p = sv.value("GGUUID", p)
        out.append(r)
    return out, p


def _encounters(sv, p, depth):
    """WorldEncounterManager (no schema fields): 3 x f64 position | refs | n x (ref2, u64 time). The position equals
    the player position; the timed entries look like encounter cooldowns (meaning unverified)."""
    pos = sv.finite(struct.unpack_from("<3d", sv.b, p), p)
    refs, p = _refs(sv, p + 24)
    n, p = sv.uv(p)
    if p + 10 * n > len(sv.b):
        raise ValueError(f"encounter list of {n} at {p} runs past the end")
    timed = []
    for _ in range(n):
        r, p = sv.value("GGUUID", p)
        timed.append([r, struct.unpack_from("<Q", sv.b, p)[0]])
        p += 8
    return {"Position": pos, "Refs": refs, "Timed": timed}, p


def _badges(sv, p, depth):
    """MenuBadgeManager (no schema fields): refs | k lists of refs (14 in all saves) | two counts (always 0 so far).
    Probably the "new" badges of the menus (meaning unverified)."""
    seen, p = _refs(sv, p)
    k, p = sv.uv(p)
    if k > 64:
        raise ValueError(f"{k} badge lists at {p}: not a MenuBadgeManager")
    lists = []
    for _ in range(k):
        x, p = _refs(sv, p)
        lists.append(x)
    tail = []
    for _ in range(2):
        n, p = sv.uv(p)
        if n:
            raise ValueError(f"MenuBadgeManager tail count {n} at {p}: format unknown")
        tail.append(n)
    return {"Refs": seen, "Lists": lists}, p


def _generated_quest(sv, p, depth):
    """GeneratedQuestSave (an active job) is followed by its own list: count x (machine EntityResource, generated id),
    the machines the job asks for (docs/FORMAT.md "Generated quests")."""
    n, p = sv.uv(p)
    if n > 1000:
        raise ValueError(f"generated quest: {n} machines at {p}")
    machines = []
    for _ in range(n):
        x, p = sv.value("GGUUID", p)
        y, p = sv.value("GGUUID", p)
        machines.append([x, y])
    return {"Machines": machines}, p


def _questsystem(sv, p, depth):
    """QuestSystem tail after its fields: seven counted lists (docs/FORMAT.md "QuestSystem tail").
    "JobMachines" repeats the machine list of every active job, in the order of DynamicQuestManager.Saves.
    Non-strict: if the tail does not read, skip to the next system (_tail_resync) instead of losing the rest."""
    owner = sv.owner or {}
    jobs = ((owner.get("DynamicQuestManager") or {}).get("Saves")) or []
    machines = [job.get("Machines", []) for job in jobs if job]
    a = p
    try:
        extra, q = _questsystem_tail(sv, p)
        return {"JobMachines": machines, **extra}, q
    except (ValueError, IndexError, KeyError, struct.error) as e:
        if sv.strict:
            raise
        q = _tail_resync(sv, a)
        if q is None:
            raise
        sv.soft_errors.append((a, q, f"QuestSystem tail skipped ({e})"))
        sv.fail_at = None
        return {"JobMachines": machines, "TailError": str(e)}, q


def _questsystem_tail(sv, p):
    def pair(p):
        x, p = sv.value("GGUUID", p)
        y, p = sv.value("GGUUID", p)
        return [x, y], p

    def upgrade_job(p):
        x, p = sv.value("GGUUID", p)
        z, p = sv.value("StreamingRef_", p)
        return [x, z], p

    def trading_job(p):
        x, p = pair(p)
        z, p = sv.value("StreamingRef_", p)
        return x + [z], p

    def spawn(p):
        x, p = pair(p)
        return x + [sv.b[p]], p + 1

    def empty(p):
        raise ValueError(f"QuestSystem tail: list with unknown entries at {p}")

    def counted(read, p):
        n, p = sv.uv(p)
        if n > 1000:
            raise ValueError(f"QuestSystem tail: {n} entries at {p}")
        lst = []
        for _ in range(n):
            x, p = read(p)
            lst.append(x)
        return lst, p

    out = {}
    names = ("UpgradeJobs", "List1", "TradingJobs", "Spawns3", "List4", "Spawns5", "Spawns6")
    for name, read in zip(names, (upgrade_job, empty, trading_job, spawn, empty, spawn, spawn)):
        out[name], p = counted(read, p)
    return out, p


def _tail_resync(sv, a, span=20000):
    """Non-strict only: the first position after a where the field-less systems that follow QuestSystem
    (HabitatSystem .. MenuBadgeManager) all decode back to back with strict checks. -> position or None"""
    chain = [sv.tid[n] for n in FIELDLESS_SYSTEMS if n in sv.tid]
    for j in range(a, min(len(sv.b), a + span)):
        if sv.b[j] != chain[0]:
            continue
        snap, q = bytes(sv.used[j:j + span]), j
        sv.strict = True
        try:
            for tid in chain:
                if sv.b[q] != tid:
                    raise ValueError("chain broken")
                q = sv.fields(tid, q + 1)[1]
            return j
        except (ValueError, IndexError, KeyError, struct.error):
            pass
        finally:
            sv.strict = False
            sv.used[j:j + span] = snap
            sv.fail_at = None
    return None


CUSTOM = {"GeneratedQuestSave": _generated_quest, "QuestSystem": _questsystem, "WorldEncounterManager": _encounters, "MenuBadgeManager": _badges, "HabitatSystem": _habitat, "CountdownTimerManager": _timers, "Story": _story, "QuestSave": _questsave, "QuestRepresentationSave": _questrep}


# --- walking the stream ------------------------------------------------------------------------------
def _hdr(oid):
    return bytes([oid, 1]) if oid < 0x80 else b"\x81" + oid.to_bytes(2, "little") + b"\x01"


def roots(sv):
    """Type ids that no schema field refers to: candidates for top-level systems."""
    inner = set()
    for ty in sv.types:
        for f in ty["fields"]:
            x = f["type"]
            for pre in ("Array_", "Ref_", "cptr_"):
                if x.startswith(pre):
                    x = x[len(pre):]
            inner.add(x)
    return [n for n, ty in enumerate(sv.types) if ty["name"] not in inner and ty["name"] not in INNER]


# written only inside custom data or as components / subclasses of other states
INNER = {"QuestSave", "QuestRepresentationSave", "QuestObjectiveSave", "CountdownTimerSave",
         "HuntingGroundChallengeRestoreState", "BoardGameChallengeRestoreState", "FightingPitChallengeRestoreState",
         "InventoryWeaponItemRuntimeDataRestoreState", "AmmoSlotsRuntimeDataRestoreState",
         "ModdableItemRuntimeDataRestoreState", "ItemUpgradeRuntimeDataRestoreState",
         "SecondaryWeaponAbilityRuntimeDataRestoreState", "PlayerOutfitItemRuntimeDataRestoreState"}


def _system(sv, p):
    """One top-level system at p. QuestSystem has a full object header; every later system is a bare type byte
    followed by its fields (even if its first data byte is 01, which would look like a header)."""
    quest = sv.tid["QuestSystem"]
    if sv.b[p:p + 3] == _hdr(1) + bytes([quest]):
        return sv.obj(p)
    tid = sv.b[p]
    if tid >= len(sv.types) or tid == quest:
        return sv.obj(p)
    a = p
    o, q = sv.fields(tid, p + 1)
    sv.mark(a, a + 1)
    return o, q


def walk(sv, p, end, max_gap=60000):
    """Decode the top-level systems from p to end. They come in schema order; after a failure, search the
    nearest position where a later root type decodes, and record the skipped bytes as a gap."""
    rs = set(roots(sv))
    out, gaps, last = [], [], -1
    while p < end:
        snap = bytes(sv.used[p:end])
        try:
            if sv.b[p] not in rs and sv.b[p:p + 2] != _hdr(1):
                raise ValueError("not a root")
            o, q = _system(sv, p)
            if o is None or sv.tid[o["_type"]] not in rs or sv.tid[o["_type"]] <= last:
                raise ValueError("not a root")
            out.append((p, o))
            last = sv.tid[o["_type"]]
            p = q
            continue
        except (ValueError, IndexError, KeyError, struct.error) as e:
            err = str(e)
            sv.used[p:end] = snap
        z = end
        cands = {}
        for j in range(p + 1, min(end, p + max_gap)):
            c = sv.b[j]
            if c in rs and c > last and c not in cands:
                s2, br = bytes(sv.used[j:end]), sv.bad_refs
                try:
                    o, q = _system(sv, j)
                    if q - j >= 32 and sv.bad_refs == br and o["_type"] == sv.types[c]["name"]:
                        cands[c] = j
                        sv.used[j:end] = s2
                        sv.bad_refs = br
                        break
                except (ValueError, IndexError, KeyError, struct.error):
                    pass
                sv.used[j:end] = s2
                sv.bad_refs = br
        if cands:
            z = min(cands.values())
        gaps.append((p, z, err))
        p = z
    return out, gaps


def _ids(o):
    if isinstance(o, dict):
        if "_id" in o:
            yield o["_id"]
        for v in o.values():
            yield from _ids(v)
    elif isinstance(o, list):
        for v in o:
            yield from _ids(v)


# --- FactDatabase (custom serialization, first root, ~100 KB) ----------------------------------------
# Layout: varint n, then n records `context ref2 | u32 6 | 6 lists (u32 count + entries)`.
# Lists: 0 EnumFact (fact ref2, EnumFactEntry ref2), 1 IntegerFact (ref2, i32), 2 FloatFact (ref2, f32),
#        3 BooleanFact (ref2, u8), 4 Vec3Fact (ref2, 4 x f32), 5 WorldPositionFact (ref2, 3 x f64).
# Contexts: FactDatabaseGlobalContext, TrophySystemResource, CollectableManagerResource, ActivityMedal, Scene,
# and ~1,850 runtime entity ids (not in the game data).
FACT_LISTS = (("enum", 4), ("int", 6), ("float", 6), ("bool", 3), ("vec", 18), ("pos", 26))


def _fact_record(sv, p):
    b = sv.b
    if b[p:p + 2] not in sv.r2g or b[p + 2:p + 6] != b"\x06\0\0\0":
        return None
    q = p + 6
    for _, size in FACT_LISTS:
        n = struct.unpack_from("<I", b, q)[0]
        if n > 50000:
            return None
        q += 4 + n * size
    return q


def find_facts(sv, a, z):
    """Position of the record count: a varint n followed by n chained fact records."""
    for p in range(a, z):
        if sv.b[p + 2:p + 6] != b"\x06\0\0\0" or sv.b[p - 3] != 0x81:
            continue
        n = int.from_bytes(sv.b[p - 2:p], "little")
        q, k = p, 0
        while k < n:
            q = _fact_record(sv, q)
            if q is None:
                break
            k += 1
        if k == n and n:
            return p - 3
    return None


def facts(sv, p):
    """-> ({context guid: {list: [(fact guid, value)]}}, end)"""
    b = sv.b
    a = p
    n, p = sv.uv(p)
    out = {}
    for _ in range(n):
        ctx = sv.r2g[b[p:p + 2]]
        p += 6
        if sv.strict and ctx in out:
            raise ValueError(f"fact context {ctx} twice at {p - 6}")
        rec = out.setdefault(ctx, {})
        for name, size in FACT_LISTS:
            c = struct.unpack_from("<I", b, p)[0]
            p += 4
            lst = rec.setdefault(name, [])
            for _ in range(c):
                f = sv.ref(b[p:p + 2], p)
                if name == "enum":
                    val = sv.ref(b[p + 2:p + 4], p + 2)
                elif name == "int":
                    val = struct.unpack_from("<i", b, p + 2)[0]
                elif name == "float":
                    val = sv.finite(struct.unpack_from("<f", b, p + 2), p + 2)[0]
                elif name == "bool":
                    val = b[p + 2]
                elif name == "vec":
                    val = sv.finite(struct.unpack_from("<4f", b, p + 2), p + 2)
                else:
                    val = sv.finite(struct.unpack_from("<3d", b, p + 2), p + 2)
                lst.append((f, val))
                p += size
    sv.mark(a, p)
    return out, p


def facts_tail(sv, p):
    """Two lists right after the fact records: n x (ref2, compact int, u8) and n x (ref2, 3 x f64). The int is
    mostly -1 (ff); other values seen: 7, 98, and 0x81 + i16 in early saves. Meaning unknown."""
    a = p
    n, p = sv.uv(p)
    l1 = []
    for _ in range(n):
        g = sv.ref(sv.b[p:p + 2], p)
        i, p = sv.v(p + 2)
        l1.append((g, i, sv.b[p]))
        p += 1
    n, p = sv.uv(p)
    l2 = []
    for _ in range(n):
        l2.append((sv.ref(sv.b[p:p + 2], p), sv.finite(struct.unpack_from("<3d", sv.b, p + 2), p + 2)))
        p += 26
    sv.mark(a, p)
    return {"list1": l1, "list2": l2}, p


def world_clock(sv, p):
    """Block between the fact lists and QuestSystem (not in the schema): ref2 | u64 | f32 | u64 | f32 hour of day
    (0..24) | u32 (grows slowly, 28 -> 49 over the playthrough: probably in-game days) | u8 | 2 x f32 | u32 n |
    n x ref2 (sorted) | u8 0. Names other than the hour are guesses."""
    a = p
    f = struct.unpack_from("<QfQfIBffI", sv.b, p + 2)
    ref = sv.ref(sv.b[p:p + 2], p)
    sv.finite((f[1], f[3], f[6], f[7]), p)
    p += 2 + struct.calcsize("<QfQfIBffI")
    n = f[-1]
    if p + 2 * n + 1 > len(sv.b) or any(sv.b[p + 2 * i:p + 2 * i + 2] not in sv.r2g for i in range(n)):
        raise ValueError(f"world clock block does not fit at {a}")
    refs = [sv.r2g[sv.b[p + 2 * i:p + 2 * i + 2]] for i in range(n)]
    p += 2 * n
    if sv.b[p] != 0:
        raise ValueError(f"world clock block: end byte {sv.b[p]:#x} at {p}")
    p += 1
    sv.mark(a, p)
    return {"Ref": ref, "Time1": f[0], "Float1": f[1], "Time2": f[2], "HourOfDay": f[3], "Days": f[4],
            "Flag": f[5], "Float2": f[6], "Float3": f[7], "Refs": refs}, p


def lz4_block(src, out_len):
    """Plain LZ4 block decompression (no frame)."""
    out, p = bytearray(), 0
    while p < len(src):
        tok = src[p]
        p += 1
        lit = tok >> 4
        if lit == 15:
            while True:
                x = src[p]
                p += 1
                lit += x
                if x != 255:
                    break
        out += src[p:p + lit]
        p += lit
        if p >= len(src):
            break
        off = src[p] | src[p + 1] << 8
        p += 2
        m = tok & 15
        if m == 15:
            while True:
                x = src[p]
                p += 1
                m += x
                if x != 255:
                    break
        m += 4
        if not 0 < off <= len(out):
            raise ValueError("lz4: bad offset")
        for _ in range(m):
            out.append(out[-off])
    if len(out) != out_len:
        raise ValueError(f"lz4: {len(out)} bytes, expected {out_len}")
    return bytes(out)


def map_reveal(sv, p, decompress=False):
    """Block after InventoryOverflowRestoreState (not in the schema), probably the map reveal / fog of war:
    u8 n (87 in every current save) | n x (u8 counter (grows between saves), u8 slot (fixed order), varint side,
    varint length, LZ4 block -> side x side 8-bit pixels). 86 slots are 16 x 16, one (slot 190) is 256 x 256.
    -> {"Tiles": [[counter, slot, side, pixels or None]]}"""
    a = p
    n = sv.b[p]
    if not n:
        raise ValueError(f"map reveal: no tiles at {p}")
    p += 1
    tiles, streams = [], []
    for _ in range(n):
        c, slot = sv.b[p], sv.b[p + 1]
        side, p = sv.uv(p + 2)
        if side not in (16, 32, 64, 128, 256, 512):
            raise ValueError(f"map reveal: tile side {side} at {p}")
        ln, p = sv.uv(p)
        px = lz4_block(sv.b[p:p + ln], side * side)   # always: it is also the check that this is the block
        px = px if decompress else None
        tiles.append([c, slot, side, px])
        streams.append(sv.b[p:p + ln])
        p += ln
    # then u8 n | n x (u16 key, u8 flag, 3 x f64 world position) | u16: world points, maybe map markers
    n = sv.b[p]
    if n > 64:
        raise ValueError(f"map reveal: {n} points at {p}")
    p += 1
    points = []
    for _ in range(n):
        key, flag = struct.unpack_from("<HB", sv.b, p)
        xyz = struct.unpack_from("<3d", sv.b, p + 3)
        if not all(abs(v) < 20000 for v in xyz):                # also false for NaN
            raise ValueError(f"map reveal: point {xyz} at {p}")
        points.append([key, flag, xyz])
        p += 27
    tail = struct.unpack_from("<H", sv.b, p)[0]
    p += 2
    sv.mark(a, p)
    sv.lz4 = streams
    return {"Tiles": tiles, "Points": points, "Tail": tail, "_at": a}, p


def header_states(sv, a, fp):
    """The objects before the FactDatabase (layout after HZDCoreEditor's SaveGameSystem for Horizon Zero Dawn,
    adapted to HFW):
    u32 | 3 x f64 position | object handle (02) | ref2 (ff ff = none; HZD: "probably the mount") | u8 |
    3 x f64 position | 24 bytes (zero, or a third position) | 2 bytes (mostly 00 00) |
    streaming strategy data (format open) | SceneManager: varint n + n x ref2 ending exactly at the facts.
    The SceneManager list is the earliest list that ends exactly at the facts (later hits lie inside it)."""
    b = sv.b
    if b[a + 28] != 2 or (b[a + 29:a + 31] != bytes([0xff, 0xff]) and b[a + 29:a + 31] not in sv.r2g):
        raise ValueError("header: fixed part differs")
    hits = []
    for s in range(a + 82, fp):
        if b[s] not in (0x80, 0x81) and b[s] >= 0x80:
            continue
        n, q = sv.uv(s)
        if n and q + 2 * n == fp and all(b[q + 2 * i:q + 2 * i + 2] in sv.r2g for i in range(n)):
            hits.append((s, q, n))
    # every later hit lies inside the earliest list (two ref bytes that look like a count): take the earliest
    if not hits:
        raise ValueError("header: no SceneManager list")
    s, q, n = hits[0]
    sv.mark(a, a + 82)
    sv.mark(s, fp)
    out = {"Value0": struct.unpack_from("<I", b, a)[0],
           "Position": sv.finite(struct.unpack_from("<3d", b, a + 4), a + 4),
           "Ref": sv.r2g.get(b[a + 29:a + 31]), "Flag": b[a + 31],
           "Position2": sv.finite(struct.unpack_from("<3d", b, a + 32), a + 32),
           "Block3": sv.finite(struct.unpack_from("<3d", b, a + 56), a + 56),
           "Value80": struct.unpack_from("<H", b, a + 80)[0],
           "SceneManager": [sv.r2g[b[q + 2 * i:q + 2 * i + 2]] for i in range(n)]}
    return out, (a + 82, s)


# --- blocks outside the schema's object stream -----------------------------------------------------------------
def player_key(sv, p):
    """Six bytes between EconomyManagerRestoreState and PlayerRestoreState: String "player" | u8 (4 or 6) | u8 1.
    The meaning of the two bytes is open. (The string offset differs between saves, so the raw bytes do too.)"""
    a = p
    name, p = sv.value("String", p)
    x, y = sv.b[p], sv.b[p + 1]
    if name != "player" or x not in (4, 6) or y != 1:
        raise ValueError(f"player key block: {name!r}, {x}, {y} at {a}")
    p += 2
    sv.mark(a, p)
    return {"Name": name, "Value0": x, "Value1": y}, p


def object_index(sv, p):
    """Directly after the object stream: count x (type name String | count k | k x object id).
    -> [{"Type": name, "Ids": [id, ...]}]. It lists every object that has an id (check_object_index)."""
    a = p
    n, p = sv.uv(p)
    out, seen = [], set()
    for _ in range(n):
        name, p = sv.value("String", p)
        k, p = sv.uv(p)
        if not name or k > len(sv.b) - p:
            raise ValueError(f"object index: bad entry {name!r} x {k} before {p}")
        ids = []
        for _ in range(k):
            x, p = sv.uv(p)
            if x in seen:
                raise ValueError(f"object index: id {x} listed twice before {p}")
            seen.add(x)
            ids.append(x)
        out.append({"Type": name, "Ids": ids})
    sv.outer.append((a, p))
    return out, p


def _typed_ids(o):
    if isinstance(o, dict):
        if "_id" in o:
            yield o["_id"], o["_type"]
        for v in o.values():
            yield from _typed_ids(v)
    elif isinstance(o, list):
        for v in o:
            yield from _typed_ids(v)


# the index calls object 1 (decoded as QuestSystem) "Story", in every save
INDEX_ALIASES = {(1, "Story", "QuestSystem")}


def check_object_index(index, tree):
    """Cross-check of the decoded tree against the save's own object list.
    -> {"missing": listed but not decoded, "extra": decoded but not listed, "renamed": different type}"""
    listed = {i: e["Type"] for e in index for i in e["Ids"]}
    decoded = {}
    for key, value in tree.items():
        if key not in ("FactDatabase", "MapReveal", "ObjectIndex"):
            decoded.update(_typed_ids(value))
    return {"missing": sorted(set(listed) - set(decoded)), "extra": sorted(set(decoded) - set(listed)),
            "renamed": sorted((i, listed[i], decoded[i]) for i in set(listed) & set(decoded)
                              if listed[i] != decoded[i] and (i, listed[i], decoded[i]) not in INDEX_ALIASES)}


def type_count(sv):
    """The two bytes in front of the schema's first type: u8 number of types, 00. -> offset of those bytes"""
    p = sv.schema_at - 2
    if sv.b[p] != len(sv.types) or sv.b[p + 1] != 0:
        raise ValueError(f"type count {sv.b[p]} does not match the {len(sv.types)} types of the schema")
    sv.outer.append((p, p + 2))
    return p


def ref_list(sv, p):
    """After the schema's last type: count x (empty String | ref2), then 01 01 00 00 00 and the u32 size of the
    string table. Every entry resolves to a GUID; what the list is for is open. -> ([guid or None], end)"""
    a = p
    n, p = sv.uv(p)
    out = []
    for _ in range(n):
        s, p = sv.value("String", p)
        if s != "":
            raise ValueError(f"ref list: string {s!r} before {p}")
        out.append(sv.ref(sv.b[p:p + 2], p))
        p += 2
    end = p + 9
    if sv.b[p:end] != bytes([1, 1, 0, 0, 0]) + struct.pack("<I", len(sv.strtab)) or sv.b[end:end + 5] != b"Alway":
        raise ValueError(f"ref list does not end at the string table header ({p})")
    sv.outer.append((a, end))
    return out, end


def pre_schema_refs(sv, p):
    """Between the object index and the type count: u8 count x (u8 value, ref2). Seen: two or three entries, values
    2, 4 and 6. Meaning open. Must end exactly at the type count. -> ([{"Value", "Ref"}], end)"""
    a = p
    n = sv.b[p]
    p += 1
    end = sv.schema_at - 2
    if p + 3 * n != end:
        raise ValueError(f"pre-schema refs: {n} entries do not fill the {end - a} bytes at {a}")
    out = []
    for _ in range(n):
        out.append({"Value": sv.b[p], "Ref": sv.ref(sv.b[p + 1:p + 3], p + 1)})
        p += 3
    sv.outer.append((a, p))
    return out, p


def _crc32c_table():
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0x82F63B78 if c & 1 else c >> 1
        table.append(c)
    return table


_CRC32C = _crc32c_table()


def name_hash(name):
    """Hash of the name index: CRC32C (Castagnoli) with start value 0 and no final XOR, top bit cleared."""
    c = 0
    for x in name.encode():
        c = _CRC32C[(c ^ x) & 255] ^ (c >> 8)
    return c & 0x7FFFFFFF


def name_index(sv):
    """Behind the string table: u32 n, n x (u32 name_hash, u32 string offset). One entry per string, including the
    empty one; ends where the GUID table starts. Checks every hash, and that the string table holds nothing but the
    listed strings. The order of the entries is not explained. -> [(offset, name)] in file order"""
    a, z = sv.sec["name_index"]
    n = struct.unpack_from("<I", sv.b, a)[0]
    if a + 4 + 8 * n != z:
        raise ValueError(f"name index: {n} entries do not fill {z - a} bytes")
    out, rebuilt = [], bytearray(len(sv.strtab))
    for i in range(n):
        h, off = struct.unpack_from("<II", sv.b, a + 4 + 8 * i)
        name = sv.name(off)
        if name is None:
            raise ValueError(f"name index: offset {off} is not a string start")
        if name_hash(name) != h:
            raise ValueError(f"name index: hash of {name!r} is {name_hash(name):#x}, the save has {h:#x}")
        rebuilt[off:off + len(name.encode())] = name.encode()
        out.append((off, name))
    if bytes(rebuilt) != bytes(sv.strtab) or len({name for _, name in out}) != n:
        raise ValueError("name index: does not describe the string table completely and uniquely")
    sv.outer.append((a, z))
    sv.name_entries = out
    return out


def trailer(sv, table_header):
    """Last 8 bytes: u32 a, u32 b, both counted from 0x200 (where the position starts): a = end of the object
    section, b = start of the string table header behind the ref list."""
    a, b = struct.unpack_from("<II", sv.b, len(sv.b) - 8)
    if b + 0x200 != table_header:
        raise ValueError(f"trailer b = {b} does not point to the string table header at {table_header}")
    sv.outer.append((len(sv.b) - 8, len(sv.b)))
    return a, b


# --- strict mode: structure proof ------------------------------------------------------------------------------
def decode_strict(path):
    """Read the object section front to back without any search: every block must start where the previous one
    ended, and plausibility checks raise. Then the object index behind it must list exactly the decoded objects, and
    the pre-schema refs, the type count, the ref list, the name index and the trailer must fit. "holes" are the byte
    ranges inside the object section that are not parsed (the streaming block). The facts are the one start that is
    searched for. Other unparsed bytes of the file are listed by coverage().
    -> {"ok", "chain": [(start, end, name)], "holes": [(start, end, why)], "error": None or
        {"at": offset of the failing block, "block": name, "field": innermost (offset, type, field), "msg"},
        "end": last byte of the object section read, "section_end", "tree", "save"}"""
    sv = Save(path)
    sv.strict = True
    a, z = sv.sec["objects"]
    z += 4      # trailer.a counts from 0x200 (where the position starts), so the last object ends at a + 0x200
    chain, holes, tree = [], [], {}
    res = {"ok": False, "chain": chain, "holes": holes, "tree": tree, "error": None, "end": a,
           "section_end": z, "save": sv}
    p, block = a, "header"

    def step(name, reader, at):
        nonlocal p, block
        block, p = name, at
        o, q = reader(sv, at)
        chain.append((at, q, name))
        tree[name] = o
        p = res["end"] = q

    try:
        fp = find_facts(sv, a, z)
        if fp is None:
            raise ValueError("facts not found")
        tree["Header"], (ga, gz) = header_states(sv, a, fp)
        chain.append((a, fp, "Header"))
        holes.append((ga, gz, "streaming strategy data (format open)"))
        step("FactDatabase", facts, fp)
        step("FactTail", facts_tail, p)
        step("WorldClock", world_clock, p)
        rs, last = set(roots(sv)), -1
        while p < z:
            block = "next object"
            at = p
            first = chain[-1][2] == "WorldClock"
            if first:                       # QuestSystem has a full header (object id 1)
                if sv.b[at:at + 3] != _hdr(1) + bytes([sv.tid["QuestSystem"]]):
                    raise ValueError(f"QuestSystem does not start at {at}")
                tid = sv.tid["QuestSystem"]
            else:                           # every later system is a bare type byte
                tid = sv.b[at]
            if tid not in rs:
                raise ValueError(f"type byte {tid} at {at} is not a top-level system")
            if tid <= last:
                raise ValueError(f"{sv.types[tid]['name']} out of schema order at {at}")
            last = tid
            name = block = sv.types[tid]["name"]
            if chain[-1][2] == "PlayerKey" and name != "PlayerRestoreState":
                raise ValueError(f"expected PlayerRestoreState after the player key, found {name}")
            if first:
                o, q = sv.obj(at)
            else:
                sv.mark(at, at + 1)
                o, q = sv.fields(tid, at + 1)
            chain.append((at, q, name))
            tree[name] = o
            p = res["end"] = q
            if name == "EconomyManagerRestoreState":
                step("PlayerKey", player_key, p)
            elif name == "PlayerRestoreState":
                step("MapReveal", map_reveal, p)
        block = "end of section"
        if p != z:
            raise ValueError(f"last object ends at {p}, section ends at {z}")
        if "ChallengeManagerRestoreState" not in tree:
            raise ValueError("section ends before ChallengeManagerRestoreState")
        block = "ObjectIndex"
        index, q = object_index(sv, z)
        tree["ObjectIndex"] = index
        diff = check_object_index(index, tree)
        if any(diff.values()):
            raise ValueError("object index differs from the decoded objects: "
                             + ", ".join(f"{k} {len(v)} {v[:5]}" for k, v in diff.items() if v))
        chain.append((z, q, "ObjectIndex"))
        block, p = "PreSchemaRefs", q
        tree["PreSchemaRefs"], c = pre_schema_refs(sv, q)
        chain.append((q, c, "PreSchemaRefs"))
        block, p = "type count", c
        type_count(sv)
        block, p = "RefList", sv.schema_end
        tree["RefList"], q = ref_list(sv, sv.schema_end)
        chain.append((sv.schema_end, q, "RefList"))
        block, p = "name index", sv.sec["name_index"][0]
        name_index(sv)
        block, p = "trailer", len(sv.b) - 8
        trailer(sv, q - 9)
        res["ok"] = True
    except (ValueError, IndexError, KeyError, struct.error) as e:
        inner = sv.fail_at[-1] if sv.fail_at else None
        res["error"] = {"at": p, "block": block, "field": inner,
                        "path": " > ".join(f"{t}.{f}" for _, t, f in sv.fail_at or []),
                        "msg": f"{type(e).__name__}: {e}"}
    return res


# --- whole save ----------------------------------------------------------------------------------------
def decode(path, strict=False):
    """Decode a save: facts + all top-level systems after them. Returns a dict with the tree and coverage.
    A block that cannot be read does not spoil the rest: it is listed in "missing" and explained in "gaps".
    strict=True: the structure proof (decode_strict) instead; no resync."""
    if strict:
        return decode_strict(path)
    sv = Save(path)
    a, z = sv.sec["objects"]
    fp = find_facts(sv, a, z)
    tree, gaps = {}, []
    if fp is None:
        gaps.append((a, z, "facts not found"))
        p = a
    else:
        try:
            tree["Header"], (ga, gz) = header_states(sv, a, fp)
            gaps.append((ga, gz, "streaming strategy data (format open)"))
        except ValueError as e:
            gaps.append((a, fp, f"header before facts ({e})"))
        try:
            tree["FactDatabase"], p = facts(sv, fp)
            tail, p = facts_tail(sv, p)
            tree["FactDatabase"]["_tail"] = tail
        except (ValueError, IndexError, KeyError, struct.error) as e:
            tree.pop("FactDatabase", None)
            gaps.append((fp, fp, f"FactDatabase not readable ({type(e).__name__}: {e})"))
            p = a
        try:
            tree["WorldClock"], p = world_clock(sv, p)
        except (ValueError, IndexError, KeyError, struct.error):
            pass
    q = sv.b.find(_hdr(1) + bytes([sv.tid["QuestSystem"]]), p, z)  # QuestSystem: object id 1
    if q > p:
        gaps.append((p, q, "between facts and QuestSystem"))
        p = q
    out, g2 = walk(sv, p, z)
    gaps += g2
    for _, o in out:
        tree.setdefault(o["_type"], o)
    # the map reveal block sits in a gap right after InventoryOverflowRestoreState (a component of
    # PlayerRestoreState): the first gap where it decodes over more than 1 KB; then walk the rest
    for g in sorted(gaps):
        if g[2] != "header before facts" and "MapReveal" not in tree:
            snap = bytes(sv.used[g[0]:g[1]])
            try:
                mr, q = map_reveal(sv, g[0])
                if q - g[0] < 1000:
                    raise ValueError("too short for the map reveal block")
            except (ValueError, IndexError, struct.error):
                sv.used[g[0]:g[1]] = snap
                continue
            tree["MapReveal"] = mr
            gaps.remove(g)
            # everything the first walk met from here on is read again below: drop its objects (some are resync hits
            # inside the compressed map data, like a ghost BuyBackRestoreState) and its gap reports
            for at, o in out:
                if at >= g[0] and tree.get(o["_type"]) is o:
                    del tree[o["_type"]]
            for x in [x for x in gaps if x[0] > g[0]]:
                gaps.remove(x)
            # up to the real end of the object section (z + 4): early saves end in a block of a few bytes
            out2, g2 = walk(sv, q, z + 4)
            gaps += g2
            for _, o in out2:
                tree[o["_type"]] = o
            break
    gaps += sv.soft_errors
    # the six bytes before PlayerRestoreState show up as a gap of the walk
    for g in [g for g in gaps if g[1] - g[0] == 6]:
        try:
            tree["PlayerKey"], _ = player_key(sv, g[0])
            gaps.remove(g)
            break
        except (ValueError, IndexError):
            pass
    _decode_around(sv, tree, z + 4, gaps)
    missing = [name for name in CORE_BLOCKS if name not in tree]
    return {"save": sv, "tree": tree, "gaps": gaps, "missing": missing, "coverage": coverage(sv)}


# blocks every complete save has; decode() reports the absent ones in result["missing"]
CORE_BLOCKS = ("FactDatabase", "QuestSystem", "EconomyManagerRestoreState", "PlayerRestoreState",
               "ChallengeManagerRestoreState", "MapReveal", "ObjectIndex")


def _decode_around(sv, tree, section_end, gaps):
    """Normal mode: the blocks behind the object section. A failure is reported as a gap."""
    q = None
    try:
        tree["ObjectIndex"], q = object_index(sv, section_end)
        diff = check_object_index(tree["ObjectIndex"], tree)
        if any(diff.values()):
            gaps.append((section_end, section_end, "object index differs from the decoded objects: "
                         + ", ".join(f"{k} {len(v)}" for k, v in diff.items() if v)))
    except (ValueError, IndexError) as e:
        gaps.append((section_end, sv.schema_at, f"object index ({e})"))
    if q is not None:
        try:
            tree["PreSchemaRefs"], _ = pre_schema_refs(sv, q)
        except (ValueError, IndexError) as e:
            gaps.append((q, sv.schema_at - 2, str(e)))
    try:
        type_count(sv)
    except (ValueError, IndexError) as e:
        gaps.append((sv.schema_at - 2, sv.schema_at, str(e)))
    table_header = None
    try:
        tree["RefList"], end = ref_list(sv, sv.schema_end)
        table_header = end - 9
    except (ValueError, IndexError) as e:
        gaps.append((sv.schema_end, sv.schema_end, f"ref list ({e})"))
    try:
        name_index(sv)
    except (ValueError, IndexError, struct.error) as e:
        gaps.append((*sv.sec["name_index"], str(e)))
    if table_header is not None:
        try:
            trailer(sv, table_header)
        except ValueError as e:
            gaps.append((len(sv.b) - 4, len(sv.b), str(e)))


def coverage(sv):
    """Explained bytes: only bytes that a reader actually parsed. Every other range of the body is in "unread"
    as (start, end, where). "objects" is the object section; "body" is the whole body."""
    b = sv.b
    a, z = sv.sec["objects"]
    mask = bytearray(len(b))
    # sv.used only counts inside the object section: attempts of the resync leave stray marks behind it
    mask[a:z + 4] = sv.used[a:z + 4]
    strtab_at = b.find(b"AlwaysLoadedStreamingStrategyInstance")
    strtab_end = strtab_at + len(sv.strtab)          # name index and trailer are reported by their readers
    guids_at, guids_end = sv.sec["guids"]
    parsed = [(0, b.find(b"\0") + 1),                    # build string (read by read_header)
              (sv.schema_at, sv.schema_end),              # type list
              (strtab_at, strtab_end),                    # string table
              (guids_at, guids_end)]                      # GUID table
    for lo, hi in parsed + sv.outer:
        mask[lo:hi] = b"\1" * (hi - lo)
    regions = [(a, "fixed start"), (z + 4, "object section"), (sv.schema_at, "between objects and type list"),
               (strtab_at, "between type list and string table"), (guids_at, "name index entries"),
               (len(b), "trailer")]
    unread, p = [], mask.find(0)
    while p >= 0:
        q = mask.find(1, p)
        q = len(b) if q < 0 else q
        limit, where = next((lim, name) for lim, name in regions if p < lim)
        q = min(q, limit)
        unread.append((p, q, where))
        p = mask.find(0, q)
    obj = sum(sv.used[a:z])
    explained = sum(mask)
    return {"objects": z - a, "objects_explained": obj, "body": len(b), "body_explained": explained,
            "objects_pct": round(100 * obj / (z - a), 1), "body_pct": round(100 * explained / len(b), 1),
            "unread": unread}
