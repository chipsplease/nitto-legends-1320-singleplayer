"""Marketplace tournament rules shared by human and simulated 24/7 Computer Tournaments.

Milestone 27 (mock placeholders on top of client art / formulas, not recovered server data):

* Three original events are enabled: Amateur (difficulty 900), Sport (400), Pro (100).
* Original client art gives the headline purses - Amateur 1st $500 / round $50, Sport
  1st $800 / round $80, Pro 1st $2,000 / round $150 - and the original game guide says
  an anytime tournament pays a prize for every round passed "in addition to a first
  place purse".  The user chose $80 per Sport win and stacking the first-place purse on
  top of per-win money for Sport and Pro:
    - Amateur keeps the earlier user-confirmed mock payout: $100 per win, $100 for the
      final (5 wins = $500 total, no separate extra purse; stack_first_prize=False).
    - Sport: $80 per win, plus $800 when the fifth/final round is won -> $1,200 total.
    - Pro: $150 per win, plus $2,000 when the fifth/final round is won -> $2,750 total.
* Difficulty scaling uses the client's own difficulty ranges in
  ``populateComputerQualification(difficulty)``:
      RT extra over 0.500 s: 0 .. difficulty / 2000
      ET extra over bracket time: 0 .. (100 + difficulty) / 1000
  A racer's current built RT excess (above 0.500 s) and ET offset are compressed by the
  event's span relative to Amateur, so the same car/build keeps its relative strength
  while the field gets quicker and tighter as difficulty drops: Amateur (900) is
  unchanged, Sport (400) compresses RT excess to 4/9 and ET offset to 1/2, Pro (100)
  compresses RT excess to 1/9 and ET offset to 1/5.  Pro opponents are therefore always
  at least as fast and consistent as their Sport/Amateur versions.  Human ctrt/ctst
  replies use these deterministic scaled stats; simulated brackets add a seeded
  per-round variation inside the client's difficulty span so several bots can win over
  time and upsets happen more often in Amateur than in Pro.
* Simulated players (user choices 4.b and 5.a): each tournament-activity bot estimates
  whether it can realistically win each enabled tier by playing deterministic ability
  trials (same bracket model, about 20% title rate threshold), enters the highest tier
  it can win, then plays an actual seeded five-round bracket against the tournament
  roster at that tier's difficulty.  Every round win pays the event's round prize; the
  first-place purse stacks only when the fifth round is won.  A bot that loses in
  round N keeps the per-win money for the rounds already won.
* Milestone 47: ``simulate_cycle`` still draws the whole deterministic bracket up
  front (so tests and helpers can call ``economy.cycle_result``), while PlayerSim
  plays the drawn bracket live over the 6-minute cycle: rounds are due 72 s apart
  (final at +6:00), each won round pays and logs a time slip immediately, and a
  loss stops the run early.  See ``sim/playersim.py`` helpers.
"""
from __future__ import annotations

import math
import random
from typing import Any

# Values below mirror sim/tournaments.json (kept here so offline helpers can run
# without loading the file; PlayerSim passes the editable file config at runtime).
DEFAULT_EVENTS: dict[int, dict[str, Any]] = {
    1: {"id": 1, "name": "Amateur Challenge", "class": "amateur", "difficulty": 900, "rounds": 5,
        "round_prize": 100, "first_prize": 100, "enabled": True, "stack_first_prize": False},
    2: {"id": 2, "name": "Sport Challenge", "class": "sport", "difficulty": 400, "rounds": 5,
        "round_prize": 80, "first_prize": 800, "enabled": True, "stack_first_prize": True},
    3: {"id": 3, "name": "Pro Challenge", "class": "pro", "difficulty": 100, "rounds": 5,
        "round_prize": 150, "first_prize": 2000, "enabled": True, "stack_first_prize": True},
}

IDEAL_RT = 0.5
AMATEUR_DIFFICULTY = 900
AMATEUR_RT_SPAN = AMATEUR_DIFFICULTY / 2000.0          # 0.45 s over the 0.500 ideal
AMATEUR_ET_SPAN = (100.0 + AMATEUR_DIFFICULTY) / 1000.0  # 1.00 s over bracket time
# Ability threshold for "can realistically win": simulated title rate over trials.
ABILITY_TITLE_RATE = 0.20
ABILITY_TRIALS = 32


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
        return out if math.isfinite(out) else default
    except (TypeError, ValueError):
        return default


