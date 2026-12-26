"""Offline checks for the 24/7 Computer Tournaments backend (Milestone 13, Amateur Challenge).

Run:  python nitto1320/tools/test_tournaments.py
Needs no game client and no running server (uses the real mock/server.py).
"""
from __future__ import annotations

import copy
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import server  # noqa: E402
import economy  # noqa: E402
import tournamentsim  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def call(g: server.GameState, action: str, **params: object) -> str:
    return g.handle_http(action, {k: [str(v)] for k, v in params.items()})


def prop(text: str, name: str) -> str:
    """Read one property out of an unencrypted mock propList(...) reply."""
    m = re.search(r'"' + re.escape(name) + r'",(?:\'([^\']*)\'|"((?:[^"\\]|\\.)*)"|(-?[0-9.]+))', text)
    if not m:
        raise AssertionError(f"property {name} not in {text[:120]!r}")
    if m.group(1) is not None:
        return m.group(1)
    if m.group(3) is not None:
        return m.group(3)
    return m.group(2).replace('\\"', '"')


# ---------------------------------------------------------------------------
# tournaments.json data
# ---------------------------------------------------------------------------
cfg = json.loads((ROOT / "sim" / "tournaments.json").read_text(encoding="utf-8"))
check("placeholder" in cfg["_note"].lower() and ("invented" in cfg["_note"].lower() or "mock" in cfg["_note"].lower()),
      "tournaments.json note labels racers/prizes as mock placeholders")
check(len(cfg["racers"]) == 100, f"100 simulated racers, got {len(cfg['racers'])}")
tournament_ids = [int(r["id"]) for r in cfg["racers"] if r.get("tournament", True)]
extra_ids = [int(r["id"]) for r in cfg["racers"] if r.get("tournament", True) is False]
check(tournament_ids == list(range(5001, 5032)) and extra_ids == list(range(5032, 5101)),
      f"31 tournament-roster racers 5001-5031 plus 69 extra Strip bots 5032-5100 (tournament=false): tournament={len(tournament_ids)} extra={len(extra_ids)}")
am, sp, pr = (cfg["tournaments"][k] for k in ("1", "2", "3"))
check([t["enabled"] for t in (am, sp, pr)] == [True, True, True],
      "all three 24/7 events (Amateur, Sport, Pro) are enabled")
check(am["round_prize"] == 100 and am["first_prize"] == 100 and am["rounds"] == 5
      and am["stack_first_prize"] is False and am["difficulty"] == 900,
      "Amateur keeps $100 per round win, 5 rounds, $500 total for a champion (difficulty 900)")
check(sp["round_prize"] == 80 and sp["first_prize"] == 800 and sp["rounds"] == 5
      and sp["stack_first_prize"] is True and sp["difficulty"] == 400,
      "Sport Challenge: $80 per round win, $800 first purse stacked on the final (difficulty 400)")
check(pr["round_prize"] == 150 and pr["first_prize"] == 2000 and pr["rounds"] == 5
      and pr["stack_first_prize"] is True and pr["difficulty"] == 100,
      "Pro Challenge: $150 per round win, $2,000 first purse stacked on the final (difficulty 100)")
check(am["difficulty"] > sp["difficulty"] > pr["difficulty"], "difficulty values descend Amateur > Sport > Pro")

dealer = json.loads((ROOT / "mock" / "dealer.json").read_text(encoding="utf-8"))
models = {int(m["id"]): m for m in dealer["models"]}

g = server.GameState()
check(len(g.ct_racers) == 31 and g.ct_racers_by_id[5001]["name"] == "TurboTrent", "31 rookie racers loaded, ids from 5001")
check(len({r["id"] for r in g.ct_racers}) == 31 and len({r["car_id"] for r in g.ct_racers}) == 31, "unique racer ids and car ids")
for r in g.ct_racers:
    check(r["car_id"] >= 90000, f"{r['name']}: virtual car id in the 90000+ range")
    check(r["model"] in models and r["model_name"] == models[r["model"]]["name"], f"{r['name']}: car model {r['model']} in dealer catalog")
    check(bool(re.fullmatch(r"[0-9A-F]{6}", r["color"])), f"{r['name']}: 6-digit hex colour")
    check(int(r["weight"]) == int(models[r["model"]]["weight"]), f"{r['name']}: weight matches catalog car")
    check(r["hp"] > 0, f"{r['name']}: positive horsepower")
check(len({r["name"] for r in g.ct_racers}) == 31, "31 distinct computer-racer names")

