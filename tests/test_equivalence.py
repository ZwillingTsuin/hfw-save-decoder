"""
Run the decoder over real saves. No save is part of the repository; the test is skipped unless you point to some.

  HFWSAVE_TEST_SAVES   folder with .dat saves (searched recursively). Use copies.
  HFWSAVE_REFERENCE    optional: folder of a reference implementation that has readers/hfw_save.py
                       (the decoder this package was extracted from). Every save is then decoded by both
                       and the results (normal and strict) must be identical.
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

SAVES = os.environ.get("HFWSAVE_TEST_SAVES")
REFERENCE = os.environ.get("HFWSAVE_REFERENCE")


def fingerprint(module, path):
    """Everything a decoder returns, as comparable text (repr also tells int from float and list from tuple)."""
    out, info = {}, {}
    try:
        r = module.decode(path)
        out["normal"] = repr((r["tree"], r["gaps"], r["coverage"]))
        info["coverage"] = r["coverage"]
    except (ValueError, IndexError, KeyError, struct.error) as e:
        out["normal"] = info["error"] = f"{type(e).__name__}: {e}"
    try:
        s = module.decode(path, strict=True)
        out["strict"] = repr((s["ok"], s["chain"], s["holes"], s["tree"], s["error"], s["end"]))
        info["strict_ok"] = s["ok"]
    except (ValueError, IndexError, KeyError, struct.error) as e:
        out["strict"] = f"{type(e).__name__}: {e}"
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

    def test_all_decode(self):
        self.assertEqual([(r["name"], r["error"]) for r in self.results if "error" in r], [])

    def test_all_pass_strict(self):
        self.assertEqual([r["name"] for r in self.results if not r["strict_ok"]], [])

    @unittest.skipUnless(REFERENCE, "set HFWSAVE_REFERENCE to compare with a reference implementation")
    def test_identical_to_reference(self):
        self.assertEqual([(r["name"], r["differs"]) for r in self.results if r["differs"]], [])


if __name__ == "__main__":
    unittest.main()
