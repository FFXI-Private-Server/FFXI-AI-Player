"""Gear, spells and shopping trips.

Each player works out what it needs and tells the party. The party votes (each player's own
model answers) and the majority wins; on a tie the leader decides. If they agree, everyone walks to town, sells loot to the shops, buys what they
can afford, and goes back to levelling. Gil is pooled: teammates with some to spare hand it to
whoever is buying (net.py only lets them trade with each other). If something important costs more
than the whole party has, they can agree to save up for it, and hunt what pays best until then.
"""
import logging
import random
import re
import struct
import time
from types import SimpleNamespace as NS

from .fireworks import FIREWORK
from .brain import clean
from .nav import distance
from .net import GIL, TRADE_ACCEPT, TRADE_ANSWER, TRADE_CANCEL, TRADE_OFFER, TRADE_REQUEST, TRADE_START

log = logging.getLogger("shopping")
PARTY = 4
# Weapon skills each job trains, best first. 1 fists, 2 dagger, 3 sword, 11 club, 12 staff
WEAPONS = {1: (3,), 2: (1,), 3: (11,), 4: (12,), 5: (3, 2), 6: (2,)}
BAG_NEARLY_FULL, BAG = 26, 30
GOODS_WORTH_A_TRIP, MAIL_WORTH_A_TRIP = 1500, 800
BETWEEN_TRIPS = 30 * 60         # seconds
BETWEEN_SALES, WORTH_SELLING = 5 * 60, 4         # with a nearly full bag; so many stacks a shop would buy
VOTE_TIME = 90
MAX_STOPS = 8
WORTH_A_TRIP, WORTH_SAVING = 4, 8
MOST_TO_SAVE = 3000
SPELL_WORTH = {"heal": 10, "raise": 9, "nuke": 8, "regen": 8, "guard all": 7, "guard": 6, "sleep": 6, "drain": 5}      # 4 for the others
# The reason comes first, so that the vote follows from it
VOTE = {"type": "object", "required": ["say", "vote"], "properties": {"say": {"type": "string"}, "vote": {"type": "string", "enum": ["yes", "no"]}}}


def decide(votes, leader):
    """The majority wins. On a tie the leader's own vote decides."""
    yes = sum(votes.values())
    no = len(votes) - yes
    return votes.get(leader, True) if yes == no else yes > no


class Trip:
    """A trip the party is voting on or making. The crew's `trip`; everyone looks at it."""

    def __init__(self, asker, reason, now, save_for=None):
        self.asker, self.reason, self.asked = asker, reason, now
        self.voters = 1
        self.to_ask, self.next_at = [], 0.0   # players still to be asked, one after another
        self.option = self.options = None   # what to do next, see goals.py
        self.idea = None                # a person's suggestion, see party.py
        self.person = None              # who suggested or ordered it
        self.votes = {asker: True}
        self.item = None                # what the asker needs
        self.save_for = save_for        # (player, item): the vote is about saving up, not a trip
        self.short = {}                 # who is waiting at the counter -> gil still needed
        self.giver = None
        self.plan = {}                  # player -> what to buy
        self.going = False
        self.stop, self.stop_since = None, 0.0
        self.visited, self.done = [], set()