# ---------------------------------------------------------------------------
# Stats formulas and 30 Hz distance trace (matching the client's own formulas)
# ---------------------------------------------------------------------------
for r in g.ct_racers:
    bt = round(((r["weight"] / r["hp"]) ** (1.0 / 3.0)) * 5.825, 3)
    ts = round(((r["hp"] / r["weight"]) ** (1.0 / 3.0)) * 234.0, 2)
    check(r["bt"] == bt and r["ts"] == ts, f"{r['name']}: bt/ts use the client formulas")
    check(r["et"] == round(bt + (r["et"] - r["bt"]), 3) or abs(r["et"] - r["bt"] - round(r["et"] - r["bt"], 3)) < 0.0011,
          f"{r['name']}: et = bt + et_offset")
    check(r["et"] >= r["bt"], f"{r['name']}: never breaks out")
    check(abs((r["rt"] + r["et"] - r["bt"]) - r["total"]) < 0.0006, f"{r['name']}: total = rt + et - bt")
    check(0.5 <= r["rt"] <= 1.0 and 0.0 <= r["et"] - r["bt"] <= 1.0, f"{r['name']}: rt / ET offset inside the Amateur jitter range")
    vals = [float(v) for v in r["pp"].split(",")]
    # The trace plays from the opponent's green light, but CPU rt values include the client's
    # 0.5 s amber3-to-green baseline, so the animated hold after green is max(0, rt - 0.5).
    hold = max(0.0, r["rt"] - 0.5)
    expected_ticks = max(2, int(math.ceil((hold + r["et"]) * 30.0)) + 1)
    check(len(vals) == expected_ticks, f"{r['name']}: pp has {expected_ticks} 30 Hz ticks, got {len(vals)}")
    check(all(v >= 0 for v in vals), f"{r['name']}: pp increments non-negative")
    cum = 0.0
    crossed_at = None
    cum_vals = []
    for idx, v in enumerate(vals):
        cum += v
        cum_vals.append(round(cum, 2))
        if cum > 1320 and crossed_at is None:
            crossed_at = idx
    check(crossed_at == len(vals) - 1, f"{r['name']}: cumulative pp only crosses 1320 ft on the last tick")
    check(abs(cum - 1320.06) < 0.02, f"{r['name']}: cumulative pp ends just past 1320 ft ({cum:.2f})")
    # Green-light hold: the car stays at 0 ft for max(0, rt - 0.5) s after the green lamp.
    hold_ticks = int(math.floor(hold * 30.0))
    check(all(v == 0 for v in cum_vals[:max(0, hold_ticks - 1)]),
          f"{r['name']}: pp holds at 0 ft for max(0, rt-0.5) = {hold:.3f} s after green")
    # Crossing time as the client plays it: ppIdx ticks * 33.3333 ms after the opponent's green.
    cross_t = crossed_at / 30.0
    check(hold + r["et"] - 1e-6 <= cross_t <= hold + r["et"] + 1.0 / 30.0 + 1e-6,
          f"{r['name']}: pp crosses at {cross_t:.3f} s after green (hold+et = {hold + r['et']:.3f}; scored rt+et = {r['rt'] + r['et']:.3f})")
    # Constant-acceleration mock curve: pre-finish increments grow smoothly and never go
    # backwards. (The last entry is the forced crossing increment, so it is exempt.)
    check(all(vals[i] <= vals[i + 1] + 0.011 for i in range(len(vals) - 2)), f"{r['name']}: pp acceleration is monotonic")
fastest = min(g.ct_racers, key=lambda r: r["bt"])
slowest = max(g.ct_racers, key=lambda r: r["bt"])
check(fastest["bt"] < 14.5 and slowest["bt"] > 15.5 and {r["model"] for r in g.ct_racers} == {13, 1, 47},
      f"bracket-time spread is {fastest['bt']}..{slowest['bt']} across the three starter models (Integra GSR quickest, tC slowest)")

# Scored-vs-animated timing check for rookie bot 5004 NitroNora (its roster bt/rt/et).
# Player: dial-in 16.000, RT 0.880, ET 16.500 -> scored total 1.380. The player's clock
# starts at amber3 (1.500 s after the tree clock), while the opponent animation starts at
# its green (2.000 + b after that clock) and crosses first too.
nora = g.ct_racers_by_id[5004]
pvals = [float(v) for v in nora["pp"].split(",")]
p_cross_t = (len(pvals) - 1) / 30.0
b_nora = round(16.0 - nora["bt"], 3)
player_finish_t0 = 1.5 + 0.880 + 16.500
opp_finish_t0 = 2.0 + max(0.0, b_nora) + p_cross_t
nora_bracket_total = nora["rt"] + nora["et"] - nora["bt"]
scored_gap = (0.880 + 16.500 - 16.0) - nora_bracket_total
check(abs(b_nora - round(16.0 - 15.545, 3)) < 1e-9 and abs(scored_gap - (1.380 - nora_bracket_total)) < 1e-9
      and 0.3 < scored_gap < 1.1,
      f"NitroNora regression stats: b={b_nora}, scored gap={scored_gap:.3f} (roster bracket total {nora_bracket_total:.3f})")
check(opp_finish_t0 < player_finish_t0
      and abs((player_finish_t0 - opp_finish_t0) - scored_gap) <= 1.0 / 30.0 + 1e-6,
      f"NitroNora animation crosses before the 0.880/16.500 run, matching the scored loss "
      f"(player {player_finish_t0:.3f}s, opp {opp_finish_t0:.3f}s, gap {player_finish_t0 - opp_finish_t0:.3f}s)")

