"""Offline checks for the simulated-players ledger, homes, W-L records and dashboard.

Run:  python nitto1320/tools/test_dashboard.py

Uses temporary save files, a fake clock and ephemeral localhost ports only; never
touches work/saves/default or the live stack.
"""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import carshop  # noqa: E402
import dashboard  # noqa: E402
import economy  # noqa: E402
import ledger  # noqa: E402
import playersim  # noqa: E402
import tournamentsim  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def http_get(url: str):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read().decode("utf-8")


def http_json(url: str):
    code, _ctype, text = http_get(url)
    try:
        return code, json.loads(text)
    except Exception:
        return code, {"raw": text[:200]}


def http_post_json(url: str, payload):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


tmp = Path(tempfile.mkdtemp(prefix="nitto_dashboard_"))
try:
    world = ROOT / "mock" / "world.json"
    locations = ledger.load_locations(world)
    ladder_expected = [
        (100, "Toreno", 0, 0, 1), (200, "Newburge", 500, 50, 3), (300, "Creekside", 15000, 500, 7),
        (400, "Vista Heights", 50000, 2000, 15), (500, "Diamond Point", 500000, 10000, 100),
    ]
    check([(l["id"], l["name"], l["move_fee_cash"], l["weekly_rent"], l["parking_spaces"]) for l in locations]
          == ladder_expected,
          f"homes ladder from mock/world.json keeps the original names, cash fees, rents and spaces: {[(l['id'], l['name'], l['move_fee_cash'], l['weekly_rent'], l['parking_spaces']) for l in locations]}")
    check(locations[-1]["rent_source"] == "original announcement"
          and all(loc["rent_source"] == "mock placeholder" for loc in locations[1:4])
          and locations[0]["weekly_rent"] == 0 and ledger.RENT_PERIOD_SECONDS == 7 * 86400,
          "rent provenance: Diamond Point $10,000 from the original announcement, other rents labelled mock placeholders, rent period 7 real days")

    # ------------------------------------------------------------ economy.buy_locations
    now0 = 1_700_000_000.0

    def rc(rid: int, wallet: int, loc: int = 100) -> dict:
        return {"id": rid, "name": f"Bot{rid}", "style": "hustler", "wallet": wallet, "cars_owned": 1, "location_id": loc}

    buyers = [rc(1, 499), rc(2, 500), rc(3, 14999, 200), rc(4, 15000, 200), rc(5, 600000),
              rc(6, 100000, 500), rc(7, 0)]
    moved = economy.buy_locations(buyers, locations, now0)
    check([(m["id"], m["from_id"], m["to_id"], m["price"]) for m in moved]
          == [(2, 100, 200, 500), (4, 200, 300, 15000), (5, 100, 200, 500)],
          f"one trade-up step per call: only bots whose wallet covers the next cash fee move: {[(m['id'], m['from_name'], m['to_name'], m['price']) for m in moved]}")
    check((buyers[0]["wallet"], buyers[0]["location_id"]) == (499, 100)
          and (buyers[1]["wallet"], buyers[1]["location_id"], buyers[1]["location_since"]) == (0, 200, now0)
          and (buyers[2]["wallet"], buyers[2]["location_id"]) == (14999, 200)
          and (buyers[3]["wallet"], buyers[3]["location_id"]) == (0, 300)
          and (buyers[4]["wallet"], buyers[4]["location_id"]) == (599500, 200)
          and (buyers[5]["wallet"], buyers[5]["location_id"]) == (100000, 500),
          f"homes: spend down to zero, no income paid, top of the ladder never buys again: {[(b['id'], b['wallet'], b['location_id']) for b in buyers]}")
    moved2 = economy.buy_locations([buyers[4]], locations, now0 + 1.0)
    check(len(moved2) == 1 and moved2[0]["to_id"] == 300 and buyers[4]["wallet"] == 584500,
          f"the same bot moves up another step on the next boundary: {moved2} wallet={buyers[4]['wallet']}")
    moved_deep = economy.buy_locations([rc(8, 600000)], locations, now0)
    check(len(moved_deep) == 1 and moved_deep[0]["to_id"] == 200 and moved_deep[0]["price"] == 500,
          f"even a bot with $600,000 buys only Newburge in one cycle boundary: {moved_deep}")

    # ------------------------------------------------------------ ledger unit checks
    racers_u = [rc(1, 500), rc(2, 500)]
    start = 1_700_000_000.0
    led = ledger.new(racers_u, start)
    check(led["started_at"] == start and led["rent_next_at"] == start + 7 * 86400
          and led["baseline"] == {"1": 500, "2": 500}
          and all(led["bots"][k]["wins"] == 0 and led["bots"][k]["losses"] == 0 for k in ("1", "2")),
          f"fresh ledger snapshots opening wallets and sets the first rent 7 real days out: {led['baseline']} due={led['rent_next_at'] - start}")
    led_rec = ledger.new([rc(5, 100)], start)
    ev1 = ledger.record(led_rec, 5, "location_purchase", -100, start + 1, cycle=1, note="Moved to Newburge")
    ev_zero = ledger.record(led_rec, 5, "race_win", 0, start + 2, cycle=1, note="zero ignored")
    check(ev1 and ev1["seq"] == 1 and ev1["amount"] == -100 and ev_zero is None and led_rec["event_seq"] == 1
          and len(led_rec["recent"]) == 1,
          f"ledger records signed movements and ignores zero amounts: {ev1} {ev_zero}")
    try:
        ledger.record(led_rec, 5, "pizza", -10, start + 3)
        check(False, "unknown ledger kind should raise ValueError")
    except ValueError:
        pass
    # Bot-vs-bot race: W/L, streak, best streaks, race history and both money legs.
    racers_u[0]["wallet"] += 100
    racers_u[1]["wallet"] -= 100
    ledger.record_bot_race(led, 1, start + 10, 4, racers_u[0], racers_u[1], 100, sc_stake=3)
    racers_u[0]["wallet"] += 100
    racers_u[1]["wallet"] -= 100
    ledger.record_bot_race(led, 2, start + 20, 4, racers_u[0], racers_u[1], 100, sc_stake=3)
    racers_u[1]["wallet"] += 100
    racers_u[0]["wallet"] -= 100
    ledger.record_bot_race(led, 3, start + 30, 4, racers_u[1], racers_u[0], 100, sc_stake=3)
    f1 = ledger.bot_financials(led, racers_u[0])
    f2 = ledger.bot_financials(led, racers_u[1])
    check((f1["wins"], f1["losses"], f1["streak"], f1["best_win_streak"], f1["worst_loss_streak"]) == (2, 1, -1, 2, -1)
          and (f2["wins"], f2["losses"], f2["streak"], f2["best_win_streak"], f2["worst_loss_streak"]) == (1, 2, 1, 1, -2),
          f"W-L and streaks: Bot1 2-1 after W,W,L (current L1, best W2); Bot2 1-2 (current W1, worst L2): {f1['wins']}-{f1['losses']} streak {f1['streak']} / {f2['wins']}-{f2['losses']} streak {f2['streak']}")
    check(f1["wins"] + f1["losses"] == 3 and f2["wins"] + f2["losses"] == 3 and led["races_total"] == 3
          and len(led["races"]) == 3 and led["races"][-1]["winner_id"] == 2 and led["races"][-1]["stake"] == 100
          and led["races"][-1]["winner_name"] == "Bot2" and led["races"][-1]["loser_name"] == "Bot1",
          f"race history stores winner, loser, stake and cycle newest-last: {led['races'][-1]}")
    check(f1["wallet"] == 600 and f1["opening_wallet"] == 500 and f1["profit"] == 100 and f1["ledger_profit"] == 100
          and f1["income"] == 200 and f1["spending"] == 100
          and f1["breakdown"]["race_win"] == {"label": "Race winnings (bot races)", "short": "Race win", "group": "income", "count": 2, "total": 200}
          and f2["profit"] == -100 and f2["ledger_profit"] == -100 and f2["spending"] == 200,
          f"ledger money legs: winner +$100 net (2 wins, 1 loss), loser -$100 (1 win, 2 losses): {f1['income']}/{f1['spending']} {f2['income']}/{f2['spending']}")
    # Signed tournament payouts, a negative high-roller cycle, other kinds.
    a, b = rc(3, 1000), rc(4, 1000)
    led2 = ledger.new([a, b], start)
    ledger.record(led2, 3, "tournament", 300, start + 1, 1, "Amateur tournament, cycle 1")
    ledger.record(led2, 3, "tournament", -200, start + 361, 2, "Amateur tournament, cycle 2")
    ledger.record(led2, 4, "tournament", -200, start + 1, 1, "Amateur tournament, cycle 1")
    a["wallet"] += 100
    b["wallet"] = max(0, b["wallet"] - 200)
    fa, fb = ledger.bot_financials(led2, a), ledger.bot_financials(led2, b)
    check(fa["income"] == 100 and fa["spending"] == 0 and fa["profit"] == 100 == fa["ledger_profit"]
          and fb["income"] == 0 and fb["spending"] == 200 and fb["profit"] == -200 == fb["ledger_profit"],
          f"signed tournament net: +300 and -200 count as +$100 income; a -$200 high-roller cycle is $200 spending: a={fa['income']}/{fa['spending']} b={fb['income']}/{fb['spending']}")

    # Tournament breakdown (Milestone 30): permanent per-event stats, including zero-prize brackets.
    led_t = ledger.new([rc(20, 0), rc(21, 0)], start)
    ledger.record_tournament(led_t, 20, {"ctid": 2, "name": "Sport Challenge", "difficulty": 400, "rounds": 5,
                                         "rounds_won": 5, "champion": True, "prize": 1200},
                             cycle=4, cfg=tournamentsim.DEFAULT_EVENTS[2])
    ledger.record_tournament(led_t, 21, {"ctid": 2, "name": "Sport Challenge", "difficulty": 400, "rounds": 5,
                                         "rounds_won": 0, "champion": False, "prize": 0}, cycle=4)
    ledger.record_tournament(led_t, 20, {"ctid": 3, "name": "Pro Challenge", "difficulty": 100, "rounds": 5,
                                         "rounds_won": 2, "champion": False, "prize": 300}, cycle=5)
    sport_t, pro_t = led_t["tournaments"]["2"], led_t["tournaments"]["3"]
    check(sport_t["entries"] == 2 and sport_t["paid_entries"] == 1 and sport_t["titles"] == 1
          and sport_t["round_wins"] == 5 and sport_t["round_losses"] == 1 and sport_t["payout_total"] == 1200
          and sport_t["round_prize"] == 80 and sport_t["first_prize"] == 800 and sport_t["stack_first_prize"] is True
          and sport_t["first_cycle"] == 4 and sport_t["last_cycle"] == 4
          and pro_t["entries"] == 1 and pro_t["paid_entries"] == 1 and pro_t["titles"] == 0
          and pro_t["round_wins"] == 2 and pro_t["round_losses"] == 1 and pro_t["payout_total"] == 300
          and pro_t["first_cycle"] == 5 and pro_t["last_cycle"] == 5,
          f"record_tournament keeps brackets/titles/rounds/payouts including a zero-prize exit: sport={sport_t} pro={pro_t}")
    # One-time backfill from retained times + paid recent events; a second load must not double count.
    old_t = ledger.new([rc(30, 1000), rc(31, 1000)], start)
    old_t.pop("tournaments", None)
    old_t["recent"] = [
        {"seq": 1, "cycle": 2, "bot_id": 30, "kind": "tournament", "amount": 80,
         "note": "Sport Challenge, cycle 2: 1 round win(s)"},
    ]
    old_t["times"] = [
        {"seq": 101, "cycle": 2, "bot_id": 30, "source": "tournament", "note": "Sport Challenge, cycle 2: 1 round win(s)"},
        {"seq": 102, "cycle": 2, "bot_id": 31, "source": "tournament", "note": "Amateur Challenge, cycle 2: 0 round win(s)"},
        {"seq": 103, "cycle": 1, "bot_id": 31, "source": "tournament", "note": "Amateur Challenge, cycle 1: 3 round win(s)"},
        {"seq": 104, "cycle": 2, "bot_id": 31, "source": "rivals", "note": "not a tournament"},
    ]
    old_t, changed_t = ledger.ensure_racers(old_t, [rc(30, 1000), rc(31, 1000)], start)
    mig_a, mig_s = old_t["tournaments"]["1"], old_t["tournaments"]["2"]
    check(changed_t and mig_a["entries"] == 2 and mig_a["paid_entries"] == 1 and mig_a["titles"] == 0
          and mig_a["round_wins"] == 3 and mig_a["round_losses"] == 2 and mig_a["payout_total"] == 300
          and mig_a["first_cycle"] == 1 and mig_a["last_cycle"] == 2
          and mig_s["entries"] == 1 and mig_s["paid_entries"] == 1 and mig_s["titles"] == 0
          and mig_s["round_wins"] == 1 and mig_s["round_losses"] == 1 and mig_s["payout_total"] == 80,
          f"old ledger backfill recovers zero-prize slips + older paid events without double counting: amateur={mig_a} sport={mig_s}")
    snap_t = ledger.snapshot(old_t, [rc(30, 1000), rc(31, 1000)], locations, generated_at=start)
    tt_t = snap_t["totals"]["tournaments"]
    check(tt_t["entries"] == 3 and tt_t["paid_entries"] == 2 and tt_t["payout_total"] == 380
          and tt_t["round_wins"] == 4 and tt_t["round_losses"] == 3 and tt_t["rounds_played"] == 7
          and [e["name"] for e in tt_t["events"]][:3] == ["Amateur Challenge", "Sport Challenge", "Pro Challenge"]
          and tt_t["events"][0]["entries"] == 2 and tt_t["events"][1]["entries"] == 1 and tt_t["events"][2]["entries"] == 0,
          f"snapshot exposes event breakdown with zero-row Pro and aggregate rates: { {k: tt_t[k] for k in ('entries', 'paid_entries', 'payout_total', 'first_cycle', 'last_cycle')} }")
    old_t_copy = copy.deepcopy(old_t)
    old_t2, changed_t2 = ledger.ensure_racers(old_t_copy, [rc(30, 1000), rc(31, 1000)], start)
    check(changed_t2 is False and old_t2["tournaments"] == old_t["tournaments"],
          "reloading an already-migrated tournament breakdown does not add the same brackets again")
    # Caps: totals stay complete while the recent feeds stay bounded.
    big = [rc(10, 100000), rc(11, 100000)]
    led3 = ledger.new(big, start)
    for i in range(1, 261):
        w, l = (big[0], big[1]) if i % 2 else (big[1], big[0])
        w["wallet"] += 25
        l["wallet"] -= 25
        ledger.record_bot_race(led3, i, start + i, 5, w, l, 25)
    check(len(led3["races"]) == ledger.MAX_RACE_HISTORY and ledger.MAX_RACE_HISTORY == 200
          and len(led3["recent"]) == ledger.MAX_RECENT_EVENTS and ledger.MAX_RECENT_EVENTS == 400
          and led3["races_total"] == 260 and led3["races"][-1]["seq"] == 260
          and led3["bots"]["10"]["wins"] + led3["bots"]["10"]["losses"] == 260
          and led3["bots"]["11"]["wins"] + led3["bots"]["11"]["losses"] == 260
          and all(v["profit"] == v["ledger_profit"] and v["profit"] == 0 for v in (ledger.bot_financials(led3, r) for r in big)),
          f"full history in totals (260 races, 200 kept for the feed, 400 money entries max) while each bot is back to even: races={led3['races_total']} kept={len(led3['races'])} recent={len(led3['recent'])}")

    # ------------------------------------------------------------ rent unit checks
    renters = [rc(1, 75, 200), rc(2, 100, 300), rc(3, 500, 100), rc(4, 0, 500), rc(5, 20000, 400)]
    ledr = ledger.new(renters, start)
    due = start + 7 * 86400
    check(ledger.charge_rent(ledr, renters, locations, due - 1) == []
          and all(r["wallet"] == w for r, w in zip(renters, (75, 100, 500, 0, 20000))),
          "no rent is charged before 7 real days have elapsed")
    ch = ledger.charge_rent(ledr, renters, locations, due, cycle=7)
    check([(c["id"], c["rent"], c["paid"]) for c in ch] == [(1, 50, 50), (2, 500, 100), (5, 2000, 2000)]
          and [r["wallet"] for r in renters] == [25, 0, 500, 0, 18000]
          and ledr["rent_next_at"] == due + 7 * 86400,
          f"first rent charge at day 7: Newburge $50, Creekside takes the last $100 (no debt), Toreno free, broke Diamond pays nothing, Vista $2,000; next due +7 days: {ch} wallets={[r['wallet'] for r in renters]}")
    fr = ledger.bot_financials(ledr, renters[0])
    check(fr["breakdown"]["rent"]["count"] == 1 and fr["breakdown"]["rent"]["total"] == -50 and fr["spending"] == 50
          and fr["profit"] == -50 == fr["ledger_profit"]
          and "rent" not in ledger.bot_financials(ledr, renters[2])["breakdown"]
          and ledger.bot_financials(ledr, renters[3])["spending"] == 0,
          f"rent is booked as spending (Toreno and a broke bot are not charged): {fr['breakdown']}")
    ch2 = ledger.charge_rent(ledr, renters, locations, due + 7 * 86400, cycle=7 * 4)
    f1r = ledger.bot_financials(ledr, renters[0])
    check([(c["id"], c["paid"]) for c in ch2] == [(1, 25), (5, 2000)]
          and renters[0]["wallet"] == 0 and f1r["breakdown"]["rent"] == {"label": "Rent paid", "short": "Rent", "group": "cost", "count": 2, "total": -75}
          and f1r["profit"] == -75 == f1r["ledger_profit"] and ledr["rent_next_at"] == due + 14 * 86400,
          f"second weekly charge takes the remaining $25 (total $75 paid, never below $0): charges={ch2} rent={f1r['breakdown'].get('rent')}")

    # ------------------------------------------------------------ PlayerSim: live dashboard, races, W-L, match, grant
    clock = [1_700_000_000.0]
    sim_file = tmp / "playersim_live.json"
    sim = playersim.PlayerSim(save_path=sim_file, now_fn=lambda: clock[0])
    snap0 = sim.dashboard()
    t0 = snap0["totals"]
    seed_total = sum(int(r["wallet"]) for r in sim.racers)
    fresh_ok = (snap0["ok"] is True and snap0["source"] == "live" and snap0["sim_online"] is True
                and len(snap0["racers"]) == 100 and snap0["ledger"]["started_at"] == clock[0]
                and snap0["ledger"]["rent_next_at"] == clock[0] + 7 * 86400
                and t0["wallet_total"] == seed_total == t0["opening_total"]
                and t0["profit_total"] == 0 and t0["ledger_profit_total"] == 0
                and t0["income_total"] == 0 and t0["spending_total"] == 0
                and t0["homes_bought"] == 0 and t0["cars_bought"] == 0
                and t0["race_wins_total"] == 0 and t0["race_losses_total"] == 0
                and snap0["ledger"]["races_total"] == 0 and snap0["ledger"]["next_rent_in"] > 6 * 86400
                and all(v["location_id"] == 100 and v["location_name"] == "Toreno" and v["profit"] == 0
                        and v["ledger_profit"] == 0 and v["wins"] == 0 and v["losses"] == 0 and v["streak"] == 0
                        and v["next_location"]["name"] == "Newburge" and v["next_location"]["move_fee_cash"] == 500
                        for v in snap0["racers"]))
    tt0 = t0.get("tournaments") or {}
    check([e["name"] for e in tt0.get("events", [])][:3] == ["Amateur Challenge", "Sport Challenge", "Pro Challenge"]
          and tt0.get("entries") == 0 and tt0.get("payout_total") == 0 and tt0.get("events")[0]["entries"] == 0,
          f"fresh dashboard includes the three tournament events with zero stats: {tt0.get('events')}")
    check(fresh_ok,
          f"fresh dashboard snapshot: 100 bots in Toreno, opening balances = wallets = ${seed_total}, zero profit, zero W-L, ledger starts now, rent due in 7 days: { {k: t0[k] for k in ('wallet_total', 'opening_total', 'profit_total', 'ledger_profit_total', 'homes_bought')} }")
    check([ (l["name"], l["bots"]) for l in snap0["locations"] ] == [("Toreno", 100), ("Newburge", 0), ("Creekside", 0), ("Vista Heights", 0), ("Diamond Point", 0)]
          and [l["id"] for l in snap0["locations"]] == [100, 200, 300, 400, 500],
          f"locations card starts with all 100 bots in Toreno: {[(l['name'], l['bots']) for l in snap0['locations']]}")

    # One bot race settled in cycle 4's lobby: W/L, streaks, money legs, recent feeds.
    # Test rig: fund the Strip regulars ($1,000 each, opening balance lifted the same way)
    # so the pinned cycle-4 roll puts 9 bots in the lobby; real rookies start at $0.
    with sim.lock:
        for rid in economy.STRIP_REGULAR_IDS:
            sim.by_id[rid]["wallet"] = 1000
            sim.ledger["baseline"][str(rid)] = 1000
        sim.economy_cycle = 3           # current cycle 4: 9-bot lobby
        sim.bot_race_at = clock[0] + 1.0
    clock[0] += 1.1
    check(sim.tick() is True and sim.bot_race_seq == 1, "rig: bot race #1 settles")
    ev = sim.bot_race_event(0)["event"]
    wid, lid = int(ev["winner_id"]), int(ev["loser_id"])
    stake = int(ev["stake"])
    snap1 = sim.dashboard()
    by_id1 = {v["id"]: v for v in snap1["racers"]}
    wv, lv = by_id1[wid], by_id1[lid]
    check(wv["wins"] == 1 and wv["losses"] == 0 and wv["streak"] == 1 and wv["best_win_streak"] == 1
          and lv["wins"] == 0 and lv["losses"] == 1 and lv["streak"] == -1 and lv["worst_loss_streak"] == -1
          and (wv["profit"], wv["ledger_profit"], wv["breakdown"]["race_win"]["total"], wv["breakdown"]["race_win"]["count"]) == (stake, stake, stake, 1)
          and (lv["profit"], lv["ledger_profit"], lv["breakdown"]["race_loss"]["total"], lv["breakdown"]["race_loss"]["count"]) == (-stake, -stake, -stake, 1)
          and wv["last_race_seq"] == 1 and lv["last_race_seq"] == 1 and wv["last_race_at"] == clock[0],
          f"bot race #{1}: winner gets +$ {stake} and W1, loser -${stake} and L1, both with matching profit and ledger entries: {wv['name']} {wv['profit']} / {lv['name']} {lv['profit']}")
    rr = snap1["recent_races"][0]
    expected_winner = str(ev["r1"]["name"]) if int(ev["r1"]["id"]) == wid else str(ev["r2"]["name"])
    expected_loser = str(ev["r2"]["name"]) if expected_winner == str(ev["r1"]["name"]) else str(ev["r1"]["name"])
    check(snap1["ledger"]["races_total"] == 1 and snap1["totals"]["race_wins_total"] == 1 and snap1["totals"]["race_losses_total"] == 1
          and len(snap1["recent_races"]) == 1 and rr["seq"] == 1 and rr["winner_name"] == expected_winner
          and rr["loser_name"] == expected_loser,
          f"dashboard race totals and recent race result list match the settled race: {rr}")
    check({rr["winner_id"], rr["loser_id"]} == {wid, lid} and rr["stake"] == stake
          and snap1["recent_events"][0]["kind"] == "race_loss" and snap1["recent_events"][0]["bot_id"] == lid
          and snap1["recent_events"][1]["kind"] == "race_win" and snap1["recent_events"][1]["bot_id"] == wid
          and all(e["seq"] > 0 for e in snap1["recent_events"][:2]),
          f"recent race and money feed expose the race newest first with both wallet legs: {[(e['kind'], e['bot_id'], e['amount']) for e in snap1['recent_events'][:2]]}")
    check(all(v["profit"] == v["ledger_profit"] for v in snap1["racers"])
          and snap1["totals"]["profit_total"] == snap1["totals"]["ledger_profit_total"] == 0
          and sum(v["wins"] for v in snap1["racers"]) == 1 and sum(v["losses"] for v in snap1["racers"]) == 1
          and sum(1 for v in snap1["racers"] if v["streak"] == 1) == 1
          and sum(1 for v in snap1["racers"] if v["streak"] == -1) == 1,
          "after one race the ledger balances for all 100 bots, one W1 and one L1 exist, and the zero-sum stake leaves total profit at $0")
    saved_after_race = json.loads(sim_file.read_text(encoding="utf-8"))
    saved_ledger = saved_after_race.get("ledger") or {}
    check(isinstance(saved_ledger, dict) and saved_ledger.get("races_total") == 1
          and saved_ledger.get("races") and saved_ledger["races"][0]["seq"] == 1
          and saved_after_race.get("bot_car", {}).get("price") == 4500
          and all("location_id" in r and "location_since" in r for r in saved_after_race["config"]["racers"]),
          "ledger, W-L race history, home fields and bot car info auto-save with every bot race")

    # Human race: money moves through the ledger; W-L stays bot-vs-bot only.
    # Use a lobby bot that did not race in bot race #1 so it starts at 0-0 with its $1,000.
    other_id = next(int(p["id"]) for p in sim.rivals_players() if int(p["id"]) not in (wid, lid))
    other_name = str(sim.by_id[other_id].get("name", ""))
    pete_before = dict(sim.by_id[other_id])
    res_h = sim.match({"opponent_id": other_id, "mode": "heads_up", "player_rt": 0.5, "player_et": 12.8,
                       "street_cred": True, "player_sc": 2140, "bet": 300, "crowd": 7})
    check(res_h.get("win") is True and res_h.get("opponent_wallet_delta") == -300, f"rig: human money-bet win takes $300 from {other_name}")
    snap_h = sim.dashboard()
    pv = next(v for v in snap_h["racers"] if v["id"] == other_id)
    check(pv["wallet"] == pete_before["wallet"] - 300 and pv["wins"] == 0 and pv["losses"] == 0 and pv["streak"] == 0
          and pv["breakdown"]["human_race_loss"]["total"] == -300 and pv["breakdown"]["human_race_loss"]["count"] == 1
          and pv["spending"] == 300 and pv["profit"] == -300 == pv["ledger_profit"]
          and snap_h["totals"]["race_wins_total"] == 1 and snap_h["totals"]["race_losses_total"] == 1
          and all(v["profit"] == v["ledger_profit"] for v in snap_h["racers"]),
          f"a human Rivals bet books as 'vs human' spending, not as a bot loss: {other_name} wallet {pete_before['wallet']}->{pv['wallet']} W-L {pv['wins']}-{pv['losses']} breakdown={pv['breakdown'].get('human_race_loss')}")
    res_h2 = sim.match({"opponent_id": other_id, "mode": "heads_up", "player_rt": 0.5, "player_et": 17.0,
                        "street_cred": True, "player_sc": 2140, "bet": 50, "crowd": 7})
    pv2 = next(v for v in sim.dashboard()["racers"] if v["id"] == other_id)
    check(res_h2.get("win") is False and pv2["breakdown"]["human_race_win"]["total"] == 50 and pv2["income"] == 50
          and pv2["profit"] == -250 == pv2["ledger_profit"] and pv2["wins"] == 0 and pv2["losses"] == 0,
          f"losing a $50 bet to a bot books +$50 vs human income with no W-L change: {pv2['breakdown'].get('human_race_win')} profit={pv2['profit']}")

    # Grant: booked as income for every bot, ledger stays balanced.
    snap_pre_grant = sim.dashboard()
    grant = sim.grant_bot_wallets(1000)
    snap_g = sim.dashboard()
    check(grant["ok"] is True and grant["granted"] == 100000
          and snap_g["totals"]["wallet_total"] == snap_pre_grant["totals"]["wallet_total"] + 100000
          and snap_g["totals"]["income_total"] == snap_pre_grant["totals"]["income_total"] + 100000
          and snap_g["totals"]["profit_total"] == snap_pre_grant["totals"]["profit_total"] + 100000
          and snap_g["totals"]["category_totals"].get("wallet_grant") == 100000
          and all(v["breakdown"].get("wallet_grant", {}).get("total") == 1000 for v in snap_g["racers"])
          and all(v["profit"] == v["ledger_profit"] for v in snap_g["racers"]),
          "wallet grant is booked as +$1,000 admin grant for each of the 100 bots and profit still matches cash change")

    # ------------------------------------------------------------ homes, cars, payouts at a cycle boundary
    clock_c = [1_700_000_000.0]
    # This block isolates bot car-shopping and home rules at the boundary; town-shop parts
    # buying (Milestone 24) is tested with default buy_parts=True in test_carparts.py.
    sim_car = playersim.PlayerSim(save_path=tmp / "playersim_cycle.json", now_fn=lambda: clock_c[0], buy_parts=False)
    with sim_car.lock:
        sim_car.bot_race_at = clock_c[0] + 10_000_000.0
    tour_ids = [rid for rid, act in sim_car.activities.items()
                if act == "tournament" and int(sim_car.by_id[rid].get("cars_owned", 1)) == 1]
    tour_ids.sort()
    c_both = tour_ids[0]

    def rig_wallet(sim_obj: playersim.PlayerSim, rid: int, new_wallet: int) -> None:
        with sim_obj.lock:
            r = sim_obj.by_id[rid]
            old = int(r["wallet"])
            r["wallet"] = new_wallet
            key = str(rid)
            sim_obj.ledger["baseline"][key] = max(0, int(sim_obj.ledger["baseline"][key]) + (new_wallet - old))

    roster_c = [dict(r) for r in sim_car.racers]
    payout_c = {int(r["id"]): economy.cycle_result(r, roster_c, 1, sim_car.tournaments)["prize"] for r in roster_c}
    # Milestone 34 car shopping rig: after payout c_both has $12,000 (chosen car then
    # Newburge move); c_car_only is a second tournament bot that wants a different car
    # at $11,250 and is left under $500 after buying it (so it stays in Toreno).
    target_both, target_car = 12000, 11250
    models_c = carshop.cash_models(sim_car.dealer_models)
    choice_both = carshop.choose_car(dict(copy.deepcopy(sim_car.by_id[c_both]), wallet=target_both),
                                     models_c, sim_car.parts_catalog)
    c_car_only = next((rid for rid in tour_ids[1:]
                       if (ch := carshop.choose_car(dict(copy.deepcopy(sim_car.by_id[rid]), wallet=target_car),
                                                    models_c, sim_car.parts_catalog)) is not None
                       and ch["model"]["id"] != choice_both["model"]["id"]
                       and int(ch["model"]["price"]) > target_car - 500), None)
    choice_car = (carshop.choose_car(dict(copy.deepcopy(sim_car.by_id[c_car_only]), wallet=target_car),
                                     models_c, sim_car.parts_catalog) if c_car_only is not None else None)
    check(c_car_only is not None and choice_both is not None and choice_car is not None
          and choice_both["model"]["id"] != choice_car["model"]["id"]
          and choice_both["model"]["price"] <= target_both - 500
          and max(payout_c.values()) < 4700,
          f"dashboard car rig: the two funded tournament bots want different cars and no other payout reaches the $4,700 minimum purchase: {choice_both and choice_both['model']['name']} / {choice_car and choice_car['model']['name']} max payout={max(payout_c.values())}")
    if c_car_only is None or choice_both is None or choice_car is None:
        raise SystemExit("dashboard rig: no pair of tournament bots with different car choices")
    d_both = payout_c[c_both]
    d_car = payout_c[c_car_only]
    p_both = int(choice_both["model"]["price"])
    p_car = int(choice_car["model"]["price"])
    rig_wallet(sim_car, c_both, target_both - d_both)        # payout brings wallet to $12,000
    rig_wallet(sim_car, c_car_only, target_car - d_car)      # payout brings wallet to $11,250
    old_et_both, old_et_car = float(sim_car.by_id[c_both]["et"]), float(sim_car.by_id[c_car_only]["et"])
    # A bot with exactly $500 buys Newburge down to $0; one with $499 stays in Toreno.
    # Rookies all start cycle 1 in a tournament or the whole-team pairing, so put one
    # ordinary tournament bot (not in that pairing, nor one of the two car rigs) into
    # the fixed cycle-1 plan as a Rivals-lobby test rig.
    team1_ids = set(int(x) for x in (sim_car.team_race or {}).get("racer_ids") or [])
    lobby_ids = [int(r["id"]) for r in sim_car.racers
                 if sim_car.activities.get(int(r["id"])) == "tournament"
                 and int(r["id"]) not in (c_both, c_car_only) and int(r["id"]) not in team1_ids]
    c_home = lobby_ids[0]
    rig_wallet(sim_car, c_home, 500)
    sim_car.activities[c_home] = "rivals"
    c_too_little = next((int(r["id"]) for r in sim_car.racers
                         if sim_car.activities.get(int(r["id"])) == "tournament"
                         and int(r["id"]) not in (c_both, c_car_only, c_home)
                         and 0 <= payout_c[int(r["id"])] <= 499), None)
    if c_too_little is not None:
        d_tl = payout_c[c_too_little]
        rig_wallet(sim_car, c_too_little, 499 - d_tl)
    before_c = {int(r["id"]): dict(r) for r in sim_car.racers}
    clock_c[0] += 360.0
    check(sim_car.tick() is True and sim_car.economy_cycle == 1, "cycle boundary settles for the homes/cars test")
    snap_c = sim_car.dashboard()
    by_c = {v["id"]: v for v in snap_c["racers"]}
    vb, vc, vh = by_c[c_both], by_c[c_car_only], by_c[c_home]
    check(vb["wallet"] == target_both - p_both - 500 and vb["cars_owned"] == 2 and vb["location_id"] == 200
          and vb["cars_bought"] == 1 and vb["homes_bought"] == 1
          and vb["model"] == choice_both["model"]["id"] and vb["model_name"] == choice_both["model"]["name"]
          and str(vb["color"]).lstrip("#").upper() in choice_both["model"]["swatches"]
          and vb["breakdown"]["car_purchase"]["total"] == -p_both and vb["breakdown"]["location_purchase"]["total"] == -500
          and vb["breakdown"]["tournament"]["total"] == d_both and vb["income"] == d_both and vb["spending"] == p_both + 500
          and vb["profit"] == d_both - p_both - 500 == vb["ledger_profit"] and vb["location_since"] == clock_c[0]
          and float((vb.get("car") or {}).get("et") or 99) < old_et_both,
          f"cycle payout + chosen {choice_both['model']['name']} (${p_both}) + Newburge ($500) all booked: {vb['name']} payout={d_both} wallet={vb['wallet']} model={vb['model_name']} cars={vb['cars_owned']} home={vb['location_name']} breakdown={ {k: c['total'] for k, c in vb['breakdown'].items()} }")
    check(vc["wallet"] == target_car - p_car and vc["cars_owned"] == 2 and vc["location_id"] == 100
          and vc["cars_bought"] == 1 and vc["homes_bought"] == 0
          and vc["model"] == choice_car["model"]["id"] and vc["model_name"] == choice_car["model"]["name"]
          and str(vc["color"]).lstrip("#").upper() in choice_car["model"]["swatches"]
          and vc["breakdown"]["car_purchase"]["total"] == -p_car and "location_purchase" not in vc["breakdown"]
          and float((vc.get("car") or {}).get("et") or 99) < old_et_car
          and vc["profit"] == d_car - p_car == vc["ledger_profit"],
          f"a bot left with ${target_car - p_car} after buying its chosen {choice_car['model']['name']} (${p_car}) stays in Toreno (cannot cover $500): {vc['name']} wallet={vc['wallet']} model={vc['model_name']} home={vc['location_name']}")
    check(vh["wallet"] == 0 and vh["location_id"] == 200 and vh["homes_bought"] == 1 and "tournament" not in vh["breakdown"]
          and vh["breakdown"]["location_purchase"]["total"] == -500 and vh["profit"] == -500 == vh["ledger_profit"],
          f"a Rivals lobby bot with $500 gets no payout but buys Newburge down to $0: {vh['name']} wallet={vh['wallet']} home={vh['location_name']} breakdown={ {k: c['total'] for k, c in vh['breakdown'].items()} }")
    if c_too_little is not None:
        vt = by_c[c_too_little]
        check(vt["wallet"] == 499 and vt["location_id"] == 100 and vt["homes_bought"] == 0,
              f"a bot with $499 after payout stays in Toreno: {vt['name']} wallet={vt['wallet']} home={vt['location_name']}")
    check(all(v["profit"] == v["ledger_profit"] for v in snap_c["racers"])
          and snap_c["totals"]["profit_total"] == snap_c["totals"]["wallet_total"] - snap_c["totals"]["opening_total"]
          and snap_c["totals"]["ledger_profit_total"] == snap_c["totals"]["profit_total"]
          and snap_c["totals"]["homes_bought"] == sum(1 for v in snap_c["racers"] if v["location_id"] == 200)
          and snap_c["totals"]["cars_bought"] == 2 == sum(1 for v in snap_c["racers"] if v["cars_owned"] == 2)
          and snap_c["totals"]["category_totals"]["location_purchase"] == -500 * snap_c["totals"]["homes_bought"]
          and snap_c["totals"]["category_totals"]["car_purchase"] == -(p_both + p_car)
          and sum(l["bots"] for l in snap_c["locations"]) == 100
          and all(v["location_id"] == 100 and v["wallet"] < 500 or v["location_id"] != 100 for v in snap_c["racers"]),
          f"all 100 ledgers balance after the boundary; {snap_c['totals']['homes_bought']} Newburge moves and {snap_c['totals']['cars_bought']} chosen cars (${p_both + p_car}) are booked; only bots in Newburge can hold $500+")
    tt_c = snap_c["totals"].get("tournaments") or {}
    tt_ev = tt_c.get("events") or []
    check([e["name"] for e in tt_ev][:3] == ["Amateur Challenge", "Sport Challenge", "Pro Challenge"]
          and tt_c["entries"] == sum(e["entries"] for e in tt_ev) > 0
          and tt_c["titles"] == sum(e["titles"] for e in tt_ev)
          and tt_c["round_losses"] == tt_c["entries"] - tt_c["titles"]
          and tt_c["rounds_played"] == tt_c["round_wins"] + tt_c["round_losses"]
          and tt_c["payout_total"] == snap_c["totals"]["category_totals"].get("tournament", 0)
          and tt_c["all_time_payout"] == tt_c["payout_total"]
          and tt_c["all_time_paid_entries"] == tt_c["paid_entries"]
          and tt_c["entries"] >= tt_c["paid_entries"] > 0
          and tt_c["first_cycle"] == 1 and tt_c["last_cycle"] == 1
          and len(tt_ev) == 3 and all("avg_payout" in e and "round_win_rate" in e for e in tt_ev),
          f"after the cycle boundary the dashboard tournament breakdown reconciles with the ledger: { {k: tt_c[k] for k in ('entries', 'paid_entries', 'titles', 'round_wins', 'round_losses', 'payout_total', 'first_cycle', 'last_cycle')} }")
    # Reload the save: homes, cars, W-L, ledger, feeds and rent clock survive.
    save_c_before = sim_car.export_state()
    clock_c[0] += 3600.0
    sim_reload = playersim.PlayerSim(save_path=tmp / "playersim_cycle.json", now_fn=lambda: clock_c[0])
    snap_r = sim_reload.dashboard()
    by_r = {v["id"]: v for v in snap_r["racers"]}
    check(sim_reload.loaded_from_save and by_r[c_both]["location_id"] == 200 and by_r[c_both]["cars_owned"] == 2
          and by_r[c_both]["model"] == choice_both["model"]["id"] and by_r[c_both]["model_name"] == choice_both["model"]["name"]
          and by_r[c_car_only]["model"] == choice_car["model"]["id"] and by_r[c_car_only]["model_name"] == choice_car["model"]["name"]
          and by_r[c_both]["profit"] == d_both - p_both - 500 == by_r[c_both]["ledger_profit"]
          and snap_r["totals"]["wallet_total"] == snap_c["totals"]["wallet_total"]
          and snap_r["totals"]["profit_total"] == snap_c["totals"]["profit_total"]
          and snap_r["totals"]["homes_bought"] == snap_c["totals"]["homes_bought"]
          and snap_r["totals"]["cars_bought"] == 2
          and snap_r["ledger"]["started_at"] == save_c_before["ledger"]["started_at"]
          and snap_r["ledger"]["rent_next_at"] == save_c_before["ledger"]["rent_next_at"]
          and snap_r["totals"].get("tournaments") == snap_c["totals"].get("tournaments")
          and any(e["kind"] == "car_purchase" and str(choice_both["model"]["name"]) in str(e.get("note", "")) for e in snap_r["recent_events"])
          and any(e["kind"] == "location_purchase" for e in snap_r["recent_events"]),
          f"save/load keeps homes, chosen cars, payouts, ledger baseline, opening profit and the rent clock: {by_r[c_both]['name']} car={by_r[c_both]['model_name']} home={by_r[c_both]['location_name']} profit={by_r[c_both]['profit']} totals={snap_r['totals']['profit_total']}")

    # ------------------------------------------------------------ rent through PlayerSim.tick + save/load
    clock_r = [1_700_000_000.0]
    rent_file = tmp / "playersim_rent.json"
    sim_rent = playersim.PlayerSim(save_path=rent_file, now_fn=lambda: clock_r[0])
    with sim_rent.lock:
        sim_rent.bot_race_at = clock_r[0] + 10_000_000.0
    rig_wallet(sim_rent, 5001, 75)
    with sim_rent.lock:
        sim_rent.by_id[5001]["location_id"] = 200
        sim_rent.by_id[5001]["location_since"] = clock_r[0]
        sim_rent.ledger["rent_next_at"] = clock_r[0] + 7 * 86400
        # Put the economy clock 5 s before its next cycle so crossing day 7 only triggers rent.
        sim_rent.economy_at = clock_r[0] + 7 * 86400 - 5
    clock_r[0] += 7 * 86400 - 1
    check(sim_rent.tick() is False and sim_rent.by_id[5001]["wallet"] == 75, "no rent one second before day 7")
    clock_r[0] += 1
    check(sim_rent.tick() is True and sim_rent.by_id[5001]["wallet"] == 25 and sim_rent.economy_cycle == 0,
          f"at day 7 the Newburge bot pays $50 rent, wallet 75 -> 25: wallet={sim_rent.by_id[5001]['wallet']} cycle={sim_rent.economy_cycle}")
    snap_rent = sim_rent.dashboard()
    rv = next(v for v in snap_rent["racers"] if v["id"] == 5001)
    check(rv["breakdown"]["rent"]["total"] == -50 and rv["spending"] == 50 and rv["profit"] == -50 == rv["ledger_profit"]
          and snap_rent["totals"]["rent_paid_total"] == 50 and rv["location_name"] == "Newburge"
          and sim_rent.ledger["rent_next_at"] == clock_r[0] + 7 * 86400 - 1 + 1,
          f"rent shows as spending in the dashboard and next due is 7 days later: {rv['breakdown'].get('rent')} next={sim_rent.ledger['rent_next_at'] - clock_r[0]}")
    saved_rent = json.loads(rent_file.read_text(encoding="utf-8"))
    check(saved_rent["ledger"]["rent_next_at"] == sim_rent.ledger["rent_next_at"]
          and next(r for r in saved_rent["config"]["racers"] if r["id"] == 5001)["location_id"] == 200,
          "rent clock and home auto-save after the rent charge")
    clock_r[0] += 1.0
    rent_reloaded = playersim.PlayerSim(save_path=rent_file, now_fn=lambda: clock_r[0])
    check(rent_reloaded.tick() is False and rent_reloaded.by_id[5001]["wallet"] == 25 and rent_reloaded.ledger["rent_next_at"] == sim_rent.ledger["rent_next_at"],
          "restarting one second after the charge does not charge rent twice")
    with rent_reloaded.lock:
        rent_reloaded.bot_race_at = clock_r[0] + 10_000_000.0
        rent_reloaded.economy_at = clock_r[0] + 7 * 86400 - 5
    clock_r[0] += 7 * 86400
    check(rent_reloaded.tick() is True and rent_reloaded.by_id[5001]["wallet"] == 0,
          "the next 7-day charge takes the remaining $25, never below $0")
    rv2 = next(v for v in rent_reloaded.dashboard()["racers"] if v["id"] == 5001)
    check(rv2["breakdown"]["rent"]["count"] == 2 and rv2["breakdown"]["rent"]["total"] == -75 and rv2["profit"] == -75 == rv2["ledger_profit"],
          f"rent totals accumulate across reloads (2 charges, $75 paid): {rv2['breakdown'].get('rent')}")

    # ------------------------------------------------------------ old-save migration + ledger corruption
    migration_file = tmp / "playersim_migrate.json"
    old_state = playersim.PlayerSim(now_fn=lambda: 1_700_000_000.0).export_state()
    old_state.pop("ledger", None)
    old_state.pop("bot_car", None)
    old_state["economy_cycle"] = 3
    for r in old_state["config"]["racers"]:
        r.pop("location_id", None)
        r.pop("location_since", None)
    old_state["config"]["racers"][0]["wallet"] = 1234
    old_state["config"]["racers"][3]["wallet"] = 2345
    migration_file.write_text(json.dumps(old_state), encoding="utf-8")
    clock_m = [1_800_000_000.0]
    sim_m = playersim.PlayerSim(save_path=migration_file, now_fn=lambda: clock_m[0])
    snap_m = sim_m.dashboard()
    mv0 = {v["id"]: v for v in snap_m["racers"]}
    check(sim_m.loaded_from_save and snap_m["totals"]["profit_total"] == 0
          and mv0[5001]["opening_wallet"] == 1234 and mv0[5004]["opening_wallet"] == 2345
          and all(v["location_id"] == 100 and v["location_name"] == "Toreno" for v in snap_m["racers"])
          and snap_m["ledger"]["started_at"] == clock_m[0] and snap_m["ledger"]["rent_next_at"] == clock_m[0] + 7 * 86400
          and sim_m.bot_race_seq == 0 and sim_m.economy_cycle == 3,
          f"old save without ledger or homes loads: wallets become opening balances, all bots start in Toreno, baseline stamped now: opening 5001={mv0[5001]['opening_wallet']} 5004={mv0[5004]['opening_wallet']}")
    mig_saved = json.loads(migration_file.read_text(encoding="utf-8"))
    check(isinstance(mig_saved.get("ledger"), dict) and mig_saved["ledger"]["baseline"]["5001"] == 1234
          and "location_id" in mig_saved["config"]["racers"][0],
          "the migrated save is rewritten with a ledger block and home fields")
    with sim_m.lock:
        sim_m.bot_race_at = clock_m[0] + 1.0
    clock_m[0] += 1.1
    sim_m.tick()
    snap_m2 = sim_m.dashboard()
    nonzero_m = {v["id"]: (v["profit"], v["wins"], v["losses"]) for v in snap_m2["racers"] if v["wins"] or v["losses"]}
    profit_vals = sorted(p[0] for p in nonzero_m.values())
    check(sim_m.bot_race_seq == 1 and snap_m2["ledger"]["races_total"] == 1 and len(nonzero_m) == 2
          and profit_vals[0] < 0 < profit_vals[1]
          and all(v["profit"] == v["ledger_profit"] for v in snap_m2["racers"]),
          f"after a race the migrated ledger books profit and loss for the pair and balances for all 100 bots: {nonzero_m}")
    sim_m_reload = playersim.PlayerSim(save_path=migration_file, now_fn=lambda: clock_m[0] + 10)
    snap_m3 = sim_m_reload.dashboard()
    nonzero_m3 = {v["id"]: (v["profit"], v["wins"], v["losses"]) for v in snap_m3["racers"] if v["wins"] or v["losses"]}
    check(nonzero_m3 == nonzero_m and snap_m3["ledger"]["started_at"] == snap_m["ledger"]["started_at"]
          and snap_m3["ledger"]["races_total"] == 1,
          f"reloading keeps the migrated baseline, per-bot profit and race totals instead of re-baselining: {nonzero_m3}")
    # A damaged ledger block falls back to a fresh baseline without losing wallets or homes.
    corrupt_file = tmp / "playersim_badledger.json"
    bad = copy.deepcopy(mig_saved)
    bad["ledger"] = {"bots": ["junk"], "baseline": 7}
    bad["config"]["racers"][0]["wallet"] = 4321
    bad["config"]["racers"][0]["location_id"] = 200
    corrupt_file.write_text(json.dumps(bad), encoding="utf-8")
    clock_b = [1_900_000_000.0]
    sim_b = playersim.PlayerSim(save_path=corrupt_file, now_fn=lambda: clock_b[0])
    snap_b = sim_b.dashboard()
    check(sim_b.loaded_from_save and snap_b["totals"]["profit_total"] == 0
          and next(v for v in snap_b["racers"] if v["id"] == 5001)["location_id"] == 200
          and next(v for v in snap_b["racers"] if v["id"] == 5001)["opening_wallet"] == 4321
          and isinstance(json.loads(corrupt_file.read_text(encoding="utf-8")).get("ledger"), dict),
          "a damaged ledger block is replaced with a fresh baseline from the saved wallets, keeping homes")

    # ------------------------------------------------------------ HTTP /dashboard + standalone dashboard page
    clock_h = [1_700_000_000.0]
    sim_file_h = tmp / "playersim_http.json"
    srv = playersim.create_server("127.0.0.1", 0)
    srv.sim.save_path = sim_file_h
    srv.sim._now = lambda: clock_h[0]
    srv.sim.economy_at = clock_h[0]
    # Test rig: fund the Strip regulars to $1,000 so the pinned cycle-4 lobby has racers.
    with srv.sim.lock:
        for rid in economy.STRIP_REGULAR_IDS:
            srv.sim.by_id[rid]["wallet"] = 1000
    srv.sim.ledger = ledger.new(srv.sim.racers, clock_h[0])
    srv.sim._save("test http fresh")
    sim_port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, name="test-dash-sim", daemon=True).start()
    base = f"http://127.0.0.1:{sim_port}"
    dash = None
    dash2 = None
    try:
        with srv.sim.lock:
            srv.sim.economy_cycle = 3
            srv.sim.bot_race_at = clock_h[0] + 1.0
        clock_h[0] += 1.1
        code, live = http_json(base + "/dashboard")
        live_ok = (code == 200 and live.get("ok") is True and live.get("source") == "live"
                   and live.get("sim_online") is True and len(live.get("racers") or []) == 100
                   and live["ledger"]["races_total"] == 1 and len(live["recent_races"]) == 1
                   and live["recent_races"][0]["seq"] == 1
                   and live["totals"]["race_wins_total"] == 1 and live["totals"]["race_losses_total"] == 1)
        check(live_ok,
              f"GET /dashboard on the simulator returns the live snapshot with the settled race and W-L totals: races={live.get('ledger', {}).get('races_total')} totals={ {k: live.get('totals', {}).get(k) for k in ('race_wins_total', 'race_losses_total')} }")
        code, granted = http_post_json(base + "/players/grant", {"amount": 1000})
        code, live2 = http_json(base + "/dashboard")
        check(granted.get("ok") is True and live2["totals"]["category_totals"].get("wallet_grant") == 100000
              and live2["totals"]["income_total"] == live["totals"]["income_total"] + 100000
              and all(v["profit"] == v["ledger_profit"] for v in live2["racers"]),
              "POST /players/grant is booked in the dashboard ledger as $100,000 of admin grants across 100 bots")
        saved_now = json.loads(sim_file_h.read_text(encoding="utf-8"))
        live_profit = live2["totals"]["profit_total"]
        live_wallet_total = live2["totals"]["wallet_total"]
        live_races = live2["ledger"]["races_total"]

        dash = dashboard.create_server("127.0.0.1", 0, sim_url=base, save_path=sim_file_h,
                                       world_path=world, timeout=0.5)
        dash_port = dash.server_address[1]
        dbase = f"http://127.0.0.1:{dash_port}"
        threading.Thread(target=dash.serve_forever, name="test-dash-page", daemon=True).start()
        code, ctype, html = http_get(dbase + "/")
        check(code == 200 and "text/html" in ctype and "Simulated Players" in html and "Money by bot" in html
              and 'id="raceFeed"' in html and 'id="eventFeed"' in html and 'id="kpis"' in html
              and 'id="tournamentCard"' in html and 'id="tournamentSummary"' in html
              and 'id="tournamentBody"' in html and 'id="tournamentNote"' in html
              and "Tournament breakdown" in html and "Round win %" in html
              and 'id="timesTable"' in html and 'id="timesBody"' in html
              and 'id="timeFeed"' in html and 'id="partsFeed"' in html
              and "Car times" in html and "Town-shop car parts" in html and "Bot builds and swaps" in html
              and "Diamond Point" in html and "mock placeholders" in html
              and 'src="http' not in html and 'href="http' not in html,
              f"dashboard page is self-contained HTML (no external scripts/styles) with parts, car-time leaderboard/feeds, live feeds and provenance notes: status={code} bytes={len(html)}")
        code, dh = http_json(dbase + "/health")
        check(code == 200 and dh.get("ok") is True and dh.get("service") == "nitto-dashboard", f"dashboard health: {dh}")
        code, d1 = http_json(dbase + "/data")
        check(code == 200 and d1.get("source") == "live" and d1.get("sim_online") is True
              and len(d1.get("racers") or []) == 100 and d1["totals"]["wallet_total"] == live_wallet_total
              and d1["totals"]["profit_total"] == live_profit and d1["ledger"]["races_total"] == live_races
              and d1.get("offline_reason") is None,
              f"while the simulator runs, the dashboard /data endpoint forwards live data: source={d1.get('source')} online={d1.get('sim_online')} profit={d1.get('totals', {}).get('profit_total')}")
        # Optional JS syntax check with node when it is installed.
        node = shutil.which("node")
        if node and "<script>" in html and "</script>" in html:
            js = html.split("<script>", 1)[1].rsplit("</script>", 1)[0]
            js_path = tmp / "dashboard_page.js"
            js_path.write_text(js, encoding="utf-8")
            proc = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True, timeout=20)
            check(proc.returncode == 0, f"dashboard JavaScript passes node --check: {proc.stderr[-300:]}")
        code404, _ctype, _txt = http_get(dbase + "/nope")
        check(code404 == 404, f"unknown dashboard route -> 404: {code404}")
    finally:
        srv.shutdown()
        srv.server_close()
    # Simulator is now stopped: same dashboard server must fall back to the saved snapshot.
    try:
        code, d2 = http_json(dbase + "/data")
        offline_ok = (code == 200 and d2.get("source") == "save" and d2.get("sim_online") is False
                      and d2.get("offline_reason") == "Simulator not reachable"
                      and len(d2.get("racers") or []) == 100
                      and d2["totals"]["wallet_total"] == live_wallet_total
                      and d2["totals"]["profit_total"] == live_profit
                      and d2["ledger"]["races_total"] == live_races
                      and d2.get("saved_at") == saved_now["saved_at"]
                      and d2["sim"].get("next_bot_race_in") is None
                      and d2["sim"].get("next_economy_in") is None)
        check(offline_ok,
              f"after the simulator stops, the same dashboard serves the last saved snapshot as OFFLINE: source={d2.get('source')} online={d2.get('sim_online')} wallet_total={d2.get('totals', {}).get('wallet_total')} saved_at={d2.get('saved_at')}")
        code, ctype, html2 = http_get(dbase + "/")
        check(code == 200 and "Simulated Players" in html2, "page still loads while the simulator is off")
        code, d2b = http_json(dbase + "/data?x=1")
        check(code == 200 and d2b.get("source") == "save" and d2b["totals"]["profit_total"] == live_profit,
              "offline fallback is stable across repeated polls")
        # Offline summary builder directly from the saved file matches the live totals.
        offline = dashboard.offline_snapshot(sim_file_h, world, now=clock_h[0] + 5.0)
        check(offline["source"] == "save" and offline["sim_online"] is False
              and offline["totals"]["wallet_total"] == live_wallet_total
              and offline["totals"]["profit_total"] == live_profit
              and offline["totals"]["category_totals"] == d2["totals"]["category_totals"]
              and offline["totals"].get("tournaments") == d2["totals"].get("tournaments"),
              "offline snapshot totals (cash, profit, categories, tournament breakdown) equal the last live snapshot")
        # A missing save file still returns a valid empty offline snapshot.
        dash2 = dashboard.create_server("127.0.0.1", 0, sim_url="http://127.0.0.1:9", save_path=tmp / "does_not_exist.json",
                                        world_path=world, timeout=0.2)
        dash2_port = dash2.server_address[1]
        threading.Thread(target=dash2.serve_forever, name="test-dash-empty", daemon=True).start()
        code, empty = http_json(f"http://127.0.0.1:{dash2_port}/data")
        check(code == 200 and empty.get("source") == "save" and empty.get("sim_online") is False
              and empty.get("racers") == [] and "No simulation save found yet" in str(empty.get("message"))
              and len(empty.get("locations") or []) == 5 and empty["totals"]["wallet_total"] == 0,
              f"no save file and no simulator: valid empty offline snapshot with the neighborhoods: {empty.get('message')}")
        code, ctype, html3 = http_get(f"http://127.0.0.1:{dash2_port}/")
        check(code == 200 and "Simulated Players" in html3, "dashboard page loads even with no save file")
    finally:
        for s in (dash, dash2):
            if s is not None:
                s.shutdown()
                s.server_close()
finally:
    shutil.rmtree(tmp, ignore_errors=True)

if FAILS:
    print(f"\nDASHBOARD FAILED: {len(FAILS)} problem(s)")
    sys.exit(1)
print("DASHBOARD OK")
