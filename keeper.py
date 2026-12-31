#!/usr/bin/env python3
"""Keeps the AI players in the game, each team in a program of its own.

    keeper.py run                  start everyone (what the service does)
    keeper.py status [NAME...]     who is playing, or how these are doing
    keeper.py restart NAME...      only these, with the newest code and settings; `restart all` does everyone, bit by bit
    keeper.py refresh [NAME...]    new logic for everyone or these, while they play on: nobody logs out or leaves a party
    keeper.py stop NAME...         until `start NAME...`

A nursery loads the game's data once and splits off a program per team, so that a thousand of them fit in memory.
After the code has changed, the next `restart` makes a new nursery. Players who aren't restarted keep the old code.
"""
import asyncio
import ctypes
import gc
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from aiplayer import run, swap
from aiplayer.desk import Line

HERE = Path(__file__).resolve().parent
CONTROL, DESK, STOPPED, REFRESHED = HERE / "data/keeper.sock", HERE / "data/desk.sock", HERE / "data/stopped.json", HERE / "data/refreshed"
FORMAT = dict(level=logging.INFO, format="%(asctime)s %(threadName)s: %(message)s", datefmt="%H:%M:%S")
PACE = 1.5                  # seconds between two log-ins
SPARE = 2500                # MB of memory to leave to the rest of this computer: below that, nobody new starts
log = logging.getLogger("keeper")


# ---- the nursery: one program, whose copies are the players ----

def nursery():
    logging.basicConfig(**FORMAT)
    out = os.fdopen(int(sys.argv[2]), "w", buffering=1)
    config = json.loads(sys.stdin.readline())
    game = run.Game(config)
    game.warm(config["groups"])
    names = config["names"]
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)       # the keeper watches them
    gc.collect()
    gc.freeze()
    print("ready", file=out)
    for line in sys.stdin:
        members = json.loads(line)
        pid = os.fork()
        if pid:
            print(pid, file=out)
            continue
        try:
            out.close()
            os.close(0)
            signal.signal(signal.SIGCHLD, signal.SIG_DFL)
            libc = ctypes.CDLL(None)
            libc.prctl(15, members[0]["name"].encode(), 0, 0, 0)
            libc.srand(os.getpid())                     # or they would all wander the same way
            child(members, names, game)
        except BaseException:
            logging.exception("could not play")
            os._exit(1)
        os._exit(0)


def child(members, names, game):
    stop = threading.Event()
    players = []

    signal.signal(signal.SIGTERM, run.finisher(stop, players))
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGUSR1, lambda *_: threading.Thread(target=swap.refresh, args=(players, REFRESHED / f"{os.getpid()}.json"), name=members[0]["name"], daemon=True).start())
    players += run.team(members, names, game, Line(DESK, members[0].get("model")))
    if not stop.is_set():
        run.play_all(players, stop)
    sys.stdout.flush()


ALONE_FIRST = 600          # seconds a team is without its person before it restarts

class Nursery:
    def __init__(self, config):
        self.stamp = newest_code()
        read, write = os.pipe()
        self.program = subprocess.Popen([sys.executable, str(HERE / "keeper.py"), "nursery", str(write)], stdin=subprocess.PIPE, text=True, pass_fds=[write],
                                        env=os.environ | {"MALLOC_ARENA_MAX": "2"})
        os.close(write)
        self.replies = os.fdopen(read)
        self.program.stdin.write(json.dumps({k: v for k, v in config.items() if k in ("server_dir", "groups")} | {"names": [p["name"] for p in config["players"]]}) + "\n")
        self.program.stdin.flush()
        if self.replies.readline().strip() != "ready":
            self.program.wait()
            raise RuntimeError("the new code doesn't start; see the log")

    def start(self, members):
        self.program.stdin.write(json.dumps(members) + "\n")
        self.program.stdin.flush()
        return int(self.replies.readline())

    def close(self):
        """The players it started go on without it."""
        self.program.stdin.close()
        self.program.wait(10)


def spare_memory():
    return int(next(line for line in open("/proc/meminfo") if line.startswith("MemAvailable")).split()[1]) // 1024


def newest_code():
    return max(p.stat().st_mtime for p in [*HERE.glob("aiplayer/*.py"), *HERE.glob("aiplayer/*.so"), *HERE.glob("*.json"), HERE / "keeper.py"])


