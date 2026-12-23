# Simulated players: what they can and cannot do

The 39 simulated players ("bots") are a local mock community owned by the player simulator in `sim/`. They live in `work/saves/default/playersim.json`, and the mock game server turns their state into the XML and socket replies the stock Nitto 1320 Legends client expects.

They are not real people, they do not run the game client, and their names, stats, wallets, race times, homes, styles, teams and plates are placeholder data made for this singleplayer revival, not recovered original server records. For the protocol details behind these behaviours see [PROTOCOL.md](PROTOCOL.md); for the project overview and remaining work see [README.md](README.md).

## Quick reference

| Area | They can | They cannot |
|---|---|---|
| Cycle rhythm | Do exactly one activity per 6-minute cycle: tournament, Rivals Strip lobby, or the cycle's automatic Team Rivals match. | Do two activities at once, change activity mid-cycle, or act while the simulator is stopped. |
| Tournaments | Enter the highest enabled tier they can realistically win, play a seeded five-round bracket, earn per-round prizes plus a stacked first-place purse, and log a mock time slip and permanent stats. | Pay an entry fee, choose a lower tier, race the human in real time, or earn Street Credit. |
| Rivals Strip | Wait in the lobby, queue or spectate, race other bots every 30-60 s (friendly or for cash), gain or lose Street Credit, build W-L records, and accept a human challenge in fun, cash, bracket or pink-slip mode. | Race each other for pink slips or use bracket dial-ins against each other, or challenge a human first. |
| Cars | Buy at most one cash-priced dealer car per cycle if it is quicker and they keep a racing reserve; repaint from the model's swatches; keep the old car in their garage as a spare and carry parts over. Their profile Garage shows the current car and every spare they own (newest spare first); pink-slip wins add the human's car as a spare. | Spend points, take a loan, buy points-only or prize cars, sell or trade in a car, run more than one active model/build at a time, or give spares their own engines, parts or sale value. |
| Parts | Buy up to two non-stock parts or fluids per cycle from reachable town parts shops, follow a build preference, save for a home or turbo kit, and keep fitted, spare and history records. | Buy crate engines, stock internals, race gas or tire-stick consumables, repair work or plates; set custom gears; use a dyno; or accumulate wear. |
| Homes and money | Move up one neighborhood step per cycle when cash covers the move-in fee, pay rent every 7 real days, and keep a wallet that never goes below $0. | Earn passive location income, pay fees with points, go into debt, have parking limits enforced, or borrow money. |
| Street Credit | Gain and lose SC in Rivals bot races and human challenges, and move up and down the six-level ladder. | Change SC in tournaments, go below 0 SC, or win SC against a non-Rivals opponent. |
| Teams and Team play | Chat in team rooms, vote in leadership elections, hold badges and trophies, race in friendly 2-to-4 match Team Rivals, auto-accept the player into bot-led teams, apply to a player's new team, and found new bot teams over time. | Deposit into or withdraw from a team treasury, wager or move cash or SC in Team Rivals, or upload a custom team crest by themselves. |
| Number plates | Carry one fixed plate built from their home town's plate style and a stable mock number, shown on race cards, race and spectator cars and in other players' garage views. | Buy plate styles or custom numbers, spend money on plates, or change their plate when they move home. |
| Nitrous | Once they live in Creekside or above, buy a complete nitrous kit (one bottle + one jets/fogger unit), spray it in heads-up Rivals races (bot-vs-bot and against the human), burn fuel and pay the Repair Shop to refill at a cycle boundary. | Buy nitrous in Toreno or Newburge, spray it in bracket tournaments or Team Rivals, spray without both a bottle and a jets/fogger unit, or refill without enough cash. |
| Client and physics | Appear in Rivals Strip rooms, tournament lists, team screens, garages, leaderboards, challenge and race cards, and the two-car race and spectator views. | Log in, drive with the stock RaceEngine physics, send mail, or be controlled by a human. |

## Who the 39 simulated players are

