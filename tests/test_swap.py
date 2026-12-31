"""New logic in a running program."""
import sys
import tempfile
import textwrap
import threading
import time
import types
import unittest
from pathlib import Path

from aiplayer import swap

OLD = {
    "names": """
        import functools
        LIMIT = 5
        SEEN = {}
        TABLE = {"twice": lambda n: n * FACTOR}
        FACTOR = 2
        @functools.lru_cache
        def slow(n):
            SEEN["asked"] = SEEN.get("asked", 0) + 1
            return n * 10
        def greet(who):
            return f"hi {who}"
        """,
    "people": """
        import functools
        from .names import LIMIT, greet, slow
        class Walks:
            def step(self):
                return "walks"
            def gone(self):
                return True
        class Person(Walks):
            def __init__(self, name):
                self.name = name
                self.friends = []
            def hello(self):
                return greet(self.name), LIMIT
            @functools.lru_cache
            def known(self):
                return slow(7)
        """,
    "uses": """
        from .people import Person
        from .names import greet
        def make(name):
            return Person(name)
        """,
}


class Swapping(unittest.TestCase):
    number = 0

    def setUp(self):
        Swapping.number += 1
        self.package = f"swapme{Swapping.number}"
        top = types.ModuleType(self.package)
        top.__path__ = []
        sys.modules[self.package] = top
        self.running = {n: textwrap.dedent(t) for n, t in OLD.items()}
        for name, text in self.running.items():
            module = types.ModuleType(f"{self.package}.{name}")
            module.__package__ = self.package
            sys.modules[module.__name__] = module
            exec(compile(text, name, "exec"), module.__dict__)
            setattr(top, name, module)
            setattr(self, name, module)
        self.pause = swap.Pause()

    def tearDown(self):
        for k in [k for k in sys.modules if k.startswith(self.package)]:
            del sys.modules[k]

    def change(self, **pairs):
        new = dict(self.running)
        for name, (a, b) in pairs.items():
            self.assertIn(a, new.get(name, a))
            new[name] = new[name].replace(a, b) if name in new else textwrap.dedent(b)
        return swap.replace(new, self.running, self.package, self.pause)

    def test_who_is_playing_gets_the_new_logic_and_keeps_the_rest(self):
        ann = self.uses.make("Ann")
        ann.friends.append("Bo")
        hello, step = ann.hello, ann.step       # somebody holds on to these
        self.assertEqual(self.change(names=("hi {who}", "hey {who}"), people=('return "walks"', 'return "runs"')), ["names", "people"])
        self.assertEqual((ann.hello(), hello(), ann.step(), step()), (("hey Ann", 5), ("hey Ann", 5), "runs", "runs"))
        self.assertEqual(ann.friends, ["Bo"])
        self.assertIs(type(ann), self.uses.Person)
        self.assertIsInstance(self.uses.make("Cy"), type(ann))
        self.assertEqual(self.change(), [])

    def test_numbers_that_others_took_by_name(self):
        ann = self.uses.make("Ann")
        self.change(names=("LIMIT = 5", "LIMIT = 6"))
        self.assertEqual(ann.hello(), ("hi Ann", 6))

    def test_what_is_remembered_stays(self):
        ann = self.uses.make("Ann")
        ann.known()
        seen = self.names.SEEN
        self.change(names=("hi {who}", "yo {who}"), people=('return "walks"', 'return "runs"'))
        self.assertIs(self.names.SEEN, seen)
        self.assertEqual((ann.known(), self.names.slow(7), seen["asked"]), (70, 70, 1))
        self.change(names=("n * 10", "n * 100"))
        self.assertEqual(self.names.slow(7), 700)

    def test_a_table_follows_what_it_uses(self):
        self.change(names=("FACTOR = 2", "FACTOR = 3"))
        self.assertEqual(self.names.TABLE["twice"](5), 15)

    def test_new_and_removed_methods_bases_and_files(self):
        ann = self.uses.make("Ann")
        self.change(people=("class Person(Walks):", "from .swims import Swims\nclass Flies:\n    wings = 2\n    def fly(self):\n        return self.name, self.wings\nclass Person(Walks, Flies, Swims):"),
                    swims=("", "from .names import LIMIT\nclass Swims:\n    def swim(self):\n        return LIMIT"))
        self.assertEqual((ann.fly(), ann.swim()), (("Ann", 2), 5))
        self.change(people=("    def gone(self):\n        return True\n", ""))
        self.assertFalse(hasattr(ann, "gone"))
        self.change(names=("LIMIT = 5", "LIMIT = 8"))
        self.assertEqual(ann.swim(), 8)

    def test_nothing_happens_when_it_does_not_fit(self):
        ann = self.uses.make("Ann")
        for pairs in (dict(names=("hi {who}", "yo {who}"), people=('return "walks"', "return (")), dict(names=("hi {who}", "yo {who}"), people=("LIMIT, greet", "NOT_THERE, greet")),
                      dict(names=("hi {who}", "yo {who}"), people=("self.friends = []", "self.friends = []\n        self.mood = 1"))):
            with self.assertRaises((swap.Refused, SyntaxError)):
                self.change(**pairs)
            self.assertEqual(ann.hello(), ("hi Ann", 5))
        self.change(people=("self.friends = []", "self.friends = []\n        self.mood = 1\n    mood = 0"))
        self.assertEqual(ann.mood, 0)
        self.assertFalse([k for k in sys.modules if k.startswith("_new_")])

    def test_waits_for_the_step_they_are_in(self):
        inside, let_go, order = threading.Event(), threading.Event(), []

        def step():
            with self.pause:
                inside.set()
                let_go.wait(5)
                order.append("step")
        t = threading.Thread(target=step)
        t.start()
        inside.wait(5)
        threading.Timer(0.1, let_go.set).start()
        self.change(names=("hi {who}", "yo {who}"))
        order.append("swapped")
        t.join()
        self.assertEqual(order, ["step", "swapped"])
        with self.pause:                        # and lets them go on
            pass

    def test_gives_up_when_someone_takes_too_long(self):
        with self.pause:
            self.assertFalse(self.pause.hold(0.05))
        with self.pause:
            pass


class Refreshing(unittest.TestCase):
    """refresh() with a stand-in for the files: goes back when the players stumble."""

    def go(self, mishaps, replaced):
        with tempfile.TemporaryDirectory() as folder:
            report, keep = Path(folder) / "1.json", (swap.replace, swap.WATCHED)
            swap.replace, swap.WATCHED = (lambda new, running, *a: replaced.append(new) or ["roles"]), 0.7
            try:
                swap.refresh([types.SimpleNamespace(mishaps=mishaps)], report)
            finally:
                swap.replace, swap.WATCHED = keep
            return report.read_text()

    def test_goes_back(self):
        replaced, later = [], time.monotonic() + 1
        self.assertIn("the old is back", self.go([later, later], replaced))
        self.assertEqual(len(replaced), 2)

    def test_stays(self):
        replaced = []
        self.assertIn('"ok": true', self.go([1.0, 2.0, 3.0], replaced))
        self.assertEqual(len(replaced), 1)


if __name__ == "__main__":
    unittest.main()
