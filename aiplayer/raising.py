"""Raise, both ways: a knocked out player waits for one if somebody can cast it, and healers who know it raise the party's fallen.

People come first, and the fight is finished before anyone starts on it: the spell takes 15 seconds.
"""
import logging
import re
import struct

from .names import mentions
from .nav import distance

log = logging.getLogger("raising")
RAISE, MP, CAST, RECAST, REACH = 12, 150, 15, 60, 18
RAISES = {140: {3: 70}, 13: {3: 56}, RAISE: {3: 25, 5: 38}}     # Raise III, II and I, the best first: spell -> {job: level}. All cost the same
LEVELS = RAISES[RAISE]          # white mage, red mage
PEOPLE_WITH_IT = {3: 25, 5: 38, 7: 50, 20: 35}
SEARCH, SEARCH_PEOPLE = 60, 200     # yalms it walks to someone
AGAIN = 40                      # seconds until it tries the same one once more, if they are still down
WAIT_FOR_RAISER, WAIT_NEAR_PEOPLE = 240, 90
LOOK_AROUND = 40                # seconds an offered raise is left lying while monsters attack the party
KNEELING, FIGHTING, TELL = 33, 1, 3
ASKS = re.compile(r"\b(raise|rais|riase|rez+|res+|resurrect|revive)\b", re.I)
NOT_THE_SPELL = re.compile(r"\b(thanks?|thx|ty|tyvm|thank you|nice|great)\b|\b(raise|res+)\b.{0,12}\b(levels?|skills?|rank|flag|price|fame|cap|hp|mp)\b", re.I)
NOT_NOW = re.compile(r"\b(don'?t|do not|no|not|stop|wait with|hold)\b.{0,12}\b(raise|rez+|res+)\b", re.I)
LEAVE_LYING = 120               # seconds


class Raising:
    """The part of Player that raises, and gets raised."""

    raise_offered = None        # since when it can get up
    raise_sent = 0.0
    raise_until = (None, 0.0)   # (whom it is raising, until when)
    raised = {}                 # who -> when it may try again

    def _best_raise(self):
        """The strongest one it can cast at its level, or None."""
        me = self.me
        return next((spell for spell, jobs in RAISES.items() if spell in me.spells and me.level >= jobs.get(me.job, 99)), None)

    def _knows_raise(self):
        return self._best_raise() is not None and self.me.mp_max * 0.9 > MP

    # ---- asked for ----

    def _people_down(self):
        """People in the party who lie knocked out in this zone."""
        me = self.me
        return [m for m in me.party_others if m.hpp == 0 and m.name and m.name not in self.c["ai_names"] and m.zone in (0, me.zone)
                and (me.entities[m.id].hpp == 0 if m.id in me.entities else m.pos is not None)]       # with neither, they are still loading the zone

    def _who_raises(self):
        """Of the AI players of its group in this party and zone: who would do it."""
        me = self.me
        able = [p for p in self.everyone if p.me and not p.me.dead and p.me.zone == me.zone and (p is self or p.me.id in me.party) and p._knows_raise()]
        return min(able, key=lambda p: (p.me.mp < MP, p.name), default=None)

    def _why_no_raise(self):
        """The truth, in words, when nobody in the party can."""
        me = self.me
        mages = [(m.level, m.name) for m in me.party.values() if m.job == 3 and m.level and m.name]
        if not mages:
            return "None of us can raise: we have no white mage with us."
        level, name = max(mages)
        if level < LEVELS[3]:
            return f"None of us can raise yet: {name} is level {level}, and Raise is a level {LEVELS[3]} spell."
        return f"None of us can raise: {name} doesn't have the Raise spell."

    def _hears_raise(self, now, channel, sender, text):
        """Somebody asks for a raise. True if it was about that. The answer is never left to the model: it would promise anything."""
        me = self.me
        if not ASKS.search(text) or NOT_THE_SPELL.search(text) or len(text.split()) > 20:
            return False
        ours = [m for m in me.party_others if m.name]
        if self.heals:
            r = self.rescue
            words = (f"I'm here for {self.patient['name']}, one moment" if r["up"] is None else f"{self.patient['name']} is up again, just curing") if r and self.patient else \
                "I come by myself when someone in a party with AI players is down and nobody there can raise"
            return self._about_raise(now, channel, sender, words, mentions(text, self.name))
        if self.sells or not ours or sender not in [m.name for m in ours] and not (channel == TELL and self._is_owner(sender)):
            return False
        down = [m for m in ours if m.hpp == 0]
        who = next((m for m in down if mentions(text, m.name)), None) or next((m for m in down if m.name == sender), None) or next(iter(self._people_down()), None) or next(iter(down), None)
        if who and NOT_NOW.search(text) and "?" not in text:
            self.raised = self.raised | {who.id: now + LEAVE_LYING}
            return self._about_raise(now, channel, sender, f"OK, no raise for {who.name} until you ask again.", self._speaks_first(""))
        able = self._who_raises()
        if who and able and able.raise_until[1] < now:
            able.raised = {k: t for k, t in able.raised.items() if k != who.id}     # they ask: right away, not in a while
        log.info("%s asks for a raise%s: %s", sender, f" for {who.name}" if who else "", able.name if able else "nobody can")
        if not able:
            # In another program there may be a mage who can, and who answers for itself
            if self._raiser_elsewhere() and channel != TELL:
                return True
            more = ""
            if who and who.name not in self.c["ai_names"]:
                for p in [self, *(p for p in self.everyone if p is not self and p.me and p.me.id in me.party)]:
                    p._call_raiser(now, asked_for=who.id)
                more = self._call_in_words(who).replace(f"{who.name}." if who.name == sender else "\0", "you.")
            return self._about_raise(now, channel, sender, self._why_no_raise() + more, self._speaks_first(""))
        mine = able is self
        if not who:
            words = f"{'I' if mine else able.name} can raise, but nobody in our party is down right now."
        elif mine and self.raise_until[0] == who.id and self.raise_until[1] > now:
            words = f"I'm casting it on {who.name} right now."
        elif able.me.mp < MP:
            words = f"{'I need' if mine else able.name + ' needs'} {MP} mp for it and {'have' if mine else 'has'} {able.me.mp}. Resting first, then {who.name} gets the raise."
        else:
            words = f"{'I' if mine else able.name} will raise {who.name} as soon as nothing is attacking us."
        return self._about_raise(now, channel, sender, words, mine or channel == TELL)

    def _about_raise(self, now, channel, sender, words, speaks):
        if speaks or channel == TELL:
            self.talking_to[sender] = now
            self._tell(now, sender, words, None, channel)
        return True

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
        self.action(0x03, entity, self._best_raise())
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
        down = []
        for m in me.party_others:
            e, ai = me.entities.get(m.id), m.name in self.c["ai_names"]
            at = e.pos if e else m.pos if m.zone in (0, me.zone) else None      # out of sight: where the map shows them
            if m.hpp == 0 and at and not (e and e.hpp) and (away := distance(at, me.pos)) < (SEARCH if ai else SEARCH_PEOPLE):
                down.append((ai, away, m, e, at))
        down = [d for d in down if d[2].id not in begun and now >= self.raised.get(d[2].id, 0)]
        if not down or now < self.recast.get(RAISE, 0):
            return False
        _, away, member, entity, at = min(down, key=lambda d: d[:2])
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
        if away > REACH or not entity:
            if self.bound or not self.path and not self._go(at):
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
