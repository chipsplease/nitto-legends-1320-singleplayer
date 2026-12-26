"""Offline checks for persistence, fresh-player rules and the simulated-player economy.

Run:  python nitto1320/tools/test_persistence.py
Uses temporary save paths and a fake clock only; never touches work/saves/default.
"""
from __future__ import annotations

import copy
import json
import random
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import carparts  # noqa: E402
import carshop  # noqa: E402
import economy  # noqa: E402
import playersim  # noqa: E402
import server  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def scenario_cfg(name: str) -> dict:
    return json.loads((ROOT / "work" / "scenarios" / name).read_text(encoding="utf-8"))


tmp = Path(tempfile.mkdtemp(prefix="nitto_persist_"))
try:
    # ------------------------------------------------------------------ economy
    np_cfg = json.loads((ROOT / "mock" / "newplayer.json").read_text(encoding="utf-8"))
    check(np_cfg["start_money"] == 0 and np_cfg["start_points"] == 0 and np_cfg["start_lid"] == 100,
          "newplayer.json starts players with $0, 0 points at Toreno (lid 100)")
    check((economy.STYLES["grinder"]["seed_wallet"], economy.STYLES["hustler"]["seed_wallet"],
           economy.STYLES["saver"]["seed_wallet"], economy.STYLES["high_roller"]["seed_wallet"]) == (0, 0, 0, 0),
          "Milestone 23: no style hands out a seed wallet (every rookie starts at $0)")
    # Milestone 27: tournament income is simulated bracket play, not style ranges.
    cfg39 = json.loads((ROOT / "sim" / "tournaments.json").read_text(encoding="utf-8"))["racers"]
    sim_racers = [dict(r, wallet=0, et_offset=float(r.get("et_offset", 0.2))) for r in cfg39]
    res5002 = economy.cycle_result(next(r for r in sim_racers if r["id"] == 5002), sim_racers, 1)
    res5002_again = economy.cycle_result(next(r for r in sim_racers if r["id"] == 5002), sim_racers, 1)
    check(res5002 == res5002_again and res5002["ctid"] in (1, 2, 3)
          and res5002["prize"] == economy.cycle_delta(next(r for r in sim_racers if r["id"] == 5002), sim_racers, 1),
          f"bot tournament brackets are deterministic per cycle and pay non-negative prizes: {res5002}")
    check(len({economy.style_for_racer(rid, i) for i, rid in enumerate(range(5001, 5101))}) == 4
          and all(sum(1 for rid in range(5001, 5101) if economy.style_for_racer(rid, rid - 5001) == st) == 25
                  for st in economy.STYLES),
          "all four styles appear across the 100 simulated racers, 25 bots each")
    check(economy.style_for_racer(5032, 31) == "hustler" and economy.style_for_racer(5033, 32) == "high_roller"
          and economy.style_for_racer(5034, 33) == "grinder" and economy.style_for_racer(5036, 35) == "saver",
          "original Strip slot 5032-5039 placeholder style personalities are kept")
    broke = dict(next(r for r in sim_racers if r["id"] == 5014), wallet=10)
    check(economy.activity_for(broke, 1) == "rivals" and economy.planned_activity(broke, 1) == "tournament",
          "a ladder bot that rolls rivals but has $10 (below its $50 hustler stake) stays in tournaments")
    broke_out = economy.advance_detailed([dict(broke)], 1, 1)[0]
    check(broke_out["tournaments"][5014]["prize"] >= 0 and broke_out["deltas"].get(5014, 0) == broke_out["tournaments"][5014]["prize"],
          f"a tournament bot's wallet only moves by its bracket prize (never negative): {broke_out}")
    # A lobby/head-to-head bot gets no passive payout; only race wagers move its wallet.
    lobby_id = next(rid for rid in range(5001, 5009)
                    if economy.activity_for({"id": rid, "style": economy.style_for_racer(rid)}, 1) == "rivals")
    lobby_bot = dict(next(r for r in sim_racers if r["id"] == lobby_id), wallet=500)
    lobby_out = economy.advance_detailed([lobby_bot], 1, 1)[0]
    check(lobby_out["deltas"] == {} and lobby_out["tournaments"] == {} and lobby_bot["wallet"] == 500,
          f"a Rivals lobby bot gets no passive cycle payout: {lobby_bot}")
    # Milestone 34: bots choose and buy a different, quicker cash car they like at the
    # boundary while keeping a $200 racing reserve; the old car stays as a spare.
    dealer0 = {int(m["id"]): m for m in json.loads((ROOT / "mock" / "dealer.json").read_text(encoding="utf-8"))["models"]}
    catalog0 = carparts.load_catalog(ROOT / "mock" / "parts.json")
    cash0 = carshop.cash_models(dealer0)
    slow0 = dict(sim_racers[0])
    cube0 = next(m for m in cash0 if m["id"] == 106)
    slow0.update({"id": 5903, "name": "CubeSaver", "style": "saver", "wallet": 4700, "cars_owned": 1,
                  "model": 106, "model_name": cube0["name"], "color": "C62828", "stock_weight": cube0["weight"],
                  "stock_hp": cube0["hp"], "parts_fitted": [], "parts_spare": []})
    carparts.apply_stats_to_racer(slow0, catalog0)
    bought = carshop.shop_for_cars([slow0], dealer0, catalog0, cycle=1, now=1.0)
    check(len(bought) == 1 and slow0["model"] == 74 and slow0["model_name"] == "Honda CRX Si"
          and slow0["wallet"] == 200 and slow0["cars_owned"] == 2 and bought[0]["price"] == 4500
          and slow0["color"] in next(m for m in cash0 if m["id"] == 74)["swatches"],
          f"a bot with $4,700 buys the quicker $4,500 CRX it can afford, keeps the $200 reserve and its old car as a spare: {bought} {slow0.get('wallet')} {slow0.get('cars_owned')}")
    tight0 = dict(slow0, wallet=4699, model=106, model_name=cube0["name"], cars_owned=1, color="C62828")
    check(carshop.shop_for_cars([tight0], dealer0, catalog0) == [] and tight0["wallet"] == 4699 and tight0["model"] == 106,
          "a bot one dollar short of price + $200 reserve cannot buy and is left unchanged")

    # ---------------------------------------------------------- player-sim save
    clock = [1_000_000.0]
    sim_file = tmp / "playersim.json"
    sim = playersim.PlayerSim(save_path=sim_file, now_fn=lambda: clock[0])
    check(sim_file.exists() and not sim.loaded_from_save, "fresh PlayerSim writes its save file on startup")
    check(sim.car_price == 4500 and sim.car_name == "Honda CRX Si" and len(carshop.cash_models(sim.dealer_models)) == 107,
          f"legacy spare-car valuation uses the cheapest dealer car and the bot shop loads all 107 cash models: {sim.car_price} {sim.car_name}")
    check(all(sim.player(rid)["wallet"] == 0 and sim.player(rid)["sc"] == 0
              and sim.player(rid)["cars_owned"] == 1 for rid in range(5001, 5101))
          and sim.player(5004)["style"] == "high_roller" and sim.player(5003)["style"] == "saver"
          and set(sim.player(rid)["activity"] for rid in range(5001, 5101)) == {"tournament", "team_race"}
          and all(sim.player(rid)["in_lobby"] is False for rid in range(5001, 5101))
          and len(sim.team_race["racer_ids"]) >= 4
          and all((sim.activities[rid] == "team_race") == (rid in sim.team_race["racer_ids"])
                  for rid in range(5001, 5101)),
          "fresh sim roster: all 100 rookies start with $0, 0 SC, one starter car and one cycle-1 activity (tournament or the whole-team pairing), none in the Rivals lobby")
    saved0 = json.loads(sim_file.read_text(encoding="utf-8"))
    check(all(int(r.get("plate_id", 0)) in range(1, 13) and r.get("plate_num") for r in saved0["config"]["racers"]),
          "sim save stores a plate style and number for every simulated racer")
    check(saved0.get("version") == 1 and len(saved0["config"]["racers"]) == 100
          and saved0.get("economy_cycle") == 0
          and saved0.get("activity", {}).get("cycle") == 1
          and set((saved0.get("activity", {}).get("bots") or {}).values()) == {"tournament", "team_race"}
          and (saved0.get("activity", {}).get("team_race") or {}).get("racer_ids") == sorted(sim.team_race["racer_ids"]),
          "save file contains version, 100 racers, economy cycle 0 and the cycle-1 single-activity plan with its team pairing")

    # Test rig: give NitroNora a starting bankroll and some SC so the human money-bet
    # and Elo checks have something to move (ledger baseline lifted by the same amount).
    with sim.lock:
        sim.by_id[5004]["wallet"] = 2000
        sim.by_id[5004]["sc"] = 500
        sim.ledger["baseline"]["5004"] = 2000
    sc_before = sim.player(5004)["sc"]
    res = sim.match({"opponent_id": 5004, "mode": "heads_up", "player_rt": 0.5, "player_et": 12.8,
                     "street_cred": True, "player_sc": 2140, "bet": 300, "crowd": 7})
    check(res.get("win") is True and res.get("opponent_wallet_before") == 2000
          and res.get("opponent_wallet_after") == 1700 and res.get("opponent_wallet_delta") == -300,
          f"money-bet win moves the bot wallet and reports it: {res}")
    saved1 = json.loads(sim_file.read_text(encoding="utf-8"))
    pete_saved = next(r for r in saved1["config"]["racers"] if r["id"] == 5004)
    check(pete_saved["wallet"] == 1700 and pete_saved["sc"] < sc_before
          and pete_saved["style"] == "high_roller" and pete_saved["cars_owned"] == 1,
          f"/match auto-saves the bot's wallet, SC, style and cars_owned: {pete_saved}")

    # Auto-load resumes the saved values. Offline time does not accrue while the stack is down.
    clock[0] += 3600.0
    sim2 = playersim.PlayerSim(save_path=sim_file, now_fn=lambda: clock[0], buy_parts=False)
    check(sim2.loaded_from_save and sim2.player(5004)["wallet"] == 1700
          and sim2.player(5004)["sc"] == pete_saved["sc"] and sim2.economy_cycle == 0,
          "PlayerSim auto-loads the save (wallet, SC, cycle)")
    check(sim2.tick() is False and sim2.player(5004)["wallet"] == 1700,
          "offline time does not accrue bot income after a restart")
    check(sim2.player(5003)["wallet"] == 0, "saver rookie 5003 still has $0 before the first cycle")

    # One 6-minute cycle: every bot starts cycle 1 in exactly one activity (a tournament
    # bracket or the cycle's whole-team race), so only tournament bots get their
    # deterministic payout (clamped at $0). A tournament grinder (5025, tC starter) is rigged
    # so its post-payout wallet is $7,450: it buys a quicker $7,000 Nissan Sentra SE-R, leaving
    # $450 (too little for the $500 Newburge move), then every bot whose wallet covers the
    # $500 Newburge fee moves up one home. The next cycle's plan is made after that.
    rig_id = 5025
    with sim2.lock:
        sim2.bot_race_at = clock[0] + 100000.0   # isolate the cycle payout from bot races
        roster_rig0 = [dict(r) for r in sim2.racers]
        check(sim2.activities.get(rig_id) == "tournament" and sim2.by_id[rig_id]["style"] == "grinder",
              f"persistence rig: grinder {rig_id} is on tournament activity in cycle 1: {sim2.activities.get(rig_id)}")
        prize_rig = int(economy.cycle_result(sim2.by_id[rig_id], roster_rig0, 1, sim2.tournaments)["prize"])
        rig_wallet = 7450 - prize_rig             # payout brings the grinder's wallet to $7,450
        # The injected change is test setup, so lift the ledger opening balance by the
        # same amount to keep the ledger identity intact for the cycle-1 check below.
        old_w = int(sim2.by_id[rig_id]["wallet"])
        sim2.by_id[rig_id]["wallet"] = rig_wallet
        sim2.ledger["baseline"][str(rig_id)] = str(max(0, int(sim2.ledger["baseline"][str(rig_id)]) + (rig_wallet - old_w)))
    lobby_cycle1 = {int(r["id"]) for r in sim2.players() if r.get("activity") == "rivals"}
    team1_rids = set(int(x) for x in sim2.team_race["racer_ids"])
    check(lobby_cycle1 == set()
          and all(r.get("activity") == ("team_race" if r["id"] in team1_rids else "tournament") for r in sim2.players())
          and all(r.get("wallet", 0) >= 0 for r in sim2.players()),
          f"cycle 1: the Rivals lobby is empty (even after the grinder was rigged mid-cycle, because the plan is fixed): {len(team1_rids)} team racers, {39 - len(team1_rids)} in tournaments")
    expected_before = {r["id"]: (r["wallet"], r["style"], r["activity"], r["cars_owned"], r["location_id"])
                       for r in sim2.players()}
    runners = sim2.players()
    cycle_results = {rid: economy.cycle_result(next(r for r in runners if r["id"] == rid), runners, 1, sim2.tournaments)
                     for rid in expected_before}
    clock[0] += 359.0
    sim2.tick()
    check(sim2.economy_cycle == 0,
          "no economy cycle boundary before 360 s have elapsed (live tournament rounds may already have played)")
    clock[0] += 1.0
    check(sim2.tick() is True and sim2.economy_cycle == 1, "economy cycle lands at 360 s")
    after = {r["id"]: r for r in sim2.players()}
    expected_after = {}
    for rid, (wallet, style, activity, cars_owned, location_id) in expected_before.items():
        payout = cycle_results[rid]["prize"] if (activity == "tournament" and rid != rig_id) else 0
        w = max(0, wallet + payout)
        owned = cars_owned
        loc = location_id
        if rid == rig_id:      # rigged post-payout wallet $7,450: buys the chosen $7,000 Sentra, left with $450
            w = 7450 - 7000
            owned = 2
        if loc == 100 and w >= 500:
            w -= 500
            loc = 200
        expected_after[rid] = (w, owned, loc, activity)
    mismatches = [(rid, after[rid]["wallet"], after[rid]["cars_owned"], after[rid]["location_id"], expected_after[rid][:3])
                  for rid in expected_before
                  if (after[rid]["wallet"], after[rid]["cars_owned"], after[rid]["location_id"]) != expected_after[rid][:3]]
    check(not mismatches,
          f"cycle 1: the {sum(1 for a in expected_before.values() if a[2] == 'tournament')} tournament rookies get their payout (clamped at $0), team racers stay at $0, grinder {rig_id} buys its chosen car, then bots with $500+ buy Newburge: {mismatches[:5]}")
    check(after[rig_id]["cars_owned"] == 2 and after[rig_id]["wallet"] == 450
          and after[rig_id]["location_id"] == 100 and int(after[rig_id]["model"]) == 47
          and after[rig_id]["model_name"] == "Nissan Sentra SE-R",
          f"bot {rig_id} chooses and buys a $7,000 Nissan Sentra SE-R from its $7,450 post-payout wallet, leaving $450 (too little for Newburge): {after[rig_id]['wallet']} cars={after[rig_id]['cars_owned']} model={after[rig_id]['model_name']} home={after[rig_id]['location_id']}")
    small_id = next(rid for rid in sorted(expected_before)
                    if rid != rig_id and expected_before[rid][2] == "tournament"
                    and 0 < cycle_results[rid]["prize"] < 500 and after[rid]["location_id"] == 100)
    check(after[small_id]["location_id"] == 100 and after[small_id]["wallet"] == cycle_results[small_id]["prize"]
          and 0 < cycle_results[small_id]["prize"] < 500,
          f"rookie {small_id} starts at $0, earns its cycle-1 bracket prize ({cycle_results[small_id]['name']}, {cycle_results[small_id]['rounds_won']} wins, ${cycle_results[small_id]['prize']}) and stays in Toreno under $500: home={after[small_id]['location_id']}")
    check(after[5004]["location_id"] == 200 and after[5004]["wallet"] == expected_after[5004][0]
          and 1000 <= after[5004]["wallet"] <= 1700,
          f"rigged 5004 pays the $500 Newburge move-in from its post-payout wallet: {after[5004]['wallet']} home={after[5004]['location_id']} activity={after[5004]['activity']}")
    next_lobby = sim2.rivals_lobby_ids()
    next_team = set(int(x) for x in (sim2.team_race or {}).get("racer_ids") or [])
    check(len(next_lobby) >= 1 and set(next_lobby) <= set(economy.STRIP_REGULAR_IDS)
          and next_team.isdisjoint(next_lobby) and len(next_team) >= 4
          and all(int(after[rid]["wallet"]) >= economy.style_stake(after[rid]["style"]) for rid in next_lobby)
          and all(after[rid]["activity"] == ("team_race" if rid in next_team else ("rivals" if rid in next_lobby else "tournament"))
                  for rid in after),
          f"cycle 2 plan is made after the boundary from the new wallets: {len(next_lobby)} funded Strip regular(s) in the Rivals lobby, {len(next_team)} on the whole-team pairing and the rest in tournaments: lobby={next_lobby}")
    check(sim2.economy_cycle == 1, f"economy cycle count is 1: {sim2.economy_cycle}")
    saved2 = json.loads(sim_file.read_text(encoding="utf-8"))
    saved_buyer = next(r for r in saved2["config"]["racers"] if r["id"] == rig_id)
    saved_mover = next(r for r in saved2["config"]["racers"] if r["id"] == 5004)
    check(saved2["economy_cycle"] == 1 and saved2.get("bot_race_seq") == 0
          and saved_buyer["wallet"] == after[rig_id]["wallet"] and saved_buyer["cars_owned"] == 2
          and int(saved_buyer["model"]) == 47
          and saved_mover["location_id"] == 200 and saved_mover["location_since"] == clock[0]
          and saved2.get("activity", {}).get("cycle") == 2
          and saved2["activity"]["bots"]["5004"] == after[5004]["activity"]
          and (saved2["activity"].get("team_race") or {}).get("racer_ids") == sorted(next_team)
          and sim2.summary()["economy_cycle_seconds"] == 360 and sim2.summary()["bot_car_price"] == 4500,
          f"economy cycle, payout, car purchase, home purchase, next-cycle single-activity plan with team pairing and bot_race_seq auto-save: {saved_buyer} {saved_mover}")
    # The ledger balances for every bot after the cycle: profit = wallet - opening = income - spending.
    snap_cycle = sim2.dashboard()
    homes_expected = sum(1 for rid in expected_before if expected_after[rid][2] == 200)
    check(all(v["profit"] == v["ledger_profit"] for v in snap_cycle["racers"])
          and snap_cycle["totals"]["profit_total"] == snap_cycle["totals"]["ledger_profit_total"]
          and snap_cycle["totals"]["homes_bought"] == homes_expected
          and all(v["wins"] == 0 and v["losses"] == 0 for v in snap_cycle["racers"]),
          f"cycle 1 ledger balances for all 100 bots and books {homes_expected} Newburge purchases: {[v['name'] for v in snap_cycle['racers'] if v['profit'] != v['ledger_profit']]}")

    # Pink slips settle bot garage counts in the sim too.
    with sim2.lock:
        sim2.by_id[5004]["cars_owned"] = 2
    res = sim2.match({"opponent_id": 5004, "mode": "heads_up", "player_rt": 0.5, "player_et": 12.8,
                      "street_cred": True, "player_sc": 2140, "bet": -1, "crowd": 7})
    check(res.get("win") is True and res.get("opponent_cars_before") == 2
          and res.get("opponent_cars_after") == 1 and res.get("opponent_cars_delta") == -1,
          f"bot losing a pink-slip race drops from 2 cars to 1: {res}")
    res = sim2.match({"opponent_id": 5004, "mode": "heads_up", "player_rt": 0.5, "player_et": 17.0,
                      "street_cred": True, "player_sc": 2140, "bet": -1, "crowd": 7})
    check(res.get("win") is False and res.get("opponent_cars_before") == 1
          and res.get("opponent_cars_after") == 2,
          f"bot winning a pink-slip race gains a car: {res}")
    saved3 = json.loads(sim_file.read_text(encoding="utf-8"))
    pete3 = next(r for r in saved3["config"]["racers"] if r["id"] == 5004)
    check(pete3["cars_owned"] == 2, "pink-slip garage change auto-saves")

    # --reset ignores the existing save and replaces it with fresh placeholder values.
    sim3 = playersim.PlayerSim(save_path=sim_file, reset=True, now_fn=lambda: clock[0])
    resett = [sim3.player(rid) for rid in range(5001, 5101)]
    check(not sim3.loaded_from_save and sim3.economy_cycle == 0 and len(resett) == 100
          and sim3.player(5004)["wallet"] == 0 and sim3.player(5004)["cars_owned"] == 1
          and sim3.player(5003)["wallet"] == 0 and sim3.player(5004)["sc"] == 0
          and all(p["activity"] in ("tournament", "team_race") for p in resett)
          and all(p["in_lobby"] is False for p in resett)
          and sum(1 for p in resett if p["activity"] == "team_race") == len(sim3.team_race["racer_ids"]),
          "PlayerSim(reset=True) ignores the save and writes fresh 100-bot rookie state ($0, 0 SC, one car, tournament or team-race cycles, empty lobby)")
    saved4 = json.loads(sim_file.read_text(encoding="utf-8"))
    check(saved4["economy_cycle"] == 0
          and next(r for r in saved4["config"]["racers"] if r["id"] == 5004)["wallet"] == 0,
          "reset overwrites the sim save file")

    # Validation: unknown style, negative wallet, zero cars are rejected without changing state.
    base_cfg = json.loads((ROOT / "sim" / "tournaments.json").read_text(encoding="utf-8"))
    for key, value in (("style", "wizard"), ("wallet", -5), ("cars_owned", 0)):
        bad = copy.deepcopy(base_cfg)
        bad["racers"][0][key] = value
        try:
            sim3.load_config(bad)
            check(False, f"invalid racer {key}={value!r} should be rejected")
        except ValueError:
            pass
    check(len(sim3.racers) == 100 and sim3.racers[0]["name"] == "TurboTrent",
          "rejected sim config leaves the roster untouched")

    # A pre-existing 31-racer save (without the 69 extra Strip bots or their
    # tournament flag) gains the new bots on auto-load while keeping saved wallets/SC/cycle.
    merged_file = tmp / "playersim_old31.json"
    old_save = copy.deepcopy(saved1)
    old_racers = [r for r in old_save["config"]["racers"] if int(r["id"]) <= 5031]
    old_plates = {int(r["id"]): (r.get("plate_id"), r.get("plate_num")) for r in old_racers}
    for r in old_racers:
        r.pop("tournament", None)
        r.pop("plate_id", None)
        r.pop("plate_num", None)
    old_save["config"]["racers"] = old_racers
    old_save["economy_cycle"] = 6
    old_save["bot_race_seq"] = 42
    merged_file.write_text(json.dumps(old_save), encoding="utf-8")
    clock_m = [5_000_000.0]
    merged = playersim.PlayerSim(save_path=merged_file, now_fn=lambda: clock_m[0])
    check(merged.loaded_from_save and len(merged.racers) == 100
          and merged.summary(advance=False)["tournament_racers"] == 31
          and merged.economy_cycle == 6 and merged.bot_race_seq == 42
          and merged.player(5004)["wallet"] == 1700 and merged.player(5004)["sc"] == pete_saved["sc"]
          and merged.player(5004)["tournament"] is True
          and all(merged.player(rid) is not None and merged.player(rid)["tournament"] is False
                  for rid in range(5032, 5101))
          and merged.player(5032)["name"] == "RevvinRhett" and merged.player(5032)["wallet"] == 0
          and merged.player(5033)["wallet"] == 0 and merged.player(5037)["sc"] == 0
          and merged.player(5100)["wallet"] == 0,
          f"old 31-racer save auto-loads and gains the 69 extra Strip bot slots with rookie defaults ($0, 0 SC) while keeping saved wallets/SC/cycle/seq: racers={len(merged.racers)} cycle={merged.economy_cycle} seq={merged.bot_race_seq} 5004 wallet={merged.player(5004)['wallet']}")
    merged_saved = json.loads(merged_file.read_text(encoding="utf-8"))
    check(len(merged_saved["config"]["racers"]) == 100
          and any(int(r["id"]) == 5039 and r.get("tournament") is False for r in merged_saved["config"]["racers"])
          and any(int(r["id"]) == 5100 and r.get("tournament") is False for r in merged_saved["config"]["racers"]),
          "migrated save is rewritten with all 100 racers and their tournament flags")
    check(all((int(r["id"]), r.get("plate_id"), r.get("plate_num")) in
              {(rid, pid, pn) for rid, (pid, pn) in old_plates.items()} or int(r["id"]) >= 5032
              for r in merged_saved["config"]["racers"] if int(r["id"]) <= 5031)
          and all(r.get("plate_num") for r in merged_saved["config"]["racers"])
          and merged.player(5004)["plate_num"] == old_plates[5004][1],
          "a pre-plate sim save is backfilled with the same deterministic plates and rewritten")

    # Corrupt save is set aside (.corrupt) and the sim falls back to base values.
    sim_file.write_text("{not json", encoding="utf-8")
    sim4 = playersim.PlayerSim(save_path=sim_file, now_fn=lambda: clock[0])
    check(not sim4.loaded_from_save and sim4.player(5004)["wallet"] == 0
          and sim4.player(5004)["cars_owned"] == 1
          and sim_file.with_name(sim_file.name + ".corrupt").exists(),
          "corrupt player-sim save is quarantined and base placeholders are restored")
    check(json.loads(sim_file.read_text(encoding="utf-8"))["economy_cycle"] == 0,
          "corrupt save is replaced with a valid fresh save")

    # ------------------------------------------------------- fresh Tester + save
    picks: set[int] = set()
    for seed in range(10):
        g = server.GameState()
        pick = g.become_fresh_tester(rng=random.Random(seed))
        picks.add(int(pick["model"]["id"]))
        starter_ok = (pick["model"]["id"] in (13, 1, 47) and len(g.cars) == 1
                      and g.cars[0].sel == 1 and g.cars[0].model == pick["model"]["id"]
                      and g.cars[0].color == pick["color"])
        wheel_ok = False
        if starter_ok:
            tuned = [o for o in g.owned_parts if not g.parts_by_id[o.part_id].get("stock")]
            wheel_ok = (len(tuned) == 1 and tuned[0].installed and tuned[0].car_id == g.cars[0].i)
        engines_ok = (len(g.engines) == 1 and g.engine_for_car(g.cars[0].i) is not None
                      and len(g.engine_installed_parts(g.engines[0].aeid, include_stock=True)) == 8)
        if not (starter_ok and wheel_ok and engines_ok and g.username == "Tester" and g.aid == "1"
                and g.guid == "MOCK-GUID-0001" and g.password is None and g.created is False
                and (g.money, g.points, g.sc, g.lid) == (0, 0, 0, 100)
                and g.location()["name"] == "Toreno"):
            check(False, f"fresh Tester seed {seed} rules failed: {pick} money={g.money} lid={g.lid}")
    check(len(picks) >= 2, f"fresh Tester's starter car is random across the starter trio: picked {sorted(picks)}")

    # ---------------------------------------------------- game account roundtrip
    orig_game, orig_store, orig_save = server.GAME, server.STORE, server.SAVE_PATH
    game_save = tmp / "accounts.json"
    try:
        server.GAME = server.GameState()
        server.STORE = server.AccountStore(seed=server.GAME)
        server.SAVE_PATH = game_save
        g = server.GAME
        ok, _ = g.dev_update(scenario_cfg("tester_compare.json"))
        check(ok and len(g.cars) == 4 and g.money == 25000 and g.sc == 5500 and g.lid == 500,
              "test rig scenario applied for round-trip")
        # Custom fields across every saved area.
        g.cars[0].extra["custom_gears"] = {"ratios": [3.1, 1.9, 1.3, 1.0, 0.8, 0.65], "final": 4.1,
                                            "source": "persistence test"}
        eng = g.engines[0]
        eng.boost, eng.chip, eng.shift_rpm = 14, 2, 6400
        g.dyno_pulls = 4
        g.impounded[77] = (server.Car(i=77, sel=0, model=13, name="Scion tC", color="ABCDEF", ae=0), 1700000000.0)
        non_stock = next(o for o in g.owned_parts if not g.parts_by_id[o.part_id].get("stock"))
        non_stock.color = "FF8800"
        check(g.handle_http("ctjt", {"ctid": ["1"]}) == '"s",1', "tournament entry activated for save test")
        key = g.ct_issue_key()
        check(g.handle_http("ctct", {"k": [key], "bt": ["14.5"], "acid": ["2"]}).startswith('"s",1'),
              "qualifying entry accepted for save test")
        check(g.ct_run is not None and g.ct_run["acid"] == 2 and g.ct_run["bt"] == 14.5,
              f"tournament run populated: {g.ct_run}")

        mk = lambda **over: {k: [str(v)] for k, v in ({"un": "PersistRacer", "pw": "pass1234", "cpw": "pass1234",
                                                       "cid": "13", "c": "C62828", "wd": "1402"} | over).items() if v is not None}
        s_code, msg, acc2 = server.STORE.create_account(mk())
        check(s_code == 1 and acc2 is not None and acc2.money == 0 and acc2.lid == 100 and len(acc2.cars) == 1,
              f"second account created at $0 in Toreno: {s_code} {msg}")
        acc2.money, acc2.sc = 275, 42
        acc2.cars[0].extra["custom_gears"] = {"ratios": [2.9, 1.8, 1.25, 0.95, 0.75, 0.6], "final": 4.0,
                                              "source": "second account"}
        acc2.handle_http("ctjt", {"ctid": ["1"]})

        def snapshot_accounts() -> dict[str, dict]:
            return {str(st.aid): server._account_to_dict(st) for st in server.STORE.accounts}

        before = snapshot_accounts()
        check(server.save_game_state("test") is True and game_save.exists(), "save_game_state writes the slot")
        raw = json.loads(game_save.read_text(encoding="utf-8"))
        check(raw.get("version") == 1 and len(raw["accounts"]) == 2 and raw.get("next_account_number") == 3
              and raw.get("game_aid") == "1", f"save envelope: { {k: raw.get(k) for k in ('version','game_aid','next_account_number')} }")

        # Wipe in-memory state to a different fixture, then load the save back.
        server.GAME = server.GameState()
        server.STORE = server.AccountStore(seed=server.GAME)
        ok_load, load_msg = server.load_game_state(game_save)
        check(ok_load and len(server.STORE.accounts) == 2 and server.STORE.next_number == 3
              and server.GAME.aid == "1" and server.GAME.username == "Tester",
              f"load_game_state restores both accounts: {ok_load} {load_msg}")
        after = snapshot_accounts()
        check(after == before, "every saved account field round-trips exactly (money, points, SC, home, member, cars, parts, engines, impounded, gears, counters, tournament run, password)")
        g = server.GAME
        check(g.money == 25000 and g.points == 100 and g.sc == 5500 and g.lid == 500
              and g.location()["name"] == "Diamond Point" and g.member is False and g.dyno_pulls == 4,
              "loaded Tester wallet, SC, home and counters match")
        check(len(g.cars) == 4 and g.cars[0].extra["custom_gears"]["final"] == 4.1
              and g.car_gear_spec(g.cars[0])["final"] == 4.1,
              "custom gear sets survive save/load and still drive gear specs")
        check(g.engines[0].boost == 14 and g.engines[0].chip == 2 and g.engines[0].shift_rpm == 6400
              and g.engines_by_id.get(g.engines[0].aeid) is g.engines[0],
              "engine tuning fields and engines_by_id index survive save/load")
        check(77 in g.impounded and g.impounded[77][0].color == "ABCDEF"
              and any(o.color == "FF8800" for o in g.owned_parts),
              "impounded cars and painted/owned parts survive save/load")
        check(g.ct_run is not None and g.ct_run["ctid"] == 1 and g.ct_run["acid"] == 2
              and g.ct_key == key and g.ct_run["bt"] == 14.5,
              f"in-progress tournament entry, racer number and dial-in survive save/load: {g.ct_run} key={g.ct_key}")
        check(g.snapshot()["sc"] == 5500 and "sc=\"5500\"" in g.login_xml()
              and g.handle_http("getallcars", {}).count("<car ") == 4
              and g.engine_xml(g.cars[0]).startswith("<n2"),
              "loaded account still builds login XML, garage XML and engine XML")
        acc2_loaded = server.STORE.authenticate("PersistRacer", "pass1234")
        check(acc2_loaded is not None and acc2_loaded is not g and acc2_loaded.aid == "2"
              and acc2_loaded.created and acc2_loaded.money == 275 and acc2_loaded.sc == 42
              and acc2_loaded.cars[0].extra["custom_gears"]["final"] == 4.0
              and acc2_loaded.handle_http("ctjt", {"ctid": ["1"]}) == '"s",1',
              "created account and password survive save/load independently")

        # Auto-save through the game HTTP dispatch: read-only actions do not write, mutations do.
        disp = server.GameHTTPHandler._dispatch
        file_before = game_save.read_bytes()
        rg = disp(None, "getallcars", {})
        check("Scion tC" in rg and game_save.read_bytes() == file_before,
              "read-only HTTP action does not rewrite the save")
        rm = disp(None, "movelocation", {"lid": ["200"], "pt": ["m"]})
        saved_move = json.loads(game_save.read_text(encoding="utf-8"))
        t_after_move = next(a for a in saved_move["accounts"] if a["aid"] == "1")
        check('"s",2' in rm and t_after_move["lid"] == 200 and t_after_move["money"] == 24500
              and server.GAME.lid == 200 and server.GAME.money == 24500,
              f"HTTP mutation auto-saves immediately (Diamond Point -> Newburge cost $500): {rm[:60]} lid={t_after_move['lid']} money={t_after_move['money']}")

        # Auto-save through the Rivals socket command path (fake handled command mutates money).
        class FakeRivals:
            def handles(self, cmd: str) -> bool:
                return cmd == "PERSISTTEST"

            def on_command(self, cmd: str, fields: list[str]) -> None:
                sess.state.money += 7

        sess = object.__new__(server.MultiuserSession)
        sess.quiet_count = 0
        sess.guid = "MOCK-GUID-0001"
        sess.state = server.GAME
        sess.rivals = FakeRivals()
        sess.handle_app_record("PERSISTTEST\x1e1")
        saved_sock = json.loads(game_save.read_text(encoding="utf-8"))
        t_sock = next(a for a in saved_sock["accounts"] if a["aid"] == "1")
        check(t_sock["money"] == 24507, f"socket Rivals mutation auto-saves: money={t_sock['money']}")

        # Auto-save when a created account is registered through HTTP createaccount.
        rc = disp(None, "createaccount", mk(un="SavedNewbie", pw="secret99", cpw="secret99"))
        saved_new = json.loads(game_save.read_text(encoding="utf-8"))
        newbie = next((a for a in saved_new["accounts"] if a["username"] == "SavedNewbie"), None)
        check(rc.startswith('"s",1') and len(saved_new["accounts"]) == 3 and newbie is not None
              and newbie["money"] == 0 and newbie["lid"] == 100 and newbie["cars"][0]["model"] == 13,
              f"HTTP createaccount auto-saves the new $0 Toreno account: {rc[:50]} accounts={len(saved_new['accounts'])}")
    finally:
        server.GAME, server.STORE, server.SAVE_PATH = orig_game, orig_store, orig_save

    # Corrupt accounts save falls back in load_game_state callers: helper reports failure cleanly.
    bad_acc = tmp / "bad_accounts.json"
    bad_acc.write_text("{oops", encoding="utf-8")
    try:
        server.load_game_state(bad_acc)
        check(False, "corrupt accounts JSON should raise for main() to quarantine")
    except Exception:
        pass
finally:
    shutil.rmtree(tmp, ignore_errors=True)

if FAILS:
    print(f"PERSISTENCE FAILED: {len(FAILS)} check(s) failed")
    sys.exit(1)
print("PERSISTENCE OK: save slot round-trip/auto-save/auto-load/reset, fresh $0 Tester in Toreno, style economy, bot wallets + car buying + pink-slip garage counts")
