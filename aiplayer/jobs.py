"""Which job each AI player is on.

A party levels all six starting jobs one after another. When everyone is at the goal level, all of them
move on to the next job together. They start with six different jobs; in later rounds one job may be there
twice, never more, and there is always a warrior and a white mage. Which round they are in follows from
the levels the server reports, so nothing has to be remembered.

With a person it is different: they hear which jobs there are, and pick one. Then any mix is fine.

Jobs are changed the way everyone does it: in the Mog House, or at the Nomad Moogle in some towns.
"""
import logging
import random
import re
import struct
import time

from .intent import WHAT_IF
from .nav import distance

log = logging.getLogger("jobs")
PARTY = 4
NAMES = "none warrior monk white-mage black-mage red-mage thief paladin dark-knight beastmaster bard ranger samurai ninja dragoon summoner blue-mage corsair puppetmaster dancer scholar".split()
STARTING = range(1, 7)
DAMAGE = {2, 4, 5, 6}                               # a party can do with two of one of these, and none of another
SUPPORT = {1: 2, 2: 1, 3: 4, 4: 3, 5: 3, 6: 1}      # what goes well with each job
MOG_EXIT = b"zmrq"
CHANGE_JOB, ZONE_LINE = 0x100, 0x05E
RETRY = 10 * 60
OFFER_LASTS = 180

WORDS = {1: "war|warrior|tank", 2: "mnk|monk", 3: "whm|white ?mage|healer", 4: "blm|black ?mage|nuker", 5: "rdm|red ?mage", 6: "thf|thief", 7: "pld|paladin", 8: "drk|dark ?knight",
         9: "bst|beastmaster", 10: "brd|bard", 11: "rng|ranger", 12: "sam|samurai", 13: "nin|ninja", 14: "drg|dragoon", 15: "smn|summoner", 16: "blu|blue ?mage", 17: "cor|corsair", 18: "pup|puppetmaster"}
ANY = "|".join(WORDS.values())
SWITCH = re.compile(rf"\b(?:switch|change|swap)\b.*?\b({ANY})\b|\b(?:go|come|be|play|lvl|level|use|bring|as|on)\s+(?:(?:on|as|to|a|an|your|ur|the)\s+)*({ANY})\b", re.I)
ASKS = re.compile(rf"\b(what|which|any|other|another|different|have|got|all)\b.*\bjobs?\b|\b(do|can|could) (you|u) (have|play|got|be)\b.*\b({ANY})\b|\b(change|switch|swap) (your |ur )?jobs?\b|"
                  rf"\b(you|u) (have|got) (a |an |any )?({ANY})\b", re.I)
LEVELS = re.compile(r"\b(what|which|all|list|tell)\b.*\b(your|ur)\b.*\b(levels|lvls)\b", re.I)
OF_LEVEL = re.compile(r"\b(?:change|switch|swap|go|be|come|use|play|get)\b.{0,25}\bl(?:v|vl|evel|evle|evl|vel)\.? ?(\d{1,2})\b(?! ?(?:zone|area|mob|monster|camp|spell|yag|gob|orc))", re.I)
NOT = re.compile(r"\b(don'?t|do not|never|not)\b", re.I)


def next_job(first, turn):
    """The job a player has in each round, if nobody swaps. Players who start on different jobs never end up on the same one."""
    return (first - 1 + turn) % 6 + 1


def swaps_of(name):
    """What makes one party different from the next: {first job: (round, round)}, two players who take two of their jobs the
    other way round. In those rounds one job is there twice. `name` is any word that stays the same for the party."""
    able = [(first, a, b) for first in STARTING for a in range(1, 6) for b in range(a + 1, 6) if {next_job(first, a), next_job(first, b)} <= DAMAGE]
    pairs = [(p, q) for p in able for q in able if p < q and p[0] != q[0] and not {*p[1:]} & {*q[1:]}]
    return {first: (a, b) for first, a, b in random.Random(name).choice(pairs)}


def round_job(first, turn, jobs, goal, swaps):
    """The job of a player in this round, with the swap if there is one."""
    pair = swaps.get(first, ())
    if turn not in pair:
        return next_job(first, turn)
    early, late = (next_job(first, t) for t in pair)
    if min(jobs.get(early, 1), goal) > min(jobs.get(late, 1), goal):
        return next_job(first, turn)            # it has begun the usual way round
    return late if turn == pair[0] else early