# Singles validation of the config loader (without touching the files on disk).
for bad, why in [
    ({"tournaments": cfg["tournaments"], "racers": cfg["racers"][:30]}, "exactly 31"),
    ({"tournaments": cfg["tournaments"], "racers": [dict(cfg["racers"][0], id=cfg["racers"][1]["id"])] + cfg["racers"][1:]}, "duplicate"),
    ({"tournaments": cfg["tournaments"], "racers": [dict(cfg["racers"][0], model=9999)] + cfg["racers"][1:]}, "unknown model"),
    ({"tournaments": cfg["tournaments"], "racers": [dict(cfg["racers"][0], car_id=2)] + cfg["racers"][1:]}, "must be >= 90000"),
    ({"tournaments": cfg["tournaments"], "racers": [dict(cfg["racers"][0], color="red")] + cfg["racers"][1:]}, "bad color"),
]:
    try:
        g._load_tournaments_locked(bad)
        check(False, f"invalid tournaments config accepted ({why})")
    except ValueError as exc:
        check(why in str(exc), f"config error message mentions {why!r}: {exc}")
# The failed loads must not have changed the live catalog.
check(len(g.ct_racers) == 31 and g.ct_racers[0]["name"] == "TurboTrent", "failed config loads keep the old racer list")

# ---------------------------------------------------------------------------
# ctgr: roster XML for populateComputerQualification()
# ---------------------------------------------------------------------------
g = server.GameState()
reply = call(g, "ctgr")
check(prop(reply, "s") == "1", "ctgr replies s=1")
root = ET.fromstring(prop(reply, "d"))
check(root.tag == "comp" and len(root) == 31, "ctgr XML has a root with 31 <c> children")
for node, racer in zip(root, g.ct_racers):
    a = node.attrib
    check(node.tag == "c" and int(a["i"]) == racer["id"] and a["u"] == racer["name"]
          and float(a["w"]) == racer["weight"] and float(a["hp"]) == racer["hp"],
          f"ctgr row matches racer {racer['name']} (i, u, w, hp)")

# ---------------------------------------------------------------------------
# ctjt: joining tournaments
# ---------------------------------------------------------------------------
check(call(g, "ctjt", ctid=1) == '"s",1', "ctjt 1 (Amateur) accepted")
check(g.ct_run is not None and g.ct_run["ctid"] == 1 and g.ct_run["rounds_won"] == 0, "ctrun initialised for Amateur")
check(call(g, "ctjt", ctid=2) == '"s",1' and g.ct_run["ctid"] == 2,
      "ctjt 2 (Sport) accepted and initialises a Sport entry")
check(call(g, "ctjt", ctid=3) == '"s",1' and g.ct_run["ctid"] == 3,
      "ctjt 3 (Pro) accepted and initialises a Pro entry")
check(call(g, "ctjt", ctid=0) == '"s",0' and call(g, "ctjt", ctid=99) == '"s",0', "ctjt unknown ids reply 0")
check(g.ct_run["ctid"] == 3, "rejected joins leave the current entry intact")
check(call(g, "ctjt", ctid=1) == '"s",1' and g.ct_run["ctid"] == 1, "rejoining Amateur switches the entry back")

# ---------------------------------------------------------------------------
# ctct: entering the qualifying run (racer number, dial-in, car)
# ---------------------------------------------------------------------------
check(call(g, "ctct", k="", bt="14.5", acid=1) == '"s",-1',
      "ctct rejects a missing racer number")
check(call(g, "ctct", k="12 3", bt="14.5", acid=1) == '"s",-1',
      "ctct rejects a racer number with a space")
g.ct_key = "482"
check(call(g, "ctct", k="123", bt="14.5", acid=1) == '"s",-1', "ctct rejects the wrong racer number")
check(call(g, "ctct", k="482", bt="0", acid=1) == '"s",-1', "ctct rejects a zero dial-in")
check(call(g, "ctct", k="482", bt="-3", acid=1) == '"s",-1', "ctct rejects a negative dial-in")
check(call(g, "ctct", k="482", bt="abc", acid=1) == '"s",-1', "ctct rejects a non-numeric dial-in")
check(call(g, "ctct", k="482", bt="14.5", acid=999) == '"s",-5', "ctct rejects a car the player does not own")
r = call(g, "ctct", k="482", bt="14.5", acid=1)
check(prop(r, "s") == "1", "ctct accepts the issued key, dial-in and owned car")
eng = ET.fromstring(prop(r, "d"))
check(eng.tag == "n2" and "r" in eng.attrib and "f" in eng.attrib, "ctct d is the RaceEngine n2 setup XML")
mt = re.search(r'"t",\[([0-9.,]+)\]', r)
check(mt is not None and len(mt.group(1).split(",")) == 101, "ctct t is a raw 101-value Lingo torque list")
check(g.ct_run["acid"] == 1 and g.ct_run["k"] == "482" and g.ct_run["bt"] == 14.5 and g.ct_run["opponent"] is None,
      "ctct records the car, racer number and dial-in bracket time")