class Shopping:
    """The part of Player that looks after its gear, spells and gil."""

    asked_for = None
    refused = {}                        # what didn't work -> until when
    give_order = None                   # gil the server owner told it to hand over
    next_gift = 0.0                     # after a failed trade, not again right away
    gift = None                         # a trade in progress: [other player, gil, step, since]

    def _shopping_reset(self):
        self.gift = None
        self.counter = None             # what the shop we are talking to sells: item -> (index, price)
        self.shop_step = self.shop_at = 0.0
        self.shop_tries = 0
        self.refused = {}
        self.next_tidy = time.monotonic() + 10

    # ---- what is it worth to me? ----

    def _usable(self, item, job=None, level=None):
        """The gear's details if this player can wear it now, or could on another job."""
        g, job = self.shops["gear"].get(item), job or self.me.job
        if g and g["level"] <= (level or self.me.level) and g["jobs"] >> (job - 1) & 1:
            if g["slot"] != 0 or g["skill"] in WEAPONS.get(job, ()):
                return g
        return None

    def _outfit(self, things):
        """{gear slot: (score, key, item)}: the best to wear out of [(key, item)]. The first of two equals wins.
        Some body armor leaves no room for a hat: it has to beat the best body armor and hat together."""
        plain, bulky = {}, {}
        for key, item in things:
            g = self._usable(item)
            if g:
                best = bulky if g.get("blocks") else plain
                if g["score"] > best.get(g["slot"], (0,))[0]:
                    best[g["slot"]] = (g["score"], key, item)
        for slot, choice in bulky.items():
            taken = [s for s in range(16) if self.shops["gear"][choice[2]]["blocks"] >> s & 1]
            if choice[0] > sum(plain.get(s, (0,))[0] for s in (slot, *taken)):
                plain = {s: c for s, c in plain.items() if s not in taken} | {slot: choice}
        return plain

    def _wants(self):
        """[(how much it matters, item, "scroll" or "gear")] for everything the shops sell."""
        me, found, now = self.me, [], time.monotonic()
        have = set(list(me.items.values()))
        # Spells it knows, or has a scroll for: the one a new mage starts with is a different item from the one in shops
        spells = me.spells | {self.shops["scrolls"][i] for i in have if i in self.shops["scrolls"]}
        total = lambda outfit: sum(score for score, _, _ in outfit.values())
        mine = [(i, i) for i in have]
        best = self._outfit(mine)
        for item in self.shops["sold"]:
            if item in have or self.refused.get(("buy", item), 0) > now:
                continue
            spell = self.shops["scrolls"].get(item)
            if spell:
                needed = self.shops["spells"][spell]["jobs"].get(me.job)
                if needed and needed <= me.level and spell not in spells and me.spells_known:
                    kind = self.shops["spells"][spell]["kind"]
                    found.append((SPELL_WORTH.get(kind, 4), item, "scroll"))
                continue
            g = self._usable(item)
            gain = total(self._outfit([*mine, (item, item)])) - total(best) if g else 0
            if gain > 0:
                # Of two pieces that matter as much, the better one
                found.append((7 * gain / max(best.get(0, (1,))[0], 1) if g["slot"] == 0 else min(gain, 6) + min(gain, 90) / 1000, item, "gear"))
        return sorted(found, reverse=True)

    def _keeping(self):
        """Inventory slots with things it wears, is about to use or needs for a mission."""
        me = self.me
        keep = set(me.worn.values()) | {slot for _, slot, _ in self._outfit(self._bag()).values()}
        for slot, item in list(me.items.items()):
            spell = self.shops["scrolls"].get(item)
            if spell and spell not in me.spells:
                keep.add(slot)          # it will play all the jobs one day
        for job, level in me.jobs.items():
            # Its weapon for every other job it has leveled
            arms = [(g["score"], slot) for slot, item in list(me.items.items()) if job != me.job and level > 1 and (g := self._usable(item, job, level)) and g["slot"] == 0]
            keep |= {max(arms)[1]} if arms else set()
        needed = self._mission_items()
        # The fireworks cost it nothing: selling them would make gil out of thin air
        return keep | {slot for slot, item in list(me.items.items()) if item in needed or item == FIREWORK}

    def _loot(self):
        """Inventory slots to sell to a shop. What brings more on the auction house goes there."""
        goods = self._goods()[:self._can_list()]
        if len(goods) > 1 and self.me.gil < 15:
            goods.pop()                 # the cheapest one pays the auction house fees for the rest
        keep = self._keeping() | self._part_stacks() | {slot for _, slot, _, _ in goods}
        return [slot for slot, item in list(self.me.items.items()) if slot not in keep and self.shops["sell"].get(item)]

    def _purse(self):
        """Gil in hand plus what the loot should fetch."""
        me = self.me
        return me.gil + sum(self.shops["sell"][me.items[s]] * me.counts.get(s, 1) for s in self._loot())

    def _team(self):
        """The players in the leader's party."""
        me = self.leader.me
        away = self.crew.away
        return [p for p in self.team if p.free and p is not away and (p is self.leader or p.me.id in me.party)]

    def _team_plan(self, only_gil=False):
        """{player name: [items]}: what the party's pooled gil should buy, most important first."""
        team, goal = self._team(), self.crew.goal
        money = sum(p.me.gil if only_gil else p._purse() for p in team)
        wants = [((p.name, item) == goal, worth, -self.shops["sold"][item], p.name, item) for p in team for worth, item, _ in p._wants()]
        plan, slots = {}, set()
        for is_goal, _, minus_price, name, item in sorted(wants, reverse=True):
            slot = (name, self.shops["gear"][item]["slot"]) if item in self.shops["gear"] else None
            if -minus_price > money:
                if is_goal:
                    break               # keep saving
                continue
            if slot is None or slot not in slots:
                plan.setdefault(name, []).append(item)
                money += minus_price
                slots.add(slot)
        return plan

    def _cost(self, items):
        return sum(self.shops["sold"][i] for i in items)

    # ---- keeping equipped ----

    def _bag(self):
        """[(inventory slot, item)], what it wears first."""
        worn = set(self.me.worn.values())
        return sorted(list(self.me.items.items()), key=lambda i: i[0] not in worn)

    def _tidy(self, now):
        """Puts loose crystals and the like into stacks, like the sort button. Loot takes a new slot each time otherwise."""
        me = self.me
        if now < self.next_tidy or self.gift or self.chore or self.counter is not None:
            return
        self.next_tidy = now + 60
        loose = [i for slot, i in list(me.items.items()) if me.counts.get(slot, 1) < self.shops["stack"].get(i, 1)]
        if len(loose) > len(set(loose)):
            self.send(0x03A, bytes(4))

    def _equip(self):
        """Wears the best it has and learns scrolls. False while it has to stand still."""
        me, now = self.me, time.monotonic()
        if now < self.casting_until:
            return False
        for where, (_, slot, item) in self._outfit(self._bag()).items():
            if me.items.get(me.worn.get(where)) != item and self.refused.get((where, slot), 0) < now:
                self.send(0x050, bytes([slot, where, 0, 0]))
                self.refused[where, slot] = now + 60
                log.info("putting on %s", self.shops["names"].get(item, item))
        for slot, item in list(me.items.items()):
            spell = self.shops["scrolls"].get(item)
            level = spell and self.shops["spells"][spell]["jobs"].get(me.job)
            if level and level <= me.level and spell not in me.spells and self.refused.get(("learn", slot), 0) < now:
                self.send(0x037, struct.pack("<IIHBxI", me.id, 0, me.index, slot, 0))
                self.refused["learn", slot] = now + 60
                self.casting_until = now + 6
                log.info("learning %s", self.shops["spells"][spell]["name"])
                return False
        return True

    # ---- asking the party ----

    def _why(self, item):
        spell = self.shops["scrolls"].get(item)
        if not spell:
            return ""
        s = self.shops["spells"][spell]
        return f"I'm a {self.job_name()} and don't know {s['name'].replace('_', ' ').title()} yet, which my job can learn from level {s['jobs'][self.me.job]}. "

    def _ask_with(self, item, price):
        """What has to be in the question, so that the others know who needs what."""
        self.asked_for = item
        return (self.shops["names"].get(item), str(price), *([self.job_name()] if item in self.shops["scrolls"] else []))

    def _not_for_me(self, trip):
        """Tells a voter whose item it is."""
        asker = next((p for p in self.team if p.name == trip.asker), None)
        if not asker or not trip.item or asker is self:
            return ""
        name = self.shops["names"].get(trip.item, "item")
        fact = f"The {name} is for {asker.name}, the {asker.job_name()}, and nobody else. It is not for you"
        spell = self.shops["scrolls"].get(trip.item)
        if spell:
            title = self.shops["spells"][spell]["name"].replace("_", " ").title()
            fact += f": you already know {title}, and it would let {asker.name} use {title} too" if spell in self.me.spells else f", and it would let {asker.name} use {title}"
        return fact + ". "

    def _belongings(self):
        """What it knows and wears, in words."""
        me, facts = self.me, []
        if me.spells_known:
            known = [self.shops["spells"][s]["name"].replace("_", " ").title() for s in sorted(me.spells) if s in self.shops["spells"]]
            if known:
                facts.append("spells you already know, so you don't need their scrolls: " + ", ".join(known))
        worn = [self.shops["names"].get(me.items.get(slot)) for slot in me.worn.values()]
        if any(worn):
            facts.append("you wear: " + ", ".join(w for w in worn if w))
        return facts

    def _need(self):
        """What this player wants to ask the party: (words, what to save for or None), or None."""
        crew, names, sold = self.crew, self.shops["names"], self.shops["sold"]
        worth = {item: w for w, item, _ in self._wants()}
        now = time.monotonic()
        if now > crew.next_sale and len(self.me.items) >= BAG_NEARLY_FULL and len(self._loot()) >= WORTH_SELLING:
            return "My bag is nearly full. Can we go to town so I can sell some of this?", None, ("bag", "town")
        if now > crew.next_trip:
            mine = [i for i in self._team_plan().get(self.name, []) if worth.get(i, 0) >= WORTH_A_TRIP]
            if mine and (not crew.goal or (self.name, mine[0]) == crew.goal):
                item = mine[0]
                shop = next(s for s in self.shops["shops"] if s["key"] == self._best_shop(item))
                pay = "I can pay for it" if sold[item] <= self._purse() else "we have enough if we pool our gil"
                return f"{self._why(item)}I need a {names.get(item)} ({sold[item]} gil {_at(shop)}) and {pay}. Trip to town?", None, self._ask_with(item, sold[item])
            if self._waiting_gil() >= MAIL_WORTH_A_TRIP:
                return f"My things should have sold on the auction house by now, for about {self._waiting_gil()} gil. Can we go and pick it up?", None, ("auction",)
            if self._goods_worth() >= GOODS_WORTH_A_TRIP:
                return f"I have things to sell on the auction house, worth about {self._goods_worth()} gil. Trip to town?", None, ("auction",)
            if self.leader is self and self._needs_signet() and self.me.level >= 3:
                return "Our Signet has worn off, so we get no crystals. Can we stop by the city guard in town?", None, ("Signet",)
        if not crew.goal and now > crew.next_saving:
            together = sum(p._purse() for p in self._team())
            dear = [(sold[i], i) for i, w in worth.items() if w >= WORTH_SAVING and together < sold[i] <= MOST_TO_SAVE]
            if dear:
                price, item = min(dear)
                return f"{self._why(item)}I need a {names.get(item)}. It costs {price} gil and we have about {together} together. Can we save up for it?", (self.name, item), self._ask_with(item, price)
        return None

    def _raise_need(self, now):
        """Tells the party when it needs something, unless a question is open already."""
        crew = self.crew
        if not self.team or crew.company or crew.trip or crew.moogle or self._job_due() or (len(self.team) > 1 and len(self.me.party) < 2) or now < self.next_check:
            return
        self.next_check = now + random.uniform(15, 25)
        if len(self._team()) < sum(1 for p in self.team if p.free):
            return                      # someone is still joining
        if crew.goal and crew.goal[0] == self.name and crew.goal[1] not in [i for _, i, _ in self._wants()]:
            log.info("the party doesn't need to save any more")
            crew.goal = None
        if self._go_alone(now):
            return
        found = self._need()
        if not found:
            return
        words, save_for, must = found
        item, self.asked_for = self.asked_for, None
        log.info("asks the party: %s", words)
        crew.trip = Trip(self.name, words, now, save_for)
        crew.trip.item = item
        self._say_to_party(now, words, must)
        self._open_vote(now, crew.trip, [p for p in self._team() if p is not self])

    # ---- shopping alone ----

    def _alone(self):
        """True while this player is on its way to a shop by itself."""
        return bool(self.solo) or bool(self.team and self.crew.errand and self.crew.errand.going and self.crew.away is self)

    def _go_alone(self, now):
        """One player of a full party may go shopping alone, if it can pay and the others can fight on without it."""
        crew, me = self.crew, self.me
        team = self._team()
        if len(me.items) >= BAG or crew.away or crew.moogle or self._doing() == "mission" or now < crew.next_errand or self.leader is self or len(me.party) != 6 or len(team) != 6:
            return False
        if crew.goal and crew.goal[0] != self.name:
            return False                # everyone's gil is spoken for
        from .party import can_fight_on
        if not can_fight_on([(p.me.job, p.me.spells) for p in team if p is not self]):
            return False
        # Prices differ a little with how the nation ranks
        item = next((i for worth, i, _ in self._wants() if worth >= WORTH_A_TRIP and self.shops["sold"][i] * 1.1 + 2 <= me.gil and self._best_shop(i)), None)
        if not item:
            return False
        name = self.shops["names"].get(item)
        shop = next(s for s in self.shops["shops"] if s["key"] == self._best_shop(item))
        errand = Trip(self.name, f"needs a {name}", now)
        errand.item, errand.plan, errand.stop, errand.going = item, {self.name: [item]}, self._place_of(shop), True
        if not errand.stop:
            return False
        crew.errand = errand
        log.info("goes shopping alone for a %s at %s", name, shop["name"])
        self._say_to_party(now, f"I have enough gil for a {name}, so I'm going to {_shop_name(shop)} on my own. You can fight on without me, and I'll come back right after.",
                           (name,), turns=1, urgency=1)
        return True

    def _run_errand(self, now):
        """Walks to the shop. _shop does the buying, and marks it as done."""
        if self.solo:
            return self._run_solo(now)
        errand = self.crew.errand
        if self.name in errand.done:
            errand.going = False        # from here on it follows the leader again
            got = errand.item in self.me.items.values() or self.shops["scrolls"].get(errand.item) in self.me.spells
            log.info("done shopping alone, %s", "got it" if got else "without it")
            self._say_to_party(now, "I'm done shopping and on my way back to you." if got else "I couldn't get it after all. I'm on my way back to you.", ("back",))
            return
        self._walk_to_shop(now, errand)

    def _walk_to_shop(self, now, errand):
        if self.nav_zone != errand.stop["zone"]:
            self._travel(errand.stop["zone"])
        elif not errand.stop_since:
            if distance(self.me.pos, errand.stop["pos"]) < 6:
                errand.stop_since = now
            else:
                self._go(errand.stop["pos"])

    def _back_from_errand(self, now):
        """The leader's job: the errand is over once the player is back with the party."""
        crew = self.crew
        p = crew.away
        if p and not crew.errand.going and p.me.zone == self.me.zone and distance(p.me.pos, self.me.pos) < 25:
            log.info("%s is back", p.name)
            crew.errand, crew.next_errand = None, now + 60

    def _open_vote(self, now, trip, voters):
        """Everyone gets asked in turn, so they can react to each other. The leader is last, knowing how the others feel."""
        leader = self.leader
        trip.to_ask = random.sample(voters, len(voters))
        trip.to_ask.sort(key=lambda p: p is leader)
        trip.voters = len(trip.votes) + len(voters)
        self._next_voter(now, trip, 4)

    def _next_voter(self, now, trip, wait):
        trip.next_at = now + wait
        while trip.to_ask:
            p = trip.to_ask.pop(0)
            if p.free:
                p.asked_to_vote = trip
                return
            trip.voters -= 1

    def new_question(self, now, reason):
        return Trip(self.name, reason, now)

    def _vote(self, now):
        """Asks this player's model what it thinks of the trip."""
        trip, self.asked_to_vote = self.asked_to_vote, None
        if trip.options:
            return self._choose(trip)
        mine = [self.shops["names"].get(i, "?") for i in self._team_plan().get(self.name, [])]
        facts = f"You could buy {', '.join(mine[:3])} there yourself." if mine else "You don't need anything from the shops yourself right now."
        if trip.idea:
            facts = self._idea_facts(trip)
        self.brain.ask(self.answers, ("vote", trip), self._persona(to_party=True), self._party_history() + [{"role": "user", "content":
            f"({'' if trip.idea else trip.asker + ' says to the party: '}\"{trip.reason}\" {self._not_for_me(trip)}{facts} The party's goal is levelling. "
            + ("" if trip.idea else "Better gear and spells make that faster and safer, and you share your gil with each other. ") + "Afterwards you all go back to levelling. "
            "'say' is what you tell the party: whether you are for or against it, and why, as one short line. React to what the others said if you like, but don't repeat them. 'vote' is yes or no, and has to match what you said.)"}], VOTE, 1)

    def _voted(self, now, trip, answer):
        if trip.options:
            return self._chosen(now, trip, answer)
        agree = answer.get("vote") != "no" if isinstance(answer, dict) else True
        trip.votes[self.name] = agree
        words = clean(answer.get("say"), self.name) if isinstance(answer, dict) else ""
        if self.crew.trip is trip:
            answer = "Yes" if agree else "No"
            if not re.search(rf"\b{answer}\b", words, re.I):
                words = f"I vote {answer.lower()}. {words}".strip()
            self.outbox.append((now + 0.5, PARTY, None, words))
            self._next_voter(now, trip, random.uniform(2.5, 4))
        log.info("votes %s", "yes" if agree else "no")

    # ---- the leader runs the trip ----

    def _lead_trip(self, now):
        """True while there is a trip to vote on or make."""
        trip = self.crew.trip
        if not trip:
            return False
        if not trip.going:
            if len(trip.votes) < trip.voters and now - trip.asked < VOTE_TIME:
                return False        # carry on levelling while they think
            if trip.options:
                self._settle_choice(now, trip)
                return False
            yes = sum(trip.votes.values())
            no = len(trip.votes) - yes
            agreed = decide(trip.votes, self.name)
            tie = "It was a tie, so as the leader you decided. " if yes == no else ""
            if trip.idea:
                self._settle_idea(now, trip, agreed, f"{yes} to {no}", yes == no)
                return False
            if not agreed:
                self._say_to_party(now, (tie + "You decided to keep leveling and leave it for later.") if tie else "Most of us want to keep leveling, so let's leave that for later.", fallback="Let's keep leveling for now and do that later.")
                log.info("the party said no, %d of %d", yes, len(trip.votes))
                self.crew.trip = None
                if trip.save_for:
                    self.crew.next_saving = now + 20 * 60
                else:
                    self.crew.next_trip = self.crew.next_sale = now + 10 * 60
                return False
            if trip.save_for:
                self.crew.goal, self.crew.trip = trip.save_for, None
                price = self.shops["sold"][self.crew.goal[1]]
                self._say_to_party(now, tie + f"We agreed to save up for it. We need {price} gil, so let's hunt things that pay.", (str(price),), fallback=f"OK, we save up for it. We need {price} gil.")
                log.info("saving %d gil for %s", price, self.crew.goal)
                return False
            trip.going = True
            self._say_to_party(now, tie + "We are going to town together now, and then back to leveling.", ("town",), fallback="OK, off to town together. Then back to leveling.")
            log.info("the party agreed, %d of %d", yes, len(trip.votes))
        if trip.stop:
            here = [p for p in self._team() if p.me.zone == self.me.zone]
            finished = all(p.name in trip.done for p in here)
            if finished or (trip.stop_since and now - trip.stop_since > 120):
                trip.visited.append(trip.stop["key"])
                trip.stop, trip.stop_since, trip.done, trip.short, trip.giver = None, 0.0, set(), {}, None
        if not trip.stop:
            trip.stop = self._next_stop(trip)
            if not trip.stop:
                self._say_to_party(now, "That's all the shopping. Back to leveling.")
                log.info("the trip is over after %d shops", len(trip.visited))
                self.crew.trip, self.crew.next_trip, self.crew.next_sale = None, now + BETWEEN_TRIPS, now + BETWEEN_SALES
                return False
            log.info("next shop: %s", trip.stop["name"])
        if self.nav_zone != trip.stop["zone"]:
            self._travel(trip.stop["zone"])
        elif not trip.stop_since:
            if distance(self.me.pos, trip.stop["pos"]) < 6:
                trip.stop_since = now
            elif not self._go(trip.stop["pos"]):
                log.warning("can't get to %s", trip.stop["name"])
                trip.visited.append(trip.stop["key"])
                trip.stop = None
        return True

    def _town_trip(self, now, why):
        """A trip that was already part of what they agreed on."""
        trip = self.crew.trip = self.new_question(now, why)
        trip.going = True
        self._say_to_party(now, f"Let's go to town and {why}.", ("town",), urgency=1)
        log.info("to town: %s", why)

    def _next_stop(self, trip):
        return self._next_chore(trip) or self._next_shop(trip) or self._last_chore(trip)

    def _next_shop(self, trip):
        if len(trip.visited) >= MAX_STOPS:
            return None
        team = self._team()
        trip.plan = self._team_plan()
        lists = list(trip.plan.values())
        # One shop to sell the loot, also after the auction house: that takes only a part of it
        real = {s["key"] for s in self.shops["shops"] if not s.get("kind")}
        selling = not real & set(trip.visited) and any(p._loot() for p in team)
        scored = []
        for s in self.shops["shops"]:
            if s["key"] in trip.visited:
                continue
            buyers = sum(any(self._best_shop(i) == s["key"] for i in wanted) for wanted in lists)
            s = self._place_of(s) if buyers else s
            if s and s["zone"] and (buyers or selling and not s.get("far")):
                near = s["zone"] == self.nav_zone
                scored.append((near, buyers, -distance(s["pos"], self.me.pos) if near else 0, s["key"], s))
        return max(scored, key=lambda x: x[:4])[4] if scored else None

    def _best_shop(self, item):
        return min(((s["stock"][item], s["key"]) for s in self.shops["shops"] if item in s["stock"]), default=(0, None))[1]

    def _place_of(self, shop):
        """A shop as it is, and for the auction house its nearest counter."""
        return shop if shop["zone"] else self._nearest(self.shops["counters"], shop["kind"], shop["name"])

    # ---- at the counter ----

    def on_shop_list(self, now, stock):
        self.counter = (self.counter or {}) | stock

    def _shop(self, now):
        """At the trip's current stop: walk up, talk, sell, buy. True while busy with that."""
        trip = self.solo or self.crew.errand if self._alone() else self.crew.trip if self.team else None
        if not trip or not trip.stop or not trip.stop_since or self.name in trip.done or self.nav_zone != trip.stop["zone"]:
            self.counter, self.shop_tries, self.chore = None, 0, None
            return False
        shop, me = trip.stop, self.me
        if distance(me.pos, shop["pos"]) > 5.5:
            if not self.path:
                self._go(shop["pos"])
            if self.path and distance(me.pos, self.path[-1]) > 0.5:
                return False        # still walking there
        self.path = []
        if now < self.shop_at:
            return True
        self.shop_at = now + random.uniform(0.9, 1.6)
        self._face(shop["pos"])
        if shop.get("kind"):
            return self._do_chore(now, trip)
        if self.counter is None:
            if me.event and shop["menu"] is not None:
                entity, index, zone, number = me.event
                self.send(0x05B, struct.pack("<IIHHHH", entity, shop["menu"], index, 0, zone, number))
                me.event = self.event_since = None
                self.shop_at = now + 2
            elif self.shop_tries >= 3:
                log.warning("%s didn't answer", shop["name"])
                trip.done.add(self.name)
            else:
                self.shop_tries += 1
                self.send(0x01A, struct.pack("<IHH4I", shop["npc"], shop["npc"] & 0xFFF, 0, 0, 0, 0, 0))
                self.shop_at = now + 2
            return True
        missing = [i for i in shop["stock"] if i not in self.counter]
        if missing:
            # Some goods depend on how the nation ranks. New dicts, because the other players are reading these.
            shop["stock"] = {i: p for i, p in shop["stock"].items() if i in self.counter}
            self.shops["sold"] = cheapest(self.shops["shops"])
        for slot in self._loot():
            if self.refused.get(("sell", slot, me.items[slot]), 0) < now:
                self.refused["sell", slot, me.items[slot]] = now + 60
                self.send(0x084, struct.pack("<IHBx", me.counts.get(slot, 1), me.items[slot], slot))
                self.send(0x085, struct.pack("<HH", 1, 0))
                return True
        mine = [i for i in trip.plan.get(self.name, []) if i in self.counter and i not in me.items.values() and self.refused.get(("buy", i), 0) < now]
        if mine and len(me.items) >= BAG:
            log.info("no room in the bag for a %s", self.shops["names"].get(mine[0]))
            mine = []
        for item in mine:
            index, price = self.counter[item]
            if price <= me.gil:
                self.refused["buy", item] = now + 120
                self.send(0x083, struct.pack("<IHHB3x", 1, 0, index, 0))
                self._remember(f"bought a {self.shops['names'].get(item, item)} for {price} gil")
                self.counts["bought"] += 1
                if trip is self.crew.trip:
                    self._react(now, f"You just bought the {self.shops['names'].get(item)} you wanted. Be glad, and thank the others if they chipped in.", 0.7)
                trip.short.pop(self.name, None)
                self.shop_at = now + 2
                return True
        if mine and trip is self.crew.trip and now - trip.stop_since < 90:
            trip.short[self.name] = self.counter[mine[0]][1] - me.gil
            return True                 # waiting for the others to chip in
        trip.short.pop(self.name, None)
        trip.done.add(self.name)
        self.counter, self.shop_tries = None, 0
        return True

    # ---- pooling gil ----

    def _pool(self, now):
        """Hands spare gil to a teammate waiting at the counter. True while busy with a trade."""
        if self.gift:
            other, gil, step, since = self.gift
            if now - since > 15:
                log.info("the trade with %s didn't work", other.name)
                self.send(*TRADE_CANCEL)
                self._gift_over()
            elif step == "offer" and now - since > 1:
                self.send(TRADE_OFFER, struct.pack("<IHBB", gil, GIL, 0, 0))
                self.gift = [other, gil, "accept", now]
            elif step == "accept" and now - since > 1.5:
                self.send(TRADE_ANSWER, struct.pack("<IHH", TRADE_ACCEPT, 0, 0))
                self.gift = [other, gil, "wait", now]
            return True
        if self.give_order:
            return self._hand_over_gil(now)
        trip = self.crew.trip if self.team else None
        if now < self.next_gift or not trip or not trip.short or trip.giver or self.name in trip.short or self.nav_zone != trip.stop["zone"]:
            return False
        if self.counter is not None and self.name not in trip.done:
            return False                # own business first
        spare = self.me.gil - self._cost(trip.plan.get(self.name, []))
        name, missing = next(iter(trip.short.items()))
        other = next((p for p in self.team if p.name == name), None)
        if spare < 1 or missing < 1 or not other or other.gift or other.me.id not in self.me.entities:
            return False
        if distance(other.me.pos, self.me.pos) > 4:
            if not self.path:
                self._go(other.me.pos)
            return False
        trip.giver = self.name
        self.gift = [other, min(spare, missing), "ask", now]
        self.send(TRADE_REQUEST, struct.pack("<IHH", other.me.id, other.me.index, 0))
        return True

    def _hand_over_gil(self, now):
        """Does what the owner said: walks up to the teammate and trades the gil."""
        order = self.give_order
        other, gil = order["to"], min(order["gil"], self.me.gil)
        if now > order["until"] or gil < 1 or other not in self.team or not other.online:
            log.info("couldn't give %s the gil", other.name)
            self.give_order = None
            if order["owner"]:
                self.report = (order["owner"], order["channel"], f"I couldn't give {other.name} the gil. We didn't get together in time.", (other.name,))
            return False
        busy = other.gift or other.target or other.me.dead or any(p.gift and p.gift[0] is other for p in self.team)
        if busy or other.me.zone != self.me.zone or other.me.id not in self.me.entities:
            return False
        if distance(other.me.pos, self.me.pos) > 4:
            if not self.path:
                self._go(other.me.pos)
            return False
        self.path = []
        self.gift = [other, gil, "ask", now]
        self.send(TRADE_REQUEST, struct.pack("<IHH", other.me.id, other.me.index, 0))
        return True

    def _accept_gil(self, now):
        """A teammate opened a trade."""
        other = next((p for p in self.team if p.gift and p.gift[0] is self and p.me.id == self.net.asked_by), None)
        if not other and self.visit and self.net.asked_by == self.visit["number"]:
            other = NS(name=self.visit["name"], me=NS(id=self.visit["number"]))     # a shopkeeper of its nation
        if not other or self.gift:
            return self.send(*TRADE_CANCEL)
        self.gift = [other, 0, "open", now]
        self.send(TRADE_ANSWER, struct.pack("<IHH", TRADE_START, 0, 0))

    def on_trade_state(self, now, id, state):
        if not self.gift:
            return
        other, gil, step, _ = self.gift
        if state == 0 and step == "ask":
            self.gift = [other, gil, "offer", now]
        elif state == 9:
            if gil:
                log.info("gave %s %d gil", other.name, gil)
                self._remember(f"gave {other.name} {gil} gil")
                self.counts["gil_shared"] += gil
                if self.give_order and self.give_order["to"] is other:
                    if self.give_order["owner"]:
                        self.report = (self.give_order["owner"], self.give_order["channel"], f"Done, I gave {other.name} {gil} gil.", (other.name, str(gil)))
                    self.give_order = None
                    other.next_check = self.crew.next_errand = 0.0      # it may have enough now
            elif self.visit and other.me.id == self.visit["number"]:
                self._visit_over(helped=True)
            self._gift_over()
        elif state not in (0, 2, 3):
            log.info("the trade with %s was called off (%d)", other.name, state)
            self.next_gift = now + 45
            self._gift_over()

    def on_trade_offer(self, now, count, item):
        if self.gift and self.gift[2] == "open" and item == GIL and count:
            self.gift = [self.gift[0], 0, "accept", now]

    def _gift_over(self):
        trip = self.crew.trip
        if trip and self.gift[1]:
            trip.giver = None
        self.gift = None


