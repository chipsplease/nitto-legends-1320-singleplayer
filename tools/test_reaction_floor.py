"""Offline checks for the original 0.500 s reaction-time floor (mock simulator fix).

Run:  python nitto1320/tools/test_reaction_floor.py

The stock client's tree has a 0.500 s amber3-to-green baseline, so a reaction time
below 0.500 s is impossible (user report: dashboard showed 0.427 s).  Covers:
* simulated race-day performance never dips under 0.500 s;
* ledger.record_time clamps any sub-0.500 input;
* old saves with pre-floor best_rt / slips are repaired once on load, recomputing
  the personal best from the clamped retained feed, and the repair is stable;
* the shipped rookies config and roster generator keep every driver RT >= 0.5 s.
"""
from __future__ import annotations

import copy
import json
import random
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "sim"))

import economy  # noqa: E402
import ledger  # noqa: E402
import playersim  # noqa: E402
import roster  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def rc(rid: int, sc: int = 0, wallet: int = 1000) -> dict:
    return {"id": rid, "name": f"Bot{rid}", "sc": sc, "wallet": wallet, "model": 1,
            "model_name": "Test Car", "et": 15.0, "rt": 0.7, "ts": 90.0, "color": "888888"}


# 1. Race-day performance never beats the 0.500 s baseline.
check(economy.BOT_RACE_RT_FLOOR == 0.5, "economy defines the 0.500 s reaction floor")
lowest = 9.0
for base in (0.5, 0.52, 0.525, 0.55, 0.7, 0.94):
    r = {"rt": base, "et": 14.0, "ts": 90.0}
    for i in range(400):
        perf = economy.race_performance(r, random.Random(f"floor-{base}-{i}"))
        lowest = min(lowest, perf["rt"])
        if perf["rt"] < 0.5:
            check(False, f"race_performance produced rt {perf['rt']} below 0.500 for base {base}")
            break
check(lowest >= 0.5 and abs(lowest - 0.5) < 1e-9,
      f"jittered reaction times are clamped at 0.500 s (lowest sample {lowest:.3f})")

# 2. Shipped roster configs keep every driver above the floor.
cfg = json.loads((ROOT / "sim" / "tournaments.json").read_text(encoding="utf-8"))
check(all(float(r.get("rt", 0)) >= 0.5 for r in cfg.get("racers", [])),
      "tournaments.json racers all have RT >= 0.500 s")
rookies = roster.generate_rookies("reaction-floor-seed")
check(all(float(r.get("rt", 0)) >= 0.5 for r in rookies["racers"]),
      "newly generated rookie bots all have RT >= 0.500 s")

# 3. record_time clamps sub-floor input and keeps total = rt + et.
start = 1_800_000_000.0
locs = ledger.load_locations()
a = rc(6001, sc=0)
b = rc(6002, sc=0)
led = ledger.new([a, b], start)
ledger.record_time(led, a, {"rt": 0.427, "et": 13.000, "ts": 90.0}, start + 1, 1, "rivals")
bot = led["bots"]["6001"]
slip = led["times"][-1]
check(bot["best_rt"] == 0.5 and slip["rt"] == 0.5 and slip["total"] == 13.5,
      f"record_time clamps 0.427 to 0.500 and recomputes total: best_rt={bot['best_rt']} slip={slip['rt']}/{slip['total']}")

