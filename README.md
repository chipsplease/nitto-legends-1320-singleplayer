# Nitto Legends 1320 Singleplayer

A local, singleplayer revival of **Nitto 1320 Legends** (build 1.003, Public Beta 0.10.03). A Python mock replaces the long-gone game services, so the original Flash client can log in, race, tune cars, join teams and play against a living world of simulated racers.

The original server software and databases were never available. The mock speaks the client's recovered protocol and fills the gaps with clearly labelled placeholder data. It is a fan reverse-engineering project, not an official server.

- **[MILESTONES.md](MILESTONES.md)** - the full chronological build log and technical notes (this was the old README).
- **[PROTOCOL.md](PROTOCOL.md)** - the recovered HTTP and socket protocol used by the client.

## At a glance

- **39 simulated racers** with their own wallets, cars, parts, homes, styles and race results.
- **6 seeded bot teams** plus any team you create in game.
- **151 dealership models**, **96 parts**, **6 crate engines** and **3 tournament classes**.
- **34 documented milestones** and **22 offline test suites**.

## What is in the game

| Area | What works |
|---|---|
| Accounts and homes | Login, in-game Create an Account, three starter cars (Scion tC, Acura Integra GSR, Nissan Sentra SE-R), five neighborhoods, parking limits, moving home and impound. New players start in Toreno with $0, 0 points and 0 SC. |
| Dealership | 151 models across OE, Premium and Trophy categories, cash, points and members-only rules, paint swatches, trade-ins and selling. |
| Parts and tuning | 96 parts across 7 groups: bolt-ons, engine internals, forced induction systems, six crate engines, engine swaps, the Drivetrain Custom Gear Box, 42 paint colors and the Dyno Garage. Engine math runs in the stock client. |
| Racing | Practice Track and 24/7 Computer Tournaments in Amateur Challenge, Sport Challenge and Pro Challenge classes. |
| Rivals Strip | Lobby and chat, friendly / wager / pink-slip / bracket dial-in challenges, spectator view and tree lights. Every bot-vs-bot PvP race is hosted in game by an always-on race director, even with nobody watching; joining mid-race plays the current race from the start. |
| Simulated players | Bots race tournaments and Rivals, earn and lose money, pay rent, buy homes, parts and better cars, get teams and appear in a live ledger, feed and world map. Their reaction times cannot go below 0.500 s. |
| Teams | Create a team for 100 SC (no Membership or 14-day rule). Teammates can be leaders, co-leaders, dealers or regular members. Team Status, Team HQ tabs (Members, Applications, Funds, Trophy Room), team bank deposits and withdrawals, quit forfeiture, Viewer team search and profiles, team Leaderboards, Rivals team columns and the World page all read the real in-game team registry. Applying or joining has no SC minimum. |
| Leaderboards and profiles | In-game racer and team boards (Street Credit, wealth, team size, reaction times and more), Viewer -> Racers search and profiles, real win/loss records and location badges. |
| Dashboards | Simulated Players dashboard with money, ledger, car times, tournament breakdown and in-game teams only; standalone World page with map, residents, teams, feed, Race Night and season archive. |

## How it fits together

```text
Original Flash client (devclient/, not in repo)
        │ HTTP :80  +  game socket :3724
        ▼
mock/server.py  ───── HTTP ─────▶  sim/playersim.py  (127.0.0.1:8766)
  rivals, leaderboard,                39 bots, economy, tournaments,
  viewer, team XML                    teams, Rivals timing, saves
        │ admin :8765                    │
        ▼                                ▼
  dev/state tools                sim/dashboard.py (:8770)  sim/world.py (:8771)
                                 live data, or the last saved snapshot when offline
```

