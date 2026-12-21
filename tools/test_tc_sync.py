"""Offline checks for the Milestone 14 stock Scion tC old-video calibration.

Run:  python nitto1320/tools/test_tc_sync.py
Uses the real mock/server.py plus the recovered client RaceEngine driver
(work/research/sim_race_client.js) when Node.js is available. No game client needed.
"""
from __future__ import annotations

import json
import re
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


dealer = json.loads((ROOT / "mock" / "dealer.json").read_text(encoding="utf-8"))
tc_model = next(m for m in dealer["models"] if int(m["id"]) == 13)
st = tc_model.get("stock_torque") or {}
check(st.get("peak_tq") == 176.0 and st.get("peak_rpm") == 2400 and st.get("end_tq") == 20.0,
      f"dealer.json model 13 carries the fitted stock_torque curve: {st}")
check("NOT recovered original server data" in str(st.get("source", ""))
      and "16.340" in str(st.get("source", "")) and "14.213" in str(st.get("source", "")),
      "stock_torque source labels it as a mock calibration, not recovered server data")
notes = dealer.get("_notes") or {}
check("stock_torque" in notes and "161 hp" in notes["stock_torque"] and "NOT recovered" in notes["stock_torque"],
      "dealer.json notes keep the real-world 2007 tC reference and the mock-source warning")

g = server.GameState()
tc = g.make_car(13, "111111", select=True)
prof = g.vehicle_profile(tc)
check((prof["weight"], prof["peak_tq"], prof["peak_rpm"], prof["stock_redline"], prof["redline"]) ==
      (3060.0, 176.0, 2400, 6500, 6500),
      f"stock tC profile uses the calibrated curve peak (got {prof['peak_tq']} @ {prof['peak_rpm']}, red {prof['redline']})")
check(prof["gears"] == [3.538, 2.045, 1.333, 0.972, 0.775, 0.0] and prof["final"] == 4.235,
      "stock tC keeps the sourced stock gear ratios and final drive")
check(prof["torque_scale"] == 1.0 and prof["hpi"] == 0.0 and prof["et"] == 1 and prof["grip"] == 1.05,
      "stock tC is otherwise unmodified (no torque scaling, NA, stock grip)")
curve = prof.get("torque_curve") or {}
check(abs(float(curve.get("end_fraction", 0)) - 20.0 / 176.0) < 1e-5
      and float(curve.get("low_fraction", 0)) == 0.75
      and float(curve.get("start_fraction", 0)) == 0.80
      and float(curve.get("falloff_exp", 0)) == 1.6,
      f"profile exposes the torque curve shape: {curve}")

tq = g.torque_values(tc)
check(len(tq) == 101, "torque_values still returns 101 points")
samples = {rpm: tq[rpm // 100] for rpm in (1000, 2000, 2400, 4000, 5000, 6000, 6500, 6700)}
check(samples == {1000: 140.8, 2000: 165.94, 2400: 176.0, 4000: 141.39, 5000: 100.73,
                  6000: 49.31, 6500: 20.0, 6700: 10.0},
      f"stock tC torque curve has the expected calibrated shape: {samples}")
check(max(tq) == 176.0 and tq.index(176.0) == 24, "stock tC torque peaks at 176.0 lb-ft @ 2400 rpm")

dyno = g.simulate_dyno(tc)
check(dyno["peak_tq"]["rpm"] == 2400 and abs(dyno["peak_tq"]["tq"] - 177.76) < 0.05,
      f"client dyno math peaks at 2400 rpm: {dyno['peak_tq']}")
check(dyno["peak_hp"]["rpm"] == 4000 and abs(dyno["peak_hp"]["hp"] - 108.76) < 0.05,
      f"client dyno math peaks at 4000 rpm: {dyno['peak_hp']}")

# Models outside the three calibrated starters keep the generic mock curve untouched.
other = g.make_car(3, "111111", select=False)       # Ford Mustang GT, 4.0L V6
op = g.vehicle_profile(other)
check(op["torque_curve"] is None and op["peak_tq"] == 312.0 and op["peak_rpm"] == 4600,
      f"generic models keep the old mock engine curve: {op['peak_tq']} @ {op['peak_rpm']}")
otq = g.torque_values(other)
check(otq[46] == 312.0 and otq[65] == round(312.0 * 0.82, 2),
      "generic model curve still peaks at 4600 and holds 82% at 6500")

# Practice reply carries the calibrated torque list; no protocol shape changed.
rep = http(g, "practice", acid=tc.i)
check(rep.startswith('"s",1,"d",\'<n2 r="3060" v="0.0000" a="6500" n="6500" o="6700" s="1.0625"'),
      f"practice XML still starts with the same n2 attributes: {rep[:120]}")
m = re.search(r'"t",\[([0-9.,]+)\]', rep)
check(m is not None and len(m.group(1).split(",")) == 101, "practice reply still returns a raw 101-value torque list")
vals = [float(v) for v in m.group(1).split(",")] if m else []
check(vals == tq, "practice reply torque list equals the server's calibrated stock tC curve")

# Optional: run the recovered client RaceEngine driver with the server's real profile/torque data.
node = shutil.which("node")
if node:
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
    cases = [{"name": f"sr{sr}", "stageBack": 1.65, "reactionMs": 601, "shiftRpm": sr, "dtMs": 33.3333333}
             for sr in (3600, 5900, 6500)]
    tmp = ROOT / "work" / "research" / "_test_tc_sim_input.json"
    tmp.write_text(json.dumps({"attrs": attrs, "torque": tq, "cases": cases}), encoding="utf-8")
    try:
        out = subprocess.check_output(
            [node, str(ROOT / "work" / "research" / "sim_race_client.js"), str(tmp)],
            text=True, timeout=60,
        )
        res = {r["name"]: r for r in json.loads(out)}
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    r36, r59, r65 = res["sr3600"], res["sr5900"], res["sr6500"]
    # Old clip: 16.340 s @ 83.110 mph in 4th, shifts ~25/45/68-69 mph at ~3,600 rpm.
    check(16.15 <= r36["et"] <= 16.45 and 82.5 <= r36["ts"] <= 83.4 and r36["finishGear"] == 4,
          f"3,600 rpm shifts match the old clip: {r36['et']} s @ {r36['ts']} mph gear {r36['finishGear']}")
    # Live 1.003 pass was ET 14.213 s, consistent with shifting near 5,900 rpm; it must now land near the clip.
    check(15.95 <= r59["et"] <= 16.35 and 82.5 <= r59["ts"] <= 83.8,
          f"~5,900 rpm shifts now land near the old clip: {r59['et']} s @ {r59['ts']} mph gear {r59['finishGear']}")
    check(r65["et"] >= 16.3 and r65["ts"] < 85,
          f"full-redline shifts no longer produce a 13.9 s / 100 mph pass: {r65['et']} s @ {r65['ts']} mph")
    print(f"Node sim: sr3600 {r36['et']} @ {r36['ts']} mph g{r36['finishGear']}; "
          f"sr5900 {r59['et']} @ {r59['ts']} mph g{r59['finishGear']}; "
          f"sr6500 {r65['et']} @ {r65['ts']} mph g{r65['finishGear']}")
else:
    print("Node.js not found: skipped recovered-RaceEngine simulation checks")

if FAILS:
    print(f"TC SYNC FAILED: {len(FAILS)} check(s) failed")
    sys.exit(1)
print("TC SYNC OK: stock Scion tC calibrated so 3,600 rpm (4th gear) and ~5,900 rpm passes both land near 16.1-16.3 s @ ~83 mph")
