"""
Run the decoder over real saves. No save is part of the repository; the test is skipped unless you point to some.

  HFWSAVE_TEST_SAVES   folder with .dat saves (searched recursively). Use copies.
  HFWSAVE_REFERENCE    optional: folder of a reference implementation that has readers/hfw_save.py
                       (the decoder this package was extracted from). Every save is then decoded by both, and
                       every value both of them read must be identical (normal and strict).
  HFWSAVE_WORKERS      worker processes (default: CPU count, at most 12)

Each save is decoded once per implementation and mode.
"""
import importlib
import os
import struct
import sys
import unittest
from multiprocessing import Pool
from pathlib import Path

import hfwsave
from hfwsave import rebuild

SAVES = os.environ.get("HFWSAVE_TEST_SAVES")
REFERENCE = os.environ.get("HFWSAVE_REFERENCE")

# blocks and fields this package parses and the reference does not; everything else must be identical
ADDED = ("PlayerKey", "ObjectIndex", "PreSchemaRefs", "RefList")
ADDED_HEADER_FIELDS = ("Value80",)


def shared(tree):
    out = {k: v for k, v in tree.items() if k not in ADDED}
    if "Header" in out:
        out["Header"] = {k: v for k, v in out["Header"].items() if k not in ADDED_HEADER_FIELDS}
    quests = out.get("QuestSystem")
    jobs = ((quests or {}).get("DynamicQuestManager") or {}).get("Saves")
    if jobs:                    # this package also stores each job's machine list on the job itself
        manager = dict(quests["DynamicQuestManager"], Saves=[{k: v for k, v in j.items() if k != "Machines"}
                                                             for j in jobs])
        out["QuestSystem"] = dict(quests, DynamicQuestManager=manager)
    return out


def normal_differs(normal, strict):
    """Systems whose values differ between the two modes. The fact database is arranged differently: the strict tree
    keeps the two lists behind the facts as "FactTail"."""
    # a system only the normal mode has would be a ghost found by the resync
    bad = [k for k in normal if k != "FactDatabase" and (k not in strict or repr(normal[k]) != repr(strict[k]))]
    facts = {k: v for k, v in normal.get("FactDatabase", {}).items() if k != "_tail"}
    if repr(facts) != repr(strict.get("FactDatabase")):
        bad.append("FactDatabase")
    return bad


def fingerprint(module, path):
    """The decoded values as comparable text (repr also tells int from float and list from tuple). Coverage numbers,
    gaps and holes are not compared: they describe how much a decoder reads, not what it read."""
    out, info = {}, {}
    try:
        r = module.decode(path)
        # per system: the order of the systems in the normal tree is not part of the comparison
        out["normal"] = sorted((k, repr(v)) for k, v in shared(r["tree"]).items())
        info["coverage"] = r["coverage"]
        normal_tree = r["tree"]
        if module is hfwsave:
            info["missing"] = r["missing"]
        info["added"] = sum(k in r["tree"] for k in ADDED)
        info["gaps"] = sorted(why for _, _, why in r["gaps"])
    except (ValueError, IndexError, KeyError, struct.error) as e:
        out["normal"] = info["error"] = f"{type(e).__name__}: {e}"
    try:
        s = module.decode(path, strict=True)
        chain = [x for x in s["chain"] if x[2] not in ADDED]
        out["strict"] = repr((s["ok"], chain, shared(s["tree"]), s["error"], s["end"]))
        info["strict_ok"] = s["ok"]
        info["holes"] = tuple(why for _, _, why in s["holes"])
        if module is hfwsave and s["ok"]:
            info["modes_differ"] = normal_differs(normal_tree, s["tree"])
            # round trip, from the same strict decode
            info["rebuild"] = rebuild.compare(s, path)
    except (ValueError, IndexError, KeyError, OverflowError, struct.error) as e:
        out["strict"] = f"{type(e).__name__}: {e}"
        info["rebuild_error"] = out["strict"]
        info["strict_ok"] = False
    return out, info


def check_one(job):
    path, reference = job
    mine, info = fingerprint(hfwsave, path)
    info["name"] = Path(path).name
    if reference:
        sys.dont_write_bytecode = True      # the reference folder is only read
        if reference not in sys.path:
            sys.path.append(reference)
        theirs, _ = fingerprint(importlib.import_module("readers.hfw_save"), path)
        info["differs"] = [k for k in mine if mine[k] != theirs[k]]
    return info


