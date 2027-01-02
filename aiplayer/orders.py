"""The short words people use in a party: stay, hold, follow, run, zone. Done at once, without asking the model."""
import logging
import re

from .names import mentions, pattern

log = logging.getLogger("orders")

FILLER = r"(ok|okay|guys|all|everyone|everybody|please|pls|plz|now|just|quick|hey|you|yall|lets|let'?s|we|should|need to|gotta|have to|to|and|a|bit|sec|second|minute|min|moment|for|one|there|right|asap)"
WORDS = {
    "stay": r"(stay|wait|hold|halt|stop)( (here|put|still|on|up|position|your position|it|back))?|(don'?t|do not|stop) mov(e|ing)|stand (still|by)",
    "follow": r"follow( (me|us|along|[a-z]{3,15}))?|on me|with me|come( (on|here|back|along|with|over|over here|closer))*( (to )?me| to [a-z]{3,15}| with us)?|get (back|over) here|gather( (together|up|here|round|around|on me))*|regroup|group up|(pull|fall|get) back|lets go|let'?s go|lets move|let'?s move",
    "run": r"run( away| for it)?|flee|retreat|escape|get (out|away)( of here)?|bail",
    "zone": r"(run (to |for )?(the )?|go |get to the )?zone( (it|out|line|this|em|them))?|jumping to (a )?new area",
}
WORDS = {what: re.compile(rf"\W*(?:{FILLER}\W+)*(?:{words})(?:\W+{FILLER})*\W*", re.I) for what, words in WORDS.items()}


def order_word(text, ai_names):
    """("stay", "follow", "run" or "zone", [the AI players it is for, or none for all]), or None if the line says more than that."""
    if "?" in text:
        return None
    named = [n for n in ai_names if mentions(text, n)]
    for n in named:
        bare = re.sub(rf"\W*{pattern(n)}\W*", " ", text, flags=re.I).strip()
        text = bare or text
    return next(((what, named) for what, words in WORDS.items() if words.fullmatch(text)), None)


class Orders:
    """The part of Player that does these."""

    def _hears_word(self, now, channel, sender, text):
        """True if that is all there was to it."""
        me, ai = self.me, self.c["ai_names"]
        if sender not in [m.name for m in me.party_others] and not (self._is_owner(sender) and self.helping):
            return False
        order = order_word(text, [m.name for m in me.party.values() if m.name in ai])
        if not order or not (self._guest(sender) or self._with(sender) or self._is_owner(sender) and self.helping):
            return False
        what, named = order
        if named and self.name not in named:
            return True
        if what in ("run", "zone"):
            boss = self._boss()
            if boss and boss.name != sender and not self._is_owner(sender):
                return False            # the leader decides
            words = self._told_to_run(now, what == "zone")
        else:
            if self.flight:
                self.flight, self.path = None, []
            self.last_flight = now      # and doesn't join a teammate who hasn't stopped yet
            if self.pull and self.pull["stage"] == "go":
                self._pull_over(now, f"{sender} said {what}")
            if what == "stay" and self.camp:
                self.no_pull = True     # they stay at the camp already
                words = "OK, holding at the camp. No pulls until you say so.", ("camp",)
            else:
                # "follow Skylett" can come from someone else
                whom = next((m.name for m in me.party_others if m.name and m.name not in ai and mentions(text, m.name) and (self.helping or self._guest(m.name))), sender)
                words = self._do_as_told(now, what, None, whom) if self.helping else self._guest_says(now, what, None, whom)
        log.info("%s says: %s", sender, what)
        if words and self._speaks_first(text):
            self.talking_to[sender] = now
            self._tell(now, sender, *words, channel)
        return True

    def _told_to_run(self, now, leave):
        """Runs for the nearest way out, with everyone near. `leave`: through it, even if nothing follows any more."""
        self.stand_until = 0.0
        if not self.flight:
            # All to the same way out: where one of the party runs already, or else the nearest
            line = next((p.flight["line"] for p in self.everyone if p.flight and p.me and p.me.id in self.me.party and p.flight["zone"] == self.nav_zone), None) or self._way_to_run(self._foes(now))
            if not line:
                return "I see no way out from here!", ("way out",)
            self.flight = {"zone": self.nav_zone, "line": line, "since": now, "quiet": now}
        self.flight["leave"] = leave or self.flight.get("leave", False)
        there = self.world.title(self.flight["line"][2])
        return f"Running to {there}!" if leave else f"Running, towards {there}!", (there,)
