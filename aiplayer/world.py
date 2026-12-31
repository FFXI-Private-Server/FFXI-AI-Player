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
        self.moogles = {}               # zone -> [(zone line of the Mog House or None for a Nomad Moogle, where)]
        if zones is None:
            zones = [p.parent.name for p in (self.dir / "data/zones").glob("*/zone.yaml") if p.parent.name in self.navs and p.parent.name != "unknown"]
        for slug in zones:
            data = yaml.load((self.dir / f"data/zones/{slug}/zone.yaml").read_text(), Loader)
            zone_id = self._zone_id(slug)
            self.ids[slug], self.slugs[zone_id] = zone_id, slug
            self.arrivals |= {(slug, tag): tuple(line["at"][:3]) for tag, line in (data.get("zonelines") or {}).items() if line.get("at")}
            self.exits[slug] = [(tag, tuple(line["from"]), line["to"]) for tag, line in (data.get("zonelines") or {}).items()
                                if line["to"] in zones and line["to"] != slug]
            doors = [(tag, tuple(line["from"][:3])) for tag, line in (data.get("zonelines") or {}).items() if tag.startswith("zmr") and line["to"] == slug]
            if not doors and "mogmenu" in str(data):
                people = (self.dir / f"data/zones/{slug}/npcs.yaml").read_text()
                doors = [(None, tuple(float(v) for v in m[1].split(",")[:3])) for m in
                         re.finditer(r"^    script:\s+Nomad_Moogle\n(?:    display_name:.*\n)?    at:\s+\[([^\]]+)\]", people, re.M)]
            if doors:
                self.moogles[slug] = doors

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
        found = sorted(v for v in self.spawn_levels(slug).values() if v)
        return (found[len(found) // 10], found[len(found) * 7 // 10]) if found else (0, 0)

    @functools.lru_cache(maxsize=None)
    def spawn_levels(self, slug):
        """{entity id: its lowest level}"""
        spawns = {}
        for path in [self.dir / f"data/zones/{slug}/mobs.yaml", *(self.dir / "modules/custom/data").glob(f"**/{slug}/*.yaml")]:
            if not path.exists():
                continue
            for key, spawn in ((yaml.load(path.read_text(), Loader) or {}).get("spawns") or {}).items():
                if spawn and spawn.get("level"):
                    spawns[key] = spawn["level"][0]
        return {int(k): v for k, v in spawns.items()}

    @functools.cached_property
    def _senses(self):
        """{species: how it notices people}, each like the family it belongs to unless it says otherwise."""
        found = {}

        def look(node, senses):
            for key, value in node.items():
                if key != "attributes" and isinstance(value, dict):
                    own = (value.get("attributes") or {}).get("detects") or senses
                    if "id" in value:
                        found[key] = tuple(own)
                    look(value, own)
        look(yaml.load((self.dir / "data/ecosystems.yaml").read_text(), Loader)["ecosystems"], ())
        return found

    @functools.lru_cache(maxsize=None)
    def hunters(self, slug):
        """{entity id: how it notices people} of the monsters that attack first."""
        path = self.dir / f"data/zones/{slug}/mobs.yaml"
        if not path.exists():
            return {}
        data, found = yaml.load(path.read_text(), Loader), {}
        for entity, spawn in (data.get("spawns") or {}).items():
            template = data["templates"].get(spawn.get("template"), {})
            own, usual = spawn.get("attributes") or {}, template.get("attributes") or {}
            if {**(usual.get("behaviors") or {}), **(own.get("behaviors") or {})}.get("aggressive"):
                found[int(entity)] = tuple(own.get("detects") or usual.get("detects") or self._senses.get(template.get("species"), ()))
        return found

    @functools.lru_cache(maxsize=None)
    def notorious(self, slug):
        """{entity id: details} of the notorious monsters that come up by themselves in one area."""
        folder = self.dir / f"data/zones/{slug}"
        if not (folder / "mobs.yaml").exists() or not (folder / "regions.yaml").exists():
            return {}
        data = yaml.load((folder / "mobs.yaml").read_text(), Loader)
        regions = (yaml.load((folder / "regions.yaml").read_text(), Loader) or {}).get("regions") or {}
        found = {}
        for entity, spawn in (data.get("spawns") or {}).items():
            template = data["templates"].get(spawn.get("template"), {})
            region = spawn.get("region")
            poly = (regions.get(region[0] if isinstance(region, list) else region) or {}).get("poly")
            if "notorious" not in (template.get("type") or []) or not poly or template.get("content") or (spawn.get("attributes") or {}).get("spawn"):
                continue
            level = (spawn.get("level") or [0, 0])[-1]
            drops = [(d["item"], CHANCE.get(d.get("chance"), 0)) for d in (template.get("loot") or {}).get("drops") or [] if d.get("item")]
            if level:
                found[int(entity)] = dict(id=int(entity), name=(template.get("display_name") or spawn["template"]).replace("_", " "), level=level, drops=drops,
                                          pos=tuple(sum(p[i] for p in poly) / len(poly) for i in range(3)))
        return found

    def _prey(self, slug, top):
        levels = self.spawn_levels(slug)
        return [i for i in self.monsters(slug) if 0 < levels.get(i, 0) <= top]

    @functools.lru_cache(maxsize=None)
    def calm(self, slug, top):
        """True if most of what walks around in a zone is no higher than this level."""
        levels, names = self.spawn_levels(slug), self.monsters(slug)
        found = [levels[i] for i in names if levels.get(i)]
        return bool(found) and sum(v <= top for v in found) >= 0.7 * len(found)

    def farm_worth(self, slug, top, prices):
        """The gil an average kill brings, among the better half of the monsters up to this level."""
        self.prices = prices
        return self._farm_worth(slug, top, id(prices))

    @functools.lru_cache(maxsize=None)
    def _farm_worth(self, slug, top, key):
        worth = self._loot(slug, key)
        found = sorted((worth.get(i, 0) for i in self._prey(slug, top)), reverse=True)
        half = found[:len(found) // 2]
        return sum(half) / len(half) if len(half) > 5 else 0

    def best_loot(self, slug, top, prices):
        total = {}
        for entity in self._prey(slug, top):
            for item, chance in self._drops(slug).get(entity, ([], False))[0]:
                if item:
                    total[item] = total.get(item, 0) + prices.get(item, 0) * chance
        return sorted((i for i in total if total[i] > 0), key=total.get, reverse=True)

    def droppers(self, slug, item):
        """The monsters that can drop an item."""
        return {entity for entity, (drops, _) in self._drops(slug).items() if any(i == item for i, _ in drops)}

    @functools.lru_cache(maxsize=None)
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

    @functools.cached_property
    def _families(self):
        """{species: its family}"""
        groups = yaml.load((self.dir / "data/ecosystems.yaml").read_text(), Loader)["ecosystems"]
        return {species: family for group in groups.values() for family, about in ((group or {}).get("families") or {}).items() for species in (about or {}).get("species") or {}}

    @functools.lru_cache(maxsize=None)
    def kinds(self, slug):
        """{entity id: what kind of monster it is, like "crab" for a Clipper}"""
        path = self.dir / f"data/zones/{slug}/mobs.yaml"
        if not path.exists():
            return {}
        data = yaml.load(path.read_text(), Loader)
        species = {name: (template or {}).get("species") or "" for name, template in (data.get("templates") or {}).items()}
        words = {s: " ".join(dict.fromkeys(f"{self._families.get(s, '')} {s}".replace("_", " ").split())) for s in set(species.values())}
        return {int(k): words.get(species.get(s.get("template")), "") for k, s in (data.get("spawns") or {}).items()}

    @functools.lru_cache(maxsize=None)
    def _drops(self, slug):
        path = self.dir / f"data/zones/{slug}/mobs.yaml"
        data = yaml.load(path.read_text(), Loader) if path.exists() else {}
        kinds = {}
        for name, template in (data.get("templates") or {}).items():
            drops = (template.get("loot") or {}).get("drops") or []
            kinds[name] = ([(d.get("item"), CHANCE.get(d.get("chance"), 0)) for d in drops], template.get("species") in BEASTMEN)
        return {int(k): kinds.get(s.get("template"), ([], False)) for k, s in (data.get("spawns") or {}).items()}

    @functools.lru_cache(maxsize=None)
    def _loot(self, slug, key):
        return {k: sum(self.prices.get(i, 0) * c for i, c in drops) + (8 if gil else 0) for k, (drops, gil) in self._drops(slug).items()}

    def loot(self, slug, prices):
        """{entity id: the gil an average kill brings}"""
        self.prices = prices
        return self._loot(slug, id(prices))

    def nav(self, slug):
        return Nav(self.navs[slug])

    @functools.lru_cache(maxsize=16384)
    def _ways_out(self, slug, spot):
        """The exits that can be walked to from a spot. Some zones have parts that don't connect."""
        nav = self.nav(slug)
        try:
            return [line for line in self.exits[slug] if (path := nav.path(spot, line[1])) and distance(path[-1], line[1]) < 6]
        finally:
            nav.close()

    @functools.lru_cache(maxsize=None)
    def approach(self, slug, spot):
        """The nearest place to a spot that can be walked to from outside the zone. Some counters stand on a part of the mesh that isn't connected."""
        start = next((at for (zone, tag), at in self.arrivals.items() if any(l[0] == tag and l[2] == slug for l in self.exits.get(zone, ()))), None)
        nav = self.nav(slug)
        try:
            if not start or nav.path(start, spot):
                return spot
            for away in (2, 3, 4, 5):
                for i in range(12):
                    near = (spot[0] + away * math.cos(i * math.pi / 6), spot[1], spot[2] + away * math.sin(i * math.pi / 6))
                    path = nav.path(start, near)
                    if path and distance(path[-1], near) < 1.5:
                        return path[-1]
            return spot
        finally:
            nav.close()

    def connected(self, nav, slug, spot):
        """The start of a path from this spot to any exit of the zone, or None if it is cut off, such as on a ledge."""
        for line in self.exits[slug]:
            path = nav.path(spot, line[1])
            if path and distance(path[-1], line[1]) < 6:
                return path[0]
        return None

    def climb_out(self, nav, slug, spot):
        """In a pit that can't be walked out of: the way up to where a player can walk again. Empty when not in a pit."""
        def free(at):
            return any((path := nav.walk(at, line[1])) and distance(path[-1], line[1]) < 6 for line in self.exits[slug])
        if free(spot):
            return []
        for line in self.exits[slug]:
            path = nav.path(spot, line[1])
            if path and distance(path[-1], line[1]) < 6:
                for i, at in enumerate(path[1:-1], 1):
                    if free(at):
                        return path[1:i + 1]
        return []

    def way_off(self, nav, slug, spot):
        """The nearest place that is connected to the rest of the zone."""
        for away in (2, 4, 6, 9, 12, 16, 20):
            for i in range(12):
                near = (spot[0] + away * math.cos(i * math.pi / 6), spot[1], spot[2] + away * math.sin(i * math.pi / 6))
                found = self.connected(nav, slug, near)
                if found:
                    return found
        return None

    def _same_part(self, slug, a, b):
        """Can b be walked to from a, without leaving the zone?"""
        def ways(spot):
            return {line[0] for line in self._ways_out(slug, tuple(round(v) for v in spot)) or self._ways_out(slug, tuple(spot))}
        goal = ways(b)
        return not goal or bool(goal & ways(a))

    def entrance(self, slug, spot, there, goal=None, but=()):
        """Where players come in from another zone: the one from which the way to `there` is open and shortest, else the nearest. Not one it is already at."""
        def order(at):
            way = self.way(slug, there, at, goal)
            return (way is None, len(way or ()), distance(at, spot))
        doors = {at for (zone, tag), at in self.arrivals.items() if any(l[0] == tag and l[2] == slug for l in self.exits.get(zone, ()))}
        return min((at for at in doors if at not in but and distance(at, spot) > 10), key=order, default=None)

    def next_exit(self, here, there, spot, goal=None):
        """The first zone line on the shortest way from a spot in one zone to another zone."""
        way = self.way(here, there, spot, goal)
        return way[0] if way else None

    @functools.lru_cache(maxsize=None)
    def onward(self, here, there, spot):
        """How many zone lines from a spot to another zone, or None."""
        way = self.way(here, there, spot)
        return None if way is None else len(way)

    def way(self, here, there, spot, goal=None):
        """The zone lines to walk through, on the way with the fewest zones. None if there is no way.
        With a goal, it ends in the part of the zone where that is: North Gustaberg's two halves only connect through other zones."""
        exact, spot = tuple(spot), tuple(round(v) for v in spot)
        if (here != there or goal) and not self._ways_out(here, spot):
            spot = exact                # on a slope, the rounded spot can be under the ground
        queue, seen = deque([(here, spot, ())]), set()
        while queue:
            slug, at, lines = queue.popleft()
            if slug == there and (not goal or self._same_part(there, at, goal)):
                return lines
            for line in self._ways_out(slug, at):
                if line[0] not in seen:
                    seen.add(line[0])
                    queue.append((line[2], self.arrivals[slug, line[0]], (*lines, line)))
        return None
