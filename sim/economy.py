"""Simulated players' wallets, styles, tournament brackets and bot-vs-bot races.

Every simulated racer gets a tracked wallet and one of four simple money-making
styles. One economy cycle is ECONOMY_CYCLE_SECONDS (360 s = about 6 minutes).
Milestone 27 replaces the old style-based abstract tournament roll with real
seeded five-round tournament brackets (``sim/tournamentsim.py``): when a bot's
activity is 'tournament', it enters the highest enabled tier it can realistically
win (Amateur / Sport / Pro), earns the event's per-round prize for every round it
wins, and gets the stacked first-place purse only when it wins all five rounds.
The numbers are mock placeholders, not recovered server data.

Milestone 23: every rookie bot starts with $0, so seed wallets are $0. Activity
for a cycle is fixed when the cycle starts, and every bot has exactly one of
three activities (Milestone 37): ``tournament`` (bracket payout at the end),
``rivals`` (in the Rivals Strip lobby racing heads-up cash or friendly races;
no passive payout) or ``team_race`` (a bot racer on one of the two whole bot
teams picked for that cycle's automatic Team Rivals match; no passive payout).
Individual rivals/tournament choices use the style roll below plus a wallet
check: a Strip regular only enters the Rivals lobby when its wallet covers its
own style's race stake, otherwise it spends the cycle in a tournament earning
tournament money. PlayerSim keeps the whole plan fixed until the next boundary
so a mid-cycle race result cannot change a bot's activity for the cycle it is
already in (see economy.plan_activities).
"""
from __future__ import annotations

import hashlib
import math
import random
from typing import Any

import nitrous
import tournamentsim

# User-confirmed pacing: one Amateur tournament run takes about 6 minutes.
ECONOMY_CYCLE_SECONDS = 360
# Legacy Amateur constants (the editable values live in sim/tournaments.json).
AMATEUR_ROUND_PRIZE = 100
AMATEUR_ROUNDS = 5

# Milestone 18 placeholder bot activities (user-confirmed, not recovered server
# constants): every bot spends a 6-minute cycle doing exactly one of three things:
#   1. tournament   - a computer tournament bracket that cycle, paid at the end;
#   2. rivals       - in the Rivals Strip lobby racing heads-up (cash or friendly);
#   3. team_race    - one of the two whole bot teams picked for that cycle's
#                     automatic Team Rivals race (no passive cycle payout).
# Each cycle every Strip regular (5001-5008 and the extra 5032-5039 lobby regulars)
# rolls a style-weighted chance to be in the Rivals Strip lobby (hustler/high
# roller 75% Rivals, grinder/saver 25% Rivals); bots not in the lobby are in an
# Amateur tournament that cycle and receive their style's cycle payout at the
# 6-minute mark. Lobby bots earn/lose money only through actual heads-up bot
# races (never a passive payout); friendly races move Street Credit only. Only the
# Rivals-activity bots appear in room 1; only match racers appear in Team Rivals
# Strip room 2 while their match runs. Non-Strip roster racers (5009-5031) are
# never in the Rivals lobby (tournament, or team race when their team is picked).
# The extra 5032-5039 regulars are lobby/economy bots outside the 31-seat
# tournament ladder (they carry tournament=false in sim/tournaments.json).
STRIP_REGULAR_IDS = frozenset(range(5001, 5009)) | frozenset(range(5032, 5040))
HEAD_TO_HEAD_STYLES = frozenset({"hustler", "high_roller"})
RIVALS_CHANCE_PCT = {"hustler": 75, "high_roller": 75, "grinder": 25, "saver": 25}
# Style-based friendly preference (user-confirmed): cautious styles ask for a
# no-wager friendly about half the time, aggressive styles mostly race for cash.
# A pairing is friendly when either racer's style roll succeeds (so the pairing's
# chance is the higher of the two style chances; overall roughly 30% of lobby races).
RIVALS_FRIENDLY_CHANCE_PCT = {"grinder": 50, "saver": 50, "hustler": 10, "high_roller": 10}

