"""What the server's website knows about items and monsters, for questions people ask.

The keeper finds out which item or monster a question is about, looks it up at the website's public API, once
for everyone, and makes a few short facts of it for the model. What people wrote stays here.
"""
import difflib
import json
import logging
import re
import threading
import time
import urllib.request

log = logging.getLogger("library")
KEEP, GAP, WEEK = 15 * 60, 0.3, 7 * 24 * 3600        # seconds an answer stays good; seconds between two requests (the site allows five a second)
ASKS = re.compile(r"\?|\b(how|what|where|which|who|price\w*|cost\w*|worth|sell\w*|buy\w*|gil|ah|auction|get|find|farm\w*|drop\w*|craft\w*|make|recipe|level|lvl|stats?|wear|equip|use|good|better|check|look ?up|tell me)\b", re.I)
TOO_COMMON = {"food", "water", "fire", "ring", "bow", "sword", "axe", "club", "staff", "dagger", "mask", "cape", "belt", "robe", "boots", "gloves", "shield", "arrow", "map", "key", "gold", "silver", "bronze",
              "iron", "steel", "stone", "wind", "light", "dark", "rock", "tank", "monk", "thief", "warrior", "beer", "wine", "juice", "salt", "egg", "meat", "fish", "leather", "linen", "cotton", "silk"}
CITY_NOTE = re.compile(r"guild shop", re.I)


def plain(text):
    return re.sub(r"[^a-z0-9+ ]", "", text.lower().replace("_", " ").replace("-", " ").replace("'s", "s"))


def subject(text, names):
    """The longest name in `names` ({plain name: anything}) that a question mentions, or None. Small typing errors are fine in names of two words or more."""
    if not ASKS.search(text):
        return None
    words = plain(text).split()
    spans = [" ".join(words[i:i + n]) for n in range(min(5, len(words)), 0, -1) for i in range(len(words) - n + 1)]
    for span in spans:
        for name in (span, span[:-1] if span.endswith("s") else span, span[:-2] if span.endswith("es") else span):
            if name in names and (" " in name or len(name) > 3 and name not in TOO_COMMON):
                return name
    for span in (s for s in spans if " " in s and len(s) > 7):
        near = difflib.get_close_matches(span, [n for n in names if n[0] == span[0] and abs(len(n) - len(span)) < 3], 1, 0.88)
        if near:
            return near[0]
    return None


def listed(parts, most=3):
    parts = list(dict.fromkeys(parts))
    return ", ".join(parts[:most]) + (f" and {len(parts) - most} more" if len(parts) > most else "")


def about_item(item, prices):
    """One line for the model, from the API's answers."""
    facts = [f"level {item['level']} {item['category']['name'].lower()} for {', '.join(item['jobs']) if len(item['jobs']) < 15 else 'nearly every job'}"] if item.get("jobs") and item.get("level") else []
    facts += [", ".join(item["stats"][:4])] if item.get("stats") else []
    if prices.get("bot_sells_for"):
        facts.append(f"costs {prices['bot_sells_for']} gil on the auction house")
    if prices.get("bot_pays"):
        facts.append(f"you get up to {prices['bot_pays']} gil for one at the auction house")
    if not item.get("auctionable"):
        facts.append("can't be sold at the auction house")
    sure = [s for s in item.get("sold_by", ()) if not CITY_NOTE.search(s.get("note") or "")]
    if sure:
        facts.append("shops: " + listed(f"{s['npc']['name']} in {s['zone']['name']} for {s['price']} gil" for s in sorted(sure, key=lambda s: s["price"])))
    if item.get("npc_buys_for"):
        facts.append(f"shops pay {item['npc_buys_for']} gil for it")
    drops = sorted((d for d in item.get("dropped_by", ()) if not d["steal"]), key=lambda d: -(d["chance_percent"] or 0))
    if drops:
        facts.append("dropped by " + listed(f"{d['monster']['name']} (level {d['min_level']}-{d['max_level']}, {d['chance_percent']}%) in {d['zone']['name']}" for d in drops))
    made = [r for r in item.get("recipes", ()) if not r["desynthesis"] and r["result"]["item"]["id"] == item["id"]]
    if made:
        r = made[0]
        facts.append(f"crafted with {r['craft']} {r['skill']} from {r['crystal']['name']}, " + ", ".join(f"{m['quantity']} {m['item']['name']}" for m in r["materials"]))
    return f"{item['name']}: " + "; ".join(facts or ["nothing special is known about it"])


