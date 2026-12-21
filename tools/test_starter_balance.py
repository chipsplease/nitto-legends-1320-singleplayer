"""Offline checks for the beginner-car balance (Milestone 15 follow-up; all three starter cars).

Run:  python nitto1320/tools/test_starter_balance.py
Uses the real mock/server.py plus the recovered client RaceEngine driver
(work/research/sim_race_client.js) when Node.js is available. No game client needed.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))

import server  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def http(g: server.GameState, action: str, **params: object) -> str:
    return g.handle_http(action, {k: [str(v)] for k, v in params.items()})


newplayer = json.loads((ROOT / "mock" / "newplayer.json").read_text(encoding="utf-8"))
check(newplayer.get("starter_models") == [13, 1, 47],
      f"starter showroom models are still tC, Integra GSR, Sentra SE-R: {newplayer.get('starter_models')}")

dealer = json.loads((ROOT / "mock" / "dealer.json").read_text(encoding="utf-8"))
models = {int(m["id"]): m for m in dealer["models"]}
notes = dealer.get("_notes") or {}
check("stock_torque" in notes and "Models 1 Acura Integra GSR and 47 Nissan Sentra SE-R" in notes["stock_torque"]
      and "NOT recovered original server data" in notes["stock_torque"],
      "dealer notes label all three starter calibrations as mock placeholders, not recovered server data")

expected = {
    13: {
        "name": "Scion tC", "weight": 3060, "radius": 1.0625,
        "gears": [3.538, 2.045, 1.333, 0.972, 0.775, 0.0], "final": 4.235,
        "peak_tq": 176.0, "peak_rpm": 2400, "end_tq": 20.0,
        "dyno_tq": (177.76, 2400), "dyno_hp": (108.76, 4000),
        "samples": {1000: 140.8, 2400: 176.0, 4000: 141.39, 6500: 20.0},
        "sim": {3600: (16.267, 82.90, 4), 4500: (15.767, 85.90, 4), 5000: (15.70, 86.07, 3),
                5500: (15.80, 85.45, 3), 5900: (16.067, 83.21, 3), 6500: (16.70, 76.36, 2)},
        "label": "old 0.10.09 tutorial video",
    },
    1: {
        "name": "Acura Integra GSR", "weight": 2600, "radius": 1.0208,
        "gears": [3.23, 1.9, 1.269, 0.966, 0.714, 0.0], "final": 4.4,
        "peak_tq": 140.0, "peak_rpm": 2600, "end_tq": 24.0,
        "dyno_tq": (141.4, 2600), "dyno_hp": (90.56, 4200),
        "samples": {1000: 112.0, 2600: 140.0, 4000: 117.48, 6500: 24.0},
        "sim": {3600: (16.667, 81.36, 4), 4500: (16.10, 84.35, 4), 5000: (16.00, 84.69, 3),
                5500: (16.067, 84.30, 3), 5900: (16.267, 82.62, 3), 6500: (16.733, 76.65, 2)},
        "label": "beginner-car balance",
    },
    47: {
        "name": "Nissan Sentra SE-R", "weight": 2600, "radius": 0.9792,
        "gears": [3.333, 1.955, 1.286, 0.926, 0.733, 0.0], "final": 4.167,
        "peak_tq": 140.0, "peak_rpm": 2600, "end_tq": 21.0,
        "dyno_tq": (141.4, 2600), "dyno_hp": (90.04, 4100),
        "samples": {1000: 112.0, 2600: 140.0, 4000: 116.9, 6500: 21.0},
        "sim": {3600: (16.70, 80.58, 4), 4500: (16.067, 84.11, 4), 5000: (16.00, 84.52, 3),
                5500: (16.067, 84.08, 3), 5900: (16.267, 82.26, 3), 6500: (16.833, 75.50, 2)},
        "label": "beginner-car balance",
    },
}

for mid, exp in expected.items():
    m = models[mid]
    st = m.get("stock_torque") or {}
    check(m["name"] == exp["name"] and m["weight"] == exp["weight"],
          f"model {mid} is still {exp['name']} at {exp['weight']} lb")
    check(st.get("peak_tq") == exp["peak_tq"] and st.get("peak_rpm") == exp["peak_rpm"]
          and st.get("end_tq") == exp["end_tq"] and st.get("redline") == 6500
          and st.get("low_fraction") == 0.75 and st.get("start_fraction") == 0.80
          and st.get("falloff_exp") == 1.6,
          f"{exp['name']} stock_torque parameters: {st}")
    src = str(st.get("source", ""))
    if mid in (1, 47):
        check("not dip under 16.0" in src or "at or above 16.0" in src,
              f"{exp['name']} calibration source records the 16.0 s balance floor")
    check("NOT recovered original server data" in src and exp["label"] in src,
          f"{exp['name']} calibration source labels its basis and mock status: {src[:120]}")
    check(m["gears"]["ratios"] == exp["gears"] and m["gears"]["final"] == exp["final"],
          f"{exp['name']} stock ratios/final drive are unchanged: {m['gears']}")

g = server.GameState()
sim_input = {}
for mid, exp in expected.items():
    car = g.make_car(mid, "111111", select=False)
    prof = g.vehicle_profile(car)
    check((prof["weight"], prof["tire_radius"], prof["gears"], prof["final"]) ==
          (float(exp["weight"]), exp["radius"], exp["gears"], exp["final"]),
          f"{exp['name']} profile keeps weight/radius/stock gears: {prof['weight']} {prof['tire_radius']} {prof['gears']} {prof['final']}")
    check(prof["peak_tq"] == exp["peak_tq"] and prof["peak_rpm"] == exp["peak_rpm"]
          and prof["stock_redline"] == 6500 and prof["redline"] == 6500 and prof["shift_rpm"] == 6200
          and prof["torque_scale"] == 1.0 and prof["hpi"] == 0.0 and prof["et"] == 1 and prof["grip"] == 1.05,
          f"{exp['name']} profile uses the calibrated stock curve and otherwise stock physics: "
          f"peak {prof['peak_tq']}@{prof['peak_rpm']} red {prof['redline']} grip {prof['grip']}")
    tq = g.torque_values(car)
    sm = {rpm: tq[rpm // 100] for rpm in exp["samples"]}
    check(len(tq) == 101 and sm == exp["samples"],
          f"{exp['name']} 101-point torque curve samples: {sm}")
    dy = g.simulate_dyno(car)
    check((dy["peak_tq"]["tq"], dy["peak_tq"]["rpm"]) == exp["dyno_tq"]
          and (dy["peak_hp"]["hp"], dy["peak_hp"]["rpm"]) == exp["dyno_hp"],
          f"{exp['name']} dyno prediction: {dy['peak_tq']['tq']}@{dy['peak_tq']['rpm']} / "
          f"{dy['peak_hp']['hp']}@{dy['peak_hp']['rpm']}")
    rep = http(g, "practice", acid=car.i)
    import re
    mm = re.search(r'"t",\[([0-9.,]+)\]', rep)
    vals = [float(v) for v in mm.group(1).split(",")] if mm else []
    check(mm is not None and len(vals) == 101 and vals == tq,
          f"{exp['name']} practice reply carries the calibrated 101-value torque list")
    attrs = {
        "r": str(int(prof["weight"])), "v": "0.0000", "a": str(prof["stock_redline"]), "n": str(prof["redline"]),
        "o": str(prof["rev_limit"]), "s": str(prof["tire_radius"]), "b": "0", "p": str(prof["grip"]),
        "c": "0", "e": "0", "d": "N", "f": str(prof["gears"][0]), "g": str(prof["gears"][1]),
        "h": str(prof["gears"][2]), "i": str(prof["gears"][3]), "j": str(prof["gears"][4]),
        "k": str(prof["gears"][5]), "l": str(prof["final"]), "q": "0", "m": "0", "t": "0", "u": "0",
        "w": "0.0000", "x": "16.00", "y": "16.00", "z": "16.00", "aa": "4", "ab": "16", "ac": "0.000",
        "ad": "0", "ae": "120", "af": "140", "ag": "110", "ah": "130", "ai": "160", "aj": "0", "ak": "0",
        "al": "0", "am": "0", "an": "0", "ao": "100", "ap": "0", "at": "100", "au": "100", "av": "0",
        "aw": "100", "ax": "0", "aq": "0", "ar": "0", "as": "0", "es": "1", "sl": str(prof["shift_rpm"]),
        "sg": "0", "rc": "1", "tmp": "0",
    }
    case = {"attrs": attrs, "torque": tq,
            "cases": [{"name": f"sr{sr}", "stageBack": 1.65, "reactionMs": 601, "shiftRpm": sr, "dtMs": 33.3333333}
                      for sr in (3600, 4500, 5000, 5500, 5900, 6500)]}
    sim_input[mid] = case

node = shutil.which("node")
if node:
    runs = {}
    for mid, case in sim_input.items():
        tmp = ROOT / "work" / "research" / f"_test_starter_{mid}_sim.json"
        tmp.write_text(json.dumps(case), encoding="utf-8")
        try:
            out = subprocess.check_output(
                [node, str(ROOT / "work" / "research" / "sim_race_client.js"), str(tmp)],
                text=True, timeout=60,
            )
            runs[mid] = {r["name"]: r for r in json.loads(out)}
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
    for mid, exp in expected.items():
        res = runs[mid]
        for sr, (et, ts, gear) in exp["sim"].items():
            r = res[f"sr{sr}"]
            check(abs(r["et"] - et) <= 0.01 and abs(r["ts"] - ts) <= 0.08 and r["finishGear"] == gear,
                  f"{exp['name']} sr{sr}: {r['et']} s @ {r['ts']} mph gear {r['finishGear']} "
                  f"(expected {et} @ {ts} gear {gear})")
        r36, r59, r65 = res["sr3600"], res["sr5900"], res["sr6500"]
        check(r36["finishGear"] == 4 and 16.2 <= r36["et"] <= 16.75 and 80.4 <= r36["ts"] <= 83.3,
              f"{exp['name']} ~3,600 rpm shifts land in 4th in the 16s: {r36['et']} @ {r36['ts']} g{r36['finishGear']}")
        check(16.0 <= r59["et"] <= 16.4 and 81.8 <= r59["ts"] <= 83.6 and r59["finishGear"] == 3,
              f"{exp['name']} ~5,900 rpm shifts land around 16.1-16.3 s: {r59['et']} @ {r59['ts']} g{r59['finishGear']}")
        check(r65["et"] >= 16.5 and r65["ts"] < 80,
              f"{exp['name']} redline shifts no longer produce a fast pass: {r65['et']} @ {r65['ts']}")
        floor = 15.65 if mid == 13 else 15.99
        check(min(r["et"] for r in res.values()) >= floor,
              f"{exp['name']} has no pass under {floor} s across the tested shift points: "
              f"{min(r['et'] for r in res.values())}")
    p59 = {mid: runs[mid]["sr5900"]["et"] for mid in (13, 1, 47)}
    p36 = {mid: runs[mid]["sr3600"]["et"] for mid in (13, 1, 47)}
    check(p59[13] < p59[1] and p59[1] <= p59[47] + 1e-9 and max(p59.values()) - min(p59.values()) <= 0.25,
          f"~5,900 rpm balance keeps tC ahead of Integra/Sentra, all within 0.25 s: {p59}")
    check(p36[13] < p36[1] < p36[47] and max(p36.values()) - min(p36.values()) <= 0.5,
          f"~3,600 rpm balance keeps the three starters within 0.5 s, tC quickest: {p36}")
    for label, mid in (("Scion tC", 13), ("Acura Integra GSR", 1), ("Nissan Sentra SE-R", 47)):
        res = runs[mid]
        print(f"{label}: " + "; ".join(
            f"{sr} rpm {res['sr' + str(sr)]['et']} s @ {res['sr' + str(sr)]['ts']} mph g{res['sr' + str(sr)]['finishGear']}"
            for sr in (3600, 4500, 5000, 5500, 5900, 6500)))
else:
    print("Node.js not found: skipped recovered-RaceEngine simulation checks")

if FAILS:
    print(f"STARTER BALANCE FAILED: {len(FAILS)} check(s) failed")
    sys.exit(1)
print("STARTER BALANCE OK: all three starters use labelled mock stock curves, sit around 16.1-16.4 s at normal shift points, and keep their sourced/stock gear ratios")
