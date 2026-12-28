"""Works out what a person wants from an AI player, as a separate question to the model.

Small models are bad at staying in character and choosing an action at the same time.
"""
import re

INTENTS = {
    "others": "asks what another player has, wears or can do, or their gil, level, job, health or whereabouts",
    "talk": "anything else: greetings, questions, opinions, jokes, asking for gil or items",
    "hunt": "wants the party to go to, or hunt in, another place",
    "shop": "wants the party to go shopping, buy gear or spells, or sell things",
    "rest": "wants the party to take a break or go back to town",
    "level": "wants the party to stop what it is doing and go back to leveling",
    "join": "wants the AI player to join, party with or help them, or says yes to its offer to join",
    "follow": "wants the AI player to follow or come along",
    "stay": "wants the AI player to stop following or wait",
    "leave": "wants the AI player to leave the party",
}
EXAMPLES = [
    ("how much gil does Tarun have?", "others", "none"),
    ("what is Tarun wearing", "others", "none"),
    ("how much gil do you have?", "talk", "none"),
    ("where is Miko right now", "others", "none"),
    ("where can i buy a sword", "talk", "none"),
    ("hello there", "talk", "none"),
    ("shouldnt you be in Jugner Forest by now?", "hunt", "other"),
    ("is it dangerous over there?", "talk", "none"),
    ("why are you here?", "talk", "none"),
    ("go get some better weapons first", "shop", "none"),
    ("you guys look tired, head back to town for a bit", "rest", "none"),
    ("wanna group up with me?", "join", "none"),
    ("can you give me some gil", "talk", "none"),
    ("what are you up to?", "talk", "none"),
    ("enough of that, go get exp again", "level", "none"),
    ("come with me", "follow", "none"),
    ("wait here", "stay", "none"),
    ("you can leave my party now", "leave", "none"),
    ("who is your leader?", "talk", "none"),
    ("are there orcs in this zone?", "talk", "none"),
    ("what monsters do you kill here?", "talk", "none"),
    ("how is your exp coming along?", "talk", "none"),
    ("get back to killing stuff", "level", "none"),
    ("could you come heal me, i need a white mage", "join", "none"),
]


WHERE = re.compile(r"<pos>|\bpos\b|\bwya\b|\bwhere\s*(are|r|re)?\s*(you|u|ya|yall|y'all)\b(?!.*\b(going|headed|heading|from|get|got|buy|find)\b)|"
                   r"\b(your|ur|you)\b.*\b(position|location|coord\w*|grid|square)\b", re.I)


STATS = re.compile(r"\b(gil|money|rich|poor|gear|wear\w*|equip\w*|weapon|armou?r|level|lvl|jobs?|inventory|bags?|items?|stats?|hp|mp|health|spells?|exp|"
                   r"where|location|pos|position)\b|\b(what|how much|how many)\b.*\b(have|has|got|own|carry\w*)\b", re.I)


GIVE = re.compile(r"\b(give|hand|pass|send|trade|lend|donate|transfer)\b.*\b(gil|money)\b|\b(gil|money)\b.*\b(give|hand|pass|send|trade|lend|donate|transfer)\b", re.I)


def gil_order(text, ai_names):
    """(who should get gil, how much or None for all) if the text says to give gil to an AI player, else None."""
    if not GIVE.search(text):
        return None
    names = "|".join(map(re.escape, ai_names))
    found = re.search(rf"\bto\s+({names})\b", text, re.I) or re.search(rf"\b(?:give|hand|pass|send|lend)\s+({names})\b", text, re.I)
    if not found:
        return None
    amount = re.search(r"\b(\d{1,7})\s*(?:gil|g)\b", text, re.I)
    return next(n for n in ai_names if n.lower() == found[1].lower()), int(amount[1]) if amount else None


def really_others(text):
    """The model likes to call questions about the AI player itself "others"; this checks its answer."""
    text = re.sub(r"\b(do|did|can|could|would|will|have) (you|u) (know|tell|see|find out|say|check|heard?|guess)\b", "", text, flags=re.I)
    return bool(STATS.search(text) and not re.search(r"\b(you|your|yours|yourself|u|ur|i|my|we|our)\b", text, re.I))


def about_others(text, me, names):
    """Does the text ask about the belongings, stats or whereabouts of one of these characters?"""
    said = {w.lower().removesuffix("'s") for w in re.findall(r"[A-Za-z']+", text)}
    known = {n.lower() for n in names} - {me.lower()}
    return bool(STATS.search(text) and (said & known or any(w + "s" in said for w in known if len(w) > 3)))


def question(text, before, zones):
    """(system, messages, schema) that classify `text`. `before` is what the AI player said last."""
    schema = {"type": "object", "required": ["wants", "place"], "properties": {
        "wants": {"type": "string", "enum": list(INTENTS)}, "place": {"type": "string", "enum": ["none", "other", *zones]}}}
    system = ("Someone in an online game writes to an AI player who is in a party with other AI players. Say what they want.\n"
              + "\n".join(f"{k}: {v}" for k, v in INTENTS.items())
              + "\nA question about a place, or asking for information, is talk. Telling or asking the party to go somewhere, or saying another place is better, is hunt.\n"
              "'place' is only for hunt: the place they mean, 'other' if it isn't in the list. Otherwise 'none'.")
    messages = []
    for said, wants, place in EXAMPLES:
        messages += [{"role": "user", "content": said}, {"role": "assistant", "content": f'{{"wants": "{wants}", "place": "{place}"}}'}]
    messages.append({"role": "user", "content": (f"(The AI player just said: {before})\n" if before else "") + text})
    return system, messages, schema


def place(text, zones):
    """The zone named in the text, without needing the model: {title: distinctive words}."""
    text = text.lower().replace("'", "")
    for title in zones:
        words = title.lower().replace("'", "")
        if words in text or any(w in text for w in SHORT.get(title, ())):
            return title
    return None


SHORT = {"La Theine Plateau": ("la theine", "latheine", "theine"), "Valkurm Dunes": ("valkurm", "dunes"),
         "East Ronfaure": ("e ronfaure", "e. ronfaure"), "West Ronfaure": ("w ronfaure", "w. ronfaure"),
         "North Gustaberg": ("n gustaberg", "n. gustaberg"), "South Gustaberg": ("s gustaberg", "s. gustaberg"), "Konschtat Highlands": ("konschtat", "highlands"),
         "East Sarutabaruta": ("e saruta", "e. saruta", "east saruta"), "West Sarutabaruta": ("w saruta", "w. saruta", "west saruta"),
         "Tahrongi Canyon": ("tahrongi", "canyon"), "Buburimu Peninsula": ("buburimu", "peninsula")}