def about_monster(monster):
    facts = [f"level {monster['min_level']}-{monster['max_level']} {(monster.get('family') or 'monster').lower()}" + (", a notorious monster" if monster.get("notorious") else "")]
    spawns = monster.get("spawns", ())
    if spawns:
        facts.append("found in " + listed((s["zone"]["name"] for s in spawns), 4))
        facts.append("attacks on sight" if any(s["aggressive"] for s in spawns) else "doesn't attack first")
        if any(s["links"] for s in spawns):
            facts.append("others of its kind nearby help it")
    drops = {}
    for s in spawns:
        for d in s["drops"]:
            drops[d["item"]["name"]] = max(drops.get(d["item"]["name"], 0), d["chance_percent"] or 0)
    if drops:
        facts.append("drops " + listed((f"{n} ({c}%)" for n, c in sorted(drops.items(), key=lambda d: -d[1])), 5))
    if monster.get("magic_lands_best"):
        facts.append("weak to " + ", ".join(monster["magic_lands_best"][:3]))
    return f"{monster['name']}: " + "; ".join(facts)


class Library:
    """In the keeper. Reads only, and sends nothing but the number or name of what it looks up."""

    def __init__(self, site, saved=None):
        self.site, self.lock, self.last, self.known = site.rstrip("/"), threading.Lock(), 0.0, {}
        self.saved, self.names = saved, {}      # plain name -> (kind, number or slug)
        if saved and saved.exists():
            self.names = {n: tuple(w) for n, w in json.loads(saved.read_text()).items()}

    def learn_names(self):
        """All names, once a week. Takes a minute or two."""
        if self.names and self.saved and time.time() - self.saved.stat().st_mtime < WEEK:
            return
        names = {}
        try:
            for path, kind, key in (("monsters", "monster", "slug"), ("items", "item", "id")):      # an item wins if both are called the same
                page = pages = 1
                while page <= pages:
                    with self.lock:
                        found = self._get(f"{path}?page={page}", whole=True)
                    names |= {plain(e["name"]): (kind, e[key]) for e in found["data"]}
                    page, pages = page + 1, found["pages"]
        except (OSError, ValueError, KeyError) as e:
            return log.warning("couldn't read the names on the website: %r", e)
        self.names = names
        log.info("knows %d items and monsters", len(names))
        if self.saved:
            self.saved.write_text(json.dumps(names))

    def answer(self, text):
        """Facts for a question, or None."""
        name = subject(text, self.names)
        return self.look_up(*self.names[name]) if name else None

    def _get(self, path, whole=False):
        time.sleep(max(0.0, self.last + GAP - time.monotonic()))
        self.last = time.monotonic()
        request = urllib.request.Request(f"{self.site}/api/v1/{path}", headers={"User-Agent": "AI players", "Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=6) as reply:
            found = json.load(reply)
        return found if whole else found["data"]

    def look_up(self, kind, what):
        """A line of facts, or None."""
        with self.lock:
            at, found = self.known.get((kind, what), (-KEEP, None))
            if time.monotonic() - at < KEEP:
                return found
            try:
                if kind == "item":
                    item = self._get(f"items/{int(what)}")
                    found = about_item(item, self._get(f"items/{int(what)}/auction") if item.get("auctionable") else {})
                else:
                    found = about_monster(self._get(f"monsters/{what}"))
            except (OSError, ValueError, KeyError, TypeError) as e:
                log.warning("couldn't look up %s %s: %r", kind, what, e)
                found = None
            if len(self.known) > 2000:
                self.known.clear()
            self.known[kind, what] = (time.monotonic(), found)
            return found
