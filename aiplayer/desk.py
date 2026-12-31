"""What the AI players share, now that each team is a program of its own.

The desk runs in the keeper. The players talk to it over a socket, one line of JSON at a time. It asks the
model (people first), looks people up in the database once for everyone, decides who answers when many hear
the same thing, and passes on how AI players of different teams are doing while they are in one party.
"""
import asyncio
import itertools
import json
import logging
import queue
import socket
import threading
import time

from .grounds import Grounds
from .healer import Ward

log = logging.getLogger("desk")
# How many questions may be waiting before one of this urgency is turned down: 0 people, 1 votes, 2 own plans and small talk
MOST_WAITING = {0: 80, 1: 30, 2: 6}
LINE = 1 << 20


class Desk:
    def __init__(self, brain, whereabouts, grounds=None, cities=(), library=None):
        self.library = library
        self.ward = Ward(cities)
        self.grounds = grounds or Grounds({}, {})
        self.brain, self.whereabouts = brain, whereabouts
        self.questions, self.count = None, itertools.count()
        self.bids, self.taken, self.notes = {}, {}, {}      # key -> bids so far; key -> until; note -> until
        self.peers, self.reports, self.looked = {}, {}, {}
        self.tasks = set()
        self.sellers, self.customers = {}, {}       # shopkeepers, and who stands in front of one and needs gil for gear

    async def serve(self, path):
        self.questions = asyncio.PriorityQueue()
        path.unlink(missing_ok=True)
        server = await asyncio.start_unix_server(self._client, str(path), limit=LINE)
        path.chmod(0o600)
        self._later(self._think())
        self._later(self._count_people())
        if self.library:
            self._later(asyncio.to_thread(self.library.learn_names))
        return server

    async def _count_people(self):
        while hasattr(self.whereabouts, "crowds"):
            crowds = await asyncio.to_thread(self.whereabouts.crowds)
            if crowds is not None:
                self.grounds.people_are(crowds)
            await asyncio.sleep(10)

    def _later(self, work):
        task = asyncio.ensure_future(work)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _client(self, reader, writer):
        try:
            while line := await reader.readline():
                m = json.loads(line)
                if m["op"] == "report":
                    self.reports[m["name"]] = m | {"at": time.monotonic()}
                elif m["op"] == "note":
                    self.notes[m["key"]] = time.monotonic() + m["seconds"]
                elif m["op"] == "leave spot":
                    self.grounds.leave(m["name"])
                elif m["op"] == "at seller":
                    self.customers[m["name"]] = m | {"at": time.monotonic()}
                elif m["op"] == "fell":
                    self.grounds.fell(time.monotonic(), m["name"], m["level"])
                else:
                    self._later(self._answer(m, writer))
        except (ConnectionError, ValueError, KeyError) as e:
            log.warning("lost a player's line: %r", e)
        finally:
            writer.close()

    async def _answer(self, m, writer):
        try:
            answer = await getattr(self, "_" + m["op"])(m, writer)
        except Exception as e:
            log.warning("%s went wrong: %r", m["op"], e)
            answer = None
        if not writer.is_closing():
            writer.write(json.dumps({"id": m["id"], "answer": answer}).encode() + b"\n")

    # ---- the model ----

    async def _ask(self, m, writer):
        if self.questions.qsize() >= MOST_WAITING.get(m["urgency"], 6):
            return None
        done = asyncio.get_running_loop().create_future()
        self.questions.put_nowait((m["urgency"], next(self.count), m, writer, done))
        return await done

    async def _think(self):
        while True:
            _, _, m, writer, done = await self.questions.get()
            answer = None
            if not writer.is_closing():
                try:
                    answer = await asyncio.to_thread(self.brain.query, m["system"], m["messages"], m["schema"], m["temperature"], m.get("model"))
                except Exception as e:
                    log.warning("the model didn't answer: %s", e)
            done.set_result(answer)

    # ---- who does it ----

    async def _bid(self, m, writer):
        """True for those with the lowest score, until `count` players are found. Everyone who hears of it gets a moment to bid."""
        key, now = m["key"], time.monotonic()
        if self.taken.get(key, 0) > now or any(self.notes.get(n, 0) > now for n in m["unless"]):
            return False
        waiting = self.bids.get(key)
        if waiting is None:
            waiting = self.bids[key] = []
            self._later(self._settle(key, m["wait"], m["hold"], m["count"]))
        won = asyncio.get_running_loop().create_future()
        waiting.append((m["score"], next(self.count), m["weight"], won))
        return await won

    async def _settle(self, key, wait, hold, count):
        await asyncio.sleep(wait)
        now = time.monotonic()
        self.taken = {k: t for k, t in self.taken.items() if t > now} | {key: now + hold}
        self.notes = {k: t for k, t in self.notes.items() if t > now}
        found = 0
        for _, _, weight, won in sorted(self.bids.pop(key), key=lambda b: b[:2]):
            won.set_result(found < count)
            found += weight if found < count else 0

    # ---- others in the same party ----

    async def _party(self, m, writer):
        now = time.monotonic()
        self.peers[m["mine"]["name"]] = m["mine"] | {"at": now}
        return [p for n in m["others"] if (p := self.peers.get(n)) and now - p["at"] < 5]

    # ---- where to hunt ----

    async def _spot(self, m, writer):
        return self.grounds.spot(time.monotonic(), m["name"], m["level"], m["zone"], m["size"], m.get("zone_wanted"), m.get("must", False))

    # ---- gil for gear, from the shopkeepers to others of their nation ----

    async def _shopkeeper(self, m, writer):
        """A shopkeeper says where it is. The answer is a customer waiting for gil, once."""
        now = time.monotonic()
        self.sellers[m["name"]] = m | {"at": now}
        self.customers = {n: c for n, c in self.customers.items() if now - c["at"] < 12}
        name = next((n for n, c in self.customers.items() if c["seller"] == m["name"]), None)
        return self.customers.pop(name) if name else None

    async def _seller(self, m, writer):
        """A shopkeeper of this nation in this zone who has the gil."""
        now = time.monotonic()
        found = [s for s in self.sellers.values() if now - s["at"] < 60 and s["city"] == m["city"] and s["zone"] == m["zone"] and s["gil"] >= m["gil"]]
        best = max(found, key=lambda s: s["gil"], default=None)
        return best and {k: best[k] for k in ("name", "number", "zone", "pos")}

    # ---- healers for beginners ----

    async def _patient(self, m, writer):
        wanting = await self._look({"what": "wanting"}, writer)
        return self.ward.patient(time.monotonic(), m["name"], wanting)

    # ---- the website ----

    async def _lookup(self, m, writer):
        return await asyncio.wait_for(asyncio.to_thread(self.library.answer, m["text"]), 8) if self.library else None

    # ---- the database ----

    async def _look(self, m, writer):
        """One look for all who ask the same thing at about the same time."""
        what, name = m["what"], m.get("name")
        key, now = (what, name), time.monotonic()
        at, found = self.looked.get(key, (-99, None))
        if now - at > (1 if what == "seekers" else 3):
            if len(self.looked) > 500:
                self.looked.clear()
            found = asyncio.ensure_future(asyncio.to_thread(getattr(self.whereabouts, what), *([name] if name else [])))
            self.looked[key] = (now, found)
        return await asyncio.shield(found)


