"""How well an AI player plays its job, and how it gets better at it.

Every job has more than its weapon: the abilities and the spells below, used when a good player would.
After the fights they look back. Whoever made the same mistake more than once hears about it from a teammate,
the way friends tease each other, and takes it to heart: the habit behind the mistake changes a little and is kept
in the player's .memory file, for each job. Getting better at it is noticed too. People are never judged, only AI players.
"""
import logging
import math
import random
import time
from collections import Counter, deque

from .nav import apart, distance

log = logging.getLogger("training")
ENGAGED, HEALING = 1, 33
WAR, MNK, WHM, BLM, RDM, THF = range(1, 7)
# name: (number, job, level, seconds until it can be used again), from the server's abilities.yaml
ABILITIES = {
    "berserk": (31, WAR, 15, 300), "defender": (33, WAR, 25, 180), "warcry": (32, WAR, 35, 300), "aggressor": (34, WAR, 45, 300),
    "boost": (39, MNK, 5, 60), "dodge": (37, MNK, 15, 120), "focus": (36, MNK, 25, 120), "chakra": (38, MNK, 35, 180),
    "divine seal": (74, WHM, 15, 600), "elemental seal": (75, BLM, 15, 600),
    "steal": (41, THF, 5, 300), "sneak attack": (44, THF, 15, 60), "flee": (42, THF, 25, 300)}
ON_MONSTER = {"steal"}
BETWEEN = 2.5                   # seconds between two abilities
LASTS = {"guard": 1700, "guard all": 1700, "regen": 70, "enchant": 170, "sleep": 45}
DIA, BIO = 23, 230

# What it has learned: how it starts, the least and the most
HABITS = {
    "cure at": (75, 65, 88),    # health in percent below which a healer cures
    "patience": (3, 1, 14),     # seconds of a fight before it starts to do real damage
    "save provoke": (0, 0, 1),  # keep Provoke for when the monster turns to someone else
    "room": (0, 0, 14),         # yalms a monster has to be away from others to be pulled
    "save magic": (0, 0, 25)}   # percent of magic it keeps back

# mistake: (habit, change, what a teammate says about it, the same in plain words)
SLIPS = {
    "hate": ("patience", 2, "{who} keeps starting too early, so the monster goes for {who} and not for the tank. Tease {who} about it, and say to give the tank a few seconds first",
             "{who}, let the tank hit it first, it keeps running after you lol"),
    "lost hate": ("save provoke", 1, "The monster keeps running past the tank {who} to the others. Tease {who} about it, and say to save Provoke for when it turns around",
                  "{who}, save your provoke for when it runs at us, you're supposed to be the tank lol"),
    "let fall": ("cure at", 4, "Someone got knocked out while the healer {who} still had magic left. Tease {who} about it, and say to cure earlier",
                 "{who}, you still had mp left! cure a bit earlier next time ok"),
    "dry": ("cure at", -3, "The healer {who} ran out of magic in the middle of a fight. Tease {who} about it, and say to save some and not to cure every scratch",
            "{who}, out of mp again? don't cure every scratch lol"),
    "crowd": ("room", 3, "{who} pulled a monster and its friends came along. Tease {who} about it, and say to pick one that stands alone",
              "{who}, one at a time please, not the whole family lol"),
    "wasteful": ("save magic", 5, "{who} had no magic left when it was needed. Tease {who} about it, and say to keep a little back",
                 "{who}, keep some mp for the end of the fight"),
    "late": (None, 0, "Everyone has been standing around waiting for {who}. Tease {who} about being slow",
             "{who}, hurry up, we're growing roots here")}
BETTER = {
    "hate": "lets the tank go first now", "lost hate": "keeps the monsters on the tank now", "let fall": "cures in time now", "dry": "makes the magic last now",
    "crowd": "pulls them one by one now", "wasteful": "saves some magic now", "late": "keeps up now"}
