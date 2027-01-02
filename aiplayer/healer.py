"""Healers: level 50 white mages of the AI players who keep beginners healed.

Someone below level 10 says !pl outside a city (scripts/commands/pl.lua on the server). The desk sees it in the database and gives
them a free healer, which says "!pl go": the server moves it to them. Commands other than this and "!ai go" are refused, see net.py.
From there it follows them, cures them and sits down to rest between the cures. It never fights, and never joins their party:
its level would take away their experience.
"""
import logging
import random
import struct
import time

from .nav import distance

log = logging.getLogger("healer")
ENGAGED, HEALING = 1, 33
ASK_EVERY = 3
LOOK_EVERY = 4                  # seconds between two looks whether they sleep or are poisoned
GO_AGAIN = 10                   # seconds until it asks the server again to move it
REACH, STAY, NEAR, LOST = 19, 17, 14, 60    # yalms: cures reach, walks after them, how near it goes, has the server move it
TOO_NEAR = 12                   # yalms: attacks that hit everyone around reach about this far
CURE, CURE_II, CURE_III, POISONA = 1, 2, 3, 14
RECAST = {CURE: 5.5, CURE_II: 6, CURE_III: 6.5}
POISONA_MP, POISONA_CAST, POISONA_RECAST = 8, 1, 5


def choose_cure(health, ready):
    """The spell for someone with that much health (%), of those it can cast now. None if they are fine."""
    if not 0 < health < 85:
        return None
    best = CURE_III if health < 50 else CURE_II if health < 70 else CURE
    return max((s for s in ready if s <= best), default=min(ready, default=None))


HEALS = {CURE: 30, CURE_II: 90, CURE_III: 190}      # about how much health each gives back


def party_cure(health, missing, ready, below=75):
    """The spell for someone in the party with that much health (%), who misses that many points. None if it can wait."""
    if not ready or not 0 < health < below:
        return None
    if health < 40:
        return max(ready)                       # about to die: the strongest there is
    return max((s for s in ready if HEALS[s] <= missing * 1.3), default=min(ready))


class Healer:
    """The part of Player that looks after a beginner."""

    patient, fetch = None, False        # fetch: have the server move it there, however near they seem
    next_ask_patient = next_go = next_sit = next_back = 0.0
    next_look, ailments = 0.0, {}       # ailments: {"sleep" or "poison": when the server said so}
    waits_at, next_stroll = None, 0.0   # where it waits in town: (zone, place)
    backing = ()                        # its way out of the reach of what they fight

    @property
    def heals(self):
        return bool(self.c.get("heals"))

    def _about_healing(self):
        """For the model."""
        return ("you are a healer for beginners and do nothing else: anyone below level 10 who says !pl outside a city gets a healer like you, who follows and cures them until level 10. "
                "!pl off ends it. You also come and raise people who lie knocked out in a party with AI players where nobody can. You stay out of their party, because your level would take away their experience, and you never fight" +
                (f". Right now you look after {self.patient['name']}" if self.patient else ". Right now nobody needs you"))

    def _got_patient(self, now, patient):
        if (patient and patient["id"]) != (self.patient and self.patient["id"]):
            log.info("looking after %s", patient["name"] if patient else "nobody")
            self.path, self.next_go, self.fetch, self.ailments, self.rescue = [], 0.0, bool(patient), {}, None
        self.patient = patient

    def _look_after(self, now, dt):
        me = self.me
        self.resting = me.status == HEALING
        if now >= self.next_ask_patient:
            self.next_ask_patient = now + ASK_EVERY
            self.brain.request(self.answers, ("patient",), "patient", name=self.name)
        if now < self.casting_until:
            return
        if not self.patient:
            return self._wait_at_home(now, dt)
        if not self.patient["out"]:             # in a city, between two zones or gone for a moment
            return self._sit(now)
        if self.rescue:
            return self._go_raise(now, dt)
        them = me.entities.get(self.patient["id"]) if self.patient["zone"] == me.zone else None
        if self.fetch or not them or distance(them.pos, me.pos) > LOST:
            return self._go_to_patient(now)
        away = distance(them.pos, me.pos)
        if self._raise_patient(now, them, away) or self._cure(now, them, away):
            return
        if now >= self.next_look and away < REACH:
            self.next_look = now + LOOK_EVERY
            self.send(0x0B5, bytes([0, 0]) + f"!pl look {self.patient['id']}".encode() + b"\0")
        if self.path and distance(self.path[-1], them.pos) > 6:
            self.path = []                      # they moved on
        if not self.path and away > STAY:
            if not self._stand(now):
                return
            self.path = self._way_after(them.pos)[1:]
            if not self.path or distance(self.path[-1], them.pos) > 6:
                self.path = []
                return self._go_to_patient(now)
        if not self.path and away < TOO_NEAR and them.status == ENGAGED and now >= self.next_back:
            self.next_back = now + 5
            if self._stand(now):
                self.backing = self._way_back(them.pos, STAY - 1)
        if self.backing:
            self.path = self.backing
            self._walk(dt)
            self.backing, self.path = self.path, []
        elif self.path:
            self._walk(dt, stop=NEAR)
        else:
            self._sit(now)

    def _told_ailment(self, now, text):
        """The server's answer to "!pl look": "[PL] 1234 sleep"."""
        _, who, what = text.split(" ")
        if self.patient and who == str(self.patient["id"]):
            self.ailments[what] = now

    def _go_to_patient(self, now):
        if now < self.next_go or not self._stand(now):
            return
        self.next_go, self.fetch = now + GO_AGAIN, False
        log.info("going to %s", self.patient["name"])
        self.send(0x0B5, bytes([0, 0]) + f"!pl go {self.patient['id']} {self.patient['zone']}".encode() + b"\0")

    def _wait_at_home(self, now, dt):
        me = self.me
        if self.nav_zone == self.c["home"] and not self.path:
            if not self.waits_at or self.waits_at[0] != self.nav_zone or distance(me.pos, self.waits_at[1]) > 40:
                self.waits_at, self.next_stroll = (self.nav_zone, me.pos), 0.0
            if now < self.next_stroll:
                # Kneels only to get its magic back. The rest of the time it stands around like anyone else
                return self._sit(now) if me.mpp < 95 or me.hpp < 95 else self._stand(now)
            if not self._stand(now):
                return
            # The first steps matter: a zone lets everyone in above the ground, and only walking brings them down to it
            self.next_stroll = now + random.uniform(60, 180)
            spot = self.nav.random(self.waits_at[1], 10)
            if spot and distance(spot, me.pos) > 2 and self.nav.there_and_back(me.pos, spot):
                self._go(spot)
            else:
                self.next_stroll = now + 2
            return
        if not self._stand(now):
            return
        if self.path:
            self._walk(dt)
        elif now >= self.busy_until:
            self._travel(self.c["home"])

    def _cure(self, now, them, away):
        """True while it is busy with that."""
        me, book = self.me, self.shops["spells"]
        can = [s for s in RECAST if s in me.spells and me.mp >= book[s]["mp"] and book[s]["jobs"].get(me.job, 99) <= me.level and now >= self.recast.get(s, 0)]
        target, spot, spell = them, them.pos, choose_cure(them.hpp, can) if away < REACH else None
        ill = {a for a, when in self.ailments.items() if now - when < LOOK_EVERY + 1} if away < REACH and them.hpp else set()
        if not spell and "sleep" in ill and can:
            spell = min(can)                    # any cure wakes them up
        if not spell and "poison" in ill and POISONA in me.spells and me.mp >= POISONA_MP and now >= self.recast.get(POISONA, 0):
            spell = POISONA
        if not spell and me.hpp < 50:
            target, spot, spell = me, me.pos, choose_cure(me.hpp, can)
        if not spell:
            return False
        if not self._stand(now):
            return True
        self._face(spot)
        self.action(0x03, target, spell)
        name, cast, recast = ("poisona", POISONA_CAST, POISONA_RECAST) if spell == POISONA else (book[spell]["name"], book[spell]["cast"], RECAST[spell])
        self.casting_until, self.path, self.backing = now + cast + 1.5, [], ()
        self.recast[spell] = now + cast + recast
        self.ailments = {}
        log.info("casting %s on %s at %d%%", name, "itself" if target is me else self.patient["name"], target.hpp)
        return True

    def _sit(self, now):
        """/heal, whenever there is nothing to do."""
        if self.me.status != HEALING and now >= self.next_sit and now - self.last_hit > 4:
            self.next_sit = now + 2
            self.send(0x0E8, struct.pack("<I", 1))

    def _stand(self, now):
        """True once it is on its feet."""
        if self.me.status != HEALING:
            return True
        if now >= self.next_sit:
            self.next_sit = now + 1
            self.send(0x0E8, struct.pack("<I", 2))
        return False


