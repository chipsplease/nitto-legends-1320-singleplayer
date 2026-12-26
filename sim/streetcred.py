"""Street Credit (SC) Elo-derived scoring and level ladder for Nitto 1320 Legends.

What is sourced vs derived (checked 2026-12-19):

* Official Nitto 1320 Legends game guide (nittoverse.com/streetCred_racing.aspx,
  streetCred_levels.aspx, streetCred_crowdEffects.aspx):
    - most SC won is taken from the beaten opponent;
    - the lower-SC racer is the underdog and stands to win more; losing to a
      lower-rated racer costs more;
    - the stake scales with opponent level, crowd size, wager and cheer/boo;
    - each level has four stages; every player starts at 0 SC ("Noob", Stage 0).
* Screenshot from public beta 0.9.12.9: two "Noob" racers at SC 2 and 34 show
  +1 / -1 on the result overlay. That pins the Noob-level stake for this
  near-equal low-SC matchup at one point.
* Level names and upper bounds (corrected by the server owner, 2026-12-26):
  Noob 100, Novice 1,000, Rookie 2,000, Pro 3,000, Champion 10,000, Legend
  above. Champion therefore spans 3,000-9,999 SC (and Pro 2,000-2,999). The
  Open1320 Legends public leaderboard API (`/api/racers/leaderboard?board=sc`)
  lists Noob players at 0-81 SC, Novice at 109-975, Rookie at 1,051-1,844, Pro
  at 2,008-2,761 and a Legend at 11,823, which fits these bounds.
* High-stakes restriction (server owner, 2026-12-26): a player needs 5,000
  Street Credit to place a bet over $999 or to race for pink slips, so the
  restriction sits well into the Champion rank (3,000-9,999). It applies to
  every racer, human or simulated, on both sides of the challenge. The stock
  client's `chatRIVRequestCB` (frame_12/DoAction.as) has the matching RRQ
  rejection texts: -18 challenger under 5,000 SC for pink slips, -20 opponent
  under 5,000 SC for pink slips, -22 challenger under 5,000 SC for a bet over
  $999 ("Maximum bet $999."), -24 opponent under 5,000 SC for a bet over $999.
  `stake_gate` returns those codes.

The original CIE server scoring code is not in the client or publicly
available. The Elo divisor, level K values, wager/crowd multipliers and the
equal-quarter stage split below are a derived implementation, not recovered
server constants. Rivals races use this module; 24/7 tournaments are reported
by players not to award SC and do not call it.
"""
from __future__ import annotations

import math
from typing import Any

# Top-level levels are upper-exclusive: level.sc is the SC needed to enter the
# next level. Child stages are upper-exclusive bounds inside that level too.
# The client's SCDial skips stage children for the first (Noob) and last
# (Legend) levels, matching the guide's special Stage 0 and uncapped Legend.
LEVELS: list[dict[str, Any]] = [
    {"name": "Noob", "upper": 100, "color": "9E9E9E", "k": 2, "stages": []},
    {"name": "Novice", "upper": 1000, "color": "4FC3F7", "k": 8,
     "stages": [325, 550, 775, 1000]},
    {"name": "Rookie", "upper": 2000, "color": "66BB6A", "k": 16,
     "stages": [1250, 1500, 1750, 2000]},
    {"name": "Pro", "upper": 3000, "color": "FFA726", "k": 32,
     "stages": [2250, 2500, 2750, 3000]},
    {"name": "Champion", "upper": 10000, "color": "AB47BC", "k": 48,
     "stages": [4750, 6500, 8250, 10000]},
    {"name": "Legend", "upper": 999999999, "color": "FFD54F", "k": 64,
     "stages": []},
]

HIGH_STAKES_MIN_SC = 5000      # owner rule: 5,000 SC for bets over $999 or pink slips
BIG_BET_LIMIT = 999            # money bets up to $999 need no minimum SC
STAKE_GATE_TEXT: dict[int, str] = {
    -18: "challenger under 5,000 Street Credit for pink slips",
    -20: "opponent under 5,000 Street Credit for pink slips",
    -22: "challenger under 5,000 Street Credit for a bet over $999",
    -24: "opponent under 5,000 Street Credit for a bet over $999",
}

ELO_DIVISOR = 400.0
NO_CROWD_BONUS_CAP = 0.5      # crowd multiplier tops out at 1.5x
CROWD_BONUS_PER_WATCHER = 0.02
MAX_MONEY_BET_BONUS = 0.75    # money-bet multiplier tops out at 1.75x
PINK_SLIP_MULTIPLIER = 2.0


def level_for(sc: int | float) -> dict[str, Any]:
    value = max(0, int(sc))
    for level in LEVELS:
        if value < int(level["upper"]):
            return level
    return LEVELS[-1]


def level_name(sc: int | float) -> str:
    return str(level_for(sc)["name"])


def k_for(sc: int | float) -> int:
    return int(level_for(sc)["k"])


