"""Works out what a person wants from an AI player, as a separate question to the model.

Small models are bad at staying in character and choosing an action at the same time.
"""
import difflib
import re

from .names import mentions, pattern

INTENTS = {
    "others": "asks what another player has, wears or can do, or their gil, level, job, health or whereabouts",
    "talk": "anything else: greetings, questions, opinions, jokes, asking for gil or items",
    "hunt": "wants the party to go to, or hunt in, another place",
    "shop": "wants the party to go shopping, buy gear or spells, or sell things",
    "rest": "wants the party to go back to town, for a break",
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
    ("lets take a break", "rest", "none"),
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
    ("if you were a higher level would you come to Jugner Forest with me?", "talk", "none"),
    ("did you ever think about going to Jugner Forest?", "talk", "none"),
    ("how long are you going to do that for?", "talk", "none"),
    ("is Jugner Forest a good place for us?", "talk", "none"),
    ("lets all go to Jugner Forest", "hunt", "other"),
    ("could you come heal me, i need a white mage", "join", "none"),
]


WHERE = re.compile(r"<pos>|\bpos\b|\bwya\b|\bwhere\s*(are|r|re)?\s*(you|u|ya|yall|y'all)\b(?!.*\b(going|headed|heading|from|get|got|buy|find)\b)|"
                   r"\b(your|ur|you)\b.*\b(position|location|coord\w*|grid|square)\b", re.I)


STATS = re.compile(r"\b(gil|money|rich|poor|gear|wear\w*|equip\w*|weapon|armou?r|level|lvl|jobs?|inventory|bags?|items?|stats?|hp|mp|health|spells?|exp|"
                   r"where|location|pos|position)\b|\b(what|how much|how many)\b.*\b(have|has|got|own|carry\w*)\b", re.I)


# In this game "rest" is what /heal does: kneel down and recover. A break is in town.
REST = re.compile(r"\brest(ing)?\b(?! of\b)|\bheal up\b|/heal\b|\bsit (down|and)\b|\bkneel\b|\b(get|recover|regen|need|low on|out of|no) (some |my |more |our )?(mp|mana)\b", re.I)
TOWN = re.compile(r"\b(town|city|break|home|inn|afk|brb|windurst|windy|bastok|sandy|san d'?oria|jeuno|mog ?house)\b", re.I)
LATER = re.compile(r"\b(when|once|after|later)\b", re.I)
NO_REST = re.compile(r"\b(don'?t|do not|stop|no need to|no more|enough|done|quit) (the )?rest(ing)?\b|\bget up\b|\bstand up\b", re.I)


def about_rest(text):
    """"rest" if a person says to kneel and heal, "up" if that is over, else None."""
    if NO_REST.search(text):
        return "up"
    if len(text.split()) > 9 or TOWN.search(text) or LATER.search(text) or "?" in text and not re.search(r"\b(can|could|shall|should) we\b", text, re.I):
        return None
    return "rest" if REST.search(text) else None


GIVE = re.compile(r"\b(give|hand|pass|send|trade|lend|donate|transfer)\b.*\b(gil|money)\b|\b(gil|money)\b.*\b(give|hand|pass|send|trade|lend|donate|transfer)\b", re.I)


def gil_order(text, ai_names):
    """(who should get gil, how much or None for all) if the text says to give gil to an AI player, else None."""
    if not GIVE.search(text):
        return None
    ai_names = [n for n in ai_names if mentions(text, n)]
    to = next((n for lead in (r"\bto", r"\b(?:give|hand|pass|send|lend)") for n in ai_names if re.search(rf"{lead}\s+{pattern(n)}", text, re.I)), None)
    if not to:
        return None
    amount = re.search(r"\b(\d{1,7})\s*(?:gil|g)\b", text, re.I)
    return to, int(amount[1]) if amount else None


