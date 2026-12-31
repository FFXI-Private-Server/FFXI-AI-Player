"""Passing something on: "tell the leader you're bored" is said in the party chat, not back to whoever asked."""
import logging
import re

from .company import BRING
from .names import mentions

log = logging.getLogger("relay")
PARTY = 4
AGAIN = 10                      # seconds between two messages it passes on
WHOM = r"(?:the\s+|your\s+|ur\s+)?(?:party\s+|group\s+|team\s+)?(?P<whom>\S+)"
ALL = {"party", "group", "team", "everyone", "everybody", "them", "all", "others", "guys", "teammates"}
BOSS = {"leader", "lead", "boss", "him", "her"}
HERE = r"(?:in|on|to|over|using)\s+(?:the\s+|your\s+|ur\s+|/)?(?:party|group|team|p)(?:\s*-?\s*chat)?(?:\s+with\s+\S+)?|in\s+/p\b"
CHAT = re.compile(rf"\b(?:{HERE})\b", re.I)
IN_CHAT = re.compile(r"\b(?:party|group|team)\s*-?\s*chat\b|\bin\s+/?p(?:arty)?\b", re.I)
TELL = re.compile(rf"\b(?:(?:tell|ask|remind|warn|message|msg)\s+{WHOM}|let\s+{WHOM.replace('whom', 'whom2')}\s+know)\b[\s,:]*(?P<what>.*)", re.I)
SAY = re.compile(r"\b(?:say|send|type|write|tell|repeat|put|ask)\b[\s,:]*(?P<what>.*)", re.I)
FILLER = re.compile(r"^(?:\W|\b(?:that|this|it|him|her|them|to|so|please|pls|plz|again|instead|of|a|tell|back|me|he|she|cant|can't|cannot|hear|you|know|there|and|not|here)\b)*$", re.I)
ABOUT_IT = re.compile(r"\b(?:you|your|you're|youre|ur|u)\b", re.I)


def passing_on(text, party):
    """(to whom, what) if somebody wants something said to the party. To whom: a name out of `party`, "leader", "all" or a name that isn't here.
    `what` is empty if they mean what they said before. None if it is something else."""
    chat = bool(IN_CHAT.search(text))
    rest = re.sub(r"\s+", " ", CHAT.sub(" ", text)).strip()
    named = next((n for n in party if mentions(text, n)), None)
    told = TELL.search(rest)
    if told:
        whom = (told["whom"] or told["whom2"]).strip(",:.!?").lower()
        here = next((n for n in party if mentions(whom, n)), None)
        what = told["what"].strip(" ,:")
        if here or whom in BOSS or whom in ALL:
            if not chat and FILLER.match(what):
                return None         # "tell them" alone could be about anything
            return here or (named if whom in ("him", "her") and named else "leader" if whom in BOSS else "all"), "" if FILLER.match(what) else what
        if not chat:
            return None             # "tell me ..."
    said = SAY.search(rest) if chat else None
    if not said:
        return None
    what = re.sub(r"^(?:that\s+)", "", said["what"].strip(" ,:"), flags=re.I)
    return named or "all", "" if FILLER.match(what) else what


class Relay:
    """The part of Player that passes things on."""

    helping = None
    passed_on = {}              # who asked -> (when, to whom, what)

    def _pass_on_to_party(self, now, channel, sender, text):
        """True if they wanted something said to the party."""
        if channel == PARTY:
            return False            # the party hears them already
        if self.helping and BRING.search(text):
            return False            # its friends should come along
        others = [m.name for m in self.me.party_others if m.name]
        asked = passing_on(text, others)
        if not asked:
            return False
        whom, what = asked
        when, before_whom, before = self.passed_on.get(sender, (-9999, None, ""))
        if not what:
            if now - when > 300:
                return False
            what, whom = before, before_whom if whom == "all" else whom
        self.talking_to[sender] = now
        if not others:
            self._tell(now, sender, "I'm not in a party right now, so there is nobody to tell.", ("party",), channel)
            return True
        if self.passed_on and now - max(w for w, *_ in self.passed_on.values()) < AGAIN:
            self._tell(now, sender, "One moment, I only just said something in party chat.", ("moment",), channel)
            return True
        self.passed_on = self.passed_on | {sender: (now, whom, what)}
        if whom == "leader":
            whom = next((m.name for m in self.me.party_others if m.leader and m.name), "all")
        to = f"{whom}, who is in your party" if whom != "all" else "your party"
        names = (whom,) if whom != "all" else ()
        log.info("%s wants this said to %s: %s", sender, whom, what)
        if ABOUT_IT.search(what):
            # About this player itself: in its own voice
            meaning = f'{sender} wants you to tell {to}: "{what}". There, "you" and "your" mean yourself, so say it as "I". Speak to them directly and keep the point.'
        else:
            meaning = f'{sender} asked you to pass this on to {to}: "{what}". Speak to them directly, keep the point, and say it is from {sender}. If it is a tease, it is a joke between friends: keep it, and add a lol. Leave out swearing and anything hateful.'
            names += (sender,)
        self._say_to_party(now, meaning, names or (sender,), fallback=", ".join(filter(None, [whom if whom != "all" else "", f"{sender} wanted me to tell you something, send them a tell"])), urgency=0)
        self._tell(now, sender, "Ok, I'm saying it in party chat.", ("party chat",), channel)
        return True