- **Roster:** 31 tournament-ladder racers (IDs 5001-5031, `tournament: true`) fill the other seats of the client's 32-seat tournament bracket, plus 8 extra Rivals Strip regulars (IDs 5032-5039, `tournament: false`).
- **Rivals Strip regulars:** IDs 5001-5008 and 5032-5039 are the 16 bots that can be rolled into the Rivals Strip lobby. The other 23 appear only in tournament brackets or a Team Rivals match.
- **Virtual cars:** each racer has one main virtual car ID, 90001 for racer 5001 through 90039 for racer 5039 (`90000 + id - 5000`), used by the client's car lookup and race calls. Spare garage cars get their own view-only IDs `90000 + id + 1000 * slot` (for example FlyinFaye 5023: main `90023`, spare slots `96023` and `97023`) so the stock profile Garage car picker can show each one. All cars of a bot share its one fixed mock plate.
- **Rookie defaults:** every bot starts like a fresh account: $0 wallet, 0 Street Credit, home in Toreno (100), one car, and one of the three starter models picked at random from the new-account showroom (Scion tC, Acura Integra GSR or Nissan Sentra SE-R) with one of its stock paint swatches. Reaction time and ET placeholders give each bot its own driver profile; reaction time never drops below 0.500 s.
- **Money style:** each bot has one of four placeholder styles (see the table below) that guides Rivals interest, race stakes, how friendly it is and which cars and parts it prefers.
- **Plate:** each bot has one fixed mock number plate, described under [Number plates](#number-plates).

| Style | Label | Chance to enter the Rivals lobby each cycle | Own race stake | Friendly-race preference |
|---|---|---|---|---|
| `grinder` | Tournament grinder | 25% | $25 | 50% |
| `hustler` | Rivals hustler | 75% | $50 | 10% |
| `saver` | Cautious saver | 25% | $15 | 50% |
| `high_roller` | High roller | 75% | $100 | 10% |

A Strip regular that rolls "Rivals" still goes to a tournament when its wallet cannot cover its own stake. Everyone else always does a tournament. That is why cycle 1, when every rookie has $0, is all tournaments with an empty lobby.

## The 6-minute cycle

One economy cycle lasts 360 seconds (6 minutes). When a cycle starts, the simulator fixes and saves every bot's single activity for that cycle, so a race result in the middle of a cycle cannot change what that bot is doing until the next boundary.

1. **Team Rivals pairing first:** two eligible all-bot teams are drawn for the cycle's automatic Team Rivals match. Every bot on both rosters gets `team_race` for the cycle.
2. **Individual roll for everyone else:** each remaining Strip regular rolls for `rivals` or `tournament` using the style chances above, with the wallet gate. All other racers get `tournament`.
3. **At the next boundary:** tournament brackets are played and paid, then (in order) bots may buy a car, move one home up the ladder, and buy parts. The next cycle's plan is then drawn from the updated wallets.
4. **Separately from cycles:** Rivals Strip bot races are scheduled every 30-60 seconds of live time. Rent is charged once every 7 real days.
5. **Offline time does not accrue:** stopping the simulator pauses cycles and bot races; when it starts again, time resumes from that moment.

## Tournaments

- **Events:** the three stock events are enabled: Amateur Challenge (difficulty 900), Sport Challenge (400) and Pro Challenge (100). Amateur pays $100 per round win (5 wins = $500). Sport pays $80 per win plus $800 for the winning final ($1,200 total). Pro pays $150 per win plus $2,000 for the winning final ($2,750 total). All are mock placeholder values from `sim/tournaments.json`.
- **Tier choice:** a tournament bot estimates whether it can realistically win each enabled tier with its current car build (mock trial threshold: about a 20% title rate) and enters the highest tier that passes. It never picks an easier tier just to farm rounds.
- **Bracket play:** each entry is a seeded five-round simulated bracket against the 31-racer roster at that event's difficulty. Early losses pay nothing; losing after some wins keeps the per-round prizes already won. Winning the fifth round adds the event's first-place purse when the event stacks it.
- **Records:** every tournament run writes a permanent per-event counter entry (brackets, titles, round wins and losses, payouts), and each tournament-activity bot gets one simulated time slip for that cycle (RT, ET, trap speed and total, with small seeded race-day variation). Best times are kept forever; the live feed keeps the latest 400.
- **What they cannot do:** pay an entry fee, use real RaceEngine physics, earn Street Credit (the game guide says tournaments report no SC), or drive in real time. A human's tournament run is scored by the simulator against difficulty-scaled copies of the bot stats.

## Rivals Strip

### Lobby, queue and spectator seats

- Only Strip regulars whose fixed activity for the current cycle is `rivals` appear in the Rivals Strip room. Everyone else is absent for that cycle.
- The lobby bots are split into an even-sized **Next Match race queue** and the rest stay in the room as **idle spectators**. The race director broadcasts a bot race in room 1 with the stock race-announce card, spectator race view, finish overlay and result, and spectators can watch the two cars with their plates.
- A human can challenge either a queued bot or an idle spectator. Doing so interrupts any bot-race display, the race runs in the client's normal two-car race flow, and a spectating bot joins the race queue after racing the human.
- A watching client places a short hold on settling new bot races while the display is on screen, so a new race cannot replace the one being watched. Holds expire on their own.

### Bot-vs-bot races

- **Pairing and timing:** every 30-60 seconds of live time, two random bots from the race queue are drawn. If fewer than two queued bots exist, the slot is skipped. The pairing, race-day reaction and ET variation and traces are deterministic for the saved race sequence number.
- **Friendly or cash:** friendliness is rolled from the friendlier of the two styles' rates (grinder/saver 50% friendly, hustler/high roller 10%, so a pairing uses the higher rate). A friendly race needs no wallet balance and moves no cash. A cash race uses the higher of the two styles' stakes ($15 to $100); if either wallet cannot cover it, the slot is skipped and nothing changes.
- **Street Credit and records:** every bot race moves both bots' SC using the Elo-style rule; friendly races still move SC. Bot-vs-bot races are the only ones that update a bot's wins, losses, streaks and recent race feed. The other lobby bots count as the mock crowd for SC scaling.
- **Race times:** each bot runs on its active car build (stock weight, power, launch grip plus fitted parts) with seeded variation: reaction up to 0.10 s either side of roster RT (never below 0.500 s) and ET up to 0.30 s either side. Both cars get a time slip. The spectator trace is a synthetic 200 ms distance stream; it is mock pacing, not recorded telemetry.
- **Chat:** the Rivals Strip room uses preset bot lines (lobby talk, challenge taunts, race reactions). It is not open-ended conversation.

### Races against a human

- Any lobby bot accepts a human challenge if the challenge passes the stock checks: the human owns the chosen car, the opponent car ID matches the bot's virtual car, cash bets are covered by both the human's money and the bot's wallet, pink slips require both sides to own at least two cars, and a bracket dial-in is between 0 and 60 seconds.
- Modes are heads-up fun (bet 0), cash wager, bracket with dial-in, and pink slips (bet -1). The bot's dial-in is its own `bt`.
- On settlement: the bot's SC changes, its wallet moves on a cash wager (loser pays the stake, never below $0), and its garage changes on pink slips. A human pink-slip win puts a stock copy of the bot's main car into the human garage and trims a spare from the bot's garage list (the bot keeps its main identity car and never drops below one car). A human loss removes the raced human car from the human garage and adds that human car's actual model, name and colour as a spare in the bot's garage (plus a deterministic mock spare if the count needs more).
- Races against a human are booked in the ledger but never change the bot's wins, losses or streaks.
- Bots do not initiate challenges against the human; the human starts the challenge from the Rivals Strip room.
- Bot-vs-bot races never use pink slips or bracket dial-ins; those exist for bot-vs-human races only.

## Cars, parts, homes and money

### Cars (`sim/carshop.py`)

- At each cycle boundary, a bot may buy **at most one** dealer car it likes. Only cash-priced models are eligible.
- It must keep a racing reserve after the purchase: `max($200, 2 x its style stake)`.
- The new car must be quicker than the bot's current build by at least 0.05 seconds of mock ET, even after carrying the bot's fitted parts across.
- It pays the dealer's full cash price. The old car is archived in the bot's **garage** list as a spare record with its old model, model name and paint colour (and next spare slot/id); `cars_owned` goes up by one, the active race car becomes the new model, and the bot is repainted from the new model's stock swatches (avoiding the old colour).
- Fitted parts and spare parts move with the owner to the new car. Stock horsepower for dealer models is a placeholder estimate from mock weight and 0-60 time.
- Bots have deterministic personal taste in makes, body styles and drivetrains plus style preferences, so they choose different models instead of all buying the same one.
- **Profile Garage:** Viewer -> Racers -> select the bot -> Garage reads `getallotherusercars` and lists every owned car, current main car first and then spares newest first. Current and spare nodes each have a unique virtual car id, their own model, name and colour, and the bot's fixed mock plate. Older saves without garage records rebuild known old cars from `car_purchase` ledger notes and fill unknown older gaps with deterministic starter-car placeholders (labelled mock data).
- **Spares are view-only records:** they carry model, name, colour, spare id and shared plate, not separate engines, fitted parts, tune, wear or sale value. The active build and all race statistics always belong to the main current car. The client game's garage capacity is not enforced for bots.
- **They cannot:** pay with points, borrow, buy points-only or prize cars, sell or trade in cars, or run more than one active model/build at a time.

### Parts (`sim/carparts.py`, `mock/parts.json`)

- After payouts, car buying and moving home at a cycle boundary, each bot may buy **up to two** upgrades.
- Reachable shops are the parts shop in the bot's current town plus every shop in a town lower on the ladder (Toreno, Newburge, Creekside, Vista Heights, Diamond Point). The stock shelf rule applies: a part is sold where its shop tier equals the town tier, or for Nitto-brand parts at or below the town tier. Each purchase is booked at the shop it came from.
- Only non-stock parts and fluids with type `c` or `e` are considered. Crate engines and stock internals are excluded. That includes tires, wheels and engine internals when their mock profile shows an improvement.
- Every bot has a build preference: **Power** (torque and boost), **Launch** (tires, wheels, suspension, grip), **Lightweight** (batteries, seats, hoods, light drivetrain) or **Balanced** (best all-round gain per dollar). It also has a savings ambition: home saver, turbo/supercharger kit saver, or free spender. Bots sometimes window-shop (10%), keep back their Rivals stake (70% when in the lobby cycle) or add a small thrift reserve (15%).
- Fitting a part replaces the old part in that category or a conflicting one; the replaced part moves to spare parts. Each bot keeps fitted, spare and full history records and the ledger records its part spending.
- Fitted parts change the mock weight, power, launch grip, boost and air/fuel limits used for its race times. Nitrous bottles and jets/foggers are also parts in this catalog and are handled by the nitrous rules below. Race gas, tire-stick compound, repairs, dyno tuning, custom gear ratios and engine wear are not simulated for bots.

### Homes, rent and the ledger (`sim/economy.py`, `sim/ledger.py`)

- No neighborhood pays income. A bot may move **up one step** on the ladder (Toreno -> Newburge -> Creekside -> Vista Heights -> Diamond Point) at a cycle boundary when its wallet covers the next town's cash move-in fee. It pays in cash and may leave $0. Parking spaces are displayed but not enforced for bots.
- Rent is charged once every 7 real days to bots whose town charges it (Toreno is free; the other town rents are placeholder values, including Diamond Point's $10,000 weekly rent from the original announcement). A wallet never goes below $0 and unpaid rent is not carried as debt.
- Every wallet movement is booked in the ledger under a kind: tournament payout, Rivals race win or loss, human race, car purchase, home move, part purchase, rent, team disbursement or an admin grant. Opening balances are snapshotted when the ledger starts, so profit equals current wallet minus opening balance and equals income minus spending.
- Bots cannot pay fees with points, borrow, receive passive income or sell assets.

## Street Credit (`sim/streetcred.py`)

- Every bot starts at 0 SC. Bots gain or lose SC in Rivals Strip bot races (even friendly ones) and in races against the human. Tournaments do not change SC.
- The transfer uses a symmetric, Elo-style rule shared with the human account, scaled by the wager, crowd size and level ladder (Noob, Novice, Rookie, Pro, Champion, Legend). SC never goes below 0.
- The level names, bounds and sourced facts are documented at the top of `sim/streetcred.py`; the Elo divisor, K values and multipliers are a derived mock implementation, not recovered server constants.
- A bot's W-L records count bot-vs-bot Rivals Strip races only. Human races move SC and money but never W-L.

## Teams and Team play (`sim/teams.py`)

### Teams, roles and the treasury

- Six all-bot mock teams are seeded (for example Pure Insanity, Bloody Duckies, Neon Ronin, Redline Dreams, Midnight Motors and Golden Hour) with bot leaders, co-leaders, dealers and regular members. These histories are mock placeholders.
- Bots are assigned leader, co-leader, dealer or member roles. Creating a team costs 100 Street Credit for the local account (100 SC); seeded bot founders are exempt.
- Bots never deposit into a team treasury, never withdraw and never disburse. A team's funds only move when the local player deposits, withdraws or disburses through the client. Disbursing to a bot credits that bot's wallet and is booked as `team_disburse` income in its ledger.
- Bot leaders automatically accept a local player's application to a bot-led team. When the local player creates a team, three simulated regulars apply to join and the local leader can accept or decline them.
- Custom team crests are uploaded by the local player (client or team action API), not generated by bots; uploaded JPGs are limited to 1 MB and stored next to the save.

### Team chat, elections, badges and Team Rivals

- **Team chat:** each bot team has a chat room with preset bot chatter and scheduled replies. The local player can post from Team HQ or the Team Rivals Strip room when a member, and bot members reply. Messages are capped at 120 per room and 240 characters per line.
- **Leadership elections:** any team member can call a 4-minute election. All members are candidates; bots vote automatically, a human member votes once, and the highest vote count wins with ties broken by Street Credit, team ownership and earlier join date.
- **Badges and trophies:** winning teams and racers can hold mock badges and trophies (IDs 21-29 are placeholders built for this sandbox). They show in Team HQ, team leaderboards and team XML.
- **Team Rivals:** one automatic match runs per cycle between a seeded pair of eligible all-bot teams (2 to 4 head-to-head or bracket matches; most match wins takes the race, ties broken by combined time). All racers on both teams spend that cycle on `team_race`. Team Rivals is **friendly only**: no wallets, Street Credit, wagers or pink slips move. The local player watches the stock roster card, VS card, two-car race view and WINNING TEAM screen from Team Rivals Strip room 2 (the client cannot drive a human team race). Manual exhibition races and direct controls live on the dashboard's Team play card.
- **New bot-founded teams:** from cycle 2, at most one new bot-founded team appears every 3 cycles, up to 6 in total. A bot founder recruits 3-4 bots from existing bot teams, and the new team gets a name, colours, motto, roles, news entry and badges.
- **What they cannot do:** make cash or SC wagers in Team Rivals, start a human-driven team race, create unlimited teams, or manage a team treasury without the local player.

## Number plates

Simulated players now carry a number plate just like the local player's cars do (added after the first town-shops pass).

- **Style:** the stock plate style of the bot's home town, using the same mock map as new cars: Toreno (100) -> style 1, Newburge (200) -> style 2, Creekside (300) -> style 3, Vista Heights (400) -> style 4, Diamond Point (500) -> style 11. The style names, artwork and layouts come from the client's `plates.swf`; the town assignment is a mock rule.
- **Number:** a stable mock number derived from the racer ID (`nitto-racer-<id>` hashed with SHA-256 and formatted in that style's stock layout, for example `79NZX02` for a USA style or `20_DW_97` for a Japanese style).
- **Saved:** `plate_id` and `plate_num` are stored on each racer record in `playersim.json`. Older saves without them are backfilled deterministically on load and rewritten. A bot keeps its plate if it later moves to another neighborhood.
- **Shown in the stock client:** `gettworacerscars`, `getracerscars` and `getallotherusercars` include `pi` and `pn` on the bot's `<car>` node, so the challenge/announce cards, the in-race and spectator rear bumper views, the finish/winner screen and the Viewer garage screen draw the plate. Verified live with TurboTrent and PitLanePia in the Rivals Strip room and race view.
- **What they cannot do:** bots do not buy plate styles or custom numbers, do not spend money or points at License & Registration, and do not reuse another racer's issued number. Their plates are a fixed identity label, not an economy purchase.

## Nitrous oxide (`sim/nitrous.py`)

- **Catalog:** 13 parts in two Forced Induction categories: 8 bottles (category 112, the client's real nitrous bottle and gauge icon) and 5 gas foggers/nitrous jets (category 103, an unused real client icon slot). Creekside stocks the entry kit (Formuline carbon bottles, Gasman 150 Shot Fogger, Formuline 150 Shot Nitrous Jets), Vista Heights the bigger Gasman aluminum bottles and 200 shot units, and Diamond Point the members-only Gasman 250 Shot Fogger. Only the 10lb bottle's $315 price and the 250 Shot Fogger's $967 members-only price are sourced from an archived original build list; all other prices are mock placeholders.
- **Buying:** bots only see nitrous upgrades once they live in Creekside or above, because their shop reach is their own town plus lower-ranked towns. `sim/carparts.py` scores a complete bottle + jets/fogger pair as a **Nitrous kit** candidate worth a large ET/HP gain; a bottle or jets/fogger alone is inert and is not bought. A kit counts as one shopping choice, like a forced-induction kit, and its two parts fit into the bot's two normal part categories. Price is paid from the wallet in the normal town-shop loop and logged as a `part_purchase`.
- **Installed state:** the racer record carries `nitrous_shot` (hp), `nitrous_tank` (lb) and `nitrous_remaining` (lb); these plus fitted parts are saved in `playersim.json`. A newly bought or different bottle arrives full; reinstalling the same bottle from spare parts keeps the fuel left.
- **Rivals use:** in heads-up races (every bot-vs-bot Rivals race and a human `match` in heads-up mode), a bot with fuel sprays the whole pass: `sim/economy.py` blends in `min(1, remaining / use)` of a 0.6 x shot hp average gain, improving ET and trap speed, and burns `min(remaining, 0.006 x shot x ET)` lb. A partly filled bottle gives proportionately less gain; an empty bottle gives none. The fuel used is deducted after the race and appears on the race event (`nitrous_used` / `nitrous_left`) and in time slips. In a race against a human, the result also carries the bot's adjusted ET/TS for the finish overlay and the inventory change is saved.
- **No spray in brackets or Team Rivals:** bracket tournaments are scored on dial-in totals where extra power does not change the simulated outcome, and Team Rivals races are friendly exhibitions, so bots keep their fuel for heads-up Rivals races.
- **Refilling:** at each 6-minute cycle boundary, after payouts, car buying and home moves and before parts shopping, a bot with a nitrous kit tops the bottle up if its wallet covers the mock refill price ($4 per missing lb, rounded up in cash, booked as `part_purchase` with a "Refilled nitrous at the Repair Shop" note). If it cannot afford the full refill it stays empty until a later boundary. Bots do not use points for refills and do not get the original game's 2008 member discount.
- **What they cannot do:** buy nitrous in Toreno or Newburge, buy a working kit without both categories, spray in bracket tournaments or Team Rivals, bypass the cycle-boundary refill, or get nitrous's human-side wear top-ups (bots have no wear model). Original part names/locations and the two captured prices are from the NittoLegends news archive and 1320legends.weebly.com; all bot-facing nitrous formulas are mock placeholders.

## What is deliberately not simulated

These gaps are on purpose for now, so nobody mistakes them for working features:

- **No client or real physics for bots.** All race times, traces, tournament brackets and team match results come from placeholder formulas in `sim/economy.py`, `sim/tournamentsim.py` and `sim/teams.py`. They never load or drive the stock client.
- **No engine wear or repairs.** Wear is tracked only for the local player's cars. Simulated players do not accumulate damage or broken parts; their only Repair Shop visit is the automatic cycle-boundary nitrous refill.
- **No License & Registration shopping, Graphics Shop uploads, dealership test drives or classifieds.** Bots do not use those town services.
- **No race gas, tire-stick compound, radiator wear, detune, flywheel, limited-slip, rim-dependent gear ratios or custom gear ratios for bots.** Nitrous is modeled (see above); other parts and effects in `mock/parts.json` that pass the mock build model change bot performance. Launch control is only a dormant client hook, not an original feature.
- **No human-style pink slips or bracket dial-ins between bots.** Those are bot-vs-human options only.
- **No mail, private messages, real player-to-player trading or account signups.** Bots only talk in preset Rivals Strip lines and team chat replies.
- **No economy cheating protections.** Everything is a local sandbox with no authentication or anti-cheat. Never treat simulated players' wallets or races as real multiplayer data.
- **No persistence of everything.** Racer records, wallets, plates, ledger, teams and saved activity plans live in `playersim.json`. The Rivals race history and Rivals Strip chat backlog are kept in memory by the game server and reset when it restarts.

## Where to look and how to control it

| What | Where |
|---|---|
| Simulator code | `sim/playersim.py` (roster, cycles, Rivals races, API), `sim/economy.py` (styles, payouts, homes), `sim/tournamentsim.py` (brackets), `sim/carshop.py` (car buying), `sim/carparts.py` (parts and builds), `sim/ledger.py` (bookkeeping), `sim/streetcred.py` (Street Credit), `sim/teams.py` (teams and Team play), `sim/plates.py` (plate rules), `sim/nitrous.py` (nitrous rules), `sim/garage.py` (spare-car garage records, backfill and profile view), `sim/roster.py` (fresh rookie roster), `sim/dashboard.py` and `sim/dashboard.html` (web dashboard). |
| Save slot | `work/saves/default/playersim.json` (auto-loaded on start, auto-saved after changes, corrupt file moved aside as `.corrupt`). |
| Simulator HTTP API | `http://127.0.0.1:8766`: `GET /health`, `/players`, `/players/<id>`, `/players?car_id=<virtual car id>`, `/rivals/players`, `/rivals/bot-race?after=<seq>`, `/rivals/upcoming`, `/tournaments`, `/dashboard`, `/teams`, `/teams/<id>`; `POST /match`, `/reload`, `/rivals/hold`, `/players/grant`, `/teams/action`. |
| Dashboard | `http://127.0.0.1:8770/`: live ledger, wallets, homes, cars, tournament breakdown, time slips, Teams in game and the Team play card (manual Team Rivals races, chat, elections, votes). Shows a saved offline snapshot when the simulator is stopped. |
| Client integration | `mock/server.py` and `mock/rivals.py` translate simulator records into login/garage/leaderboard/team XML and socket messages; `mock/server.py` also uses `sim/plates.py` for bot car plates, `sim/nitrous.py` for nitrous parts, engine XML, refills and wear, and `sim/garage.py` to return every owned car for a simulated racer's profile Garage. |
| Tests | `tools/test_playersim.py`, `tools/test_persistence.py`, `tools/test_rivals.py`, `tools/test_rivals_spectators.py`, `tools/test_bot_races.py`, `tools/test_teams.py`, `tools/test_team_play.py`, `tools/test_shops.py` and the rest of the 26 offline suites. |

Nothing in this document requires the stock client to be running. To see the bots in game, start the stack with `python tools/devrun.py start`; the Rivals Strip room and Team Rivals Strip room are under Race Track and Spectator Arena in the client.