check(prop(r, "d") == g.engine_xml(g.find_car(1)), "ctct engine XML matches the selected car's engine_xml()")

# Impounded car -> -3
g2 = server.GameState()
g2.ct_key = "111"
check(call(g2, "ctjt", ctid=1) == '"s",1', "second state joins Amateur")
car2 = g2.make_car(64, "1565C0")      # make_car already appends to g2.cars
g2.impounded[car2.i] = (car2, 0.0)
g2.cars.remove(car2)
check(call(g2, "ctct", k="111", bt="14.0", acid=car2.i) == '"s",-3', "ctct replies -3 for an impounded car")

# ---------------------------------------------------------------------------
# gettworacerscars: player car, bot virtual car, empty lane, and reversed order
# ---------------------------------------------------------------------------
r = call(g, "gettworacerscars", r1acid=1, r2acid=0)
x = ET.fromstring(prop(r, "d"))
check(x.tag == "n2" and len(x) == 2 and x[0].attrib["i"] == "1" and len(x[1].attrib) == 0,
      "solo qualifying: my car node + empty second node")
r = call(g, "gettworacerscars", r1acid=1, r2acid=90001)
x = ET.fromstring(prop(r, "d"))
check(len(x) == 2 and x[0].attrib["i"] == "1" and x[1].attrib["i"] == "90001", "head-to-head: my car then bot car")
bot1 = g.ct_racers_by_car[90001]
check(x[1].attrib["ci"] == str(bot1["model"]) and x[1].attrib["cc"] == bot1["color"] and x[1].attrib["n"] == bot1["model_name"],
      "bot car node carries the computer racer's model, colour and name")
check(x[1].find("parts") is not None and x[1].find("decals") is not None, "bot car node has parts/decals children")
# Milestone 34: a bot's newly bought car shows immediately even if the cached roster is stale.
live_5001 = g.sim._sim.by_id[5001]
saved_car_5001 = {k: live_5001.get(k) for k in ("model", "model_name", "color")}
live_5001.update({"model": 74, "model_name": "Honda CRX Si", "color": "E0E0E0"})
xl = ET.fromstring(prop(call(g, "gettworacerscars", r1acid=1, r2acid=90001), "d"))
check(xl[1].attrib["ci"] == "74" and xl[1].attrib["cc"] == "E0E0E0" and xl[1].attrib["n"] == "Honda CRX Si"
      and bot1["model"] != 74,
      "gettworacerscars prefers the live sim bot record, so a bought model and paint show in the race view before the cache refreshes")
live_5001.update(saved_car_5001)
r = call(g, "gettworacerscars", r1acid=90001, r2acid=1)
x = ET.fromstring(prop(r, "d"))
check(len(x) == 2 and x[0].attrib["i"] == "90001" and x[1].attrib["i"] == "1",
      "reversed order (human in lane 2): bot car first, my car second")
r = call(g, "gettworacerscars", r1acid=12345, r2acid=67890)
x = ET.fromstring(prop(r, "d"))
check(x[0].attrib.get("i") == "1" and len(x[1].attrib) == 0, "unknown ids fall back to the first car / empty lane")

# ---------------------------------------------------------------------------
# ctrt: opponent profile + distance trace
# ---------------------------------------------------------------------------
# Before ctct there is no entered car -> ctrt refuses.
g3 = server.GameState()
call(g3, "ctjt", ctid=1)
check(call(g3, "ctrt", caid=5001) == '"s",0', "ctrt before ctct (no qualifying entry) replies s=0")
g3.ct_key = "222"
call(g3, "ctct", k="222", bt="13.0", acid=1)

# Bracket-racing handicap: rookie racer 5001 TurboTrent (Scion tC, 161 hp) has bt 15.545;
# g's dial-in is 14.5, so the player's car is the faster bracket car and the opponent must
# leave first: b = 14.5 - 15.545 = -1.045 s (positive b = player leaves first).
r = call(g, "ctrt", caid=5001)
check(prop(r, "s") == "1" and prop(r, "b") == "-1.045",
      f"ctrt replies s=1, b=-1.045 (player faster bracket, opponent leaves first); got b={prop(r, 'b')}")
opp = ET.fromstring(prop(r, "d")).attrib
check(opp["cid"] == "5001" and opp["cacid"] == "90001", "ctrt cid/cacid identify the computer racer and virtual car")
tt5001 = g.ct_racers_by_id[5001]
check(abs(float(opp["bt"]) - float(tt5001["bt"])) < 0.001 and abs(float(opp["rt"]) - float(tt5001["rt"])) < 0.001
      and abs(float(opp["et"]) - float(tt5001["et"])) < 0.001 and abs(float(opp["ts"]) - float(tt5001["ts"])) < 0.01,
      "ctrt stats match rookie racer 5001's roster build")
