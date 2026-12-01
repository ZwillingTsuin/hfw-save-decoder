"""
What Aloy has equipped: PlayerRestoreState -> EquipmentSlotRestoreState of a decoded tree.

The slots do not name inventory items directly. EquippedItemUUIDs holds a version 3 (MD5 based) UUID of
(EQUIP_NS, InventoryItem.ObjectUUID). EQUIP_NS is a constant of the game: the only 16-byte value found in the
executable's data sections that explains all equip ids seen in the test saves.
Slot order seen in every save: six weapons, the outfit, the spear. PlayerOutfitRestoreState.ActiveParts is only the
look (it can show another outfit than the equipped one), so it is not used.
"""
import hashlib

from .blocks import block

EQUIP_NS = bytes.fromhex("81096d2dee664ef6b74cea5fbd8293af")


def equip_id(object_uuid):
    """32 hex digits of InventoryItem.ObjectUUID -> 32 hex digits as stored in the equipment slots"""
    h = bytearray(hashlib.md5(EQUIP_NS + bytes.fromhex(object_uuid)).digest())
    h[6] = h[6] & 0x0F | 0x30
    h[8] = h[8] & 0x3F | 0x80
    return bytes(h).hex()


def slots(tree):
    """decoded tree -> [{slot, item (resource GUID) or None, active}] for the filled equipment slots;
    active = in hand / worn right now (EquipmentSlotRestoreState.CurrentItems)"""
    states = {c["_type"]: c for c in block(tree, "PlayerRestoreState")["ComponentRestoreStates"] if c}
    for name in ("InventoryRestoreState", "EquipmentSlotRestoreState"):
        block(states, name)
    owned = {equip_id(x["ObjectUUID"]): x["Resource"]
             for x in states["InventoryRestoreState"]["InventoryItems"] if x and x.get("ObjectUUID")}
    eq = states["EquipmentSlotRestoreState"]
    return [{"slot": n, "item": owned.get(u), "active": u in eq["CurrentItems"]}
            for n, u in enumerate(eq["EquippedItemUUIDs"]) if u]