def in_order(config):
    """The teams as the config lists the players: parties first, then all cities mixed, so that no city fills up before the others."""
    place = {p["name"]: i for i, p in enumerate(config["players"])}
    city = {p["name"]: p["city"] for p in config["players"]}
    teams = sorted(run.teams(config).items(), key=lambda t: (len(t[1]) < 6, min(place[m["name"]] for m in t[1])))
    so_far, turn = {}, {}
    for key, members in teams:
        home = city[members[0]["name"]]
        so_far[home] = so_far.get(home, 0) + len(members)
        turn[key] = (len(members) < 6, so_far[home])
    return {k: Team(m) for k, m in sorted(teams, key=lambda t: turn[t[0]])}


# ---- the keeper ----

class Team:
    def __init__(self, members):
        self.members, self.names = members, [m["name"] for m in members]
        self.pid = self.watch = None
        self.since = self.not_before = 0.0
        self.wait = 30


class Keeper:
    def __init__(self):
        self.config = run.read_config()
        self.teams = in_order(self.config)
        self.stopped = set(json.loads(STOPPED.read_text())) if STOPPED.exists() else set()
        self.asked_for = set()
        self.closing, self.nursery, self.short = asyncio.Event(), None, False

    async def run(self):
        loop = asyncio.get_running_loop()
        for s in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(s, self.closing.set)
        loop.add_signal_handler(signal.SIGUSR1, lambda: swap.refresh((), REFRESHED / f"{os.getpid()}.json"))
        self.desk = run.desk_for(self.config)
        await self.desk.serve(DESK)
        CONTROL.unlink(missing_ok=True)
        await asyncio.start_unix_server(self._control, str(CONTROL))
        CONTROL.chmod(0o600)
        self.nursery = await asyncio.to_thread(Nursery, self.config)
        log.info("%d players in %d programs", sum(len(t.names) for t in self.teams.values()), len(self.teams))
        while not self.closing.is_set():
            pace = PACE
            team = self._next()
            if team and spare_memory() < SPARE:
                if not self.short:
                    log.warning("short of memory: nobody new starts for now")
                self.short, team, pace = True, None, 10
            elif team:
                self.short = False
            if team:
                self._start(team)
                pace *= len(team.names)
            try:
                await asyncio.wait_for(self.closing.wait(), pace)
            except TimeoutError:
                pass
        log.info("closing down")
        for t in self.teams.values():
            self._stop(t)
        while any(t.pid for t in self.teams.values()):
            await asyncio.sleep(0.5)
        self.nursery.close()

    def _next(self):
        """The next team to start: healers first, because people wait for them, then in the order of the config, so those who play in parties."""
        now = time.monotonic()
        ready = [t for t in self._due().values() if not t.pid and now >= t.not_before]
        return min(ready, key=lambda t: not any(m.get("heals") for m in t.members), default=None)

    def _due(self):
        """The teams that should be playing: the first ones up to most_playing, always the same, the shopkeepers and healers, and whoever was started by name."""
        due, players = {}, 0
        for key, t in self.teams.items():
            works = any(m.get("sells") or m.get("heals") for m in t.members)
            players += 0 if works else len(t.names)
            if (works or players <= self.config.get("most_playing", 9999) or key in self.asked_for) and key not in self.stopped:
                due[key] = t
        return due

    def _start(self, team):
        try:
            team.pid = self.nursery.start(team.members)
            team.watch = os.pidfd_open(team.pid)
        except (OSError, ValueError) as e:
            log.error("can't start %s: %s", team.names[0], e)
            team.pid, team.not_before = None, time.monotonic() + 60
            return
        team.since = time.monotonic()
        asyncio.get_running_loop().add_reader(team.watch, self._gone, team)

    def _gone(self, team):
        asyncio.get_running_loop().remove_reader(team.watch)
        os.close(team.watch)
        lived = time.monotonic() - team.since
        team.pid = team.watch = None
        for n in team.names:
            self.desk.reports.pop(n, None)
        if team.not_before == -1:           # asked to stop
            team.not_before = 0.0
        elif not self.closing.is_set():
            team.wait = 30 if lived > 300 else min(team.wait * 2, 900)
            team.not_before = time.monotonic() + team.wait
            log.warning("%s ended by itself after %d seconds; again in %d", team.names[0], lived, team.wait)

    def _stop(self, team):
        if team.pid:
            team.not_before = -1
            signal.pidfd_send_signal(team.watch, signal.SIGTERM)

    # ---- orders ----

    async def _control(self, reader, writer):
        try:
            what, *names = json.loads(await reader.readline())
            answer = await getattr(self, "do_" + what)(names)
        except Exception as e:
            answer = f"That didn't work: {e}"
        writer.write(answer.encode())
        writer.close()

    def _find(self, names):
        found = {}
        for n in names:
            short = n.lower().removeprefix("[ai]")
            hit = next((k for k, t in self.teams.items() if any(short == m.lower().removeprefix("[ai]") for m in t.names)), None)
            if not hit:
                raise ValueError(f"there is no player called {n}")
            found[hit] = self.teams[hit]
        return found

    def _reload(self):
        """New settings for everyone who starts from now on, and new players. Removed players stop."""
        config = run.read_config()
        teams = run.teams(config)
        if newest_code() > self.nursery.stamp or [p["name"] for p in config["players"]] != [p["name"] for p in self.config["players"]]:
            fresh = Nursery(config)
            self.nursery.close()
            self.nursery = fresh
        self.config = config
        for key, members in teams.items():
            if key in self.teams:
                self.teams[key].members, self.teams[key].names = members, [m["name"] for m in members]
            else:
                self.teams[key] = Team(members)
        for key in self.teams.keys() - teams.keys():
            self._stop(self.teams[key])
            self.stopped.add(key)

    async def do_restart(self, names):
        self._reload()
        everyone = names == ["all"]
        chosen = self._due() if everyone else self._find(names)
        self.asked_for |= set() if everyone else set(chosen)
        self.stopped -= set(chosen)
        self._note_stopped()
        if everyone:
            asyncio.get_running_loop().create_task(self._roll(list(chosen.values())))
            return "Restarting everyone, twenty at a time. Teams with a person in their party follow ten minutes after that person has left."
        for t in chosen.values():
            self._stop(t)
        return "Restarting " + ", ".join(n for t in chosen.values() for n in t.names) + ". Logging out takes half a minute."

    async def _roll(self, teams):
        # A restart would throw them out of the party, and only the person could invite them again
        waiting = [t for t in teams if self._with_person(t)]
        teams = [t for t in teams if t not in waiting]
        for i in range(0, len(teams), 20):
            for t in teams[i:i + 20]:
                self._stop(t)
            await asyncio.sleep(45)
        self.waiting = waiting
        seen = {id(t): time.time() for t in waiting}
        while self.waiting is waiting and waiting:      # until a newer `restart all`
            now = time.time()
            seen.update({id(t): now for t in waiting if self._with_person(t)})
            # Someone who lost the connection comes back to the party: a restart right then would break it up
            for t in [t for t in waiting if now - seen[id(t)] > ALONE_FIRST]:
                waiting.remove(t)
                self._stop(t)
            await asyncio.sleep(20)

    def _with_person(self, team):
        """Whether someone who isn't an AI player is in this team's party, going by what its players wrote down last."""
        for name in team.names:
            path = Path(self.config["data_dir"]) / f"{name}.json"
            try:
                if time.time() - path.stat().st_mtime < 60 and any(not n.startswith("[AI]") for n in json.loads(path.read_text()).get("party", ())):
                    return True
            except (OSError, ValueError):
                pass
        return False

    async def do_stop(self, names):
        chosen = self._find(names)
        self.asked_for -= set(chosen)
        self.stopped |= set(chosen)
        self._note_stopped()
        for t in chosen.values():
            self._stop(t)
        return "Stopping " + ", ".join(n for t in chosen.values() for n in t.names) + "."

    async def do_start(self, names):
        self._reload()
        chosen = self._find(names)
        self.asked_for |= set(chosen)
        self.stopped -= set(chosen)
        self._note_stopped()
        return "Starting " + ", ".join(n for t in chosen.values() for n in t.names) + "."

    def _note_stopped(self):
        STOPPED.write_text(json.dumps(sorted(self.stopped)))

    async def do_status(self, names):
        now, reports = time.monotonic(), self.desk.reports
        if names:
            return "\n".join(f"{n}: " + (f"level {r['level']} in {r['zone']}, program {t.pid}, up {int(now - t.since) // 60} min" if t.pid and (r := reports.get(n)) else
                             "logging in" if t.pid else "stopped" if key in self.stopped else "waiting to start") for key, t in self._find(names).items() for n in t.names)
        playing = [r for r in reports.values() if now - r["at"] < 60]
        grounds = self.desk.grounds
        crowd = {z: grounds.crowd(z) for z in {h["zone"] for h in grounds.held.values()}}
        pending = sum(len(t.names) for t in self._due().values() if not t.pid)
        return (f"{len(playing)} playing, {pending} still to start{' (short of memory)' if self.short else ''}, {sum(len(self.teams[k].names) for k in self.stopped if k in self.teams)} stopped\n"
                f"{sum(crowd.values())} have a place to hunt, {len(grounds.waiting)} wait for one; {self.desk.questions.qsize()} questions waiting for the model\n"
                + "\n".join(f"{n:4} {z}" + (f"  ({grounds.people[z]} people)" if grounds.people.get(z) else "") for z, n in sorted(crowd.items(), key=lambda c: -c[1])))