# 4. Old-save repair: pre-floor slips and personal bests are fixed once from the retained feed.
legacy = ledger.new([a, b], start + 100)
ledger.record_time(legacy, a, {"rt": 0.530, "et": 13.500, "ts": 90.0}, start + 101, 1, "tournament")
ledger.record_time(legacy, b, {"rt": 0.500, "et": 13.100, "ts": 91.0}, start + 102, 1, "tournament")
ledger.record_time(legacy, a, {"rt": 0.500, "et": 13.000, "ts": 90.0}, start + 103, 1, "tournament")
# Simulate a save written before the floor: corrupt the retained slips and personal bests.
legacy["times"][0]["rt"] = 0.430
legacy["times"][0]["total"] = round(0.430 + 13.500, 3)
legacy["times"][1]["rt"] = 0.427
legacy["times"][1]["total"] = round(0.427 + 13.100, 3)
legacy["times"][2]["rt"] = 0.475
legacy["times"][2]["total"] = round(0.475 + 13.000, 3)
legacy["bots"]["6001"]["best_rt"] = 0.427
legacy["bots"]["6001"]["last_rt"] = 0.430
legacy["bots"]["6001"]["best_total"] = round(0.427 + 13.500, 3)
legacy["bots"]["6002"]["best_rt"] = 0.470
legacy["bots"]["6002"]["last_rt"] = 0.470
legacy.pop("teams", None)
fixed, changed = ledger.ensure_racers(copy.deepcopy(legacy), [a, b], start + 200)
check(changed is True, "loading pre-floor reaction data reports a migration change")
slips = fixed["times"]
check([t["rt"] for t in slips] == [0.5, 0.5, 0.5]
      and [t["total"] for t in slips] == [14.0, 13.6, 13.5],
      f"pre-floor slips are clamped to 0.500 and totals recomputed: {[(t['rt'], t['total']) for t in slips]}")
b1, b2 = fixed["bots"]["6001"], fixed["bots"]["6002"]
check(b1["best_rt"] == 0.5 and b1["last_rt"] == 0.5 and b2["best_rt"] == 0.5 and b2["last_rt"] == 0.5,
      f"pre-floor personal best/last reactions are rebuilt at/above 0.500: 6001={b1['best_rt']}/{b1['last_rt']} 6002={b2['best_rt']}/{b2['last_rt']}")
check(b1["best_rt_seq"] in (slips[0]["seq"], slips[2]["seq"]) and b1["best_rt_at"] is not None,
      "rebuilt best_rt points at the retained slip that produced it")
snap = ledger.snapshot(fixed, [a, b], locs, generated_at=start + 200)
check(snap["totals"]["fastest_rt"] is not None and snap["totals"]["fastest_rt"] >= 0.5,
      f"dashboard quickest reaction totals never go below 0.500: {snap['totals']['fastest_rt']}")
fixed2, changed2 = ledger.ensure_racers(copy.deepcopy(fixed), [a, b], start + 201)
check(changed2 is False and fixed2["times"] == fixed["times"]
      and fixed2["bots"]["6001"]["best_rt"] == fixed["bots"]["6001"]["best_rt"],
      "a repaired reaction ledger is stable on the next load (no repeated migration)")

# 5. Pre-floor bot with no retained slips gets the baseline floor instead of an impossible value.
legacy2 = ledger.new([a], start + 300)
legacy2["bots"]["6001"]["best_rt"] = 0.250
legacy2["bots"]["6001"]["last_rt"] = 0.250
legacy2.pop("teams", None)
fixed3, changed3 = ledger.ensure_racers(legacy2, [a], start + 301)
check(changed3 and fixed3["bots"]["6001"]["best_rt"] == 0.5 and fixed3["bots"]["6001"]["last_rt"] == 0.5,
      "a pre-floor best with no retained slips falls back to the 0.500 s floor")

# 6. End-to-end PlayerSim load repairs the saved file once.
tmp = Path(tempfile.mkdtemp(prefix="nitto_floor_"))
save = tmp / "playersim.json"
clock = [1_800_100_000.0]
p1 = playersim.PlayerSim(save_path=save, now_fn=lambda: clock[0])
p1.tick()
data = json.loads(save.read_text(encoding="utf-8"))
rid0 = next(iter(data["ledger"]["bots"]))
data["ledger"]["bots"][rid0]["best_rt"] = 0.427
data["ledger"]["bots"][rid0]["last_rt"] = 0.427
for t in data["ledger"]["times"]:
    t["rt"] = max(0.0, float(t["rt"]) - 0.2)
save.write_text(json.dumps(data), encoding="utf-8")
clock[0] += 10
p2 = playersim.PlayerSim(save_path=save, now_fn=lambda: clock[0])
check(p2.loaded_from_save and p2.ledger["bots"][rid0]["best_rt"] >= 0.5
      and all(float(t["rt"]) >= 0.499 for t in p2.ledger["times"]),
      "PlayerSim load repairs sub-0.500 reaction data in the live save format")

print("REACTION FLOOR OK" if not FAILS else f"REACTION FLOOR FAILED: {len(FAILS)} check(s)")
sys.exit(1 if FAILS else 0)
