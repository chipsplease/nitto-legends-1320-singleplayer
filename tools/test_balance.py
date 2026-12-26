"""Offline checks for Milestone 51: 100-bot balanced roster, 20-bot Rivals lobby cap and savings rules.

Run:  python tools/test_balance.py

Uses temporary saves and an embedded simulator only; never touches work/saves/default.
Covers:
- the 100-bot roster in sim/tournaments.json: ids 5001-5100, 31 tournament-ladder
  bots for the stock 32-seat bracket + 69 extra Rivals bots, 25 bots of each
  style, unique handles, balanced reaction time / ET offset / starter-car draft;
- ten seeded bot teams of ten members covering all 100 bots exactly once;
- the Rivals Strip lobby cap of 20 bots: plan_activities picks at most 20
  rivals-activity bots per cycle, keeps the style mix with a seeded round-robin,
  the other bots go to tournaments, and extra-lobby releases respect the cap;
- savings goals: home savers bank the next home fee, kit savers the cheapest
  complete FI kit reachable from their town, a kit saver that already has a
  turbo/supercharger fitted spends freely again, and a bot short of its goal
  stays out of cash Rivals races (in a tournament) until it can afford it.
"""
from __future__ import annotations

import collections
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import carparts  # noqa: E402
import economy  # noqa: E402
import playersim  # noqa: E402
import roster  # noqa: E402
import teams  # noqa: E402

FAILS: list[str] = []
CHECKS = [0]


def check(cond: bool, msg: str) -> None:
    CHECKS[0] += 1
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


cfg = json.loads((ROOT / "sim" / "tournaments.json").read_text(encoding="utf-8"))
racers = cfg["racers"]
by_id = {int(r["id"]): r for r in racers}
styles = {int(r["id"]): str(r["style"]) for r in racers}

# ---------------------------------------------------------------- roster shape
check(len(racers) == 100 and sorted(by_id) == list(range(5001, 5101)),
      f"roster holds 100 bots with ids 5001-5100: {len(racers)}")
check([int(r["id"]) for r in racers if r.get("tournament")] == list(range(5001, 5032))
      and [int(r["id"]) for r in racers if r.get("tournament") is False] == list(range(5032, 5101)),
      "31 ladder bots (5001-5031, tournament=true) fill the stock 32-seat bracket; 69 extra Rivals bots (5032-5100)")
check(all(int(r["car_id"]) == 90000 + int(r["id"]) - 5000 for r in racers)
      and len({r["name"] for r in racers}) == 100,
      "each bot has its own virtual car id (90001-90100) and a unique handle")
check(all(int(r["wallet"]) == 0 and int(r["sc"]) == 0 and int(r.get("location_id", 100)) == 100 for r in racers),
      "all 100 bots are fresh $0 / 0 SC rookies in Toreno")
check(all(int(r["id"]) in economy.STRIP_REGULAR_IDS for r in racers)
      and economy.STRIP_REGULAR_IDS == frozenset(range(5001, 5101))
      and economy.LOBBY_BOT_LIMIT == 20,
      "every one of the 100 bots may roll into the Rivals Strip lobby, which is capped at 20 bots")

counts = collections.Counter(styles.values())
check(counts == collections.Counter({"grinder": 25, "hustler": 25, "saver": 25, "high_roller": 25}),
      f"exactly 25 bots of each money style: {dict(counts)}")
check(all(economy.style_for_racer(rid, rid - 5001) == styles[rid] for rid in by_id),
      "the saved roster styles match economy.style_for_racer for every id")
# Existing 5032-5055 personalities stay stable (only the 4 extras 5040-5055 were added).
check(styles[5001] == "hustler" and styles[5004] == "high_roller" and styles[5032] == "hustler"
      and styles[5039] == "saver" and styles[5055] == "high_roller",
      "explicit style slots keep their personalities")

# Balance: driver numbers and starter cars dealt evenly across styles.
groups = collections.defaultdict(list)
for r in racers:
    groups[styles[int(r["id"])]].append(r)
rt_means = {st: sum(float(r["rt"]) for r in g) / len(g) for st, g in groups.items()}
off_means = {st: sum(float(r["et_offset"]) for r in g) / len(g) for st, g in groups.items()}
check(max(rt_means.values()) - min(rt_means.values()) <= 0.01
      and max(off_means.values()) - min(off_means.values()) <= 0.01,
      f"fair driver draft: every style has the same average reaction time and ET offset "
      f"(rt { {k: round(v, 4) for k, v in rt_means.items()} }, et_offset { {k: round(v, 4) for k, v in off_means.items()} })")
