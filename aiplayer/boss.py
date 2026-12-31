"""The person who leads a party is its boss: before an AI player goes off, with or without the party, it asks them in the chat.

Going where they said, resting and fighting need no asking.
"""
import logging
import re
from .nav import distance

log = logging.getLogger("boss")
PARTY = 4
ANSWER_TIME = 60                # seconds a yes or no still counts
BIND = re.compile(r"\W*(?:/\w+\s+)?\W*ai\s+(bind|unbind)\W*", re.I)
MAGES = (3, 4, 15)              # as !ai bind: white mage, black mage, summoner


class Boss:
    """The part of Player that asks first."""

    question = None             # {"who", "until", "yes", "no"}: what it asked its boss, and what to do then
    asked_boss = {}             # what about -> when

    def _boss(self):
        """The person who leads this party, or None."""
        return next((m for m in self.me.party_others if m.leader and m.name and m.name not in self.c["ai_names"]), None)

    def _boss_here(self):
        """The boss, if they are around and on their feet."""
        boss = self._boss()
        e = self.me.entities.get(boss.id) if boss else None
        return boss if e and boss.hpp > 0 and distance(e.pos, self.me.pos) < 60 else None

    def _ask_boss(self, now, what, every, meaning, must, fallback, yes=None, no=None, answer_time=ANSWER_TIME):
        """Asks once in `every` seconds, one player for all of them. `yes` and `no` are called with the time of the answer."""
        boss = self._boss() or next((m for m in self.me.party_others if m.name and m.name not in self.c["ai_names"]), None)
        fellows = [p for p in self.crew.players if p is self or p.me and p.me.id in self.me.party]
        if not boss or any(now - p.asked_boss.get(what, -9999) < every for p in fellows):
            return
        self.asked_boss = self.asked_boss | {what: now}
        self.question = {"who": boss.name, "until": now + answer_time, "yes": yes, "no": no}
        log.info("asks %s about %s", boss.name, what)
        self._say_to_party(now, f"{boss.name} is the boss of this party. Ask {boss.name}, as a question: {meaning}", (boss.name, *must), fallback=f"{boss.name}, {fallback}", urgency=0)

    def _boss_answers(self, now, sender, text):
        """True if this was the answer to its question."""
        from .guests import said_yes
        q = self.question
        if not q or now > q["until"] or sender != q["who"]:
            return False
        yes = said_yes(text)
        if yes is None:
            return False
        self.question = None
        log.info("%s says %s", sender, "yes" if yes else "no")
        act = q["yes" if yes else "no"]
        if act:
            act(now)
        return True

    def _hears_bind(self, now, sender, text):
        """"ai bind" in the party chat, without the "!": the same as the command."""
        found = BIND.fullmatch(text)
        who = next((m for m in self.me.party_others if m.name == sender), None) if found else None
        if not who:
            return False
        on = found[1].lower() == "bind"
        if not on or self.me.job in MAGES:
            self._bind(who.id if on else None)
        if self._speaks_first(text):
            self._tell(now, sender, "OK, our mages stay right where they are. Say \"ai unbind\" to let them move again." if on else "OK, our mages can move again.", None, PARTY)
        return True
