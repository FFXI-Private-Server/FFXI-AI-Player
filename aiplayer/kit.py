"""What an AI player has and what it lacks: spells, abilities, gear and the things in its bag.

Worked out from what the server sent, and from kit.json (kit_data.py makes it from the server's own files). It is used three times:
the model is told, questions about it are answered from it without the model, and what the model writes is held against it
before anyone reads it. In January 2027 one of them told a knocked out player "yeah, I've got Raise". It had not.
"""
import json
import logging
import re
from collections import Counter
from pathlib import Path

from .names import mentions, pattern

log = logging.getLogger("kit")
DATA = json.loads((Path(__file__).resolve().parent / "kit.json").read_text())
SPELLS = {int(k): (name, {int(j): level for j, level in jobs.items()}) for k, (name, jobs) in DATA["spells"].items()}
ABILITIES = {name: tuple(v) for name, v in DATA["abilities"].items()}      # name: (job, level); level 0 is the one that works once an hour
JOB_NAMES = ("", "warrior", "monk", "white mage", "black mage", "red mage", "thief", "paladin", "dark knight", "beastmaster", "bard", "ranger", "samurai", "ninja", "dragoon",
             "summoner", "blue mage", "corsair", "puppetmaster")
SAY, PARTY, TELL = 0, 4, 3
COMING, IN_BAG, LISTED = 4, 12, 14
DIGITS = {"II": "2", "III": "3", "IV": "4", "V": "5"}


def spelling(name):
    """A regular expression for the ways people write it: Cure II, cure 2, cure2."""
    *words, last = name.split()
    if words and last in DIGITS:
        return r"[ -]?".join(map(re.escape, words)) + rf" ?(?:{last}|{DIGITS[last]})"
    return r"[ -]?".join(re.escape(w) for w in name.split())


NAMED = {name.lower().replace(" ", "").replace("-", ""): name for name in [n for n, _ in SPELLS.values()] + list(ABILITIES)}
ANY = "|".join(spelling(n) for n in sorted(NAMED.values(), key=len, reverse=True))
# Many are everyday words (Stone, Sleep, Hide): they only count where nothing follows that makes them something else, as in "stone crab"
ENDS = r"(?![\w'])(?=\s*(?:$|[^\w\s]|(?:and|but|or|on|for|now|already|yet|so|at|if|too|when|while|spell|magic|ability|ja|lol|plz|pls|please|up|ready|from|with|by|like|then|as|in|right)\b))"
WHAT = rf"(?:(?:the|a|an|any|my|your|ur|already|spell|ability|called|also|just|still)\s+)*(?P<what>{ANY}){ENDS}"
HAVE = r"(?:have|has|got|gots|know|knows|cast|casts|use|uses|learn|learned|learnt|do)"
ASKS = re.compile(rf"\b(?:you|u|ya|yall|y'all|anyone|any1|anybody|someone|somebody|who|we|us|whm|rdm|blm|mage|healer|\[AI\]\w+|\w+)\b(?:\s+\w+)?\s+{HAVE}\s+{WHAT}", re.I)
QUESTION = re.compile(r"\?|^\W*(?:\[?ai\]?)?\w*[, ]*(?:do|does|did|dont|don'?t|can|cant|can'?t|could|have|has|who|anyone|any1|anybody|what)\b", re.I)
WHAT_LEVEL = re.compile(rf"\b(?:what|which|when|wat)\b.{{0,25}}?\b(?:lvl|level|lv|get|learn)\b.{{0,15}}?\b{WHAT}", re.I)
FOR_SOMEONE = re.compile(r"\b(?:on|at) (?:me|us|him|her|them|it|that|the|this|\w+)\b|\b(?:cast|use)\b", re.I)
LISTS = re.compile(r"\b(?:what|which|list|tell me|show me)\b.{0,20}?\b(?P<what>spells?|magics?|abilit(?:y|ies)|jas?|job abilities|gear|equipment|items?|scrolls?|bag|inventory)\b", re.I)
OWN = re.compile(r"\b(?:you|u|your|ur|ya)\b", re.I)
LACKS = re.compile(r"\b(?:need|needs|missing|miss|lack|dont have|don'?t have|want)\b", re.I)
SOMEONE_ELSE = re.compile(r"\b(?:he|she|they|his|her|their|him|them)\b", re.I)