def order(words):
    import socket
    with socket.socket(socket.AF_UNIX) as s:
        try:
            s.connect(str(CONTROL))
        except OSError:
            sys.exit("The keeper isn't running.")
        s.sendall(json.dumps(words).encode() + b"\n")
        print(b"".join(iter(lambda: s.recv(65536), b"")).decode())


# ---- new logic while they play ----

def programs():
    """{number: name} of the programs that can take on new logic, the keeper's own last. Others would end from the signal."""
    found = {}
    for path in Path("/proc").glob("[0-9]*"):
        try:
            words = (path / "cmdline").read_bytes().split(b"\0")
            catches = int(next(line for line in (path / "status").read_text().splitlines() if line.startswith("SigCgt")).split()[1], 16)
            if path.stat().st_uid == os.getuid() and str(HERE / "keeper.py").encode() in words and (b"nursery" in words or b"run" in words) and catches >> signal.SIGUSR1 - 1 & 1:
                found[int(path.name)] = "the keeper" if b"run" in words else (path / "comm").read_text().strip()
        except (OSError, StopIteration, ValueError):
            pass
    return dict(sorted(found.items(), key=lambda f: f[1] == "the keeper"))


def ask_refresh(pids, whole=False):
    """{number: how it went}. `whole`: waits until each has played with it for a while."""
    REFRESHED.mkdir(exist_ok=True)
    for pid in pids:
        (REFRESHED / f"{pid}.json").unlink(missing_ok=True)
        os.kill(pid, signal.SIGUSR1)
    found, until = {}, time.monotonic() + (swap.WATCHED + 15 if whole else 15)
    while len(found) < len(pids) and time.monotonic() < until:
        time.sleep(0.2)
        for pid in pids:
            path = REFRESHED / f"{pid}.json"
            if pid not in found and path.exists() and ((said := json.loads(path.read_text()))["done"] or not whole):
                found[pid] = said
    return {pid: found.get(pid, {"ok": False, "text": "no answer"}) for pid in pids}


