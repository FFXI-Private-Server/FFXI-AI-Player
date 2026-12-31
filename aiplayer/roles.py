"""Who does what in a party: one tanks, one pulls, one heals, the rest do damage.

The puller fetches one monster at a time to the camp, which is wherever the leader or the person they are with stands.
The tank takes it first; the others wait a moment, so that it stays on the tank.
"""
import logging
import random
import re

from .intent import about_rest
from .names import mentions
from .nav import apart, distance

log = logging.getLogger("roles")

WAR, MNK, WHM, BLM, RDM, THF, PLD, DRK, BST, BRD, RNG, SAM, NIN, DRG, SMN = range(1, 16)
TANKS = (PLD, NIN, WAR, DRK, SAM, MNK, DRG, BST, THF)
HEALERS = (WHM, RDM, SMN)
PULLERS = (THF, RNG, BRD, NIN, MNK, SAM, DRK, BST, DRG, RDM, WAR, PLD, BLM)
ROLES = ("tank", "healer", "puller")
ENGAGED, HEALING = 1, 33
PROVOKE = 35
REST_TIME = 240
PARTY = 4               # the chat channel
CAMP = 12               # a monster this close to the camp has arrived
GO_TIME, BACK_TIME = 45, 40
STANDS_STILL = 7        # seconds until a person who stopped walking wants a fight here
TANK_FIRST = 4          # seconds the others leave it to the tank
ABOVE_LOWEST = 5        # a pulled monster is at most this many levels above the lowest in the party

TAKE = re.compile(r"\b(i'?ll|i will|let me|i can|i wanna|i want to|i'?m|i am)\s+(be\s+|do\s+)?(the\s+|a\s+)?(tank|pull|heal)(ing|er|s)?\b(?!\s+(low|full|level))", re.I)
STOP = re.compile(r"\b(don'?t|do not|stop|no more|quit|no)\s+(the\s+)?pull(ing|s)?\b|\bhold (the )?pulls?\b", re.I)
PULL = re.compile(r"\b(start|keep|go|please|you|someone|somebody|can|need|lets|let'?s)\b.{0,20}\bpull(ing|er|s)?\b|^\W*pull\b", re.I)
GIVE = re.compile(r"\b(you|should|can|be|is|go|please)?\s*\b(tank|pull|heal)(er|s|ing)?\b", re.I)
WHO = re.compile(r"\bwho('?s| is| will| can| does)?\s+(the\s+|our\s+|gonna\s+|going to\s+)?(tank|pull|heal)(s|er|ing)?\b|\b(what|who)\b.{0,12}\b(roles|jobs)\b", re.I)
READY = re.compile(r"^\W*((i'?m|im|i am|we'?re|we are|all|ok|okay)\s+)*(ready|rdy|next( one)?|bring it|another( one)?)\W*$", re.I)
WHAT = re.compile(r"\bpull(?:ing)?\s+(?:us\s+|me\s+)?(?:(?:a|an|the|that|some|one|another|more|of|those|these)\s+)*([a-z][a-z' ]{2,30})", re.I)
NOT_A_MONSTER = {"please", "plz", "pls", "now", "again", "one", "more", "for", "from", "here", "something", "anything", "stuff", "mobs", "mob", "monster", "monsters", "next", "when", "and", "then", "with", "them", "him", "her", "it", "to", "back", "everything", "guys", "man", "bro", "already"}
SHORT = {"mandy": "mandragora", "quadavs": "quadav", "goblins": "goblin", "gobbies": "goblin", "gobby": "goblin", "bunny": "hare"}
SYNC = re.compile(r"(level|lvl|lv) ?-?sync|\bsync\b", re.I)
NO_SYNC = re.compile(r"\b(stop|end|no|dont|don't|cancel|remove|without|off)\b", re.I)
CHASED = re.compile(r"\bchased by (?:an? |the )?([A-Z][\w' -]+?)(?:\s+at\b|[!.:(]|$)")
NAMES = {"tank": "tank", "pull": "puller", "heal": "healer"}


def assign(members, claims=None):
    """{"tank", "healer", "puller": name or None}. `members` is [(name, job, is it an AI player?)]; claims {role: name} come first.
    A person plays as they like: they only tank or heal by default if no AI player can, and only pull if they say so."""
    names, found, claims = {m[0] for m in members}, {}, claims or {}
    for role in ROLES:
        if claims.get(role) in names:
            found[role] = claims[role]
    taken = set(found.values())
    for role, order in (("healer", HEALERS), ("tank", TANKS), ("puller", PULLERS)):
        if role in found:
            continue
        able = [m for m in members if m[1] in order and m[0] not in taken and (role != "puller" or m[2])]
        best = min(able, key=lambda m: (not m[2], order.index(m[1]), m[0]), default=None)
        if not best and role == "puller":       # better the tank than nobody
            best = next((m for m in members if m[0] == found.get("tank") and m[2]), None)
        found[role] = best[0] if best else None
        taken.add(found[role])
    return found


