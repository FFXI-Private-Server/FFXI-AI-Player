#!/usr/bin/env python3
"""One-time setup: the AI players' game accounts, characters and config.toml.

Needs the MariaDB root password in the DB_ROOT_PASSWORD environment variable. The accounts are
ordinary ones with no GM powers. Creates the same rows the login server writes for a new player.
Running it again only adds groups and players that are missing from config.toml.
For a database on another machine: `setup.py --sql FILE` writes the statements to a file instead (it holds password hashes: delete it afterwards).
"""
import json
import os
import re
import secrets
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bcrypt
import pymysql

HERE = Path(__file__).resolve().parent
SERVER = Path(os.environ.get("SERVER_DIR", Path.home() / "ffxi/baserepo"))
DB = "xidb"
HUME_M, HUME_F, ELVAAN_M, ELVAAN_F, TARU_M, TARU_F, MITHRA, GALKA = range(1, 9)
WAR, MNK, WHM, BLM, RDM, THF = range(1, 7)
CITIES = {"San d'Oria": (0, 230), "Bastok": (1, 234), "Windurst": (2, 241)}  # nation, zone they start in
# city, name, race, face, size, job, who they are
PLAYERS = [
    ("San d'Oria", "[AI]Bert", ELVAAN_M, 4, 1, WAR, "an Elvaan warrior from San d'Oria: friendly, a little dry, keen on adventure"),
    ("San d'Oria", "[AI]Lana", ELVAAN_F, 2, 1, WHM, "an Elvaan white mage from San d'Oria: calm, kind, always checking that people are all right"),
    ("San d'Oria", "[AI]Ron", GALKA, 3, 2, MNK, "a Galka monk who moved to San d'Oria from Bastok: gruff, few words, loyal, fond of mining and hard work"),
    ("San d'Oria", "[AI]Den", HUME_M, 6, 1, RDM, "a Hume red mage living in San d'Oria: curious, chatty, likes trying a bit of everything"),
    ("San d'Oria", "[AI]Mee", MITHRA, 5, 0, THF, "a Mithra thief far from home in San d'Oria: playful, teasing, loves fishing and shiny things"),
    ("San d'Oria", "[AI]Koko", TARU_F, 1, 0, BLM, "a Tarutaru black mage visiting San d'Oria: tiny, very confident, thinks every problem needs a bigger spell"),
    ("Bastok", "[AI]Dric", HUME_M, 3, 1, WAR, "a Hume warrior from Bastok: practical, brave, plans everything twice"),
    ("Bastok", "[AI]Rene", HUME_F, 5, 1, WHM, "a Hume white mage from Bastok: warm, motherly, scolds people who don't rest"),
    ("Bastok", "[AI]Gor", GALKA, 5, 2, MNK, "an old Galka monk from Bastok: slow to speak, wise, tells short mining stories"),
    ("Bastok", "[AI]Zen", HUME_M, 1, 0, RDM, "a Hume red mage from Bastok: cool, sarcastic, secretly cares a lot"),
    ("Bastok", "[AI]Vy", HUME_F, 2, 0, THF, "a Hume thief from Bastok: quick, cheeky, always counting gil"),
    ("Bastok", "[AI]Da", HUME_F, 7, 1, BLM, "a Hume black mage from Bastok: studious, precise, excited about explosions"),
    ("Windurst", "[AI]Nara", MITHRA, 2, 1, WAR, "a Mithra warrior from Windurst: bold, loud, loves a good fight and good fish"),
    ("Windurst", "[AI]Mimi", TARU_F, 4, 0, WHM, "a Tarutaru white mage from Windurst: sweet, a bit nervous, very polite"),
    ("Windurst", "[AI]Tomo", TARU_M, 2, 1, MNK, "a Tarutaru monk from Windurst: tiny but tough, hates being called cute"),
    ("Windurst", "[AI]Popo", TARU_M, 6, 0, RDM, "a Tarutaru red mage from Windurst: dreamy, absent-minded, clever when it counts"),
    ("Windurst", "[AI]Sha", MITHRA, 7, 1, THF, "a Mithra thief from Windurst: calm, quiet, sees everything, dry humour"),
    ("Windurst", "[AI]Kuku", TARU_M, 3, 0, BLM, "a Tarutaru black mage from Windurst: top of his class and never lets you forget it"),
]
# Those who roam: (city, name, race, face, size, job, who they are, the pair they are in or None). Pairs stand next to each other, the leader first.
ROAMERS = [
    ("San d'Oria", "[AI]Garrick", HUME_M, 2, 1, WAR, "a Hume warrior in San d'Oria, married to Maribel, who plays with you: easygoing, bad jokes, lets her decide", "garrick"),
    ("San d'Oria", "[AI]Maribel", HUME_F, 3, 1, WHM, "a Hume white mage in San d'Oria, married to Garrick, who plays with you: organised, warm, teases him a lot", "garrick"),
    ("San d'Oria", "[AI]Aurelie", ELVAAN_F, 5, 1, RDM, "an Elvaan red mage from San d'Oria, best friend of Fenton: proud, elegant, secretly loves gossip", "aurelie"),
    ("San d'Oria", "[AI]Fenton", ELVAAN_M, 6, 2, THF, "an Elvaan thief from San d'Oria, best friend of Aurelie: sly, lazy, always looking for a bargain", "aurelie"),
    ("San d'Oria", "[AI]Roland", ELVAAN_M, 1, 2, WAR, "an Elvaan warrior from San d'Oria who travels alone: old-fashioned, honourable, likes quiet forests", None),
    ("San d'Oria", "[AI]Brom", GALKA, 1, 2, MNK, "a Galka monk who wanders Ronfaure alone: patient, hums while fighting, gives good advice", None),
    ("San d'Oria", "[AI]Tilly", MITHRA, 3, 0, THF, "a Mithra thief living in San d'Oria who plays solo: restless, curious, asks a lot of questions", None),
    ("Bastok", "[AI]Hilda", HUME_F, 4, 1, WAR, "a Hume warrior from Bastok, big sister of Otto, who plays with you: bossy, brave, protective", "hilda"),
    ("Bastok", "[AI]Otto", HUME_M, 5, 0, BLM, "a Hume black mage from Bastok, little brother of Hilda: clumsy, enthusiastic, forgets to rest", "hilda"),
    ("Bastok", "[AI]Stroud", GALKA, 2, 2, WAR, "a Galka warrior from Bastok who fights alone: blunt, tough, a soft spot for beginners", None),
    ("Bastok", "[AI]Jarek", HUME_M, 7, 1, THF, "a Hume thief from Bastok who plays solo: fast talker, optimistic, always has a plan to get rich", None),
    ("Bastok", "[AI]Vesna", HUME_F, 1, 0, RDM, "a Hume red mage from Bastok who likes to solo: witty, independent, knows a lot about monsters", None),
    ("Bastok", "[AI]Grom", GALKA, 7, 2, MNK, "a Galka monk from Bastok who trains alone: calm, very few words, counts every punch", None),
    ("Windurst", "[AI]Mika", MITHRA, 4, 1, THF, "a Mithra thief from Windurst, partner in crime of Nomomo: cheerful, impulsive, loves shiny things", "mika"),
    ("Windurst", "[AI]Nomomo", TARU_M, 5, 0, RDM, "a Tarutaru red mage from Windurst, partner in crime of Mika: careful, worries a lot, very loyal", "mika"),
    ("Windurst", "[AI]Boruru", TARU_M, 1, 1, WAR, "a Tarutaru warrior from Windurst, twin of Lulina: thinks he is huge, charges first", "boruru"),
    ("Windurst", "[AI]Lulina", TARU_F, 6, 0, WHM, "a Tarutaru white mage from Windurst, twin of Boruru: sensible, keeps him alive, sighs often", "boruru"),
    ("Windurst", "[AI]Zuri", MITHRA, 6, 1, MNK, "a Mithra monk from Windurst who hunts alone: proud, energetic, competitive about everything", None),
    ("Windurst", "[AI]Kipipi", TARU_F, 3, 0, BLM, "a Tarutaru black mage from Windurst who studies alone: absent-minded professor, loves lore", None),
    ("Windurst", "[AI]Rashka", MITHRA, 1, 1, WAR, "a Mithra warrior from Windurst who plays solo: laid-back, night owl, likes long walks", None),
    # The third lot, 62 more. The last word is the area they start in when it isn't their city's first one.
    ("San d'Oria", "[AI]Cedric", ELVAAN_M, 2, 1, WAR, "an Elvaan warrior from San d'Oria, husband of Elodie, who plays with you: cheerful, clumsy with money, very proud of her", "cedric"),
    ("San d'Oria", "[AI]Elodie", ELVAAN_F, 1, 1, WHM, "an Elvaan white mage from San d'Oria, wife of Cedric, who plays with you: gentle, practical, keeps the purse", "cedric"),
    ("San d'Oria", "[AI]Perrin", HUME_M, 4, 0, THF, "a Hume thief in San d'Oria, old school friend of Nolan, who plays with you: joker, always hungry, quick on his feet", "perrin"),
    ("San d'Oria", "[AI]Nolan", HUME_M, 3, 1, BLM, "a Hume black mage in San d'Oria, old school friend of Perrin, who plays with you: serious, patient, secretly funny", "perrin"),
    ("San d'Oria", "[AI]Thibault", ELVAAN_M, 3, 2, WAR, "an Elvaan warrior from San d'Oria who plays solo: a retired guard, strict, warm once he knows you", None),
    ("San d'Oria", "[AI]Odette", ELVAAN_F, 4, 1, RDM, "an Elvaan red mage from San d'Oria who plays solo: poetic, a little dramatic, loves the rain", None),
    ("San d'Oria", "[AI]Bruno", GALKA, 4, 2, MNK, "a Galka monk in San d'Oria who plays solo: huge, soft-spoken, afraid of bees", None),
    ("San d'Oria", "[AI]Selka", MITHRA, 0, 1, THF, "a Mithra thief in San d'Oria who plays solo: confident, competitive, collects odd hats", None),
    ("San d'Oria", "[AI]Hugo", HUME_M, 0, 2, WAR, "a Hume warrior in San d'Oria who plays solo after work: tired, kind, happy with small wins", None),
    ("San d'Oria", "[AI]Yvette", ELVAAN_F, 6, 0, WHM, "an Elvaan white mage from San d'Oria who plays solo: shy, helpful, apologises too much", None),
    ("San d'Oria", "[AI]Isolde", ELVAAN_F, 7, 1, WHM, "an Elvaan white mage from San d'Oria, sister of Magnus, who plays with you: sharp-witted, brave, hates orcs", "isolde", 2),
    ("San d'Oria", "[AI]Magnus", ELVAAN_M, 5, 2, MNK, "an Elvaan monk from San d'Oria, brother of Isolde, who plays with you: loud, loyal, never backs down", "isolde", 2),
    ("San d'Oria", "[AI]Kasper", HUME_M, 7, 1, WAR, "a Hume warrior in San d'Oria, room-mate of Junia, who plays with you: messy, relaxed, good at naps", "kasper", 2),
    ("San d'Oria", "[AI]Junia", HUME_F, 6, 0, RDM, "a Hume red mage in San d'Oria, room-mate of Kasper, who plays with you: tidy, quick, always has a list", "kasper", 2),
    ("San d'Oria", "[AI]Gaspard", ELVAAN_M, 7, 1, BLM, "an Elvaan black mage from San d'Oria who plays solo: bookish, sarcastic, dislikes walking", None, 2),
    ("San d'Oria", "[AI]Ragnar", GALKA, 6, 2, MNK, "a Galka monk in San d'Oria who plays solo: old sailor, tells tall tales about the sea", None, 2),
    ("San d'Oria", "[AI]Lisette", HUME_F, 0, 0, THF, "a Hume thief in San d'Oria who plays solo: bubbly, nosy, great memory for names", None, 2),
    ("San d'Oria", "[AI]Percival", ELVAAN_M, 0, 1, RDM, "an Elvaan red mage from San d'Oria who plays solo: polite, formal, wants to be a knight", None, 2),
    ("San d'Oria", "[AI]Dorian", HUME_M, 2, 0, BLM, "a Hume black mage in San d'Oria who plays solo: moody, clever, softens when thanked", None, 2),
    ("San d'Oria", "[AI]Marcel", ELVAAN_M, 4, 1, WAR, "an Elvaan warrior from San d'Oria who plays solo: a cook by trade, talks about food", None, 2),
    ("San d'Oria", "[AI]Ines", MITHRA, 7, 0, RDM, "a Mithra red mage in San d'Oria who plays solo: thoughtful, calm, asks good questions", None, 2),
    ("Bastok", "[AI]Conrad", HUME_M, 4, 2, WAR, "a Hume warrior from Bastok, married to Greta, who plays with you: steady, stubborn, a smith", "conrad"),
    ("Bastok", "[AI]Greta", HUME_F, 6, 1, WHM, "a Hume white mage from Bastok, married to Conrad, who plays with you: brisk, funny, no patience for nonsense", "conrad"),
    ("Bastok", "[AI]Felix", HUME_M, 6, 0, THF, "a Hume thief from Bastok, cousin of Klara, who plays with you: charming, lazy, lucky", "felix"),
    ("Bastok", "[AI]Klara", HUME_F, 3, 0, RDM, "a Hume red mage from Bastok, cousin of Felix, who plays with you: ambitious, organised, rolls her eyes at him", "felix"),
    ("Bastok", "[AI]Ulrich", HUME_M, 2, 2, WAR, "a Hume warrior from Bastok who plays solo: ex-miner, plain-spoken, generous with advice", None),
    ("Bastok", "[AI]Gorund", GALKA, 0, 2, WAR, "a Galka warrior from Bastok who plays solo: slow, thoughtful, never in a hurry", None),
    ("Bastok", "[AI]Matilda", HUME_F, 7, 1, RDM, "a Hume red mage from Bastok who plays solo: a teacher, encouraging, corrects spelling", None),
    ("Bastok", "[AI]Emil", HUME_M, 0, 0, BLM, "a Hume black mage from Bastok who plays solo: nervous, brilliant, counts his mana aloud", None),
    ("Bastok", "[AI]Sigrid", HUME_F, 2, 2, MNK, "a Hume monk from Bastok who plays solo: sporty, direct, up early every day", None),
    ("Bastok", "[AI]Rolf", HUME_M, 5, 1, THF, "a Hume thief from Bastok who plays solo: gloomy jokes, sharp eyes, trusts slowly", None),
    ("Bastok", "[AI]Frieda", HUME_F, 0, 1, WHM, "a Hume white mage from Bastok, best friend of Torben, who plays with you: chatty, caring, sings a lot", "frieda", 2),
    ("Bastok", "[AI]Torben", GALKA, 5, 2, MNK, "a Galka monk from Bastok, best friend of Frieda, who plays with you: quiet, protective, likes her songs", "frieda", 2),
    ("Bastok", "[AI]Axel", HUME_M, 1, 2, WAR, "a Hume warrior from Bastok, rival and friend of Ingrid, who plays with you: boastful, brave, bad at maths", "axel", 2),
    ("Bastok", "[AI]Ingrid", HUME_F, 5, 1, BLM, "a Hume black mage from Bastok, rival and friend of Axel, who plays with you: cool-headed, keeps the score", "axel", 2),
    ("Bastok", "[AI]Heike", HUME_F, 4, 0, WHM, "a Hume white mage from Bastok who plays solo: a nurse, calm in trouble, dry humour", None, 2),
    ("Bastok", "[AI]Volkan", GALKA, 3, 2, MNK, "a Galka monk from Bastok who plays solo: proud, honest, dreams of travelling the world", None, 2),
    ("Bastok", "[AI]Dieter", HUME_M, 3, 1, WAR, "a Hume warrior from Bastok who plays solo: careful, frugal, likes a good plan", None, 2),
    ("Bastok", "[AI]Linnea", HUME_F, 1, 1, RDM, "a Hume red mage from Bastok who plays solo: dreamy, kind to animals, except when hunting", None, 2),
    ("Bastok", "[AI]Oskar", HUME_M, 7, 0, BLM, "a Hume black mage from Bastok who plays solo: grumpy, funny, complains about the weather", None, 2),
    ("Bastok", "[AI]Tessa", HUME_F, 2, 1, THF, "a Hume thief from Bastok who plays solo: bold, curious, never says no to a dare", None, 2),
    ("Bastok", "[AI]Bjorn", GALKA, 1, 2, WAR, "a Galka warrior from Bastok who plays solo: jolly, loud laugh, bad sense of direction", None, 2),
    ("Windurst", "[AI]Taruro", TARU_M, 0, 1, WAR, "a Tarutaru warrior from Windurst, husband of Mipipi, who plays with you: fearless, short, never mention it", "taruro"),
    ("Windurst", "[AI]Mipipi", TARU_F, 2, 0, WHM, "a Tarutaru white mage from Windurst, wife of Taruro, who plays with you: giggly, wise, spoils him", "taruro"),
    ("Windurst", "[AI]Zelka", MITHRA, 3, 1, THF, "a Mithra thief from Windurst, best friend of Dodoba, who plays with you: sneaky, warm, loves fish stew", "zelka"),
    ("Windurst", "[AI]Dodoba", TARU_M, 4, 0, BLM, "a Tarutaru black mage from Windurst, best friend of Zelka, who plays with you: pompous, brave behind others", "zelka"),
    ("Windurst", "[AI]Nashira", MITHRA, 5, 1, WAR, "a Mithra warrior from Windurst who plays solo: proud hunter, few words, fair", None),
    ("Windurst", "[AI]Rukha", MITHRA, 2, 0, THF, "a Mithra thief from Windurst who plays solo: mischievous, fast talker, hates water", None),
    ("Windurst", "[AI]Chumomo", TARU_M, 7, 0, BLM, "a Tarutaru black mage from Windurst who plays solo: sleepy, gifted, late for everything", None),
    ("Windurst", "[AI]Hohomu", TARU_F, 5, 0, WHM, "a Tarutaru white mage from Windurst who plays solo: motherly, bakes, worries about the young ones", None),
    ("Windurst", "[AI]Kiyara", MITHRA, 6, 0, RDM, "a Mithra red mage from Windurst who plays solo: elegant, sharp, likes riddles", None),
    ("Windurst", "[AI]Baboro", TARU_M, 3, 1, WAR, "a Tarutaru warrior from Windurst who plays solo: grumpy veteran, big heart", None),
    ("Windurst", "[AI]Lolopa", TARU_F, 7, 0, WHM, "a Tarutaru white mage from Windurst, neighbour of Sahja, who plays with you: talkative, cheerful, easily distracted", "lolopa", 2),
    ("Windurst", "[AI]Sahja", MITHRA, 4, 1, MNK, "a Mithra monk from Windurst, neighbour of Lolopa, who plays with you: disciplined, patient, smiles rarely", "lolopa", 2),
    ("Windurst", "[AI]Yoyoma", TARU_M, 2, 1, WAR, "a Tarutaru warrior from Windurst, little brother of Fafara, who plays with you: eager, reckless, wants to be a hero", "yoyoma", 2),
    ("Windurst", "[AI]Fafara", TARU_F, 1, 0, RDM, "a Tarutaru red mage from Windurst, big sister of Yoyoma, who plays with you: responsible, witty, saves him often", "yoyoma", 2),
    ("Windurst", "[AI]Wiwina", TARU_F, 0, 0, BLM, "a Tarutaru black mage from Windurst who plays solo: curious, asks why all the time", None, 2),
    ("Windurst", "[AI]Jijiro", TARU_M, 1, 0, RDM, "a Tarutaru red mage from Windurst who plays solo: neat, cautious, writes everything down", None, 2),
    ("Windurst", "[AI]Samira", MITHRA, 1, 1, MNK, "a Mithra monk from Windurst who plays solo: calm, strong, loves sunsets", None, 2),
    ("Windurst", "[AI]Ravani", MITHRA, 7, 1, THF, "a Mithra thief from Windurst who plays solo: gambler, superstitious, good loser", None, 2),
    ("Windurst", "[AI]Gogomi", TARU_F, 4, 0, BLM, "a Tarutaru black mage from Windurst who plays solo: fierce, tiny, laughs like a villain", None, 2),
    ("Windurst", "[AI]Pashka", MITHRA, 0, 0, MNK, "a Mithra monk from Windurst who plays solo: young, energetic, always asking to spar", None, 2),
]