vals = [float(v) for v in opp["pp"].split(",")]
check(len(vals) > 300 and abs(sum(vals) - 1320.06) < 0.02, "ctrt pp is the full 30 Hz trace ending past 1320 ft")

# Sign checks for the handicap (client: b > 0 starts the player's tree first and delays the
# opponent's green + trace by b seconds; b < 0 starts the opponent's tree first; 0 = together).
check(call(g3, "ctrt", caid=5001) and prop(call(g3, "ctrt", caid=5001), "b") == "-2.545",
      "dial-in 13.0 vs rookie bot 15.545 -> b=-2.545 (faster player, opponent leaves first)")
check(call(g3, "ctct", k="222", bt="12.5", acid=1).startswith('"s",1')
      and prop(call(g3, "ctrt", caid=5001), "b") == "-3.045",
      "dial-in 12.5 vs rookie bot 15.545 -> b=-3.045 (faster player, opponent leaves first)")
check(call(g3, "ctct", k="222", bt="15.545", acid=1).startswith('"s",1')
      and prop(call(g3, "ctrt", caid=5001), "b") == "0",
      "equal dial-ins -> b=0 (both trees together)")
# g's dial-in is 14.5 vs SleeperSeth: b = 14.5 - its roster bt (opponent leaves first when negative).
gus = g.ct_racers_by_id[5011]
gus_b = round(14.5 - float(gus["bt"]), 3)
check(prop(call(g, "ctrt", caid=5011), "b") == str(gus_b) and gus_b < 0,
      f"dial-in 14.5 vs SleeperSeth (bt {gus['bt']}) -> b={gus_b} (opponent leaves first)")
# Both cars finish together when both run their dial-in with equal reaction times:
# player run length from player green = rt + bt_p; opponent = b + rt + bt_o. With b = bt_p - bt_o
# and btd < 0 the player's green is delayed by -b, which gives the same arrival time as well.
for bo in (g.ct_racers[0], g.ct_racers[-1]):
    for bp in (12.0, 13.555, 14.5, 16.2):
        b = round(bp - bo["bt"], 3)
        # Seconds after the start of the tree sequence (T0): player green at 2 + max(0,-b).
        player_green = 2.0 + max(0.0, -b)
        opp_green = 2.0 + max(0.0, b)
        player_finish = player_green + 0.6 + bp
        opp_finish = opp_green + 0.6 + bo["bt"]
        check(abs(player_finish - opp_finish) < 0.0015,
              f"handicap b={b} lines up equal dial-in runs (player {player_finish:.3f}s, bot {opp_finish:.3f}s)")
check(g.ct_run["opponent"] == 5011, "ctrt records the opponent on the entry")
check(call(g, "ctrt", caid=9999) == '"s",0', "ctrt unknown racer replies s=0")

# ---------------------------------------------------------------------------
# ctst: round results, prizes, breakout/foul/tie rules, champion
# ---------------------------------------------------------------------------
def fresh() -> server.GameState:
    s = server.GameState()
    s.ct_key = "333"
    assert call(s, "ctjt", ctid=1) == '"s",1'
    assert call(s, "ctct", k="333", bt="12.5", acid=1).startswith('"s",1')
    return s


def result(reply: str) -> tuple[int, int]:
    assert prop(reply, "s") == "1", reply[:120]
    node = ET.fromstring(prop(reply, "d"))
    return int(node.attrib["w"]), int(node.attrib["b"])


s = fresh()
# ctst without a ctrt opponent is refused.
check(call(s, "ctst", et="12.6", rt="0.4", ts="100") == '"s",0', "ctst without ctrt opponent replies s=0")

# Win round 1: opp 5001 TurboTrent scored total 0.883 + 0.161 = 1.044; player 12.55-12.5+0.4 = 0.45 and no breakout.
s = fresh()
s.ct_key = ""
call(s, "ctct", k="333", bt="12.5", acid=1)
call(s, "ctrt", caid=5001)
r = call(s, "ctst", et="12.55", rt="0.4", ts="101.2")
w, b = result(r)
check((w, b) == (1, 100), f"round win -> w=1, b=100 (got w={w}, b={b})")
check(prop(r, "sk") == s.guid, "ctst echoes sk=guid so the client keeps its session key")
check(s.money == 25100 and s.ct_run["rounds_won"] == 1 and s.ct_run["opponent"] is None,
      "round win credits $100, counts the round and clears the opponent")
check(call(s, "ctst", et="12.6", rt="0.4", ts="100") == '"s",0', "second ctst without a new ctrt is refused")

# Breakout loses even with a faster total.
s = fresh(); s.ct_key = ""; call(s, "ctct", k="333", bt="12.5", acid=1)
call(s, "ctrt", caid=5001)
w, b = result(call(s, "ctst", et="12.4", rt="0.3", ts="102"))
check((w, b) == (0, 0) and s.money == 25000 and s.ct_run["rounds_won"] == 0 and s.ct_run["active"] is False,
      "breakout (et < dial-in) -> w=0, b=0, no money, entry no longer active")

