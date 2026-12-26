"""Offline checks for Milestone 23: wiped rookie bots, $0 start, random starter cars and tournaments first.

Run:  python nitto1320/tools/test_rookies.py

Uses a temporary save and a fake clock only; never touches work/saves/default.
Covers the rookie roster generator and sim/tournaments.json, the wallet-gated
activity rule (broke Strip regulars stay in tournaments, opening lobby is empty),
the fixed per-cycle activity plan (mid-cycle losses/restarts do not flip it),
the first 6-minute boundary from $0 and the live dashboard snapshot.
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


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


OLD_NAMES = {
    "RedlineRick", "BoostedBrenda", "TorqueTom", "PistonPete", "NitroNina", "DriftDan", "ClutchKay",
    "BurnoutBob", "ShiftShow", "RevKingRio", "GearheadGus", "TachoTara", "DragDevon", "StripeSam",
    "LaunchLena", "WheelieWes", "TreadTina", "SmokyJoe", "SleeperSue", "HemiHank", "CoupeCarla",
    "RatchetRay", "OctaneOtis", "FlyinFiona", "StockStu", "TurboTess", "V8Vince", "WrenchWanda",
    "BracketBea", "ApexAbe", "GreenLightGia", "ClutchChloe", "AxleAri", "ShiftSienna", "TorqueToby",
    "PistonPriya", "DriftDexter", "BoostBianca", "RevRiley",
}

dealer = json.loads((ROOT / "mock" / "dealer.json").read_text(encoding="utf-8"))
models = {int(m["id"]): m for m in dealer["models"]}
newplayer = json.loads((ROOT / "mock" / "newplayer.json").read_text(encoding="utf-8"))
starters = [int(i) for i in newplayer["starter_models"]]
starter_names = {models[m]["name"] for m in starters}
cfg = json.loads((ROOT / "sim" / "tournaments.json").read_text(encoding="utf-8"))
racers = cfg["racers"]
by_rid = {int(r["id"]): r for r in racers}

# ------------------------------------------------------------ roster file
check(len(racers) == 100 and [int(r["id"]) for r in racers] == list(range(5001, 5101)),
      f"roster holds the 100 bots 5001-5100: {len(racers)} racers")
check([int(r["id"]) for r in racers if r.get("tournament", True)] == list(range(5001, 5032))
      and [int(r["id"]) for r in racers if r.get("tournament", True) is False] == list(range(5032, 5101)),
      "31 tournament-ladder bots (5001-5031) plus 69 extra Rivals Strip bots (5032-5100)")
names = [str(r["name"]) for r in racers]
check(len(set(names)) == 100 and "Tester" not in names and not (set(names) & OLD_NAMES),
      f"all 100 bots have distinct names; none is an old bot or Tester: {names[:5]} ...")
check(all(int(r["wallet"]) == 0 and int(r["sc"]) == 0 and int(r["cars_owned"]) == 1
          and int(r.get("location_id", 100)) == 100 for r in racers),
      "all 100 rookies start with $0 wallet, 0 SC, Toreno and exactly one car")
check(starter_names == {"Scion tC", "Acura Integra GSR", "Nissan Sentra SE-R"},
      f"starter showroom still lists the three fresh-account cars: {sorted(starter_names)}")
check(all(int(r["model"]) in starters and float(r["weight"]) == float(models[int(r["model"])]["weight"])
          and str(r["color"]) in [str(c).upper() for c in models[int(r["model"])]["swatches"]]
          and int(r["hp"]) == roster.STARTER_HP[int(r["model"])] for r in racers),
      "every rookie car is one of the starter models with that model's weight, paint swatch and placeholder stock hp")
check({int(r["model"]) for r in racers} == set(starters),
      f"all three starter cars appear in the roster: {dict(collections.Counter(int(r['model']) for r in racers))}")
check(all(roster.RT_RANGE[0] <= float(r["rt"]) <= roster.RT_RANGE[1]
          and roster.ET_OFFSET_RANGE[0] <= float(r["et_offset"]) <= roster.ET_OFFSET_RANGE[1] for r in racers),
      "driver RT / ET offset placeholders sit inside the documented ranges")
style_counts = collections.Counter(str(r["style"]) for r in racers)
check(style_counts == collections.Counter({"hustler": 25, "grinder": 25, "saver": 25, "high_roller": 25})
      and {str(r["style"]) for r in racers} == set(economy.STYLES)
      and all(int(r["id"]) in economy.STRIP_REGULAR_IDS for r in racers)
      and economy.LOBBY_BOT_LIMIT == 20,
      f"all four placeholder styles are used, 25 bots each; every bot may roll into the 20-bot Rivals lobby: {dict(style_counts)}")
# Milestone 51 balance: the random driver numbers and starter cars are dealt evenly
# across styles, so no style is handed a worse roster by luck.
style_groups = collections.defaultdict(list)
for r in racers:
    style_groups[str(r["style"])].append(r)
rt_means = {st: sum(float(r["rt"]) for r in g) / len(g) for st, g in style_groups.items()}
off_means = {st: sum(float(r["et_offset"]) for r in g) / len(g) for st, g in style_groups.items()}
model_mix = {st: collections.Counter(int(r["model"]) for r in g) for st, g in style_groups.items()}
check(max(rt_means.values()) - min(rt_means.values()) <= 0.01
      and max(off_means.values()) - min(off_means.values()) <= 0.01
      and all(min(c.get(m, 0) for m in starters) >= 7 for c in model_mix.values())
      and max(collections.Counter(int(r["model"]) for r in racers).values())
      - min(collections.Counter(int(r["model"]) for r in racers).values()) <= 1,
      f"balanced roster: every style has the same average reaction time / ET offset and a similar starter-car mix: rt={ {k: round(v, 4) for k, v in rt_means.items()} } et_offset={ {k: round(v, 4) for k, v in off_means.items()} } models={ {k: dict(v) for k, v in model_mix.items()} }")
check(cfg.get("rookie_roster", {}).get("seed") == roster.DEFAULT_SEED
      and cfg["rookie_roster"].get("start_wallet") == 0 and cfg["rookie_roster"].get("start_sc") == 0
      and "placeholder" in cfg["_note"].lower() and "not recovered" in cfg["_note"].lower()
      and "rookie" in cfg["_note"].lower(),
      "tournaments.json records the roster seed and labels the rookie data mock placeholders, not recovered server data")
regen = roster.generate_rookies(cfg["rookie_roster"]["seed"])
check(regen["racers"] == racers and regen["starter_models"] == starters,
      "sim/tournaments.json racers are exactly what the generator produces for its recorded seed")

# Random starter cars, colours and driver numbers across seeds (whole roster as the probe;
# the fair draft means one fixed slot only ever draws one talent tier, so variety is checked
# across all 100 bots of each seed).
probe = [p for i in range(12) for p in roster.generate_rookies(f"probe-{i}")["racers"]]
check({p["model"] for p in probe} == set(starters) and len({p["color"] for p in probe}) >= 3
      and len({p["rt"] for p in probe}) >= 25 and len({p["et_offset"] for p in probe}) >= 25,
      f"across seeds the roster draws all three starter models, several colours and varied RT/ET: models={sorted({p['model'] for p in probe})} colours={sorted({p['color'] for p in probe})} rt_values={len({p['rt'] for p in probe})}")
first = roster.generate_rookies("determinism-check")
second = roster.generate_rookies("determinism-check")
check(first["racers"] == second["racers"] and first["racers"] != roster.generate_rookies("determinism-check-2")["racers"],
      "generator is deterministic for one seed and different for another")

tmp = Path(tempfile.mkdtemp(prefix="nitto_rookies_"))
try:
    # write_roster rewrites only a temp copy; generation follows newplayer.json/dealer.json.
    tmp_cfg = tmp / "tournaments.json"
    shutil.copy2(ROOT / "sim" / "tournaments.json", tmp_cfg)
    written = roster.write_roster(tmp_cfg, seed="unit-seed")
    saved_cfg = json.loads(tmp_cfg.read_text(encoding="utf-8"))
    check(saved_cfg["racers"] == roster.generate_rookies("unit-seed")["racers"]
          and saved_cfg["rookie_roster"]["seed"] == "unit-seed"
          and saved_cfg["tournaments"] == cfg["tournaments"] and written["racers"][0]["id"] == 5001,
          "write_roster replaces the racers and seed on a config copy, keeping the tournaments")
    custom_np = tmp / "newplayer.json"
    custom_np.write_text(json.dumps({"starter_models": [1]}), encoding="utf-8")
    only_integra = roster.generate_rookies("single-starter", newplayer_path=custom_np)["racers"]
    check({int(r["model"]) for r in only_integra} == {1}
          and {float(r["weight"]) for r in only_integra} == {2600.0}
          and {str(r["color"]) for r in only_integra} <= set(models[1]["swatches"]),
          "generator reads the starter list and swatches from newplayer.json/dealer.json (one-model rig gives only that car)")
    via_config = playersim.PlayerSim(config_path=tmp_cfg, save_path=None, now_fn=lambda: 1_800_000_000.0)
    check(len(via_config.racers) == 100 and via_config.by_id[5001]["name"] == written["racers"][0]["name"]
          and all(r["wallet"] == 0 and r["sc"] == 0 for r in via_config.racers),
          "PlayerSim loads a written rookie config with all 100 bots at $0 / 0 SC")

    # ------------------------------------------------------------ wallet-gated activity rule
    check(economy.activity_for({"id": 5001, "style": "hustler"}, 1) == "rivals",
          "rig: the pure style roll still puts 5001 in the Rivals lobby for cycle 1")
    check(economy.planned_activity({"id": 5001, "style": "hustler", "wallet": 0}, 1) == "tournament"
          and economy.planned_activity({"id": 5001, "style": "hustler", "wallet": 49}, 1) == "tournament"
          and economy.planned_activity({"id": 5001, "style": "hustler", "wallet": 50}, 1) == "rivals",
          "$0 or $49 hustler -> tournament; $50 (own style stake) -> lobby when the roll says rivals")
    check(economy.activity_for({"id": 5004, "style": "high_roller"}, 2) == "rivals"
          and economy.planned_activity({"id": 5004, "style": "high_roller", "wallet": 99}, 2) == "tournament"
          and economy.planned_activity({"id": 5004, "style": "high_roller", "wallet": 100}, 2) == "rivals"
          and economy.activity_for({"id": 5003, "style": "saver"}, 1) == "rivals"
          and economy.planned_activity({"id": 5003, "style": "saver", "wallet": 14}, 1) == "tournament"
          and economy.planned_activity({"id": 5003, "style": "saver", "wallet": 15}, 1) == "rivals",
          "stake threshold is per style (high roller $100, saver $15: $14 sits out, $15 enters when the roll says rivals)")
    rich = [dict(r, wallet=10 ** 6) for r in racers]
    plan_rich = economy.plan_activities(rich, 4)
    rich_lobby = [rid for rid, act in plan_rich.items() if act == "rivals"]
    rich_styles = collections.Counter(str(by_rid[rid]["style"]) for rid in rich_lobby)
    rich_candidates = [r for r in rich if economy.planned_activity(r, 4) == "rivals"]
    cap_lobby = economy.select_lobby_bots(rich_candidates, 4)
    check(len(rich_lobby) == economy.LOBBY_BOT_LIMIT == 20 and cap_lobby == set(rich_lobby)
          and rich_styles == collections.Counter({"hustler": 5, "grinder": 5, "saver": 5, "high_roller": 5})
          and len(rich) - len(rich_lobby) == 80,
          f"rich roster of 100: the Rivals lobby holds exactly 20 bots picked 5 per style and the other 80 go to tournaments: {dict(rich_styles)}")
    check(all(v == "tournament" for cycle in (1, 2, 3, 4)
              for v in economy.plan_activities(racers, cycle).values()),
          "100 rookies at $0 plan all-tournament cycles in every early cycle")
    check(all(economy.can_afford_rivals({"style": st, "wallet": economy.style_stake(st)})
              and not economy.can_afford_rivals({"style": st, "wallet": economy.style_stake(st) - 1})
              for st in economy.STYLES),
          "can_afford_rivals boundary equals the style stake for all four styles")

    # ------------------------------------------------------------ fresh PlayerSim + dashboard
    clock = [1_800_000_000.0]
    save_file = tmp / "playersim.json"
    sim = playersim.PlayerSim(save_path=save_file, now_fn=lambda: clock[0])
    snap0 = sim.dashboard()
    t0 = snap0["totals"]
    team1_ids = set(int(x) for x in (sim.team_race or {}).get("racer_ids") or [])
    tour1_ids = {rid for rid, act in sim.activities.items() if act == "tournament"}
    check(len(team1_ids) >= 4 and len(tour1_ids) == 100 - len(team1_ids)
          and set(sim.activities.values()) == {"team_race", "tournament"},
          f"cycle 1: one whole-team Team Rivals pairing ({len(team1_ids)} racers) plus {len(tour1_ids)} tournament racers; no Rivals lobby")
    check(snap0["source"] == "live" and snap0["sim_online"] is True and len(snap0["racers"]) == 100
          and t0["wallet_total"] == t0["opening_total"] == 0
          and t0["profit_total"] == t0["ledger_profit_total"] == t0["income_total"] == t0["spending_total"] == 0
          and t0["homes_bought"] == t0["cars_bought"] == t0["bots_with_home"] == 0
          and t0["bots_in_lobby"] == 0 and t0["bots_in_team_race"] == len(team1_ids)
          and t0["race_wins_total"] == t0["race_losses_total"] == 0
          and snap0["ledger"]["races_total"] == 0 and snap0["ledger"]["started_at"] == clock[0]
          and snap0["ledger"]["rent_next_at"] == clock[0] + 7 * 86400,
          f"fresh rookie dashboard: 100 bots, total cash $0, opening $0, profit $0, income $0, spending $0, 0 homes/cars/races, {len(team1_ids)} team racers: { {k: t0[k] for k in ('wallet_total', 'opening_total', 'profit_total', 'income_total', 'spending_total', 'homes_bought', 'cars_bought', 'bots_in_lobby', 'bots_in_team_race')} }")
    check(all(v["opening_wallet"] == 0 and v["wallet"] == 0 and v["sc"] == 0 and v["cars_owned"] == 1
              and v["activity"] == ("team_race" if v["id"] in team1_ids else "tournament")
              and v["in_lobby"] is False and v["in_team_race"] is (v["id"] in team1_ids)
              and v["location_id"] == 100
              and v["model_name"] in starter_names and v["color"] == "#" + str(by_rid[v["id"]]["color"])
              and v["model"] == int(by_rid[v["id"]]["model"]) and v["name"] == by_rid[v["id"]]["name"]
              and not v["breakdown"] and v["wins"] == 0 and v["losses"] == 0
              for v in snap0["racers"]),
          "every rookie row: $0 opening/wallet, 0 SC, one starter car from the showroom trio, Toreno, tournament or team-race activity for the cycle, empty ledger")
    check([(l["name"], l["bots"]) for l in snap0["locations"]][0] == ("Toreno", 100)
          and all(l["bots"] == 0 for l in snap0["locations"][1:]),
          f"all 100 rookies live in Toreno: {[(l['name'], l['bots']) for l in snap0['locations']]}")
    check(sim.rivals_players() == [] and sim.summary()["rivals_lobby_ids"] == []
          and all(sim.player(rid)["activity"] == ("team_race" if rid in team1_ids else "tournament")
                  and sim.player(rid)["in_lobby"] is False for rid in range(5001, 5101)),
          "nobody is in the Rivals lobby at the start; the cycle-1 team racers are on team_race and the other 80 bots are in tournaments")
    saved0 = json.loads(save_file.read_text(encoding="utf-8"))
    check(saved0.get("activity", {}).get("cycle") == 1
          and set((saved0.get("activity", {}).get("bots") or {}).values()) == {"tournament", "team_race"}
          and len(saved0["activity"]["bots"]) == 100
          and (saved0["activity"].get("team_race") or {}).get("racer_ids") == sorted(team1_ids)
          and all(int(r["wallet"]) == 0 and int(r["sc"]) == 0 for r in saved0["config"]["racers"]),
          "fresh save stores the cycle-1 plan (whole-team pair + tournament racers) and 100 zero-wallet/zero-SC racers")

    # A bot-race slot that comes due in the opening cycle is skipped: no race, no wallet move, no W-L.
    with sim.lock:
        sim.bot_race_at = clock[0] - 0.05
    clock[0] += 0.05
    check(sim.tick() is True and sim.bot_race_seq == 1 and sim.bot_race_event(0)["event"] is None
          and sim.ledger["races_total"] == 0 and all(r["wallet"] == 0 for r in sim.racers)
          and all(b["wins"] == 0 and b["losses"] == 0 for b in sim.ledger["bots"].values()),
          "a due bot-race slot in the opening all-tournament cycle is skipped at $0: sequence counts it, nothing moves")

    # First 6-minute boundary: all 100 earn their style's tournament payout (floored at $0),
    # each tournament bot gets a mock time slip, anyone who reaches $500 buys Newburge for
    # $500, then bots spend what is left on parts from the shop in their current town;
    # finally the cycle-2 plan opens the lobby for funded Strip regulars who rolled rivals.
    with sim.lock:
        sim.bot_race_at = clock[0] + 1_000_000.0
    pre_tick = sim.players()
    cycle1_results = {rid: economy.cycle_result(next(r for r in pre_tick if r["id"] == rid), pre_tick, 1, sim.tournaments)
                      for rid in tour1_ids}
    clock[0] += 359.95        # exactly 360 s after the sim started
    check(sim.tick() is True and sim.economy_cycle == 1, "first 6-minute cycle completes")
    snap1 = sim.dashboard()
    t1 = snap1["totals"]
    view1 = {v["id"]: v for v in snap1["racers"]}
    delta1 = {rid: (int(cycle1_results[rid]["prize"]) if rid in tour1_ids else 0) for rid in by_rid}
    wins1 = {rid: int(cycle1_results[rid]["rounds_won"]) for rid in tour1_ids}
    expected_slips1 = sum(wins1.values())
    catalog = carparts.load_catalog(ROOT / "mock" / "parts.json")

    def after_home(rid: int) -> tuple[int, int]:
        w = max(0, delta1[rid])
        loc = 100
        if w >= 500:            # no cycle-1 payout reaches the $4,700 first car-shopping budget
            w -= 500
            loc = 200
        return w, loc

    # After the home move the only further wallet movement at this boundary is parts.
    mismatch = [(rid, int(sim.by_id[rid]["wallet"]), int(sim.by_id[rid]["location_id"]),
                 after_home(rid)[0] - int(view1[rid]["parts_spent"]), after_home(rid)[1])
                for rid in by_rid
                if (int(sim.by_id[rid]["wallet"]), int(sim.by_id[rid]["location_id"]))
                != (after_home(rid)[0] - int(view1[rid]["parts_spent"]), after_home(rid)[1])]
    check(not mismatch, f"cycle 1: the {len(tour1_ids)} tournament payouts applied and floored at $0, then $500 Newburge moves and town-shop parts spending; team racers stay at $0: {mismatch[:5]}")
    earners = sum(1 for d in delta1.values() if d > 0)
    movers = [rid for rid in by_rid if after_home(rid)[1] == 200]
    buyers = [rid for rid in by_rid if int(view1[rid]["parts_bought_count"]) > 0]
    check(earners >= 1 and len(movers) >= 1 and all(delta1[rid] >= 500 for rid in movers)
          and len({cycle1_results[rid]["ctid"] for rid in tour1_ids}) >= 2
          and all(int(view1[rid]["parts_spent"]) == 0 and int(view1[rid]["cars_bought"]) == 0
                  and int(view1[rid]["wallet"]) == 0 and int(view1[rid]["location_id"]) == 100
                  and "tournament" not in view1[rid]["breakdown"] for rid in team1_ids),
          f"the rookie economy gets going at the first boundary: {earners} tournament bots earned a positive bracket payout, {len(movers)} reached $500 and moved to Newburge ({[(rid, by_rid[rid]['name'], delta1[rid]) for rid in movers]}); tiers used={sorted({cycle1_results[rid]['ctid'] for rid in tour1_ids})}; team racers earned no tournament money")
    parts_spent1 = sum(int(v["parts_spent"]) for v in snap1["racers"])
    bought_parts1 = sum(int(v["parts_bought_count"]) for v in snap1["racers"])
    check(len(buyers) >= 1 and bought_parts1 >= 1 and parts_spent1 > 0
          and t1["parts_bought"] == bought_parts1 and t1["parts_spent_total"] == parts_spent1
          and t1["category_totals"].get("part_purchase") == -parts_spent1
          and t1["income_total"] == sum(max(0, d) for d in delta1.values())
          and t1["spending_total"] == 500 * len(movers) + parts_spent1
          and t1["category_totals"].get("tournament") == sum(max(0, d) for d in delta1.values())
          and t1["category_totals"].get("location_purchase", 0) == -500 * len(movers)
          and "car_purchase" not in t1["category_totals"] and "rent" not in t1["category_totals"]
          and t1["homes_bought"] == len(movers) and t1["cars_bought"] == 0
          and t1["opening_total"] == 0 and t1["wallet_total"] == t1["profit_total"] == t1["ledger_profit_total"]
          == sum(max(0, d) for d in delta1.values()) - 500 * len(movers) - parts_spent1
          and t1["race_wins_total"] == t1["race_losses_total"] == 0 and t1["bots_with_home"] == len(movers),
          f"cycle-1 dashboard totals: income ${t1['income_total']} (all tournament), spending ${t1['spending_total']} (Newburge + parts ${parts_spent1}), profit ${t1['profit_total']} = ledger profit, no races: {t1['category_totals']}")
    # Every bought part came from the shop in the town the bot lived in after the home move,
    # is a real non-crate part, and is tracked in fitted/spare/history lists.
    bad_parts: list[str] = []
    for v in snap1["racers"]:
        rid = int(v["id"])
        allowed = carparts.town_shop_stock_ids(catalog, int(v["location_id"]))
        hist = v.get("parts_history") or []
        fitted = v.get("parts_fitted") or []
        spares = v.get("parts_spare") or []
        if len(hist) != int(v["parts_bought_count"]) or len(fitted) != int(v["parts_count"]):
            bad_parts.append(f"{rid}: history/fitted counts differ from purchases")
        if len({p["cat"] for p in fitted}) != len(fitted):
            bad_parts.append(f"{rid}: duplicate fitted category")
        for e in hist:
            part = catalog["parts"].get(int(e.get("part_id", 0)))
            if part is None or part.get("ptype") not in ("c", "e") or int(e["part_id"]) not in allowed:
                bad_parts.append(f"{rid}: {e.get('name')} not sold at town {v['location_id']}")
            if int(e.get("town_id", -1)) != int(v["location_id"]):
                bad_parts.append(f"{rid}: purchase town {e.get('town_id')} != home {v['location_id']}")
        for p in fitted:
            if int(p["part_id"]) not in {int(e["part_id"]) for e in hist}:
                bad_parts.append(f"{rid}: fitted {p['name']} has no purchase record")
        for sp in spares:
            if int(sp["part_id"]) not in {int(o["part_id"]) for e in hist for o in (e.get("old_parts") or [])}:
                bad_parts.append(f"{rid}: spare {sp['name']} has no swap record")
    check(not bad_parts, f"all cycle-1 part purchases came from the bot's town shop, exclude crate engines, and are tracked in fitted/spare/history lists: {bad_parts[:4]}")
    check(len({e["name"] for v in snap1["racers"] for e in (v.get("parts_history") or [])}) >= 2,
          "the first parts run is varied: at least two different parts were bought across the roster")
    check(t1["timing_runs_total"] == expected_slips1 and snap1["timing"]["times_total"] == expected_slips1
          and len(snap1["recent_times"]) == min(70, expected_slips1)
          and all((v["timing"]["runs"] == wins1.get(v["id"], 0)) for v in snap1["racers"])
          and all((v["timing"]["best_et"] is not None and v["timing"]["best_ts"] is not None)
                  == (wins1.get(v["id"], 0) > 0) for v in snap1["racers"])
          and t1["fastest_et"] == min(view1[rid]["timing"]["best_et"] for rid in tour1_ids if wins1[rid] > 0)
          and t1["best_trap"] == max(view1[rid]["timing"]["best_ts"] for rid in tour1_ids if wins1[rid] > 0)
          and all(t["source"] == "tournament" and t["cycle"] == 1 for t in snap1["recent_times"]),
          f"cycle 1 records one tournament time slip per won round by the tournament bots ({expected_slips1} slips over {len(tour1_ids)} brackets; none for round-1 exits or the {len(team1_ids)} team racers) and keeps best ET/trap: fastest ET {t1['fastest_et']} ({t1['fastest_et_bot']}), best trap {t1['best_trap']} ({t1['best_trap_bot']})")
    zero_bots = [v for v in snap1["racers"] if delta1[v["id"]] <= 0]
    check(all(v["wallet"] == 0 and "tournament" not in v["breakdown"] and v["profit"] == 0 == v["ledger_profit"] for v in zero_bots)
          and all(v["profit"] == v["ledger_profit"] for v in snap1["racers"]),
          f"bots that lost in round 1 (zero bracket prize) or did team race stay at $0 with nothing booked ({len(zero_bots)} bots); every rookie ledger balances")
    check(all(v["wins"] == 0 and v["losses"] == 0 and v["sc"] == 0 for v in snap1["racers"]),
          "no W-L and still 0 SC after the first tournament cycle")
    after1 = {rid: dict(sim.by_id[rid]) for rid in by_rid}
    team2_ids = set(int(x) for x in (sim.team_race or {}).get("racer_ids") or [])
    expected_c2 = {rid for rid, act in economy.plan_activities(
        list(after1.values()), 2, team_racer_ids=sorted(team2_ids),
        savings_fn=sim._savings_goal_locked).items() if act == "rivals"}
    lobby2 = set(sim.rivals_lobby_ids())
    check(len(expected_c2) >= 1 and 1 <= len(lobby2) <= economy.LOBBY_BOT_LIMIT
          and lobby2 == expected_c2
          and len(team2_ids) >= 4 and team2_ids.isdisjoint(lobby2)
          and all(sim.activities[rid] == "team_race" for rid in team2_ids)
          and all(((sim.activities[rid] == "team_race") == (rid in team2_ids))
                  and ((sim.activities[rid] == "rivals") == (rid in lobby2))
                  and sim.activities[rid] in ("rivals", "tournament", "team_race") for rid in after1)
          and sim.activity_cycle == 2 and t1["bots_in_lobby"] == len(lobby2)
          and t1["bots_in_team_race"] == len(team2_ids)
          and all(v["in_lobby"] == (v["id"] in lobby2) for v in snap1["racers"]),
          f"cycle 2: the plan made after the boundary puts {len(lobby2)} funded bots in the Rivals lobby (at most 20) and {len(team2_ids)} on team_race; the rest enter tournaments: lobby={sorted(lobby2)} team={sorted(team2_ids)}")
    lobby_wallets_ok = all(int(after1[rid]["wallet"]) >= economy.style_stake(str(after1[rid]["style"])) for rid in lobby2)
    lobby_goals_ok = all(sim._savings_goal_locked(after1[rid]) <= int(after1[rid]["wallet"]) for rid in lobby2)
    outsiders = [rid for rid in economy.STRIP_REGULAR_IDS if rid not in lobby2 and rid not in team2_ids]
    outsider_reasons = {rid: (int(after1[rid]["wallet"]) < economy.style_stake(str(after1[rid]["style"])),
                              sim._savings_goal_locked(after1[rid]) > int(after1[rid]["wallet"]),
                              economy.planned_activity(after1[rid], 2) == "rivals")
                        for rid in outsiders}
    check(lobby_wallets_ok and lobby_goals_ok and all(
              under_stake or saving or (not rolled_rivals) or len(expected_c2) >= economy.LOBBY_BOT_LIMIT
              for under_stake, saving, rolled_rivals in outsider_reasons.values()),
          f"lobby entrants can all cover their own stake and are not banking toward a savings goal; every other bot is under stake, saving, did not roll rivals, or was cut by the 20-bot lobby cap: lobby={len(lobby2)}")
    saved1 = json.loads(save_file.read_text(encoding="utf-8"))
    saved_buyers = [r for r in saved1["config"]["racers"] if r.get("parts_fitted")]
    check(saved1["activity"]["cycle"] == 2 and saved1["activity"]["bots"] == {str(rid): sim.activities[rid] for rid in sorted(sim.activities)}
          and (saved1["activity"].get("team_race") or {}).get("racer_ids") == sorted(team2_ids)
          and saved1["economy_cycle"] == 1 and len(saved_buyers) == len(buyers)
          and all(r.get("parts_history") and r.get("stock_weight") and r.get("build_bias") for r in saved_buyers)
          and saved1["ledger"].get("times_total") == expected_slips1
          and len(saved1["ledger"].get("times") or []) == expected_slips1,
          "cycle-1 boundary auto-saves payouts, purchases, the cycle-2 single-activity plan (with team pairing), fitted/spare/history parts and the per-round-won tournament time slips")

    # ------------------------------------------------------------ fixed per-cycle plan
    # Mid-cycle a lobby bot can lose its whole bankroll to a human or in a bot race; it must
    # keep the activity it started the cycle with (no surprise tournament payout at the boundary),
    # and the saved plan must survive a restart. Next cycle it returns to a tournament to earn.
    clock_s = [1_850_000_000.0]
    stable_file = tmp / "playersim_stable.json"
    sim_s = playersim.PlayerSim(save_path=stable_file, now_fn=lambda: clock_s[0])
    with sim_s.lock:
        sim_s.bot_race_at = clock_s[0] + 1_000_000.0
    clock_s[0] += 360.0
    sim_s.tick()
    lobby_s = sim_s.rivals_lobby_ids()
    check(len(lobby_s) >= 1 and sim_s.economy_cycle == 1 and sim_s.activity_cycle == 2,
          f"rig: after the first boundary cycle 2 has a non-empty lobby: {lobby_s}")
    plan3 = teams.auto_rivals_pair(sim_s.ledger["teams"], sim_s.racers, 3) or {}
    team3_ids = set(int(x) for x in (plan3.get("racer_ids") or []))
    eligible_losers = [rid for rid in lobby_s if rid not in team3_ids]
    check(bool(eligible_losers), f"rig: at least one cycle-2 lobby bot is not on team_race in cycle 3: {eligible_losers} (team3={sorted(team3_ids)})")
    loser = eligible_losers[0]
    bankroll = int(sim_s.by_id[loser]["wallet"])
    check(bankroll >= economy.style_stake(str(sim_s.by_id[loser]["style"])) and bankroll > 0,
          f"rig: lobby bot {loser} has ${bankroll} before the race")
    res = sim_s.match({"opponent_id": loser, "mode": "heads_up", "player_rt": 0.5, "player_et": 10.0,
                       "street_cred": True, "player_sc": 0, "bet": bankroll, "crowd": 0})
    check(res.get("win") is True and res.get("opponent_wallet_delta") == -bankroll
          and int(sim_s.by_id[loser]["wallet"]) == 0,
          f"a human Rivals win takes the lobby bot's whole ${bankroll} bankroll: delta={res.get('opponent_wallet_delta')} wallet={sim_s.by_id[loser]['wallet']}")
    check(sim_s.player(loser)["activity"] == "rivals" and sim_s.player(loser)["in_lobby"] is True
          and loser in sim_s.rivals_lobby_ids() and sim_s.activities[loser] == "rivals",
          "losing the bankroll mid-cycle does not flip the bot to a tournament: its cycle-2 activity stays rivals")
    clock_r = [clock_s[0] + 5.0]
    restarted = playersim.PlayerSim(save_path=stable_file, now_fn=lambda: clock_r[0])
    check(restarted.loaded_from_save and restarted.activity_cycle == 2
          and restarted.player(loser)["activity"] == "rivals" and restarted.player(loser)["in_lobby"] is True
          and loser in restarted.rivals_lobby_ids() and int(restarted.by_id[loser]["wallet"]) == 0,
          "after a restart mid-cycle the saved cycle-2 plan is restored: the broke bot is still listed as rivals for this cycle")
    # Remember the loser's cumulative tournament entry (from cycle 1) before the cycle-2 boundary.
    tour_before = next(v for v in sim_s.dashboard()["racers"] if v["id"] == loser)["breakdown"].get("tournament")
    clock_s[0] += 360.0
    check(sim_s.tick() is True and sim_s.economy_cycle == 2, "second boundary settles")
    snap_s = sim_s.dashboard()
    v_loser = next(v for v in snap_s["racers"] if v["id"] == loser)
    check(v_loser["wallet"] == 0 and v_loser["breakdown"].get("tournament") == tour_before
          and v_loser["breakdown"].get("human_race_loss", {}).get("total") == -bankroll
          and v_loser["breakdown"].get("human_race_loss", {}).get("count") == 1
          and v_loser["profit"] == 0 == v_loser["ledger_profit"]
          and not any(int(e["bot_id"]) == loser and e["kind"] == "tournament" and int(e["cycle"]) == 2
                      for e in snap_s["recent_events"]),
          f"the lobby bot that lost its bankroll gets no cycle-2 tournament payout (it was rivals all cycle): cumulative tournament entry unchanged={v_loser['breakdown'].get('tournament') == tour_before} breakdown={ {k: c['total'] for k, c in v_loser['breakdown'].items()} }")
    check(sim_s.economy_cycle == 2 and sim_s.activity_cycle == 3 and sim_s.player(loser)["activity"] == "tournament"
          and all(v["profit"] == v["ledger_profit"] for v in snap_s["racers"]),
          "cycle 3 sends the now-broke Strip regular back to a tournament to earn money; every ledger balances")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

if FAILS:
    print(f"ROOKIES FAILED: {len(FAILS)} check(s) failed")
    sys.exit(1)
print("ROOKIES OK: 100 new $0 rookies (25 per style, fair driver/starter draft) with random starter cars, all in tournaments at the start, wallet-gated 20-bot lobby with a fixed saved per-cycle plan, first boundary payouts and dashboard verified")