def quote(value):
    return str(value) if isinstance(value, int) else "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"


def create(city, name, race, face, size, job):
    """(login, password, the statements that make the account and the character)"""
    login, password = re.sub("[^a-z]", "", name.lower()), secrets.token_hex(8)
    hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt(12, prefix=b"2a")).decode()
    nation, zone = CITIES[city]
    return login, password, [
        "SELECT GREATEST(COALESCE(MAX(id), 0) + 1, 1000) INTO @account FROM accounts",
        "SELECT COALESCE(MAX(charid), 0) + 1 INTO @character FROM chars",
        f"INSERT INTO accounts (id, login, password, timecreate, timelastmodify, status, priv) VALUES (@account, {quote(login)}, {quote(hashed)}, NOW(), NULL, 1, 1)",
        # The char_insert trigger adds the other per-character rows.
        f"INSERT INTO chars (charid, accid, charname, pos_zone, nation) VALUES (@character, @account, {quote(name)}, {zone}, {nation})",
        f"INSERT INTO char_look (charid, face, race, size) VALUES (@character, {face}, {race}, {size})",
        f"INSERT INTO char_stats (charid, mjob) VALUES (@character, {job})",
        "INSERT INTO char_flags (charid) VALUES (@character) ON DUPLICATE KEY UPDATE charid = charid",
        # AIPlayer marks the character, so the website and server scripts can tell it apart from people.
        "INSERT INTO char_vars (charid, varname, value) VALUES (@character, 'HQuest[newCharacterCS]notSeen', 1), (@character, 'AIPlayer', 1)",
    ]


