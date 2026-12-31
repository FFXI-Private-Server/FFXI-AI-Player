"""Shopkeepers: AI players who stand near the auction house and sell crafting materials and crystals from their bazaar.

What they sell and for how much is in sellers.json (see stock.py): 10% below the auction house, and always more than a shop
would pay. Nothing anybody says changes that. Once an hour the server's database mails them what was sold.
The gil they earn is for the other AI players of their own nation who are short of gil for gear. The desk brings them together;
people never get any.
"""
import functools
import json
import logging
import random
import struct
import time
import zlib
from pathlib import Path
from types import SimpleNamespace as NS

from .nav import distance

log = logging.getLogger("seller")
BAZAAR_OPEN, BAZAAR_PRICE, BAZAAR_CLOSE = 0x109, 0x10A, 0x10B
SUPPLIER = "Supplier"           # who the hourly mail is from
RESTOCK_MINUTE = 7              # the mail is sent on the hour
BAG = 30
ASK_EVERY, NEXT_TO = 5, 3.5
WORTH_ASKING = 0.5              # how much better the gear has to be, see _wants
AT_MOST = 5000                  # gil for one player at a time
AGAIN_AFTER = 2 * 3600
VISIT = 150                     # seconds to walk up and get it


@functools.lru_cache
def stock():
    path = Path(__file__).resolve().parent.parent / "sellers.json"
    data = json.loads(path.read_text()) if path.exists() else {"prices": {}, "sellers": {}}
    return {int(k): v for k, v in data["prices"].items()}, data["sellers"]


@functools.lru_cache
def stock_names():
    data = json.loads((Path(__file__).resolve().parent.parent / "sellers.json").read_text())
    return {int(k): v for k, v in data["names"].items()}


