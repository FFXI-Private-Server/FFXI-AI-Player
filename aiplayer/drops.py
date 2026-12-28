"""Places where people drop down that the walking map doesn't know.

The map has links for ledges, but not for every hole or bridge one can jump off. Where the AI players see a person fall,
they can follow, and it is kept in data/drops.json. If they didn't see it, `Nav.edge_above` looks for an open edge.
"""
import json
import logging
from pathlib import Path

from .nav import DROPS, distance

log = logging.getLogger("drops")
FILE = Path(__file__).resolve().parent.parent / "data" / "drops.json"
DEEP = 4                # yalms lower: less is just a slope or a step
QUICK = 6               # seconds a fall may take, from the last step on the ground
WIDE = 14               # yalms sideways during a fall, at most


def load():
    if FILE.exists():
        for place, found in json.loads(FILE.read_text()).items():
            DROPS.setdefault(place, [])[:] = [tuple(map(tuple, d)) for d in found]


def add(place, top, bottom, save=True):
    """Remembers a drop. False if it is known."""
    known = DROPS.setdefault(place, [])
    if any(distance(t, top) < 4 and distance(b, bottom) < 6 and abs(b[1] - bottom[1]) < 3 for t, b in known):
        return False
    known.append((tuple(round(v, 1) for v in top), tuple(round(v, 1) for v in bottom)))
    if save:
        new = FILE.with_suffix(".new")
        new.write_text(json.dumps(DROPS, indent=1))
        new.replace(FILE)
    return True


class Watcher:
    """Follows where the people nearby are, to see them fall."""

    def __init__(self):
        self.last = {}          # id -> (zone, last position on the ground, when)

    def see(self, now, place, nav, people):
        """`people` is [(id, position)]. Returns the drops it saw, as (top, bottom)."""
        found = []
        for who, at in people:
            floor = nav.floor(at, 1.5)
            if floor is None:
                continue                # in the air, or off the map
            before = self.last.get(who)
            self.last[who] = (place, at, now)
            if not before or before[0] != place or now - before[2] > QUICK:
                continue
            top = before[1]
            if at[1] - top[1] > DEEP and distance(top, at) < WIDE and not nav.walk(top, at):
                found.append((top, at))
        return found


class Dropping:
    """The part of Player that watches people, and goes down after them."""

    watcher = None

    def _watch_people(self, now):
        me = self.me
        if not self.nav or not self.nav_zone:
            return
        self.watcher = self.watcher or Watcher()
        people = [(m.id, me.entities[m.id].pos) for m in me.party_others if m.name not in self.c["ai_names"] and m.id in me.entities]
        for top, bottom in self.watcher.see(now, self.nav_zone, self.nav, people):
            if add(self.nav_zone, top, bottom):
                log.info("saw someone drop down in %s, from %s to %s", self.nav_zone, [round(v) for v in top], [round(v) for v in bottom])

    def _way_after(self, spot):
        """The way to a person, down a hole if need be."""
        nav, me = self.nav, self.me
        route = nav.walk(me.pos, spot) or nav.down(me.pos, spot)
        if not route and spot[1] - me.pos[1] > DEEP:
            edge = nav.edge_above(me.pos, spot)
            if edge:
                log.info("found a way down in %s, from %s to %s", self.nav_zone, [round(v) for v in edge[0]], [round(v) for v in edge[1]])
                add(self.nav_zone, *edge)
                route = nav.down(me.pos, spot)
        if route and any(b[1] - a[1] > DEEP and distance(a, b) < WIDE for a, b in zip(route, route[1:])):
            self.hands_off.clear()      # what was out of reach up here may not be down there
        return route or nav.path(me.pos, spot)
