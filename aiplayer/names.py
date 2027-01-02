"""The AI players are called "[AI]Bert". People write "bert", "aibert", "ai bert" or "[AI]Bert"."""
import functools
import re

PREFIX = "[AI]"
# Everyday words, or too short: these count only with the AI in front
WORDS = {"den", "ron", "mee"}


@functools.lru_cache(maxsize=4096)
def pattern(name):
    """A regular expression for the ways to write a character's name."""
    short = re.sub(r"^\[AI\]|^AI(?=[a-z])", "", name)
    if short == name:
        return rf"(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])"
    needed = len(short) < 3 or short.lower() in WORDS
    return rf"(?<![A-Za-z])(?:\[?ai\]?[ -]?){'' if needed else '?'}{re.escape(short)}(?![A-Za-z])"


def spelled_out(text, party):
    """In the chat of a party with [AI]Den in it, "den" is [AI]Den."""
    for name in party:
        short = re.sub(r"^\[AI\]", "", name)
        if short != name and short.lower() in WORDS:
            text = re.sub(rf"(?<![A-Za-z\]])(?:ai[ -]?)?{re.escape(short)}(?![A-Za-z])", lambda _: name, text, flags=re.I)
    return text


# What <pos> leaves in a line, such as "camp is at (E-7)": where the speaker stands
SQUARE = re.compile(r"\s*\b(?:(?:is |over )?(?:at|to|in|on)\s+)?\(?\b([A-O]-\d{1,2})\b\)?|\s*\(([A-O]-\d{1,2})\)", re.I)
MACRO = re.compile(r"\W*<(?!pos\b)[^<>]{1,40}>\W*", re.I)       # "<rc=Provoke>": a macro the game client couldn't fill in


def without_square(text):
    return SQUARE.sub("", text).strip() or text


def mentions(text, name):
    # Quick first: there are a thousand names, and few are ever in the text
    return re.sub(r"^\[AI\]|^AI(?=[a-z])", "", name).lower() in text.lower() and bool(re.search(pattern(name), text, re.I))
