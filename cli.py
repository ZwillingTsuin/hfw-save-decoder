"""
Command line front end of hfwsave. Saves are only read.

  python cli.py --list                      saves in the save folder, newest first
  python cli.py <save>                      header + coverage
  python cli.py <save> --coverage           parsed bytes, systems, gaps, round trip with its list of copied blocks
  python cli.py <save> --tree [--depth N]   decoded tree as an outline
  python cli.py <save> --json out.json      write the decoded tree as JSON ("-" = stdout)
  python cli.py <save> --strict             structure proof without any resync (exit code 1 if it fails)

<save> is a path, or a bare name such as "manualsave3" that is looked up in the save folder:
--save-dir, else $HFWSAVE_SAVE_DIR, else ~/Documents/Horizon Forbidden West Complete Edition.
"""
import argparse
import json
import struct
import sys
from pathlib import Path

import hfwsave
from hfwsave import rebuild


def find_save(name, folder):
    path = Path(name)
    if path.is_file():
        return path
    hits = sorted(folder.rglob(f"{path.stem}.dat")) if folder.is_dir() else []
    if not hits:
        sys.exit(f"save not found: {name} (save folder: {folder})")
    if len(hits) > 1:
        sys.exit("more than one save of that name, give the full path:\n" + "\n".join(map(str, hits)))
    return hits[0]


def outline(value, name, depth, max_depth, max_items):
    pad = "  " * depth
    if isinstance(value, dict):
        children = [(k, v) for k, v in value.items() if k not in ("_type", "_id", "_at")]
        label = value.get("_type") or f"{{{len(children)}}}"
    elif isinstance(value, (list, tuple)) and any(isinstance(v, (dict, list, tuple)) for v in value):
        children = [(f"[{i}]", v) for i, v in enumerate(value)]
        label = f"[{len(value)}]"
    else:
        text = repr(value)
        print(f"{pad}{name}: {text if len(text) <= 100 else text[:97] + '...'}")
        return
    print(f"{pad}{name}: {label}")
    if depth >= max_depth:
        return
    for k, v in children[:max_items]:
        outline(v, k, depth + 1, max_depth, max_items)
    if len(children) > max_items:
        print(f"{pad}  ... {len(children) - max_items} more")


def print_rebuild(path):
    """Round trip in memory; nothing is written."""
    try:
        report = rebuild.verify(path)
    except (ValueError, KeyError, IndexError, OverflowError, struct.error) as e:
        print(f"round trip: not possible ({e})")
        return
    verdict = "identical" if report["identical"] else f"DIFFERS at byte {report['first_difference']}"
    total = sum(report["opaque"].values())
    print(f"round trip: rebuilt file is {verdict} ({report['size']} bytes)")
    print(f"copied unchanged, not rebuilt: {total} bytes = {100 * total / report['size']:.2f} % of the file")
    for name, size in report["opaque"].items():
        print(f"  {size:>7} bytes  {name}: {rebuild.OPAQUE[name]}")


def print_coverage(result):
    sv, c = result["save"], result["coverage"]
    print(f"objects explained {c['objects_explained']}/{c['objects']} bytes = {c['objects_pct']} %, "
          f"whole body {c['body_pct']} %   (embedded schema: {len(sv.types)} types)")
    print("top-level systems: " + ", ".join(result["tree"]))
    if result["missing"]:
        print("NOT READABLE in this save: " + ", ".join(result["missing"]))
    start = sv.sec["objects"][0]
    for a, z, why in sorted(result["gaps"]):
        print(f"  gap at {a - start:>7} ({z - a:>6} bytes): {why[:80]}")
    print("not parsed (offsets into the body):")
    for a, z, where in c["unread"]:
        print(f"  {a:>7} ({z - a:>6} bytes): {where}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read Horizon Forbidden West (PC) saves. Read-only.")
    ap.add_argument("save", nargs="?")
    ap.add_argument("--save-dir", type=Path)
    ap.add_argument("--list", action="store_true", help="list the saves in the save folder")
    ap.add_argument("--tree", action="store_true", help="print the decoded tree as an outline")
    ap.add_argument("--depth", type=int, default=3)
    ap.add_argument("--max-items", type=int, default=20)
    ap.add_argument("--coverage", action="store_true", help="explained bytes and gaps")
    ap.add_argument("--json", metavar="OUT", help='write the tree as JSON ("-" = stdout)')
    ap.add_argument("--strict", action="store_true", help="structure proof without any resync")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    folder = args.save_dir.expanduser() if args.save_dir else hfwsave.default_save_dir()
    if args.list:
        for s in hfwsave.saves(folder):
            print(f"{s['file']:24} {s['kind']:20} {s['title']}")
        return 0
    if not args.save:
        ap.error("give a save, or --list")
    path = find_save(args.save, folder)
    try:
        header = hfwsave.read_header(path)
        result = hfwsave.decode(path, strict=args.strict)
    except (ValueError, KeyError, IndexError, OSError, struct.error) as e:
        sys.exit(f"cannot decode {path.name}: {type(e).__name__}: {e}")
    status = 0 if result.get("ok", True) else 1
    if args.json == "-":
        json.dump(result["tree"], sys.stdout, default=str)
        return status
    print(f"{header['file']}: {header['kind']} | {header['title']} | {header['build']}")
    if args.strict:
        if result["ok"]:
            print(f"strict: OK, {len(result['chain'])} blocks back to back")
        else:
            err = result["error"]
            print(f"strict: FAILED in {err['block']} at offset {err['at']}: {err['msg']}  {err['path']}")
        for a, z, why in result["holes"]:
            print(f"  allowed hole ({z - a} bytes): {why}")
    elif args.coverage or not (args.tree or args.json):
        print_coverage(result)
        print_rebuild(path)
    if args.tree:
        for k, v in result["tree"].items():
            outline(v, k, 0, args.depth, args.max_items)
    if args.json:
        Path(args.json).write_text(json.dumps(result["tree"], default=str), encoding="utf-8")
        print("wrote", args.json)
    return status


if __name__ == "__main__":
    sys.exit(main())