| Piece | Path | Default address | Job |
|---|---|---|---|
| Game mock | `mock/server.py` | HTTP `:80`, socket `:3724`, admin `127.0.0.1:8765` | Speaks the client's game protocol and owns real account state. |
| Player simulator | `sim/playersim.py` | `127.0.0.1:8766` | Owns the 39 simulated racers, economy, tournaments, teams, Rivals timing and the ledger. |
| Simulated Players dashboard | `sim/dashboard.py` | `http://127.0.0.1:8770/` | Live stats, ledger, tournament breakdown and live team list. Falls back to the saved snapshot. |
| World page | `sim/world.py` | `http://127.0.0.1:8771/` | City map, residents, in-game teams, feed, Race Night and season archive. |
| Dev launcher and tools | `tools/` | - | Starting the stack, logging in, scripted clicks, state patches, tests. |

## Quick start

Run commands from the repository root. The servers and tests are pure Python (tested on Python 3.12) and need no third-party packages.

### Backend and dashboards without the game files

The simulator and both dashboards work on a fresh clone. Open two or more terminals:

```powershell
# Terminal 1: simulated players
python sim/playersim.py --port 8766 --save work/saves/default/playersim.json

# Terminal 2: simulated players dashboard (http://127.0.0.1:8770/)
python sim/dashboard.py --port 8770 --sim-url http://127.0.0.1:8766 --save work/saves/default/playersim.json

# Terminal 3: World page (http://127.0.0.1:8771/)
python sim/world.py --port 8771 --sim-url http://127.0.0.1:8766 --save work/saves/default/playersim.json
```

To also run the game-facing mock server, add:

```powershell
python mock/server.py --sim-url http://127.0.0.1:8766 --save work/saves/default/accounts.json
```

It uses local ports 80, 3724 and 8765, so those must be free. Without the original client it still answers the admin `state` endpoint and the automated tests, but nothing will connect to it.

### Play in the original client

1. Put your own extracted copy of the 1.003 client in `devclient/` so that `devclient/NittoLegendsBeta.exe` exists. It is not included in this repository (see [MILESTONES.md](MILESTONES.md) for the extraction notes).
2. Start everything with one command:

```powershell
python tools/devrun.py start
```

This starts the simulator, dashboard, World page and game mock, launches the client, patches its old hostnames in memory and logs in as **Tester**. The first plain `start` creates a fresh save; later runs resume it.

```powershell
python tools/devrun.py start --scenario work/scenarios/tester_compare.json   # reset from a starter scenario
python tools/devrun.py reset-save                                           # wipe the slot and start fresh
python tools/devrun.py state                                                # print current account and car state
python tools/devrun.py run work/scripts/diamond_showroom.txt                # replay a gamebot click script
python tools/devrun.py stop                                                 # stop game and all services
```

### Saves

State lives in one JSON save slot under `work/saves/default/`:

- `accounts.json` - real local accounts (Tester and anything created in game).
- `playersim.json` - simulated racers, wallets, teams, economy, world state and ledger.

Both servers auto-load on start and auto-save after changes. Direct server runs without `--save` stay in memory only. Rivals race history, chat backlog and timers are memory-only and reset when the game server restarts.

## Repository layout

| Path | Contents |
|---|---|
| `mock/` | Game-facing HTTP and socket server, Rivals director, leaderboard, viewer and team XML builders, crypto, editable catalogs (`dealer.json`, `parts.json`, `paints.json`, `world.json`, `newplayer.json`, `townlife.json`). |
| `sim/` | Simulated-player server, tournament rules, economy, ledger, teams, world simulation, dashboard and World page. |
| `tools/` | `devrun.py`, `devctl.py`, `gamebot.py`, `launch_game.py`, `patch_mem.py`, catalog builders and 22 `test_*.py` suites. |
| `work/scenarios/` | Ready-made starting states (for example `diamond.json`, `tuned_gtr.json`, `tester_compare.json`). |
| `work/scripts/` | Gamebot click scripts used to drive the client. |
| `protocol/` | CSV tables of recovered HTTP actions, socket handlers and direct Lingo calls. |
| `MILESTONES.md` | Chronological build log: what was built, what was verified live and what was still placeholder. |
| `PROTOCOL.md` | Protocol reference with endpoints, actions, XML shapes and flows. |