@unittest.skipUnless(SAVES, "set HFWSAVE_TEST_SAVES to a folder of saves")
class RealSaves(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        paths = sorted(str(p) for p in Path(SAVES).expanduser().rglob("*.dat") if p.stem != "profile")
        if not paths:
            raise unittest.SkipTest(f"no .dat files in {SAVES}")
        workers = int(os.environ.get("HFWSAVE_WORKERS") or min(12, os.cpu_count() or 1))
        with Pool(workers) as pool:
            cls.results = pool.map(check_one, [(p, REFERENCE) for p in paths], chunksize=1)
        cls.report()

    @classmethod
    def report(cls):
        ok = [r for r in cls.results if "coverage" in r]
        print(f"\n{len(cls.results)} saves, {len(ok)} decoded, "
              f"{sum(r['strict_ok'] for r in cls.results)} pass strict mode")
        for key in ("objects_pct", "body_pct"):
            values = sorted(r["coverage"][key] for r in ok)
            if values:
                print(f"  {key}: min {values[0]}, median {values[len(values) // 2]}, max {values[-1]}")
        unread = {}
        for r in ok:
            per = {}
            for a, z, where in r["coverage"]["unread"]:
                per[where] = per.get(where, 0) + z - a
            for where, n in per.items():
                unread.setdefault(where, []).append(n)
        built = [r["rebuild"] for r in cls.results if "rebuild" in r]
        print(f"  rebuilt byte for byte: {sum(b['identical'] for b in built)}/{len(cls.results)}")
        for name in rebuild.OPAQUE:
            sizes = sorted(b["opaque"][name] for b in built)
            if sizes:
                print(f"    copied unchanged, {name}: {sizes[0]} to {sizes[-1]} bytes (median {sizes[len(sizes) // 2]})")
        totals = sorted(sum(b["opaque"].values()) for b in built)
        if totals:
            print(f"    copied in total: {totals[0]} to {totals[-1]} bytes (median {totals[len(totals) // 2]}); "
                  f"over all saves {sum(totals)} of {sum(b['size'] for b in built)} bytes")
        shares = sorted(100 * (1 - sum(b["opaque"].values()) / b["size"]) for b in built)
        if shares:
            print(f"    share of the file rebuilt from decoded values: min {shares[0]:.2f} %, "
                  f"median {shares[len(shares) // 2]:.2f} %")
        for where, values in unread.items():
            values.sort()
            print(f"  not parsed, {where}: in {len(values)} saves, {values[0]} to {values[-1]} bytes "
                  f"(median {values[len(values) // 2]})")

    def test_rebuild_is_byte_identical(self):
        bad = [(r["name"], r.get("rebuild_error") or r.get("rebuild", {}).get("first_difference"))
               for r in self.results if not r.get("rebuild", {}).get("identical")]
        self.assertEqual(bad[:5], [], f"{len(bad)} of {len(self.results)} saves differ")

    def test_no_block_is_missing(self):
        self.assertEqual([(r["name"], r["missing"]) for r in self.results if r.get("missing")][:5], [])

    def test_normal_mode_reads_the_same_values_as_strict_mode(self):
        self.assertEqual([(r["name"], r["modes_differ"]) for r in self.results if r.get("modes_differ")][:5], [])

    def test_all_decode(self):
        self.assertEqual([(r["name"], r["error"]) for r in self.results if "error" in r], [])

    def test_all_pass_strict(self):
        self.assertEqual([r["name"] for r in self.results if not r["strict_ok"]], [])

    def test_normal_mode_reads_the_outer_blocks(self):
        self.assertEqual([r["name"] for r in self.results if r.get("added") != len(ADDED)], [])

    def test_only_known_holes(self):
        known = ("streaming strategy data (format open)",)
        self.assertEqual([r["name"] for r in self.results if r.get("holes") != known], [])
        self.assertEqual([(r["name"], r["gaps"]) for r in self.results
                          if r.get("gaps") != ["streaming strategy data (format open)"]], [])

    @unittest.skipUnless(REFERENCE, "set HFWSAVE_REFERENCE to compare with a reference implementation")
    def test_identical_to_reference(self):
        self.assertEqual([(r["name"], r["differs"]) for r in self.results if r["differs"]], [])


if __name__ == "__main__":
    unittest.main()
