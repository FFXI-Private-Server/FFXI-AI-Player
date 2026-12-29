"""Hands out places to hunt, so that no zone gets crowded and people always have room.

At most ten AI players hunt in a zone, fewer when people are there. Where it is safe to walk to at its level, and what
suits it, comes from camps.json. A place is for a while: when others are waiting for one, it goes round.
"""
import random
import zlib
from collections import deque

MOST = 10                       # AI players who hunt in one zone
ROOM = 4                        # so many fewer for each person who is there
TURN = 40 * 60                  # how long one keeps its place while others wait
SILENT = 120                    # after this long without a word, the place is free again
WAITS = 150                     # how long somebody counts as waiting after asking
SPREAD_FROM = 5                 # below this level they stay in the fields outside the cities; from then on they would rather see something else


class Grounds:
    def __init__(self, zones, numbers):
        """`zones`: camps.json. `numbers`: {zone: its number}"""
        self.zones, self.names = zones, {n: z for z, n in numbers.items()}
        self.held, self.waiting, self.people, self.roads = {}, {}, {}, {}
        self.promised = {}              # {zone: (party, its size, when)}: those who came last make room for it
        towns = {z for z, about in zones.items() if not about["typical"]}
        self.first = {n for t in towns for n in zones[t]["next"] if n in zones and 0 < zones[n]["typical"] <= 6}     # the fields outside the cities

    def people_are(self, crowds):
        self.people = {self.names[n]: count for n, count in crowds.items() if n in self.names}

    def limit(self, zone):
        return max(0, MOST - ROOM * self.people.get(zone, 0))

    def crowd(self, zone, before=None):
        """AI players with a place there. `before`: only those who came earlier than this one."""
        return sum(h["size"] for h in self.held.values() if h["zone"] == zone and (before is None or h["since"] < before["since"]))

    def room(self, zone, size):
        """The limit for this one: a party of six needs a big part of a zone, and would never get it between those who play alone."""
        party, needs, _ = self.promised.get(zone, (None, 0, 0))
        return self.limit(zone) - (needs if size <= 2 else 0)

    def leave(self, name):
        self.promised = {z: p for z, p in self.promised.items() if p[0] != name}
        self.held.pop(name, None)
        self.waiting.pop(name, None)

    def leave_queue(self, name):
        self.waiting.pop(name, None)
        self.promised = {z: p for z, p in self.promised.items() if p[0] != name}

    def _roads(self, start, level):
        """{zone: (zones away, the zone before it)}, through places where this level can walk."""
        if (start, level) not in self.roads:
            found, queue = {start: (0, None)}, deque([start])
            while queue:
                here = queue.popleft()
                if here != start and self.zones[here]["typical"] > level + 4:
                    continue            # it can go there, but not through
                for there in self.zones[here]["next"]:
                    if there in self.zones and there not in found:
                        found[there] = (found[here][0] + 1, here)
                        queue.append(there)
            self.roads[start, level] = found
        return self.roads[start, level]

    @staticmethod
    def suits(camp, level, size):
        if size > 2:                    # a party takes on what one alone can't
            return level - 3 <= camp["low"] <= level + 4 and level <= camp["high"] <= level + 6
        return level - 6 <= camp["low"] <= level and level - 3 <= camp["high"] <= level + 2

    def _choices(self, name, level, start, size, only=None):
        """[(how good, zone, camp)]"""
        found = []
        brave = level + (6 if size > 2 else 0)
        for zone, (steps, before) in self._roads(start, level).items():
            if only and zone != only or level < SPREAD_FROM and zone not in self.first:
                continue
            risks = {id(c): min(c["ways"].values()) if before is None else c["ways"].get(before, 999) for c in self.zones[zone]["camps"] if self.suits(c, level, size)}
            camps = [c for c in self.zones[zone]["camps"] if risks.get(id(c), 999) <= brave]
            if not camps:
                continue
            safe = [c for c in camps if risks[id(c)] <= brave - 2]       # nothing there that attacks and can beat it
            camps = safe or camps
            # Everyone has a taste of their own, which changes as they level
            taste = zlib.crc32(f"{name} {zone} {level // 3}".encode()) % 100 / 25
            new = 5 if level >= SPREAD_FROM and zone not in self.first else 0
            taken = [h["pos"] for h in self.held.values() if h["zone"] == zone]
            camp = min(camps, key=lambda c: (taken.count(c["pos"]), -c["count"] * random.random()))
            found.append((taste + new - steps * 0.8 - self.crowd(zone) * 0.1, zone, camp))
        return sorted(found, key=lambda f: -f[0])

    def spot(self, now, name, level, number, size=1, wanted=None, must=False):
        """{"zone", "pos"} for a player or a party that is in this zone, or None when all is full. The same again as long as it may stay.
        `wanted`: a zone it would like to farm in. `must`: a person sent it there, so there is room."""
        self.held = {k: h for k, h in self.held.items() if now - h["at"] < SILENT}
        self.waiting = {k: w for k, w in self.waiting.items() if now - w[0] < WAITS}
        self.promised = {z: p for z, p in self.promised.items() if now - p[2] < WAITS}
        mine = self.held.get(name)
        # From level 5 they leave the first fields to beginners who have no place
        beginners = level >= SPREAD_FROM and any(k != name and w[1] < SPREAD_FROM for k, w in self.waiting.items())
        if wanted and not must and level < SPREAD_FROM and wanted not in self.first:
            wanted = None
        if wanted and not must and self.crowd(wanted, mine if mine and mine["zone"] == wanted else None) + size > self.limit(wanted):
            self.held.pop(name, None)
            return None
        if wanted:
            if not mine or mine["zone"] != wanted:
                mine = self.held[name] = dict(zone=wanted, pos=None, since=now)
            mine.update(at=now, size=size, level=level)
            return dict(zone=wanted, pos=None)
        if mine and mine["pos"] and self.crowd(mine["zone"], mine) + size <= self.room(mine["zone"], size) and not (beginners and mine["zone"] in self.first):
            camp = next((c for c in self.zones[mine["zone"]]["camps"] if c["pos"] == mine["pos"]), None)
            outgrown = not camp or not self.suits(camp, level, size)
            others = any(k != name and abs(w[1] - level) <= 3 for k, w in self.waiting.items())
            if not outgrown and (now - mine["since"] < TURN or not others):
                mine.update(at=now, size=size, level=level)
                return dict(zone=mine["zone"], pos=mine["pos"])
        self.held.pop(name, None)
        start = self.names.get(number)
        if start in self.zones:
            turn_over = mine and now - mine["since"] >= TURN
            choices = [c for c in self._choices(name, level, start, size) if not (beginners and c[1] in self.first)]
            for _, zone, camp in choices:
                if self.crowd(zone) + size <= self.room(zone, size) and not (turn_over and zone == mine["zone"]):
                    self.held[name] = dict(zone=zone, pos=camp["pos"], since=now, at=now, size=size, level=level)
                    self.leave_queue(name)
                    return dict(zone=zone, pos=camp["pos"])
            if size > 2:
                parties = lambda zone: sum(h["size"] for h in self.held.values() if h["zone"] == zone and h["size"] > 2)
                old = next((z for z, p in self.promised.items() if p[0] == name), None)
                zone = next((z for _, z, _ in sorted(choices, key=lambda c: c[1] != old) if self.promised.get(z, (name,))[0] == name and parties(z) + size <= self.limit(z)), None)
                self.promised = {z: p for z, p in self.promised.items() if p[0] != name}
                if zone:
                    self.promised[zone] = (name, size, now)
        self.waiting[name] = (now, level)
        return None