# Bot races between lobby bots flow every 30-60 s of live server time; both
# bots must cover the higher of their two style stakes or the slot is skipped.
# Heads-up only; SC uses sim/streetcred.py's symmetric rule.
BOT_RACE_MIN_GAP_SECONDS = 30
BOT_RACE_MAX_GAP_SECONDS = 60
STYLE_STAKES: dict[str, int] = {
    "grinder": 25,
    "hustler": 50,
    "saver": 15,
    "high_roller": 100,
}
BOT_RACE_SAMPLE_MS = 200        # spectator trace resolution sent to the client
BOT_RACE_LIGHT_LEAD_SECONDS = 1.5
BOT_RACE_STAGED_DISTANCE = -1.8
BOT_RACE_FINISH_FEET = 1320.0
BOT_RACE_RT_JITTER = 0.10       # seconds either side of roster RT
BOT_RACE_RT_FLOOR = 0.50        # original reaction-time floor (0.500 s, the amber-to-green baseline)
BOT_RACE_ET_JITTER = 0.30       # seconds either side of roster ET (allows upsets)

# Milestone 23: every rookie bot starts with $0, so no style hands out a seed
# wallet any more (seed_wallet is 0 for all four styles; kept as a field because
# the config loader and old tests read it).
STYLES: dict[str, dict[str, Any]] = {
    "grinder": {
        "label": "Tournament grinder",
        "seed_wallet": 0,
        "strategy": "Runs five-round tournament brackets (Amateur / Sport / Pro), entering the highest tier it can realistically win; sometimes joins Rivals head-to-head.",
    },
    "hustler": {
        "label": "Rivals hustler",
        "seed_wallet": 0,
        "strategy": "Mostly races head-to-head at Rivals for cash wagers; enters the highest tournament tier it can realistically win when not in the lobby.",
    },
    "saver": {
        "label": "Cautious saver",
        "seed_wallet": 0,
        "strategy": "Mostly races tournament brackets at the highest tier it can realistically win, banking per-round prizes and chasing the first-place purse; sometimes races head-to-head.",
    },
    "high_roller": {
        "label": "High roller",
        "seed_wallet": 0,
        "strategy": "Mostly chases big Rivals head-to-head stakes; in tournament cycles it enters the highest tier it can realistically win for the per-round and first-place money.",
    },
}
STYLE_ORDER = ("grinder", "hustler", "saver", "high_roller")

# Placeholder personalities for the sixteen Rivals Strip regular slots (first 8
# + extra 5032-5039), four of each style. Ladder slots 5009-5031 cycle through
# the styles by roster index. These are invented mock personalities for the
# Milestone 23 rookie roster, not recovered original bot data.
_RIVALS_STYLE_BY_ID: dict[int, str] = {
    5001: "hustler",       # TurboTrent
    5002: "grinder",       # BlazinBella
    5003: "saver",         # ClutchCody
    5004: "high_roller",   # NitroNora
    5005: "grinder",       # DriftDuke
    5006: "hustler",       # RevRosa
    5007: "high_roller",   # BurnoutBeau
    5008: "saver",         # RedlineRhea
    5032: "hustler",       # RevvinRhett
    5033: "high_roller",   # BurnoutBrody
    5034: "grinder",       # SixSpeedSyd
    5035: "hustler",       # PitLanePia
    5036: "saver",         # DriftDella
    5037: "high_roller",   # RedeyeRico
    5038: "grinder",       # LugnutLena
    5039: "saver",         # FlagDropFinn
}


def style_for_racer(racer_id: int, index: int = 0) -> str:
    """Deterministic default style: fixed for the 16 Strip slots, else roster-index cycle."""
    rid = int(racer_id)
    if rid in _RIVALS_STYLE_BY_ID:
        return _RIVALS_STYLE_BY_ID[rid]
    return STYLE_ORDER[int(index) % len(STYLE_ORDER)]


