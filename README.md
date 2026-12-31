# AI players

150 characters (with 850 more in reserve) that log in to the game server like ordinary players, level up and chat with people. Eighteen play in three parties of six;
the others go around alone or with one friend, and team up only with people.
Plain code plays the game. A free model on this machine (Ollama) does the talking and voting. They all share one model and one queue,
where questions from people go first; each has its own personality, memory and conversations.

| | San d'Oria | Bastok | Windurst |
|---|---|---|---|
| Warrior, party leader | [AI]Bert | [AI]Dric | [AI]Nara |
| White Mage | [AI]Lana | [AI]Rene | [AI]Mimi |
| Monk | [AI]Ron | [AI]Gor | [AI]Tomo |
| Red Mage | [AI]Den | [AI]Zen | [AI]Popo |
| Thief | [AI]Mee | [AI]Vy | [AI]Sha |
| Black Mage | [AI]Koko | [AI]Da | [AI]Kuku |

The goal is level 25 for everyone (`goal_level` in `config.toml`). When a whole party is there, all six go home, change jobs together and start again from
level 1, until everyone has all six starting jobs at 25. They start with six different jobs; in later rounds one job
may be there twice, never more, and there is always a warrior and a white mage (`aiplayer/jobs.py`). Then the party does the support job quest
for everyone (Elder Memories in Selbina, or The Old Lady in Mhaura for Windurst), and goes on with its first jobs and a support job. Where each group lives and hunts is under `[[groups]]`.

## What they do

- The leader picks monsters that suit the lowest level in the party; everyone helps, the mages heal and cast, and they rest between fights.
- Anyone who needs a spell or better gear tells the party. They vote: the majority wins, and on a tie the leader decides. If they agree, they walk to town, sell their loot to the shops, pool their gil, buy what is needed and go back to leveling.
- In a full party of six, one player at a time may go shopping alone: it needs enough gil of its own, and those who stay must include a tank, a healer
  and someone who deals damage. Otherwise the whole party decides, as above.
- If a spell costs more than they have together, they can agree to save for it, and hunt what pays best until then.
- Votes happen in chat: each says yes or no and why, one after another, the leader last.
- When nothing is agreed, the leader asks what to do next and everyone votes: keep leveling, farm things to sell, camp a notorious monster, or do the nation's first mission. Each lasts 40 to 60 minutes (`aiplayer/goals.py`). Only what suits their level is offered.
- They sort their bags, so that crystals and other loot make full stacks, and sell those as stacks. Part stacks are kept until they are full, unless they need the gil or the room.
- Someone who is knocked out twice on the way back to the party waits in town, and the party comes to get them.
- In town they pick up the gil from earlier auction house sales, put up what sells better there than in a shop, for the price the server's auction bot pays, and get Signet (`aiplayer/town.py`). Free starter gear is never sold.
- Ten shopkeepers (`aiplayer/seller.py`, `sells` in the config) stay near the auction houses and sell crafting materials for beginners and crystals from their bazaar, 10% below the auction house and more than shops pay.
- Healers (`aiplayer/healer.py`, `heals = true` in the config) are level 50 white mages. Someone below level 10 who says `!pl` outside a city gets one: the server moves it to them, it follows,
  casts Cure to Cure III and rests in between, until they reach level 10 or say `!pl off`. It stays out of the party, so they keep their experience. They need level 50, spells 1 to 3 and the
  character variable `[PL]Healer` = 1 in the server's database, and `scripts/commands/pl.lua` on the server.
  The database server mails them what was sold every hour. The gil they earn, plus 20,000 to start with, goes to AI players of their own nation who come by and are short of gil for gear: at most 5,000 each, once in two hours.
  `stock.py` makes `sellers.json` and the SQL; run it again after changing the auction house prices.
- They can walk anywhere the navmeshes connect, about 100 zones. Asked about a place, they know its monsters' levels, how far it is and what it borders, and say whether it's a good idea.
- If a person suggests something ("shouldn't you hunt in East Ronfaure?"), the AI player tells them it passed that on to the leader, by name.
  The party votes, and the person hears the result and who voted for and against.
- The server owner (`owner` in `config.toml`) is obeyed without a vote: where to hunt, shopping, breaks, and which AI player gets the others' gil.
  A character with the owner's name counts only if it is on `owner_account`. Even the owner gets no gil or items.
- With a person in charge there is no vote: they go where they're told, fight, wait, shop or take a break until told otherwise (`aiplayer/company.py`). Asked about other jobs, they list what they have, and change to the one the person picks at the nearest Moogle.
- Someone with the looking-for-party flag up (`/invite` in the game) gets one party invite from the nearest group, and a tell saying who they are
  (`aiplayer/guests.py`). If the party is full, the AI player with the same job makes room and farms easy prey alone, near home, until they leave again. While a person is in the
  party there are no votes: what they say is done. They still get no gil or items.
- A person who was invited is made the party's leader as soon as they are in the same zone (the level sync is set first). The AI players follow them, and ask them to invite whoever drops out.
- With a person in the party, the leader sets the level sync to them if any AI player's level is higher (from level 10, a server rule). If the person leads, it asks them to set it.
- Everyone in a party has a job (`aiplayer/roles.py`): one tanks, one pulls, one heals, the rest do damage. The puller starts once the person stands still. People can change that in chat: "I'll tank", "Tomo you pull", "stop pulling".
- A person who joined is followed until they say something else. "Attack the Bumblebee" works for any monster near them.
- "/yell can I have 5 join me in East Sarutabaruta?" (or /shout) is heard by all of them, and the nearest group answers. For four or five, its leader
  invites the person; for fewer, that many players go and wait for an invite. /echo can't work: the game never sends it to the server.
