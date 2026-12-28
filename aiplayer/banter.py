"""What the AI players say to each other in party chat. All of it is written by the model.

A line can get an answer from one teammate, and that one another, but only for a few turns, so they
never talk forever. People always come first: their questions are answered before any of this.
"""
import logging
import random
import re

from .brain import clean
from .names import PREFIX, mentions

log = logging.getLogger("banter")
PARTY = 4
SAY = {"type": "object", "required": ["say"], "properties": {"say": {"type": "string", "minLength": 12}}}
QUIET = (100, 240)              # seconds between chats nobody asked for
TOPICS = ["the monsters around here", "how the leveling is going", "something your character likes", "a friendly tease of a teammate",
          "what you would like to learn or buy next", "home, and where you come from", "how the last fight went", "the view around here",
          "a question to a teammate about themselves"]


class Banter:
    """The part of Player that chats with its teammates."""

    to_answer = None                # (who spoke, what they said, turns left)

    def _party_history(self):
        """The recent party chat as this player saw it."""
        lines = []
        for _, who, channel, words, _ in list(self.talk)[-10:]:
            if channel == PARTY:
                lines.append({"role": "assistant" if who == self.name else "user", "content": words if who == self.name else f"{who}: {words}"})
        return lines[-6:]

    def _say_to_party(self, now, meaning, must=(), turns=0, fallback=None, urgency=1):
        """Has the model put `meaning` in this player's own words. `must` are names or numbers that have to survive."""
        if not self.me.party_others:
            return
        fallback = fallback or meaning
        asked = self.brain.ask(self.answers, ("party line", fallback, must, turns), self._persona(to_party=True), self._party_history() + [{"role": "user", "content":
            f"(Say this to your party in your own words, as one short line of chat: {meaning}"
            + (f" Keep these exactly: {', '.join(must)}." if must else "") + ")"}], SAY, urgency)
        if not asked and must:
            self.outbox.append((now, PARTY, None, fallback))

    def _party_line(self, now, fallback, must, turns, answer):
        words = clean(answer.get("say"), self.name) if isinstance(answer, dict) else ""
        if must and not all(m.lower() in words.lower() or m.startswith(PREFIX) and mentions(words, m) for m in must):
            words = fallback
        # Small models like to repeat themselves
        if words and any(who == self.name and said == words for _, who, _, said, _ in self.talk) and not must:
            return
        if words:
            self.talk_turns = turns
            self.outbox.append((now + random.uniform(0.5, 2.5), PARTY, None, words))

    def _heard(self, now, sender, text):
        """A teammate's party line, for the history."""
        self.talk.append((now, sender, PARTY, text, None))

    def _pass_on(self, now, words):
        """After speaking to the party: maybe one teammate answers."""
        turns, self.talk_turns = self.talk_turns, 0
        self.crew.next_chat = max(self.crew.next_chat, now + random.uniform(*QUIET))
        others = [p for p in self._team() if p is not self and not p.me.dead]
        if turns <= 0 or not others:
            return
        named = [p for p in others if re.search(rf"\b{p.name}\b", words, re.I)]
        random.choice(named or others).to_answer = (self.name, words, turns - 1)

    def _chat(self, now):
        """Answers a teammate, or now and then starts a chat. The leader keeps the time for everyone."""
        if not self.team or len(self.me.party) < 2:
            return
        if self.to_answer:
            (who, words, turns), self.to_answer = self.to_answer, None
            self._answer_teammate(who, words, turns)
        elif self.leader is self and now > self.crew.next_chat:
            self.crew.next_chat = now + random.uniform(*QUIET)
            other = random.choice(self._team())
            other._small_talk(now)

    def _answer_teammate(self, who, words, turns):
        self.brain.ask(self.answers, ("party line", "", (), turns), self._persona(to_party=True), self._party_history() + [{"role": "user", "content":
            f"(Answer {who}, who just said to the party: \"{words}\". One short line, and don't repeat what was said.)"}], SAY, 2)

    def _small_talk(self, now):
        self.brain.ask(self.answers, ("party line", "", (), random.randint(1, 3)), self._persona(to_party=True), self._party_history() + [{"role": "user", "content":
            f"(It's quiet. Say one short line to your party about {random.choice(TOPICS)}.)"}], SAY, 2)

    def _react(self, now, what, chance=1.0):
        """Something happened to this player that is worth a word."""
        if self.team and len(self.me.party) > 1 and now > self.crew.next_reaction and random.random() < chance:
            self.crew.next_reaction = now + 20      # one is enough when it happens to all of them
            self._say_to_party(now, what, turns=random.randint(0, 2), urgency=2)