class Seller:
    """The part of Player that keeps a bazaar, and the part that comes to a seller for gil."""

    shop_work = place = visit = None
    next_stock = next_ask_desk = 0.0

    @property
    def sells(self):
        return bool(self.c.get("sells"))

    # ---- the shopkeeper ----

    def _my_goods(self):
        return stock()[1].get(self.name, {}).get("goods", [])

    def _about_shop(self):
        """For the model."""
        prices, names = stock()[0], stock_names()
        return "you keep a bazaar here and never leave it. You sell, price for one each: " + ", ".join(f"{names[i]} {prices[i]} gil" for i in self._my_goods()) + (
            ". That is 10% less than the auction house. You get new stock every hour. Prices are fixed, there are no discounts and no gifts. People buy by clicking on you and choosing the bazaar")

    def _keep_shop(self, now, dt):
        me = self.me
        if self.gift:
            self._pool(now)
            return
        if self.path:
            self._walk(dt)
            return
        if not self._travel(self.c["sells"]):
            return
        if not self.place:
            self.place = self._choose_place()
        if distance(me.pos, self.place) > 2 and now > self.busy_until:
            self.busy_until = now + 10
            if self._go(self.place):
                return
        if self.shop_work:
            if now >= self.shop_at:
                try:
                    self.shop_at = now + next(self.shop_work)
                except StopIteration:
                    self.shop_work = None
            return
        if time.time() >= self.next_stock:
            self.shop_work, self.shop_at = self._restock_steps(), now
            at = time.time()
            self.next_stock = at - at % 3600 + RESTOCK_MINUTE * 60 + random.uniform(0, 120)
            if self.next_stock < at + 60:
                self.next_stock += 3600
        elif now >= self.next_ask_desk:
            self.next_ask_desk = now + ASK_EVERY
            self.brain.request(self.answers, ("customer",), "shopkeeper", name=self.name, number=me.id, city=self.c["city"], zone=self.nav_zone, pos=me.pos, gil=me.gil)

    def _choose_place(self):
        """A few steps from an auction counter, each a spot of its own."""
        counters = [c for c in self.shops["counters"] if c["zone"] == self.c["sells"]]
        luck = random.Random(zlib.crc32(self.name.encode()))
        counter = self.world.approach(self.c["sells"], tuple(luck.choice(counters)["pos"])) if counters else self.me.pos
        for _ in range(20):
            spot = self.nav.random(counter, 8)
            if spot and 2 < distance(spot, counter) < 9 and abs(spot[1] - counter[1]) < 1.5 and self.nav.there_and_back(counter, spot):
                return spot
        return counter

    def _restock_steps(self):
        me, (prices, _) = self.me, stock()
        self.send(BAZAAR_CLOSE, bytes(4))
        yield 1.0
        for slot, item in list(me.items.items()):
            if item in prices:
                self.send(BAZAAR_PRICE, struct.pack("<B3xI", slot, 0))
                yield 0.2
        yield 1.0
        yield from self._empty_mailbox(lambda sender: sender == SUPPLIER, lambda: len(me.items) < BAG)
        self.send(0x03A, bytes(4))
        yield 3.0
        shown = 0
        for slot, item in sorted(me.items.items()):
            if item in prices:
                self.send(BAZAAR_PRICE, struct.pack("<B3xI", slot, prices[item]))
                shown += 1
                yield 0.3
        self.send(BAZAAR_OPEN)
        log.info("the bazaar is open: %d stacks, %d gil in hand", shown, me.gil)
        yield 1.0

    def _got_customer(self, now, found):
        """The desk knows another AI player of this nation who stands here and needs gil for gear."""
        entity = found and self.me.entities.get(found["number"])
        gil = min(found["gil"], self.me.gil, AT_MOST) if found else 0
        if not entity or not entity.player or gil < 1 or self.gift or self.shop_work or distance(entity.pos, self.me.pos) > 5:
            return
        self.c["friends"].add(entity.id)        # its number comes from its own program, never from chat
        self.gift = [NS(name=found["name"], me=entity), gil, "ask", now]
        self.send(0x032, struct.pack("<IHH", entity.id, entity.index, 0))

    # ---- the one who needs gil ----

    def _short_for_gear(self):
        """The gil it is short of for the best gear it wants, or 0."""
        sold, gil = self.shops["sold"], self.me.gil
        wanted = [sold[item] * 11 // 10 + 2 - gil for worth, item, kind in self._wants() if kind == "gear" and worth >= WORTH_ASKING]
        if not wanted or min(wanted) <= 0:
            return 0                    # it can buy something already
        return min(wanted) if min(wanted) <= AT_MOST else 0

    def _see_seller(self, now, dt):
        """In town and short of gil for gear: goes to a seller of its own nation. True while on the way."""
        me = self.me
        if self.visit:
            v = self.visit
            if now > v["until"] or self.nav_zone != v["zone"]:
                self._visit_over()
                return False
            if self.gift:
                self._pool(now)
                return True
            if distance(me.pos, v["pos"]) > NEXT_TO:
                if not self.path and not self._go(v["pos"]):
                    self._visit_over()
                    return False
                self._walk(dt, stop=NEXT_TO - 1)
            elif now >= self.next_ask_desk:
                self.path, self.next_ask_desk = [], now + ASK_EVERY
                self.brain.tell("at seller", name=self.name, seller=v["name"], number=me.id, gil=v["gil"])
            return True
        if (now < self.next_ask_desk or not self.nav_zone or self.world.monsters(self.nav_zone) or self._with_people() or self.gift or len(self.me.items) >= BAG      # the server gives no gil to a full bag
                or time.time() - self.memory.get("helped", 0) < AGAIN_AFTER):
            return False
        self.next_ask_desk = now + 20
        gil = self._short_for_gear()
        if gil:
            self.brain.request(self.answers, ("seller", gil), "seller", city=self.c["city"], zone=self.nav_zone, gil=gil)
        return False

    def _got_seller(self, now, gil, found):
        if found and not self.visit and found["zone"] == self.nav_zone and not self._with_people():
            self.c["friends"].add(found["number"])
            self.path = []
            self.visit = dict(found, pos=tuple(found["pos"]), gil=gil, until=now + VISIT, had=self.me.gil)
            log.info("goes to %s, short of %d gil for gear", found["name"], gil)

    def _visit_over(self, helped=False):
        v, self.visit, self.path, self.next_ask_desk = self.visit, None, [], time.monotonic() + 60
        if helped:
            self._keep("helped", time.time())
            self.next_check = self.crew.next_trip = 0.0         # now it can buy it
            log.info("got gil from %s", v["name"])
            self._remember(f"got gil for gear from {v['name']}")