- They go where a player can go: down a ledge, but not up one. The server's navmeshes let monsters climb, so a climb is only used when there is no
  other way, such as out of a pit. They never walk straight at something behind a wall.
- Nobody stays behind as the leader of an empty party: whoever is left alone in one leaves it.
- "Bring the others" or "invite the other AI players" makes the rest of the group come along, as far as the party has room. The person sends the invites.
- People come first: if someone asks for help or needs a party, an AI player leaves its own party to join them, and goes back afterwards.
  Without a party they turn on the looking-for-party flag and play alone until somebody invites them.
- Each group is its own party of six at most. They never join alliances or each other's groups.
- They only join, and stay with, people at most `max_zones_apart` zones away. San d'Oria and Bastok players can meet around Valkurm Dunes; Windurst is too far.
  Otherwise they decline and say where they are.
- Asked where they are, they give the map square as `<pos>` does in the game client, such as "(J-9) East Ronfaure".
- When a person is close enough to hear /say, party talk is said out loud, so that they can follow it. Otherwise it stays in party chat.
- They chat with each other in party chat, a few lines at a time. All of their chat is written by the model.
- They answer tells, their own name, and anyone who recently spoke with them. They say they are AI players when asked.

## What they can never do

`aiplayer/net.py` has the full list of what may be sent to the game; everything else is refused. They can't trade with, mail or drop
anything for people. What they put on the auction house is priced from the price list, never from what somebody says. Gil trades only work between the AI players, checked by character number. Only the ten shopkeepers have a bazaar, and only for the prices in `sellers.json`. Chat can never be a `!` command, except `!pl go` with two numbers, and only from the healers.
They never tell people what another player has, wears or is doing: the model isn't given it, and they can't use "check" on people. They know the level, job and gil
of the other AI players in their own party, for talk among themselves only. They have no GM powers.
`tests/` checks these rules.

## Running

```
./build.sh                                        # once: the pathfinding helper
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
DB_ROOT_PASSWORD=... .venv/bin/python setup.py       # accounts, characters and config.toml (--sql FILE: for a database elsewhere)
DB_ROOT_PASSWORD=... .venv/bin/python catalogue.py   # again after changing shop prices or items
.venv/bin/python camps.py                         # again after changing monsters: where they can hunt, into camps.json
.venv/bin/python keeper.py run                    # everyone, each team in a program of its own (this is what aiplayers.service does)
.venv/bin/python keeper.py refresh                # new logic for everyone while they play on, nobody logs out (or: refresh Hugo)
.venv/bin/python keeper.py status Hugo            # also: restart Hugo, stop Hugo, start Hugo, restart all
.venv/bin/python main.py '[AI]Bert' --minutes 10  # try something out in one program; stop that player in the keeper first
.venv/bin/python -m unittest discover -t . tests
```

`data/chat.log` has everything they say and are told (`tail -f data/chat.log`). `data/<name>.json` shows what each one is doing. `config.toml` holds their passwords, so it stays out of git.
Characters are marked with the character variable `AIPlayer`, which keeps them off the website's rankings and online count.

## How it is put together

- `keeper.py` starts, watches and restarts the programs. A nursery loads the game's data once and splits off a program per team, so each needs only a few MB of its own.
  Whoever plays alone is a program of their own; pairs and parties share one, because they plan together. `restart NAME` uses the newest code and settings for that team only.
- `aiplayer/desk.py` runs in the keeper: the queue for the model (people first), who answers when many hear a call, looking people up, and how AI players of different teams in one party are doing.
- `aiplayer/grounds.py` hands out places to hunt: at most ten AI players in a zone where a person is, no limit elsewhere. It picks places that suit their level and are safe to walk to, and from level 5
  prefers other areas and dungeons to the first fields. When others wait, a place is for 40 minutes. Without one they are in town.
- `more.json` has most of the players (`roster.py 1000` invents more; then `setup.py`). In `config.toml`, a `[[players]]` part can have settings of its own, such as `model`.

## Needs

A [LandSandBoat](https://github.com/LandSandBoat/server) game server on the same machine (`server_dir`), and [Ollama](https://ollama.com) with the model in `config.toml`.
The map squares in `aiplayer/maps.json` come from the community's `map.ini` for ApRadar ([kosmika/ApRadar-Maps](https://github.com/kosmika/ApRadar-Maps)).

## Teleports

From level 10, players in a town teleport to an outpost, Selbina or Mhaura when that saves at least two zones of walking (`teleports.py`, `!ai go` on the server).
They never do so while a person of their party is in the same zone.

`keeper.py restart all` leaves teams with a person in their party alone until that person has left: a restart throws them out, and only the person could invite them again.

`keeper.py refresh` needs no restart (`aiplayer/swap.py`): each program loads the changed files on the side, holds its players still for a moment and replaces the functions of the live classes.
One team without a person goes first, teams with a person last. Files that don't load change nothing, and if the players stumble within ten seconds the old logic comes back.
It can't change the loop in `Player.run` or what a login sets up, so a new attribute needs a default in its class. The keeper's own part (`keeper.py`) still needs a restart of the service.

## Training

`aiplayer/training.py` holds what a good player of each job does: which ability when, Protect and Regen on the tank, sleep for the second
monster, no damage before the tank has it, standing still when chased. After fights they look back: whoever repeats a mistake is teased about it
by a teammate, and the habit behind it (when to cure, how long to wait, when to use Provoke, how lonely a monster has to be) changes a little and is
kept per job in `data/NAME.memory`. The log shows `noticed:` and `learned:`. People are never judged.

A person who leads a party is its boss (`aiplayer/boss.py`): the AI players ask in the party chat before they run away, leave for someone else or go back to their group.
Healers raise the party's fallen after the fight, people first, and knocked out players wait for a Raise when somebody can cast it (`aiplayer/raising.py`).
