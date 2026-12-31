"""Errands in town that have nothing to do with shops: the auction house, the mail with what was sold there, and Signet.

Things are listed for what the server's auction bot pays, taken from catalogue.json. Nothing a person says
can change a price or put something up for sale, and nothing can be mailed: net.py only lets them take mail.
"""
import json
import logging
import random
import struct
import time
from pathlib import Path

log = logging.getLogger("town")
SHORT_OF_GIL, NEARLY_FULL, BAG = 150, 26, 30
MOST_LISTED = 7                 # the server's limit
SIGNET_LASTS = 4 * 3600
SOLD_AFTER = 65 * 60            # the auction bot buys after a random pause of up to an hour
AUCTION, MAIL = 0x04E, 0x04D
ASK_FEE, OPEN_AUCTION, LIST, BID = 0x04, 0x0A, 0x0B, 0x0E
MAIL_LOOK, MAIL_CHECK, MAIL_RECEIVE, MAIL_TAKE, MAIL_OPEN, MAIL_CLOSE = 0x01, 0x05, 0x06, 0x0A, 0x0E, 0x0F


def auction(command, number, param):
    return struct.pack("<Bbbb", command, number, 0, 0) + param.ljust(12, b"\0") + bytes(40)


def fee(price, whole):
    """What the server charges for putting something up."""
    return int((4 + price * 0.005) if whole else (1 + price * 0.01)) + 1


def mail(command, box=-1, slot=-1, work=-1):
    return struct.pack("<Bbbbi4b16x", command, box, slot, work, -1, 0, 0, 0, 0)


