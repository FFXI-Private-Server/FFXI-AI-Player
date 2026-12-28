#!/usr/bin/env python3
"""One-time setup: the AI players' game accounts, characters and config.toml.

Needs the MariaDB root password in the DB_ROOT_PASSWORD environment variable. The accounts are
ordinary ones with no GM powers. Creates the same rows the login server writes for a new player.
Running it again only adds players from the list below that are missing from config.toml.
"""
import json
import os
import re
import secrets
import sys
import time
import tomllib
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
]


def create(c, city, name, race, face, size, job):
    login, password = re.sub("[^a-z]", "", name.lower()), secrets.token_hex(8)
    c.execute("SELECT 1 FROM accounts WHERE login = %s UNION SELECT 1 FROM chars WHERE charname = %s", (login, name))
    if c.fetchone():
        sys.exit(f"An account {login!r} or character {name!r} already exists.")
    hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt(12, prefix=b"2a")).decode()
    c.execute("SELECT GREATEST(COALESCE(MAX(id), 0) + 1, 1000) FROM accounts")
    accid = c.fetchone()[0]
    c.execute("SELECT COALESCE(MAX(charid), 0) + 1 FROM chars")
    charid = c.fetchone()[0]
    c.execute("INSERT INTO accounts (id, login, password, timecreate, timelastmodify, status, priv) VALUES (%s, %s, %s, %s, NULL, 1, 1)",
              (accid, login, hashed, time.strftime("%Y-%m-%d %H:%M:%S")))
    # The char_insert trigger adds the other per-character rows.
    c.execute("INSERT INTO chars (charid, accid, charname, pos_zone, nation) VALUES (%s, %s, %s, %s, %s)", (charid, accid, name, *reversed(CITIES[city])))
    c.execute("INSERT INTO char_look (charid, face, race, size) VALUES (%s, %s, %s, %s)", (charid, face, race, size))
    c.execute("INSERT INTO char_stats (charid, mjob) VALUES (%s, %s)", (charid, job))
    c.execute("INSERT INTO char_flags (charid) VALUES (%s) ON DUPLICATE KEY UPDATE charid = charid", (charid,))
    # AIPlayer marks the character, so the website and server scripts can tell it apart from people.
    c.executemany("INSERT INTO char_vars (charid, varname, value) VALUES (%s, %s, 1)",
                  [(charid, "HQuest[newCharacterCS]notSeen"), (charid, "AIPlayer")])
    print(f"Created account {accid} ({login}) and character {charid} ({name})")
    return login, password


def main():
    config = HERE / "config.toml"
    # Written anew from the example each time, keeping the players that are already in it
    text = (HERE / "config.example.toml").read_text().replace("@SERVER@", str(SERVER))
    old_config = tomllib.loads(config.read_text()) if config.exists() else {}
    have = {p["name"]: p for p in old_config.get("players", [])}
    db = pymysql.connect(host="127.0.0.1", user="root", password=os.environ["DB_ROOT_PASSWORD"], database=DB)
    c = db.cursor()
    for city, name, race, face, size, job, persona, *roams in PLAYERS + ROAMERS:
        old = have.get(name)
        login, password = (old["login"], old["password"]) if old else create(c, city, name, race, face, size, job)
        text += "\n[[players]]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in dict(
            name=name, city=city, job=job, login=login, password=password, persona=persona, **(dict(group=f"{city} roamers", pair=roams[0] or "") if roams else {})).items())
    for key in ("owner", "owner_account"):
        if key in old_config:
            text = re.sub(rf"^{key} = \S+", lambda _: f"{key} = {json.dumps(old_config[key])}", text, flags=re.M)
    # A login that can only look up which zone a character is in
    password = old_config.get("db_password") or secrets.token_urlsafe(18)
    c.execute("CREATE OR REPLACE USER 'aiplayer'@'127.0.0.1' IDENTIFIED BY %s", (password,))
    # Names and zones, and what it takes to see who is looking for a party and with which job
    for columns, table in (("charid, charname, accid, pos_zone, pos_prevzone, settings", "chars"), ("charid", "accounts_sessions"), ("charid", "accounts_parties"), ("charid, mjob", "char_stats")):
        c.execute(f"GRANT SELECT ({columns}) ON {DB}.{table} TO 'aiplayer'@'127.0.0.1'")
    text = text.replace("[[groups]]", f'db_user = "aiplayer"              # can only read names, zones, jobs, account numbers and the looking-for-party flag\ndb_password = {json.dumps(password)}\n\n[[groups]]', 1)
    part = config.with_suffix(".new")
    part.unlink(missing_ok=True)
    with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(text)
    db.commit()
    part.rename(config)


if __name__ == "__main__":
    main()
