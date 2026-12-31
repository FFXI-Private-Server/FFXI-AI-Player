"""Keeps an eye on monsters that attack first: how each kind notices people, and how to stay out of its way.

Only those that would win are avoided. The rest is experience.
"""
import logging
import math
import time

from .danger import ENGAGED, HEALING, too_dangerous
from .nav import apart, distance

log = logging.getLogger("watch")

# Yalms, from src/map/entities/mob_entity.h, and a little more: they move about
SIGHT, HEARING, LOW_HEALTH, MAGIC = 15 + 2, 8 + 2, 20 + 1, 20 + 2
AHEAD, FARTHEST = 40, 60
WAITS, WAITS_WITH_PERSON, GOES_ANYWAY = 25, 8, 60
WARN_AGAIN = 300


def goes_for(mob_level, my_level, sitting):
    """A monster leaves someone alone who is far above it, but not while they sit (tapMobAggro in src/map/zone_entities.cpp)."""
    return sitting or mob_level + 6 + max(mob_level - 1, 0) // 10 >= my_level


def reach(senses, health, casting=False):
    """From how far a monster notices someone."""
    return max(SIGHT if "sight" in senses else 0, HEARING if "hearing" in senses else 0,
               LOW_HEALTH if "lowhp" in senses and health < 75 else 0, MAGIC if casting and "magic" in senses else 0)


