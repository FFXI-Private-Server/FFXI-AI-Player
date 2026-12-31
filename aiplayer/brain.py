"""The talking and deciding, done by a free model running on this machine through Ollama.

The model only ever returns a line of chat and a choice from a short list. It has no way to send
anything to the game itself.
"""
import json
import logging
import re
import urllib.request

from .names import pattern

log = logging.getLogger("brain")


# The model repeating what it was told to do instead of doing it
LEAK = re.compile(r"keep (these|this|it) exactly|in your own words|short line (of chat|to your party)|\((say|tell|answer) (this|\w+ this|\w+, who)|don'?t repeat what was said", re.I)


def clean(line, name, limit=110):
    """Makes the model's text safe for the game's chat: one plain line that can't be a command."""
    line = re.sub(r"\*[^*]*\*", "", str(line or ""))
    line = line.translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "—": "-", "–": "-", "…": "..."}))
    line = "".join(c if 32 <= ord(c) < 127 else " " for c in line)
    # The game shows who is talking, so "[AI]Nara says:" and the like come off
    me = rf"(?:{pattern(name)}|party member)"
    line = re.sub(rf"^(?:[\s\"]*(?:[\[{{(]?{me}[\]}})]?(?:\s*\([^)]*\))?(?:\s+(?:says?|said|replies|replied))?\s*:|[\[{{]{me}[\]}}]))+\s*", "", line, flags=re.I)
    line = re.sub(rf"^\W*{me}\s+(?:says?|said|replies|replied)\s*,?\s*(['\"])(.*?)\1?\s*$", r"\2", line.strip(), flags=re.I)
    if LEAK.search(line):
        return ""
    line = re.sub(r"\[ai\]\s?([a-z])", lambda m: "[AI]" + m[1].upper(), line, flags=re.I)
    line = re.sub(r"\s+", " ", line).strip(' "')
    line = line.lstrip("!/@#$%^&*.<>|\\ ")
    if len(line) > limit:
        cut = line[:limit]
        end = max(cut.rfind(c) for c in ".!?")
        line = cut[:end + 1] if end > 30 else cut.rsplit(" ", 1)[0]
    return line


def split_line(words, limit=120):
    """(what fits in one line of chat, the rest)"""
    if len(words) <= limit:
        return words, ""
    part = words[:limit]
    cut = max(part.rfind(mark) + 1 for mark in (". ", "? ", "! ", ": ", ", "))
    if cut < 40:
        cut = part.rfind(" ") if " " in part else limit
    return words[:cut].strip(), words[cut:].strip()


class Brain:
    """Asks the model. The desk decides whose question is next, see desk.py."""

    def __init__(self, url, model, thinks=False):
        self.url, self.model, self.thinks = url.rstrip("/"), model, thinks     # thinks: a model that would think out loud first, which takes too long

    def query(self, system, messages, schema, temperature=0.8, model=None):
        body = {"model": model or self.model, "stream": False, **({"think": False} if self.thinks else {}), "format": schema, "keep_alive": "30m",
                "options": {"temperature": temperature, "num_ctx": 4096, "num_predict": 160},
                "messages": [{"role": "system", "content": system}] + messages}
        request = urllib.request.Request(self.url + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=60) as reply:
            return json.loads(json.load(reply)["message"]["content"])
