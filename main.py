#!/usr/bin/env python3
"""Runs the AI players: each logs in, plays, and logs back in if the server restarts."""
import argparse
import itertools
import json
import logging
import re
import signal
import threading
import time
import tomllib
from pathlib import Path

from aiplayer import drops
from aiplayer.atlas import Atlas, Whereabouts
from aiplayer.brain import Brain
from aiplayer.crypto import Tables
from aiplayer.guests import Seekers
from aiplayer.net import LoginError
from aiplayer.party import Crew
from aiplayer.player import Player
from aiplayer.shopping import load
from aiplayer.world import World

HERE = Path(__file__).resolve().parent
stop = threading.Event()


def play(player, delay, seconds):
    """Keeps one player in the game."""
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
            if time.monotonic() - started > 60:
                wait = 30
        except (LoginError, OSError) as e:
            logging.warning("%s", e)
        if end and time.monotonic() >= end:
            return
        if not stop.is_set():
            logging.info("logging in again in %d seconds", wait)
        stop.wait(wait)
        wait = min(wait * 2, 600)


def main():
    args = argparse.ArgumentParser()
    args.add_argument("names", nargs="*", help="only these players (default: all in config.toml)")
    args.add_argument("--minutes", type=float, help="play this long, then log out (default: until stopped)")
    args.add_argument("--debug", action="store_true")
    args = args.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO, format="%(asctime)s %(threadName)s: %(message)s", datefmt="%H:%M:%S")
    config = tomllib.loads((HERE / "config.toml").read_text())
    server = Path(config["server_dir"])
    config["client_version"] = re.search(r"CLIENT_VER = '(.*?)'", (server / "settings/default/login.lua").read_text())[1]
    config["data_dir"] = HERE / "data"
    config["data_dir"].mkdir(exist_ok=True)
    everyone = config.pop("players")
    config["friends"] = set()
    config["ai_names"] = [p["name"] for p in everyone]
    tables, brain = Tables(server), Brain(config["ollama_url"], config["model"])
    catalogue = (HERE / "catalogue.json").read_text()
    players = []
    drops.load()
    config["atlas"], config["whereabouts"] = Atlas(server), Whereabouts(config.pop("db_user", None), config.pop("db_password", None), config.pop("db_host", "127.0.0.1"))
    config["seekers"] = Seekers(config["whereabouts"])
    world = World(server, None)
    for group in config.pop("groups"):
        # They can walk anywhere, but shop in their own city
        shops = load(json.loads(catalogue), group["zones"])
        members = [Player(config | group | p, tables, world, brain, shops) for p in everyone if p.get("group", p["city"]) == group.get("name", group["city"]) and (not args.names or p["name"] in args.names)]
        if group.get("roam"):
            for _, few in itertools.groupby(members, key=lambda p: p.c.get("pair") or p.name):
                few = list(few)
                if len(few) > 1:
                    Crew(few, few[0])       # friends who always play together
                few[0].c["alone"] = len(few) == 1
        elif config.get("party") and len(members) > 1:
            Crew(members, next((p for p in members if p.name == group["leader"]), members[0]))
        players += members

    for p in players:
        p.everyone = players

    def finish(*_):
        stop.set()
        for p in players:
            p.stopping = True

    signal.signal(signal.SIGTERM, finish)
    signal.signal(signal.SIGINT, finish)
    threads = [threading.Thread(target=play, args=(p, i * 2.5, args.minutes and args.minutes * 60), name=p.name) for i, p in enumerate(players)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


if __name__ == "__main__":
    main()
