"""Playing with a person: they say what happens.

There is no vote and no leader to ask. What they say is done at once, until they say something else.
What net.py forbids stays forbidden: a person can't talk it into giving anything away.
"""
import logging
import random
import re
import time

from .shopping import Trip

log = logging.getLogger("company")
OTHERS = r"(the |your |all |all of )*(others?|other (ai\w*|players?|group|party|guys)( players?)?|rest|everyone|everybody|friends|(whole )?(party|group|team|crew))"
BRING = re.compile(rf"\b(have|get|bring|ask|tell|invite|let|can|could|call)\b.{{0,12}}\b{OTHERS}\b.{{0,30}}\b(join|come|over|here|with us|along|to us)\b|\binvite {OTHERS}\b|\b(bring|get|call) {OTHERS}\W*$", re.I)


MOVE_ON = 60


class Company:
    """The part of Player that does what the person it plays with says."""

    task = None                         # {"kind": "hunt", "rest" or "stay", "zone", "there"}
    prey = None                         # (monster, until, who said so): to attack once it sees one
    moving_on = 0.0                     # until then it only rests if it is badly hurt: a person said to follow
    solo = None                         # shopping by itself, because they said so

    def _with(self, name):
        """Whether this person is the one it left its group for, or in the same party."""
        return bool(self.helping) and (self.helping["name"] == name or name in [m.name for m in self.me.party_others])

    def _person(self):
        """The number of the person it follows."""
        if not self.helping:
            return None
        names = [self.helping["name"]] + [m.name for m in self.me.party_others if m.name not in self.c["ai_names"]]
        return next((m.id for n in names for m in self.me.party_others if m.name == n), None)

    def _new_task(self, kind, zone=None):
        self.task = {"kind": kind, "zone": zone, "there": False} if kind else None
        self.solo, self.path, self.exit = None, [], None
        self.busy_until = self.no_way_until = 0.0
        self.following = None if kind else self._person()

    def _find_named(self, name):
        """The nearest monster called that within reach, or None."""
        names = self.world.monsters(self.nav_zone) if self.nav_zone else ()
        near = [(sum((a - b) ** 2 for a, b in zip(e.pos, self.me.pos)), e.id) for e in self.me.entities.values()
                if not e.player and e.hpp > 0 and e.id in names and self._monster(e.id) == name]
        far, key = min(near, default=(1e9, None))
        return self.me.entities[key] if far < 45 ** 2 else None

    def _attack_when_there(self, now):
        """They named a monster that was out of sight: attacks it once it is close enough to see it."""
        if not self.prey:
            return
        name, until, sender = self.prey
        if now > until or self.target:
            self.prey = None
            return
        mob = self._find_named(name)
        if mob:
            self.prey = None
            self._engage(now, mob, f"{sender} said so")

    def _attack_as_told(self, now, channel, sender, text):
        """They named a monster that is right here: attacks it. True if so."""
        if not self.nav_zone or "?" in text or len(text.split()) > 7 or re.search(r"\b(don'?t|not|no|avoid|careful|watch out|run)\b", text, re.I):
            return False
        named = max((n for n in {self._monster(i) for i in self.world.monsters(self.nav_zone)} if re.search(rf"\b{re.escape(n)}s?\b", text, re.I)), key=len, default=None)
        if not named:
            return False
        mob = self._find_named(named)
        if not mob:
            if not re.search(r"\b(attack|kill|pull|fight|get|hit)\b", text, re.I):
                return False
            who = next((e for e in self.me.entities.values() if e.player and e.name == sender), None)
            close = who and sum((a - b) ** 2 for a, b in zip(who.pos, self.me.pos)) < 25 ** 2
            if not close:
                self.prey = (named, now + 90, sender)
                if self._guest(sender):
                    self._guest_says(now, "follow", None, sender)
                else:
                    self._new_task(None)
            if self._speaks_first(text):
                self.talking_to[sender] = now
                self._tell(now, sender, f"I don't see a {named} around here." if close else f"Coming to you, then I'll take the {named}.", (named,), channel)
            return True
        if self.target and self._monster(self.target.id) == named:
            return True                 # on it already
        log.info("%s wants the %s dead", sender, self._monster(mob.id))
        self.hands_off.pop(mob.id, None)
        self._engage(now, mob, f"{sender} said so")
        if self._speaks_first(text):
            self.talking_to[sender] = now
            self._tell(now, sender, f"On it, attacking the {self._monster(mob.id)}!", (self._monster(mob.id),), channel)
        return True

    def _bring_others(self, now, sender):
        """The person wants the rest of its group along. They come as far as there is room; the invites have to come from that party's leader."""
        room = 6 - len(self.me.party)
        coming = [p for p in self.crew.players if p is not self and p.free and p._is_near(sender)][:max(0, room)]
        if room < 1:
            return "Our party is full already: six is the most.", ("full",)
        if not coming:
            return "The others are too far away or busy with someone else right now.", None
        for p in coming:
            p._join_too(now, sender)
        names = [p.name for p in coming]
        log.info("brings %s along for %s", ", ".join(names), sender)
        return f"OK, they're coming: {', '.join(names)}. Send each of them a party invite, they'll accept.", (*names, "invite")

    def _join_too(self, now, name):
        """Called by the one who is with that person already."""
        self.helping = {"name": name, "since": now, "joined": False, "alone": None}
        self.brain.tell("note", key=f"helped {name}", seconds=180)
        self.leave_at = now + 3 if self.me.party_others else None
        self.path, self.exit = [], None

    def _do_as_told(self, now, wants, zone, sender):
        """Starts it. Returns the answer, and the words that must be in it."""
        log.info("%s says: %s %s", sender, wants, zone or "")
        if wants != "stay":
            self._break_camp(f"{sender} said {wants}")
        if wants == "hunt":
            slug = self._titles().get(zone)
            if slug == self.nav_zone:
                self._new_task("hunt")
                return f"OK, I'll fight here in {zone}.", (zone,)
            way = self.world.way(self.nav_zone, slug, self.me.pos) if self.nav_zone else None
            if way is None:
                return f"I'd go, but I don't know a way to {zone} from here.", (zone,)
            self._new_task("hunt", slug)
            return f"OK, I'm going to {zone} now" + (f", it's {len(way)} zones from here." if len(way) > 1 else "."), (f"going to {zone}",)
        if wants in ("level", "farm"):
            self._new_task("hunt")
            return "OK, I'll pick fights around here and stay close to you.", None
        if wants == "rest":
            self._new_task("rest")
            home = self.world.title(self.c["home"])
            return f"OK, I'm going to {home} for a break. Tell me when you want me back.", (f"going to {home}",)
        if wants == "stay":
            self._new_task("stay")
            return "OK, I'll wait right here.", None
        if wants == "shop":
            return self._shop_for_person(now)
        self._new_task(None)
        self._move_on(sender)
        if wants in ("nm", "mission"):
            return f"OK, I'm in! Lead the way{' to the NM' if wants == 'nm' else ''} and I'll fight with you.", None
        return "OK, I'm coming with you.", None

    def _move_on(self, whom):
        """They want to go: up from the ground, unless it is badly hurt, and after that person."""
        self.rest_until, self.moving_on = 0.0, time.monotonic() + MOVE_ON
        if self.helping:
            self.following = next((m.id for m in self.me.party_others if m.name == whom), self.following)

    def _shop_for_person(self, now):
        me, sold = self.me, self.shops["sold"]
        money, items, slots = self._purse(), [], set()
        for _, item, _ in self._wants():
            slot = self.shops["gear"].get(item, {}).get("slot", item)
            if sold[item] * 1.1 + 2 <= money and slot not in slots and self._best_shop(item):
                items.append(item)
                slots.add(slot)
                money -= sold[item] * 1.1 + 2
        if not items and not self._loot():
            return f"I have {me.gil} gil and there's nothing I need that I can pay for.", (str(me.gil),)
        self._new_task(None)
        trip = Trip(self.name, "was told to go shopping", now)
        trip.plan, trip.going, trip.item = {self.name: items}, True, None
        self.solo = trip
        if not self._next_solo_stop():
            self.solo = None
            return "I don't know a shop for what I need.", None
        names = [self.shops["names"].get(i, "?") for i in items[:3]]
        return "OK, I'm going shopping" + (f" for {', '.join(names)}" if names else " to sell my loot") + ". I'll come right back to you.", tuple(names)

    def _next_solo_stop(self):
        """The shop for the next thing on the list, or any shop to sell to first."""
        trip = self.solo
        left = [i for i in trip.plan[self.name] if i not in self.me.items.values() and self.shops["scrolls"].get(i) not in self.me.spells]
        keys = [self._best_shop(i) for i in left] or ([] if trip.visited else [s["key"] for s in self.shops["shops"] if s["zone"] and not s.get("far")])
        trip.stop = next((s for k in keys if k not in trip.visited for s in self.shops["shops"] if s["key"] == k), None)
        trip.stop = trip.stop and self._place_of(trip.stop)
        trip.stop_since, trip.done = 0.0, set()
        return trip.stop

    def _run_solo(self, now):
        """One step of the shopping. _shop does the buying."""
        trip = self.solo
        if not self.helping or now - trip.asked > 30 * 60:
            self.solo = None
            return
        if self.name in trip.done:
            trip.visited.append(trip.stop["key"])
            if self._next_solo_stop():
                return
            self.solo, self.following = None, self._person()
            log.info("done shopping")
            self._tell(now, self.helping["name"], "I'm done shopping and on my way back to you.", ("back",))
            return
        self._walk_to_shop(now, trip)

    def _on_task(self, now):
        """What it was told to do. True while that keeps it from following."""
        task = self.task
        if not task or not self.helping:
            self.task = None
            return False
        if task["kind"] == "stay" or now < self.busy_until:
            return True
        if task["kind"] == "rest":
            if self._travel(self.c["home"]):
                self._wander(40)
                self.busy_until = now + random.uniform(15, 40)
            return True
        if task["zone"] and not self._travel(task["zone"]):
            return True
        if task["zone"] and not task["there"]:
            task["there"] = True
            where = self._where()
            self._tell(now, self.helping["name"], f"I'm there, at {where}.", (where,))
        self._hunt(now)
        return True

    def _no_prey(self, now):
        """Nothing to fight in sight: stays with the person if they are here, else looks around."""
        who = self._person()
        if who and (who in self.me.entities or not self.task["zone"]):
            self.following = who
            self._follow(now)
        else:
            self._wander(70)