def _shop_name(shop):
    return shop["name"] if shop.get("kind") else f"{shop['name']}'s shop"


def _at(shop):
    return f"on {shop['name']}" if shop.get("kind") else f"at {shop['name']}'s"


def cheapest(shops):
    """{item: lowest price}"""
    sold = {}
    for shop in shops:
        for item, price in shop["stock"].items():
            sold[item] = min(price, sold.get(item, price))
    return sold


def load(data, zones):
    """catalogue.json for the shops in these zones, with number keys and a price for everything sold somewhere."""
    data["shops"] = [s for s in data["shops"] if s["zone"] in zones or s.get("far")]
    for part in ("spells", "scrolls", "gear", "sell", "names", "auction", "stack", "all_names", "bids"):
        data[part] = {int(k): v for k, v in data[part].items()}
    for s in data["spells"].values():
        s["jobs"] = {int(k): v for k, v in s["jobs"].items()}
    for shop in data["shops"]:
        shop["stock"] = {int(k): v for k, v in shop["stock"].items()}
    for part in ("counters", "guards"):
        data[part] = [p for p in data[part] if p["zone"] in zones]
    data["vendors"] = {s["npc"] for s in data["shops"] + data["guards"]} | {p["npc"] for p in data["people"].values()}
    if data["counters"]:                # the auction house is one more shop, with counters in many places
        data["shops"].append(dict(key="bids", kind="bids", name="the auction house", npc=None, zone=None, pos=None, menu=None, stock=data["bids"]))
    data["sold"] = cheapest(data["shops"])
    return data
