"""Everything needed to play: the game's data, read once, and the teams that use it."""
import itertools
import json
import logging
import random
import re
import threading
import time
import tomllib
from pathlib import Path

from . import drops
from .atlas import Atlas, Whereabouts
from .brain import Brain
from .crypto import Tables
from .desk import Desk, Line
from .grounds import Grounds
from .guests import Seekers
from .library import Library
from .nav import borrow
from .net import LoginError
from .party import Crew
from .player import Player
from .shopping import load
from .world import World

HERE = Path(__file__).resolve().parent.parent


def read_config(path=HERE / "config.toml"):
    config = tomllib.loads(path.read_text())
    config["client_version"] = re.search(r"CLIENT_VER = '(.*?)'", (Path(config["server_dir"]) / "settings/default/login.lua").read_text())[1]
    config["data_dir"] = str(HERE / "data")
    Path(config["data_dir"]).mkdir(exist_ok=True)
    return config


def teams(config):
    """{name of its first player: [settings of each player]}. The settings of a player win over those of its group, and those over the rest."""
    config = dict(config)
    players, groups = config.pop("players"), config.pop("groups")
    for secret in ("db_user", "db_password", "db_host"):
        config.pop(secret, None)
    found = {}
    for group in groups:
        title = group.get("name", group["city"])
        members = [p for p in players if p.get("group", p["city"]) == title]
        if group.get("roam"):
            parts = [list(few) for _, few in itertools.groupby(members, key=lambda p: p.get("pair") or p["name"])]
        else:
            parts = [members] if config.get("party") else [[p] for p in members]
        for few in parts:
            if few:
                lead = next((p["name"] for p in few if p["name"] == group.get("leader")), few[0]["name"])
                found[few[0]["name"]] = [config | group | p | {"alone": bool(group.get("roam")) and len(few) == 1, "leader": lead} for p in few]
    return found


def desk_for(config):
    atlas = Atlas(config["server_dir"])
    grounds = Grounds(json.loads((HERE / "camps.json").read_text()), {z: n for n, z in atlas.slugs.items()})
    library = Library(config["website"], Path(config["data_dir"]) / "library.json") if config.get("website") else None
    return Desk(Brain(config["ollama_url"], config["model"], config.get("model_thinks", False)), Whereabouts(config.get("db_user"), config.get("db_password"), config.get("db_host", "127.0.0.1")), grounds, atlas.cities, library)


class Game:
    """What all players share. The keeper's nursery loads it before it splits off the programs, so it is in memory once."""

    def __init__(self, config):
        server = Path(config["server_dir"])
        self.tables, self.atlas, self.world = Tables(server), Atlas(server), World(server, None)
        self.catalogue = (HERE / "catalogue.json").read_text()
        self.shops = {}
        drops.load()

    def shops_in(self, zones):
        key = tuple(zones)
        if key not in self.shops:
            self.shops[key] = load(json.loads(self.catalogue), zones)
        return self.shops[key]

    def warm(self, groups, level=30):
        """Loads what most players will need."""
        towns = {z for g in groups for z in g["zones"]}
        zones = {z for z, about in json.loads((HERE / "camps.json").read_text()).items() if any(c["low"] <= level for c in about["camps"])} | towns
        for group in groups:
            self.shops_in(group["zones"])
        for slug in zones:
            for ledges in (0, 1):
                borrow(str(self.world.navs[slug]).encode(), ledges)
        # Choosing what to do looks at every zone
        for slug in self.world.reach(groups[0]["home"]):
            for know in (self.world.monsters, self.world.spawn_levels, self.world.levels, self.world.notorious, self.world._drops):
                know(slug)
            for shops in self.shops.values():
                for top in range(1, level):
                    self.world.farm_worth(slug, top, shops["prices"])
            for top in range(1, level + 4):
                self.world.calm(slug, top)
        for (start, tag), at in self.world.arrivals.items():
            for line in self.world.exits.get(start, ()):
                if line[0] == tag and line[2] in zones:
                    self.world._ways_out(line[2], tuple(at))
                    self.world._ways_out(line[2], tuple(round(v) for v in at))
        for group in groups:
            self.world.reach(group["home"])


def team(members, names, game, line):
    """The players of one team, ready to log in."""
    shared = {"ai_names": dict.fromkeys(names), "friends": set(), "atlas": game.atlas, "whereabouts": line, "seekers": Seekers(line)}
    players = [Player(m | shared, game.tables, game.world, line, game.shops_in(m["zones"])) for m in members]
    if len(players) > 1:
        Crew(players, next(p for p in players if p.name == p.c["leader"]))
    for p in players:
        p.everyone = p.crew.players
    return players


SPREAD = 300                # when the game server restarts, everyone comes back within this many seconds, not all at once


def play(player, stop, delay=0, seconds=None, spread=0):
    """Keeps one player in the game. `spread` is this player's turn when many log in again together."""
    stop.wait(delay)
    wait, end = 30, time.monotonic() + seconds if seconds else None
    while not stop.is_set() and (not end or time.monotonic() < end):
        try:
            player.connect()
            started = time.monotonic()
            try:
                player.run(end - started if end else None)
            except OSError:
                raise
            except Exception:
                logging.exception("something went wrong while playing; logging out")
                player.log_out()
            finally:
                if time.monotonic() - started > 60:
                    wait = 30
        except (LoginError, OSError) as e:
            logging.warning("%s", e)
        if end and time.monotonic() >= end:
            return
        if not stop.is_set():
            logging.info("logging in again in %d seconds", wait + spread)
        stop.wait(wait + spread)
        wait = min(wait * 2, 600)


def finisher(stop, players):
    """What to do when asked to stop. A second request can come in the middle of the first one, and would wait forever for its lock."""
    asked = []

    def finish(*_):
        if asked:
            return
        asked.append(True)
        for p in players:
            p.stopping = True
        stop.set()
    return finish


def play_all(players, stop, seconds=None, apart=2.5):
    # A team comes back together. Healers don't wait their turn, because people wait for them.
    turn = 0 if any(p.c.get("heals") for p in players) else random.uniform(0, SPREAD)
    threads = [threading.Thread(target=play, args=(p, stop, i * apart, seconds, turn + i * apart), name=p.name) for i, p in enumerate(players)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