def order_of(text, ai_names):
    """What a person says about the roles: ("take", role), ("give", role, AI name), "stop", "who", ("pull", what or None) or None."""
    if len(text.split()) > 12:
        return None
    if STOP.search(text):
        return "stop"
    if WHO.search(text):
        return "who"
    if "?" in text and not re.search(r"\b(can|could|will|would) (you|someone|somebody)\b", text, re.I):
        return None
    took = TAKE.search(text)
    if took:
        return "take", NAMES[took[4].lower()]
    named = next((n for n in ai_names if mentions(text, n)), None)
    gave = GIVE.search(text)
    if named and gave and gave[2] and not re.search(r"\b(heal|tank) (me|him|her|them|us|kb\w*)\b", text, re.I):
        return "give", NAMES[gave[2].lower()], named
    what = WHAT.search(text)
    words = []
    for word in what[1].lower().split() if what else ():
        if word in NOT_A_MONSTER:
            break
        words.append(word)
    if PULL.search(text) or READY.search(text) or (words and len(text.split()) < 7):
        return "pull", " ".join(words) or None
    return None


def matching(names, what):
    """Of {id: name}, those a person means by "yag" or "goblins"."""
    what = [SHORT.get(w, w) for w in what.lower().split()]
    what = [w[:-1] if w.endswith("s") and len(w) > 3 else w for w in what]
    return {k: n for k, n in names.items() if all(any(part.startswith(w) for part in n.lower().split()) for w in what)}