NO = r"(?<!not )(?<!n't )(?<!never )(?<!nobody )(?<!if )(?<!wish )(?<!once )(?<!when )(?<!until )(?<!till )"
I_HAVE = re.compile(rf"{NO}\b(?:i'?ve got|i got|i have|i do have|i know|i can cast|i can use|i could cast|i'?ll cast|i'?ll use|i will cast|i'?m casting|i'?m using|i cast|i used|i'?m gonna cast|i'?ve|ive)\s+{WHAT}", re.I)
CASTING = re.compile(rf"(?:^|[.!,;]\s*)(?:yeah|yes|yep|ok|okay|sure)?\W*(?:casting|using|got|have|used)\s+{WHAT}", re.I)
RAISING = re.compile(r"\b(?:(?:re-?)?rais(?:ed|ing)|re(?:z+|ss?)(?:ed|ing))\b(?!.{0,12}\b(?:levels?|skills?|rank|flag|price|cap|our|my|gil)\b)", re.I)
DENIED = re.compile(r"\b(?:not|n'?t|dont|cant|never|nobody|no one|none|if|once|until|till|wish|need|when)\b", re.I)


def called(text):
    """The name as the game writes it."""
    key = re.sub(r"[ -]", "", text.lower())
    for roman, digit in sorted(DIGITS.items(), key=lambda d: -len(d[0])):
        if key not in NAMED and key.endswith(digit):
            key = key[:-1] + roman.lower()
    return NAMED.get(key)


def listed(names, most=LISTED):
    names = list(names)
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


