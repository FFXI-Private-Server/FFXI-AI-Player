"""Raise, both ways: a knocked out player waits for one if somebody can cast it, and healers who know it raise the party's fallen.

People come first, and the fight is finished before anyone starts on it: the spell takes 15 seconds.
"""
import logging
import struct

from .nav import distance

log = logging.getLogger("raising")
RAISE, MP, CAST, RECAST, REACH = 12, 150, 15, 60, 18
LEVELS = {3: 25, 5: 38}         # white mage, red mage
PEOPLE_WITH_IT = {3: 25, 5: 38, 7: 50, 20: 35}
SEARCH = 60                     # yalms it walks to someone
AGAIN = 40                      # seconds until it tries the same one once more, if they are still down
WAIT_FOR_RAISER, WAIT_NEAR_PEOPLE = 240, 90
LOOK_AROUND = 40                # seconds an offered raise is left lying while monsters attack the party
KNEELING, FIGHTING = 33, 1


class Raising:
    """The part of Player that raises, and gets raised."""

    raise_offered = None        # since when it can get up
    raise_sent = 0.0
    raise_until = (None, 0.0)   # (whom it is raising, until when)
    raised = {}                 # who -> when it may try again

    def _knows_raise(self):
        me = self.me
        return RAISE in me.spells and me.level >= LEVELS.get(me.job, 99) and me.mp_max * 0.9 > MP

    # ---- knocked out ----

    def _patience(self):
        """How many seconds it lies there before it goes back to the home point."""
        me = self.me
        near = [m for m in me.party_others if m.hpp > 0 and m.id in me.entities and distance(me.entities[m.id].pos, me.pos) < SEARCH]
        ours = {p.me.id: p for p in self.everyone if p.me}
        if any(ours[m.id]._knows_raise() if m.id in ours else m.level >= PEOPLE_WITH_IT.get(m.job, 99) for m in near):
            return WAIT_FOR_RAISER
        people = any(e.player and e.hpp > 0 and e.name and e.name not in self.c["ai_names"] and distance(e.pos, me.pos) < 30 for e in me.entities.values())
        return WAIT_NEAR_PEOPLE if people else self.c.get("wait_for_raise", 30)

    def on_raise(self, now):
        if self.raise_offered is None:
            log.info("somebody raised it")
            self.raise_offered = now

    def _get_up(self, now):
        """True while there is a raise to accept. It waits a moment, and until nothing would knock it out again."""
        if self.raise_offered is None:
            return False
        waited = now - self.raise_offered
        if waited > LOOK_AROUND + 30:
            self.raise_offered = None           # it didn't work
            return False
        me = self.me
        danger = any(not e.player and e.status == FIGHTING and e.hpp > 0 and distance(e.pos, me.pos) < 15 for e in me.entities.values())
        if waited > 3 and (not danger or waited > LOOK_AROUND) and now - self.raise_sent > 5:
            log.info("getting up")
            self.raise_sent = now
            self.action(0x0D, me)               # what follows is 0: yes
        return True

    def _is_up(self, now):
        """Each tick it isn't knocked out."""
        if self.raise_offered is not None:
            self.raise_offered = None
            self._react(now, "Someone in the party just raised you and you are on your feet again. Thank them.")

    # ---- raising others ----

    def _raise(self, now, entity):
        self._face(entity.pos)
        self.action(0x03, entity, RAISE)
        self.casting_until, self.path, self.last_cast = now + CAST + 1.5, [], now
        self.recast[RAISE] = now + CAST + RECAST
        self.raised = {k: t for k, t in self.raised.items() if t > now} | {entity.id: now + CAST + AGAIN}
        self.raise_until = (entity.id, now + CAST + 3)

    def _raise_fallen(self, now, dt):
        """Between fights. True while it is on its way to someone, or about to cast."""
        me = self.me
        if not self._knows_raise():
            return False
        begun = {p.raise_until[0] for p in self.everyone if p is not self and p.raise_until[1] > now}
        down = [(m.name in self.c["ai_names"], distance(e.pos, me.pos), m, e) for m in me.party_others if m.hpp == 0 and (e := me.entities.get(m.id)) and e.hpp == 0]
        down = [d for d in down if d[1] < SEARCH and d[2].id not in begun and now >= self.raised.get(d[2].id, 0)]
        if not down or now < self.recast.get(RAISE, 0):
            return False
        _, away, member, entity = min(down, key=lambda d: d[:2])
        if me.mp < MP:
            if not self.resting:
                self.resting, self.path, self.last_attack = True, [], 0.0
                self._say_to_party(now, f"You need to rest for magic first, then you raise {member.name}. Ask {member.name} to wait.", (member.name,), fallback=f"hang on {member.name}, need mp, then i raise you")
            return False                        # `_rest` does it
        self.resting = False
        if me.status == KNEELING:
            if now >= self.next_sit:
                self.next_sit = now + 1
                self.send(0x0E8, struct.pack("<I", 2))
            return True
        if away > REACH:
            if self.bound or not self.path and not self._go(entity.pos):
                self.raised = self.raised | {member.id: now + AGAIN}
                return False
            self._walk(dt, stop=REACH - 3)
            return True
        log.info("raising %s", member.name)
        self._raise(now, entity)
        self._say_to_party(now, f"You are raising {member.name} now.", (member.name,), fallback=f"raising {member.name}, one sec", urgency=0)
        return True

    def _raise_patient(self, now, them, away):
        """A beginners' healer whose patient is down. True while there is nothing better to do."""
        me = self.me
        if them.hpp or not self._knows_raise() or away > REACH:
            return False
        if me.mp < MP or now < self.recast.get(RAISE, 0) or now < self.raised.get(them.id, 0):
            self._sit(now)
        elif self._stand(now):
            log.info("raising %s", self.patient["name"])
            self._raise(now, them)
        return True
