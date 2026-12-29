#!/usr/bin/env python3
"""Works out where the AI players can hunt, and writes camps.json: again after the server's monsters have changed.

A camp is a place with a few monsters of about the same level that can be walked to and back. For each way into the
zone it says how strong the strongest monster is that attacks on sight along the walk, or at the camp itself,
and which door to take: a zone can have a safe one and a deadly one next to it.
Most monsters have an area they walk around in: they can be anywhere in it, also at the door.
"""
import functools
import json
import math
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
AROUND, SEES, ROAMS, HIGHEST = 40, 16, 10, 40
world = World(read_config()["server_dir"], None)


def outside(at, poly):
    """How far a place is from an area on the map: 0 inside it. Infinite on another floor."""
    if not min(p[1] for p in poly) - 6 < at[1] < max(p[1] for p in poly) + 6:
        return float("inf")
    x, z, inside, best = at[0], at[2], False, float("inf")
    for (ax, _, az), (bx, _, bz) in zip(poly, poly[1:] + poly[:1]):
        if (az > z) != (bz > z) and x < (bx - ax) * (z - az) / (bz - az) + ax:
            inside = not inside
        length = (bx - ax) ** 2 + (bz - az) ** 2
        t = max(0, min(1, ((x - ax) * (bx - ax) + (z - az) * (bz - az)) / length)) if length else 0
        best = min(best, math.hypot(x - ax - t * (bx - ax), z - az - t * (bz - az)))
    return 0 if inside else best


def monsters(slug):
    """[(place, lowest level, highest level, attacks on sight?, worth hunting?, the areas it can be in)]"""
    folder, found = world.dir / f"data/zones/{slug}", []
    data = yaml.load((folder / "mobs.yaml").read_text(), Loader) or {}
    regions = (yaml.load((folder / "regions.yaml").read_text(), Loader) or {}).get("regions") or {} if (folder / "regions.yaml").exists() else {}
    levels = world.spawn_levels(slug)
    for id, spawn in (data.get("spawns") or {}).items():
        template = data["templates"].get(spawn.get("template"), {})
        if template.get("content") or not spawn.get("level") or "scripted" in ((template.get("spawn") or {}).get("type") or []) or "_fished" in str(spawn.get("template")):
            continue
        region = spawn.get("region")
        areas = [poly for name in (region if isinstance(region, list) else [region]) if (poly := (regions.get(name) or {}).get("poly"))]
        poly = areas and areas[0]
        at = tuple(sum(p[i] for p in poly) / len(poly) for i in range(3)) if poly else tuple(spawn.get("at", (1, 1, 1))[:3])
        if at == (1, 1, 1):
            continue
        shift = levels.get(int(id), spawn["level"][0]) - spawn["level"][0]        # this server's own changes
        behaviour = (template.get("attributes") or {}).get("behaviors") or {}
        special = "notorious" in (template.get("type") or [])
        found.append((at, spawn["level"][0] + shift, spawn["level"][-1] + shift, bool(behaviour.get("aggressive")), not special, areas))
    return found


def camps(slug):
    if not (world.dir / f"data/zones/{slug}/mobs.yaml").exists():
        return slug, []
    beasts, nav, found = monsters(slug), world.nav(slug), []
    entrances = defaultdict(list)
    for (start, tag), at in world.arrivals.items():
        if any(line[0] == tag and line[2] == slug for line in world.exits.get(start, ())):
            entrances[start].append((tag, tuple(at)))
    near = lambda a, b, reach: distance(a, b) < reach and abs(a[1] - b[1]) < 9
    comes = lambda beast, at, reach: any(outside(at, area) < reach for area in beast[5]) if beast[5] else near(beast[0], at, reach + ROAMS)
    dangers = sorted((b for b in beasts if b[3]), key=lambda b: -b[2])
    @functools.lru_cache(maxsize=None)
    def risk_at(x, y, z):
        return next((b[2] for b in dangers if comes(b, (x, y, z), SEES)), 0)
    for spot in dict.fromkeys(b[0] for b in beasts):
        here = [b for b in beasts if b[4] and near(b[0], spot, AROUND)]
        if len(here) < 4:
            continue
        low, high = min(b[1] for b in here), max(b[2] for b in here)
        if low > HIGHEST or any(near(c["pos"], spot, 45) and (c["low"], c["high"]) == (low, high) for c in found):
            continue
        at = nav.random(spot, 6) or spot
        local = next((b[2] for b in dangers if comes(b, at, AROUND)), 0)
        ways, doors_to_take = {}, {}
        for start, doors in entrances.items():
            for tag, door in doors:
                path = nav.walk(door, at)
                if not path or distance(path[-1], at) > 4 or not nav.walk(at, door):
                    continue
                steps = [(a[0] + (b[0] - a[0]) * t / n, a[1] + (b[1] - a[1]) * t / n, a[2] + (b[2] - a[2]) * t / n)
                         for a, b in zip(path, path[1:]) for n in [max(1, int(distance(a, b) // 8))] for t in range(n + 1)]
                risk = max([local] + [risk_at(*(round(v / 4) * 4 for v in s)) for s in steps])
                if risk < ways.get(start, 999):
                    ways[start], doors_to_take[start] = risk, tag
        if ways:
            found.append(dict(pos=[round(v, 1) for v in at], low=low, high=high, count=len(here), ways=ways, doors=doors_to_take))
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