def block(kind, values):
    return f"\n[[{kind}]]\n" + "".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in values.items())


def main():
    config = HERE / "config.toml"
    example = (HERE / "config.example.toml").read_text().replace("@SERVER@", str(SERVER))
    text = config.read_text() if config.exists() else example
    old = tomllib.loads(text)
    statements = []
    if not config.exists():
        # A login that can only read names and zones, and what it takes to see who is looking for a party and with which job,
        # and the character variables, for who asked for a healer (healer.py)
        password = secrets.token_urlsafe(18)
        text = text.replace("[[groups]]", f'db_user = "aiplayer"\ndb_password = {json.dumps(password)}\n\n[[groups]]', 1)
        user = f"'aiplayer'@{quote(os.environ.get('SEEN_AS', '127.0.0.1'))}"
        statements.append(f"CREATE OR REPLACE USER {user} IDENTIFIED BY {quote(password)}")
        for columns, table in (("charid, charname, accid, pos_zone, pos_prevzone, settings", "chars"), ("charid", "accounts_sessions"), ("charid", "accounts_parties"), ("charid, mjob", "char_stats"), ("charid, varname, value, expiry", "char_vars")):
            statements.append(f"GRANT SELECT ({columns}) ON {DB}.{table} TO {user}")
    title = lambda g: g.get("name", g["city"])
    groups = {title(g) for g in old["groups"]}
    text += "".join(block("groups", g) for g in tomllib.loads(example)["groups"] if title(g) not in groups)
    more = json.loads((HERE / "more.json").read_text()) if (HERE / "more.json").exists() else []       # see roster.py
    have = {p["name"] for p in old.get("players", [])}
    new = [p for p in PLAYERS + ROAMERS + more if p[1] not in have]
    with ThreadPoolExecutor() as pool:      # hashing a password takes a while
        accounts = list(pool.map(lambda p: create(*p[:6]), new))
    for (city, name, _, _, _, job, persona, *roams), (login, password, made) in zip(new, accounts):
        statements += made
        values = dict(name=name, city=city, job=job, login=login, password=password, persona=persona)
        if roams:
            pair, *area = roams
            values |= dict(group=f"{city} {pair}") if str(pair).startswith("party ") else dict(group=" ".join([city, "roamers", *map(str, area)]), pair=pair or "")
        text += block("players", values)
    tomllib.loads(text)
    print(len(new), "new players")
    part = config.with_suffix(".new")
    part.unlink(missing_ok=True)
    with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(text)
    if len(sys.argv) > 2 and sys.argv[1] == "--sql":
        with os.fdopen(os.open(sys.argv[2], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write("START TRANSACTION;\n" + "".join(s + ";\n" for s in statements) + "COMMIT;\n")
        print(f"Run {sys.argv[2]} on the database, then rename {part.name} to {config.name}.")
        return
    db = pymysql.connect(host=os.environ.get("DB_HOST", "127.0.0.1"), user="root", password=os.environ["DB_ROOT_PASSWORD"], database=DB)
    c = db.cursor()
    for s in statements:
        c.execute(s)
    db.commit()
    part.rename(config)


if __name__ == "__main__":
    main()
