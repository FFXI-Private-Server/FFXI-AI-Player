#!/usr/bin/env python3
"""Writes catalogue.json: what the shops near the AI players sell, and which gear and spells are any use.

Run again after changing shop prices or items. Needs DB_ROOT_PASSWORD, like setup.py.
"""
import json
import os
import re
from pathlib import Path

import pymysql
import yaml

HERE = Path(__file__).resolve().parent
SERVER = Path(os.environ.get("SERVER_DIR", Path.home() / "ffxi/baserepo"))
SHOP_ZONES = {z.lower(): z for z in ("Southern_San_dOria", "Northern_San_dOria", "Port_San_dOria", "Bastok_Markets", "Bastok_Mines", "Port_Bastok",
                                     "Windurst_Waters", "Windurst_Woods", "Port_Windurst")}
# Shops behind a menu: script -> the menu option for each stock list, in order
MENUS = {"Regine": [0, 1]}
# Everyone sees tier 3; tiers 1 and 2 depend on how the nation ranks, so they may be missing from the counter
STOCK = re.compile(r"\{\s*xi\.item\.(\w+),\s*(\d+),?\s*(\d)?,?\s*\}")
SPELLS = {"heal": ["cure", "cure_ii", "cure_iii"],
          "nuke": ["stone", "water", "aero", "fire", "blizzard", "thunder", "stone_ii", "water_ii"],
          "weaken": ["dia", "paralyze", "slow", "blind", "poison", "bio"]}
JOBS = {"war": 1, "mnk": 2, "whm": 3, "blm": 4, "rdm": 5, "thf": 6}
MAX_LEVEL = 30


def main():
    c = pymysql.connect(host="127.0.0.1", user="root", password=os.environ["DB_ROOT_PASSWORD"], database="xidb").cursor()
    ids = {m[1]: int(m[2]) for m in re.finditer(r"^\s+(\w+)\s*=\s*(\d+),", (SERVER / "scripts/enum/item.lua").read_text(), re.M)}
    spells = yaml.load((SERVER / "data/spells.yaml").read_text(), getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    spells = spells.get("spells", spells)
    out = {"spells": {}, "scrolls": {}, "gear": {}, "sell": {}, "names": {}, "prices": {}, "shops": []}

    for kind, names in SPELLS.items():
        for name in names:
            s = spells[name]
            jobs = {JOBS[j]: level for j, level in s["jobs"].items() if j in JOBS and isinstance(level, int)}
            out["spells"][s["id"]] = dict(name=name, kind=kind, mp=s["mp_cost"], cast=s["cast_time"], jobs=jobs)
            for suffix in ("", "_EX"):
                item = ids.get(f"SCROLL_OF_{name.upper()}{suffix}")
                if item:
                    out["scrolls"][item] = s["id"]

    c.execute("""SELECT e.itemId, e.level, e.jobs, e.slot, COALESCE(w.skill, 0), COALESCE(w.dmg, 0), COALESCE(w.delay, 0),
                 COALESCE((SELECT value FROM item_mods m WHERE m.itemId = e.itemId AND m.modId = 1), 0)
                 FROM item_equipment e LEFT JOIN item_weapon w ON w.itemId = e.itemId WHERE e.level <= %s AND e.jobs & 63""", (MAX_LEVEL,))
    for item, level, jobs, slots, skill, damage, delay, defence in c.fetchall():
        slot = (slots & -slots).bit_length() - 1
        if slot == 0 and skill in (1, 2, 3, 11, 12) and delay:
            # Fists hit with 3 damage of their own, on top of the weapon's
            score = round(float((damage + 3) if skill == 1 else damage) * 100 / float(delay), 2)
        elif slot >= 4 and defence > 0:
            score, skill = int(defence), 0
        else:
            continue
        out["gear"][item] = dict(level=level, jobs=jobs, slot=slot, skill=int(skill), score=score)

    # 0x1000 is the "can't be sold to a shop" flag
    c.execute("SELECT itemid, name, BaseSell, flags FROM item_basic WHERE itemid BETWEEN 1 AND 29000 AND BaseSell > 0")
    for item, name, price, flags in c.fetchall():
        if not flags & 0x1000:
            out["sell"][item] = price
    out["prices"] = {name.lower(): out["sell"][i] for name, i in ids.items() if i in out["sell"]}  # by name, for monster drops
    c.execute("SELECT itemid, name FROM item_basic")
    for item, name in c.fetchall():
        if item in out["gear"] or item in out["scrolls"]:
            out["names"][item] = re.sub("_ex$", "", name).replace("_", " ").title().replace(" Of ", " of ")

    for slug, folder in SHOP_ZONES.items():
        npcs = (SERVER / f"data/zones/{slug}/npcs.yaml").read_text()
        for path in sorted((SERVER / f"scripts/zones/{folder}/npcs").glob("*.lua")):
            text = path.read_text()
            where = re.search(rf"^  (\d{{8}}):\n    script:\s+{path.stem}\n(?:    display_name:.*\n)?    at:\s+\[([^\]]+)\]", npcs, re.M)
            if not where or not ("xi.shop.nation(" in text or "xi.shop.general(" in text):
                continue
            blocks = [b for b in re.findall(r"local stock\w*\s*=\s*\{(.*?)\n\s*\}\n", text, re.S)]
            if "startEvent" in text and path.stem not in MENUS:
                continue
            for n, block in enumerate(blocks):
                stock = {ids[m[1]]: int(m[2]) for m in STOCK.finditer(block) if m[1] in ids}
                stock = {i: p for i, p in stock.items() if i in out["gear"] or i in out["scrolls"]}
                if stock:
                    out["shops"].append(dict(key=f"{path.stem}{n or ''}", name=path.stem.replace("_", " "), npc=int(where[1]), zone=slug,
                                             pos=[float(v) for v in where[2].split(",")[:3]], menu=MENUS.get(path.stem, [None])[n], stock=stock))
    (HERE / "catalogue.json").write_text(json.dumps(out, separators=(",", ":")))
    print(f"{len(out['shops'])} shops, {len(out['gear'])} pieces of gear, {len(out['spells'])} spells")


if __name__ == "__main__":
    main()