def bracket_time(racer: dict[str, Any]) -> float:
    bt = _float(racer.get("bt"), 0.0)
    if bt > 0:
        return bt
    weight = max(1.0, _float(racer.get("weight"), 3000.0))
    hp = max(1.0, _float(racer.get("hp"), 150.0))
    return round(((weight / hp) ** (1.0 / 3.0)) * 5.825, 3)


def trap_speed(racer: dict[str, Any]) -> float:
    ts = _float(racer.get("ts"), 0.0)
    if ts > 0:
        return ts
    weight = max(1.0, _float(racer.get("weight"), 3000.0))
    hp = max(1.0, _float(racer.get("hp"), 150.0))
    return round(((hp / weight) ** (1.0 / 3.0)) * 234.0, 2)


def scale_stats(racer: dict[str, Any], difficulty: Any) -> dict[str, Any]:
    """Difficulty-scaled copy of a racer's current car stats (no random jitter).

    Amateur (difficulty 900) returns the racer's current effective stats unchanged.
    Lower difficulty values compress RT excess and ET offset using the client's own
    difficulty spans, so Pro (100) is quicker/tighter than Sport (400) and Amateur.
    """
    d = max(0, _int(difficulty, AMATEUR_DIFFICULTY))
    bt = bracket_time(racer)
    ts = trap_speed(racer)
    raw_rt = min(0.95, max(IDEAL_RT, _float(racer.get("rt"), IDEAL_RT)))
    raw_off = _float(racer.get("et_offset"), _float(racer.get("et"), bt + 0.2) - bt)
    raw_off = min(AMATEUR_ET_SPAN, max(0.0, raw_off))
    rt_ratio = min(1.0, max(0.0, (d / 2000.0) / AMATEUR_RT_SPAN))
    off_ratio = min(1.0, max(0.0, ((100.0 + d) / 1000.0) / AMATEUR_ET_SPAN))
    scaled_rt = IDEAL_RT + (raw_rt - IDEAL_RT) * rt_ratio
    scaled_off = raw_off * off_ratio
    et = round(bt + scaled_off, 3)
    rt = round(scaled_rt, 3)
    return {
        "rt": rt, "et": et, "bt": bt, "ts": ts, "et_offset": round(scaled_off, 3),
        "total": round(rt + et - bt, 3), "difficulty": d,
        "base_rt": round(raw_rt, 3), "base_et_offset": round(raw_off, 3),
    }


def draw_run(racer: dict[str, Any], difficulty: Any, rng: random.Random) -> dict[str, Any]:
    """One simulated pass for a bracket: scaled stats + seeded jitter inside the event band."""
    d = max(0, _int(difficulty, AMATEUR_DIFFICULTY))
    base = scale_stats(racer, d)
    rt_span = (d / 2000.0) / 2.0
    off_span = ((100.0 + d) / 1000.0) / 2.0
    rt = max(IDEAL_RT, base["rt"] + rng.uniform(-rt_span, rt_span))
    off = max(0.0, base["et_offset"] + rng.uniform(-off_span, off_span))
    return {"rt": round(rt, 3), "et_offset": round(off, 3), "total": round(rt + off, 3)}


def round_prize_for(cfg: dict[str, Any], round_number: int, champion: bool) -> int:
    """Prize for winning round ``round_number`` (1-based)."""
    rp = max(0, _int(cfg.get("round_prize")))
    fp = max(0, _int(cfg.get("first_prize")))
    rounds = max(1, _int(cfg.get("rounds"), 5))
    if champion and int(round_number) >= rounds:
        if cfg.get("stack_first_prize"):
            return rp + fp
        return fp
    return rp


def payout_for_result(cfg: dict[str, Any], wins: int, champion: bool) -> int:
    rounds = max(1, _int(cfg.get("rounds"), 5))
    wins = max(0, min(rounds, _int(wins)))
    if champion:
        wins = rounds
    return sum(round_prize_for(cfg, r, bool(champion and r == rounds)) for r in range(1, wins + 1))