def refresh(names):
    """One team that plays by itself goes first. Only if it does well, the others follow, and those who play with a person come last."""
    config = run.read_config()
    able, teams = programs(), run.teams(config)
    keeper = Keeper.__new__(Keeper)
    keeper.config = config
    teams = {k: Team(m) for k, m in teams.items()}
    keeper.teams = teams
    chosen = keeper._find(names) if names else teams
    playing = {pid: teams[k] for pid, k in able.items() if k in chosen}
    alone = [pid for pid, t in playing.items() if not keeper._with_person(t)]
    others = [pid for pid in playing if pid not in alone]
    first = alone[:1] or [pid for pid, k in able.items() if k in teams and not keeper._with_person(teams[k])][:1]
    if not playing:
        sys.exit("None of them can do that yet: they need one restart with the code that knows how.")
    for group, whole in ((first, True), ([p for p in alone if p not in first], True), (others, True), ([p for p, k in able.items() if k == "the keeper"] if not names else [], False)):
        if not group:
            continue
        went = ask_refresh(group, whole)
        bad = {pid: w for pid, w in went.items() if not w["ok"]}
        print(f"{len(group) - len(bad)} of {len(group)} programs: " + "; ".join(sorted({w['text'] for w in went.values() if w["ok"]})))
        if bad:
            sys.exit("Stopped there:\n" + "\n".join(f"  {able[pid]}: {w['text']}" for pid, w in bad.items()))


if __name__ == "__main__":
    words = sys.argv[1:]
    if words == ["run"]:
        logging.basicConfig(**FORMAT)
        asyncio.run(Keeper().run())
    elif words[:1] == ["nursery"]:
        nursery()
    elif words[:1] == ["refresh"]:
        refresh(words[1:])
    elif words and words[0] in ("status", "restart", "stop", "start") and (words[1:] or words[0] == "status"):
        order(words)
    else:
        sys.exit(__doc__)
