#!/usr/bin/env python3
"""Works out where the AI players can hunt, and writes camps.json: again after the server's monsters have changed.

A camp is a place with a few monsters of about the same level that can be walked to and back. For each way into the
zone it says how strong the strongest monster is that attacks on sight along the walk, or at the camp itself.
"""
import json
import multiprocessing
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import yaml

from aiplayer.nav import distance
from aiplayer.run import read_config
from aiplayer.world import World

HERE = Path(__file__).resolve().parent
Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
AROUND, SEES, HIGHEST = 40, 16, 40
world = World(read_config()["server_dir"], None)


def monsters(slug):
    """[(place, lowest level, highest level, attacks on sight?, worth hunting?)]"""
    folder, found = world.dir / f"data/zones/{slug}", []
    data = yaml.load((folder / "mobs.yaml").read_text(), Loader) or {}
    regions = (yaml.load((folder / "regions.yaml").read_text(), Loader) or {}).get("regions") or {} if (folder / "regions.yaml").exists() else {}
    levels = world.spawn_levels(slug)
    for id, spawn in (data.get("spawns") or {}).items():
        template = data["templates"].get(spawn.get("template"), {})
        if template.get("content") or not spawn.get("level") or "scripted" in ((template.get("spawn") or {}).get("type") or []) or "_fished" in str(spawn.get("template")):
            continue
        region = spawn.get("region")
        poly = (regions.get(region[0] if isinstance(region, list) else region) or {}).get("poly")
        at = tuple(sum(p[i] for p in poly) / len(poly) for i in range(3)) if poly else tuple(spawn.get("at", (1, 1, 1))[:3])
        if at == (1, 1, 1):
            continue
        shift = levels.get(int(id), spawn["level"][0]) - spawn["level"][0]        # this server's own changes
        behaviour = (template.get("attributes") or {}).get("behaviors") or {}
        special = "notorious" in (template.get("type") or [])
        found.append((at, spawn["level"][0] + shift, spawn["level"][-1] + shift, bool(behaviour.get("aggressive")), not special))
    return found


def camps(slug):
    if not (world.dir / f"data/zones/{slug}/mobs.yaml").exists():
        return slug, []
    beasts, nav, found = monsters(slug), world.nav(slug), []
    entrances = defaultdict(list)
    for (start, tag), at in world.arrivals.items():
        if any(line[0] == tag and line[2] == slug for line in world.exits.get(start, ())):
            entrances[start].append(tuple(at))
    near = lambda a, b, reach: distance(a, b) < reach and abs(a[1] - b[1]) < 9
    for spot in dict.fromkeys(b[0] for b in beasts):
        here = [b for b in beasts if b[4] and near(b[0], spot, AROUND)]
        if len(here) < 4:
            continue
        low, high = min(b[1] for b in here), max(b[2] for b in here)
        if low > HIGHEST or any(near(c["pos"], spot, 45) and (c["low"], c["high"]) == (low, high) for c in found):
            continue
        at = nav.random(spot, 6) or spot
        dangers = [b for b in beasts if b[3]]
        local = max((b[2] for b in dangers if near(b[0], at, AROUND)), default=0)
        ways = {}
        for start, doors in entrances.items():
            for door in doors:
                path = nav.walk(door, at)
                if not path or distance(path[-1], at) > 4 or not nav.walk(at, door):
                    continue
                steps = [(a[0] + (b[0] - a[0]) * t / n, a[1] + (b[1] - a[1]) * t / n, a[2] + (b[2] - a[2]) * t / n)
                         for a, b in zip(path, path[1:]) for n in [max(1, int(distance(a, b) // 8))] for t in range(n + 1)]
                risk = max([local] + [b[2] for b in dangers if any(near(b[0], s, SEES) for s in steps)])
                ways[start] = min(ways.get(start, 999), risk)
        if ways:
            found.append(dict(pos=[round(v, 1) for v in at], low=low, high=high, count=len(here), ways=ways))
    nav.close()
    return slug, found


if __name__ == "__main__":
    reach = sorted(world.reach("southern_san_doria"))
    with ProcessPoolExecutor(12, mp_context=multiprocessing.get_context("fork")) as pool:
        found = {slug: some for slug, some in pool.map(camps, reach) if some}
    # How strong most of what walks around is, and which zones are joined: for choosing a road
    zones = {slug: {"typical": world.levels(slug)[1], "next": sorted({line[2] for line in world.exits[slug]}), "camps": found.get(slug, [])} for slug in reach}
    (HERE / "camps.json").write_text(json.dumps(zones, separators=(",", ":")))
    print(f"{sum(map(len, found.values()))} camps in {len(found)} zones")