def normalize_style(style: Any, racer_id: int, index: int = 0) -> str:
    text = str(style or "").strip().lower().replace(" ", "_").replace("-", "_")
    return text if text in STYLES else style_for_racer(racer_id, index)


def seed_wallet(style: str) -> int:
    return int(STYLES.get(style, STYLES["grinder"])["seed_wallet"])


def style_info(style: str) -> dict[str, str]:
    info = STYLES.get(style) or STYLES["grinder"]
    return {"style_label": str(info["label"]), "strategy": str(info["strategy"])}


def cycle_result(racer: dict[str, Any], racers: list[dict[str, Any]], cycle: int,
                 events: dict[int, dict[str, Any]] | None = None) -> dict[str, Any]:
    """One bot's tournament tier and simulated five-round bracket for a cycle."""
    return tournamentsim.simulate_cycle(racer, racers, events or tournamentsim.DEFAULT_EVENTS, cycle)


def cycle_delta(racer: dict[str, Any], racers: list[dict[str, Any]], cycle: int,
                events: dict[int, dict[str, Any]] | None = None) -> int:
    """Payout for one bot's simulated tournament bracket in a cycle (>= 0)."""
    return int(cycle_result(racer, racers, cycle, events)["prize"])


def _activity_roll(racer_id: int, cycle: int) -> int:
    digest = hashlib.sha256(f"activity:{int(racer_id)}:{int(cycle)}".encode("ascii")).digest()
    return int.from_bytes(digest[:4], "big") % 100


def activity_for(racer: dict[str, Any], cycle: int) -> str:
    """The style-weighted roll for one 6-minute cycle: 'rivals' or 'tournament'.

    Cycles are 1-based (PlayerSim's current cycle is economy_cycle + 1). Strip
    regulars roll a deterministic style-weighted chance each cycle: hustlers and
    high rollers 75% Rivals, grinders and savers 25% Rivals. Every other roster
    racer is always in a tournament and never in this lobby. This is the pure
    roll only; whether the bot can afford to race is checked by
    planned_activity / can_afford_rivals. (Mock design, not recovered original
    server data.)
    """
    try:
        rid = int(racer.get("id", 0))
    except (TypeError, ValueError):
        rid = 0
    if rid not in STRIP_REGULAR_IDS:
        return "tournament"
    style = str(racer.get("style") or "").strip().lower()
    chance = int(RIVALS_CHANCE_PCT.get(style, RIVALS_CHANCE_PCT["hustler"]))
    return "rivals" if _activity_roll(rid, int(cycle)) < chance else "tournament"


def can_afford_rivals(racer: dict[str, Any]) -> bool:
    """True when the bot's wallet covers its own style's Rivals race stake."""
    try:
        wallet = max(0, int(racer.get("wallet", 0) or 0))
    except (TypeError, ValueError):
        wallet = 0
    style = str(racer.get("style") or "").strip().lower()
    return wallet >= style_stake(style)


def planned_activity(racer: dict[str, Any], cycle: int) -> str:
    """Activity for a cycle at the moment it is decided: roll + wallet check.

    A Strip regular who rolled 'rivals' still goes to an Amateur tournament when
    its wallet is below its own style stake: broke bots earn tournament money
    instead of sitting in the lobby unable to cover a bet. Since every rookie bot
    starts at $0, cycle 1 has all 39 bots in tournaments and an empty lobby.
    """
    if activity_for(racer, cycle) != "rivals":
        return "tournament"
    return "rivals" if can_afford_rivals(racer) else "tournament"


def plan_activities(racers: list[dict[str, Any]], cycle: int,
                    team_racer_ids: Any | None = None) -> dict[int, str]:
    """Decide every racer's single activity for one cycle from the wallets right now.

    ``team_racer_ids`` are the bot racers on the two whole teams picked for that
    cycle's Team Rivals match; they get ``team_race`` instead of the individual
    Rivals/tournament roll, so nobody is in a tournament bracket, the Rivals
    lobby and a team match at the same time.
    """
    team_ids = {int(x) for x in (team_racer_ids or ())}
    return {int(r["id"]): ("team_race" if int(r["id"]) in team_ids else planned_activity(r, cycle))
            for r in racers}