class Kit:
    """The part of Player that knows what it has."""

    # ---- what it has ----

    def _job_levels(self):
        """{job: the level it counts for}: its job, and the support job at half the level."""
        me = self.me
        have = {me.job: me.level} if me.job else {}
        support = getattr(me, "support", 0)
        if support and support != me.job and getattr(me, "jobs_unlocked", 0) & 1:
            have[support] = min(me.level // 2, me.jobs.get(support, 1))
        return {job: level for job, level in have.items() if level > 0}

    def _kit(self):
        """(can cast, knows but can't cast right now, could learn now, [(level, what comes next)], abilities)"""
        levels, known = self._job_levels(), self.me.spells
        now = {s for s, (_, jobs) in SPELLS.items() if any(jobs.get(job, 99) <= level for job, level in levels.items())}
        in_order = lambda found: [SPELLS[s][0] for s in sorted(found, key=lambda s: (min(SPELLS[s][1].values()), s))]
        job, level = self.me.job, self.me.level
        coming = [(jobs[job], name) for s, (name, jobs) in SPELLS.items() if jobs.get(job, 0) > level] + [(at, name) for name, (j, at) in ABILITIES.items() if j == job and at > level]
        # The one that works once an hour needs the main job
        abilities = [name for name, (j, at) in sorted(ABILITIES.items(), key=lambda a: a[1][1]) if (at and levels.get(j, 0) >= at) or (not at and j == job)]
        return in_order(now & known), in_order((known & SPELLS.keys()) - now), in_order(now - known) if self.me.spells_known else [], sorted(coming)[:COMING], abilities

    def _has(self, name):
        """Can it cast or use this right now?"""
        can, _, _, _, abilities = self._kit()
        return name in can or name in abilities

    def _why_not(self, name, short=False):
        """In words, why it can't."""
        me, who = self.me, "I" if not short else self.name
        job = JOB_NAMES[me.job] if me.job < len(JOB_NAMES) else "adventurer"
        spell = next(((s, jobs) for s, (n, jobs) in SPELLS.items() if n == name), None)
        needs, known = (spell[1].get(me.job), spell[0] in me.spells) if spell else (ABILITIES[name][1] if ABILITIES[name][0] == me.job else None, True)
        am = "I'm" if not short else f"{who} is"
        if needs is None:
            first = min(spell[1].items(), key=lambda j: j[1]) if spell else ABILITIES[name]
            return f"{am} a level {me.level} {job}, and {name} is for a {JOB_NAMES[first[0]]}" + (f" of level {first[1]}" if first[1] else "")
        if me.level < needs:
            return f"{am} a {job} of level {me.level}, and gets {name} at {needs}" if short else f"I'm a {job} of level {me.level}, and I get {name} at {needs}"
        return f"{who} {'has' if short else 'have'} the level for {name}, but {'has' if short else 'have'} not learned it yet"

    def _bag_names(self):
        me, names = self.me, self.shops.get("all_names", {})
        worn = set(me.worn.values())
        count = Counter()
        for slot, item in list(me.items.items()):
            if slot not in worn and item in names:
                count[names[item]] += me.counts.get(slot, 1)
        return [name + (f" x{n}" if n > 1 else "") for name, n in count.most_common()]

    def _kit_facts(self):
        """For the model."""
        can, later, missing, coming, abilities = self._kit()
        facts = []
        if self.me.spells_known:
            facts.append("the ONLY spells you can cast: " + (", ".join(can) or "none"))
            if later:
                facts.append("spells you learned for another job or a higher level and can NOT cast right now: " + listed(later))
            if missing:
                facts.append("spells your level allows but you have NOT learned, because you don't have the scroll: " + listed(missing))
        facts.append("the ONLY job abilities you have: " + (", ".join(abilities) or "none"))
        if coming:
            facts.append("still to come, you don't have these yet: " + ", ".join(f"{name} at level {level}" for level, name in coming))
        bag = self._bag_names()
        facts.append("in your bag: " + (listed(bag, IN_BAG) or "nothing"))
        return facts

    # ---- asked about it ----

    def _mates(self):
        """The AI players of its program in the same party, itself among them."""
        me = self.me
        return [p for p in self.everyone if p is self or p.me and p.me.id in me.party] or [self]

    def _hears_kit(self, now, channel, sender, text):
        """A question about what it can cast, use or has. True if it was one. The answer is never left to the model."""
        if len(text.split()) > 16 or self.sells or self.heals:
            return False
        in_party = sender in [m.name for m in self.me.party_others]
        named = mentions(text, self.name)
        ai = [m.name for m in self.me.party.values() if m.name in self.c["ai_names"]]
        if channel == PARTY and not in_party or channel == SAY and not named and not in_party or channel not in (SAY, PARTY, TELL):
            return False
        asked = LISTS.search(text)
        if asked and OWN.search(text):
            if channel == TELL or self._speaks_first(text):
                self._answer_kit(now, channel, sender, self._kit_list(asked["what"].lower(), bool(LACKS.search(text))))
            return True
        # "do you have haste koko": the name at the end is no part of it
        bare = re.sub(rf"[ ,]*(?:{'|'.join(pattern(n) for n in ai)})(?=\W*$)", "", text, flags=re.I) if ai else text
        asked = QUESTION.search(text) and (WHAT_LEVEL.search(bare) or ASKS.search(bare))
        name = asked and called(asked["what"])
        if not name:
            return False
        others = [m.name for m in self.me.party.values() if m.name and m.name not in self.c["ai_names"]]
        if SOMEONE_ELSE.search(bare[:asked.start("what")]) or any(mentions(text, n) for n in others):
            return False                    # about a person: nobody tells what others have
        mates = [self] if channel == TELL else self._mates()
        named = [p for p in mates if mentions(text, p.name)]
        if any(mentions(text, n) for n in ai) and not named:
            return True                     # asked of one in another program, who answers for itself
        who = named or mates
        able = sorted((p for p in who if p.me and p._has(name)), key=lambda p: p.name)
        if able and FOR_SOMEONE.search(text) and not WHAT_LEVEL.search(text):
            return False                    # "can you cast protect on me": somebody can, so it is a request
        if able:
            if able[0] is self:
                self._answer_kit(now, channel, sender, f"yes, I have {name}")
            return True
        speaker = min(who, key=lambda p: p.name)
        if named or len(who) == 1:
            if speaker is self:
                self._answer_kit(now, channel, sender, self._why_not(name))
        elif self._speaks_first(text):
            # The one who is nearest to it
            jobs = dict(next((jobs for n, jobs in SPELLS.values() if n == name), None) or [ABILITIES[name]])
            near = min((p for p in who if p.me.job in jobs), key=lambda p: (jobs[p.me.job] - p.me.level, p.name), default=None)
            why = self._why_not(name) if near is self else near._why_not(name, short=True) if near else f"it's for a {' or a '.join(JOB_NAMES[j] for j in sorted(jobs)[:3])}"
            self._answer_kit(now, channel, sender, f"none of us can use {name} right now: {why}")
        return True

    def _kit_list(self, what, lacks):
        can, _, missing, coming, abilities = self._kit()
        if what.startswith(("spell", "magic", "scroll")):
            if lacks or what.startswith("scroll"):
                return f"spells I still have to learn at my level: {listed(missing)}" if missing else "I know every spell for my job and level"
            return f"I can cast {listed(can, 30)}" if can else "I can't cast any spells on this job"
        if what.startswith(("abilit", "ja", "job")):
            return (f"my abilities: {', '.join(abilities)}" if abilities else "I have no abilities yet") + (f". next is {coming[0][1]} at {coming[0][0]}" if coming and lacks else "")
        if lacks or what.startswith(("gear", "equip")) and not self.me.worn:
            wants = [self.shops["names"].get(i, "?") for _, i, _ in self._wants()[:5]]
            return f"what I'd like next: {', '.join(wants)}" if wants else "I have all I need for my level right now"
        if what.startswith(("gear", "equip")):
            worn = [n for slot in list(self.me.worn.values()) if (n := self.shops["names"].get(self.me.items.get(slot)))]
            return f"I'm wearing {listed(worn)}"
        return f"in my bag: {listed(self._bag_names(), IN_BAG) or 'nothing'}"

    def _answer_kit(self, now, channel, sender, words):
        log.info("%s asks what it has: %s", sender, words)
        self.talking_to[sender] = now
        self._tell(now, sender, words, None, channel)

    # ---- what the model says ----

    def _untrue(self, words):
        """(what, who) of the first thing in the model's line that isn't so, or None."""
        found = next((m for r in (I_HAVE, CASTING) for m in r.finditer(words)), None)
        if found and (name := called(found["what"])) and not self._has(name):
            return name, self
        for p in self._mates():
            if p is not self and p.me and mentions(words, p.name):
                found = re.search(rf"{pattern(p.name)}(?:'s| is| has| can| knows| will|'ll)?\s+(?:got|have|has|can|cast|use|casting|using|knows?|already|cast)?\s*{WHAT}", words, re.I)
                if found and not DENIED.search(found[0]) and (name := called(found["what"])) and not p._has(name):
                    return name, p
        if RAISING.search(words) and not DENIED.search(words) and any(m.hpp == 0 for m in self.me.party_others if m.name) and not self._who_raises():
            return "Raise", self
        return None

    def _honest(self, words, answering=False):
        """The model's line, if it says nothing about spells and abilities that isn't so. Otherwise the truth, or nothing if nobody asked."""
        wrong = self._untrue(words) if words else None
        if not wrong:
            return words
        name, who = wrong
        log.info("not said, because it isn't true: %s", words)
        if not answering:
            return ""
        return self._why_no_raise() if name == "Raise" and who is self and RAISING.search(words) else who._why_not(name, short=who is not self)