def job_named(text):
    return next((job for job, words in WORDS.items() if re.fullmatch(words, text.strip(), re.I)), None)


def job_pick(text, offered=False):
    """The job a person tells it to change to, or None. `offered`: it has just listed its jobs, so the name alone will do."""
    if NOT.search(text) or WHAT_IF.search(text):
        return None
    found = SWITCH.search(text)
    if found:
        return job_named(found[1] or found[2])
    if offered and "?" not in text and len(text.split()) <= 8:
        named = {job_named(w) for w in re.findall(rf"\b(?:{ANY})\b", text, re.I)}
        return named.pop() if len(named) == 1 else None
    return None


def level_pick(text):
    """The level of the job it should change to: "change to a level 1 job". None if they didn't say that."""
    found = None if NOT.search(text) else OF_LEVEL.search(text)
    return int(found[1]) if found else None


def asks_jobs(text):
    """"what other jobs do you have?", "do you have whm?" """
    return bool(ASKS.search(text) or LEVELS.search(text)) and not re.search(r"\bgood job\b", text, re.I)


def turn_of(levels, goal, swaps={}):
    """(round, everything done?) for [(first job, {job: level})] of the whole party."""
    for turn in range(6):
        if any(jobs.get(round_job(first, turn, jobs, goal, swaps), 1) < goal for first, jobs in levels):
            return turn, False
    return 0, True


