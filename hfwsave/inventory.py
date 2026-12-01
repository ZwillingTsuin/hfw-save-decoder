"""
Inventory from a decoded tree.

items(tree) -> [{guid, count, level, in?}]. guid is the item resource GUID of the game data (names are not part of
the save). Counted: what Aloy carries (InventoryRestoreState), the stash (InventoryOverflowRestoreState) and the
coils / weaves socketed in those items ("in" = the item they sit in). Not counted: BuyBackRestoreState (sold items).
level = upgrades done (ItemUpgradeRuntimeDataRestoreState.UpgradePathIndex + 1), None = none.
"""
from .blocks import MissingBlock, block

OWNED = ("InventoryRestoreState", "InventoryOverflowRestoreState")


def _add(out, entry, parent=None):
    item = {"guid": entry["Resource"], "count": entry["Amount"], "level": None}
    if parent:
        item["in"] = parent
    out.append(item)
    for state in entry.get("RuntimeDataStates") or []:
        if state["_type"] == "ItemUpgradeRuntimeDataRestoreState" and state["UpgradePathIndex"] >= 0:
            item["level"] = state["UpgradePathIndex"] + 1
        for mod in state.get("SocketedModificationItemStates") or []:
            if mod:
                _add(out, mod, item["guid"])


def items(tree):
    states = {c["_type"]: c for c in block(tree, "PlayerRestoreState")["ComponentRestoreStates"] if c}
    if OWNED[0] not in states:
        raise MissingBlock(OWNED[0])
    out = []
    for name in OWNED:
        for entry in states.get(name, {}).get("InventoryItems") or []:
            if entry:
                _add(out, entry)
    return out