class Line:
    """A player program's connection to the desk. Also stands in for the Brain and the Whereabouts."""

    def __init__(self, path, model=None):
        self.model, self.count, self.lock, self.waiting = model, itertools.count(), threading.Lock(), {}
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.connect(str(path))
        threading.Thread(target=self._listen, daemon=True, name="desk").start()

    def _listen(self):
        with self.socket.makefile("rb") as lines:
            try:
                for line in lines:
                    m = json.loads(line)
                    done, tag = self.waiting.pop(m["id"])
                    done.put((tag, m["answer"]))
            except OSError:
                pass
        while self.waiting:
            done, tag = self.waiting.popitem()[1]
            done.put((tag, None))

    def tell(self, op, **what):
        try:
            with self.lock:
                self.socket.sendall(json.dumps({"op": op, **what}).encode() + b"\n")
            return True
        except OSError as e:
            log.warning("the desk is gone: %s", e)
            return False

    def request(self, done, tag, op, **what):
        """The answer turns up in the queue `done` as (tag, answer or None)."""
        id = next(self.count)
        self.waiting[id] = (done, tag)
        if not self.tell(op, id=id, **what):
            self.waiting.pop(id, None)
            done.put((tag, None))
            return False
        return True

    def bid(self, done, act, key, score, count=1, weight=1, wait=1.2, hold=300, unless=()):
        """Calls act(now) later, in the player's own thread, if this player is to do it."""
        return self.request(done, ("bid", act), "bid", key=key, score=score, count=count, weight=weight, wait=wait, hold=hold, unless=list(unless))

    # ---- as the Brain ----

    def ask(self, done, tag, system, messages, schema, urgency=0, temperature=0.8):
        return self.request(done, tag, "ask", urgency=urgency, system=system, messages=messages, schema=schema, temperature=temperature, model=self.model)

    # ---- as the Whereabouts ----

    def _look(self, what, name=None):
        done = queue.Queue()
        self.request(done, None, "look", what=what, name=name)
        try:
            return done.get(timeout=5)[1]
        except queue.Empty:
            return None

    def zone(self, name):
        return self._look("zone", name)

    def person(self, name):
        return self._look("person", name)

    def account(self, name):
        return self._look("account", name)

    def seekers(self):
        return self._look("seekers")