REMEMBER = 10 * 60              # seconds a mistake counts
OFTEN = {"let fall": 1, "late": 2, "crowd": 2, "dry": 2}     # so often before anyone says something, 3 if it isn't here
ADVICE = (100, 220)             # seconds between two remarks, twice that with a person in the party
AGAIN = 15 * 60                 # not about the same thing for this long


def facing(direction):
    """The way someone looks, as (x, z). The game counts 256 steps clockwise from +x."""
    angle = direction * math.pi / 128
    return math.cos(angle), -math.sin(angle)


def is_behind(mine, mob_pos, mob_dir):
    """Is this place in the quarter behind the monster? That is where Sneak Attack works."""
    far = distance(mine, mob_pos)
    x, z = facing(mob_dir)
    return far > 0.1 and ((mine[0] - mob_pos[0]) * x + (mine[2] - mob_pos[2]) * z) / far < -0.8


def worst(slips, told, now):
    """(who, what) to talk about next, or None. `slips`: [(when, who, what)], told: {(who, what): when}."""
    count = Counter((who, what) for when, who, what in slips if now - when < REMEMBER)
    ripe = [(n / OFTEN.get(what, 3), who, what) for (who, what), n in count.items()
            if n >= OFTEN.get(what, 3) and now - told.get((who, what), -9e9) > AGAIN]
    return max(ripe)[1:] if ripe else None


