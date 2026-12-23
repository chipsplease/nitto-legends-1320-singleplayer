"""Offline checks for Milestone 34: simulated players choose and buy different cars.

Run:  python nitto1320/tools/test_carshop.py
Uses temporary save paths and a fake clock only; never touches work/saves/default.
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import carparts  # noqa: E402
import carshop  # noqa: E402
import garage  # noqa: E402
import playersim  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


dealer = {int(m["id"]): m for m in json.loads((ROOT / "mock" / "dealer.json").read_text(encoding="utf-8"))["models"]}
catalog = carparts.load_catalog(ROOT / "mock" / "parts.json")
models = carshop.cash_models(dealer)
by_mid = {int(m["id"]): m for m in models}

# ---------------------------------------------------------------- catalog
check(len(dealer) == 151 and len(models) == 107
      and all(int(m["price"]) > 0 and m["price"] == int(dealer[m["id"]].get("cash")) for m in models)
      and all(int(dealer[mid].get("cash", 0) or 0) <= 0 for mid in dealer if mid not in by_mid),
      f"bot car catalog offers every cash-priced dealer model ({len(models)} of {len(dealer)}) and no points/prize-only cars")
check(all(mid in by_mid for mid in (1, 3, 13, 47, 74, 106))
      and by_mid[74]["price"] == 4500 and by_mid[74]["name"] == "Honda CRX Si"
      and by_mid[1]["price"] == 9500 and by_mid[1]["name"] == "Acura Integra GSR",
      "dealer prices and names come straight from mock/dealer.json")
check(abs(carshop.estimate_stock_hp(3060, 7.8) - 161.0) < 2.0
      and abs(carshop.estimate_stock_hp(2600, 7.1) - 165.0) < 5.0
      and abs(carshop.estimate_stock_hp(2600, 7.6) - 144.0) < 5.0
      and by_mid[115]["price"] == 280000 and by_mid[115]["hp"] > by_mid[74]["hp"],
      "placeholder stock hp is calibrated to the starter cars and scales with dealer models")

# ---------------------------------------------------------------- basic purchase rule
tmp = Path(tempfile.mkdtemp(prefix="nitto_carshop_"))
try:
    clock0 = [4_000_000.0]
    sim0 = playersim.PlayerSim(save_path=tmp / "base.json", now_fn=lambda: clock0[0], buy_parts=False)
    base = copy.deepcopy(sim0.by_id[5003])  # ClutchCody, saver style, starter car
    # 1. A slow Cube (17.2 s) with $4,700 can afford the $4,500 CRX and keep the $200 reserve.
    slow = copy.deepcopy(base)
    cube = by_mid[106]
    slow.update({"id": 5999, "name": "CubeTester", "style": "saver", "wallet": 4700, "cars_owned": 1,
                 "model": 106, "model_name": cube["name"], "color": "C62828",
                 "stock_weight": cube["weight"], "stock_hp": cube["hp"], "parts_fitted": [], "parts_spare": []})
    carparts.apply_stats_to_racer(slow, catalog)
    slow_et = float(slow["et"])
    before_slow = copy.deepcopy(slow)
    purchases = carshop.shop_for_cars([slow], dealer, catalog, cycle=7, now=1234.0)
    check(len(purchases) == 1 and slow["model"] == 74 and slow["model_name"] == "Honda CRX Si"
          and slow["wallet"] == 200 and slow["cars_owned"] == 2
          and purchases[0]["from_model"] == 106 and purchases[0]["to_model"] == 74 and purchases[0]["price"] == 4500
          and float(slow["et"]) < slow_et and purchases[0]["et_after"] < purchases[0]["et_before"]
          and slow["color"] in by_mid[74]["swatches"] and slow["color"] != before_slow["color"]
          and float(slow["stock_weight"]) == by_mid[74]["weight"]
          and float(slow["stock_hp"]) == by_mid[74]["hp"],
          f"a bot with $100 above reserve buys the cheaper of its liked cars, keeps $200 and keeps its old car as spare: {purchases} racer={ {k: slow.get(k) for k in ('model','model_name','wallet','cars_owned','color','et','stock_weight','stock_hp')} }")
    gar = slow.get("garage") or []
    check(len(gar) == 1 and int(gar[0].get("slot", 0)) == 1 and int(gar[0].get("car_id", 0)) == garage.spare_car_id(5999, 1)
          and int(gar[0].get("model", 0)) == 106 and gar[0].get("model_name") == cube["name"]
          and gar[0].get("color") == before_slow["color"] and gar[0]["car_id"] != int(slow["car_id"]),
          f"the old Cube is archived as one spare car record (old model/name/colour, unique spare id) while the CRX becomes the main car: {gar}")
    # 2. One dollar short of price + reserve: no purchase, no changes.
    tight = copy.deepcopy(before_slow)
    tight["wallet"] = 4699
    snap_tight = copy.deepcopy(tight)
    check(carshop.choose_car(tight, models, catalog) is None and carshop.shop_for_cars([tight], dealer, catalog) == []
          and tight == snap_tight,
          "price + $200 reserve is enforced: $4,699 cannot buy the $4,500 car and nothing is changed")
    # 3. A tC with $9,000 cannot afford any quicker car + reserve above the $7,000 Sentra.
    tc = copy.deepcopy(base)
    tc.update({"id": 5998, "name": "TcTester", "style": "hustler", "wallet": 9000, "cars_owned": 1,
               "model": 13, "model_name": "Scion tC", "color": "F9A825",
               "stock_weight": by_mid[13]["weight"], "stock_hp": by_mid[13]["hp"], "parts_fitted": [], "parts_spare": []})
    carparts.apply_stats_to_racer(tc, catalog)
    tc_et = float(tc["et"])
    tc_buy = carshop.shop_for_cars([tc], dealer, catalog, cycle=8, now=2000.0)
    check(len(tc_buy) == 1 and tc["model"] == 47 and tc["model_name"] == "Nissan Sentra SE-R"
          and tc["wallet"] == 2000 and tc["cars_owned"] == 2 and float(tc["et"]) < tc_et
          and tc_buy[0]["price"] == 7000 and tc["color"] in by_mid[47]["swatches"],
          f"a tC with $9,000 chooses the quicker $7,000 Sentra SE-R it can afford, leaving $2,000: {tc_buy}")
    # 4. Current model is never bought again and a slower/equal car is never chosen.
    same = copy.deepcopy(base)
    same.update({"id": 5997, "style": "high_roller", "wallet": 999_999,
                 "model": 13, "model_name": "Scion tC", "stock_weight": by_mid[13]["weight"],
                 "stock_hp": by_mid[13]["hp"], "parts_fitted": [], "parts_spare": []})
    carparts.apply_stats_to_racer(same, catalog)
    same_buy = carshop.choose_car(same, models, catalog)
    check(same_buy is not None and int(same_buy["model"]["id"]) != 13
          and float(same_buy["stats"]["et"]) < float(same["et"]) - 0.049,
          f"even a very rich bot only picks a different, genuinely quicker model: {same_buy and same_buy['model']['name']}")
    # 5. Fitted parts follow the owner to the new car and stay effective.
    tuned = copy.deepcopy(base)
    tuned.update({"id": 5996, "style": "grinder", "wallet": 12000, "cars_owned": 1,
                  "model": 13, "model_name": "Scion tC", "color": "F9A825",
                  "stock_weight": by_mid[13]["weight"], "stock_hp": by_mid[13]["hp"],
                  "parts_fitted": carparts.normalize_fitted([{"part_id": 8101}], catalog),
                  "parts_spare": []})
    carparts.apply_stats_to_racer(tuned, catalog)
    tuned_et, tuned_hp = float(tuned["et"]), float(tuned["hp"])
    tuned_buy = carshop.shop_for_cars([tuned], dealer, catalog, cycle=9, now=2200.0)
    check(len(tuned_buy) == 1 and tuned["model"] != 13 and any(int(p.get("part_id", 0)) == 8101 for p in tuned["parts_fitted"])
          and float(tuned["et"]) < tuned_et and float(tuned["hp"]) >= tuned_hp and tuned["wallet"] == 12000 - int(tuned_buy[0]["price"]),
          f"fitted parts follow the bot to its new car and it stays quicker: {tuned_buy} parts={[p.get('name') for p in tuned['parts_fitted']]}")
    # 6. Many bots with the same budget choose several different cars (personal taste, deterministic).
    budget_bots = []
    for i in range(16):
        r = copy.deepcopy(base)
        r.update({"id": 6000 + i, "name": "Shopper%d" % i, "style": ["grinder", "hustler", "saver", "high_roller"][i % 4],
                  "wallet": 15000, "cars_owned": 1, "model": 13, "model_name": "Scion tC",
                  "stock_weight": by_mid[13]["weight"], "stock_hp": by_mid[13]["hp"],
                  "parts_fitted": [], "parts_spare": [], "color": "F9A825"})
        carparts.apply_stats_to_racer(r, catalog)
        budget_bots.append(r)
    copies_a = copy.deepcopy(budget_bots)
    copies_b = copy.deepcopy(budget_bots)
    buys_a = carshop.shop_for_cars(copies_a, dealer, catalog, cycle=10, now=3000.0)
    buys_b = carshop.shop_for_cars(copies_b, dealer, catalog, cycle=10, now=3000.0)
    picks_a = [(p["id"], p["to_model"], p["price"]) for p in buys_a]
    picks_b = [(p["id"], p["to_model"], p["price"]) for p in buys_b]
    distinct = sorted({p["to_model"] for p in buys_a})
    check(len(buys_a) >= 10 and picks_a == picks_b and len(distinct) >= 4
          and all(p["price"] <= 14800 and p["et_after"] < p["et_before"] for p in buys_a)
          and all(copies_a[i]["wallet"] >= 200 for i in range(len(copies_a))),
          f"16 identical tC bots with $15,000 pick {len(distinct)} different cars deterministically: {[(p['name'], p['to_name'], p['price']) for p in buys_a[:8]]}")
    # 7. Taste is stable and differs between bots.
    t1 = carshop.taste_for(5001, models)
    t1b = carshop.taste_for(5001, models)
    t_other = carshop.taste_for(5002, models)
    check(t1 == t1b and (t1["makes"] != t_other["makes"] or t1["bodies"] != t_other["bodies"] or t1["drive"] != t_other["drive"]),
          f"each bot has a stable personal taste that differs across bots: {t1} vs {t_other}")

    # ---------------------------------------------------------------- PlayerSim boundary integration
    clock = [5_000_000.0]
    sim_file = tmp / "playersim_cars.json"
    sim = playersim.PlayerSim(save_path=sim_file, now_fn=lambda: clock[0], buy_parts=False)
    with sim.lock:
        sim.bot_race_at = clock[0] + 10_000_000.0
    # Only two bots have money and a Rivals activity (no tournament payout) so they shop first;
    # everyone else stays at $0 and cannot afford a car this cycle.
    a_id, b_id = 5002, 5004
    with sim.lock:
        for rid, r in sim.by_id.items():
            r["wallet"] = 0
            sim.ledger["baseline"][str(rid)] = "0"
        sim.by_id[a_id]["wallet"] = 9000
        sim.by_id[b_id]["wallet"] = 12000
        sim.ledger["baseline"][str(a_id)] = "9000"
        sim.ledger["baseline"][str(b_id)] = "12000"
        sim.activities[a_id] = "rivals"
        sim.activities[b_id] = "rivals"
    expected_a = carshop.choose_car(copy.deepcopy(sim.by_id[a_id]), models, catalog)
    expected_b = carshop.choose_car(copy.deepcopy(sim.by_id[b_id]), models, catalog)
    check(expected_a is not None and expected_b is not None and expected_a["model"]["id"] != expected_b["model"]["id"],
          f"rig: the two funded bots want two different cars: {expected_a and expected_a['model']['name']} vs {expected_b and expected_b['model']['name']}")
    a_old = (sim.by_id[a_id]["model"], float(sim.by_id[a_id]["et"]), str(sim.by_id[a_id]["model_name"]))
    b_old = (sim.by_id[b_id]["model"], float(sim.by_id[b_id]["et"]), str(sim.by_id[b_id]["model_name"]))
    clock[0] += 360.0
    check(sim.tick() is True and sim.economy_cycle == 1, "car-shopping rig completes the first 6-minute cycle")

    # Recompute exact boundary outcome: buy chosen car, then (if still in Toreno and >= $500) move up.
    ex = {}
    for rid, wallet0, choice in ((a_id, 9000, expected_a), (b_id, 12000, expected_b)):
        w = wallet0 - int(choice["model"]["price"])
        loc = 100
        if w >= 500:
            w -= 500
            loc = 200
        ex[rid] = (w, int(choice["model"]["id"]), str(choice["model"]["name"]), 2, loc, int(choice["model"]["price"]))
    for rid, old in ((a_id, a_old), (b_id, b_old)):
        r = sim.by_id[rid]
        ew, emid, ename, eowned, eloc, eprice = ex[rid]
        check(int(r["model"]) == emid and r["model_name"] == ename and int(r["wallet"]) == ew
              and int(r["cars_owned"]) == eowned and int(r["location_id"]) == eloc
              and emid != old[0] and float(r["et"]) < old[1] and r["color"] in by_mid[emid]["swatches"],
              f"boundary car shopping buys the bot's chosen {ename} (${eprice}) from its old {old[2]}, then handles the home move: racer={ {k: r.get(k) for k in ('name','model','model_name','wallet','cars_owned','location_id','et')} } expected={ex[rid]}")
    snap = sim.dashboard()
    byv = {v["id"]: v for v in snap["racers"]}
    va, vb = byv[a_id], byv[b_id]
    check(va["cars_bought"] == 1 and vb["cars_bought"] == 1 and va["cars_owned"] == 2 and vb["cars_owned"] == 2
          and va["breakdown"]["car_purchase"]["total"] == -ex[a_id][5]
          and vb["breakdown"]["car_purchase"]["total"] == -ex[b_id][5]
          and snap["totals"]["cars_bought"] == 2
          and snap["totals"]["category_totals"]["car_purchase"] == -(ex[a_id][5] + ex[b_id][5])
          and all(v["profit"] == v["ledger_profit"] for v in snap["racers"]),
          f"car purchases are booked as car_purchase ledger rows, count in dashboard totals and every ledger balances: {va['name']} -{ex[a_id][5]} {vb['name']} -{ex[b_id][5]} totals cars={snap['totals']['cars_bought']}")
    car_events = [e for e in sim.ledger.get("recent", []) if e.get("kind") == "car_purchase"]
    check(any(("Bought a %s" % ex[a_id][2]) in str(e.get("note")) and "new race car" in str(e.get("note"))
              and ("kept the %s as a spare" % a_old[2]) in str(e.get("note")) for e in car_events)
          and any(("Bought a %s" % ex[b_id][2]) in str(e.get("note")) for e in car_events),
          f"each car-purchase ledger note names the new car, its cash price role and the old car kept as a spare: {[e.get('note') for e in car_events][:4]}")

    # Auto-save reload keeps the new cars, spares, stats, colours and ledger.
    clock[0] += 10.0
    sim_reload = playersim.PlayerSim(save_path=sim_file, now_fn=lambda: clock[0], buy_parts=False)
    check(sim_reload.loaded_from_save
          and all((int(sim_reload.by_id[rid]["model"]), sim_reload.by_id[rid]["model_name"], int(sim_reload.by_id[rid]["wallet"]),
                   int(sim_reload.by_id[rid]["cars_owned"]), sim_reload.by_id[rid]["color"]) ==
                  (ex[rid][1], ex[rid][2], ex[rid][0], ex[rid][3], sim.by_id[rid]["color"]) for rid in (a_id, b_id))
          and all(abs(float(sim_reload.by_id[rid]["et"]) - float(sim.by_id[rid]["et"])) < 1e-6 for rid in (a_id, b_id))
          and sim_reload.dashboard()["totals"]["cars_bought"] == 2,
          "auto-save and reload keep the chosen car model, colour, spare car count, stats and car-purchase ledger rows")
    check(all(len(sim_reload.by_id[rid].get("garage") or []) == 1
              and int(sim_reload.by_id[rid]["garage"][0]["model"]) == old[0]
              and sim_reload.by_id[rid]["garage"][0]["model_name"] == old[2]
              and int(sim_reload.by_id[rid]["garage"][0]["car_id"]) == garage.spare_car_id(rid, 1)
              for rid, old in ((a_id, a_old), (b_id, b_old))),
          "auto-save and reload also keep each bot's spare-old-car garage record with the correct old model and spare id")
    check(all(len(garage.view_cars(sim_reload.by_id[rid], dealer)) == 2
              and [g["model"] for g in garage.view_cars(sim_reload.by_id[rid], dealer)] == [int(sim_reload.by_id[rid]["model"]), old[0]]
              for rid, old in ((a_id, a_old), (b_id, b_old))),
          "profile Garage view shows the new main car first and the old spare second for both buyers")

    # Legacy saves only had cars_owned: strip the new garage field and reload; the
    # spare cars are rebuilt from the car_purchase ledger notes and saved again.
    legacy_file = tmp / "legacy_garage.json"
    legacy = json.loads(sim_file.read_text(encoding="utf-8"))
    for raw_racer in legacy["config"]["racers"]:
        raw_racer.pop("garage", None)
    legacy_file.write_text(json.dumps(legacy), encoding="utf-8")
    legacy_sim = playersim.PlayerSim(save_path=legacy_file, now_fn=lambda: clock[0], buy_parts=False)
    check(legacy_sim.loaded_from_save
          and all(len(legacy_sim.by_id[rid].get("garage") or []) == 1
                  and int(legacy_sim.by_id[rid]["garage"][0]["model"]) == old[0]
                  and legacy_sim.by_id[rid]["garage"][0]["model_name"] == old[2]
                  for rid, old in ((a_id, a_old), (b_id, b_old))),
          "a legacy save with cars_owned but no garage backfills old spare cars from its car_purchase ledger notes on load")
    legacy_saved = json.loads(legacy_file.read_text(encoding="utf-8"))
    check(all(len(next(r for r in legacy_saved["config"]["racers"] if int(r["id"]) == rid).get("garage") or []) == 1
              for rid in (a_id, b_id)),
          "the backfilled garage records are written back to the legacy save file")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

if FAILS:
    print(f"CAR SHOP FAILED: {len(FAILS)} check(s) failed")
    sys.exit(1)
print("CAR SHOP OK: cash dealer catalog, personal taste, reserve, full cash price, old car kept as spare, fitted parts follow, stats/ledger/dashboard/save integration")
