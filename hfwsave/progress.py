"""
Quest, loot and fact views of a decoded tree. Everything is returned as GUIDs: names live in the game files and
are not part of this package.

A view raises MissingBlock if the block it needs was not decoded (see decode()["missing"]). It never returns an
empty result instead: "not readable" must not look like "nothing collected".
"""
from .blocks import MissingBlock, block

RUN_STATE = {"Running": 0, "Paused": 1, "Cooldown": 4}  # EQuestRunState


def quests(tree):
    """-> [{guid, state, tracked, start_time, last_progress_time, run_state, sections, objectives}]"""
    story = block(tree, "QuestSystem").get("Story") or {}
    if "QuestSaves" not in story:
        raise MissingBlock("QuestSystem.Story.QuestSaves")
    # the representations only add tracking and objectives: quests are listed without them
    reps = {r["QuestResourceUUID"]: r for r in story.get("Representations") or []}
    out = []
    for q in story["QuestSaves"]:
        rep = reps.get(q["QuestResourceUUID"])
        out.append({
            "guid": q["QuestResourceUUID"], "state": q["State"], "tracked": bool(rep and rep["Tracked"]),
            "start_time": q["StartTime"], "last_progress_time": q["LastProgressTime"],
            "run_state": RUN_STATE.get(q["RunState"], q["RunState"]),
            "sections": [{"section": x["Section"], "state": x["State"], "ref": x["Ref"], "value": x["Time"]}
                         for x in q["Sections"]],
            "objectives": [{"guid": o["Objective"], "status_text": o["Save"]["StatusText"],
                            "uuids": o["Save"]["UUIDs"], "values": o["Save"]["Values"],
                            "created": o["Save"]["CreationTimeStamp"], "updated": o["Save"]["UpdateTimeStamp"]}
                           for o in rep["Objectives"]] if rep else []})
    return out


def loot_containers(tree):
    """Containers the save keeps a state for -> [{guid, items}]. An empty item list means looted."""
    return [{"guid": c["LootEntityUUID"],
             "items": [{"item": i["InventoryItemResourceUUID"], "uuid": i["InventoryItemUUID"], "amount": i["Amount"]}
                       for i in c["Items"]]}
            for c in block(tree, "EconomyManagerRestoreState")["LootContainerStates"]]


def fact_values(tree):
    """fact GUID -> [(context GUID, list name, value)] over all FactDatabase contexts. The game's own trophy
    progress, collectables and statistics are facts."""
    out = {}
    for ctx, rec in block(tree, "FactDatabase").items():
        if ctx == "_tail":
            continue
        for name, lst in rec.items():
            for fact, value in lst:
                out.setdefault(fact, []).append((ctx, name, value))
    return out
