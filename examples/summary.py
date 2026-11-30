"""Print a short overview of one save:  python examples/summary.py <save.dat>"""
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hfwsave  # noqa: E402
from hfwsave import equipment, inventory, progress  # noqa: E402


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    path = sys.argv[1]
    header = hfwsave.read_header(path)
    print(f"{header['kind']}: {header['title']}")
    tree = hfwsave.decode(path)["tree"]
    states = Counter(q["state"] for q in progress.quests(tree))
    print("quests:", ", ".join(f"{s} {n}" for s, n in states.most_common()))
    containers = progress.loot_containers(tree)
    print(f"loot containers with a saved state: {len(containers)} ({sum(not c['items'] for c in containers)} empty)")
    items = inventory.items(tree)
    print(f"inventory: {len(items)} stacks, {sum(i['level'] is not None for i in items)} upgraded items")
    print(f"equipped slots: {len(equipment.slots(tree))}")
    print(f"facts: {len(progress.fact_values(tree))} distinct facts")


if __name__ == "__main__":
    main()
