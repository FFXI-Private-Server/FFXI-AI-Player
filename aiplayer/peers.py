"""AI players of other teams in the same party, such as four loners who all joined one person.

Each is a program of its own, so they tell each other how they are doing twice a second. A peer looks enough like
a Player for the code that shares out the roles, pulls, rests and runs.
"""
import time
from types import SimpleNamespace as NS

from .nav import distance

EVERY = 0.5
NEARBY = 40


def state(p):
    """What the others get to know."""
    me = p.me
    return dict(name=p.name, id=me.id, hpp=me.hpp, mpp=me.mpp, pos=me.pos, zone=me.zone, dead=bool(me.dead), level=me.level, job=me.job,
                leader=bool(me.id in me.party and me.party[me.id].leader), nav_zone=p.nav_zone, alone=p._alone(), pull=p.pull, resting=bool(p.resting),
                sync_told=p.sync_told, flight=p.flight)


def peer(s):
    me = NS(id=s["id"], hpp=s["hpp"], mpp=s["mpp"], pos=tuple(s["pos"]), zone=s["zone"], dead=s["dead"], level=s["level"], job=s["job"])
    me.party = {me.id: NS(leader=s["leader"])}
    return NS(name=s["name"], me=me, nav_zone=s["nav_zone"], _alone=lambda: s["alone"], pull=s["pull"], resting=s["resting"],
              sync_told=tuple(s["sync_told"]) if s["sync_told"] else None, flight=s["flight"])


class Peers:
    """The part of Player that keeps in touch with them."""

    next_share = last_flight = 0.0
    sharing = False

    def _share(self, now):
        if now < self.next_share:
            return
        self.next_share = now + EVERY
        own = {p.name for p in self.crew.players}
        others = [m.name for m in self.me.party_others if m.name in self.c["ai_names"] and m.name not in own]
        if others:
            self.sharing = True
            self.brain.request(self.answers, ("peers",), "party", mine=state(self), others=others)
        elif self.sharing:
            self.sharing, self.everyone = False, self.crew.players

    def _meet_peers(self, now, found):
        peers = [peer(s) for s in found or ()]
        self.everyone = [*self.crew.players, *peers]
        for p in peers:
            f = p.flight
            # One of them is running for its life: so does this one
            if f and not self.flight and f["since"] > self.last_flight and now - f["since"] < 10 and p.nav_zone == self.nav_zone and distance(p.me.pos, self.me.pos) < NEARBY:
                self.last_flight = f["since"]
                self.flight = f | {"quiet": now}
