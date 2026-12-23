# Nitto Legends 1320 Singleplayer

A local, singleplayer revival of **Nitto 1320 Legends** (build 1.003, Public Beta 0.10.03). A Python mock replaces the long-gone game services, so the original Flash client can log in, race, tune cars, join teams and take part in team play against 39 simulated racers.

The original server software and databases were never available. The mock speaks the client's recovered protocol and fills the gaps with clearly labelled placeholder data. It is a fan reverse-engineering project, not an official server.

- **[MILESTONES.md](MILESTONES.md)** - the full chronological build log and technical notes (this was the old README).
- **[PROTOCOL.md](PROTOCOL.md)** - the recovered HTTP and socket protocol used by the client.

## At a glance

- **39 simulated racers** with their own wallets, cars, parts, homes, styles and race results.
- **One activity per bot cycle:** a computer tournament to earn money, heads-up racing in the Rivals Strip lobby, or a whole-team Team Rivals match. Rooms list only the racers doing that activity; friendly no-wager Rivals races are mixed in by racer style.
- **6 seeded bot teams** plus any team you create in game, with up to **6 new bot-founded teams** appearing over time.
- **Team play:** Team Rivals races, team chat rooms, leadership elections, badges and trophies, custom team avatar uploads. Team Rivals races play inside the stock client's **Team Rivals Strip** room and race view; the Teams column lists only the racers fielded in the match while it runs, and the room's chat window carries your team chat and election commands.
- **151 dealership models**, **109 parts** (including 13 nitrous bottles and jets/foggers), **6 crate engines** and **3 tournament classes**.
- **Town shops:** Tires & Wheels, License & Registration plates and custom numbers, the Repair Shop with per-car wear, fluids and nitrous refills, plus the original Parts Showroom, Paint Shop and Dyno Garage.
- **44 documented milestones** and **26 offline test suites**.

## What is in the game