Not tracked, by design: `devclient/` (original client), `in/`, `out/`, game-derived avatars and SWF files in `mock/`, captures and research under `work/`, and bundled third-party tools. See `.gitignore`.

## Tests

Run every offline suite from the repository root:

```powershell
Get-ChildItem tools/test_*.py | ForEach-Object { python $_.FullName }
```

With the game files and fixtures present (as in the original development folder), all 22 suites pass. On a clean clone without them, 16 pass; the other six need excluded files:

| Suite | Missing it needs |
|---|---|
| `test_accounts.py` | `mock/newuserform.swf` |
| `test_rivals.py` | cached avatars under `devclient/cache/avatars/` |
| `test_teams.py` | `mock/teamavatars/` and `devclient/cache/teamAvatars/` |
| `test_viewer.py` | patched `devclient/cache/badges.swf` |
| `test_starter_balance.py` | `work/research/` folder for temporary data |
| `test_tc_sync.py` | `work/research/` folder for temporary data |

## Current limits

- **No game assets are shipped.** On a clean clone, `/avatars/...`, `/teamavatars/...` and `/newuserform.swf` return "not found". The stock client then shows the built-in grey default portrait for bots, has no crest image fallback, and cannot load the in-game Create an Account form. Linking your own extracted client and assets restores them.
- **Everything is local mock state.** Numbers are placeholders unless a milestone labels them as recovered or sourced. There is no database, only the single JSON save slot.
- **No authentication or anti-cheat.** Treat it as a local singleplayer sandbox.
- **Some flows lack a live-client pass.** Friendly Rivals races, wagers, pink slips, bracket dial-in, tournaments and teams have offline coverage; specific gaps are listed below.

## To-do list

### Make a clean clone self-contained

- [ ] Add generated placeholder player portraits and a default team crest, so avatar and crest requests always return a valid image.
- [ ] Provide a prebuilt or fallback Create an Account form (`mock/newuserform.swf`) so in-game signup works without game files.
- [ ] Make the six asset-dependent suites skip with a clear reason, or use generated fixtures, when game files are missing.
- [ ] Add a single backend-only start script for the simulator, dashboard and World page.
- [ ] Add one test runner that prints a pass/fail/skip summary for every suite.
- [ ] Add a small screenshot gallery to the repository so this README can show the client, dashboard and World page.

### Finish in-game systems

- [ ] Team play: Team Rivals races, team chat rooms, team elections, team badges and trophies, team avatar upload, and new bot-founded teams after the initial six.
- [ ] Align the Team Status page wording with the 100 SC creation rule (the stock client still prints the old Member, 5,000 SC and 14-day sentence).
- [ ] Remaining town services: Repair Shop and parts repair (`getrepairparts` / `repairparts`), garage diagnostics, Graphics Shop, License & Registration, and the separate Tires/CPR shop.
- [ ] Remaining tuning and wear: nitrous, race gas, oil/coolant/radiator wear, saved engine damage, launch control, detune, flywheel and LSD Drivetrain entries, and rim-dependent gear ratios.
- [ ] New-player flow: guided first-join tutorial steps, `earnincentive` rewards, `LRCR2` chat room list and remaining intro/profile dialogs.
- [ ] Human home life: weekly rent collection timer, and a review of placeholder rents and points move-in fees outside Diamond Point.
- [ ] Decide whether Rivals race history, chat backlog and timers should survive a server restart.

### Verify and fill in data

- [ ] Record live-client passes for flows that are still offline-tested only, such as a full five-round championship win, a winning money wager, pink-slip settlement and bracket dial-in races.
- [ ] Replace placeholder values when new sources turn up: stock torque curves for the remaining dealer cars, gear ratios, prices, specs, rents and prize values.
- [ ] Fill known art gaps: a stock 2009 R35 GT-R body, the four missing brand logos and unique wheel art for imported models.
- [ ] Add a CI workflow (GitHub Actions) that runs the asset-free suites on every push.