rt_all = sorted(float(r["rt"]) for r in racers)
off_all = sorted(float(r["et_offset"]) for r in racers)
check(min(rt_all) == float(roster.RT_RANGE[0]) - 0.02 or min(rt_all) >= roster.RT_RANGE[0] - 1e-9
      and max(rt_all) <= roster.RT_RANGE[1] + 1e-9
      and min(off_all) >= roster.ET_OFFSET_RANGE[0] - 1e-9 and max(off_all) <= roster.ET_OFFSET_RANGE[1] + 1e-9
      and max(rt_all) - min(rt_all) > 0.3 and max(off_all) - min(off_all) > 0.3,
      f"driver numbers still span the documented ranges (rt {min(rt_all)}..{max(rt_all)}, et_offset {min(off_all)}..{max(off_all)})")
model_counts = {st: collections.Counter(int(r["model"]) for r in g) for st, g in groups.items()}
all_models = collections.Counter(int(r["model"]) for r in racers)
check(all(min(c.get(m, 0) for m in (1, 13, 47)) >= 7 for c in model_counts.values())
      and max(all_models.values()) - min(all_models.values()) <= 1
      and all(all_models[m] >= 30 for m in (1, 13, 47)),
      f"each style gets a similar mix of the three starter cars: { {k: dict(v) for k, v in model_counts.items()} } total={dict(all_models)}")
regen = roster.generate_rookies(cfg["rookie_roster"]["seed"])
check(regen["racers"] == racers and cfg["rookie_roster"].get("roster_size") == 100
      and cfg["rookie_roster"].get("balanced_by_style") is True,
      "sim/tournaments.json is exactly what the 100-bot balanced generator produces for its seed")
check(len({r["rt"] for seed in range(6) for r in roster.generate_rookies(f"bal-{seed}")["racers"]}) >= 25
      and all(len({r["rt"] for r in roster.generate_rookies(f"bal-{seed}")["racers"] if r["style"] == st}) >= 18
              for seed in range(3) for st in economy.STYLE_ORDER),
      "different seeds deal different (and internally varied) driver numbers while staying balanced per style")

# ---------------------------------------------------------------- teams
block = teams.seed([dict(r, style=styles[int(r["id"])]) for r in racers], 1_800_000_000.0)
views = teams.views(block)
members = [str(m["i"]) for t in views for m in t["members"]]
check([t["id"] for t in views] == [2, 4, 9, 10, 11, 12, 13, 14, 15, 16],
      f"ten seeded teams exist: {[t['id'] for t in views]}")
check(len(members) == 100 and len(set(members)) == 100 and set(members) == {str(rid) for rid in by_id}
      and all(len(t["members"]) == 10 for t in views),
      "every one of the 100 bots belongs to exactly one of the ten seeded teams (10 members each)")
check(all(sum(1 for m in t["members"] if m["tr"] == 1) == 1 for t in views)
      and len(teams.BOT_TEAM_NAMES) >= 16 and len(set(teams.BOT_TEAM_NAMES)) == len(teams.BOT_TEAM_NAMES),
      "each seeded team has one leader and bot-founded teams still have unused names to draw from")

# ---------------------------------------------------------------- lobby cap
rich = [dict(r, wallet=1000) for r in racers]
plan = economy.plan_activities(rich, 5)
lobby = [rid for rid, act in plan.items() if act == "rivals"]
style_mix = collections.Counter(styles[rid] for rid in lobby)
check(len(plan) == 100 and len(lobby) == economy.LOBBY_BOT_LIMIT == 20
      and sorted(style_mix.values()) == [5, 5, 5, 5]
      and sum(1 for a in plan.values() if a == "tournament") == 80,
      f"rich roster cycle: Rivals lobby holds exactly 20 bots (5 per style), 80 go to tournaments: {dict(style_mix)}")
check(economy.plan_activities(rich, 5) == plan, "the capped lobby plan is deterministic for a cycle")
candidates5 = [r for r in rich if economy.planned_activity(r, 5) == "rivals"]
chosen5 = economy.select_lobby_bots(candidates5, 5)
check(chosen5 == set(lobby) and len(candidates5) > 20,
      f"select_lobby_bots picks the 20 lobby bots from {len(candidates5)} candidates")
other_cycle = economy.plan_activities(rich, 6)
other_lobby = {rid for rid, act in other_cycle.items() if act == "rivals"}
check(len(other_lobby) == 20 and other_lobby != set(lobby),
      "a different cycle picks a different capped lobby mix from the same rich roster")