def samples(path, far):
    """Points every two yalms along a way: [(yalms from the start, index of the next corner, point)]"""
    out, gone = [], 0.0
    for i, (a, b) in enumerate(zip(path, path[1:]), 1):
        long = distance(a, b)
        for k in range(int(long // 2) + 1):
            part = min(1.0, 2 * k / long) if long else 0.0
            if gone + part * long > far:
                return out
            out.append((gone + part * long, i, tuple(p + (q - p) * part for p, q in zip(a, b))))
        gone += long
    if path and gone <= far:
        out.append((gone, len(path), path[-1]))
    return out


class Watch:
    """The part of Player that looks out for monsters that attack first."""

    passed, warned_of, next_clear = {}, {}, 0.0      # its own from the first zone on

    next_watch = held_since = 0.0

    def _strong(self, mob, others=()):
        """Would the party lose against it, together with the others?"""
        me, here = self.me, self.me.entities
        party = [(me.level, me.hpp)] + [(m.level or me.level, m.hpp) for m in me.party_others if m.id in here and distance(here[m.id].pos, me.pos) < 40]
        hunters = self.world.hunters(self.nav_zone)
        # Weapons hardly hurt an elemental
        return too_dangerous(party, [(self._foe_level(m), m.hpp, hunters.get(m.id) == ("magic",)) for m in (mob, *others)])

    def _hunters(self):
        """[(monster, how it notices)] of those in sight that could attack: awake, free, and not too far below."""
        hunters, me = self.world.hunters(self.nav_zone) if self.nav_zone else {}, self.me
        if not hunters:
            return []
        return [(e, hunters[e.id]) for e in list(me.entities.values()) if e.id in hunters and e.hpp > 0 and e.status != ENGAGED and e.id not in self.foes
                and not (self.target and self.target.id == e.id) and goes_for(self._foe_level(e), me.level, me.status == HEALING)]

    def _risks(self, casting=False):
        """[(monster, yalms)]: those that would win, and from how far they notice this player. A pack counts together."""
        found = [(e, senses, far) for e, senses in self._hunters() if (far := reach(senses, self.me.hpp, casting)) and distance(e.pos, self.me.pos) < FARTHEST]
        return [(e, far) for e, senses, far in found if self._strong(e, [o for o, _, _ in found if o is not e and "magic" not in senses and apart(o.pos, e.pos) < 8])]

    def _guarded(self, mob):
        """Would going for this monster bring another one along that makes it too much?"""
        return next((e for e, senses in self._hunters() if e.id != mob.id and apart(e.pos, mob.pos) < reach(senses, 100, True) and self._strong(mob, (e,))), None)

    def _hush(self):
        """No magic right now: something that attacks whoever casts is close. Only a life in a fight is worth it."""
        me = self.me
        if self.foes and any(0 < m.hpp < 40 for m in (me, *me.party_others)):
            return False
        return any(apart(e.pos, me.pos) < MAGIC for e, senses in self._hunters() if "magic" in senses and self._strong(e))

    def _around(self, path, risks):
        """The same way, but clear of those monsters. None if there is none."""
        me = self.me
        # Where it stands already it can only walk out
        risks = [(e, min(far, max(apart(e.pos, me.pos) - 0.5, 2))) for e, far in risks]

        def free(points):
            return all(apart(e.pos, at) >= far for _, _, at in points for e, far in risks)
        points = samples([me.pos, *path], AHEAD * 2.5)
        bad = [i for i, (gone, _, at) in enumerate(points) if any(apart(e.pos, at) < far for e, far in risks)]
        if not bad or points[bad[0]][0] > AHEAD:
            return path
        later = [p for p in points[bad[-1] + 1:] if p[0] > points[bad[-1]][0]]
        # Back on its way right behind the monster, or some way further. None if it goes to where the monster is
        meets = [later[i] for i in sorted({0, min(5, len(later) - 1), min(12, len(later) - 1)})] if later else []
        if not meets:
            return None

        def way(a, b):
            """(yalms, corners) between two points, or None if it isn't clear."""
            route = self.nav.walk(a, b)
            if not route or distance(route[-1], b) > 4:
                return None
            long = sum(distance(p, q) for p, q in zip(route, route[1:]))
            return (long, route) if long < 2.5 * meets[-1][0] + 40 and free(samples(route, 1000)) else None
        ring = []
        for e, far in risks:
            for angle in (k * math.pi / 6 for k in range(12)):
                for more in (3, 12):
                    x, z = e.pos[0] + (far + more) * math.cos(angle), e.pos[2] + (far + more) * math.sin(angle)
                    y = self.nav.floor((x, e.pos[1], z), 20)
                    if y is not None and all(apart(o.pos, (x, y, z)) >= f for o, f in risks):
                        ring.append((x, y, z))
        ring = ring[:60]
        there = {at: w for at in ring if (w := way(me.pos, at))}
        best = None

        def consider(gone, corner, *parts):
            nonlocal best
            longer = sum(long for long, _ in parts) - gone
            if best is None or longer < best[0]:
                best = longer, [q for _, route in parts for q in route[1:]] + list(path[corner - 1:])
        for gone, corner, at in meets:
            back = {r: w for r in ring if (w := way(r, at))}
            for r in there.keys() & back.keys():
                consider(gone, corner, there[r], back[r])
            if best is None:            # in two bends
                for a in sorted(there, key=lambda r: there[r][0])[:8]:
                    for b in sorted(back, key=lambda r: back[r][0])[:8]:
                        middle = way(a, b)
                        if middle:
                            consider(gone, corner, there[a], middle, back[b])
        return best and best[1]

    def _looks_ahead(self):
        """Before each stretch: goes around what would kill it, or waits for it to move on. True while it waits."""
        now = time.monotonic()
        if self.flight or self.pull or self.target or self.me.status == ENGAGED or not self.path or not self.nav:
            self.held_since = 0.0
            return False
        if now < self.next_watch:
            return bool(self.held_since)
        self.next_watch = now + 1
        risks = [(e, far) for e, far in self._risks() if self.passed.get(e.id, 0) < now]
        way = self._around(self.path, risks) if risks else self.path
        if way:
            if way is not self.path:
                log.info("walks around a %s", self._monster(min(risks, key=lambda r: distance(r[0].pos, self.me.pos))[0].id))
                self.path = way
            self.held_since = 0.0
            return False
        if not self.held_since:
            self.held_since = now
            log.info("waits for a %s to move on", self._monster(min(risks, key=lambda r: distance(r[0].pos, self.me.pos))[0].id))
        if now - self.held_since > (WAITS_WITH_PERSON if self.helping else WAITS):
            self.held_since = 0.0
            self.passed.update({e.id: now + GOES_ANYWAY for e, _ in risks})
            return False
        return True

    def _keep_clear(self, now):
        """Doesn't stay, or sit down, where something strong comes by. With a person it only warns them: they choose the place."""
        me = self.me
        if self.path or self.bound or not self.nav or now < self.next_clear:
            return False
        self.next_clear = now + 2
        near = [(apart(e.pos, me.pos) - far, e, far) for e, far in self._risks(casting=True)]
        near = [n for n in near if n[0] < (6 if self.helping else 1)]
        if not near:
            return False
        _, mob, far = min(near, key=lambda n: n[0])
        name = self._monster(mob.id)
        if self.helping:
            if now > self.warned_of.get(name, 0) and self._speaks_first(""):
                self.warned_of[name] = now + WARN_AGAIN
                magic = "magic" in self.world.hunters(self.nav_zone)[mob.id]
                why = "attacks anyone who casts magic near it, so the mages wait until it is gone" if magic else "attacks on sight" if far == SIGHT else "attacks whoever comes close"
                self._say_to_party(now, f"There is a {name} close by, too strong for your group. It {why}. Warn the others and suggest moving away a bit.", (name,),
                                   fallback=f"careful, {name} close by, too strong for us. " + ("no magic near it, lets move a bit" if magic else "lets move away a bit"), urgency=0)
            return False
        if self.team and self.leader is not self:
            return False                # it follows
        way = self._way_back(mob.pos, far + 10)
        if not way:
            return False
        log.info("moves away from a %s", name)
        if me.status == HEALING:
            self.send(0x0E8, b"\x02\0\0\0")
        self.resting, self.path = False, way
        return True