def in_rivals_lobby(racer: dict[str, Any], cycle: int) -> bool:
    return planned_activity(racer, cycle) == "rivals"


def advance_detailed(racers: list[dict[str, Any]], first_cycle: int, cycles: int,
                     activity: Any | None = None,
                     events: dict[int, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Play simulated tournament brackets and report every racer's actual wallet delta.

    Only racers whose activity for a cycle is 'tournament' enter a bracket. Each
    gets its tier choice (highest enabled event it can realistically win with its
    current car stats) and one seeded five-round bracket at that event's
    difficulty. Every round win pays the event's round prize; the first-place
    purse stacks only when the fifth round is won. Each returned cycle item is
    {"cycle": c, "total_delta": n, "deltas": {racer_id: actual_delta},
     "tournaments": {racer_id: result}}; ``deltas`` keeps only non-zero movements
    so bookkeeping records exactly what changed. ``events`` comes from PlayerSim's
    editable tournaments.json config (defaults to the same three enabled events).

    ``activity`` is an optional callable (racer, cycle) -> 'rivals'/'tournament'
    used instead of planned_activity; PlayerSim passes the fixed plan it made for
    each cycle so mid-cycle wallet changes cannot flip a bot's activity.
    """
    decide = activity or planned_activity
    ev = events or tournamentsim.DEFAULT_EVENTS
    out: list[dict[str, Any]] = []
    for cycle in range(int(first_cycle), int(first_cycle) + int(cycles)):
        total = 0
        deltas: dict[int, int] = {}
        results: dict[int, dict[str, Any]] = {}
        for racer in racers:
            rid = int(racer["id"])
            if decide(racer, cycle) != "tournament":
                continue
            res = tournamentsim.simulate_cycle(racer, racers, ev, int(cycle))
            results[rid] = res
            delta = max(0, int(res.get("prize", 0)))
            before = max(0, int(racer.get("wallet", 0)))
            after = max(0, before + delta)
            racer["wallet"] = after
            moved = after - before
            total += moved
            if moved:
                deltas[rid] = moved
        out.append({"cycle": cycle, "total_delta": total, "deltas": deltas, "tournaments": results})
    return out


def advance(racers: list[dict[str, Any]], first_cycle: int, cycles: int,
            activity: Any | None = None,
            events: dict[int, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Apply simulated tournament payouts to tournament-activity racers."""
    return [{"cycle": item["cycle"], "total_delta": item["total_delta"],
             "deltas": item["deltas"], "tournaments": item["tournaments"]}
            for item in advance_detailed(racers, first_cycle, cycles, activity, events)]


def buy_locations(racers: list[dict[str, Any]], locations: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    """Let each bot move up at most one step on the neighborhood ladder per call.

    ``locations`` is the cash-fee-sorted ladder from mock/world.json (Toreno ->
    Newburge -> Creekside -> Vista Heights -> Diamond Point). A bot buys the next
    neighborhood when its wallet covers that neighborhood's cash move-in fee
    (points are ignored for bots, and the user chose "spend down to zero": no
    cushion is kept). The old home is given up; the new home never pays income
    and only its rent can later be charged (see ledger.charge_rent). Returns one
    dict per purchase with the bot, old/new home ids and names and the fee.
    """
    ladder = sorted(locations, key=lambda loc: (int(loc.get("move_fee_cash", 0)), int(loc["id"])))
    if len(ladder) < 2:
        return []
    index = {int(loc["id"]): i for i, loc in enumerate(ladder)}
    bought: list[dict[str, Any]] = []
    for racer in racers:
        try:
            cur = int(racer.get("location_id", int(ladder[0]["id"])) or int(ladder[0]["id"]))
        except (TypeError, ValueError):
            cur = int(ladder[0]["id"])
        i = index.get(cur, 0)
        if i + 1 >= len(ladder):
            continue
        nxt = ladder[i + 1]
        price = max(0, int(nxt.get("move_fee_cash", 0)))
        wallet = max(0, int(racer.get("wallet", 0)))
        if wallet < price:
            continue
        racer["wallet"] = wallet - price
        racer["location_id"] = int(nxt["id"])
        racer["location_since"] = float(now)
        bought.append({
            "id": int(racer["id"]), "name": str(racer.get("name", "")),
            "from_id": int(ladder[i]["id"]), "from_name": str(ladder[i]["name"]),
            "to_id": int(nxt["id"]), "to_name": str(nxt["name"]), "price": int(price),
        })
    return bought


# --- bot-vs-bot races (Milestone 18 mock placeholders) ----------------------

def style_stake(style: str) -> int:
    """Equal heads-up money stake for a style (invented placeholder tiers)."""
    return int(STYLE_STAKES.get(str(style), STYLE_STAKES["grinder"]))


def pair_stake(style_a: str, style_b: str) -> int:
    """Both racers bet one equal stake: the higher of their two style tiers."""
    return max(style_stake(style_a), style_stake(style_b))


def friendly_chance(style: str) -> float:
    """A style's chance (0..1) to propose a no-wager friendly Rivals race."""
    return float(RIVALS_FRIENDLY_CHANCE_PCT.get(str(style), 10)) / 100.0


def pair_friendly_chance(style_a: str, style_b: str) -> float:
    """Chance a pairing is friendly: the higher of the two styles' friendly lean."""
    return max(friendly_chance(style_a), friendly_chance(style_b))


def race_friendly(style_a: str, style_b: str, rng: random.Random) -> bool:
    """Seeded style-based decision: friendly (True) or a cash-stake race (False)."""
    return rng.random() < pair_friendly_chance(style_a, style_b)


def race_gap_seconds(rng: random.Random | None = None) -> float:
    """Random gap until the next bot race: 30-60 s of live server time."""
    r = rng or random
    return float(r.uniform(BOT_RACE_MIN_GAP_SECONDS, BOT_RACE_MAX_GAP_SECONDS))


def race_rng(seq: int) -> random.Random:
    """Deterministic RNG for the bot race with sequence number `seq` (for tests/logs)."""
    return random.Random(f"nitto-bot-race-{int(seq)}")


def nitrous_adjusted(racer: dict[str, Any], et: float, ts: float = 0.0) -> dict[str, Any]:
    """Pure mock nitrous pass estimate for one bot racer.

    Uses the bot's installed nitrous shot and remaining tank fuel (fields set by
    sim/carparts.py): the jet adds BOT_SHOT_AVG_FACTOR * shot * covered-fraction hp
    and burns min(remaining, 0.006 * shot * et) lb. Returns the adjusted ET/TS and
    fuel used; never mutates the racer.
    """
    base_et = max(1.0, float(et or 13.0))
    base_ts = max(0.0, float(ts or 0.0))
    shot = float(racer.get("nitrous_shot", 0.0) or 0.0)
    tank = float(racer.get("nitrous_tank", 0.0) or 0.0)
    remaining = float(racer.get("nitrous_remaining", 0.0) or 0.0)
    if shot <= 0.0 or tank <= 0.0 or remaining <= 0.0:
        return {"et": round(base_et, 3), "ts": round(base_ts, 2), "used": 0.0, "active": False}
    need = nitrous.pass_use_lb(shot, base_et)
    if need <= 0.0:
        return {"et": round(base_et, 3), "ts": round(base_ts, 2), "used": 0.0, "active": False}
    fraction = min(1.0, remaining / need)
    weight = float(racer.get("weight", 3000.0) or 3000.0)
    hp = float(racer.get("hp", 150.0) or 150.0)
    bt_base = float(racer.get("bt", 0.0) or 0.0)
    off = float(racer.get("et_offset", max(0.0, base_et - bt_base)) or 0.0)
    boosted = nitrous.boost_stats(weight, hp, off, shot, fraction)
    return {
        "et": round(boosted["et"], 3),
        "ts": round(max(base_ts, float(boosted["ts"])), 2),
        "used": round(min(remaining, need), 3),
        "active": True,
    }


def race_performance(racer: dict[str, Any], rng: random.Random,
                     use_nitrous: bool = False) -> dict[str, float]:
    """One bot's race-day numbers: roster RT/ET plus small random variation.

    Winner is the lower rt + et (heads-up). Jitter is small enough that the
    roster stats matter but upsets happen; these are mock placeholders.
    With ``use_nitrous`` a bot with a filled nitrous system gets the mock shot
    ET/TS and reports how many lb of nitrous the pass would use.
    """
    rt_base = float(racer.get("rt", 0.6))
    et_base = float(racer.get("et", 13.0))
    ts_base = float(racer.get("ts", 0.0))
    nitrous_used = 0.0
    nitrous_active = False
    if use_nitrous:
        adj = nitrous_adjusted(racer, et_base, ts_base)
        if adj["active"]:
            et_base = float(adj["et"])
            ts_base = float(adj["ts"])
            nitrous_used = float(adj["used"])
            nitrous_active = True
    # The client's amber3-to-green baseline is 0.500 s; a reaction cannot be quicker.
    rt = round(max(BOT_RACE_RT_FLOOR, rt_base + rng.uniform(-BOT_RACE_RT_JITTER, BOT_RACE_RT_JITTER)), 3)
    et = round(max(1.0, et_base + rng.uniform(-BOT_RACE_ET_JITTER, BOT_RACE_ET_JITTER)), 3)
    return {
        "rt": rt,
        "et": et,
        "ts": round(max(0.0, ts_base), 2),
        "total": round(rt + et, 6),
        "nitrous_used": round(nitrous_used, 3),
        "nitrous_active": bool(nitrous_active),
    }


def race_delay_samples(rt: float, et: float, duration_s: float,
                       sample_ms: int = BOT_RACE_SAMPLE_MS) -> list[float]:
    """Distance trace at `sample_ms` intervals for the client spectator controller.

    Time 0 is the first sample: the car is staged at BOT_RACE_STAGED_DISTANCE
    while the hidden lights lead-in counts down, launches after
    BOT_RACE_LIGHT_LEAD_SECONDS + rt, then covers 1320 ft quadratically in et
    (the same mock curve as the live Rivals opponent stream). Samples continue
    a little past `duration_s` so the client can extrapolate the finish.
    """
    rt = max(0.0, float(rt))
    et = max(0.01, float(et))
    step = max(1, int(sample_ms)) / 1000.0
    launch = BOT_RACE_LIGHT_LEAD_SECONDS + rt
    travel = BOT_RACE_FINISH_FEET - BOT_RACE_STAGED_DISTANCE
    count = max(1, int(math.ceil(max(float(duration_s), 0.0) / step)) + 3)
    out: list[float] = []
    for k in range(count):
        t = k * step
        if t <= launch:
            d = BOT_RACE_STAGED_DISTANCE
        else:
            d = BOT_RACE_STAGED_DISTANCE + travel * ((t - launch) / et) ** 2
        out.append(round(d, 2))
    return out


def race_traces(r1_perf: dict[str, float], r2_perf: dict[str, float]) -> dict[str, Any]:
    """Build both spectators' 200 ms distance arrays and total playback duration."""
    finish1 = BOT_RACE_LIGHT_LEAD_SECONDS + float(r1_perf["rt"]) + float(r1_perf["et"])
    finish2 = BOT_RACE_LIGHT_LEAD_SECONDS + float(r2_perf["rt"]) + float(r2_perf["et"])
    duration_s = round(max(finish1, finish2), 3)
    return {
        "sample_ms": BOT_RACE_SAMPLE_MS,
        "duration_ms": int(round(duration_s * 1000.0)),
        "r1": race_delay_samples(r1_perf["rt"], r1_perf["et"], duration_s),
        "r2": race_delay_samples(r2_perf["rt"], r2_perf["et"], duration_s),
    }