# Without one of these it is a remark or an order: "everyone to the dunes, to Kbtaru's location"
ASKING = re.compile(r"\?|^\W*(?:(?:hey|hi|yo|so|and|ok|but|\[?ai\]?\w+|\w+,)\s+)*(?:what\w*|how\w*|who\w*|where\w*|which|when|is|are|does|do|did|has|have|can|could|tell me|show me|check)\b", re.I)
ORDER = re.compile(r"\b(i am|i'm|im) telling you\b|^\W*(?:\[?ai\]?\w+,?\s+)?(?:please |pls |plz )?(?:come|go|follow|heal|cure|raise|help|get|use|cast|attack|pull|kill|wait|stay|join|everyone|lets|let's|all of you)\b", re.I)
SOMEONE = re.compile(r"\b(he|she|his|her|him|they|their|them|hes|shes)\b|\b(other|another|that|this) (player|person|guy|one)s?\b|"
                     r"\b(?:does|did|has|is|was)\s+(?!(?:it|that|this|there|the|an?|any\w*|some\w*|every\w*|no\w*|my|your|our|raise|here|what|level|lvl|best|good|ok|he|she|who|where|in|on|at|to|for|not)\b)[a-z]{3,}\s+(?:have|has|got|wear\w*|own|carry\w*|is|level|lvl|at|now|right|doing|using|playing|on)\b", re.I)
# What an AI player says when it ducks a question, though nobody asked about anyone
DUCKS = re.compile(r"\bask (?:them|him|her|others)\b|\b(?:don'?t|can'?t|won'?t|cannot|not going to) (?:share|talk about|confirm|discuss|tell you|say) .{0,25}\b(?:others?'?|other (?:players?|people)|another player|anyone else|someone else)\b|"
                   r"\b(?:others'?|other (?:players?|people)'?s?|anyone else'?s?|someone else'?s?) (?:info\w*|stuff|business|gear|plans|items|inventory|situation)\b|\bwhat (?:the )?others? (?:players? )?(?:are|have|has|is) (?:up to|doing|got)?", re.I)


# "what Dravek has", "Dravek's gear": a name it has never met, by its capital letter
NAMED = re.compile(r"\b(?:what|how much \w+|how many \w+|which \w+|what (?:level|lvl|job|gear) (?:is|does|has)) (?:\[AI\])?[A-Z][a-z]{2,}(?: (?:has|have|is|wears|owns|carries)\b|\W*$)|\b[A-Z][a-z]{2,}'s (?:gil|gear|level|lvl|job|items?|bags?|inventory|weapon|armou?r|stats|hp|mp)\b")
BELONGINGS = re.compile(r"\b(gil|money|inventory|bags?|gear|wear\w*|equipped)\b", re.I)


def _ordered(text):
    return bool(ORDER.search(text) and not BELONGINGS.search(text))


def really_others(text, names=()):
    """The model likes to call questions about the AI player itself "others"; this checks its answer."""
    text = re.sub(r"\b(do|did|can|could|would|will|have) (you|u) (know|tell|see|find out|say|check|heard?|guess)\b", "", text, flags=re.I)
    if not ASKING.search(text) or _ordered(text) or not (SOMEONE.search(text) or NAMED.search(text) or any(mentions(text, n) for n in names)):
        return False                    # "where to?", "where is g 7": nobody is meant
    return bool(STATS.search(text) and not re.search(r"\b(you|your|yours|yourself|u|ur|i|my|we|our)\b", text, re.I))


def about_others(text, me, names):
    """Does the text ask about the belongings, stats or whereabouts of one of these characters?"""
    if not ASKING.search(text) or _ordered(text):
        return False
    others = [n for n in names if n.lower() != me.lower()]
    spoken_to = next((m for n in others if (m := re.match(rf"\W*(?:{pattern(n)})\W+(?=.*\b(?:you|your|u|ur)\b)", text, re.I))), None)
    if spoken_to:
        text = text[spoken_to.end():]       # "rodvik are you changing your job?" asks Rodvik, not about Rodvik
    return bool(STATS.search(text) and any(mentions(text, n) or len(n) > 3 and mentions(text, n + "s") for n in others))


def question(text, before, zones=()):
    """(system, messages, schema) that classify `text`. `before` is what the AI player said last."""
    schema = {"type": "object", "required": ["wants", "place"], "properties": {
        "wants": {"type": "string", "enum": list(INTENTS)}, "place": {"type": "string", "enum": ["none", "other", *zones]}}}
    system = ("Someone in an online game writes to an AI player who is in a party with other AI players. Say what they want.\n"
              + "\n".join(f"{k}: {v}" for k, v in INTENTS.items())
              + "\nA question about a place, or asking for information, is talk. What if questions and asking what they think of a place are talk too. Telling or asking the party to go somewhere now, or saying another place is better, is hunt.\n"
              "'place' is only for hunt: the place they mean, 'other' if it isn't in the list. Otherwise 'none'.")
    messages = []
    for said, wants, place in EXAMPLES:
        messages += [{"role": "user", "content": said}, {"role": "assistant", "content": f'{{"wants": "{wants}", "place": "{place}"}}'}]
    messages.append({"role": "user", "content": (f"(The AI player just said: {before})\n" if before else "") + text})
    return system, messages, schema