class Roles:
    """The part of Player that knows its job in the party."""

    pull = None                         # {"id", "stage": go, back or there, "since"}: what it is fetching
    no_pull = False
    claims = {}                         # role -> who a person gave it to
    person_at = (None, 0.0)             # where the person stood, since when
    next_pull = 0.0
    rest_until = 0.0                    # a person said to rest: until everyone is healed, or this time
    ready_until = 0.0                   # a person said they are ready: no need to wait until they stand still
    level_seen = 0
    why_not = ("", 0.0)                 # why it isn't pulling, and when that was last logged
    asked_to_pull = False               # a person asked, and has not seen a pull or heard why not
    wanted = None                       # the kind of monster a person asked for

    def _roles(self):
        me, ai = self.me, self.c["ai_names"]
        members = [(m.name, (me.job if m.id == me.id else m.job), m.name in ai) for m in me.party.values() if m.name]
        if self.name not in [m[0] for m in members]:
            members.append((self.name, me.job, True))
        return assign(members, self.claims)

    def _role(self):
        """Its own: "tank", "healer", "puller" or "damage dealer"."""
        return next((r for r, n in self._roles().items() if n == self.name), "damage dealer")

    def _puller(self):
        """The AI player who pulls for this party, if it is here and can."""
        me = self.me
        if len(me.party) < 3:
            return None                 # two just fight side by side
        name = self._roles()["puller"]
        p = self if name == self.name else next((p for p in self.everyone if p.name == name and p.me and p.me.id in me.party), None)
        return p if p and not getattr(p, "bound", None) and p.nav_zone == self.nav_zone and not p.me.dead and not p._alone() and distance(p.me.pos, me.pos) < 60 else None

    def _roles_said(self, short=False):
        """The roles in words, for chat."""
        r = self._roles()
        said = [f"{r[k]} {verb}" for k, verb in (("tank", "tanks"), ("puller", "pulls"), ("healer", "heals")) if r[k]]
        return ", ".join(said) + ("" if short else ", everyone else does damage")

    # ---- the puller ----

    def _camp_spot(self):
        """Where the monsters go: to the person, if there is one here, else to the leader."""
        entities = self.me.entities
        people = [entities[m.id] for m in self.me.party_others if m.name not in self.c["ai_names"] and m.id in entities]
        if people:
            return min((e.pos for e in people), key=lambda at: distance(at, self.me.pos))
        boss = self.leader.me if self.team and self.leader is not self else None
        return boss.pos if boss and boss.zone == self.me.zone else self.pull["from"] if self.pull else self.me.pos

    def _fetch(self, now, mob):
        """Goes for this monster. Called by the leader, or by itself."""
        self.pull = {"id": mob.id, "stage": "go", "since": now, "from": self.me.pos, "tried": 0.0}
        self.path, self.resting = [], False
        log.info("pulling a %s, level %s", self._monster(mob.id), self.checked.get(mob.id, (0, "?"))[1])
        if random.random() < 0.3:
            name = self._monster(mob.id)
            self._say_to_party(now, f"You are going to pull a {name} to the camp. Tell them it's coming.", (name,), fallback=f"pulling a {name}, get ready", urgency=1)

    def _ready_for_more(self):
        """Is everyone in the party who is here healthy enough for the next one?"""
        return not self._not_ready()

    def _not_ready(self, hurried=False):
        """Who the next pull has to wait for, in words, or None. A person who says they are ready takes more risk."""
        me, health, magic = self.me, 45 if hurried else 65, 15 if hurried else 40
        for m in me.party_others:
            e = me.entities.get(m.id)
            if not e or distance(e.pos, me.pos) >= 50:
                continue
            if m.hpp < health:
                return f"{m.name} has only {m.hpp}% health"
            if e.status == ENGAGED:
                return f"{m.name} is still fighting"
            if e.status == HEALING and not hurried:
                return f"{m.name} is resting"
        healer = next((p for p in self.everyone if p.name == self._roles()["healer"] and p.me), None)
        if healer and (healer.me.mpp < magic or healer.resting and not hurried):
            return f"{healer.name} has only {healer.me.mpp}% magic"
        return f"{self.name} has only {me.hpp}% health" if me.hpp < health or me.dead else None

    def _cannot_pull(self, now, why, tell=True):
        """Notes why there is no pull, and tells a person who asked for one."""
        if self.why_not[0] != why or now - self.why_not[1] > 60:
            self.why_not = (why, now)
            log.info("not pulling: %s", why)
        if tell and self.asked_to_pull:
            self.asked_to_pull = False
            self.outbox.append((now + 0.5, PARTY, None, f"can't pull yet, {why}"))
        return False

    def _pull_for_person(self, now):
        """With a person in the party: once they stand still somewhere with monsters, the puller starts. True while busy with that."""
        me = self.me
        people = [m for m in me.party_others if m.name not in self.c["ai_names"]]
        order = self.crew.order if self.team else None
        if not people or self.pull or not self.nav_zone or self._puller() is not self:
            return False
        if self.no_pull:
            return self._cannot_pull(now, "told not to")
        if order and order["until"] > now and (order["kind"] in ("stay", "rest") or order["kind"] == "hunt" and order["zone"] != self.nav_zone):
            return self._cannot_pull(now, "we're on our way to town" if order["kind"] == "rest" else "we're told to wait" if order["kind"] == "stay" else f"we're on our way to {self.world.title(order['zone'])}")
        if self.path or (self.task and self.task["kind"] != "hunt"):
            return self._cannot_pull(now, "busy walking" if self.path else "busy with something else", tell=False)
        here = next((me.entities[m.id] for m in people if m.id in me.entities), None)
        if not here or apart(here.pos, me.pos) > 25 or not self.world.monsters(self.nav_zone):
            self.person_at = (None, now)
            return self._cannot_pull(now, "too far from you" if self.world.monsters(self.nav_zone) else "there are no monsters in this area")
        if self.person_at[0] is None or distance(here.pos, self.person_at[0]) > 4:
            self.person_at = (here.pos, now)
        if now < self.rest_until or now - self.person_at[1] < STANDS_STILL and now > self.ready_until or now < self.next_pull or now < self.busy_until:
            return False
        if self._foes(now):
            return False
        waits_for = self._not_ready(hurried=now < self.ready_until)
        if waits_for:
            return self._cannot_pull(now, waits_for)
        names = self.world.monsters(self.nav_zone)
        if self.wanted:
            names = matching(names, self.wanted)
        lowest = min([m.level for m in me.party.values() if m.level] or [me.level])
        mob = self._pick_prey(now, names, top=lowest + ABOVE_LOWEST)
        if not mob:
            if now >= self.busy_until:
                self.next_pull = now + 5
                if self.wanted:
                    self._say_to_party(now, f"There is no {self.wanted} close by that we can take. You'll pull something else.", (self.wanted,), fallback=f"no {self.wanted} here we can take, pulling something else", urgency=0)
                    self.wanted, self.next_pull = None, 0.0
                else:
                    self._cannot_pull(now, "nothing near us that gives experience, let's move on")
            return now < self.busy_until
        self.wanted, self.ready_until, self.asked_to_pull = None, 0.0, False
        self._fetch(now, mob)
        return True

    def _pull_over(self, now, why=None):
        if why:
            log.info("no pull: %s", why)
            self.skip[self.pull["id"]] = now + 120
            if self.me.status == ENGAGED:
                self.action(0x04, self.me)
        self.pull, self.path, self.next_pull = None, [], now + 3

    def _pull_step(self, now, dt):
        """The puller's work. True while it keeps it from everything else."""
        me, pull = self.me, self.pull
        mob = me.entities.get(pull["id"])
        if self.flight or me.dead or not mob or mob.hpp == 0:
            self._pull_over(now)
            return False
        if pull["stage"] == "there":
            if now - pull["since"] > 60 or not self.target:
                self._pull_over(now)
            return False
        if now < self.casting_until:
            return True
        spent = now - pull["since"]
        if me.status == HEALING:
            if now - pull["tried"] > 2:
                pull["tried"] = now
                self.send(0x0E8, b"\x02\0\0\0")
            return True
        if pull["stage"] == "go":
            if mob.id in self.foes or self._foes(now) or mob.hpp < 100 and mob.claim in me.party:
                pull.update(stage="back", since=now)
                self.path = []
                return True
            if spent > GO_TIME or mob.claim not in (0, me.id, *me.party):
                self._pull_over(now, "someone else has it" if spent <= GO_TIME else "couldn't get to it")
                return True
            away = distance(me.pos, mob.pos)
            self._face(mob.pos)
            if now - pull["tried"] > 3 and self._provoke_it(now, mob, away):
                pull["tried"] = now
                return True
            if away > 2:
                route = self.nav.walk(me.pos, mob.pos)
                if not route:
                    self._pull_over(now, "no way to it")
                    return True
                self.path = route[1:] or [mob.pos]
                self._walk(dt, stop=1.6)
            return True
        camp = self._camp_spot()
        if distance(me.pos, camp) < 5 or spent > BACK_TIME or not (self.path or self._go(camp)):
            pull.update(stage="there", since=now)
            self.path = []
            foe = mob if distance(mob.pos, me.pos) < 40 else None
            if foe:
                self._engage(now, foe, "pulled it to the camp")
            else:
                self._pull_over(now)
            return False
        if self.path and distance(self.path[-1], camp) > 8 and not self._go(camp):      # the camp moved
            return True
        self._walk(dt)
        return True

    def _provoke_it(self, now, mob, away):
        """Makes it angry from as far as it can. True if it did something."""
        me = self.me
        if me.job == WAR and me.level >= 5 and away < 15 and now - self.last_provoke > 31:
            self.action(0x09, mob, PROVOKE)
            self.last_provoke = now
            return True
        spells = [(s["mp"], k, s) for k, s in self.shops["spells"].items() if k in me.spells and s["kind"] in ("weaken", "nuke") and me.mp >= s["mp"] and s["jobs"].get(me.job, 99) <= me.level]
        if spells and away < 18 and now - self.last_cast > 7:
            _, spell, s = min(spells, key=lambda x: x[:2])
            self.action(0x03, mob, spell)
            self.last_cast, self.casting_until, self.path = now, now + s["cast"] + 1, []
            return True
        if away < 6 and me.status != ENGAGED:
            self.action(0x02, mob)
            return True
        return False

    # ---- everyone else ----

    def _hold(self, now, mob):
        """Should it still leave this monster alone? Until the puller has brought it, and then a moment for the tank."""
        p = self._puller()
        pull = p.pull if p and p is not self else None
        if not pull or pull["id"] != mob.id or p.me.hpp < 35:
            return False
        victim = self.foe_on.get(mob.id)
        if victim and victim != p.me.id and mob.id in self.foes:
            return False                # it went for someone else
        there = pull["stage"] == "there"
        if not there and (pull["stage"] == "go" or distance(mob.pos, self.me.pos) > CAMP):
            return True
        tank = self._roles()["tank"]
        if tank in (None, self.name, p.name) or there and now - pull["since"] > TANK_FIRST:
            return False
        e = next((e for m in self.me.party_others if m.name == tank and (e := self.me.entities.get(m.id))), None)
        return bool(e and e.hpp > 0 and e.status != ENGAGED and distance(e.pos, mob.pos) < 25)

    def _pull_on(self):
        """Is the puller on its way? The leader waits for it."""
        p = self._puller()
        return bool(p and p is not self and p.pull and p.pull["stage"] != "there")

    # ---- what a person says about it ----

    def _hears_roles(self, now, channel, sender, text):
        """A person hands out the roles. True if that is all there is to it."""
        if sender not in [m.name for m in self.me.party_others]:
            return False
        chased = CHASED.search(text)
        if chased:
            person = next((m.id for m in self.me.party_others if m.name == sender), None)
            at = self.me.entities[person].pos if person in self.me.entities else self.me.pos
            near = [e for e in self.me.entities.values() if not e.player and e.hpp > 0 and distance(e.pos, at) < 40 and self._monster(e.id).lower() == chased[1].lower()]
            if near:
                self._attacked(now, min(near, key=lambda e: distance(e.pos, at)).id, person)
            return True
        if SYNC.search(text) and not NO_SYNC.search(text) and "?" not in text:
            return self._told_to_sync(now, channel, sender, text)
        resting = about_rest(text)
        if resting:
            return self._told_to_rest(now, channel, sender, text, resting)
        order = order_of(text, [n for n in self.c["ai_names"] if n in [m.name for m in self.me.party.values()]])
        if not order:
            return False
        if order == "stop":
            self.no_pull = True
            if self.pull and self.pull["stage"] == "go":
                self._pull_over(now, f"{sender} said so")
            words = ("OK, no more pulling until you say so.", ("pull",))
        elif order == "who":
            words = (f"{self._roles_said()}.", tuple(n for n in self._roles().values() if n))
        elif order[0] == "pull":
            self.wanted, self.rest_until = order[1], 0.0
            self._stay_with_person(now, ("rest", "hunt", "stay"))       # here, not somewhere else
            self.no_pull, self.ready_until, self.next_pull, self.asked_to_pull = False, now + 30, 0.0, True
            self.claims = {r: n for r, n in self.claims.items() if r != "puller" or n != sender}
            who = self._roles()["puller"]
            words = (f"OK, {who} pulls{' a ' + order[1] if order[1] else ''} now.", (who, "pull")) if who else ("None of us can pull right now.", ("pull",))
        else:
            role, who = order[1], sender if order[0] == "take" else order[2]
            self.claims = {r: n for r, n in self.claims.items() if n != who} | {role: who}
            if role == "puller":
                self.no_pull = False
            words = (f"OK, you're the {role}. {self._roles_said()}." if who == sender else f"OK, {who} is the {role} now. {self._roles_said()}.", (role,))
        log.info("%s about the roles: %s", sender, order)
        if self._speaks_first(text):
            self.talking_to[sender] = now
            self._tell(now, sender, *words, channel)
        return True

    def _stay_with_person(self, now, kinds=("rest",)):
        """The leader: a trip to town or elsewhere that a person sent the party on is off, it stays with them."""
        crew = self.crew
        if self.team and self.leader is self and crew.order and crew.order["kind"] in kinds and crew.guests:
            crew.order = dict(crew.order, kind="follow", zone=None, who=next(iter(crew.guests.values()))["id"], until=now + 3600)
            crew.trip = None
            self.path, self.exit = [], None

    def _told_to_sync(self, now, channel, sender, text):
        self.next_sync = 0.0
        if self._speaks_first(text):
            people = [(m.name, m.level) for m in self.me.party_others if m.name not in self.c["ai_names"] and m.level]
            who, level = min(people, key=lambda p: p[1], default=(sender, 0))
            self.talking_to[sender] = now
            if any(m.synced_to for m in self.me.party.values()):
                words = ("Level sync is already on.", ("level sync",))
            elif level and level < 10:
                words = (f"Level sync only works from level 10, and {who} is level {level}.", ("level 10",))
            else:
                words = (f"OK, level sync to {who} is coming.", (who,))
            self._tell(now, sender, *words, channel)
        return True

    def _new_level(self):
        """Its level changed, by itself or by level sync: what was too weak or too strong may not be now."""
        self.checked.clear()
        self.skip.clear()

    def _told_to_rest(self, now, channel, sender, text, what):
        """Kneel and heal right here, or get up again."""
        log.info("%s says: %s", sender, what)
        self.rest_until = now + REST_TIME if what == "rest" else 0.0
        if what == "up":
            self.ready_until = now + 30
        elif self.pull and self.pull["stage"] == "go":
            self._pull_over(now, f"{sender} wants to rest")
        self._stay_with_person(now)     # they never meant town
        if self._speaks_first(text):
            self.talking_to[sender] = now
            words = ("OK, resting here until everyone is healed.", ("rest",)) if what == "rest" else ("OK, we're up again.", ("up",))
            self._tell(now, sender, *words, channel)
        return True

    def _forget_roles(self):
        """What a person arranged is over when they are gone."""
        if (self.claims or self.no_pull) and not any(m.name not in self.c["ai_names"] for m in self.me.party_others):
            self.claims, self.no_pull = {}, False
