"""What the server's own files say about zones: names, exits and which monster is which."""
import functools
import logging
import math
import re
from collections import deque
from pathlib import Path

import yaml

from .nav import Nav, distance

log = logging.getLogger("world")
Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


# From the server's drop rate list
CHANCE = {"always": 1, "very_common": 0.24, "common": 0.15, "uncommon": 0.10, "rare": 0.05, "very_rare": 0.01, "super_rare": 0.005}
BEASTMEN = {"orc", "goblin", "quadav", "yagudo", "gigas", "sahagin", "antica", "tonberry"}  # these carry gil


class World:
    def __init__(self, server_dir, zones):
        """`zones` are the only zones the characters may walk into: None for every zone there is a navmesh for."""
        self.dir = Path(server_dir)
        self.navs = {p.stem.lower().replace("'", ""): p for p in (self.dir / "navmeshes").glob("*.nav")}
        self.exits, self.arrivals, self.ids, self.slugs = {}, {}, {}, {}
        if zones is None:
            zones = [p.parent.name for p in (self.dir / "data/zones").glob("*/zone.yaml") if p.parent.name in self.navs and p.parent.name != "unknown"]
        for slug in zones:
            data = yaml.load((self.dir / f"data/zones/{slug}/zone.yaml").read_text(), Loader)
            zone_id = self._zone_id(slug)
            self.ids[slug], self.slugs[zone_id] = zone_id, slug
            self.arrivals |= {(slug, tag): tuple(line["at"][:3]) for tag, line in (data.get("zonelines") or {}).items() if line.get("at")}
            self.exits[slug] = [(tag, tuple(line["from"]), line["to"]) for tag, line in (data.get("zonelines") or {}).items()
                                if line["to"] in zones and line["to"] != slug]

    def within_reach(self, slug):
        """Every zone that can be walked to from this one, itself included."""
        found, queue, seen = {slug}, deque((line, slug) for line in self.exits[slug]), set()
        while queue:
            line, start = queue.popleft()
            if (start, line[0]) in seen or (start, line[0]) not in self.arrivals:
                continue
            seen.add((start, line[0]))
            found.add(line[2])
            queue.extend((onward, line[2]) for onward in self._ways_out(line[2], tuple(self.arrivals[start, line[0]])))
        return found

    def _zone_id(self, slug):
        for name in ("npcs", "mobs"):
            path = self.dir / f"data/zones/{slug}/{name}.yaml"
            found = path.exists() and re.search(r"^  (\d{8}):", path.read_text(), re.M)
            if found:
                return int(found[1]) >> 12 & 0xFFF
        raise ValueError(f"no zone number for {slug}")

    def name(self, zone_id):
        slug = self.slugs.get(zone_id)
        return self.title(slug) if slug else f"zone {zone_id}"

    @staticmethod
    def title(slug):
        return slug.replace("_", " ").title().replace("San Doria", "San d'Oria")

    @functools.lru_cache(maxsize=None)
    def reach(self, slug):
        return frozenset(self.within_reach(slug))

    @functools.lru_cache(maxsize=None)
    def levels(self, slug):
        """The level range of most monsters in a zone, with this server's own changes."""
        spawns = {}
        for path in [self.dir / f"data/zones/{slug}/mobs.yaml", *(self.dir / "modules/custom/data").glob(f"**/{slug}/*.yaml")]:
            if not path.exists():
                continue
            for key, spawn in ((yaml.load(path.read_text(), Loader) or {}).get("spawns") or {}).items():
                if spawn and spawn.get("level"):
                    spawns[key] = spawn["level"][0]
        found = sorted(v for v in spawns.values() if v)
        return (found[len(found) // 10], found[len(found) * 7 // 10]) if found else (0, 0)

    @functools.lru_cache(maxsize=48)
    def monsters(self, slug):
        """{entity id: name}, leaving out notorious monsters."""
        path = self.dir / f"data/zones/{slug}/mobs.yaml"
        if not path.exists():
            return {}
        data = yaml.load(path.read_text(), Loader)
        found = {}
        for entity, spawn in (data.get("spawns") or {}).items():
            template = data["templates"].get(spawn.get("template"), {})
            if "notorious" in (template.get("type") or []) or "scripted" in ((template.get("spawn") or {}).get("type") or []):
                continue
            name = spawn.get("display_name") or template.get("display_name") or spawn.get("template") or "monster"
            found[int(entity)] = name.replace("_", " ")
        return found

    @functools.lru_cache(maxsize=48)
    def _drops(self, slug):
        path = self.dir / f"data/zones/{slug}/mobs.yaml"
        data = yaml.load(path.read_text(), Loader) if path.exists() else {}
        kinds = {}
        for name, template in (data.get("templates") or {}).items():
            drops = (template.get("loot") or {}).get("drops") or []
            kinds[name] = ([(d.get("item"), CHANCE.get(d.get("chance"), 0)) for d in drops], template.get("species") in BEASTMEN)
        return {int(k): kinds.get(s.get("template"), ([], False)) for k, s in (data.get("spawns") or {}).items()}

    @functools.lru_cache(maxsize=48)
    def _loot(self, slug, key):
        return {k: sum(self.prices.get(i, 0) * c for i, c in drops) + (8 if gil else 0) for k, (drops, gil) in self._drops(slug).items()}

    def loot(self, slug, prices):
        """{entity id: the gil an average kill brings}"""
        self.prices = prices
        return self._loot(slug, id(prices))

    def nav(self, slug):
        return Nav(self.navs[slug])

    @functools.lru_cache(maxsize=8192)
    def _ways_out(self, slug, spot):
        """The exits that can be walked to from a spot. Some zones have parts that don't connect."""
        nav = self.nav(slug)
        try:
            return [line for line in self.exits[slug] if (path := nav.path(spot, line[1])) and distance(path[-1], line[1]) < 6]
        finally:
            nav.close()

    def connected(self, nav, slug, spot):
        """The start of a path from this spot to any exit of the zone, or None if it is cut off, such as on a ledge."""
        for line in self.exits[slug]:
            path = nav.path(spot, line[1])
            if path and distance(path[-1], line[1]) < 6:
                return path[0]
        return None

    def way_off(self, nav, slug, spot):
        """The nearest place that is connected to the rest of the zone."""
        for away in (2, 4, 6, 9, 12, 16, 20):
            for i in range(12):
                near = (spot[0] + away * math.cos(i * math.pi / 6), spot[1], spot[2] + away * math.sin(i * math.pi / 6))
                found = self.connected(nav, slug, near)
                if found:
                    return found
        return None

    def next_exit(self, here, there, spot):
        """The first zone line on the shortest way from a spot in one zone to another zone."""
        way = self.way(here, there, spot)
        return way[0] if way else None

    def way(self, here, there, spot):
        """The zone lines to walk through, on the way with the fewest zones. None if there is no way."""
        spot = tuple(round(v) for v in spot)
        queue, seen = deque([(here, spot, ())]), set()
        while queue:
            slug, at, lines = queue.popleft()
            if slug == there:
                return lines
            for line in self._ways_out(slug, at):
                if line[0] not in seen:
                    seen.add(line[0])
                    queue.append((line[2], self.arrivals[slug, line[0]], (*lines, line)))
        return None
