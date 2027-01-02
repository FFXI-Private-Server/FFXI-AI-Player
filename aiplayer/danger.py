"""When a monster goes for someone in the party: everyone nearby fights it, or they all run for the way out.

Nobody votes on this, there is no time. A person in the party has the last word: "run" and "fight" are done at once.
"""
import logging
import re
import struct

from .nav import distance

log = logging.getLogger("danger")

ENGAGED, HEALING = 1, 33
FORGET = 10             # seconds after a monster's last move against the party
HELP_REACH, NEARBY = 35, 60
PER_LEVEL = 1.45        # how much stronger a monster or player gets with each level
MARGIN = 1.3            # what one healthy player can take on, in monsters of its own level
TOGETHER = 0.15         # each further player makes the whole party this much stronger: one tanks, one heals. Each further monster does the same for them
LONGEST_RUN, BREATHER = 180, 20
DRIVEN_LATELY, REGROUP, PARTY = 600, 60, 4
RUN = re.compile(r"^\W*((ok|everyone|everybody|guys|all|please|just|quick|lets|let'?s|we (should|need to|have to|gotta))\W+)*"
                 r"(run|flee|retreat|escape|zone|get out|get away)\b(?!\s+(to|into|around|back)\b)", re.I)
STAND = re.compile(r"\b(don'?t|do not|stop|no) (run|running|flee)|\b(fight|attack|kill|stand|help)\b", re.I)
NOT = re.compile(r"\b(don'?t|do not|not|never|no|can'?t|stop)\b", re.I)


def told(text):
    """"run" or "fight" if a person says so while monsters are on the party, else None."""
    if "?" in text or len(text.split()) > 8:
        return None
    if RUN.search(text):
        return "run"
    found = STAND.search(text)
    if found and (found[1] or not NOT.search(text)):
        return "fight"
    return "run" if found and re.search(r"\b(don'?t|do not|can'?t|stop) (fight|attack|kill)", text, re.I) else None


def too_dangerous(party, foes):
    """`party` is [(level, health)], `foes` is [(level, health, notorious)], health in percent. What attacks them they fight,
    unless they can't reasonably win: six healthy players take on one monster up to seven levels above them."""
    party = [(level, health) for level, health in party if health > 0]
    if not party or not foes:
        return False
    base = max(level for level, _ in party)
    # Someone who is nearly down still counts for the others, but alone there is nobody to finish the fight
    least = 0.4 if len(party) > 1 else 0.0
    ours = MARGIN * (1 + TOGETHER * (len(party) - 1)) * sum(PER_LEVEL ** (level - base) * (least + (1 - least) * health / 100) for level, health in party)
    theirs = (1 + TOGETHER * (len(foes) - 1)) * sum(PER_LEVEL ** (level - base) * max(health, 20) / 100 * (2 if notorious else 1) for level, health, notorious in foes)
    return theirs > ours


