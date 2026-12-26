# Nitto Legends 1320 Singleplayer

A local, singleplayer revival of **Nitto 1320 Legends** (build 1.003, Public Beta 0.10.03). A Python mock replaces the long-gone game services, so the original Flash client can log in, race, tune cars, join teams and take part in team play against 100 simulated racers.

The original server software and databases were never available. The mock speaks the client's recovered protocol and fills the gaps with clearly labelled placeholder data. It is a fan reverse-engineering project, not an official server.

- **[MILESTONES.md](MILESTONES.md)** - the full chronological build log and technical notes (this was the old README).
- **[PROTOCOL.md](PROTOCOL.md)** - the recovered HTTP and socket protocol used by the client.
- **[CACHE_COMPARISON.md](CACHE_COMPARISON.md)** - the read-only cache comparison tool, how to run it and what the 1.003 baseline, Nev-l and other builds share or differ in.

## TL;DR

Clone the repo, extract the 1.003 client from [archive.org/details/nitto-1320-legends](https://archive.org/details/nitto-1320-legends) into `devclient/`, and start the stack:

```powershell
git clone https://github.com/chipsplease/nitto-legends-1320-singleplayer.git
cd nitto-legends-1320-singleplayer

# Download the all-versions archive (about 625 MB) and extract the 1.003 client into devclient/
New-Item -ItemType Directory -Force in | Out-Null
Invoke-WebRequest https://archive.org/download/nitto-1320-legends/1320LegendsALLVERSIONS.zip -OutFile in/1320LegendsALLVERSIONS.zip
Expand-Archive in/1320LegendsALLVERSIONS.zip -DestinationPath in
Expand-Archive in/1320Legends01003.zip -DestinationPath devclient

# Start the simulator, dashboard, game mock and the stock client (logs in as Tester)
python tools/devrun.py start
```

The client is not shipped in this repo; after extraction `devclient/NittoLegendsBeta.exe` exists. Both `in/` and `devclient/` are gitignored, so the checkout stays clean. See [Quick start](#quick-start) for running without the client and for the other dev commands.

## At a glance

- **100 simulated racers** with their own wallets, cars, parts, homes, styles and race results (25 of each money style, dealt a balanced rookie roster).
- **One activity per bot cycle:** a computer tournament to earn money, racing in the Rivals Strip lobby, or a whole-team Team Rivals match. Tournament bots are locked into live seeded brackets from the cycle start: five rounds 72 seconds apart (final at the 6-minute boundary), cash and a time slip paid per won round, early stop on a loss, and a freed Strip regular can pass one extra roll into the Rivals lobby for the rest of the cycle. Rooms list only the racers doing that activity; lobby bot races mix heads-up and bracket dial-in races (about half each, seeded) and friendly no-wager races by racer style.
- **10 seeded bot teams of 10 racers each** (covering all 100 bots) plus any team you create in game, with up to **6 new bot-founded teams** appearing over time.
- **Team play:** Team Rivals races, team chat rooms, leadership elections, badges and trophies, custom team avatar uploads. Team Rivals races play inside the stock client's **Team Rivals Strip** room and race view; the Teams column lists only the racers fielded in the match while it runs, and the room's chat window carries your team chat and election commands.
- **151 dealership models**, **109 parts** (including 13 nitrous bottles and jets/foggers), **6 crate engines** and **3 tournament classes**.
- **Town shops:** Tires & Wheels, License & Registration plates and custom numbers, the Repair Shop with per-car wear, fluids and nitrous refills, plus the original Parts Showroom, Paint Shop and Dyno Garage.
- **53 documented milestones** and **33 offline test suites**.

## What is in the game

| Area | What works |
|---|---|
| Accounts and homes | Login, in-game Create an Account, three starter cars (Scion tC, Acura Integra GSR, Nissan Sentra SE-R), five neighborhoods, parking limits, moving home and impound. New players start in Toreno with $0, 0 points and 0 SC. |
| Dealership | 151 models across OE, Premium and Trophy categories, cash, points and members-only rules, paint swatches, trade-ins and selling. |
| Used Cars | The classifieds lot: browse and filter bot and local-account listings (15 per page), open a listing with car view, plate and installed parts, list an owned car for six days (locked while listed, non-refundable listing fee, optional private password and trade offers), retract it, buy it or make/accept/decline/cancel trade offers. Installed parts travel with the car: a buyer gets the listed car's car parts and engine internals fitted on the new car, a bot buyer absorbs them into its build, and a bot's asking price includes the parts' trade-in value (50% of catalog cash; bots pay up to 75% of model cash plus that value). Simulated players list eligible spare cars and upgrade through the lot; they never list their best or last car (best is judged with upgrades). Places, fees and prices are editable mock values. |
| Parts and tuning | 109 parts across 7 groups: bolt-ons, engine internals, forced induction systems (including nitrous bottles and jets/foggers), six crate engines, engine swaps, the Drivetrain Custom Gear Box, 42 paint colors and the Dyno Garage. Engine math runs in the stock client. |
| Racing | Practice Track and 24/7 Computer Tournaments in Amateur Challenge, Sport Challenge and Pro Challenge classes. |
| Town shops: Tires & Wheels | Toreno Tires and the wheel/tire stores in every neighborhood list the 14 stock wheel and tire parts grouped by brand and model (ShopMenu2CPR), tiered by neighborhood (`l <= shop location`), with live preview on the car and the usual cash/points purchase. Bought wheels and tires install on the selected car; the replaced part moves to spare parts. Wheels lower weight and add grip; tires add grip and launch stick to the mock profile. |
| Town shops: License & Registration | The 12 stock plate styles from `plates.swf` (Toreno, Newburge, Creekside, Vista Heights, Diamond Point, 1320 Legends, Yokohama/Tama/Himeji Japanese and Germany/France/Netherlands European designs). New cars arrive with their town's plate and a random stock number; the car's rear view, garage and race views draw it. Each town's License shop sells its styles (`buyplate`) and a custom number (`buyvanity`): cash price needs your home tier, points work anywhere, member-only flags, length/layout checks and per-style uniqueness. Issued plates persist in the save. Prices and town assignment are mock placeholders. |
| Town shops: Repair Shop and wear | Every car tracks wear percentages for pistons, connecting rods, valves, head gasket, engine block, oil, oil filter and coolant, sent to the stock RaceEngine in the engine XML (`aj..an`, `ap`, `av`, `ax`). A scored tournament round (`ctst`) and a settled Rivals race add mock per-race wear scaled by boost, compression and torque gain, or the larger wear reported by the stock engine telemetry. The Repair Shop's Parts and Service screen lists the damaged parts (stock `ci` codes, formatted titles/descriptions) and the Synthetic Lubricant Package, Oil Filter and Liquid Chill Coolant Additive; `repairparts` charges cash or points for the selected items and resets only those. |
| Town shops: Nitrous | 13 nitrous parts in two Forced Induction categories: 8 bottles (category 112, real client nitrous icon) and 5 gas foggers / nitrous jets (category 103, an unused real icon slot). Names and towns follow original NittoLegends news and archived setup lists: Creekside stocks the Formuline carbon bottles, 150 shot fogger and 150 shot jets, Vista Heights the Gasman aluminum bottles and 200 shot units, Diamond Point the members-only Gasman 250 Shot Fogger. Only the Formuline Single 10lb Carbon Fiber Bottle ($315, Creekside) and Gasman 250 Shot Fogger ($967, Members Only, Diamond Point) have captured original prices; all other prices and the $4/lb refill price are mock placeholders. A complete kit (one bottle plus one jet/fogger unit) sends `q` shot hp, `m` remaining lb and `t` tank lb to the stock RaceEngine. Hold Right Arrow or D to spray while in gear and watch the N2O gauge; the Repair Shop lists installed nitrous as a `ci=102` refill item (titles starting `2 ` draw two bottles). Remaining fuel is saved from tournament `ctst` `nr` and Rivals `RD` `nR` reports; spraying adds mock engine wear. |
| Rivals Strip | Lobby and chat, friendly / wager / pink-slip / bracket dial-in challenges, spectator view and tree lights (with the racing progress bar hidden for spectators). Every bot-vs-bot PvP race is hosted in game by an always-on race director, even with nobody watching; joining mid-race plays the current race from the start. Every bot can roll into the lobby, but the room holds at most 20 bots per cycle (picked round-robin across the four styles, five per style when enough qualify; the other 80 play tournaments that cycle). Most queued bots wait in the Next Match race queue while the rest stay in the room as idle spectators. Only an idle spectator accepts a human challenge, even during a bot-race view (which yields to the human race); after racing the human, that spectator joins the race queue and the oldest free queued bot steps out. Pink slips and money bets over $999 need 5,000 Street Credit on both sides, human and simulated player alike (Milestone 52). Their bot-vs-bot races mix heads-up and bracket dial-in (about half each, seeded; each bot dials its own `bt` and sprays nitrous like heads-up, so a sprayed run can break out); both modes mix no-wager friendlies and cash races by style (grinder/saver 50% friendly lean, hustler/high roller 10%; friendly moves SC but no cash). Bracket races show both dial-ins on the announce card, give the slower dial the head start in the race view, count in shared W-L and fill the Bracket group on the Top King of the Hill Streaks leaderboard from a separate bracket win streak. Every queued bot is booked into exactly one pending Next Match race (one fixed mode and stake, never queued for two races), a bot that is queued or racing declines human challenges until its race is finished (only idle spectators accept), and a race's two racers leave the pending list while that race is on track. While watching, each bot's RT appears on its lane when its car launches, its ET and trap speed appear when it crosses the line, and the round Cheer/Boo buttons hide on green (the thin Boo/Cheer bar stays); mid-race joiners get the same from the start. After a human race the stock finish/victory screen holds the room for the 12 s post-result window before the next lobby bot race is announced. Simulated players are club members by default (Milestone 53), so their room-list names and chat lines are member green. |
| Simulated players | Each 6-minute cycle every bot has exactly one activity: tournament, Rivals lobby, or team race on one of the two whole bot teams picked for the cycle's Team Rivals match. A tournament bot is locked into its seeded bracket from the cycle start for at most 6 minutes: rounds play 72 s apart (round 1 at +1:12, final at +6:00), each won round pays its prize and logs a time slip right away, and a lost round stops the run early. A Strip regular freed by an early exit gets one extra style-weighted lobby roll and, if it passes with enough wallet for its stake, is not saving toward a goal and the 20-bot lobby has a free seat, joins the Rivals lobby for the rest of the cycle. Bots also use the Used Cars lot: they may list only garage spares that are not their quickest car with upgrades counted (and never their main car), pay the listing fee, keep at least one car, price installed parts into their asking price, and buy affordable quicker listings (within 75% of model cash plus parts value) as a new main car, taking the listing's parts into their build; bot trade offers are accepted only for a car that is quicker with its own parts when the bot can cover the trade fee, and a bot's listed car is handed over with its installed parts. Bots earn and lose money, pay rent, buy homes, parts and better cars, get teams and appear in a live ledger and dashboard; reaction times cannot go below 0.500 s. The 100-bot roster is balanced by style (25 bots each, reaction times, ET offsets and starter cars dealt evenly, ten seeded bot teams of ten), the Rivals Strip lobby holds at most 20 bots per cycle, and a bot still short of its home or turbo/supercharger kit savings goal spends the cycle in a tournament instead of a cash Rivals race until it can afford the goal. They also buy nitrous kits once they live in Creekside or above, spray them in heads-up Rivals races (bot-vs-bot and against a human) and in bot-vs-bot Rivals bracket races (where the dial-in stays the plain `bt`, so spraying can break out), burn fuel and refill at cycle boundaries. A separate bracket win streak extends only on bracket wins and resets on any loss; its best value fills the leaderboard's Bracket column. Every simulated racer also carries a fixed mock number plate (home-town style, deterministic number) shown on challenge and race cards, race/spectator cars and garage views. Each bot keeps its full garage list, and Viewer profile -> Garage shows the current car and every spare it has kept or won, newest spare first. Every simulated player is a club member by default (Milestone 53): member status in Rivals and the member Used Cars rates ($25 listing, 3% sale commission, $50 trade fee), with an explicit `member: false` override kept if a save sets one. Full can/cannot reference: [SIMULATED_PLAYERS.md](SIMULATED_PLAYERS.md). |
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
  rivals, leaderboard,                100 bots, economy, tournaments,
  viewer, team XML                    teams, Rivals timing, saves
        │ admin :8765                    │
        ▼                                ▼
  dev/state tools                sim/dashboard.py (:8770)
                                 live data, or the last saved snapshot when offline
```

| Piece | Path | Default address | Job |
|---|---|---|---|
| Game mock | `mock/server.py` | HTTP `:80`, socket `:3724`, admin `127.0.0.1:8765` | Speaks the client's game protocol and owns real account state. |
| Player simulator | `sim/playersim.py` | `127.0.0.1:8766` | Owns the 100 simulated racers, economy, tournaments, teams, Rivals timing and the ledger. |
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
- `playersim.json` - simulated racers, wallets, teams, team play (Team Rivals, chat, elections, badges), economy and ledger, live Used Cars listings/trade offers and bot market schedules.
- `teamavatars/` - custom JPEG crests uploaded by team leaders (up to 1 MB each, stored next to the save slot, not committed).

Both servers auto-load on start and auto-save after changes. Direct server runs without `--save` stay in memory only. Rivals race history, chat backlog and timers are memory-only and reset when the game server restarts. Simulated team play state (chat, elections, Team Rivals archive, badges, bot-founded teams) lives in `playersim.json`.

## Repository layout

| Path | Contents |
|---|---|
| `mock/` | Game-facing HTTP and socket server, Used Cars classifieds relay and trade escrow, Rivals director, leaderboard, viewer and team XML builders, team avatar upload serving, crypto, editable catalogs (`dealer.json`, `parts.json`, `paints.json`, `plates.json`, `world.json` including Used Cars fees, `newplayer.json`). |
| `sim/` | Simulated-player server, tournament rules, economy, ledger, Used Cars market and bot listing/buying/trading rules (`usedcars.py`), teams and team play (Rivals, chat, elections, badges, bot-founded teams), plate, nitrous and garage rules, and dashboard. |
| `tools/` | `devrun.py`, `devctl.py`, `gamebot.py`, `launch_game.py`, `patch_mem.py`, `compare_cache.py`, `extract_cache_zip.py`, `build_newuserform.py` with `tools/newuserform_src/`, catalog builders and 33 `test_*.py` suites. |
| `work/scenarios/` | Ready-made starting states (for example `diamond.json`, `tuned_gtr.json`, `tester_compare.json`). |
| `work/scripts/` | Gamebot click scripts used to drive the client. |
| `protocol/` | CSV tables of recovered HTTP actions, socket handlers and direct Lingo calls. |
| [SIMULATED_PLAYERS.md](SIMULATED_PLAYERS.md) | What the 100 simulated players can and cannot do, from cycles and Rivals races to cars, parts, teams and plates. |
| [CACHE_COMPARISON.md](CACHE_COMPARISON.md) | Read-only cache comparison: statuses, report layout, the Nev-l findings, other builds and the answered open questions. |
| `MILESTONES.md` | Chronological build log: what was built, what was verified live and what was still placeholder. |
| `PROTOCOL.md` | Protocol reference with endpoints, actions, XML shapes and flows. |

Not tracked, by design: `devclient/` (original client), `in/`, `out/`, game-derived avatars and SWF files in `mock/`, captures and research under `work/`, and bundled third-party tools. See `.gitignore`.

## Tests

Run every offline suite from the repository root:

```powershell
Get-ChildItem tools/test_*.py | ForEach-Object { python $_.FullName }
```

With the game files and fixtures present (as in the original development folder), all 33 suites pass. On a clean clone without them, 27 pass (including the asset-free `test_bot_bracket.py`, `test_usedcars.py`, `test_spectator_hud.py`, `test_balance.py`, `test_live_tournaments.py`, `test_team_play.py`, `test_team_client.py`, `test_activity_friendly.py`, `test_rivals_spectators.py`, `test_shops.py`, `test_members.py` and `test_compare_cache.py`); the other six need excluded files:

| Suite | Missing it needs |
|---|---|
| `test_accounts.py` | `mock/newuserform.swf`, plus the Nev-l source `work/research/cache_sources/nev-l/cache/misc/newuserform.swf` and Java + FFDec (`../nitto1320/tools/ffdec/ffdec.jar`) for its builder consistency check |
| `test_rivals.py` | cached avatars under `devclient/cache/avatars/` |
| `test_teams.py` | `mock/teamavatars/` and `devclient/cache/teamAvatars/` |
| `test_viewer.py` | patched `devclient/cache/badges.swf` |
| `test_starter_balance.py` | `work/research/` folder for temporary data |
| `test_tc_sync.py` | `work/research/` folder for temporary data |

### Cache comparison

A separate read-only research tool shows which files differ between a fresh 1.003 cache and other caches. It never copies, patches, imports or runs game files, and it writes only `diff.csv` and `summary.md` into its `--out` folder:

```powershell
python tools/compare_cache.py work/research/cache_sources/baseline_01003/cache work/research/cache_sources/nev-l/cache --out work/research/cache_diff
```

- Fresh baseline and other builds come from `1320LegendsALLVERSIONS.zip` through `tools/extract_cache_zip.py`, which validates every ZIP entry before writing so nothing can extract outside `--dest`.
- Statuses are `same`, `repacked` (same SWF version and decompressed body, different compressed bytes), `changed`, `new`, `baseline_only` and `error` (unreadable, corrupt SWF or Git LFS pointer). Matching ignores letter case; `car/decals` and `car/userDecals` are counted separately from `car`.
- In the Nev-l comparison (commit `4e5ca5b`), `misc/newuserform.swf` and `misc/rc.swf` are new (the baseline does not have them), `misc/lb.swf`, `misc/news.swf` and `badges/badges.swf` changed, the four missing car logos (78, 140, 148, 163) are absent from both caches, and 96 new car body files plus 213 new wheel files are listed as priority findings.
- Every cache-bearing build in the all-versions ZIP and `devclient/cache` were also compared. None of the older builds or `devclient/cache` has `misc/newuserform.swf` or the four logos. Full tables and report paths are in [CACHE_COMPARISON.md](CACHE_COMPARISON.md); `work/research/` stays out of Git.

## Current limits

- **No game assets are shipped.** On a clean clone, `/avatars/...`, `/teamavatars/...` and `/newuserform.swf` return "not found". The stock client then shows the built-in grey default portrait for bots, has no crest image fallback, and cannot load the in-game Create an Account form. Linking your own extracted client and assets restores them.
- **Create an Account Step 2 is the adapted original Nev-l form.** `mock/newuserform.swf` is built by `tools/build_newuserform.py` from `work/research/cache_sources/nev-l/cache/misc/newuserform.swf` (Nev-l cache, not tracked) plus the ActionScript overrides in `tools/newuserform_src/`, compiled through FFDec. The Nev-l file was modified: it carried a "Hacked By Mr.TwEaK" splash text and an added car-photo background, both stripped by the builder, and it used old `registerswf` / `__nittoQueue` / `getcode` hooks that 1.003 does not use. The adapted form keeps the original artwork and shows all original fields, but only **Racer Name, New Password and Confirm Password** are required and sent; Email (optional), Zip/Postal Code, Birth Year, Male/Female, Color Code and the Code (CAPTCHA) box stay visible as optional/ignored artwork (the Code box is visual only and never calls `getcode`, and the car/colour/wheels come from Step 1). There is no password-strength or age check server-side beyond the mock rules (Racer Name 3-20 `A-Z a-z 0-9 _`, password 6-20 printable non-space characters, different from the name, confirmation matching). Rebuilding the SWF needs Java and FFDec.
- **Everything is local mock state.** Numbers are placeholders unless a milestone labels them as recovered or sourced. There is no database, only the single JSON save slot.
- **No authentication or anti-cheat.** Treat it as a local singleplayer sandbox.
- **Some flows lack a live-client pass.** Friendly Rivals races, wagers, pink slips, bracket dial-in, tournaments, teams and team play have offline coverage; specific gaps are listed below.
- **Team play is simulator-first, now shown in the stock client.** Team Rivals races, team chat rooms, leadership elections, badges/trophies and bot-founded teams still run in the simulator. Each 6-minute cycle every bot has exactly one activity: tournament, Rivals Strip lobby, or team_race for the racers on the two whole bot teams picked for that cycle's automatic Team Rivals match (one seeded pair per cycle; team racers do not enter the lobby or earn tournament payouts). In the stock client, Race Track -> Team Rivals Strip joins the **Team Rivals Strip** room: new simulator Team Rivals races (automatic per cycle or started from the dashboard) play there through the stock roster card, VS match card, two-car race view and WINNING TEAM screen, and entering the idle room replays the latest race. The Teams column lists only the racers fielded in the match currently playing; they leave the room list after the WINNING TEAM hold. Races with nobody in room 2 are not auto-replayed, only the latest on entry. Your own team's matches are played as the two teams' bot racers; Tester watches from the room (no human-driven team race). The room's stock chat window shows your team's chat room and handles `call election` / `election` / `vote <name>`, with election notices, tallies and results posted there. Team elections use that chat window because the client's moderator-election section has no menu or button that opens it in build 1.0.03; there is no dedicated ballot screen. Manual races (which force an exhibition outside the cycle plan), direct controls, setup and full stats stay on the dashboard's **Team play** card, and badges/W-L surface in Team HQ, team leaderboards and team XML. Team badge IDs 21-29 and their art are mock placeholders, custom crest uploads are leader-only JPGs up to 1 MB, and Team Rivals races are friendly only (no wagers, pinks, SC or wallet moves).
- **Town shops are mock rules on top of the stock screens.** Plate style artwork and ids come from `plates.swf`, but which import plate is sold in which town, all plate and custom-number prices and member flags are editable placeholders in `mock/plates.json`. Repair prices, per-race wear amounts, stress scaling and fluid/consumable wear are mock formulas; worn parts do not stop a race being entered (the stock RaceEngine reads the damage fields and applies its own effects). Race gas and tire-stick compound refills are still not sold, radiator wear is not tracked separately, and the detune, flywheel, limited-slip and rim-dependent gear-ratio tuning entries remain unimplemented. Launch control has only a dormant part-category hook in the client (no original catalog entry, price or guide mention), so it is recorded as a cut/stub feature rather than a missing original one. Wheel and tire fitment is universal in the mock (no per-car brake or rim-size rules beyond shop tier), and cash tire/wheel purchases auto-install on the selected car.
- **Nitrous is a mock layer on the stock RaceEngine hooks.** Part names, towns and the two priced entries (Formuline Single 10lb Carbon Fiber Bottle $315 at Creekside; Gasman 250 Shot Fogger $967 Members Only at Diamond Point) come from the original news archive and an archived player build list. The other 11 part prices, the 30 lb reading of the 15lb two-bottle kit, the $4/lb refill price, bot consumption/ET estimates and the extra nitrous wear load are placeholders. Practice and dyno runs do not persist fuel or wear (the stock practice flow reports no run telemetry to the server). Bots use nitrous only in heads-up Rivals races, not in bracket tournaments or Team Rivals, and refill at a cycle boundary when they can afford it. The original 2008 member 15% discount on parts and repair-shop costs (including nitrous refills) is not applied in this mock.
- **Cache comparison is read-only research.** `tools/compare_cache.py` reports differences between caches but imports nothing; its Nev-l and other-build reports live under `work/research/cache_diff/` (not tracked). Nev-l is a revival-server cache with mixed origin, so its `badges.swf`, `misc` screens and new car art are findings for review, not verified original 1.003 files. Only Nev-l has extra `misc` screens (`newuserform.swf`, `rc.swf`); no other build, `devclient/cache` or Nev-l contains the missing logos (78, 140, 148, 163), and comparing text and images inside changed SWFs is not implemented.
- **Simulated Rivals Strip bot races are mock pacing.** Two random lobby bots race every 30-60 s of live time; each pairing rolls a seeded coin for heads-up or bracket dial-in (about half each, Milestone 49) and is friendly (no wager) or a cash race for the higher of the two style stakes, chosen by style preference (grinder/saver 50% friendly lean, hustler/high roller 10%, so a pairing uses the friendlier style's rate). In a bracket race each bot dials its own `bt` and sprays nitrous like a heads-up pass; lowest `rt + et - dial-in` wins, a red light or breakout loses, both out goes to the bot closer to its dial-in, then lower reaction time, then a seeded pick. Queued bots are booked into pending pairs one race each, and a bot that is queued or racing will not accept a human challenge until its race is finished; the racing pair is also left out of every pending Next Match row. Bot `bt` values are the mock stock weight/horsepower formula, not measured original ET data; when both break out, the win light can go to a bot that crossed second, as in real bracket racing. Friendly bot races need no wallet balance, leave both wallets unchanged and still move Street Credit and W-L; a cash pairing is skipped when either wallet cannot cover the stake. A bot can be drawn again for a later slot; the Next Match preview only hides races whose racers are already in an earlier preview row. Every simulated racer's plate is fixed mock data (home-town plate style plus a number hashed from the racer id, stored in `playersim.json`): bots do not buy plate styles or custom numbers, but the players' own plates work as described in the town shops bullet above. A bot's profile Garage reads its saved `garage` list: the current main car first, then spare cars newest first, one `<car>` node per owned car. Old saves without that list are backfilled from `car_purchase` ledger notes where available and deterministic starter-car placeholder spares for older unknown gaps. All of a bot's cars share its one fixed mock plate, and only the main car carries the bot's active engine/parts build (spares are garage records with model, name and colour, plus any installed parts that arrived with the car in a trade; those travel with it if it is later sold). A human Rivals race result stays on screen for the same 12 s post-RW hold as a spectated bot race (`BOT_RACE_RETURN_HOLD_S`): while the finish overlay/victory screen is up, the next queued lobby bot race waits instead of replacing it. A new human challenge clears the hold immediately, and leaving the room releases it.
- **Simulated-player membership is a status flag plus Used Cars rates.** All simulated players are members by default (Milestone 53), which drives their Rivals member colour/status and the member Used Cars fees. The original 15% member discount on parts and Repair Shop costs (including nitrous refills) is not applied for bots or humans, and bots do not buy members-only dealer cars or plates (their shopping already ignores those flags). The local account Tester keeps its own membership flag (non-member unless set with `devctl.py set member=true`).

## To-do list

### Make a clean clone self-contained

- [ ] Add generated placeholder player portraits and a default team crest, so avatar and crest requests always return a valid image.
- [ ] Provide a prebuilt or fallback Create an Account form (`mock/newuserform.swf`) for clean clones without the Nev-l original or Java/FFDec; the current form is adapted from the Nev-l cache at build time.
- [ ] Make the six asset-dependent suites skip with a clear reason, or use generated fixtures, when game files are missing.
- [ ] Add a single backend-only start script for the simulator and dashboard.
- [ ] Add one test runner that prints a pass/fail/skip summary for every suite.
- [ ] Add a small screenshot gallery to the repository so this README can show the client and dashboard.

### Finish in-game systems

- [x] Team play: Team Rivals races, team chat rooms, team elections, team badges and trophies, team avatar upload, and new bot-founded teams after the initial ten seeded teams. (Simulator + dashboard card; see Current limits.)
- [x] Play Team Rivals matches inside the stock client race view, and show team chat and team elections in the stock client. (Team Rivals Strip room 2, stock roster/VS/race/winner screens; team chat and election commands in the room's stock chat window. A dedicated ballot screen is not possible without changing the client: build 1.0.03 never opens its moderator-election section.)
- [x] Give every simulated racer one activity per cycle (tournament, Rivals lobby or whole-team team race), list only active match racers in the Team Rivals Strip, and let Rivals lobby bots choose style-based friendly or cash heads-up races. (Seeded whole-team pairing per cycle, full stock LRCU roster snapshots in room 2, friendly bot races move SC but no wallets.)
- [ ] Align the Team Status page wording with the 100 SC creation rule (the stock client still prints the old Member, 5,000 SC and 14-day sentence).
- [ ] Remaining town services: garage diagnostics (`getinstalledenginepartbyaccountcar`), Graphics Shop custom vinyl uploads (`buypartugg`), dealership test drives, and the CPC/CPR shop extras beyond wheels and tires.
- [x] Tires & Wheels shop (`getallwheelstires`, brand/model menu, purchases and installs) and License & Registration (plate styles, stock plates, `buyplate`, custom numbers via `buyvanity`, plates drawn on the car).
- [x] Repair Shop (`getrepairparts` / `repairparts`) with saved engine and fluid wear fed from scored tournament rounds and Rivals races.
- [x] Nitrous oxide parts (bottles + gas foggers/nitrous jets), engine XML `q/m/t`, Repair Shop refills and wear, human race use and simulated-player buying/refill/use.
- [x] Simulated-player Rivals Strip bracket dial-in races (Milestone 49): seeded 50/50 heads-up/bracket mix, own-`bt` dial-ins with nitrous breakouts, shared W-L plus a separate bracket streak, staggered race-view traces and the Bracket group on the Top King of the Hill Streaks leaderboard.
- [x] Rivals Strip queue rule (Milestone 49 follow-up): every queued bot holds exactly one booked pending race (never heads-up and bracket at once, never two rows), the racing pair leaves the pending list until it finishes, and queued or racing bots decline human challenges (only idle spectators accept).
- [x] Rivals Strip spectator HUD (Milestone 50): in watched bot races (heads-up and bracket, live or mid-race join) each bot's reaction time appears when its car launches, its ET and trap speed appear when it crosses the line, and the round Cheer/Boo buttons hide on green (the thin Boo/Cheer bar stays).
- [x] Balanced 100-bot roster (Milestone 51): the simulated players were reset to 100 bots (25 of each style) with reaction times, ET offsets and starter cars dealt evenly across styles, ten seeded teams of ten, a 20-bot Rivals Strip lobby cap (five per style when enough qualify, 14 queued and 6 spectators), and savings goals that keep a bot banking for a home or turbo/supercharger kit out of cash Rivals races until it can afford the goal (a boosted kit saver spends freely again).
- [x] Street Credit thresholds (Milestone 52): pink slips and money bets over $999 need 5,000 Street Credit on both sides, human and simulated player alike (replies -18/-20 for pink slips, -22/-24 for bets over $999; exactly $999 stays open), and the SC ladder was corrected so Champion spans 3,000-9,999 (Pro 2,000-2,999, Legend 10,000+).
- [x] Simulated-player membership (Milestone 53): all 100 simulated players are club members by default (`member: true`), so they show as members in Rivals (green room-list names and chat lines, `ms=1`) and pay the member Used Cars rates ($25 listing, 3% sale commission, $50 trade fee); old saves migrate to members and an explicit `member: false` stays an override.
- [x] Used Cars parts transfer and pricing (Milestone 48 follow-up): installed car parts and engine internals travel with a car through sales and trades to the buyer (human or bot), bot asking prices include the parts' trade-in value, and bots will pay up to 75% of model cash plus that parts value.
- [ ] Remaining tuning and wear: race gas and tire-stick consumables, radiator wear, parts fully breaking/blocking races, detune, flywheel and LSD Drivetrain entries, and rim-dependent gear ratios.
- [ ] New-player flow: guided first-join tutorial steps, `earnincentive` rewards, `LRCR2` chat room list and remaining intro/profile dialogs.
- [ ] Human home life: weekly rent collection timer, and a review of placeholder rents and points move-in fees outside Diamond Point.
- [ ] Decide whether Rivals race history, chat backlog and timers should survive a server restart.

### Verify and fill in data

- [ ] Record live-client passes for flows that are still offline-tested only, such as a full five-round championship win, a winning money wager, pink-slip settlement and bracket dial-in races.
- [ ] Replace placeholder values when new sources turn up: stock torque curves for the remaining dealer cars, gear ratios, prices, specs, rents and prize values.
- [ ] Fill known art gaps: a stock 2009 R35 GT-R body, the four missing brand logos and unique wheel art for imported models.
- [ ] Add a CI workflow (GitHub Actions) that runs the asset-free suites on every push.