class Jobs:
    """The part of Player that knows its jobs and changes them."""

    told_by = None                      # the person in the party who did, if it wasn't the owner
    told_job = None                     # what the server owner told it to be
    job_place = None                    # where it is going to change: {"zone", "tag", "pos"}
    job_tries, job_later = 0, 0.0
    jobs_offered = {}                   # person -> when they heard which jobs there are

    # ---- which one? ----

    def _planned_job(self):
        me = self.me
        if self.helping:
            return self.helping.get("job") or me.job
        company = self.team and self.crew.company
        if self.told_job and (company or me.jobs.get(self.told_job, 1) < self.c["goal_level"]):
            return self.told_job
        if company:
            return me.job               # no new round while a person is with them
        turn = self.crew.turn[0] if self.team else None
        return me.job if turn is None or not self.c.get("job") else round_job(self.c["job"], turn, me.jobs, self.c["goal_level"], self.crew.swaps)

    def _planned_support(self):
        """Its support job, once it has done the quest for that."""
        me = self.me
        if not me.jobs_unlocked & 1:
            return 0
        support = SUPPORT.get(self._planned_job(), 0)
        return support if me.jobs_unlocked >> support & 1 else 0

    def _job_due(self):
        me = self.me
        if not me or not me.job or not me.jobs or time.monotonic() < self.job_later or (self.helping and not self.helping["joined"]):
            return False
        if self.team and self.crew.company and not self.told_job or self.helping and self.helping["joined"] and not self.helping.get("job"):
            return False                # with a person it only goes to change when they say so
        support = self._planned_support()
        return self._planned_job() != me.job or bool(support and support != me.support)

    # ---- where? ----

    def _find_moogle(self, home=True):
        """The nearest place to change jobs. The party does it at home, where new level 1 characters are safe."""
        best = None
        for slug, places in self.world.moogles.items():
            if (home and (slug not in self.c["zones"] or not places[0][0])) or slug not in self.world.reach(self.c["home"]):
                continue
            way = self.world.way(self.nav_zone, slug, self.me.pos) if self.nav_zone else None
            if way is None:
                continue
            # A zone full of monsters far above its level is worth a detour
            risky = sum(self.world.levels(line[2])[0] > self.me.level + 4 for line in way)
            if best is None or (len(way) + 5 * risky) < best[0]:
                best = (len(way) + 5 * risky, len(way), dict(zone=slug, tag=places[0][0], pos=places[0][1]))
        return best and best[1:]

    # ---- doing it ----

    def _lead_jobs(self, now):
        """The leader's job: takes the party home when it is time for new jobs. True while busy with that."""
        crew = self.crew
        due = [p for p in self._team() if p._job_due()]
        if crew.company and not crew.moogle:
            return False
        if not crew.moogle:
            if len(due) < 2 and self not in due:
                return False            # one alone does it by itself
            found = self._find_moogle()
            if not found:
                return False
            crew.moogle, crew.moogle_since = found[1], now
            jobs = ", ".join(f"{p.name} {NAMES[p._planned_job()].replace('-', ' ')}" for p in crew.players if p.free and p._job_due())
            if crew.turn[1] and any(p._planned_job() != p.me.job for p in due):
                log.info("all six jobs are done: %s", jobs)
                self._say_to_party(now, f"We did it, all six jobs are level {self.c['goal_level']}! Let's go home and change back to our first jobs.", ("jobs",), turns=2, urgency=1)
            elif any(p._planned_job() != p.me.job for p in due):
                log.info("time for new jobs: %s", jobs)
                why = f"We're all level {self.c['goal_level']}! Let's go home, change jobs and start over at the bottom" if crew.turn[0] else "Some of us are on the wrong job. Let's go home and change"
                self._say_to_party(now, f"{why}: {jobs}.", ("jobs",), turns=2, urgency=1)
            else:
                log.info("time for support jobs")
                self._say_to_party(now, "We can use support jobs now! Let's go home and set them.", ("support job",), turns=2, urgency=1)
        if not due or now - crew.moogle_since > 45 * 60:
            log.info("done changing jobs")
            crew.moogle, crew.activity, crew.goal, crew.wins = None, None, None, 0
            crew.next_trip = crew.next_decision = now + 20
            return False
        if self._travel(crew.moogle["zone"]) and distance(self.me.pos, crew.moogle["pos"]) > 6:
            self._go(crew.moogle["pos"])
        return True

    def _change_jobs(self, now):
        """Every player: goes to change, if it should. True while that keeps it from everything else."""
        if not self._job_due():
            self.job_place, self.job_tries = None, 0
            return False
        shared = self.crew.moogle if self.team else None
        told = self.told_job and self.team and self.crew.company         # by a person: each goes by itself, however many they told
        if self.team and not shared and not told and (self.leader is self or sum(p._job_due() for p in self._team()) > 1):
            return False                # the leader decides when they all go
        if not shared and not self.job_place:
            found = self._find_moogle(home=not self.helping)
            if not found:
                log.warning("nowhere to change jobs")
                self.job_later = now + RETRY
                return False
            self.job_place = found[1]
        place = shared or self.job_place
        if self.nav_zone != place["zone"]:
            if shared:
                return False            # along with the leader
            if not self.path:
                self._travel(place["zone"])
            return not self.path
        if distance(self.me.pos, place["pos"]) > 5:
            if not self.path and not self._go(place["pos"]):
                self.job_later = now + RETRY
            return False if self.path else True
        self.path = []
        if place["tag"]:
            log.info("into the Mog House")
            self.send(ZONE_LINE, place["tag"].encode() + struct.pack("<3fHBB", *self.me.pos, self.me.index, 0, 0))
            self.leaving_at = now
        elif now > self.busy_until:
            self._ask_moogle(now)
        return True

    def _ask_moogle(self, now):
        """The change itself. The server answers with the new job."""
        self.job_tries += 1
        if self.job_tries > 3:
            log.warning("couldn't change jobs")
            self.job_tries, self.job_later = 0, now + RETRY
            return
        job, support = self._planned_job(), self._planned_support()
        log.info("changing to %s%s", NAMES[job], f"/{NAMES[support]}" if support else "")
        self.send(CHANGE_JOB, struct.pack("<BBH", 0 if job == self.me.job else job, support, 0))
        self.busy_until = now + 4

    def _in_mog_house(self, now):
        """In there it only changes jobs, and leaves."""
        self.path, self.target = [], None
        if self.me.event:
            return self._event(now)
        if now < self.busy_until:
            return
        if self._job_due():
            return self._ask_moogle(now)
        log.info("out of the Mog House")
        self.send(ZONE_LINE, MOG_EXIT + struct.pack("<3fHBB", *self.me.pos, self.me.index, 0, 0))
        self.leaving_at = now

    def on_job(self, now, job, level):
        """The server says it has another job now."""
        self.refused, self.checked, self.skip, self.job_tries = {}, {}, {}, 0
        self._remember(f"changed jobs to {NAMES[job].replace('-', ' ')}, level {level}")
        if self.helping and self.helping.get("job") == job:
            self._tell(now, self.helping["name"], f"I'm a level {level} {self.job_name()} now, and on my way back to you.", (str(level), self.job_name()))

    # ---- talking about it ----

    def _jobs_list(self):
        """(its jobs in words, the parts that have to stay as they are)"""
        me = self.me
        mine = [j for j in range(1, len(NAMES)) if me.jobs_unlocked >> j & 1]
        name = lambda j: NAMES[j].replace("-", " ")
        good = sorted((j for j in mine if me.jobs.get(j, 1) > 1), key=lambda j: -me.jobs[j])
        new = [name(j) for j in mine if j not in good]
        parts = [f"level {me.jobs[j]} {name(j)}" for j in good]
        words = "I have " + ", ".join(parts) if parts else "I have no job above level 1"
        return words + (f". At level 1: {', '.join(new)}" if new else ""), (*parts, *([f"at level 1: {', '.join(new)}"] if new else []))

    def _job_of_level(self, text):
        """Its job closest to the level they want. Of several, one that nobody else in the party is."""
        level = level_pick(text)
        if level is None:
            return None
        me = self.me
        taken = {p.me.job for p in self.everyone if p is not self and p.me and p.me.id in me.party} | {m.job for m in me.party_others}
        mine = [j for j in STARTING if me.jobs_unlocked >> j & 1]
        return min(mine, key=lambda j: (abs(me.jobs.get(j, 1) - level), j in taken, j), default=None)

    def _talk_jobs(self, now, channel, sender, pick):
        """Somebody asks which jobs it has, or picks one."""
        self.talking_to[sender] = now
        me, boss = self.me, self._is_owner(sender)
        with_them = self._with(sender)
        guest = bool(self._guest(sender))
        if not pick:
            words, parts = self._jobs_list()
            self.jobs_offered = self.jobs_offered | {sender: now}
            then = " Which one do you want?" if with_them or guest else f" I'm on {self.job_name()} now. Ask me to join you if you need one of them."
            log.info("told %s about its jobs", sender)
            return self._tell(now, sender, f"{words}.{then}", parts, channel)
        name = NAMES[pick].replace("-", " ")
        if not me.jobs_unlocked >> pick & 1:
            return self._tell(now, sender, f"I don't have {name}. {self._jobs_list()[0]}.", None, channel)
        level = me.jobs.get(pick, 1)
        if with_them:
            if pick == me.job:
                self.helping["job"] = None
                return self._tell(now, sender, f"I'm on {name} already, level {level}.", (name, str(level)), channel)
            found = self._find_moogle(home=False)
            if not found:
                return self._tell(now, sender, f"I'd change to {name}, but I don't know a way to a Moogle from here.", (name,), channel)
            far, self.job_place = found
            self.helping["job"], self.job_later, self.job_tries, self.path = pick, 0.0, 0, []
            where = self.world.title(self.job_place["zone"])
            log.info("%s wants it to be a %s", sender, name)
            return self._tell(now, sender, f"OK, I'll change to {name}, level {level}, in {where}{f', {far} zones away' if far > 1 else ''}. I'll come right back to you.", None, channel)
        if (boss or guest) and self.team:
            self.told_job, self.told_by, self.job_later = pick, sender if guest else None, 0.0
            return self._tell(now, sender, f"Yes, I'll change to {name}, level {level}, and come back to the party.", (name, str(level)), channel)
        if now - self.jobs_offered.get(sender, -999) < OFFER_LASTS or re.search(r"\b(join|party|with me|help|come)\b", " ".join(t[3] for t in list(self.talk)[-1:]), re.I):
            self._help(now, sender)
            if self.helping and self.helping["name"] == sender:
                self.helping["job"] = pick      # once it is in their party
            return
        self._tell(now, sender, f"My party needs me as {self.job_name()}. Ask me to join you, and I'll come as {name}.", (name,), channel)
