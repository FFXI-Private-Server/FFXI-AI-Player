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
          "weaken": ["dia", "paralyze", "slow", "blind", "poison", "bio"],
          # What aiplayer/training.py uses
          "banish": ["banish"], "drain": ["drain", "aspir"], "sleep": ["sleep"], "regen": ["regen"], "raise": ["raise", "raise_ii", "raise_iii"],
          "guard": ["protect", "shell"], "guard all": ["protectra", "shellra"], "enchant": ["enthunder", "enstone"]}
# Shops further away, for the one thing that is worth the trip: zone, folder, shopkeeper, items
FAR_SHOPS = [("selbina", "Selbina", "Quelpia", ["SCROLL_OF_RAISE"])]
JOBS = {"war": 1, "mnk": 2, "whm": 3, "blm": 4, "rdm": 5, "thf": 6}
MAX_LEVEL = 50
ONLY_RACE = 276                 # item mod: only some races can wear it


# People and things in the missions of aiplayer/goals.py. A third value is where to stand, if that isn't in the server's files
PEOPLE = ["southern_san_doria/Ambrotien", "bastok_mines/Rashid", "zeruhn_mines/Makarim", "metalworks/Naji", "port_windurst/Janshura-Rashura",
          "port_windurst/Hakkuru-Rinkuru", "selbina/Isacio", "mhaura/Vera", *[f"inner_horutoto_ruins/_5c{x}" for x in "5pqrstu"]]
GUARDS = ["southern_san_doria/Aravoge_TK", "southern_san_doria/Arpevion_TK", "bastok_mines/Crying_Wind_IM", "bastok_markets/Rabid_Wolf_IM", "windurst_woods/Harara_WW"]


def turned_off():
    """The expansions this server has switched off. Their shopkeepers and other NPCs aren't there."""
    text = "".join((SERVER / f"settings/{f}").read_text() for f in ("default/main.lua", "main.lua") if (SERVER / f"settings/{f}").exists())
    settings = {m[1]: int(m[2]) for m in re.finditer(r"^\s*(RESTRICT_CONTENT|ENABLE_\w+)\s*=\s*(\d+)", text, re.M)}      # main.lua comes last, and wins
    return {name[7:].lower() for name, on in settings.items() if name.startswith("ENABLE_") and not on} if settings.get("RESTRICT_CONTENT") else set()


def people_of(slug):
    """A zone's npcs.yaml without the NPCs of expansions that are off."""
    off = turned_off()
    entries = re.split(r"(?m)^(?=  \d{8}:\n)", (SERVER / f"data/zones/{slug}/npcs.yaml").read_text())
    return "".join(e for e in entries if not ((m := re.search(r"^    content:\s+(\w+)", e, re.M)) and m[1] in off))


def standing(slug, script):
    """[(number, position)] of every NPC in a zone with this script."""
    text = people_of(slug)
    return [(int(m[1]), [float(v) for v in m[2].split(",")[:3]]) for m in
            re.finditer(rf"^  (\d{{8}}):\n    script:\s+{re.escape(script)}\n(?:    display_name:.*\n)?    at:\s+\[([^\]]+)\]", text, re.M)]