class Town:
    """The part of Player that sells on the auction house and looks after its Signet."""

    chore = None                    # the steps of the errand it is doing

    # ---- remembered between restarts ----

    def _recall(self):
        self.memory_file = Path(self.c["data_dir"]) / f"{self.name}.memory" if self.c.get("data_dir") else None
        try:
            self.memory = json.loads(self.memory_file.read_text())
        except (AttributeError, OSError, ValueError):
            self.memory = {}

    def _keep(self, key, value):
        self.memory[key] = value
        if self.memory_file:
            self.memory_file.write_text(json.dumps(self.memory))

    # ---- what is there to do? ----

    def _part_stacks(self):
        """Inventory slots with crystals and the like that it keeps until the stack is full, unless it is short of gil or room."""
        me, shops = self.me, self.shops
        if me.gil < SHORT_OF_GIL or len(me.items) >= NEARLY_FULL:
            return set()
        return {slot for slot, item in list(me.items.items()) if me.counts.get(slot, 1) < shops["stack"].get(item, 1) and shops["auction"].get(item, (0, 0))[1]}

    def _goods(self):
        """[(worth, slot, item, whole stack?)] for what sells better on the auction house than to a shop."""
        me, shops, found = self.me, self.shops, []
        keep = self._keeping() | self._part_stacks()
        for slot, item in list(me.items.items()):
            single, stack = shops["auction"].get(item, (0, 0))
            count, size = me.counts.get(slot, 1), shops["stack"].get(item, 1)
            if slot in keep:
                continue
            whole = size > 1 and count == size and stack >= single
            price = stack if whole else single
            if price >= 30 and price * 0.98 > 1.1 * shops["sell"].get(item, 0) * (count if whole else 1):
                found.append((price, slot, item, whole))
        return sorted(found, reverse=True)

    def _can_list(self):
        """How many of its goods it keeps for the auction house. With a nearly full bag only what it can put up now: a shop gets the rest."""
        if len(self.me.items) < NEARLY_FULL:
            return MOST_LISTED
        return max(0, MOST_LISTED - sum(time.time() - s["at"] < 24 * 3600 for s in self.memory.get("sales", [])))

    def _goods_worth(self):
        return sum(g[0] for g in self._goods()[:MOST_LISTED])

    def _waiting_gil(self):
        """What should have been sold by now, and waits in the mail."""
        return sum(s["price"] for s in self.memory.get("sales", []) if time.time() - s["at"] > SOLD_AFTER)

    def _needs_signet(self):
        return time.time() - self.memory.get("signet", 0) > SIGNET_LASTS

    def _next_chore(self, trip):
        """The auction house comes before the shops, because it brings gil. Signet comes last, on the way out."""
        team = self._team()
        if "auction" not in trip.visited and any(p._goods() or p._waiting_gil() for p in team):
            # Nobody can pay the fee: sell something small to a shop first
            if not trip.visited and any(p._goods() for p in team) and max(p.me.gil for p in team) < 20 and not any(p._waiting_gil() for p in team):
                shop = self._next_shop(trip)
                if shop:
                    return shop
            return self._nearest(self.shops["counters"], "auction", "the auction house")
        return None

    def _last_chore(self, trip):
        if "signet" not in trip.visited and any(p._needs_signet() for p in self._team()):
            return self._nearest(self.shops["guards"], "signet", "the city guard")
        return None

    def _nearest(self, places, kind, name):
        def zones_away(p):
            way = self.world.way(self.nav_zone, p["zone"], self.me.pos)
            return 99 if way is None else len(way)
        if not places:
            return None
        zone = min({p["zone"] for p in places}, key=lambda z: zones_away({"zone": z}))
        place = random.choice([p for p in places if p["zone"] == zone])
        return place | {"pos": self.world.approach(zone, tuple(place["pos"])), "key": kind, "kind": kind, "name": name, "stock": {}, "menu": None}

    # ---- doing it ----

    def _do_chore(self, now, trip):
        """One step of the errand at this stop. Always True: busy."""
        if self.chore is None:
            kind = trip.stop["kind"]
            self.chore = self._auction_steps() if kind == "auction" else self._bid_steps(trip) if kind == "bids" else self._signet_steps(trip.stop)
        try:
            self.shop_at = now + next(self.chore)
        except StopIteration:
            self.chore = None
            trip.done.add(self.name)
        return True

    def _empty_mailbox(self, wanted, room=lambda: True):
        """Takes what is in the mail from these senders. It holds eight things at a time; more may be waiting behind those."""
        self.send(MAIL, mail(MAIL_OPEN))
        yield 1.0
        for _ in range(5):
            self.mailbox, self.new_mail, taken = {}, 0, 0
            self.send(MAIL, mail(MAIL_LOOK, 1))
            yield 1.0
            self.send(MAIL, mail(MAIL_CHECK, 1))
            yield 1.5
            for slot in [s for s in range(8) if s not in self.mailbox][:self.new_mail]:
                self.send(MAIL, mail(MAIL_RECEIVE, 1, slot, 1))
                yield 0.8
            for slot in [s for s, sender in self.mailbox.items() if wanted(sender)]:
                if not room():
                    break
                self.send(MAIL, mail(MAIL_TAKE, 1, slot))
                taken += 1
                yield 0.8
            if taken < 8:
                break
        self.send(MAIL, mail(MAIL_CLOSE))
        yield 1.0

    def _auction_steps(self):
        me = self.me
        # The mail first: gil from earlier sales, which also pays the fees
        before = me.gil
        yield from self._empty_mailbox(lambda sender: sender.startswith("AH"))
        if me.gil > before:
            log.info("%d gil from the auction house", me.gil - before)
            self.counts["auction_gil"] += me.gil - before
            self._remember(f"got {me.gil - before} gil for things sold on the auction house")
            self._react(time.monotonic(), f"Your things sold on the auction house for {me.gil - before} gil. Tell them.", 0.8)
            self._keep("sales", [s for s in self.memory.get("sales", []) if time.time() - s["at"] <= SOLD_AFTER])
        self.send(AUCTION, auction(OPEN_AUCTION, -1, b""))
        yield 1.0
        sales = [s for s in self.memory.get("sales", []) if time.time() - s["at"] < 24 * 3600]
        listed = []
        while len(sales) < MOST_LISTED:
            wanted = [g for g in self._goods() if self.refused.get(("list", g[1]), 0) < time.monotonic()]
            goods = [g for g in wanted if fee(g[0], g[3]) <= me.gil]
            if not goods:
                if not wanted or not self._borrow(fee(wanted[0][0], wanted[0][3]) - me.gil):
                    break
                had = me.gil
                for _ in range(30):
                    yield 1.0
                    if me.gil > had:
                        break
                else:
                    break
                continue
            price, slot, item, whole = goods[0]
            count = me.counts.get(slot, 1)
            stacks = 0 if whole else 1
            self.send(AUCTION, auction(ASK_FEE, -1, struct.pack("<IHHI", price, slot, item, stacks)))
            yield random.uniform(1.0, 2.0)
            self.send(AUCTION, auction(LIST, len(sales), struct.pack("<IHHI", price, slot, 0, stacks)))
            yield 2.0
            if me.items.get(slot) == item and me.counts.get(slot, 1) == count:
                self.refused["list", slot] = time.monotonic() + 600     # it didn't go up
                continue
            sales.append(dict(item=item, price=price, at=time.time()))
            self._keep("sales", sales)
            listed.append(item)
            self.counts["listed"] += 1
            log.info("put %s%s on the auction house for %d gil", self.shops["all_names"].get(item, item), " (stack)" if whole else "", price)
        if listed:
            names = ", ".join(dict.fromkeys(self.shops["all_names"].get(i, "something") for i in listed))
            self._remember(f"put {names} on the auction house")
            self._react(time.monotonic(), f"You just put {names} on the auction house. Say so.", 0.6)

    def _bid_steps(self, trip):
        """Buys the gear it planned on the auction house, at the price in catalogue.json."""
        me, names = self.me, self.shops["names"]
        self.send(AUCTION, auction(OPEN_AUCTION, -1, b""))
        yield 1.0
        for item in [i for i in trip.plan.get(self.name, []) if self._best_shop(i) == "bids"]:
            price = self.shops["bids"][item]
            if item in me.items.values() or self.refused.get(("buy", item), 0) > time.monotonic():
                continue
            if len(me.items) >= BAG:
                log.info("no room in the bag for a %s", names.get(item))
                break
            while price > me.gil and trip is self.crew.trip and time.monotonic() - trip.stop_since < 90:
                trip.short[self.name] = price - me.gil      # waiting for the others to chip in
                yield 1.0
            trip.short.pop(self.name, None)
            if price > me.gil:
                continue
            self.send(AUCTION, auction(BID, 0, struct.pack("<IHHI", price, item, 0, 1)))
            for _ in range(5):
                yield 1.0
                if item in me.items.values():
                    log.info("bought a %s on the auction house for %d gil", names.get(item), price)
                    self._remember(f"bought a {names.get(item)} on the auction house for {price} gil")
                    self.counts["bought"] += 1
                    if trip is self.crew.trip:
                        self._react(time.monotonic(), f"You just bought the {names.get(item)} you wanted on the auction house. Be glad, and thank the others if they chipped in.", 0.7)
                    break
            else:
                self.refused["buy", item] = time.monotonic() + 1800
                log.info("the auction house had no %s for %d gil", names.get(item), price)
        trip.short.pop(self.name, None)

    def _borrow(self, gil):
        """Asks the teammate with the most gil for the auction house fee. True if someone is going to hand it over."""
        others = [p for p in self._team() if p is not self and p.me.gil >= gil and not p.gift and not p.give_order and p.me.zone == self.me.zone]
        if not others:
            return False
        lender = max(others, key=lambda p: p.me.gil)
        now = time.monotonic()
        lender.give_order = {"to": self, "gil": gil, "until": now + 28, "owner": None, "channel": None}
        log.info("asks %s for %d gil to pay the fee", lender.name, gil)
        self._say_to_party(now, f"Can you lend me {gil} gil for the auction house fee, {lender.name}?", (lender.name, str(gil)), urgency=1)
        return True

    def _signet_steps(self, guard):
        for _ in range(3):
            if not self.me.event:
                self.send(0x01A, struct.pack("<IHH4I", guard["npc"], guard["npc"] & 0xFFF, 0, 0, 0, 0, 0))
                yield 2.5
            if self.me.event:
                entity, index, zone, number = self.me.event
                self.send(0x05B, struct.pack("<IIHHHH", entity, 1 if entity == guard["npc"] else 0, index, 0, zone, number))
                self.me.event = self.event_since = None
                if entity == guard["npc"]:
                    self._keep("signet", time.time())
                    log.info("got Signet")
                    yield 1.0
                    return
                yield 1.5

    def on_mail(self, now, command, box, slot, result, count, sender):
        if not hasattr(self, "mailbox") or box != 1 or result != 1:
            return
        if command == MAIL_CHECK:
            self.new_mail = min(count, 8)
        elif command in (MAIL_LOOK, MAIL_RECEIVE) and sender:
            self.mailbox[slot] = sender
