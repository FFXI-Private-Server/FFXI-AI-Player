#!/usr/bin/env python3
"""What the shopkeepers sell (see aiplayer/seller.py): writes sellers.json, and the SQL for the database server.

    DB_ROOT_PASSWORD=... stock.py AUCTIONBOT_FOLDER [SQL_FOLDER]

Prices are 10% below the cheapest the auction bot asks for one, and always at least 10% above what any shop pays.
SQL_FOLDER gets setup.sql (once, and after every change here) and restock.sql (every hour, on the hour).
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRYSTALS = "fire_crystal ice_crystal wind_crystal earth_crystal lightning_crystal water_crystal light_crystal dark_crystal".split()
PURSE = 20000           # gil each of them starts with, to have something to give
# For the first recipes of each craft
GOODS = {
    "wood": "arrowwood_log lauan_log maple_log ash_log piece_of_arrowwood_lumber piece_of_lauan_lumber piece_of_maple_lumber piece_of_ash_lumber chocobo_feather flint_stone",
    "smith": "chunk_of_copper_ore chunk_of_tin_ore bronze_ingot bronze_sheet handful_of_bronze_scales copper_ingot piece_of_ash_lumber square_of_grass_cloth square_of_sheep_leather flint_stone",
    "gold": "chunk_of_copper_ore chunk_of_zinc_ore copper_ingot brass_ingot bronze_ingot bronze_sheet chunk_of_tin_ore flint_stone square_of_sheep_leather beastcoin",
    "cloth": "clump_of_moko_grass ball_of_saruta_cotton spool_of_grass_thread spool_of_cotton_thread square_of_grass_cloth square_of_cotton_cloth chocobo_feather flint_stone piece_of_lauan_lumber square_of_sheep_leather",
    "leather": "sheepskin rabbit_hide lizard_skin square_of_sheep_leather flask_of_distilled_water clump_of_windurstian_tea_leaves willow_log square_of_grass_cloth spool_of_grass_thread handful_of_bronze_scales",
    "bone": "bone_chip seashell handful_of_fish_scales yagudo_feather rabbit_hide bat_fang piece_of_arrowwood_lumber bronze_sheet sheepskin clump_of_windurstian_tea_leaves",
    "alchemy": "flask_of_distilled_water clump_of_windurstian_tea_leaves willow_log beehive_chip lump_of_beeswax flask_of_olive_oil sprig_of_chamomile wijnruit bunch_of_kazham_peppers bone_chip",
    "cook": "flask_of_distilled_water crayfish slice_of_hare_meat bird_egg ear_of_millioncorn chunk_of_rock_salt bag_of_horo_flour pot_of_crying_mustard saruta_orange la_theine_cabbage",
}
PLACES = [("San d'Oria", "southern_san_doria", "wood"), ("San d'Oria", "southern_san_doria", "leather"), ("San d'Oria", "southern_san_doria", "cook"),
          ("Bastok", "bastok_mines", "smith"), ("Bastok", "bastok_mines", "alchemy"), ("Bastok", "bastok_markets", "gold"), ("Bastok", "bastok_markets", "wood"),
          ("Windurst", "windurst_woods", "cloth"), ("Windurst", "windurst_woods", "bone"), ("Windurst", "windurst_woods", "cook")]


def price(bot, item):
    """Gil for one. None if that can't be both cheaper than the auction house and more than a shop pays."""
    asked = [bot.list_price(item, s) / bot.units(item, s) for s in (0, 1) if (o := bot.offers.get((item, s))) and o.copies and bot.sellable(item, s)]
    if not asked:
        return None
    ours = max(-(-min(asked) * 9 // 10), -(-bot.npc_pays(item) * 11 // 10))        # rounded up: the auction bot buys at 90%
    return int(ours) if ours < min(asked) else None


def main():
    import pymysql
    sys.path.insert(0, sys.argv[1])
    from auctionbot import Bot, load_npc_prices, parse_prices
    folder = Path(sys.argv[1])
    bot = Bot.__new__(Bot)
    bot.cfg, bot.npc, bot.offers = {"bot": {}}, load_npc_prices(folder / "npc-prices.csv"), parse_prices((folder / "prices.csv").read_text("utf-8-sig"))
    c = pymysql.connect(host=os.environ.get("DB_HOST", "127.0.0.1"), user="root", password=os.environ["DB_ROOT_PASSWORD"], database=os.environ.get("DB_NAME", "xidb")).cursor()
    c.execute("SELECT itemid, stackSize, flags, aH, BaseSell, name FROM item_basic")
    rows = c.fetchall()
    bot.items, ids, names = {r[0]: r[1:5] for r in rows}, {}, {r[0]: r[5].replace("_", " ") for r in rows}
    for r in rows:
        ids.setdefault(r[5], r[0])
    file = HERE / "sellers.json"
    who = list(json.loads(file.read_text())["sellers"]) if file.exists() else []
    if len(who) < len(PLACES):
        raise SystemExit("sellers.json has to name the ten players first")
    prices, sellers = {}, {}
    for name, (city, zone, craft) in zip(who, PLACES):
        goods = [ids[g] for g in CRYSTALS + GOODS[craft].split()]
        for item in goods:
            prices[item] = price(bot, item)
        sellers[name] = dict(city=city, zone=zone, craft=craft, goods=[i for i in goods if prices[i]])
    for item in [i for i, p in prices.items() if not p]:
        print("left out, no price fits:", names[item])
    prices = {i: p for i, p in prices.items() if p}
    file.write_text(json.dumps(dict(prices=prices, names={i: names[i] for i in prices}, sellers=sellers), indent=1))
    print(len(sellers), "shopkeepers,", len(prices), "different things")
    if len(sys.argv) > 2:
        out = Path(sys.argv[2])
        lines = ["START TRANSACTION;", "CREATE TABLE IF NOT EXISTS ai_sellers (charid INT UNSIGNED, itemid SMALLINT UNSIGNED, quantity INT UNSIGNED, PRIMARY KEY (charid, itemid));"]
        for name, s in sellers.items():
            find = f"FROM chars c JOIN char_vars v ON v.charid = c.charid AND v.varname = 'AIPlayer' AND v.value = 1 WHERE c.charname = '{name}'"
            lines.append(f"INSERT INTO delivery_box (charid, charname, box, itemid, quantity, senderid, sender) SELECT c.charid, c.charname, 1, 65535, {PURSE}, 0, 'Supplier' {find} "
                         "AND NOT EXISTS (SELECT 1 FROM ai_sellers a WHERE a.charid = c.charid);")
            lines.append(f"DELETE a FROM ai_sellers a JOIN chars c USING (charid) WHERE c.charname = '{name}';")
            lines += [f"INSERT INTO ai_sellers SELECT c.charid, {i}, {bot.items[i][0]} {find};" for i in s["goods"]]
        (out / "setup.sql").write_text("\n".join(lines + ["COMMIT;"]) + "\n")
        (out / "restock.sql").write_text(RESTOCK)


# Only what is missing from their bag and their mail. Row by row, because the trigger on delivery_box looks for the next free place.
RESTOCK = """DELIMITER //
FOR lacks IN (
    SELECT a.charid, c.charname, a.itemid, CAST(a.quantity AS SIGNED)
        - COALESCE((SELECT SUM(i.quantity) FROM char_inventory i WHERE i.charid = a.charid AND i.location = 0 AND i.itemid = a.itemid), 0)
        - COALESCE((SELECT SUM(d.quantity) FROM delivery_box d WHERE d.charid = a.charid AND d.box = 1 AND d.itemid = a.itemid), 0) AS missing
    FROM ai_sellers a JOIN chars c USING (charid) HAVING missing > 0)
DO
    INSERT INTO delivery_box (charid, charname, box, itemid, quantity, senderid, sender) VALUES (lacks.charid, lacks.charname, 1, lacks.itemid, lacks.missing, 0, 'Supplier');
END FOR //
DELIMITER ;
"""

if __name__ == "__main__":
    main()