def places(text, zones):
    """The zones named in the text, surest first, without needing the model. Knows short names and small typos."""
    text = " " + re.sub(r"[^a-z0-9 ]", "", text.lower().replace("-", " ")) + " "
    plain = {title: re.sub(r"[^a-z0-9 ]", "", title.lower().replace("-", " ")) for title in zones}
    owners = {}
    for title, words in plain.items():
        for word in set(words.split()):
            owners.setdefault(word, []).append(title)
    single = {w: t[0] for w, t in owners.items() if len(t) == 1 and len(w) > 4 and w not in VAGUE}
    said = [w for w in text.split() if len(w) > 4]
    found = [t for t in sorted(plain, key=lambda t: -len(plain[t])) if f" {plain[t]} " in text]
    found += [t for t in zones if any(f" {w} " in text for w in SHORT.get(t, ()))]
    found += [single[w] for w in said if w in single]
    if not found:
        found = [single[m] for w in said if w not in owners for m in difflib.get_close_matches(w, single, 1, 0.84)]
    if not found:
        # "yagoto groto": both words a bit wrong
        words = text.split()
        pairs = [" ".join(words[i:i + 2]) for i in range(len(words) - 1)]
        by_name = {words: title for title, words in plain.items()}
        found = [by_name[m] for pair in pairs for m in difflib.get_close_matches(pair, by_name, 1, 0.75)
                 if difflib.SequenceMatcher(None, pair.split()[0], m.split()[0]).ratio() > 0.6]
    return list(dict.fromkeys(found))


def place(text, zones):
    return next(iter(places(text, zones)), None)


# "What if" questions want an opinion, not a trip
WHAT_IF = re.compile(r"\bif (you|u|we|i) (were|was|are|r|had|got|get|hit|reach)\b|\bwould (you|u) (ever|like|want|rather|go)\b|"
                     r"\b(did|have|do) (you|u) (ever |guys )?(think|thought|consider\w*|been|go|gone|like|know)\b|\bhow (long|far|hard|dangerous)\b|\bwhat (level|lvl)\b", re.I)

# "go to jeuno": no need to ask the model
GO_THERE = re.compile(r"^\W*(ok |now |please |lets |let's |you should |all of you |everyone )*(all )?(go|head|move|travel|walk|run)( over| back)? (to|hunt in|and hunt in)\b", re.I)

VAGUE = {"upper", "lower", "north", "south", "inner", "outer", "outpost", "tower", "forest", "desert", "island", "castle", "caves", "mines", "woods", "waters", "walls",
         "markets", "garden", "plateau", "highlands", "mountains", "shrine", "temple", "ruins", "tunnel", "passage", "grounds", "champaign", "hall", "quarters", "eastern", "western"}
SHORT = {"La Theine Plateau": ("la theine", "latheine"), "Valkurm Dunes": ("dunes",), "East Ronfaure": ("e ronfaure",), "West Ronfaure": ("w ronfaure", "west ron", "ronfaure"),
         "North Gustaberg": ("n gustaberg",), "South Gustaberg": ("s gustaberg", "gustaberg"), "Konschtat Highlands": ("highlands",),
         "East Sarutabaruta": ("e saruta", "east saruta", "e sarutabaruta", "saruta"), "West Sarutabaruta": ("w saruta", "west saruta", "w sarutabaruta"),
         "Tahrongi Canyon": ("canyon",), "Southern San d'Oria": ("sandy", "san doria", "sandoria", "s sandy"), "Northern San d'Oria": ("n sandy",),
         "Bastok Markets": ("bastok",), "Windurst Woods": ("windurst", "windy"), "Lower Jeuno": ("jeuno",), "Crawlers Nest": ("nest", "crawler nest"),
         "Garlaige Citadel": ("citadel",), "Qufim Island": ("qufim",), "Ghelsba Outpost": ("ghelsba",), "Yuhtunga Jungle": ("yhuntunga",)}