| Area | What works |
|---|---|
| Accounts and homes | Login, in-game Create an Account, three starter cars (Scion tC, Acura Integra GSR, Nissan Sentra SE-R), five neighborhoods, parking limits, moving home and impound. New players start in Toreno with $0, 0 points and 0 SC. |
| Dealership | 151 models across OE, Premium and Trophy categories, cash, points and members-only rules, paint swatches, trade-ins and selling. |
| Parts and tuning | 109 parts across 7 groups: bolt-ons, engine internals, forced induction systems (including nitrous bottles and jets/foggers), six crate engines, engine swaps, the Drivetrain Custom Gear Box, 42 paint colors and the Dyno Garage. Engine math runs in the stock client. |
| Racing | Practice Track and 24/7 Computer Tournaments in Amateur Challenge, Sport Challenge and Pro Challenge classes. |
| Town shops: Tires & Wheels | Toreno Tires and the wheel/tire stores in every neighborhood list the 14 stock wheel and tire parts grouped by brand and model (ShopMenu2CPR), tiered by neighborhood (`l <= shop location`), with live preview on the car and the usual cash/points purchase. Bought wheels and tires install on the selected car; the replaced part moves to spare parts. Wheels lower weight and add grip; tires add grip and launch stick to the mock profile. |
| Town shops: License & Registration | The 12 stock plate styles from `plates.swf` (Toreno, Newburge, Creekside, Vista Heights, Diamond Point, 1320 Legends, Yokohama/Tama/Himeji Japanese and Germany/France/Netherlands European designs). New cars arrive with their town's plate and a random stock number; the car's rear view, garage and race views draw it. Each town's License shop sells its styles (`buyplate`) and a custom number (`buyvanity`): cash price needs your home tier, points work anywhere, member-only flags, length/layout checks and per-style uniqueness. Issued plates persist in the save. Prices and town assignment are mock placeholders. |
| Town shops: Repair Shop and wear | Every car tracks wear percentages for pistons, connecting rods, valves, head gasket, engine block, oil, oil filter and coolant, sent to the stock RaceEngine in the engine XML (`aj..an`, `ap`, `av`, `ax`). A scored tournament round (`ctst`) and a settled Rivals race add mock per-race wear scaled by boost, compression and torque gain, or the larger wear reported by the stock engine telemetry. The Repair Shop's Parts and Service screen lists the damaged parts (stock `ci` codes, formatted titles/descriptions) and the Synthetic Lubricant Package, Oil Filter and Liquid Chill Coolant Additive; `repairparts` charges cash or points for the selected items and resets only those. |
| Town shops: Nitrous | 13 nitrous parts in two Forced Induction categories: 8 bottles (category 112, real client nitrous icon) and 5 gas foggers / nitrous jets (category 103, an unused real icon slot). Names and towns follow original NittoLegends news and archived setup lists: Creekside stocks the Formuline carbon bottles, 150 shot fogger and 150 shot jets, Vista Heights the Gasman aluminum bottles and 200 shot units, Diamond Point the members-only Gasman 250 Shot Fogger. Only the Formuline Single 10lb Carbon Fiber Bottle ($315, Creekside) and Gasman 250 Shot Fogger ($967, Members Only, Diamond Point) have captured original prices; all other prices and the $4/lb refill price are mock placeholders. A complete kit (one bottle plus one jet/fogger unit) sends `q` shot hp, `m` remaining lb and `t` tank lb to the stock RaceEngine. Hold Right Arrow or D to spray while in gear and watch the N2O gauge; the Repair Shop lists installed nitrous as a `ci=102` refill item (titles starting `2 ` draw two bottles). Remaining fuel is saved from tournament `ctst` `nr` and Rivals `RD` `nR` reports; spraying adds mock engine wear. |
| Rivals Strip | Lobby and chat, friendly / wager / pink-slip / bracket dial-in challenges, spectator view and tree lights (with the racing progress bar hidden for spectators). Every bot-vs-bot PvP race is hosted in game by an always-on race director, even with nobody watching; joining mid-race plays the current race from the start. The lobby lists only bots whose cycle activity is Rivals; a subset waits in the Next Match race queue while the rest stay in the room as idle spectators. Any lobby bot accepts a human challenge, even during a bot-race view (which yields to the human race), and a spectating bot is added to the race queue after racing the human. Their heads-up races mix no-wager friendlies and cash races by style (grinder/saver 50% friendly lean, hustler/high roller 10%; friendly moves SC but no cash). After a human race the stock finish/victory screen holds the room for the 12 s post-result window before the next lobby bot race is announced. |
| Simulated players | Each 6-minute cycle every bot has exactly one activity: tournament, Rivals lobby, or team race on one of the two whole bot teams picked for the cycle's Team Rivals match. Bots earn and lose money, pay rent, buy homes, parts and better cars, get teams and appear in a live ledger and dashboard; reaction times cannot go below 0.500 s. They also buy nitrous kits once they live in Creekside or above, spray them in heads-up Rivals races (bot-vs-bot and against a human), burn fuel and refill at cycle boundaries. Every simulated racer also carries a fixed mock number plate (home-town style, deterministic number) shown on challenge and race cards, race/spectator cars and garage views. Each bot keeps its full garage list, and Viewer profile -> Garage shows the current car and every spare it has kept or won, newest spare first. Full can/cannot reference: [SIMULATED_PLAYERS.md](SIMULATED_PLAYERS.md). |
| Teams | Create a team for 100 SC (no Membership or 14-day rule). Teammates can be leaders, co-leaders, dealers or regular members. Team Status, Team HQ tabs (Members, Applications, Funds, Trophy Room), team bank deposits and withdrawals, quit forfeiture, Viewer team search and profiles, team Leaderboards and Rivals team columns all read the real in-game team registry. Applying or joining has no SC minimum. |
| Team play | Team Rivals races (2-4 heads-up or bracket matches between two teams' bot racers; most match wins takes it; one automatic race per cycle between a seeded pair of whole all-bot teams; all racers on both teams spend that cycle on team-race activity), team chat rooms with bot teammates, team leadership elections with bot and player votes, team badges and trophies, leader-only custom JPEG team avatar upload and new bot-founded teams after the initial six (up to six, at most one every 3 cycles). **In the stock client:** Race Track -> Team Rivals Strip -> the Team Rivals Strip room plays every new simulator Team Rivals race (and replays the latest on entry) through the stock roster card, VS match card, two-car race view with team crests and dial-ins, match finish overlay and WINNING TEAM screen. Its Teams column shows only the racers fielded in the race currently playing (removed after the result); everyone else stays out of the room. The room's chat window is your team's chat room (history, live messages, bot replies); type `call election`, `election` or `vote <name>` there to run a team-leader election in the client. The dashboard's **Team play** card adds manual races, direct chat/election controls and full stats; badges/trophies and W-L also show in Team HQ, team leaderboards and team XML. |
| Leaderboards and profiles | In-game racer and team boards (Street Credit, wealth, team size, reaction times and more), Viewer -> Racers search and profiles, real win/loss records and location badges. A simulated racer's profile Garage shows every car they own: the current main car first, then spares newest first. |
| Dashboard | Simulated Players dashboard with money, ledger, car times, tournament breakdown, in-game teams and the interactive Team play card. |

### What the original game had

The archived official guide (`nittoverse.com/teams_*.aspx`, mirrored at `open1320legends.com/game-guide.html`) documents team roles (leader, co-leader, dealers, members), the communal team bank with ownership shares, 2-4 match team races with combined team scores and dealer/member betting limits, and custom team avatars. Its **Team Racing** page was still "Coming Soon" / "more info coming soon", trophy badges were tournament awards (gold first, silver second), and the client's election UI (`SectionModElection`) was a **moderator election**, not a team-leader vote. The 1.0.03 client still has a **Team Rivals Strip** area (Race Track -> Team Rivals Strip) with its own waiting screen, Team Challenge buttons and a complete team race presentation (roster card, VS match card, race view, winner screen), and the client's only chat window is the room chat. This project keeps the documented team structure and funds rules and labels Team Rivals, team chat rooms, team-leader elections and the team badge catalogue as local mock rules built from the dormant client features.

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
  dev/state tools                sim/dashboard.py (:8770)
                                 live data, or the last saved snapshot when offline
```

| Piece | Path | Default address | Job |
|---|---|---|---|
| Game mock | `mock/server.py` | HTTP `:80`, socket `:3724`, admin `127.0.0.1:8765` | Speaks the client's game protocol and owns real account state. |
| Player simulator | `sim/playersim.py` | `127.0.0.1:8766` | Owns the 39 simulated racers, economy, tournaments, teams, Rivals timing and the ledger. |
| Simulated Players dashboard | `sim/dashboard.py` | `http://127.0.0.1:8770/` | Live stats, ledger, tournament breakdown, live team list and the Team play card. Team play buttons proxy actions to the simulator; falls back to the saved snapshot when offline. |
| Dev launcher and tools | `tools/` | - | Starting the stack, logging in, scripted clicks, state patches, tests. |

## Quick start

Run commands from the repository root. The servers and tests are pure Python (tested on Python 3.12) and need no third-party packages.

### Backend and dashboard without the game files

The simulator and dashboard work on a fresh clone. Open two terminals:

```powershell
# Terminal 1: simulated players
python sim/playersim.py --port 8766 --save work/saves/default/playersim.json

# Terminal 2: simulated players dashboard (http://127.0.0.1:8770/)
python sim/dashboard.py --port 8770 --sim-url http://127.0.0.1:8766 --save work/saves/default/playersim.json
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

This starts the simulator, dashboard and game mock, launches the client, patches its old hostnames in memory and logs in as **Tester**. The first plain `start` creates a fresh save; later runs resume it.

```powershell
python tools/devrun.py start --scenario work/scenarios/tester_compare.json   # reset from a starter scenario
python tools/devrun.py reset-save                                           # wipe the slot and start fresh
python tools/devrun.py state                                                # print current account and car state
python tools/devrun.py run work/scripts/diamond_showroom.txt                # replay a gamebot click script
python tools/devrun.py stop                                                 # stop game and all services
```

### How the client finds the local server

The stock client still points at the long-dead `*.nittolegends.com` servers. `tools/patch_mem.py` (run automatically by `devrun.py start`) rewrites those hostnames inside the running 32-bit game process (`game`, `live`, `download`, `ugg` and `www`) to same-length `*.127.0.0.1.nip.io` names that resolve to this computer. It needs no admin rights and changes no files: the patch lives only in the running client's memory, so the game returns to its original hostnames when closed and a fresh launch patches it again. nip.io names need working public DNS; as an alternative, an administrator can map the original hostnames to `127.0.0.1` in the Windows `hosts` file instead.

If the game shows **Server Maintenance** on login, the patch only partly applied. With the client still open, apply it again:

```powershell
python tools/patch_mem.py --wait 15 --repeat 4 --interval 0.5
```

### Saves

State lives in one JSON save slot under `work/saves/default/`:

- `accounts.json` - real local accounts (Tester and anything created in game).
- `playersim.json` - simulated racers, wallets, teams, team play (Team Rivals, chat, elections, badges), economy and ledger.
- `teamavatars/` - custom JPEG crests uploaded by team leaders (up to 1 MB each, stored next to the save slot, not committed).

Both servers auto-load on start and auto-save after changes. Direct server runs without `--save` stay in memory only. Rivals race history, chat backlog and timers are memory-only and reset when the game server restarts. Simulated team play state (chat, elections, Team Rivals archive, badges, bot-founded teams) lives in `playersim.json`.

## Repository layout

| Path | Contents |
|---|---|
| `mock/` | Game-facing HTTP and socket server, Rivals director, leaderboard, viewer and team XML builders, team avatar upload serving, crypto, editable catalogs (`dealer.json`, `parts.json`, `paints.json`, `plates.json`, `world.json`, `newplayer.json`). |
| `sim/` | Simulated-player server, tournament rules, economy, ledger, teams and team play (Rivals, chat, elections, badges, bot-founded teams), plate, nitrous and garage rules, and dashboard. |
| `tools/` | `devrun.py`, `devctl.py`, `gamebot.py`, `launch_game.py`, `patch_mem.py`, catalog builders and 26 `test_*.py` suites. |
| `work/scenarios/` | Ready-made starting states (for example `diamond.json`, `tuned_gtr.json`, `tester_compare.json`). |
| `work/scripts/` | Gamebot click scripts used to drive the client. |
| `protocol/` | CSV tables of recovered HTTP actions, socket handlers and direct Lingo calls. |
| [SIMULATED_PLAYERS.md](SIMULATED_PLAYERS.md) | What the 39 simulated players can and cannot do, from cycles and Rivals races to cars, parts, teams and plates. |
| `MILESTONES.md` | Chronological build log: what was built, what was verified live and what was still placeholder. |
| `PROTOCOL.md` | Protocol reference with endpoints, actions, XML shapes and flows. |

Not tracked, by design: `devclient/` (original client), `in/`, `out/`, game-derived avatars and SWF files in `mock/`, captures and research under `work/`, and bundled third-party tools. See `.gitignore`.

## Tests

Run every offline suite from the repository root:

```powershell
Get-ChildItem tools/test_*.py | ForEach-Object { python $_.FullName }
```

With the game files and fixtures present (as in the original development folder), all 26 suites pass. On a clean clone without them, 20 pass (including the asset-free `test_team_play.py`, `test_team_client.py`, `test_activity_friendly.py`, `test_rivals_spectators.py` and `test_shops.py`); the other six need excluded files:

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
- **Some flows lack a live-client pass.** Friendly Rivals races, wagers, pink slips, bracket dial-in, tournaments, teams and team play have offline coverage; specific gaps are listed below.
- **Team play is simulator-first, now shown in the stock client.** Team Rivals races, team chat rooms, leadership elections, badges/trophies and bot-founded teams still run in the simulator. Each 6-minute cycle every bot has exactly one activity: tournament, Rivals Strip lobby, or team_race for the racers on the two whole bot teams picked for that cycle's automatic Team Rivals match (one seeded pair per cycle; team racers do not enter the lobby or earn tournament payouts). In the stock client, Race Track -> Team Rivals Strip joins the **Team Rivals Strip** room: new simulator Team Rivals races (automatic per cycle or started from the dashboard) play there through the stock roster card, VS match card, two-car race view and WINNING TEAM screen, and entering the idle room replays the latest race. The Teams column lists only the racers fielded in the match currently playing; they leave the room list after the WINNING TEAM hold. Races with nobody in room 2 are not auto-replayed, only the latest on entry. Your own team's matches are played as the two teams' bot racers; Tester watches from the room (no human-driven team race). The room's stock chat window shows your team's chat room and handles `call election` / `election` / `vote <name>`, with election notices, tallies and results posted there. Team elections use that chat window because the client's moderator-election section has no menu or button that opens it in build 1.0.03; there is no dedicated ballot screen. Manual races (which force an exhibition outside the cycle plan), direct controls, setup and full stats stay on the dashboard's **Team play** card, and badges/W-L surface in Team HQ, team leaderboards and team XML. Team badge IDs 21-29 and their art are mock placeholders, custom crest uploads are leader-only JPGs up to 1 MB, and Team Rivals races are friendly only (no wagers, pinks, SC or wallet moves).
- **Town shops are mock rules on top of the stock screens.** Plate style artwork and ids come from `plates.swf`, but which import plate is sold in which town, all plate and custom-number prices and member flags are editable placeholders in `mock/plates.json`. Repair prices, per-race wear amounts, stress scaling and fluid/consumable wear are mock formulas; worn parts do not stop a race being entered (the stock RaceEngine reads the damage fields and applies its own effects). Race gas and tire-stick compound refills are still not sold, radiator wear is not tracked separately, and the detune, flywheel, limited-slip and rim-dependent gear-ratio tuning entries remain unimplemented. Launch control has only a dormant part-category hook in the client (no original catalog entry, price or guide mention), so it is recorded as a cut/stub feature rather than a missing original one. Wheel and tire fitment is universal in the mock (no per-car brake or rim-size rules beyond shop tier), and cash tire/wheel purchases auto-install on the selected car.
- **Nitrous is a mock layer on the stock RaceEngine hooks.** Part names, towns and the two priced entries (Formuline Single 10lb Carbon Fiber Bottle $315 at Creekside; Gasman 250 Shot Fogger $967 Members Only at Diamond Point) come from the original news archive and an archived player build list. The other 11 part prices, the 30 lb reading of the 15lb two-bottle kit, the $4/lb refill price, bot consumption/ET estimates and the extra nitrous wear load are placeholders. Practice and dyno runs do not persist fuel or wear (the stock practice flow reports no run telemetry to the server). Bots use nitrous only in heads-up Rivals races, not in bracket tournaments or Team Rivals, and refill at a cycle boundary when they can afford it. The original 2008 member 15% discount on parts and repair-shop costs (including nitrous refills) is not applied in this mock.
- **Simulated Rivals Strip bot races are mock pacing.** Two random lobby bots race every 30-60 s of live time; each pairing is friendly (no wager) or a cash race for the higher of the two style stakes, chosen by style preference (grinder/saver 50% friendly lean, hustler/high roller 10%, so a pairing uses the friendlier style's rate). Friendly bot races need no wallet balance, leave both wallets unchanged and still move Street Credit and W-L; a cash pairing is skipped when either wallet cannot cover the stake. A bot can be drawn again for a later slot; the Next Match preview only hides races whose racers are already in an earlier preview row. Every simulated racer's plate is fixed mock data (home-town plate style plus a number hashed from the racer id, stored in `playersim.json`): bots do not buy plate styles or custom numbers, but the players' own plates work as described in the town shops bullet above. A bot's profile Garage reads its saved `garage` list: the current main car first, then spare cars newest first, one `<car>` node per owned car. Old saves without that list are backfilled from `car_purchase` ledger notes where available and deterministic starter-car placeholder spares for older unknown gaps. All of a bot's cars share its one fixed mock plate, and only the main car carries the active engine/parts build (spares are view-only garage records with model, name and colour). A human Rivals race result stays on screen for the same 12 s post-RW hold as a spectated bot race (`BOT_RACE_RETURN_HOLD_S`): while the finish overlay/victory screen is up, the next queued lobby bot race waits instead of replacing it. A new human challenge clears the hold immediately, and leaving the room releases it.

## To-do list

### Make a clean clone self-contained

- [ ] Add generated placeholder player portraits and a default team crest, so avatar and crest requests always return a valid image.
- [ ] Provide a prebuilt or fallback Create an Account form (`mock/newuserform.swf`) so in-game signup works without game files.
- [ ] Make the six asset-dependent suites skip with a clear reason, or use generated fixtures, when game files are missing.
- [ ] Add a single backend-only start script for the simulator and dashboard.
- [ ] Add one test runner that prints a pass/fail/skip summary for every suite.
- [ ] Add a small screenshot gallery to the repository so this README can show the client and dashboard.

### Finish in-game systems

- [x] Team play: Team Rivals races, team chat rooms, team elections, team badges and trophies, team avatar upload, and new bot-founded teams after the initial six. (Simulator + dashboard card; see Current limits.)
- [x] Play Team Rivals matches inside the stock client race view, and show team chat and team elections in the stock client. (Team Rivals Strip room 2, stock roster/VS/race/winner screens; team chat and election commands in the room's stock chat window. A dedicated ballot screen is not possible without changing the client: build 1.0.03 never opens its moderator-election section.)
- [x] Give every simulated racer one activity per cycle (tournament, Rivals lobby or whole-team team race), list only active match racers in the Team Rivals Strip, and let Rivals lobby bots choose style-based friendly or cash heads-up races. (Seeded whole-team pairing per cycle, full stock LRCU roster snapshots in room 2, friendly bot races move SC but no wallets.)
- [ ] Align the Team Status page wording with the 100 SC creation rule (the stock client still prints the old Member, 5,000 SC and 14-day sentence).
- [ ] Remaining town services: garage diagnostics (`getinstalledenginepartbyaccountcar`), Graphics Shop custom vinyl uploads (`buypartugg`), dealership test drives, and the CPC/CPR shop extras beyond wheels and tires.
- [x] Tires & Wheels shop (`getallwheelstires`, brand/model menu, purchases and installs) and License & Registration (plate styles, stock plates, `buyplate`, custom numbers via `buyvanity`, plates drawn on the car).
- [x] Repair Shop (`getrepairparts` / `repairparts`) with saved engine and fluid wear fed from scored tournament rounds and Rivals races.
- [x] Nitrous oxide parts (bottles + gas foggers/nitrous jets), engine XML `q/m/t`, Repair Shop refills and wear, human race use and simulated-player buying/refill/use.
- [ ] Remaining tuning and wear: race gas and tire-stick consumables, radiator wear, parts fully breaking/blocking races, detune, flywheel and LSD Drivetrain entries, and rim-dependent gear ratios.
- [ ] New-player flow: guided first-join tutorial steps, `earnincentive` rewards, `LRCR2` chat room list and remaining intro/profile dialogs.
- [ ] Human home life: weekly rent collection timer, and a review of placeholder rents and points move-in fees outside Diamond Point.
- [ ] Decide whether Rivals race history, chat backlog and timers should survive a server restart.

### Verify and fill in data

- [ ] Record live-client passes for flows that are still offline-tested only, such as a full five-round championship win, a winning money wager, pink-slip settlement and bracket dial-in races.
- [ ] Replace placeholder values when new sources turn up: stock torque curves for the remaining dealer cars, gear ratios, prices, specs, rents and prize values.
- [ ] Fill known art gaps: a stock 2009 R35 GT-R body, the four missing brand logos and unique wheel art for imported models.
- [ ] Add a CI workflow (GitHub Actions) that runs the asset-free suites on every push.
