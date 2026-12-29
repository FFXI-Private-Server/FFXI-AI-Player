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


def mentions(text, name):
    # Quick first: there are a thousand names, and few are ever in the text
    return re.sub(r"^\[AI\]|^AI(?=[a-z])", "", name).lower() in text.lower() and bool(re.search(pattern(name), text, re.I))
