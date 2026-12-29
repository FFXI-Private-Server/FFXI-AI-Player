"""What the AI players can never do. Run: .venv/bin/python -m unittest discover tests"""
import json
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aiplayer.brain import clean
from aiplayer.net import TRADE_CANCEL, Refused, check_allowed

ME, FRIEND, PERSON, SHOP = 2, 3, 900, 17719354
KNOWN = dict(vendors={SHOP}, friends={ME, FRIEND})


class Rules(unittest.TestCase):
    def refused(self, kind, body, **known):
        with self.assertRaises(Refused, msg=f"{kind:#x} {known}"):
            check_allowed(kind, body, ME, **KNOWN, **known)

    def allowed(self, kind, body, **known):
        check_allowed(kind, body, ME, **KNOWN, **known)

    def test_people_are_never_checked(self):
        self.allowed(0x0DD, struct.pack("<IIB3x", 17719354, 5, 0))
        self.refused(0x0DD, struct.pack("<IIB3x", PERSON, 5, 0))

    def test_gil_only_goes_to_other_ai_players(self):
        gil = struct.pack("<IHBB", 50, 0xFFFF, 0, 0)
        self.allowed(0x032, struct.pack("<IHH", FRIEND, 1, 0))
        self.refused(0x032, struct.pack("<IHH", PERSON, 1, 0))
        for kind, body, who in ((0x033, struct.pack("<IHH", 0, 0, 0), "asked_by"), (0x033, struct.pack("<IHH", 2, 0, 0), "trading_with"), (0x034, gil, "trading_with")):
            self.allowed(kind, body, **{who: FRIEND})
            self.refused(kind, body, **{who: PERSON})
            self.refused(kind, body)
        # Being asked by a friend is no licence once the trade is with someone else
        self.refused(0x034, gil, asked_by=FRIEND, trading_with=PERSON)

    def test_items_are_never_traded(self):
        self.refused(0x034, struct.pack("<IHBB", 1, 16534, 5, 1), trading_with=FRIEND)
        self.refused(0x034, struct.pack("<IHBB", 1, 16534, 5, 0), trading_with=FRIEND)

    def test_any_trade_can_be_cancelled(self):
        self.allowed(*TRADE_CANCEL)
        self.allowed(*TRADE_CANCEL, trading_with=PERSON)

    def test_other_ways_to_give_things_away(self):
        for kind in (0x028, 0x036, 0x04D, 0x04E, 0x106, 0x109, 0x10A):  # drop, NPC trade, delivery, auction, bazaar
            self.refused(kind, bytes(16))
        self.refused(0x037, struct.pack("<IIHBxI", PERSON, 0, 1, 1, 0))

    def test_bazaar_only_for_list_prices(self):
        price = lambda gil: struct.pack("<B3xI", 5, gil)
        for kind in (0x109, 0x10A, 0x10B):
            self.refused(kind, bytes(8))
            self.allowed(kind, bytes(8), prices={300})
        self.allowed(0x10A, price(300), prices={300})
        self.refused(0x10A, price(1), prices={300})
        self.refused(0x106, bytes(8), prices={300})

    def test_price_list(self):
        from aiplayer.seller import stock
        prices, sellers = stock()
        shop = json.loads((Path(__file__).resolve().parent.parent / "catalogue.json").read_text())["sell"]
        self.assertEqual(len(sellers), 10)
        for item, price in prices.items():
            self.assertGreater(price, 1.05 * shop.get(str(item), 0))
        for s in sellers.values():
            self.assertLessEqual(len(s["goods"]), 20)
            self.assertTrue(set(s["goods"]) <= set(prices))

    def test_only_shopkeepers_are_talked_to(self):
        self.allowed(0x01A, struct.pack("<IHH4I", SHOP, 1, 0, 0, 0, 0, 0))
        self.refused(0x01A, struct.pack("<IHH4I", SHOP + 1, 1, 0, 0, 0, 0, 0))

    def test_only_real_jobs(self):
        self.allowed(0x100, bytes([3, 0, 0, 0]))
        self.refused(0x100, bytes([23, 0, 0, 0]))
        self.refused(0x100, bytes(8))

    def test_only_level_sync(self):
        self.allowed(0x077, b"Bob".ljust(16, b"\0") + bytes([0, 6, 0, 0]))
        self.allowed(0x077, b"Bob".ljust(16, b"\0") + bytes(4))         # a person is made leader
        self.refused(0x077, b"[AI]Bert".ljust(16, b"\0") + bytes(4))
        for kind, change in ((0, 4), (1, 2), (5, 1)):           # quartermaster, linkshell, alliance
            self.refused(0x077, b"Bob".ljust(16, b"\0") + bytes([kind, change, 0, 0]))

    def test_chat_is_never_a_command(self):
        for text in (b"!hardcore AIbert", b" !gil", b"/x", b"@x", b""):
            self.refused(0x0B5, b"\0\0" + text + b"\0")
            self.refused(0x0B6, b"\3\0" + b"Bob".ljust(15, b"\0") + text + b"\0")
        for text in ("!hardcore AIbert", "AIbert: !x", '"!x', "*bows* !x", "  /x", "\u2019!x", "\n!x"):
            said = clean(text, "AIbert")
            if said:
                self.allowed(0x0B5, b"\0\0" + said.encode() + b"\0")


if __name__ == "__main__":
    unittest.main()