class Ward:
    """The part of the desk that shares out the healers: whoever asked first gets one first."""

    OTHERS_FIRST = 6            # seconds the others have to take over someone who said !pl again
    KEEP = 90                   # seconds a healer waits for someone who went to a city or logged out

    def __init__(self, cities=()):
        self.cities, self.healers, self.patients, self.asked, self.let_go = set(cities), {}, {}, {}, {}

    def patient(self, now, name, wanting):
        """Who this healer looks after. `wanting`: {number: {"name", "zone", "online", "asked"}} of all who said !pl, None if that can't be found out.
        Someone who says it again ("asked" changes) is let go by their healer and gets one anew, another one if there is one."""
        self.healers[name] = now
        if wanting is None:
            mine = self.patients.get(name)
            return mine and self._told(mine, mine["found"])      # carry on with what was known last
        out = {id for id, w in wanting.items() if w["online"] and w["zone"] and w["zone"] not in self.cities}
        self.asked = {id: self.asked.get(id, now) for id in sorted(wanting)}
        for healer, p in list(self.patients.items()):
            if p["id"] in out:
                p["seen"] = now
            again = p["id"] in wanting and wanting[p["id"]].get("asked") != p["asked"]
            if again:
                self.let_go[p["id"]] = healer, now
            if again or p["id"] not in wanting or now - p["seen"] > self.KEEP or now - self.healers.get(healer, 0) > 30:
                del self.patients[healer]
        if name not in self.patients:
            waiting = out - {p["id"] for p in self.patients.values()}
            waiting -= {id for id, (healer, at) in self.let_go.items() if healer == name and now - at < self.OTHERS_FIRST}
            if waiting:
                id = min(waiting, key=self.asked.get)
                self.patients[name] = {"id": id, "seen": now, "asked": wanting[id].get("asked")}
        mine = self.patients.get(name)
        if mine:
            mine["name"] = wanting[mine["id"]]["name"]
            mine["found"] = wanting[mine["id"]] if mine["id"] in out else None
        return mine and self._told(mine, mine["found"])

    @staticmethod
    def _told(mine, found):
        return {"id": mine["id"], "name": mine["name"], "zone": found["zone"] if found else 0, "out": bool(found)}
