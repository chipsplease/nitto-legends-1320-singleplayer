"""Simulated players' wallets, styles, tournament brackets and bot-vs-bot races.

Every simulated racer gets a tracked wallet and one of four simple money-making
styles. One economy cycle is ECONOMY_CYCLE_SECONDS (360 s = about 6 minutes).
Milestone 27 replaced the old style-based abstract tournament roll with real
seeded five-round tournament brackets (``sim/tournamentsim.py``): when a bot's
activity is 'tournament', it enters the highest enabled tier it can realistically
win (Amateur / Sport / Pro), earns the event's per-round prize for every round it
wins, and gets the stacked first-place purse only when it wins all five rounds.
Milestone 47 plays those rounds live inside the cycle in PlayerSim: one round
every 72 s (final at +6:00), immediate per-round money + time slip, early stop
on the first loss and one extra Rivals-lobby roll for freed Strip regulars.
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
# Milestone 51 (user request: 100 bots, lobby limited to 20 bots + the player):
# all 100 simulated players (5001-5100) may roll into the Rivals Strip lobby.
# Each cycle every bot rolls a style-weighted chance for the lobby (hustler/high
# roller 75%, grinder/saver 25%) and must cover its own style stake and not be
# saving toward a home or turbo/supercharger kit. If more bots qualify than the
# lobby has seats, plan_activities keeps at most LOBBY_BOT_LIMIT (20) of them,
# picked round-robin across the four styles with a per-cycle seed, and the rest
# spend the cycle in a tournament. Bots not in the lobby are in a live tournament
# that cycle; lobby bots earn/lose money only through actual heads-up bot races
# (never a passive payout); friendly races move Street Credit only. Only the
# Rivals-activity bots appear in room 1; only match racers appear in Team Rivals
# Strip room 2 while their match runs. 5001-5031 are the 31-seat tournament ladder
# shown by the stock client's 24/7 bracket (tournament=true); 5032-5100 are extra
# Rivals Strip bots (tournament=false in sim/tournaments.json).
STRIP_REGULAR_IDS = frozenset(range(5001, 5101))
LOBBY_BOT_LIMIT = 20            # user rule: at most 20 simulated bots in Rivals Strip room 1
HEAD_TO_HEAD_STYLES = frozenset({"hustler", "high_roller"})
RIVALS_CHANCE_PCT = {"hustler": 75, "high_roller": 75, "grinder": 25, "saver": 25}
# Style-based friendly preference (user-confirmed): cautious styles ask for a
# no-wager friendly about half the time, aggressive styles mostly race for cash.
# A pairing is friendly when either racer's style roll succeeds (so the pairing's
# chance is the higher of the two style chances; overall roughly 30% of lobby races).
RIVALS_FRIENDLY_CHANCE_PCT = {"grinder": 50, "saver": 50, "hustler": 10, "high_roller": 10}

# Bot races between lobby bots flow every 30-60 s of live server time; both
# bots must cover the higher of their two style stakes or the slot is skipped.
# SC uses sim/streetcred.py's symmetric rule. Milestone 49 (user-confirmed): each
# bot race rolls a seeded coin - about half are bracket dial-in races and half are
# heads-up. In a bracket race each bot dials its own bt (the same dial-in it uses
# when a human challenges it to a bracket race) and sprays nitrous like a heads-up
# pass, so a sprayed run can break out under the dial-in.
BOT_RACE_MIN_GAP_SECONDS = 30
BOT_RACE_MAX_GAP_SECONDS = 60
BOT_RACE_BRACKET_CHANCE = 0.5  # placeholder, user-confirmed: about half, seeded roll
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

# Placeholder personalities for the 32 explicitly styled slots (5001-5008,
# 5032-5055): eight of each style. The other slots (5009-5031, 5056-5100) cycle
# through the styles by roster index (grinder, hustler, saver, high_roller).
# Together the 100-bot roster holds exactly 25 bots of each style. These are
# invented mock personalities for the roster, not recovered original bot data.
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
    # 5040-5055: four more bots of each style (Milestone 51, 100-bot roster)
    5040: "grinder",       # BoostBrandt
    5041: "hustler",       # HoodieHana
    5042: "saver",         # NitroNate
    5043: "high_roller",   # CamCamille
    5044: "grinder",       # DuallyDante
    5045: "hustler",       # RedlineRuby
    5046: "saver",         # TorqueTori
    5047: "high_roller",   # PistonPablo
    5048: "grinder",       # TurboTessa
    5049: "hustler",       # OctaneOwen
    5050: "saver",         # BackfireBex
    5051: "high_roller",   # DynoDamon
    5052: "grinder",       # ClutchKira
    5053: "hustler",       # SparkySam
    5054: "saver",         # IdleIvy
    5055: "high_roller",   # BurnoutBlake
}


def style_for_racer(racer_id: int, index: int = 0) -> str:
    """Deterministic default style: fixed for the 32 explicit slots, else roster-index cycle."""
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


def released_lobby_roll(racer: dict[str, Any], cycle: int) -> bool:
    """One extra Rivals-lobby chance for a Strip regular freed by an early exit.

    Milestone 47: when a Strip regular loses a tournament round and stops early,
    it gets one extra seeded roll of the same style chance it rolls at cycle start
    (hustler/high roller 75%, grinder/saver 25%). The caller still checks that the
    bot's wallet covers its own stake (can_afford_rivals). Non-Strip roster racers
    always fail this roll; they stay out of the lobby for the rest of the cycle.
    The roll is deterministic for (racer id, cycle) so saves and tests repeat.
    """
    try:
        rid = int(racer.get("id", 0))
    except (TypeError, ValueError):
        return False
    if rid not in STRIP_REGULAR_IDS:
        return False
    style = str(racer.get("style") or "").strip().lower()
    chance = int(RIVALS_CHANCE_PCT.get(style, RIVALS_CHANCE_PCT["hustler"]))
    digest = hashlib.sha256(f"released-lobby:{rid}:{int(cycle)}".encode("ascii")).digest()
    return int.from_bytes(digest[:4], "big") % 100 < chance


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


def select_lobby_bots(racers: list[dict[str, Any]], cycle: int,
                      limit: int = LOBBY_BOT_LIMIT) -> set[int]:
    """Choose at most ``limit`` bots for the Rivals Strip lobby from this cycle's candidates.

    Deterministic per cycle. Bots are taken round-robin across the four styles
    (the style order and each style's ids are shuffled with the cycle seed), so
    a full lobby keeps a mix of all styles instead of being filled by the two
    aggressive styles, and every bot gets its turn across cycles. With no more
    candidates than seats every candidate is returned.
    """
    cand = [r for r in (racers or []) if isinstance(r, dict) and r.get("id") is not None]
    limit = max(0, int(limit))
    ids = [int(r["id"]) for r in cand]
    if len(ids) <= limit:
        return set(ids)
    rng = random.Random(f"nitto-lobby-pick:{int(cycle)}")
    buckets: dict[str, list[int]] = {st: [] for st in STYLE_ORDER}
    for r in cand:
        rid = int(r["id"])
        st = str(r.get("style") or "").strip().lower()
        if st not in buckets:
            st = normalize_style(st, rid)
        buckets[st].append(rid)
    order = list(STYLE_ORDER)
    rng.shuffle(order)
    queues: dict[str, list[int]] = {}
    for st in STYLE_ORDER:
        q = list(buckets[st])
        rng.shuffle(q)
        queues[st] = q
    chosen: list[int] = []
    while len(chosen) < limit:
        moved = False
        for st in order:
            if len(chosen) >= limit:
                break
            q = queues[st]
            if q:
                chosen.append(q.pop())
                moved = True
        if not moved:
            break
    return set(chosen)


def plan_activities(racers: list[dict[str, Any]], cycle: int,
                    team_racer_ids: Any | None = None,
                    savings_fn: Any | None = None,
                    lobby_limit: int | None = None) -> dict[int, str]:
    """Decide every racer's single activity for one cycle from the wallets right now.

    ``team_racer_ids`` are the bot racers on the two whole teams picked for that
    cycle's Team Rivals match; they get ``team_race`` instead of the individual
    Rivals/tournament roll, so nobody is in a tournament bracket, the Rivals
    lobby and a team match at the same time.

    ``savings_fn(racer) -> int`` (optional, mock PlayerSim passes its savings
    goal: next home fee or the complete turbo/supercharger kit) keeps a bot
    that is short of its goal out of cash Rivals races for the cycle: it spends
    the cycle in a tournament instead of gambling the money it is saving.

    Milestone 51: at most ``LOBBY_BOT_LIMIT`` (20) bots get the Rivals Strip
    lobby each cycle. When more bots qualify, ``select_lobby_bots`` picks them
    round-robin across styles with a per-cycle seed and the others go to a
    tournament for the cycle.
    """
    team_ids = {int(x) for x in (team_racer_ids or ())}
    limit = LOBBY_BOT_LIMIT if lobby_limit is None else max(0, int(lobby_limit))
    plan: dict[int, str] = {}
    candidates: list[dict[str, Any]] = []
    for racer in racers:
        rid = int(racer["id"])
        if rid in team_ids:
            plan[rid] = "team_race"
            continue
        act = planned_activity(racer, cycle)
        if act == "rivals" and savings_fn is not None:
            try:
                goal = max(0, int(savings_fn(racer) or 0))
            except Exception:
                goal = 0
            wallet = max(0, int(racer.get("wallet", 0) or 0))
            if goal > wallet:
                act = "tournament"
        plan[rid] = act
        if act == "rivals":
            candidates.append(racer)
    if len(candidates) > limit:
        chosen = select_lobby_bots(candidates, cycle, limit)
        for racer in candidates:
            rid = int(racer["id"])
            if rid not in chosen:
                plan[rid] = "tournament"
    return plan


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


def race_bracket(rng: random.Random) -> bool:
    """Seeded coin for one bot race: True = bracket dial-in, False = heads-up."""
    return rng.random() < BOT_RACE_BRACKET_CHANCE


def bracket_launch_delays(dial1: float, dial2: float) -> tuple[float, float]:
    """Seconds each lane waits past the first green before its own reaction clock starts.

    Bracket racing gives the slower car (the higher dial-in) the head start: the
    quicker-dial car leaves ``abs(dial1 - dial2)`` seconds later.
    """
    d1, d2 = float(dial1), float(dial2)
    return max(0.0, d2 - d1), max(0.0, d1 - d2)


def judge_bracket(perf1: dict[str, Any], perf2: dict[str, Any], dial1: float, dial2: float,
                  rng: random.Random) -> dict[str, Any]:
    """Judge one bot-vs-bot bracket dial-in race (user-confirmed Milestone 49 rules).

    Lowest ``rt + et - dial-in`` wins. A red light (rt < 0) loses. A breakout
    (et quicker than the dial-in) loses; if both bots break out, the one closer
    to its dial-in wins. A dead-even tie goes to the lower reaction time and,
    if still level, to a seeded pick from the race RNG (the same rng used for
    the race, so the preview and the settlement agree). ``rng`` is only drawn
    when a seeded pick is actually needed.
    """
    rt1, et1 = float(perf1["rt"]), float(perf1["et"])
    rt2, et2 = float(perf2["rt"]), float(perf2["et"])
    d1, d2 = float(dial1), float(dial2)
    total1 = round(rt1 + et1 - d1, 6)
    total2 = round(rt2 + et2 - d2, 6)
    foul1, foul2 = rt1 < 0, rt2 < 0
    breakout1, breakout2 = et1 < d1 - 1e-9, et2 < d2 - 1e-9
    tie_break = None
    if foul1 and foul2:
        win1 = rng.random() < 0.5
        tie_break = "seeded"
        winner_reason, loser_reason = "seeded pick after both red-lit", "red light"
    elif foul1 or foul2:
        win1 = not foul1
        winner_reason, loser_reason = "opponent red light", "red light"
    elif breakout1 and breakout2:
        gap1, gap2 = abs(d1 - et1), abs(d2 - et2)
        if abs(gap1 - gap2) > 1e-9:
            win1 = gap1 < gap2
            tie_break = "closer_to_dial"
            winner_reason = "both broke out; closer to dial-in"
        else:
            win1 = rng.random() < 0.5
            tie_break = "seeded"
            winner_reason = "seeded pick after both broke out"
        loser_reason = "breakout"
    elif breakout1 or breakout2:
        win1 = not breakout1
        winner_reason, loser_reason = "opponent breakout", "breakout"
    elif abs(total1 - total2) > 1e-9:
        win1 = total1 < total2
        winner_reason, loser_reason = "dial-in total", "slower dial-in total"
    elif abs(rt1 - rt2) > 1e-9:
        win1 = rt1 < rt2
        tie_break = "reaction_time"
        winner_reason, loser_reason = "dial-in total tie; lower reaction time", "dial-in total tie; slower reaction time"
    else:
        win1 = rng.random() < 0.5
        tie_break = "seeded"
        winner_reason, loser_reason = "dead heat; seeded pick", "dead heat; seeded pick"
    return {
        "win1": bool(win1),
        "winner_reason": winner_reason,
        "loser_reason": loser_reason,
        "tie_break": tie_break,
        "total1": total1,
        "total2": total2,
        "breakout1": bool(breakout1),
        "breakout2": bool(breakout2),
        "foul1": bool(foul1),
        "foul2": bool(foul2),
    }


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
                       sample_ms: int = BOT_RACE_SAMPLE_MS,
                       launch_delay: float = 0.0) -> list[float]:
    """Distance trace at `sample_ms` intervals for the client spectator controller.

    Time 0 is the first sample: the car is staged at BOT_RACE_STAGED_DISTANCE
    while the hidden lights lead-in counts down, launches after
    BOT_RACE_LIGHT_LEAD_SECONDS + launch_delay + rt, then covers 1320 ft
    quadratically in et (the same mock curve as the live Rivals opponent stream).
    In a bracket race the quicker-dial lane carries a launch_delay equal to the
    dial-in gap, so the slower-dial car visibly leaves first. Samples continue
    a little past `duration_s` so the client can extrapolate the finish.
    """
    rt = max(0.0, float(rt))
    et = max(0.01, float(et))
    step = max(1, int(sample_ms)) / 1000.0
    launch = BOT_RACE_LIGHT_LEAD_SECONDS + max(0.0, float(launch_delay)) + rt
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


def race_traces(r1_perf: dict[str, float], r2_perf: dict[str, float],
                launch_delay1: float = 0.0, launch_delay2: float = 0.0) -> dict[str, Any]:
    """Build both spectators' 200 ms distance arrays and total playback duration.

    ``launch_delay1`` / ``launch_delay2`` are the bracket handicap delays in
    seconds (0 for heads-up); they extend the playback duration so the result
    overlay waits for both cars to cross.
    """
    delay1 = max(0.0, float(launch_delay1))
    delay2 = max(0.0, float(launch_delay2))
    finish1 = BOT_RACE_LIGHT_LEAD_SECONDS + delay1 + float(r1_perf["rt"]) + float(r1_perf["et"])
    finish2 = BOT_RACE_LIGHT_LEAD_SECONDS + delay2 + float(r2_perf["rt"]) + float(r2_perf["et"])
    duration_s = round(max(finish1, finish2), 3)
    return {
        "sample_ms": BOT_RACE_SAMPLE_MS,
        "duration_ms": int(round(duration_s * 1000.0)),
        "r1": race_delay_samples(r1_perf["rt"], r1_perf["et"], duration_s, launch_delay=delay1),
        "r2": race_delay_samples(r2_perf["rt"], r2_perf["et"], duration_s, launch_delay=delay2),
    }
