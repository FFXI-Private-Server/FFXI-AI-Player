#!/usr/bin/env python3
"""Invents more AI players who play alone, and writes them to more.json for setup.py: roster.py HOW_MANY_IN_ALL

Players who are already in more.json stay as they are. Names avoid English words, so that nobody is called by accident.
"""
import json
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILE = HERE / "more.json"
RACES = {"Hume": (1, 2), "Elvaan": (3, 4), "Tarutaru": (5, 6), "Mithra": (7, 7), "Galka": (8, 8)}
CITY = {"San d'Oria": ["Elvaan"] * 6 + ["Hume"] * 3 + ["Mithra", "Galka", "Tarutaru"], "Bastok": ["Hume"] * 6 + ["Galka"] * 4 + ["Mithra", "Tarutaru"],
        "Windurst": ["Tarutaru"] * 6 + ["Mithra"] * 5 + ["Hume"]}
JOBS = {1: "warrior", 2: "monk", 3: "white mage", 4: "black mage", 5: "red mage", 6: "thief"}
LIKES = {"Hume": [3, 2, 3, 2, 3, 2], "Elvaan": [4, 2, 3, 1, 3, 1], "Tarutaru": [1, 1, 3, 5, 3, 1], "Mithra": [3, 2, 1, 1, 2, 5], "Galka": [5, 5, 1, 1, 1, 1]}
SOUNDS = {
    ("Hume", 0): (["Al", "Ber", "Cor", "Dar", "Ed", "Fer", "Gar", "Hen", "Jor", "Kon", "Lor", "Mar", "Nor", "Os", "Per", "Rod", "Ste", "Tor", "Vin", "Wil"], ["ric", "nard", "win", "ston", "den", "vik", "mund", "bert", "rin", "gan", "las", "nic", "ton", "dric"]),
    ("Hume", 1): (["Al", "Bri", "Cla", "Dor", "Eli", "Fre", "Gi", "Hel", "Jo", "Kat", "Lin", "Mar", "Nel", "Or", "Ros", "Syl", "Ther", "Val", "Wen"], ["ina", "etta", "lene", "wyn", "issa", "ika", "anna", "ella", "ora", "trud", "isa", "enne"]),
    ("Elvaan", 0): (["Aur", "Bel", "Cour", "Dam", "Eg", "Fal", "Gui", "Hal", "Jean", "Laur", "Mau", "Per", "Rai", "Rau", "Sar", "Tan", "Val", "Vil"], ["laume", "mont", "tier", "ville", "gnac", "lien", "dieu", "cent", "rel", "oux", "bault", "ferand", "vois"]),
    ("Elvaan", 1): (["Ad", "Be", "Ca", "Cor", "Dele", "Em", "Fa", "Gene", "Ger", "Hel", "Jo", "Luc", "Mar", "Mi", "Phi", "Syl", "Val", "Vi"], ["trice", "elle", "lise", "vienne", "ique", "ette", "oise", "raine", "aude", "vieve", "iane", "sande"]),
    ("Mithra", 1): (["Ash", "Cha", "Dza", "Fha", "Jha", "Kha", "Lha", "Mah", "Nha", "Pha", "Rha", "Sah", "Sha", "Tah", "Vha", "Yah", "Zha"], ["ka", "rri", "mih", "zuri", "kesh", "lya", "nari", "tiva", "ravi", "shee", "dja", "venna", "lirra"]),
    ("Galka", 0): (["Brog", "Drog", "Dur", "Ghor", "Grav", "Gron", "Hrud", "Krag", "Mog", "Ruk", "Thar", "Tor", "Ug", "Vor", "Zog"], ["dan", "gar", "mok", "rim", "tusk", "var", "nak", "dorn", "zek", "hald", "run", "bak"]),
}
SINGLE = ["ba", "bo", "bu", "chi", "cho", "da", "do", "fu", "go", "gu", "ha", "ho", "ja", "ji", "ka", "ke", "ki", "ko", "ku", "ma", "me", "mi", "mo", "na", "no", "pa", "pe", "pi", "po", "ra", "ri", "ro", "ru", "sha", "shi", "ta", "te", "to", "tsu", "wa", "ya", "yo", "yu", "zo"]
MOODS = ["cheerful", "grumpy", "shy", "chatty", "calm", "sarcastic", "dreamy", "competitive", "careful", "reckless", "polite", "curious", "laid-back", "serious", "playful", "gloomy", "warm", "blunt", "nervous", "proud",
         "patient", "impulsive", "old-fashioned", "witty", "stubborn", "gentle", "loud", "modest", "clever", "forgetful"]
HABITS = ["always looking for a bargain", "loves fishing", "collects crystals", "knows every shortcut", "gets lost a lot", "counts every gil", "hums while fighting", "hates bees", "loves the dunes at night", "is saving for better armour",
          "tells long stories", "asks a lot of questions", "gives advice nobody asked for", "loves crafting talk", "plays after work", "plays late at night", "is new to the game and excited", "played a thief in another game", "dreams of owning a chocobo",
          "wants to see every zone", "is afraid of goblins", "never skips a cutscene", "names every monster it fights", "is always hungry", "laughs at its own jokes", "worries about aggro", "likes quiet places", "loves big parties", "keeps a list of goals",
          "thinks worms are underrated", "talks about the weather", "has bad luck with drops", "has good luck with drops", "admires dragoons", "wants to be a paladin", "wants to be a summoner", "never forgets a name", "is good with maps", "types slowly", "says sorry a lot"]


def words():
    try:
        return {w.strip().lower() for w in open("/usr/share/dict/words")}
    except OSError:
        return set()


def a(word):
    return ("an " if word[0].lower() in "aeiou" else "a ") + word


def invent(rng, taken, english):
    city = rng.choice(list(CITY))
    race = rng.choice(CITY[city])
    woman = 1 if race == "Mithra" else 0 if race == "Galka" else rng.randrange(2)
    while True:
        if race == "Tarutaru":
            first, second = rng.choice(SINGLE), rng.choice(SINGLE)
            name = (first + second + second if rng.random() < 0.6 else first + first + second).capitalize()
        else:
            start, end = SOUNDS[race, woman]
            name = rng.choice(start) + rng.choice(end)
        low = name.lower()
        if 4 <= len(name) <= 10 and low not in english and not any(low.startswith(t) or t.startswith(low) for t in taken) and not re.search(r"(.)\1\1|fuk|shit|kak|poo|pipi|dik|cum|fag|nig|rape|tit", low):
            break
    taken.add(low)
    job = rng.choices(list(JOBS), LIKES[race])[0]
    mood, other = rng.sample(MOODS, 2)
    persona = f"{a(race)} {JOBS[job]} from {city} who plays alone: {mood}, {other}, {rng.choice(HABITS)}"
    return [city, "[AI]" + name, RACES[race][woman], rng.randrange(8), rng.randrange(3), job, persona, None]


def main(total):
    from setup import PLAYERS, ROAMERS
    have = json.loads(FILE.read_text()) if FILE.exists() else []
    taken = {p[1][4:].lower() for p in PLAYERS + ROAMERS + have} | {"kbtaru", "auction"}
    rng, english = random.Random(2007 + len(have)), words()
    while len(PLAYERS) + len(ROAMERS) + len(have) < total:
        have.append(invent(rng, taken, english))
    FILE.write_text("[\n" + ",\n".join(json.dumps(p, ensure_ascii=False) for p in have) + "\n]\n")
    print(len(have), "in more.json")


if __name__ == "__main__":
    main(int(sys.argv[1]))