class Danger:
    """The part of Player that looks after the party when it is attacked."""

    driven = []                         # when it had to flee out of a zone, lately
    told_stuck = -9999.0
    flight = None                       # {"zone", "line", "since", "quiet"}: running away
    bound = None                        # who told it with !ai bind not to move
    next_look = stand_until = breath_until = 0.0

    def _driven_out(self, now):
        """It fled into another zone. If that keeps happening, going back one by one never works: they heal, and go back together."""
        self.driven = [t for t in self.driven if now - t < DRIVEN_LATELY] + [now]
        if len(self.driven) < 2:
            return
        fellows = [p for p in self.crew.players if p is self or p.me and p.me.zone == self.me.zone and p.me.id in self.me.party and not p.me.dead]
        for p in fellows:
            p.breath_until, p.rest_until, p.moving_on = now + REGROUP, now + REGROUP, 0.0
        log.info("driven out %d times: heals, and goes back with %d others", len(self.driven), len(fellows) - 1)
        person = self._boss() or next((m for m in self.me.party_others if m.name and m.name not in self.c["ai_names"]), None)
        if person and all(now - p.told_stuck > DRIVEN_LATELY / 2 for p in fellows):
            self.told_stuck = now
            self.outbox.append((now + 1, PARTY, None, f"{person.name}, we keep getting chased out on the way to you. type !ai bring and we're with you right away. if not, we heal up and try again together"))

    def _bind(self, person):
        self.bound, self.path = person, []
        if person and self.pull:
            self.pull = None
        log.info("stays right here until it is told otherwise" if person else "may move again")

    def _still_bound(self):
        """Only while the one who said so is in the party and in this zone: they couldn't let it go from elsewhere."""
        if self.bound:
            m = self.me.party.get(self.bound)
            if not m or m.zone and m.zone != self.me.zone:
                self._bind(None)

    def _is_monster(self, entity):
        zone = self.nav_zone
        return bool(zone and not entity.player and (entity.id in self.world.monsters(zone) or entity.id in self.world.spawn_levels(zone) or entity.id in self.world.notorious(zone)))

    def _attacked(self, now, actor, target):
        """Something was done to someone. Remembers it if that was a monster going for this player or its party."""
        mob = self.me.entities.get(actor)
        if mob and (target == self.me.id or target in self.me.party) and self._is_monster(mob):
            self.foes[actor], self.foe_on[actor] = now, target

    def _foes(self, now):
        entities = self.me.entities
        self.foes = {k: t for k, t in self.foes.items() if now - t < FORGET and k in entities and entities[k].hpp > 0}
        return [entities[k] for k in self.foes]

    def _fellows(self):
        """The AI players in the same party who are close enough to act together, itself included."""
        me = self.me
        return [p for p in self.crew.players if p is self or p.me and p.me.id in me.party and p.nav_zone == self.nav_zone and not p.me.dead and distance(p.me.pos, me.pos) < NEARBY]

    def _people_fighting(self):
        """People in the party who are fighting right here. They aren't left behind."""
        me = self.me
        return [m.name for m in me.party_others if m.name not in self.c["ai_names"] and m.id in me.entities
                and me.entities[m.id].status == ENGAGED and distance(me.entities[m.id].pos, me.pos) < NEARBY]

    def _foe_level(self, foe):
        nm = self.world.notorious(self.nav_zone).get(foe.id)
        level = self.checked.get(foe.id, (0, 0, 0))[1] or (nm and nm["level"]) or self.world.spawn_levels(self.nav_zone).get(foe.id, 0) + 0.5
        return level if level >= 1 else self.me.level

    def _losing(self, foes):
        me, here = self.me, self.me.entities
        party = [(me.level, me.hpp)] + [(m.level or me.level, m.hpp) for m in me.party_others if m.id in here and distance(here[m.id].pos, me.pos) < 40]
        chosen = (self.crew.activity or {}).get("nm")       # they voted to fight that one, and knew what it is
        notorious = self.world.notorious(self.nav_zone)
        return too_dangerous(party, [(self._foe_level(f), f.hpp, f.id in notorious and not (chosen and chosen["id"] == f.id)) for f in foes])

    def _in_danger(self, now, dt):
        """Joins the fight when the party is attacked, or runs. True while running."""
        if self.flight and self.bound:
            self.flight = None          # a person told it to stay right there
        if self.flight:
            if self._can("flee", now):
                self._use(now, "flee")
            return self._run(now, dt)
        foes = [f for f in self._foes(now) if not self._hold(now, f)]
        if not foes:
            return False
        if now > self.next_look:
            self.next_look = now + 1
            if now > self.stand_until and not self._people_fighting() and self._losing(foes):
                if self._boss_here():
                    self._ask_to_run(now, foes)         # and fights on until they say so
                elif self._start_running(now, foes):
                    return self._run(now, dt)
        fresh = self.target and self.target.id not in self.foes and self.target.hpp == 100 and self.me.status != ENGAGED
        if not self.target or fresh:
            near = [f for f in foes if distance(f.pos, self.me.pos) < HELP_REACH and self.hands_off.get(f.id, 0) < now]
            if near:
                self._engage(now, min(near, key=lambda f: distance(f.pos, self.me.pos)), "it attacked us")
        return False

    def _ask_to_run(self, now, foes):
        names = " and the ".join(sorted({self._monster(f.id) for f in foes}))

        def run(now):
            self.stand_until = 0.0
            if not self.flight:
                self._start_running(now, self._foes(now))

        def stand(now):
            for p in self._fellows():
                p.stand_until = now + 120
            self._say_to_party(now, f"You wanted to run from the {names}, but the leader said no. You stay and fight. Grumble about it for a moment, playfully, like a friend.", (), fallback="ok ok, staying. if we die its on you lol", urgency=0)
        self._ask_boss(now, "running", 90, f"the {names} may be too strong for you all. Should you run, or keep fighting?", (), f"that {names} is tough. run or keep fighting?", run, stand)

    def _way_to_run(self, foes):
        """The nearest exit, rather not past the monsters."""
        best = None
        for line in self.world.exits[self.nav_zone]:
            path = self.nav.path(self.me.pos, line[1])
            if not path or distance(path[-1], line[1]) > 6:
                continue
            far = sum(distance(a, b) for a, b in zip(path, path[1:]))
            if any(distance(at, f.pos) < 6 for at in path[1:] for f in foes):
                far += 80
            if best is None or far < best[0]:
                best = far, line
        return best and best[1]

    def _start_running(self, now, foes):
        """Takes everyone nearby along. False if there is no way out."""
        line = self._way_to_run(foes)
        if not line:
            log.info("can't win this, but there is no way out")
            self.stand_until = now + 30
            return False
        fellows = self._fellows()
        for p in fellows:
            p.flight = {"zone": self.nav_zone, "line": line, "since": now, "quiet": now}
        names = sorted({self._monster(f.id) for f in foes})
        there = self.world.title(line[2])
        log.info("running from %s to %s, with %d others", ", ".join(names), there, len(fellows) - 1)
        if self.me.party_others:
            self._say_to_party(now, f"The {' and the '.join(names)} will kill us. Run to {there}, now!", (there,), urgency=0)
        return True

    def _run(self, now, dt):
        me, f = self.me, self.flight
        chased = self._foes(now) or [e for e in me.entities.values() if e.status == ENGAGED and e.hpp > 0 and e.claim in (0, me.id, *me.party)
                                     and distance(e.pos, me.pos) < 20 and self._is_monster(e)]
        if chased:
            f["quiet"] = now
        if self.nav_zone != f["zone"] or now - f["since"] > LONGEST_RUN or now - f["quiet"] > FORGET and not f.get("leave"):
            log.info("got away")
            self.flight, self.path, self.breath_until = None, [], now + BREATHER / 2
            return False
        if self.target:
            self.target, self.path = None, []
        self.resting = False
        if now < self.casting_until:
            return True                 # first the spell, then it runs
        if me.status in (ENGAGED, HEALING):
            if now - f.get("asked", 0) > 1.5:
                f["asked"] = now
                if me.status == ENGAGED:
                    self.action(0x04, me)
                else:
                    self.send(0x0E8, struct.pack("<I", 2))
            if me.status == HEALING:
                return True             # it has to stand up first
        tag, spot, to = f["line"]
        if distance(me.pos, spot) < 6:
            log.info("escaping into %s", to.replace("_", " "))
            self.send(0x05E, tag.encode() + struct.pack("<3fHBB", *me.pos, me.index, 0, 0))
            self.leaving_at = now
            return True
        if not f.get("path"):
            f["path"] = True
            self.path = []
        if not self.path and not self._go(spot):
            self.flight, self.stand_until = None, now + 30
            return False
        self._walk(dt)
        return True

    def _hears_danger(self, now, channel, sender, text):
        """A person in the party says to run or to fight while monsters are on them. True if that is all there is to do."""
        if not self.nav_zone or sender not in [m.name for m in self.me.party_others] or not (self.flight or self._foes(now)):
            return False
        boss = self._boss()
        if boss and boss.name != sender:
            return False                # the leader decides
        order = told(text)
        if order == "fight":
            log.info("%s says to fight", sender)
            self.stand_until = now + 120
            if self.flight:
                self.flight, self.path = None, []
        elif order == "run":
            log.info("%s says to run", sender)
            self.stand_until = 0.0
            if not self.flight:
                self._start_running(now, self._foes(now))
            if self.flight and re.search(r"\bzone\b", text, re.I):
                self.flight["leave"] = True         # not just away: out of here
            return True
        return False
