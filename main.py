#!/usr/bin/env python3
"""Runs some of the AI players in this one program, to try something out: main.py '[AI]Bert' --minutes 10

keeper.py runs all of them, each team in a program of its own. Stop a player there first: keeper.py stop '[AI]Bert'
"""
import argparse
import asyncio
import logging
import signal
import tempfile
import threading
from pathlib import Path

from aiplayer import run
from aiplayer.desk import Line


def main():
    args = argparse.ArgumentParser()
    args.add_argument("names", nargs="+", help="these players, and whoever is in a team with them")
    args.add_argument("--minutes", type=float, help="play this long, then log out (default: until stopped)")
    args.add_argument("--debug", action="store_true")
    args = args.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO, format="%(asctime)s %(threadName)s: %(message)s", datefmt="%H:%M:%S")
    config = run.read_config()
    path, up = Path(tempfile.mkdtemp()) / "desk", threading.Event()

    async def desk():
        async with await run.desk_for(config).serve(path) as server:
            up.set()
            await server.serve_forever()

    threading.Thread(target=lambda: asyncio.run(desk()), daemon=True, name="desk").start()
    up.wait()
    game, names, stop = run.Game(config), [p["name"] for p in config["players"]], threading.Event()
    players = [p for members in run.teams(config).values() if any(m["name"] in args.names for m in members) for p in run.team(members, names, game, Line(path))]

    def finish(*_):
        stop.set()
        for p in players:
            p.stopping = True

    signal.signal(signal.SIGTERM, finish)
    signal.signal(signal.SIGINT, finish)
    run.play_all(players, stop, args.minutes and args.minutes * 60)


if __name__ == "__main__":
    main()