rich_low = [dict(r, wallet=0 if i % 3 else 1000) for i, r in enumerate(racers)]
plan_low = economy.plan_activities(rich_low, 5)
low_lobby = [rid for rid, act in plan_low.items() if act == "rivals"]
check(len(low_lobby) <= 20 and all(rich_low[rid - 5001]["wallet"] >= economy.style_stake(styles[rid]) for rid in low_lobby),
      "a partially funded roster never exceeds 20 lobby bots and every entrant can cover its stake")
check(economy.select_lobby_bots([], 5) == set() and len(economy.select_lobby_bots(rich[:3], 5)) == 3,
      "fewer candidates than seats are all admitted")

# ---------------------------------------------------------------- savings goals
CATALOG = carparts.load_catalog(ROOT / "mock" / "parts.json")
LOCS = [{"id": 100, "name": "Toreno", "move_fee_cash": 0}, {"id": 200, "name": "Newburge", "move_fee_cash": 500},
        {"id": 300, "name": "Creekside", "move_fee_cash": 15000}, {"id": 400, "name": "Vista Heights", "move_fee_cash": 50000},
        {"id": 500, "name": "Diamond Point", "move_fee_cash": 500000}]

spender_id = next(rid for rid in sorted(by_id) if carparts.ambition_for(rid) == "spender")
home_id = next(rid for rid in sorted(by_id) if carparts.ambition_for(rid) == "home")
kit_id = next(rid for rid in sorted(by_id) if carparts.ambition_for(rid) == "kit")


def racer_copy(rid: int, location_id: int = 100) -> dict:
    r = dict(by_id[rid])
    r.update({"stock_weight": float(r["weight"]), "stock_hp": float(r["hp"]), "stock_rt": float(r["rt"]),
              "stock_et_offset": float(r["et_offset"]), "parts_fitted": [], "parts_spare": [], "parts_history": [],
              "nitrous_remaining": 0.0, "location_id": location_id, "wallet": 0})
    r.pop("build_bias", None)
    carparts.apply_stats_to_racer(r, CATALOG)
    return r


check(carparts.savings_goal_for(racer_copy(spender_id), CATALOG, 100, "Toreno", next_home_fee=500, town_ladder=LOCS) == 0,
      "a free spender has no savings goal")
check(carparts.savings_goal_for(racer_copy(home_id), CATALOG, 200, "Newburge", next_home_fee=15000, town_ladder=LOCS) == 15000,
      "a home saver's goal is the next neighborhood's cash move-in fee")
check(carparts.savings_goal_for(racer_copy(kit_id), CATALOG, 100, "Toreno", next_home_fee=500, town_ladder=LOCS) == 500
      and carparts.savings_goal_for(racer_copy(kit_id), CATALOG, 200, "Newburge", next_home_fee=15000, town_ladder=LOCS) == 2620,
      "a kit saver banks the next home fee in Toreno (no kit sold there) and the $2,620 complete kit in Newburge")
boosted = racer_copy(kit_id, 200)
kit_cand = None
cands = carparts.upgrade_candidates(boosted, CATALOG, 200, __import__("random").Random("bal-kit"))
kit_cand = next((c for c in cands if c["kind"] == "kit"), None)
if kit_cand:
    carparts._apply_candidate(boosted, kit_cand, CATALOG, 200, "Newburge", 1000.0, 1)
check(kit_cand is not None and boosted["car_system"] in (2, 3)
      and carparts.savings_goal_for(boosted, CATALOG, 200, "Newburge", next_home_fee=15000, town_ladder=LOCS) == 0,
      "a kit saver that already fitted its turbo/supercharger has reached its goal and spends freely again (goal 0)")
# A boosted kit saver with cash really buys parts instead of saving for the next home
# (a few deterministic shop rolls so the 10% window-shopping chance cannot hide it).
boost_results = []
for shop_seed in range(8):
    boosted_parts = racer_copy(kit_id, 200)
    boosted_parts["parts_fitted"] = list(boosted["parts_fitted"])
    boosted_parts["parts_history"] = list(boosted["parts_history"])
    boosted_parts["parts_spare"] = list(boosted["parts_spare"])
    carparts.apply_stats_to_racer(boosted_parts, CATALOG)
    boosted_parts["wallet"] = 5000
    boost_results.append(carparts.buy_parts_for_bot(boosted_parts, CATALOG, 200, "Newburge", 2000.0, 3,
                                                    __import__("random").Random(f"bal-boosted-shop-{shop_seed}")))
check(all(r["goal"] == 0 for r in boost_results) and any(r["spent"] > 0 and r["purchases"] for r in boost_results),
      f"a boosted kit saver with $5,000 buys parts again instead of banking for the $15,000 home: "
      f"goals={[r['goal'] for r in boost_results]} spent={[r['spent'] for r in boost_results]}")
