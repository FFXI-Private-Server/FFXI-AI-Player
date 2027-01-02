"""Writes aiplayer/kit.json: which job gets which spell and ability at what level, from the server's own data files.

Run it with a Python that has PyYAML after the server's spells or abilities changed: python3 kit_data.py [server folder]
"""
import json
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
JOBS = {j: n for n, j in enumerate("war mnk whm blm rdm thf pld drk bst brd rng sam nin drg smn blu cor pup".split(), 1)}
OPEN = (None, "rotz", "cop", "toau")        # the expansions this server has
CAP = 75


def title(slug):
    return " ".join(w.upper() if w in ("ii", "iii", "iv", "v") else w.capitalize() for w in slug.split("_"))


def main(server):
    spells = {}
    for slug, s in yaml.safe_load((server / "data/spells.yaml").read_text())["spells"].items():
        if s.get("content") not in OPEN or s.get("group") == "trust" or not isinstance(s.get("jobs"), dict):
            continue
        jobs = {str(JOBS[j]): level for j, level in s["jobs"].items() if j in JOBS and isinstance(level, int) and level <= CAP}
        if jobs:
            spells[str(s["id"])] = [title(slug), jobs]
    abilities = {}
    for job, found in yaml.safe_load((server / "data/abilities.yaml").read_text())["abilities"].items():
        for slug, a in found.items():
            # Without a level it is the one that can be used once an hour. Merit abilities have to be bought
            if job in JOBS and JOBS[job] not in (9, 15, 17, 18) and a.get("content") in OPEN and a.get("level", 1) <= CAP and "merit" not in a.get("add_type", ()):
                abilities[title(slug)] = [JOBS[job], a.get("level", 0)]
    (HERE / "aiplayer/kit.json").write_text(json.dumps({"spells": spells, "abilities": abilities}, separators=(",", ":"), sort_keys=True) + "\n")
    print(len(spells), "spells,", len(abilities), "abilities")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else Path.home() / "ffxi/live"))