# Red light foul loses.
call(s, "ctrt", caid=5001)
w, b = result(call(s, "ctst", et="12.6", rt="-0.05", ts="100"))
check((w, b) == (0, 0) and s.money == 25000, "red light (rt < 0) -> w=0, b=0")

# Slower dial-in total loses.
call(s, "ctrt", caid=5001)
w, b = result(call(s, "ctst", et="12.55", rt="1.1", ts="100"))
check((w, b) == (0, 0) and s.money == 25000, "slower total (1.1+0.05=1.15 > 1.044) -> w=0, b=0")

# Exact tie loses (client: strictly lower total wins). Opp total for 5001 is 1.044; a player
# running 0.050 over the dial-in needs RT 0.994 to tie, and a hair more to lose on the tie.
call(s, "ctrt", caid=5001)
w, b = result(call(s, "ctst", et="12.55", rt="0.994", ts="100"))
check((w, b) == (0, 0), "tie on total goes against the player -> w=0, b=0")

# Retry without re-joining: ctrt again works (reactivating the entry), then win.
call(s, "ctrt", caid=5001)
check(s.ct_run["active"] is True, "ctrt reactivates an entry that lost its previous run")
w, b = result(call(s, "ctst", et="12.55", rt="0.4", ts="101"))
check((w, b) == (1, 100) and s.money == 25100, "retry after a loss can win $100 without rejoining")

# Invalid telemetry is refused and does not consume the opponent.
call(s, "ctrt", caid=5001)
check(call(s, "ctst", et="abc", rt="0.4", ts="100") == '"s",0', "ctst rejects non-numeric et")
check(call(s, "ctst", et="-1", rt="0.4", ts="100") == '"s",0', "ctst rejects negative et")
check(call(s, "ctst", et="12.55", rt="nan", ts="100") == '"s",0', "ctst rejects NaN rt")
check(s.ct_run["opponent"] == 5001 and s.ct_run["rounds_won"] == 1, "invalid ctst leaves the round pending")

# Full championship run: five wins -> 5 x $100 = $500.
s = fresh(); s.ct_key = ""; call(s, "ctct", k="333", bt="12.5", acid=1)
payouts = []
for rnd in range(5):
    rc = call(s, "ctrt", caid=5001 + rnd)
    check(prop(rc, "s") == "1", f"championship round {rnd + 1}: ctrt ok")
    # Rookie bots 5001-5005 all score between 0.70 and 1.20; dial-in 12.50, run 12.55, rt 0.10 -> total 0.15.
    r = call(s, "ctst", et="12.55", rt="0.1", ts="101")
    payouts.append(result(r))
check(payouts == [(1, 100), (1, 100), (1, 100), (1, 100), (2, 100)], f"championship payouts {payouts}")
check(s.money == 25000 + 500 and s.ct_run["rounds_won"] == 5 and s.ct_run["champion"] is True
      and s.ct_run["active"] is False,
      "five wins credit $500 total and mark the entry champion (inactive)")
check(s.ct_run["acid"] == 1, "entry still remembers the car after the final")
check(call(s, "ctrt", caid=5001) == '"s",0', "champion entry cannot request another opponent")
check(s.money == 25500, "refused ctrt after the final does not change money")

# Rejoining resets the run but keeps the winnings; key is re-issued for each dialog view.
s.ct_key = s.ct_issue_key()
check(len(s.ct_key) == 3 and s.ct_key.isdigit() and 100 <= int(s.ct_key) <= 999, "ct_issue_key returns a 3-digit racer number")
check(call(s, "ctjt", ctid=1) == '"s",1' and s.ct_run["rounds_won"] == 0 and s.ct_run["champion"] is False,
      "rejoining Amateur resets the run")
check(s.money == 25500, "rejoining keeps the money already won")

# ---------------------------------------------------------------------------
# Milestone 27: Sport / Pro difficulty scaling, stacked purses and per-win money
# ---------------------------------------------------------------------------
def fresh_event(ctid: int, bt: str = "12.5") -> server.GameState:
    s = server.GameState()
    s.ct_key = "333"
    assert call(s, "ctjt", ctid=ctid) == '"s",1'
    assert call(s, "ctct", k="333", bt=bt, acid=1).startswith('"s",1')
    return s


def racer_attrs(reply: str) -> dict[str, str]:
    return ET.fromstring(prop(reply, "d")).attrib