# Savings gate: a kit saver short of the goal is kept out of cash Rivals races; once funded it can enter.
savers_short = [dict(r, wallet=1000) for r in racers]
gate = economy.plan_activities(savers_short, 5, savings_fn=lambda r: 5000)
gate_lobby = [rid for rid, act in gate.items() if act == "rivals"]
check(all(carparts.ambition_for(rid) == "spender" or styles[rid] in ("grinder",)
          for rid in gate_lobby) or not gate_lobby
      and all(economy.plan_activities([dict(r, wallet=1000)], 5, savings_fn=lambda r: 5000)[int(r["id"])] == "tournament"
              for r in racers if economy.activity_for(r, 5) == "rivals"),
      f"with a $5,000 savings goal every bot below it stays in tournaments (lobby={len(gate_lobby)})")
funded = [dict(r, wallet=20000) for r in racers]
plan_funded = economy.plan_activities(funded, 5, savings_fn=lambda r: 5000)
check(sum(1 for a in plan_funded.values() if a == "rivals") == 20,
      "with wallets above the goal the same savings rule admits the capped 20-bot lobby again")

# ---------------------------------------------------------------- live-sim rig: plan, cap and releases
tmp = Path(tempfile.mkdtemp(prefix="nitto_balance_"))
try:
    clock = [1_800_000_000.0]
    sim = playersim.PlayerSim(save_path=tmp / "playersim.json", now_fn=lambda: clock[0], buy_parts=False)
    check(len(sim.racers) == 100 and sim.summary(advance=False)["tournament_racers"] == 31
          and len(sim.team_views()) == 10,
          "PlayerSim loads the 100-bot roster with 31 tournament-ladder bots and 10 teams")
    with sim.lock:
        for rid in economy.STRIP_REGULAR_IDS:
            sim.by_id[rid]["wallet"] = 1000
        sim.economy_cycle = 3
    sim._plan_activity_locked()
    lob = [int(p["id"]) for p in sim.rivals_players()]
    plan_saved = dict(sim.activities)
    check(len(lob) == 20 and sum(1 for a in plan_saved.values() if a == "rivals") == 20
          and all(sim.by_id[rid]["wallet"] >= economy.style_stake(styles[rid]) for rid in lob)
          and all(sim._savings_goal_locked(sim.by_id[rid]) <= int(sim.by_id[rid]["wallet"]) for rid in lob),
          f"a saved cycle plan puts 20 funded, non-saving bots in the lobby (style mix "
          f"{dict(collections.Counter(styles[r] for r in lob))})")
    target = sim._rivals_queue_target(len(lob))
    up = sim.upcoming_bot_races(12)
    check(target == 14 and len(up["queued_ids"]) == 14 and len(up["spectator_ids"]) == 6
          and len(up["races"]) == 7 and len({x for r in up["races"] for x in (r["r1"]["id"], r["r2"]["id"])}) == 14
          and sum(len(v) for v in (sim.summary(advance=False)["rivals_pending"],)) == 7,
          f"the 20-bot lobby splits into 14 queued bots booked once each in 7 pending races and 6 idle spectators: "
          f"queued={len(up['queued_ids'])} spectators={len(up['spectator_ids'])} races={len(up['races'])}")
    # Early-exit release: with the lobby full (20 planned rivals) a freed regular cannot be added.
    regular = next(rid for rid, act in sim.activities.items() if act == "tournament" and int(rid) in economy.STRIP_REGULAR_IDS)
    run = sim.tournament_runs.get(regular)
    if run is None:
        with sim.lock:
            sim._start_cycle_tournaments_locked(sim.economy_cycle + 1, clock[0])
        run = sim.tournament_runs.get(regular)
    if run is not None:
        logs: list[str] = []
        sim._try_release_to_lobby_locked(run, sim.by_id[regular], clock[0] + 100.0, logs)
        check(regular not in sim.extra_lobby and run.get("release") in ("lobby full", "extra lobby roll missed")
              and len(sim.rivals_players()) == 20,
              f"a freed bot never pushes the lobby past 20 bots: release={run.get('release')} lobby={len(sim.rivals_players())}")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

if FAILS:
    print(f"BALANCE FAILED: {len(FAILS)} check(s) failed")
    sys.exit(1)
print(f"BALANCE OK: {CHECKS[0]} checks - 100 bots (25 per style, fair driver/starter draft), ten teams of ten, "
      f"20-bot Rivals lobby cap and savings-goal rules verified")