def main():
    c = pymysql.connect(host="127.0.0.1", user="root", password=os.environ["DB_ROOT_PASSWORD"], database="xidb").cursor()
    ids = {m[1]: int(m[2]) for m in re.finditer(r"^\s+(\w+)\s*=\s*(\d+),", (SERVER / "scripts/enum/item.lua").read_text(), re.M)}
    spells = yaml.load((SERVER / "data/spells.yaml").read_text(), getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    spells = spells.get("spells", spells)
    names_of = {}
    for name, item in ids.items():
        names_of.setdefault(item, []).append(name.lower())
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
                 COALESCE((SELECT value FROM item_mods m WHERE m.itemId = e.itemId AND m.modId = 1), 0), e.rslot
                 FROM item_equipment e LEFT JOIN item_weapon w ON w.itemId = e.itemId WHERE e.level <= %s AND e.jobs & 63""", (MAX_LEVEL,))
    for item, level, jobs, slots, skill, damage, delay, defence, blocks in c.fetchall():
        slot = (slots & -slots).bit_length() - 1
        if slot == 0 and skill in (1, 2, 3, 11, 12) and delay:
            # Fists hit with 3 damage of their own, on top of the weapon's
            score = round(float((damage + 3) if skill == 1 else damage) * 100 / float(delay), 2)
        elif slot >= 4 and defence > 0:
            score, skill = int(defence), 0
        else:
            continue
        out["gear"][item] = dict(level=level, jobs=jobs, slot=slot, skill=int(skill), score=score, **({"blocks": blocks} if blocks else {}))     # blocks: slots that stay empty with it

    # 0x1000 is the "can't be sold to a shop" flag
    c.execute("SELECT itemid, name, BaseSell, flags FROM item_basic WHERE itemid BETWEEN 1 AND 29000 AND BaseSell > 0")
    for item, name, price, flags in c.fetchall():
        if not flags & 0x1000:
            out["sell"][item] = price
    out["prices"] = {name.lower(): out["sell"][i] for name, i in ids.items() if i in out["sell"]}  # by name, for monster drops
    # What the auction bot pays: it shows that at the top of each item's price history
    out["auction"], out["stack"], out["all_names"], out["loot_names"] = {}, {}, {}, {}
    # 0x40 can't be auctioned. 0x1000 can't be sold to a shop, such as the free gear everyone starts with: that isn't sold here either
    c.execute("SELECT a.itemid, a.stack, a.sale FROM auction_house a JOIN item_basic b ON b.itemid = a.itemid "
              "WHERE a.seller = 0 AND a.buyer = 0 AND a.buyer_name = 'Bot-Buys' AND NOT b.flags & 0x1040")
    for item, stack, price in c.fetchall():
        out["auction"].setdefault(item, [0, 0])[1 if stack else 0] = price
    # Gear the bot sells there, except for the rare pieces that cost a fortune
    c.execute("SELECT a.itemid, a.sale FROM auction_house a WHERE a.seller = 0 AND a.buyer = 0 AND a.seller_name = 'Bot-Sells' AND a.stack = 0 "
              "AND NOT EXISTS (SELECT 1 FROM item_mods m WHERE m.itemId = a.itemid AND m.modId = %s AND m.value > 0)", (ONLY_RACE,))
    out["bids"] = {item: price for item, price in c.fetchall() if item in out["gear"] and price <= max(1500, 300 * out["gear"][item]["level"])}
    c.execute("SELECT itemid, stackSize, name FROM item_basic")
    for item, size, name in c.fetchall():
        if item in out["auction"]:
            out["stack"][item], out["all_names"][item] = size, name.replace("_", " ")
            single, stack = out["auction"][item]
            for script_name in names_of.get(item, ()):
                out["prices"][script_name] = max(out["prices"].get(script_name, 0), single, stack // max(size, 1))
                out["loot_names"][script_name] = name.replace("_", " ")
    out["counters"] = [dict(zone=slug, pos=pos) for slug in SHOP_ZONES for _, pos in standing(slug, "Auction_Counter")]
    out["guards"] = [dict(zone=g.split("/")[0], npc=npc, pos=pos) for g in GUARDS for npc, pos in standing(*g.split("/"))[:1]]
    out["people"] = {who: dict(npc=npc, pos=pos) for who in PEOPLE for npc, pos in standing(*who.split("/"))[:1]}
    if len(out["people"]) < len(PEOPLE) or len(out["guards"]) < len(GUARDS):
        raise SystemExit(f"Not found: {set(PEOPLE) - set(out['people'])}, {len(out['guards'])} guards")

    c.execute("SELECT itemid, name FROM item_basic")
    for item, name in c.fetchall():
        if item in out["gear"] or item in out["scrolls"]:
            out["names"][item] = re.sub("_ex$", "", name).replace("_", " ").title().replace(" Of ", " of ")

    for slug, folder in SHOP_ZONES.items():
        npcs = people_of(slug)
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
    for slug, folder, npc, items in FAR_SHOPS:
        prices = {m[1]: int(m[2]) for m in STOCK.finditer((SERVER / f"scripts/zones/{folder}/npcs/{npc}.lua").read_text())}
        number, pos = standing(slug, npc)[0]
        out["shops"].append(dict(key=npc, name=npc, npc=number, zone=slug, pos=pos, menu=None, far=True, stock={ids[i]: prices[i] for i in items}))
    (HERE / "catalogue.json").write_text(json.dumps(out, separators=(",", ":")))
    print(f"{len(out['shops'])} shops, {len(out['gear'])} pieces of gear, {len(out['spells'])} spells")


if __name__ == "__main__":
    main()