# Same rookie 5001 TurboTrent (its roster bt/rt/ET offset): difficulty scaling compresses
# RT excess and ET offset so Pro is faster/tighter than Sport.
raw_s = tournamentsim.scale_stats(g.ct_racers_by_id[5001], 900)
sport_s = tournamentsim.scale_stats(g.ct_racers_by_id[5001], 400)
pro_s = tournamentsim.scale_stats(g.ct_racers_by_id[5001], 100)
check(raw_s["total"] > sport_s["total"] > pro_s["total"] and abs(raw_s["total"] - tt5001["total"]) < 0.001
      and pro_s["rt"] < sport_s["rt"] < raw_s["rt"] and pro_s["et_offset"] < sport_s["et_offset"] < raw_s["et_offset"],
      f"difficulty scaling: Amateur total {raw_s['total']} > Sport {sport_s['total']} > Pro {pro_s['total']}, RT/offset compress with difficulty: raw={raw_s} sport={sport_s} pro={pro_s}")
for ctid, scaled in ((2, sport_s), (3, pro_s)):
    s = fresh_event(ctid)
    rc = call(s, "ctrt", caid=5001)
    a = racer_attrs(rc)
    exp_rt, exp_et, exp_total = f"{scaled['rt']:.3f}", f"{scaled['et']:.3f}", f"{scaled['total']:.3f}"
    check(prop(rc, "s") == "1" and a["rt"] == exp_rt and a["et"] == exp_et and a["bt"] == f"{raw_s['bt']:.3f}"
          and a["ts"] == f"{raw_s['ts']:.2f}" and a["pp"] and prop(rc, "b") == str(round(12.5 - raw_s["bt"], 3)),
          f"ctrt in {cfg['tournaments'][str(ctid)]['name']} returns difficulty-scaled opponent stats (rt={a.get('rt')} et={a.get('et')} bt={a.get('bt')}; expected rt={exp_rt} et={exp_et} bt={raw_s['bt']:.3f})")
    check(abs((float(a["rt"]) + float(a["et"]) - float(a["bt"])) - float(exp_total)) < 0.001,
          f"{cfg['tournaments'][str(ctid)]['name']} scaled total {exp_total}")

# Sport champion: four $80 round wins + stacked final ($80 round + $800 first purse) = $1,200.
# Pro champion: four $150 round wins + stacked final ($150 round + $2,000 first purse) = $2,750.
for ctid, expected, total in (
    (2, [(1, 80), (1, 80), (1, 80), (1, 80), (2, 880)], 1200),
    (3, [(1, 150), (1, 150), (1, 150), (1, 150), (2, 2150)], 2750),
):
    s = fresh_event(ctid)
    got = []
    for rnd in range(5):
        rc = call(s, "ctrt", caid=5001 + rnd)
        check(prop(rc, "s") == "1", f"{cfg['tournaments'][str(ctid)]['name']} round {rnd + 1}: ctrt ok")
        got.append(result(call(s, "ctst", et="12.55", rt="0.1", ts="101")))
    check(got == expected, f"{cfg['tournaments'][str(ctid)]['name']} championship payouts {got} == {expected}")
    check(s.money == 25000 + total and s.ct_run["rounds_won"] == 5 and s.ct_run["champion"] is True
          and s.ct_run["active"] is False,
          f"{cfg['tournaments'][str(ctid)]['name']} champion credits ${total} total and closes the entry (money={s.money})")

# Losing after two wins keeps the two per-round prizes and no first purse.
s = fresh_event(2)
for rnd in range(2):
    call(s, "ctrt", caid=5001 + rnd)
    check(result(call(s, "ctst", et="12.55", rt="0.1", ts="101")) == (1, 80), f"Sport round {rnd + 1} win pays $80")
call(s, "ctrt", caid=5003)
lost = result(call(s, "ctst", et="12.55", rt="2.0", ts="80"))
check(lost == (0, 0) and s.money == 25000 + 160 and s.ct_run["rounds_won"] == 2
      and s.ct_run["champion"] is False and s.ct_run["active"] is False,
      f"losing in Sport round 3 keeps the two $80 wins and pays no first purse: money={s.money} run={s.ct_run}")

# Simulated players: brackets, payout structure and tier choice.
ev_cfg = {int(k): dict(v, id=int(k)) for k, v in cfg["tournaments"].items()}
check(tournamentsim.payout_for_result(ev_cfg[1], 5, True) == 500
      and tournamentsim.payout_for_result(ev_cfg[1], 4, False) == 400,
      "Amateur simulated payout stays $100 per win (5 wins = $500, no extra stacked purse)")
check(tournamentsim.payout_for_result(ev_cfg[2], 5, True) == 1200
      and tournamentsim.payout_for_result(ev_cfg[2], 2, False) == 160
      and tournamentsim.payout_for_result(ev_cfg[3], 5, True) == 2750
      and tournamentsim.payout_for_result(ev_cfg[3], 3, False) == 450,
      "simulated Sport/Pro brackets pay per round win and stack the first purse only on five wins")
# All 100 simulated players form the tournament field (PlayerSim draws each bot's
# bracket against the whole roster); 31 of them are the stock client's ladder seats.
sim_racers = copy.deepcopy(g.sim.players())
sim_by_id = {int(r["id"]): r for r in sim_racers}
for rr in sim_racers:
    rr["wallet"] = 0
