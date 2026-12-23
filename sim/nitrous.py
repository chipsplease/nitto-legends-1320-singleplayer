"""Nitrous oxide rules shared by the mock server and the simulated players.

Client-sourced facts (Nitto Legends build 1.003, decompiled Lscr-102.js / Lscr-103.js,
RaceControls.as, TutorialData.as and the Repair Shop DoAction):

* engine XML fields: q = NOS hp (parseInt), m = nitrous remaining, t = tank size;
* holding Right Arrow or D injects continuously; a gauge shows remaining / tank;
* in gear the shot adds hp = min(q, q * rpm / stockRedLine / 1.25) while fuel lasts,
  and fuel drops by q / 10000 * 2 per engine tick (about 0.006 * q lb per second at 30 Hz);
* spraying in neutral burns fuel without adding power;
* nitrous pressure above the internals' durability adds engine stress / damage risk;
* installed bottles and nozzles are refilled at the Repair Shop, and the 11 Jan 2008
  release notes say members get a 15% discount on repair-shop costs including nitrous refills.

Everything else here (shot-to-ET estimate for bots, bot consumption, mock refill price,
mock wear load) is a placeholder for this singleplayer revival, not recovered server data.
"""
from __future__ import annotations

import math

# Real client part-category slots chosen for the two nitrous component groups.
# 112 has the nitrous bottle + gauge icon in devclient/cache/partCategories/112.swf.
NITROUS_TANK_CAT = 112
NITROUS_SHOT_CAT = 103

# Mock refill pricing at the Repair Shop: charged only for nitrous actually missing.
REFILL_CASH_PER_LB = 4.0
REFILL_POINTS_DIVISOR = 25.0

# Bot performance model (placeholder): one pass uses q * et * 0.006 lb when the bottle
# can cover it; a partly filled bottle gives a proportionate power gain for that pass.
CLIENT_LB_PER_SEC_PER_HP = 0.006
BOT_SHOT_AVG_FACTOR = 0.6
# Mock extra engine load from nitrous use: used lb * (shot / 100) * this factor,
# added to the race wear multiplier and capped at +1.5x.
WEAR_LOAD_PER_LB_SHOT = 0.02
WEAR_LOAD_CAP = 1.5


def complete(shot: float, tank: float) -> bool:
    return float(shot or 0.0) > 0.0 and float(tank or 0.0) > 0.0


def refill_price(missing_lb: float) -> tuple[int, int]:
    """Mock Repair Shop refill price for the missing nitrous amount (cash, points)."""
    try:
        missing = max(0.0, float(missing_lb))
    except (TypeError, ValueError):
        missing = 0.0
    if missing <= 0.005:
        return 0, 0
    cash = int(math.ceil(missing * REFILL_CASH_PER_LB - 1e-9))
    points = int(math.ceil(cash / REFILL_POINTS_DIVISOR)) if cash > 0 else 0
    return cash, points


def pass_use_lb(shot: float, et: float) -> float:
    """Client consumption rate applied over one simulated pass (mock pass estimate)."""
    return max(0.0, CLIENT_LB_PER_SEC_PER_HP * float(shot or 0.0) * max(0.0, float(et or 0.0)))


def boost_stats(weight: float, hp: float, et_offset: float, shot: float,
                fraction: float = 1.0) -> dict[str, float]:
    """Mock naturally-aspirated-style cube-root ET/TS with an average nitrous shot added.

    ``fraction`` is the share of the pass the bottle can cover (0..1). The shot adds
    BOT_SHOT_AVG_FACTOR * shot * fraction hp, then the same roster formulas recompute
    bracket time, trap speed and ET. Placeholder numbers for bot pacing only.
    """
    w = max(1200.0, float(weight or 3000.0))
    base_hp = max(30.0, float(hp or 150.0))
    frac = max(0.0, min(1.0, float(fraction or 0.0)))
    added = BOT_SHOT_AVG_FACTOR * max(0.0, float(shot or 0.0)) * frac
    eff_hp = base_hp + added
    bt = ((w / eff_hp) ** (1.0 / 3.0)) * 5.825
    ts = ((eff_hp / w) ** (1.0 / 3.0)) * 234.0
    off = max(0.0, float(et_offset or 0.0))
    return {
        "added_hp": round(added, 3),
        "hp": round(eff_hp, 2),
        "bt": round(bt, 3),
        "et": round(bt + off, 3),
        "ts": round(ts, 2),
    }


def wear_load(used_lb: float, shot: float) -> float:
    """Mock extra wear multiplier from nitrous sprayed during one race (0 .. WEAR_LOAD_CAP)."""
    try:
        used = max(0.0, float(used_lb or 0.0))
        hp = max(0.0, float(shot or 0.0))
    except (TypeError, ValueError):
        return 0.0
    return min(WEAR_LOAD_CAP, used * (hp / 100.0) * WEAR_LOAD_PER_LB_SHOT)
