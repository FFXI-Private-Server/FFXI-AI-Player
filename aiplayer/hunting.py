"""Where a player hunts. The desk gives out the places, see grounds.py; with a person, the person decides."""
import logging
import random

from .nav import distance

log = logging.getLogger("hunting")
ASK_EVERY = 30
CAMP = 45                       # how far around its camp it looks for monsters
PERSONS = 30                    # a monster this close to a person is theirs


class Hunting:
    """The part of Player that has a place to hunt."""

    spot = None                 # {"zone", "pos"} from the desk
    next_ask = 0.0
    heard = False               # has the desk answered yet?
    lost = 0                    # so often it couldn't get to its camp

    def _with_people(self):
        if self.benched:
            return False            # its group plays with the person. It hunts alone, at a place of its own
        return bool(self.helping) or any(g["joined"] for g in self.crew.guests.values())

    def _spot_name(self):
        """The whole team has one place. Who made room for a person has one of their own."""
        return f"{self.name} alone" if self.benched else self.crew.players[0].name

    def _keep_spot(self, now):
        """The leader, now and then: asks for a place, or whether it may stay."""
        if now < self.next_ask or self.me.dead or not self.nav_zone:
            return
        self.next_ask = now + ASK_EVERY
        if self.crew.leader is not self and not self.benched:
            self.spot = self.crew.leader.spot
            return
        if self._with_people() or self.stopping:
            if self.spot:
                self.brain.tell("leave spot", name=self._spot_name())
                self.spot = None        # people come first, and their party needs no place from the desk
            return
        order = self.crew.order if self.team else None
        told = order["zone"] if order and order["kind"] == "hunt" and order["until"] > now else None
        wanted = told or (self.crew.activity["zone"] if self._doing() in ("farm", "nm") else None)
        level = self._team_level() if self.team else self.me.level
        if level < 1:
            self.next_ask = now + 1     # not all of them are in the game yet
            return
        self.brain.request(self.answers, ("spot",), "spot", name=self._spot_name(), level=level, zone=self.me.zone, size=max(1, len(self.team)), zone_wanted=wanted, must=bool(told))

    def _got_spot(self, now, spot):
        self.heard = True
        if spot and spot["pos"]:
            spot["pos"] = tuple(spot["pos"])
        if self._with_people():
            return
        if not spot and self._doing() in ("farm", "nm"):
            log.info("it is full there: back to leveling")
            self.crew.tried["full " + self.crew.activity["zone"]] = now
            self.crew.activity, self.next_ask = None, 0.0
            return
        if (spot and (spot["zone"], spot["pos"])) != (self.spot and (self.spot["zone"], self.spot["pos"])):
            log.info("going to hunt in %s", self.world.title(spot["zone"])) if spot else log.info("no room to hunt anywhere: taking a break")
            self.path, self.exit, self.lost, self.busy_until = [], None, 0, 0.0
        self.spot = spot

    def _to_camp(self, now):
        """True once it is at its camp. Otherwise takes the next step towards it."""
        zone, pos = self.spot["zone"], self.spot["pos"]
        if pos and self.nav_zone != zone:
            door = self.spot.get("doors", {}).get(self.nav_zone)
            if door:
                return self._travel(zone, pos, door)
            via = self.spot.get("via")
            return self._travel(via) and False if via in self.world.exits else self._travel(zone, pos)
        if not pos:
            return self._travel(zone, pos)
        if distance(self.me.pos, pos) < CAMP and self.nav.there_and_back(self.me.pos, pos):
            return True
        if self.nav.there_and_back(self.me.pos, pos):
            self._go(pos)
        else:
            self._travel(zone, pos)     # this part of the zone doesn't connect to it: around, through the next one
        if not self.path and not self.leaving_at:
            self.lost += 1
            self.busy_until = now + 5
            if self.lost > 3:
                log.info("can't get to its place in %s", self.world.title(zone))
                self.brain.tell("leave spot", name=self._spot_name())
                self.spot, self.lost, self.next_ask = None, 0, 0.0
        return False

    def _around_camp(self):
        """Looks around its camp, not deeper into the zone: what lives there may be too strong."""
        pos = self.spot["pos"]
        if not pos:
            return self._wander(70)
        for _ in range(6):
            spot = self.nav.random(pos, CAMP)
            if spot and 8 < distance(spot, self.me.pos) and distance(spot, pos) < CAMP * 1.2 and self.nav.there_and_back(self.me.pos, spot):
                return self._go(spot)
        return self._wander(40)

    def _wait_for_spot(self, now):
        """Every place is taken: it does what people do between two parties."""
        if self.heard and self._travel(self.c["home"]):
            self._wander(60)
            self.busy_until = now + random.uniform(20, 90)

    def _fell(self):
        """Knocked out: the desk finds it a safer place. With people, they decide where to go."""
        if self.spot and not self._with_people() and (self.crew.leader is self or self.benched):
            self.brain.tell("fell", name=self._spot_name(), level=self._team_level() if self.team else self.me.level)
            self.spot, self.next_ask = None, 0.0

    def _someones(self, monster):
        """Is a person hunting right there? Then it is theirs."""
        mine = {m.id for m in self.me.party.values()}
        return any(e.player and e.id not in mine and e.name and e.name not in self.c["ai_names"] and distance(e.pos, monster.pos) < PERSONS for e in self.me.entities.values())