class Training:
    """The part of Player that plays its job well, and learns."""

    next_ability = next_review = 0.0
    used, buffed = {}, {}               # ability -> when it is ready again; (kind of spell, who) -> until when it lasts
    blamed = frozenset()                # monsters of this fight that something was noted about
    sneaking = None                     # the monster it walks around

    # ---- habits ----

    def _habit(self, name):
        start, least, most = HABITS[name]
        return min(max(self.memory.get("habits", {}).get(str(self.me.job), {}).get(name, start), least), most)

    def _change_habit(self, name, by):
        start, least, most = HABITS[name]
        habits = {job: dict(h) for job, h in self.memory.get("habits", {}).items()}
        mine = habits.setdefault(str(self.me.job), {})
        before = mine.get(name, start)
        mine[name] = min(max(before + by, least), most)
        if mine[name] != before:
            log.info("learned: %s is %g now, was %g", name, mine[name], before)
            self._keep("habits", habits)

    # ---- abilities ----

    def _can(self, name, now):
        number, job, level, _ = ABILITIES[name]
        me = self.me
        has = me.job == job and me.level >= level or me.support == job and me.jobs_unlocked & 1 and me.level // 2 >= level
        return has and now >= self.used.get(name, 0) and now >= self.next_ability

    def _use(self, now, name, mob=None):
        number, _, _, again = ABILITIES[name]
        self.action(0x09, mob if name in ON_MONSTER else self.me, number)
        self.used = self.used | {name: now + again + 1}
        self.next_ability = now + BETWEEN
        log.info("using %s", name)
        return True

    def _abilities(self, now, mob, away):
        """One ability, if this is the moment for it. True if it used one."""
        me = self.me
        if me.status != ENGAGED or now < self.next_ability or now < self.casting_until:
            return False
        tank, on_me = self._role() == "tank" and bool(me.party_others), self.foe_on.get(mob.id) == me.id
        long_fight = mob.hpp > 40
        moments = (
            ("chakra", me.hpp < 60),
            ("defender", tank and on_me and me.hpp < 55 and long_fight),
            ("dodge", on_me and me.hpp < 75 and long_fight),
            ("steal", away < 3 and mob.hpp > 30 and len(me.items) < 28),
            ("warcry", away < 4 and long_fight),
            ("berserk", not tank and not on_me and me.hpp > 60 and mob.hpp > 50 and away < 4 and now - self.fight_started > self._habit("patience")),
            ("aggressor", not tank and not on_me and mob.hpp > 50 and away < 4),
            ("focus", away < 4 and mob.hpp > 50),
            ("boost", away < 4 and me.tp >= 700 and mob.hpp > 20))      # right before the weapon skill
        for name, good in moments:
            if good and self._can(name, now):
                return self._use(now, name, mob)
        return False

    def _sneak(self, now, mob, away):
        """A thief goes behind the monster for Sneak Attack while someone else has its attention. True while on the way."""
        me = self.me
        if me.status != ENGAGED or self.foe_on.get(mob.id, me.id) == me.id or mob.hpp < 25 or not self._can("sneak attack", now):
            self.sneaking = None
            return False
        if is_behind(me.pos, mob.pos, mob.dir):
            self.sneaking = None
            return away < 3 and self._use(now, "sneak attack")
        if not self.sneaking or self.sneaking[0] != mob.id:
            self.sneaking = (mob.id, now)
        if now - self.sneaking[1] > 6:          # it keeps turning, or there is a wall
            self.used, self.sneaking = self.used | {"sneak attack": now + 20}, None
            return False
        x, z = facing(mob.dir)
        spot = (mob.pos[0] - x * 1.8, mob.pos[1], mob.pos[2] - z * 1.8)
        route = self.nav.walk(me.pos, spot) if self.nav else []
        if not route or apart(route[-1], spot) > 1:
            self.used = self.used | {"sneak attack": now + 20}
            return False
        self.path = route[1:]
        return bool(self.path)

    def _after_me(self):
        """Is a monster after this player?"""
        return any(self.foe_on.get(f.id) == self.me.id for f in self._foes(time.monotonic()))

    def _chased(self):
        """Is one after it, while there is a tank here to take it back?"""
        tank = self._roles()["tank"]
        if tank in (None, self.name) or not any(m.name == tank for m, _ in self._company_here(30)):
            return False
        return self._after_me()

    def _to_provoke(self, mob, away):
        """The monster to use Provoke on now, or None: first one that is after someone else in the party.
        A tank that has learned it keeps Provoke for that."""
        me = self.me
        others = {m.id for m in me.party_others}
        loose = [f for f in self._foes(time.monotonic()) if self.foe_on.get(f.id) in others and distance(f.pos, me.pos) < 14] if self._role() == "tank" else []
        if loose:
            return min(loose, key=lambda f: (f.id != mob.id, distance(f.pos, me.pos)))
        return mob if away < 14 and not (self._habit("save provoke") and self.foe_on.get(mob.id) == me.id) else None

    # ---- spells ----

    def _known(self, kind, now):
        """Its spells of a kind that it can cast now, [(number, spell)], the cheapest first."""
        me = self.me
        found = [(k, s) for k, s in self.shops["spells"].items() if s["kind"] == kind and k in me.spells and me.mp >= s["mp"]
                 and s["jobs"].get(me.job, 99) <= me.level and now >= self.recast.get(k, 0)]
        return sorted(found, key=lambda f: f[1]["mp"])

    def _company_here(self, reach):
        me = self.me
        return [(m, me.entities[m.id]) for m in me.party_others if m.id in me.entities and m.hpp > 0 and distance(me.entities[m.id].pos, me.pos) < reach]

    def _support_spell(self, now, mob):
        """(spell, target, name to remember it by) for what keeps the party safe, or None."""
        me = self.me
        if me.mpp < 45 or not any(self._known(kind, now) for kind in ("guard all", "guard", "regen", "enchant")):
            return None
        lasting = lambda key: self.buffed.get(key, 0) > now
        here = self._company_here(18)
        tank = self._roles()["tank"]
        if not mob:
            if self.path or not self.nav_zone or not self.world.monsters(self.nav_zone):
                return None             # on the way somewhere, or in town
            for spell, s in self._known("guard all", now):
                if any(not lasting((s["name"][:5], m.id)) for m, _ in here):
                    return spell, me, [(s["name"][:5], m.id) for m, _ in here] + [(s["name"][:5], me.id)]
            for spell, s in self._known("guard", now):
                # The tank first, then whoever else is here
                order = sorted([m for m, _ in here] + [me], key=lambda m: m.name != tank)
                who = next((m for m in order if not lasting((s["name"][:5], m.id))), None)
                if who:
                    return spell, who, [(s["name"][:5], who.id)]
            return None
        for spell, _ in self._known("regen", now):
            who = next((m for m, _ in here if m.name == tank and m.hpp < 85 and not lasting(("regen", m.id))), None)
            if who and mob.hpp > 40:
                return spell, who, [("regen", who.id)]
        if me.status == ENGAGED and mob.hpp > 60 and not lasting(("enchant", me.id)):
            for spell, _ in self._known("enchant", now):
                return spell, me, [("enchant", me.id)]
        return None

    def _sleep_spell(self, now, mob):
        """(spell, monster) to put the second monster to sleep while the party fights the first, or None."""
        if not mob or not self.me.party_others:
            return None
        spare = [f for f in self._foes(now) if f.id != mob.id and f.hpp == 100 and self.buffed.get(("sleep", f.id), 0) < now and distance(f.pos, self.me.pos) < 18]
        spells = self._known("sleep", now) if spare else []
        return (spells[0][0], spare[0]) if spells else None

    def _useful(self, weaken):
        """Of the spells that weaken a monster, those that don't undo a better one: Bio takes away Dia."""
        others = {m.job for m in self.me.party_others}
        return [k for k in weaken if k != BIO or DIA not in self.me.spells and not others & {WHM, RDM}]

    def _may_nuke(self, now, mob):
        """Real damage waits until the tank has the monster, and stops while the monster is after the caster."""
        me = self.me
        if not me.party_others or not self._roles()["tank"] or self._roles()["tank"] == self.name:
            return True
        if self._chased():
            return False                # even a nearly beaten one: the next spell only makes it angrier
        return now - self.fight_started > self._habit("patience") and me.mpp > self._habit("save magic")

    # ---- looking back ----

    def _slip(self, now, who, what):
        """An AI player of its team did something that a good player wouldn't."""
        if self.team and len(self.team) > 1 and any(p.name == who for p in self.team):
            self.crew.slips.append((now, who, what))
            log.info("noticed: %s, %s", who, what)

    def _hit_by(self, now, mob):
        """A monster goes for this player now. Is that how it should be?"""
        if not self.team or len(self.me.party) < 3 or mob.id in self.blamed or mob.hpp > 97 or self.pull:
            return
        roles = self._roles()
        tank = next((p for p in self.team if p.name == roles["tank"] and p.me), None)
        if not tank or tank is self or tank.me.dead or tank.me.status != ENGAGED or not tank.target or tank.target.id != mob.id:
            return
        self.blamed = self.blamed | {mob.id}
        self._slip(now, *((tank.name, "lost hate") if roles["healer"] == self.name else (self.name, "hate")))

    def _look_at_fall(self, now):
        """It was knocked out in a party: could someone have done better?"""
        if not self.team or len(self.me.party) < 3:
            return
        roles = self._roles()
        healer = next((p for p in self.team if p.name == roles["healer"] and p is not self and p.me and not p.me.dead), None)
        if len(self._foes(now)) > 1 and roles["puller"]:
            self._slip(now, roles["puller"], "crowd")
        elif healer and healer.me.id in self.me.entities and distance(healer.me.pos, self.me.pos) < 20:
            self._slip(now, healer.name, "let fall" if healer.me.mpp > 25 else "dry")

    def _look_at_magic(self, now):
        """Once a fight: is its magic gone while the monster is far from beaten?"""
        mob, me = self.target, self.me
        if mob and me.mp_max > 30 and me.mpp < 8 and mob.hpp > 40 and mob.id not in self.blamed and me.job in (WHM, BLM, RDM):
            self.blamed = self.blamed | {mob.id}
            self._slip(now, self.name, "dry" if self._role() == "healer" else "wasteful")

    def _review(self, now):
        """The leader's job, between two fights: has someone tell a teammate what goes wrong, or that it goes better now."""
        crew = self.crew
        if not self.team or self.leader is not self or now < self.next_review or len(self.me.party) < 3 or self.target or self._foes(now) or crew.trip:
            return
        self.next_review = now + 10
        while crew.slips and now - crew.slips[0][0] > REMEMBER:
            crew.slips.popleft()
        if now < crew.next_advice:
            return
        team = {p.name: p for p in self._team() if not p.me.dead}
        found = worst([s for s in crew.slips if s[1] in team], crew.told_off, now)
        if found:
            who, what = found
            others = [p for n, p in team.items() if n != who]
            if not others:
                return
            crew.told_off[found] = now
            crew.next_advice = now + random.uniform(*ADVICE) * (2 if crew.company else 1)
            habit, change, meaning, plain = SLIPS[what]
            speaker = random.choice(others)
            speaker._say_to_party(now, meaning.format(who=who) + ". Be playful and kind like a good friend, never mean.", (who,), turns=2, fallback=plain.format(who=who), urgency=1)
            team[who]._take_to_heart(speaker.name, what, plain.format(who="you").removeprefix("you, "))
            return
        for (who, what), when in list(crew.told_off.items()):
            if who in team and now - when > REMEMBER / 2 and (who, what) not in crew.praised and crew.wins > 2 and not any(s[1:] == (who, what) for s in crew.slips if s[0] > when + 60):
                crew.praised[who, what] = now
                crew.next_advice = now + random.uniform(*ADVICE) * (2 if crew.company else 1)
                others = [p for n, p in team.items() if n != who]
                if others:
                    random.choice(others)._say_to_party(now, f"{who} got better: {who} {BETTER[what]}. Tell {who} so, with a wink about how it was before.", (who,), turns=1,
                                                        fallback=f"nice one {who}, much better than before!", urgency=1)
                return
            if now - when > AGAIN:
                crew.told_off.pop((who, what))
                crew.praised.pop((who, what), None)
                return

    def _take_to_heart(self, teacher, what, plain):
        habit, change, _, _ = SLIPS[what]
        log.info("%s says it should do better: %s", teacher, what)
        self._remember(f"{teacher} teased you: {plain}")
        if habit:
            self._change_habit(habit, change)

    # ---- what does it need? ----

    def _priorities(self):
        """[(how much it matters, what it needs in words, which of the party's plans helps)], the most important first."""
        me, found, shops = self.me, [], self.shops
        wants = self._wants()
        if wants:
            worth, item, kind = wants[0]
            price, name = shops["sold"][item], shops["names"].get(item, "something")
            use = f", a spell your job should have" if kind == "scroll" else ""
            if price > me.gil:
                found.append((3 + min(worth, 8), f"{price - me.gil} more gil for a {name}{use}", "farm"))
            elif worth >= 1:
                found.append((2 + min(worth, 8), f"a trip to town to buy a {name}{use}, which you can pay for", None))
        elif me.gil < 200:
            found.append((3, "gil, you are nearly broke", "farm"))
        levels = [p.me.level for p in self.team if p.me and p.me.level] if self.team else []
        if levels and me.level < max(levels) - 1:
            found.append((6, f"experience, because you are {max(levels) - me.level} levels behind", "level"))
        elif me.exp_next and me.exp > me.exp_next * 0.7:
            found.append((5, f"a few more fights: only {me.exp_next - me.exp} experience to level {me.level + 1}", "level"))
        if self.falls >= 2 or self.counts["deaths"] and self.crew.wins < 0:
            found.append((7, "easier monsters for a while, you keep getting knocked out", "level"))
        return sorted(found, key=lambda f: -f[0])

    def _best_option(self, options):
        """What helps it most, for when the model has no opinion."""
        return next((plan for _, _, plan in self._priorities() if plan in options), "level")
