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
    result = hfwsave.decode(path)
    tree = result["tree"]
    if result["missing"]:
        print("not readable in this save:", ", ".join(result["missing"]))

    def show(label, build):
        try:
            print(f"{label}: {build()}")
        except hfwsave.MissingBlock as e:
            print(f"{label}: {e}")

    def quests():
        states = Counter(q["state"] for q in progress.quests(tree))
        return ", ".join(f"{s} {n}" for s, n in states.most_common())

    def loot():
        containers = progress.loot_containers(tree)
        return f"{len(containers)} ({sum(not c['items'] for c in containers)} empty)"

    def stacks():
        items = inventory.items(tree)
        return f"{len(items)} stacks, {sum(i['level'] is not None for i in items)} upgraded items"

    show("quests", quests)
    show("loot containers with a saved state", loot)
    show("inventory", stacks)
    show("equipped slots", lambda: len(equipment.slots(tree)))
    show("distinct facts", lambda: len(progress.fact_values(tree)))


if __name__ == "__main__":
    main()