cycle_events = []
tier_counts = {"1": 0, "2": 0, "3": 0}
champ_counts = {"1": 0, "2": 0, "3": 0}
for cyc in range(1, 6):
    details = economy.advance_detailed(sim_racers, cyc, 1, activity=lambda r, c: "tournament",
                                       events=ev_cfg)[0]
    results = details["tournaments"]
    check(len(results) == 100 and all(int(v["ctid"]) in (1, 2, 3) for v in results.values()),
          f"bot cycle {cyc}: all 100 simulated players play a simulated enabled-tier bracket")
    for rid, res in results.items():
        e = ev_cfg[int(res["ctid"])]
        exp_prize = tournamentsim.payout_for_result(e, int(res["rounds_won"]), bool(res["champion"]))
        wins_n = int(res["rounds_won"])
        matches = res["matches"]
        check(int(res["prize"]) == exp_prize and len(matches) == (int(e["rounds"]) if res["champion"] else wins_n + 1)
              and (not res["champion"] or wins_n == int(e["rounds"]))
              and all(bool(matches[i]["won"]) == (i < wins_n) for i in range(len(matches))),
              f"bot {rid} cycle {cyc}: prize matches event payout (ctid={res['ctid']} wins={wins_n} champion={res['champion']})")
        if res["champion"]:
            expected_title = (int(e["rounds"]) * int(e["round_prize"]) + int(e["first_prize"])) if e["stack_first_prize"] else (int(e["rounds"]) * int(e["round_prize"]))
            check(int(res["prize"]) == expected_title,
                  f"bot {rid} cycle {cyc}: champion prize {res['prize']} equals {expected_title} (first purse stacks only for Sport/Pro)")
        tier_counts[str(res["ctid"])] += 1
        if res["champion"]:
            champ_counts[str(res["ctid"])] += 1
        # 4.b: chosen tier is the highest enabled tier whose deterministic ability trial reaches threshold.
        order = [3, 2, 1]
        for higher in order[:order.index(int(res["ctid"]))]:
            rate = tournamentsim.ability_title_rate(sim_by_id[rid], sim_racers, higher, ev_cfg[higher], cyc)
            check(rate < tournamentsim.ABILITY_TITLE_RATE,
                  f"bot {rid} cycle {cyc}: did not skip a winnable higher tier {higher} (rate={rate:.3f})")
check(details["total_delta"] == sum(int(v) for v in details["deltas"].values()),
      "bot tournament cycle total delta equals the sum of booked wallet movements")
check(tier_counts["1"] > 0 and tier_counts["2"] > 0 and tier_counts["3"] > 0
      and champ_counts["2"] > 0 and champ_counts["3"] > 0,
      f"simulated bots use all three tiers and win Sport and Pro titles over cycles 1-5: tiers={tier_counts} champions={champ_counts}")
# Rivals-activity bots earn no tournament payout or bracket result.
lobby_details = economy.advance_detailed(sim_racers, 6, 1, activity=lambda r, c: "rivals", events=ev_cfg)[0]
check(lobby_details["deltas"] == {} and lobby_details["tournaments"] == {} and lobby_details["total_delta"] == 0,
      "bots assigned to the Rivals lobby for a cycle get no tournament bracket or payout")

# Snapshot reports the tournament block; dev reset clears the run.
snap = s.snapshot()
check(snap["tournaments"]["racers"] == 31 and snap["tournaments"]["enabled"] == [1, 2, 3], "snapshot exposes tournament catalog summary")
ok, res = s.dev_update({"reset_tournament": True})
check(ok and s.ct_run is None and s.ct_key == "", "dev_update reset_tournament clears the run and key")

# reload_config keeps the racer list and resets any live run.
s = fresh()
ok, res = s.reload_config()
check(ok and len(s.ct_racers) == 31 and s.ct_racers[0]["name"] == "TurboTrent", "reload_config reloads the rookie racer list")
check(s.ct_run is None, "reload_config resets the in-progress tournament run")

# ---------------------------------------------------------------------------
# generateTournamentKey helper PNG
# ---------------------------------------------------------------------------
png = server.render_tournament_key_png("482")
check(png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 100, "helper key image is a PNG")
try:
    from PIL import Image
    import io as _io
    img = Image.open(_io.BytesIO(png))
    check(img.size == (148, 38) and img.mode == "RGBA", f"helper key PNG is 148x38 RGBA (got {img.size} {img.mode})")
except ImportError:
    pass

if FAILS:
    print(f"TOURNAMENTS: {len(FAILS)} failure(s)")
    raise SystemExit(1)
print("TOURNAMENTS OK: 31 computer racers; Amateur ($100/win, $500 total), Sport ($80/win + $800 stacked, $1,200), Pro ($150/win + $2,000 stacked, $2,750); difficulty scaling, ctrt trace, ctst payouts and simulated bot brackets")