def _opponents_pool(focal: dict[str, Any], racers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    fid = _int(focal.get("id"), -1)
    pool = [r for r in racers if _int(r.get("id"), -2) != fid]
    if not pool:
        pool = [r for r in racers]
    return pool


def _choose_opponents(pool: list[dict[str, Any]], rounds: int, rng: random.Random) -> list[dict[str, Any]]:
    if not pool:
        return []
    n = min(rounds, len(pool))
    chosen = rng.sample(pool, n)
    while len(chosen) < rounds:
        chosen.append(rng.choice(pool))
    return chosen


def simulate_bracket(focal: dict[str, Any], pool: list[dict[str, Any]], ctid: int,
                     cfg: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    """Simulate the focal racer's five-round single-elimination path at one event."""
    rounds = max(1, _int(cfg.get("rounds"), 5))
    difficulty = _int(cfg.get("difficulty"), AMATEUR_DIFFICULTY)
    opponents = _choose_opponents(pool, rounds, rng)
    wins = 0
    matches: list[dict[str, Any]] = []
    for rnd in range(1, rounds + 1):
        if not opponents:
            break
        opp = opponents[(rnd - 1) % len(opponents)]
        mine = draw_run(focal, difficulty, rng)
        theirs = draw_run(opp, difficulty, rng)
        win = mine["total"] < theirs["total"] - 1e-9
        matches.append({
            "round": rnd, "opponent_id": _int(opp.get("id"), 0), "opponent_name": str(opp.get("name", "")),
            "own_total": mine["total"], "opponent_total": theirs["total"], "won": bool(win),
        })
        if win:
            wins = rnd
        else:
            break
    champion = bool(opponents) and wins == rounds
    prize = payout_for_result(cfg, wins, champion)
    return {
        "ctid": int(ctid), "name": str(cfg.get("name", "Tournament")),
        "class": str(cfg.get("class", "")), "difficulty": difficulty, "rounds": rounds,
        "rounds_won": int(wins), "champion": champion, "prize": int(prize), "matches": matches,
    }


def ability_title_rate(focal: dict[str, Any], racers: list[dict[str, Any]], ctid: int,
                       cfg: dict[str, Any], cycle: int, trials: int = ABILITY_TRIALS) -> float:
    """Share of deterministic ability-trial brackets the focal racer wins at this event."""
    trials = max(1, int(trials))
    pool = _opponents_pool(focal, racers)
    fid = _int(focal.get("id"), 0)
    won = 0
    for i in range(trials):
        rng = random.Random(f"ts-ability:{int(cycle)}:{int(ctid)}:{fid}:{i}")
        if simulate_bracket(focal, pool, ctid, cfg, rng)["champion"]:
            won += 1
    return won / trials


def choose_event(focal: dict[str, Any], racers: list[dict[str, Any]], events: dict[int, dict[str, Any]],
                 cycle: int) -> int:
    """Highest enabled tier the bot can realistically win; else the lowest enabled tier."""
    enabled = [(int(tid), cfg) for tid, cfg in events.items() if cfg.get("enabled")]
    if not enabled:
        enabled = [(int(tid), cfg) for tid, cfg in DEFAULT_EVENTS.items()]
    enabled.sort(key=lambda item: (_int(item[1].get("difficulty"), AMATEUR_DIFFICULTY), item[0]))
    for tid, cfg in enabled:
        if ability_title_rate(focal, racers, tid, cfg, cycle) >= ABILITY_TITLE_RATE:
            return tid
    return enabled[-1][0]


def simulate_cycle(focal: dict[str, Any], racers: list[dict[str, Any]], events: dict[int, dict[str, Any]],
                   cycle: int) -> dict[str, Any]:
    """Pick the bot's tier and simulate its actual five-round bracket for one cycle."""
    ctid = choose_event(focal, racers, events, cycle)
    cfg = events.get(ctid) or DEFAULT_EVENTS.get(ctid) or DEFAULT_EVENTS[1]
    pool = _opponents_pool(focal, racers)
    fid = _int(focal.get("id"), 0)
    rng = random.Random(f"ts-cycle:{int(cycle)}:{int(ctid)}:{fid}")
    result = simulate_bracket(focal, pool, ctid, cfg, rng)
    result["event_name"] = result.get("name", cfg.get("name", "Tournament"))
    return result