def stake_gate(bet: float, challenger_sc: int | float, opponent_sc: int | float = 0) -> int:
    """RRQ rejection code for the 5,000 SC high-stakes rule, or 0 when both racers qualify.

    Pink slips (``bet == -1``) and money bets over $999 need the challenger and the
    opponent (human or simulated) to each have at least ``HIGH_STAKES_MIN_SC``
    (5,000) Street Credit. The returned codes match the stock client's
    ``chatRIVRequestCB`` texts: -18/-20 for the challenger/opponent on pink slips,
    -22/-24 for the challenger/opponent on a money bet over $999.
    """
    try:
        wager = float(bet)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(wager):
        return 0
    mine = max(0, int(challenger_sc or 0))
    theirs = max(0, int(opponent_sc or 0))
    if wager == -1:
        if mine < HIGH_STAKES_MIN_SC:
            return -18
        if theirs < HIGH_STAKES_MIN_SC:
            return -20
        return 0
    if wager > BIG_BET_LIMIT:
        if mine < HIGH_STAKES_MIN_SC:
            return -22
        if theirs < HIGH_STAKES_MIN_SC:
            return -24
    return 0


def stage_name(sc: int | float) -> str:
    """Display stage inside the current level (Noob is the special Stage 0)."""
    value = max(0, int(sc))
    level = level_for(value)
    stages = level["stages"]
    if not stages:
        return "Stage 0" if level is LEVELS[0] else ""
    for idx, bound in enumerate(stages):
        if value < int(bound):
            return f"Stage {idx + 1}"
    return ""


def sclevels_xml() -> str:
    """Login `sclevels` XML consumed by classes.SCDial, Lookup.getSCName and the
    Street Credit analysis dialog. Every node carries the attributes the client
    reads: level id/upper sc/glow color c, and stage id/sc children."""
    nodes: list[str] = []
    for level in LEVELS:
        stages = "".join(
            f'<stage id="Stage {idx + 1}" sc="{int(bound)}"/>'
            for idx, bound in enumerate(level["stages"])
        )
        nodes.append(
            f'<level id="{level["name"]}" sc="{int(level["upper"])}" c="{level["color"]}">'
            f'{stages}</level>'
        )
    return '<sclevels id="sclevels">' + "".join(nodes) + "</sclevels>"


def wager_multiplier(bet: float) -> float:
    """Friendly = 1x, money bets rise log-style up to 1.75x, pink slips = 2x."""
    wager = float(bet)
    if wager == -1:
        return PINK_SLIP_MULTIPLIER
    if wager <= 0:
        return 1.0
    return min(1.0 + MAX_MONEY_BET_BONUS,
               1.0 + 0.15 * math.log10(1.0 + wager))


def crowd_multiplier(watchers: int) -> float:
    """More people in the room raises the stake, capped at +50%."""
    return min(1.0 + NO_CROWD_BONUS_CAP,
               1.0 + CROWD_BONUS_PER_WATCHER * max(0, int(watchers)))


def sc_deltas(player_sc: int | float, opponent_sc: int | float, player_won: bool,
              *, bet: float = 0.0, crowd: int = 0) -> dict[str, Any]:
    """Elo-style SC transfer for one Rivals race.

    The rule is identical for every racer (account or simulated): only the two
    stored SC values, the race result, the wager and the room crowd enter it.

    - Expected score: E_player = 1 / (1 + 10^((opponent_sc - player_sc) / 400)).
    - K is the average of the two racers' level K values, so both sides use
      the same stake and the exchange is zero-sum whenever the loser can pay.
    - stake = round(K * (1 - E_winner) * wager_mult * crowd_mult), min 1.
      The winner always gains the full stake; the loser loses min(stake, own SC)
      so SC never goes below zero and a 0-SC winner can still get started.
    """
    p0 = max(0, int(player_sc))
    o0 = max(0, int(opponent_sc))
    k = (k_for(p0) + k_for(o0)) / 2.0
    exponent = max(-300.0, min(300.0, (o0 - p0) / ELO_DIVISOR))
    expected_player = 1.0 / (1.0 + 10.0 ** exponent)
    expected_winner = expected_player if player_won else (1.0 - expected_player)
    raw = k * (1.0 - expected_winner) * wager_multiplier(bet) * crowd_multiplier(crowd)
    stake = max(1, int(math.floor(raw + 0.5)))
    if player_won:
        player_delta = stake
        opponent_delta = -min(stake, o0)
    else:
        player_delta = -min(stake, p0)
        opponent_delta = stake
    return {
        "stake": stake,
        "player_delta": player_delta,
        "opponent_delta": opponent_delta,
        "player_before": p0,
        "player_after": p0 + player_delta,
        "opponent_before": o0,
        "opponent_after": o0 + opponent_delta,
        "expected_player": round(expected_player, 6),
        "player_level": level_name(p0 + player_delta),
        "opponent_level": level_name(o0 + opponent_delta),
        "k": k,
        "bet_mult": round(wager_multiplier(bet), 4),
        "crowd_mult": round(crowd_multiplier(crowd), 4),
    }
