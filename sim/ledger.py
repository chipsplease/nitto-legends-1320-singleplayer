"""Persistent bookkeeping for the simulated players (mock economy ledger).

Everything recorded here is mock simulator bookkeeping, not recovered server data:

* Every wallet movement a bot makes is booked under a kind (race win/loss,
  tournament payout, car purchase, new location, weekly rent, race against a
  human racer, admin grant). Opening balances are snapshotted when the ledger
  starts, so ``profit = wallet - opening_wallet = income - spending``.
* Bot-vs-bot Rivals Strip races also update each bot's wins, losses, current
  streak and best streaks, and keep a recent result list for the live feed.
  Races against a human racer move money in the ledger but are not counted in
  the bots' W-L records (user choice: bot-vs-bot races only).
* Per-bot category totals are kept forever; only the display feeds (recent
  money entries and recent race results) are capped, so the save file does not
  grow without bound.

The same snapshot builder serves the live simulator (``GET /dashboard``) and
the standalone dashboard page when the simulator is off (it reads the save
file and builds a snapshot marked ``source = "save"``).
"""
from __future__ import annotations

import copy
import json
import re
import time
from pathlib import Path
from typing import Any

import carparts
import economy
import teams
import tournamentsim

LEDGER_VERSION = 1
# Original game: rent collected weekly, Monday midnight Pacific. Bot economy
# uses the user's choice: once every 7 real days from when the ledger started.
RENT_PERIOD_SECONDS = 7 * 24 * 3600
MAX_RECENT_EVENTS = 400
MAX_RACE_HISTORY = 200
MAX_TIME_HISTORY = 400
MAX_RENT_WEEKS_PER_TICK = 1040
START_LOCATION_ID = 100
DEFAULT_CAR_PRICE = 4500
DEFAULT_CAR_NAME = "Honda CRX Si"
# Original game reaction floor: the tree's amber3-to-green baseline is 0.500 s.
MIN_REACTION_RT = 0.5

INCOME_KINDS = ("race_win", "human_race_win", "wallet_grant", "team_disburse", "usedcar_sale")
COST_KINDS = ("race_loss", "human_race_loss", "car_purchase", "location_purchase", "rent", "part_purchase",
              "usedcar_purchase", "usedcar_fee")
TOURNAMENT_KIND = "tournament"
ALL_KINDS = ("race_win", "race_loss", "tournament", "car_purchase", "location_purchase",
             "part_purchase", "rent", "human_race_win", "human_race_loss", "wallet_grant", "team_disburse",
             "usedcar_sale", "usedcar_purchase", "usedcar_fee")
KIND_META: dict[str, dict[str, str]] = {
    "race_win": {"label": "Race winnings (bot races)", "group": "income"},
    "human_race_win": {"label": "Race winnings (vs human)", "group": "income"},
    "wallet_grant": {"label": "Admin wallet grant", "group": "income"},
    "team_disburse": {"label": "Team funds disbursed", "group": "income"},
    "usedcar_sale": {"label": "Used Cars sales (net of fee)", "group": "income"},
    "race_loss": {"label": "Race losses (bot races)", "group": "cost"},
    "human_race_loss": {"label": "Race losses (vs human)", "group": "cost"},
    "car_purchase": {"label": "Cars bought (bot car shopping)", "group": "cost"},
    "location_purchase": {"label": "New location bought", "group": "cost"},
    "part_purchase": {"label": "Car parts bought", "group": "cost"},
    "rent": {"label": "Rent paid", "group": "cost"},
    "usedcar_purchase": {"label": "Used Cars purchased", "group": "cost"},
    "usedcar_fee": {"label": "Used Cars listing fees", "group": "cost"},
    "tournament": {"label": "Tournament payouts (net)", "group": "tournament"},
}
KIND_SHORT: dict[str, str] = {
    "race_win": "Race win",
    "race_loss": "Race loss",
    "tournament": "Tournament",
    "car_purchase": "Car purchase",
    "location_purchase": "New location",
    "part_purchase": "Car parts",
    "rent": "Rent",
    "human_race_win": "Win vs human",
    "human_race_loss": "Loss vs human",
    "wallet_grant": "Admin grant",
    "team_disburse": "Team funds",
    "usedcar_sale": "Used car sold",
    "usedcar_purchase": "Used car bought",
    "usedcar_fee": "Listing fee",
}
# Per-bot timing records kept permanently as personal bests / latest values.
TIME_BEST_KEYS = ("best_et", "best_rt", "best_total", "best_ts")
TIME_BOT_KEYS = ("best_et", "best_et_at", "best_et_seq", "best_et_race",
                 "best_rt", "best_rt_at", "best_rt_seq", "best_rt_race",
                 "best_total", "best_total_at", "best_total_seq", "best_total_race",
                 "best_ts", "best_ts_at", "best_ts_seq", "best_ts_race",
                 "last_et", "last_rt", "last_ts", "last_total", "last_run_at", "last_run_seq",
                 "last_run_race", "last_source", "runs")
# Provenance labels for the five neighborhoods. Names, cash move-in fees and
# parking spaces come from the official game guide; Diamond Point's weekly rent
# is from the original announcement; the other rents are mock placeholders.
LOCATION_RENT_SOURCE: dict[int, str] = {
    100: "none (free home)",
    200: "mock placeholder",
    300: "mock placeholder",
    400: "mock placeholder",
    500: "original announcement",
}
FALLBACK_LOCATIONS: list[dict[str, Any]] = [
    {"lid": 100, "name": "Toreno", "move_fee_cash": 0, "move_fee_points": 0, "weekly_rent": 0, "parking_spaces": 1},
    {"lid": 200, "name": "Newburge", "move_fee_cash": 500, "move_fee_points": 1, "weekly_rent": 50, "parking_spaces": 3},
    {"lid": 300, "name": "Creekside", "move_fee_cash": 15000, "move_fee_points": 30, "weekly_rent": 500, "parking_spaces": 7},
    {"lid": 400, "name": "Vista Heights", "move_fee_cash": 50000, "move_fee_points": 100, "weekly_rent": 2000, "parking_spaces": 15},
    {"lid": 500, "name": "Diamond Point", "move_fee_cash": 500000, "move_fee_points": 1000, "weekly_rent": 10000, "parking_spaces": 100},
]


# --- neighborhoods -----------------------------------------------------------

def load_locations(path: Path | str | None = None) -> list[dict[str, Any]]:
    """Load the neighborhood ladder from mock/world.json, sorted by cash fee.

    Falls back to the built-in copy when the file is missing or unreadable.
    Returned dicts use ``id`` (the game's ``lid``) plus the original fields.
    """
    raw: list[dict[str, Any]] | None = None
    if path:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            locs = data.get("locations") if isinstance(data, dict) else None
            if isinstance(locs, list) and locs:
                raw = []
                for item in locs:
                    lid = int(item["lid"])
                    raw.append({
                        "id": lid, "name": str(item.get("name") or f"Location {lid}"),
                        "move_fee_cash": max(0, int(item.get("move_fee_cash", 0) or 0)),
                        "move_fee_points": int(item.get("move_fee_points", 0) or 0),
                        "weekly_rent": max(0, int(item.get("weekly_rent", 0) or 0)),
                        "parking_spaces": max(1, int(item.get("parking_spaces", 1) or 1)),
                        "rent_source": LOCATION_RENT_SOURCE.get(lid, "mock placeholder"),
                        "fee_source": "official game guide",
                    })
        except Exception:
            raw = None
    if not raw:
        raw = [{
            "id": int(item["lid"]), "name": str(item["name"]),
            "move_fee_cash": int(item["move_fee_cash"]), "move_fee_points": int(item["move_fee_points"]),
            "weekly_rent": int(item["weekly_rent"]), "parking_spaces": int(item["parking_spaces"]),
            "rent_source": LOCATION_RENT_SOURCE.get(int(item["lid"]), "mock placeholder"),
            "fee_source": "official game guide",
        } for item in FALLBACK_LOCATIONS]
    raw.sort(key=lambda loc: (int(loc["move_fee_cash"]), int(loc["id"])))
    # Make sure the start home (Toreno, free) is first even if a custom world file reorders fees.
    raw.sort(key=lambda loc: (0 if int(loc["id"]) == START_LOCATION_ID else 1, int(loc["move_fee_cash"]), int(loc["id"])))
    return raw


# --- ledger creation / migration ----------------------------------------------

def _blank_bot() -> dict[str, Any]:
    return {
        "kinds": {},
        "wins": 0, "losses": 0, "streak": 0,
        "best_win_streak": 0, "worst_loss_streak": 0,
        # Milestone 49: separate bracket dial-in streak. Extends only on a bracket
        # win; any loss (heads-up or bracket) resets it. Overall W-L/streak above
        # still counts both race types.
        "bracket_streak": 0, "best_bracket_win_streak": 0,
        "last_race_at": None, "last_race_seq": None,
        "best_et": None, "best_et_at": None, "best_et_seq": None, "best_et_race": None,
        "best_rt": None, "best_rt_at": None, "best_rt_seq": None, "best_rt_race": None,
        "best_total": None, "best_total_at": None, "best_total_seq": None, "best_total_race": None,
        "best_ts": None, "best_ts_at": None, "best_ts_seq": None, "best_ts_race": None,
        "last_et": None, "last_rt": None, "last_ts": None, "last_total": None,
        "last_run_at": None, "last_run_seq": None, "last_run_race": None,
        "last_source": None, "runs": 0,
    }


def _wallet(racer: dict[str, Any]) -> int:
    try:
        return max(0, int(racer.get("wallet", 0) or 0))
    except (TypeError, ValueError):
        return 0


def new(racers: list[dict[str, Any]], now: float) -> dict[str, Any]:
    """Fresh ledger: opening balances = each racer's wallet right now; first rent in 7 days."""
    now_f = float(now)
    ledger: dict[str, Any] = {
        "version": LEDGER_VERSION,
        "started_at": now_f,
        "rent_next_at": now_f + RENT_PERIOD_SECONDS,
        "baseline": {},
        "bots": {},
        "recent": [],
        "races": [],
        "times": [],
        "event_seq": 0,
        "races_total": 0,
        "timing_seq": 0,
        "times_total": 0,
        "tournaments": {},
        # Milestone 31: in-game teams (six seeded bot teams; mock state).
        "teams": teams.seed(racers, now_f),
    }
    for r in racers:
        rid = str(int(r["id"]))
        ledger["baseline"][rid] = _wallet(r)
        ledger["bots"][rid] = _blank_bot()
    return ledger


def _repair_bot(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return _blank_bot()
    bot = _blank_bot()
    kinds = raw.get("kinds")
    if isinstance(kinds, dict):
        for kind, val in kinds.items():
            if kind not in KIND_META or not isinstance(val, dict):
                continue
            try:
                count = max(0, int(val.get("count", 0)))
                total = int(val.get("total", 0))
            except (TypeError, ValueError):
                continue
            if count:
                bot["kinds"][kind] = {"count": count, "total": total}
    for key in ("wins", "losses", "streak", "best_win_streak", "worst_loss_streak",
                "bracket_streak", "best_bracket_win_streak"):
        try:
            bot[key] = int(raw.get(key, 0) or 0)
        except (TypeError, ValueError):
            bot[key] = 0
    bot["wins"] = max(0, bot["wins"])
    bot["losses"] = max(0, bot["losses"])
    bot["bracket_streak"] = max(0, bot["bracket_streak"])
    bot["best_bracket_win_streak"] = max(0, bot["best_bracket_win_streak"])
    for key in ("last_race_at",):
        val = raw.get(key)
        try:
            bot[key] = float(val) if val is not None else None
        except (TypeError, ValueError):
            bot[key] = None
    val = raw.get("last_race_seq")
    try:
        bot["last_race_seq"] = int(val) if val is not None else None
    except (TypeError, ValueError):
        bot["last_race_seq"] = None
    # Timing personal bests / latest run fields (Milestone 24); old bots default cleanly.
    for key in ("best_et", "best_rt", "best_total", "best_ts",
                "last_et", "last_rt", "last_ts", "last_total"):
        val = raw.get(key)
        try:
            bot[key] = float(val) if val is not None else None
        except (TypeError, ValueError):
            bot[key] = None
    for key in ("best_et_at", "best_rt_at", "best_total_at", "best_ts_at", "last_run_at"):
        val = raw.get(key)
        try:
            bot[key] = float(val) if val is not None else None
        except (TypeError, ValueError):
            bot[key] = None
    for key in ("best_et_seq", "best_et_race", "best_rt_seq", "best_rt_race",
                "best_total_seq", "best_total_race", "best_ts_seq", "best_ts_race",
                "last_run_seq", "last_run_race"):
        val = raw.get(key)
        try:
            bot[key] = int(val) if val is not None else None
        except (TypeError, ValueError):
            bot[key] = None
    bot["last_source"] = (str(raw.get("last_source")) if raw.get("last_source") is not None else None)
    try:
        bot["runs"] = max(0, int(raw.get("runs", 0) or 0))
    except (TypeError, ValueError):
        bot["runs"] = 0
    return bot


TOURNAMENT_NOTE_RE = re.compile(r"^(.+?), cycle (\d+): (\d+) round win\(s\)(, champion)?$")


def _blank_tournament_event() -> dict[str, Any]:
    """One tournament event's permanent dashboard stats."""
    return {
        "ctid": 0, "name": "", "difficulty": 0, "rounds": 5,
        "round_prize": 0, "first_prize": 0, "stack_first_prize": False,
        "entries": 0, "paid_entries": 0, "titles": 0,
        "round_wins": 0, "round_losses": 0, "payout_total": 0,
        "first_cycle": None, "last_cycle": None,
    }


def _int_val(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def _repair_tournament_event(raw: Any) -> dict[str, Any]:
    ev = _blank_tournament_event()
    if not isinstance(raw, dict):
        return ev
    ev["ctid"] = max(0, _int_val(raw.get("ctid"), 0))
    ev["name"] = str(raw.get("name") or "")
    ev["difficulty"] = max(0, _int_val(raw.get("difficulty"), 0))
    ev["rounds"] = max(1, _int_val(raw.get("rounds"), 5))
    ev["round_prize"] = max(0, _int_val(raw.get("round_prize"), 0))
    ev["first_prize"] = max(0, _int_val(raw.get("first_prize"), 0))
    ev["stack_first_prize"] = bool(raw.get("stack_first_prize", False))
    for key in ("entries", "paid_entries", "titles", "round_wins", "round_losses", "payout_total"):
        ev[key] = max(0, _int_val(raw.get(key), 0))
    ev["titles"] = min(ev["titles"], ev["entries"])
    ev["paid_entries"] = min(ev["paid_entries"], ev["entries"])
    for key in ("first_cycle", "last_cycle"):
        val = raw.get(key)
        try:
            ev[key] = int(val) if val is not None else None
        except (TypeError, ValueError):
            ev[key] = None
    return ev


def _migrate_tournament_stats(recent: list[Any], times: list[Any]) -> dict[str, dict[str, Any]]:
    """Backfill event stats from the retained ledger feed on older saves.

    Older saves kept only per-bot tournament totals and the capped recent feed, so
    the full history cannot be reconstructed by event. This recovers every retained
    tournament time slip (all entries, including zero-prize brackets) plus paid
    tournament ledger events whose slip has already scrolled out. All-time money
    totals still come from the per-bot ledger kinds.
    """
    out: dict[str, dict[str, Any]] = {}
    by_name: dict[str, tuple[int, dict[str, Any]]] = {
        str(cfg.get("name", "")): (int(tid), cfg) for tid, cfg in tournamentsim.DEFAULT_EVENTS.items()
    }
    payouts: dict[tuple[int, int], int] = {}
    for ev in recent:
        if not isinstance(ev, dict) or ev.get("kind") != TOURNAMENT_KIND:
            continue
        m = TOURNAMENT_NOTE_RE.match(str(ev.get("note") or ""))
        if not m:
            continue
        try:
            key = (int(m.group(2)), int(ev.get("bot_id")))
        except (TypeError, ValueError):
            continue
        payouts[key] = max(0, _int_val(ev.get("amount"), 0))
    seen: set[tuple[int, int]] = set()
    tmp = {"tournaments": out}

    def add(cycle: int, rid: int, name: str, wins: int, champion: bool) -> None:
        info = by_name.get(name)
        ctid, cfg = (info[0], info[1]) if info else (0, None)
        rounds = max(1, _int_val((cfg or {}).get("rounds"), 5))
        wins = max(0, min(rounds, _int_val(wins, 0)))
        champion = bool(champion) or wins >= rounds
        if (cycle, rid) in payouts:
            prize = payouts[(cycle, rid)]
        elif cfg is not None:
            prize = int(tournamentsim.payout_for_result(cfg, wins, champion))
        else:
            prize = 0
        result = {
            "ctid": ctid, "name": name,
            "difficulty": _int_val((cfg or {}).get("difficulty"), 0),
            "rounds": rounds, "rounds_won": wins, "champion": champion, "prize": prize,
        }
        record_tournament(tmp, rid, result, cycle=cycle, cfg=cfg)

    for slip in times:
        if not isinstance(slip, dict) or slip.get("source") != "tournament":
            continue
        m = TOURNAMENT_NOTE_RE.match(str(slip.get("note") or ""))
        if not m:
            continue
        try:
            cycle, rid = int(m.group(2)), int(slip.get("bot_id"))
        except (TypeError, ValueError):
            continue
        if (cycle, rid) in seen:
            continue
        seen.add((cycle, rid))
        add(cycle, rid, m.group(1), _int_val(m.group(3), 0), bool(m.group(4)))

    for ev in recent:
        if not isinstance(ev, dict) or ev.get("kind") != TOURNAMENT_KIND:
            continue
        m = TOURNAMENT_NOTE_RE.match(str(ev.get("note") or ""))
        if not m:
            continue
        try:
            cycle, rid = int(m.group(2)), int(ev.get("bot_id"))
        except (TypeError, ValueError):
            continue
        if (cycle, rid) in seen:
            continue
        seen.add((cycle, rid))
        add(cycle, rid, m.group(1), _int_val(m.group(3), 0), bool(m.group(4)))
    return out


def record_tournament(ledger: dict[str, Any], bot_id: int, result: dict[str, Any],
                      cycle: int = 0, cfg: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Book one simulated tournament bracket into the permanent event breakdown.

    Called for every bracket the bot plays, including zero-prize first-round exits.
    ``entries`` counts brackets; ``titles`` counts championships; every non-champion
    bracket has exactly one round loss.
    """
    if not isinstance(result, dict):
        return None
    ctid = max(0, _int_val(result.get("ctid"), 0))
    name = str(result.get("name") or (cfg or {}).get("name") or "Tournament")
    table = ledger.setdefault("tournaments", {})
    if not isinstance(table, dict):
        table = {}
        ledger["tournaments"] = table
    key = str(ctid) if ctid else "name:" + name
    ev = table.get(key)
    if not isinstance(ev, dict):
        ev = _blank_tournament_event()
        table[key] = ev
    else:
        ev = _repair_tournament_event(ev)
        table[key] = ev
    source_cfg = cfg if isinstance(cfg, dict) else (tournamentsim.DEFAULT_EVENTS.get(ctid) or {})
    rounds = max(1, _int_val(result.get("rounds") or source_cfg.get("rounds"), 5))
    wins = max(0, min(rounds, _int_val(result.get("rounds_won"), 0)))
    champion = bool(result.get("champion"))
    prize = max(0, _int_val(result.get("prize"), 0))
    ev["ctid"] = ctid
    ev["name"] = name
    ev["difficulty"] = max(0, _int_val(result.get("difficulty") or source_cfg.get("difficulty"), ev.get("difficulty", 0)))
    ev["rounds"] = rounds
    ev["round_prize"] = max(0, _int_val(source_cfg.get("round_prize", ev.get("round_prize", 0)), ev.get("round_prize", 0)))
    ev["first_prize"] = max(0, _int_val(source_cfg.get("first_prize", ev.get("first_prize", 0)), ev.get("first_prize", 0)))
    ev["stack_first_prize"] = bool(source_cfg.get("stack_first_prize", ev.get("stack_first_prize", False)))
    ev["entries"] = int(ev.get("entries", 0)) + 1
    if prize > 0:
        ev["paid_entries"] = int(ev.get("paid_entries", 0)) + 1
    if champion or wins >= rounds:
        ev["titles"] = int(ev.get("titles", 0)) + 1
    ev["round_wins"] = int(ev.get("round_wins", 0)) + wins
    if wins < rounds:
        ev["round_losses"] = int(ev.get("round_losses", 0)) + 1
    ev["payout_total"] = int(ev.get("payout_total", 0)) + prize
    cyc = _int_val(cycle, 0)
    if cyc > 0:
        fc = ev.get("first_cycle")
        lc = ev.get("last_cycle")
        ev["first_cycle"] = cyc if fc is None else min(int(fc), cyc)
        ev["last_cycle"] = cyc if lc is None else max(int(lc), cyc)
    return ev


def ensure_racers(saved: dict[str, Any], racers: list[dict[str, Any]], now: float) -> tuple[dict[str, Any], bool]:
    """Validate a saved ledger and match it to the current roster.

    Mutates and returns ``saved`` plus ``changed`` (True when the save should be
    rewritten). Raises ValueError when the ledger object is unusable, so the
    caller can start a fresh baseline instead of trusting junk.
    """
    if not isinstance(saved, dict) or not isinstance(saved.get("bots"), dict) or not isinstance(saved.get("baseline"), dict):
        raise ValueError("bad ledger block")
    changed = False
    try:
        started = float(saved.get("started_at"))
        if started <= 0:
            raise ValueError
    except (TypeError, ValueError):
        started = float(now)
        changed = True
    saved["started_at"] = started
    try:
        rent_next = float(saved.get("rent_next_at"))
        if rent_next <= 0:
            raise ValueError
    except (TypeError, ValueError):
        rent_next = started + RENT_PERIOD_SECONDS
        changed = True
    saved["rent_next_at"] = rent_next
    saved["version"] = LEDGER_VERSION
    ids = {str(int(r["id"])) for r in racers}
    baseline = saved["baseline"]
    bots = saved["bots"]
    for rid in list(baseline.keys()):
        if rid not in ids:
            baseline.pop(rid, None)
            changed = True
    for rid in list(bots.keys()):
        if rid not in ids:
            bots.pop(rid, None)
            changed = True
    for r in racers:
        rid = str(int(r["id"]))
        if rid not in baseline:
            baseline[rid] = _wallet(r)
            changed = True
        else:
            try:
                baseline[rid] = max(0, int(baseline[rid]))
            except (TypeError, ValueError):
                baseline[rid] = _wallet(r)
                changed = True
        if rid not in bots:
            bots[rid] = _blank_bot()
            changed = True
        else:
            bots[rid] = _repair_bot(bots[rid])
    recent = saved.get("recent")
    if not isinstance(recent, list):
        recent = []
        changed = True
    if len(recent) > MAX_RECENT_EVENTS:
        del recent[:len(recent) - MAX_RECENT_EVENTS]
        changed = True
    saved["recent"] = [ev for ev in recent if isinstance(ev, dict)]
    races = saved.get("races")
    if not isinstance(races, list):
        races = []
        changed = True
    if len(races) > MAX_RACE_HISTORY:
        del races[:len(races) - MAX_RACE_HISTORY]
        changed = True
    saved["races"] = [rc for rc in races if isinstance(rc, dict)]
    times = saved.get("times")
    if not isinstance(times, list):
        times = []
        changed = True
    if len(times) > MAX_TIME_HISTORY:
        del times[:len(times) - MAX_TIME_HISTORY]
        changed = True
    saved["times"] = [t for t in times if isinstance(t, dict)]
    # Original reaction-time floor (0.500 s): older saves hold a few simulated slips
    # generated before the floor existed. Clamp those slips and rebuild any personal
    # best/last RT that was below the floor from the retained feed.
    rt_fixed = False
    for t in saved["times"]:
        try:
            rt_val = float(t.get("rt"))
        except (TypeError, ValueError):
            continue
        if rt_val < MIN_REACTION_RT - 1e-9:
            t["rt"] = MIN_REACTION_RT
            try:
                t["total"] = round(MIN_REACTION_RT + float(t.get("et", 0.0)), 3)
            except (TypeError, ValueError):
                pass
            rt_fixed = True
    by_bot_times: dict[str, list[dict[str, Any]]] = {}
    for t in saved["times"]:
        if isinstance(t, dict) and t.get("rt") is not None:
            by_bot_times.setdefault(str(int(t.get("bot_id", 0) or 0)), []).append(t)
    for rid, bot in saved["bots"].items():
        if not isinstance(bot, dict):
            continue
        best_rt = bot.get("best_rt")
        if isinstance(best_rt, (int, float)) and best_rt < MIN_REACTION_RT - 1e-9:
            rows = by_bot_times.get(rid) or []
            if rows:
                best = min(rows, key=lambda t: (float(t["rt"]), int(t.get("seq", 0) or 0)))
                bot["best_rt"] = round(float(best["rt"]), 3)
                bot["best_rt_at"] = best.get("at")
                bot["best_rt_seq"] = best.get("seq")
                bot["best_rt_race"] = best.get("race_seq")
            else:
                bot["best_rt"] = MIN_REACTION_RT
            rt_fixed = True
        last_rt = bot.get("last_rt")
        if isinstance(last_rt, (int, float)) and last_rt < MIN_REACTION_RT - 1e-9:
            rows = by_bot_times.get(rid) or []
            if rows:
                last = max(rows, key=lambda t: int(t.get("seq", 0) or 0))
                bot["last_rt"] = round(float(last["rt"]), 3)
                try:
                    bot["last_total"] = round(float(last["rt"]) + float(last.get("et", 0.0)), 3)
                except (TypeError, ValueError):
                    pass
            else:
                bot["last_rt"] = MIN_REACTION_RT
            rt_fixed = True
    if rt_fixed:
        changed = True
    # Milestone 30: permanent per-event tournament breakdown. Old saves gain the
    # block once, seeded from whatever retained feed rows still exist.
    raw_tournaments = saved.get("tournaments")
    if isinstance(raw_tournaments, dict):
        saved["tournaments"] = {
            str(key): _repair_tournament_event(val)
            for key, val in raw_tournaments.items() if isinstance(val, dict)
        }
    else:
        saved["tournaments"] = _migrate_tournament_stats(saved["recent"], saved["times"])
        changed = True
    # Milestone 31: in-game teams. Old saves gain the six seeded bot teams once.
    try:
        team_block, teams_changed = teams.ensure(saved.get("teams"), racers, float(now))
    except Exception:
        team_block, teams_changed = teams.seed(racers, float(now)), True
    saved["teams"] = team_block
    if teams_changed:
        changed = True
    for key in ("event_seq", "races_total", "timing_seq", "times_total"):
        try:
            val = int(saved.get(key, 0) or 0)
            if val < 0:
                raise ValueError
        except (TypeError, ValueError):
            val = 0
            changed = True
        saved[key] = val
    # If a crash lost the recent lists but kept totals, keep counters at least as high as the lists.
    saved["event_seq"] = max(int(saved["event_seq"]), max((int(ev.get("seq", 0) or 0) for ev in saved["recent"]), default=0))
    # Race sequence numbers advance on skipped slots too, so a race row's seq is not a
    # count of settled races. Every settled bot race adds exactly one win, so use the
    # permanent W-L win totals (with the kept race rows as a floor) instead. This also
    # repairs old saves whose races_total had been inflated to the highest race seq.
    wins_total = sum(int(b.get("wins", 0) or 0) for b in saved["bots"].values() if isinstance(b, dict))
    saved["races_total"] = max(len(saved["races"]), wins_total)
    saved["timing_seq"] = max(int(saved["timing_seq"]), max((int(t.get("seq", 0) or 0) for t in saved["times"]), default=0))
    saved["times_total"] = max(int(saved["times_total"]), len(saved["times"]),
                               max((int(t.get("seq", 0) or 0) for t in saved["times"]), default=0))
    return saved, changed


def _bot(ledger: dict[str, Any], rid: int) -> dict[str, Any]:
    key = str(int(rid))
    bot = ledger["bots"].get(key)
    if bot is None:
        bot = _blank_bot()
        ledger["bots"][key] = bot
        ledger["baseline"][key] = 0
    return bot


# --- recording movements -------------------------------------------------------

def record(ledger: dict[str, Any], bot_id: int, kind: str, amount: int, now: float,
           cycle: int = 0, note: str = "") -> dict[str, Any] | None:
    """Book one wallet movement for a bot. Zero amounts are ignored.

    Positive amounts are money in, negative money out. The event is appended to
    the capped recent feed; per-bot category totals keep the full history.
    """
    if kind not in KIND_META:
        raise ValueError(f"unknown ledger kind {kind!r}")
    amount = int(amount)
    if amount == 0:
        return None
    bot = _bot(ledger, int(bot_id))
    bucket = bot["kinds"].setdefault(kind, {"count": 0, "total": 0})
    bucket["count"] = int(bucket.get("count", 0)) + 1
    bucket["total"] = int(bucket.get("total", 0)) + amount
    seq = int(ledger.get("event_seq", 0)) + 1
    ledger["event_seq"] = seq
    event = {
        "seq": seq, "at": float(now), "cycle": int(cycle), "bot_id": int(bot_id),
        "kind": kind, "amount": amount, "note": str(note or "")[:160],
    }
    recent = ledger.setdefault("recent", [])
    recent.append(event)
    if len(recent) > MAX_RECENT_EVENTS:
        del recent[:len(recent) - MAX_RECENT_EVENTS]
    return event


def record_time(ledger: dict[str, Any], racer: dict[str, Any], perf: dict[str, Any], now: float,
                cycle: int, source: str, race_seq: int | None = None, note: str = "") -> dict[str, Any]:
    """Record one simulated car pass (tournament slip or Rivals race) and update personal bests.

    ``perf`` carries rt, et and ts (seconds / seconds / mph). total = rt + et is the
    heads-up elapsed total; lower ET, RT and total are better, higher trap speed is
    better. The append-only feed is capped at MAX_TIME_HISTORY, while each bot's
    personal bests and run count are kept permanently.
    """
    rid = int(racer["id"])
    rt = round(max(MIN_REACTION_RT, float(perf.get("rt", 0.0))), 3)
    et = round(float(perf.get("et", 0.0)), 3)
    ts = round(float(perf.get("ts", 0.0)), 2)
    bt = round(float(perf.get("bt", racer.get("bt", 0.0)) or 0.0), 3)
    total = round(rt + et, 3)
    seq = int(ledger.get("timing_seq", 0) or 0) + 1
    ledger["timing_seq"] = seq
    ledger["times_total"] = int(ledger.get("times_total", 0) or 0) + 1
    bot = _bot(ledger, rid)
    bot["runs"] = int(bot.get("runs", 0) or 0) + 1
    entry = {
        "seq": seq, "at": float(now), "cycle": int(cycle), "bot_id": rid,
        "bot_name": str(racer.get("name", "")), "source": str(source or "run"),
        "race_seq": (int(race_seq) if race_seq is not None else None),
        "car_id": int(racer.get("car_id", 0) or 0), "model": int(racer.get("model", 0) or 0),
        "model_name": str(racer.get("model_name", "")),
        "rt": rt, "et": et, "ts": ts, "bt": bt, "total": total, "note": str(note or "")[:160],
    }
    bot.update({"last_et": et, "last_rt": rt, "last_ts": ts, "last_total": total,
                "last_run_at": float(now), "last_run_seq": seq,
                "last_run_race": (int(race_seq) if race_seq is not None else None),
                "last_source": str(source or "run")})
    checks = (("best_et", et, False), ("best_rt", rt, False), ("best_total", total, False),
              ("best_ts", ts, True))
    for key, val, higher_better in checks:
        old = bot.get(key)
        better = old is None or (val > old if higher_better else val < old)
        if better:
            bot[key] = val
            bot[key + "_at"] = float(now)
            bot[key + "_seq"] = seq
            bot[key + "_race"] = (int(race_seq) if race_seq is not None else None)
    times = ledger.setdefault("times", [])
    times.append(entry)
    if len(times) > MAX_TIME_HISTORY:
        del times[:len(times) - MAX_TIME_HISTORY]
    return entry


def _race_perf_fields(prefix: str, perf: Any, racer: dict[str, Any] | None = None) -> dict[str, Any]:
    """Winner/loser timing fields for a race-history row (empty when no perf was supplied)."""
    if isinstance(perf, dict) and perf.get("et") is not None and perf.get("rt") is not None:
        rt = round(float(perf["rt"]), 3)
        et = round(float(perf["et"]), 3)
        ts = round(float(perf.get("ts", 0.0) or 0.0), 2)
        return {prefix + "_rt": rt, prefix + "_et": et, prefix + "_ts": ts,
                prefix + "_total": round(rt + et, 3)}
    if racer is not None and racer.get("et") is not None and racer.get("rt") is not None:
        # Old/direct unit calls without a race-day perf: book the car's current build time.
        rt = round(float(racer.get("rt", 0.0)), 3)
        et = round(float(racer.get("et", 0.0)), 3)
        ts = round(float(racer.get("ts", 0.0) or 0.0), 2)
        return {prefix + "_rt": rt, prefix + "_et": et, prefix + "_ts": ts,
                prefix + "_total": round(rt + et, 3)}
    return {}


def record_bot_race(ledger: dict[str, Any], seq: int, now: float, cycle: int,
                    winner: dict[str, Any], loser: dict[str, Any], stake: int,
                    sc_stake: int = 0, winner_perf: dict[str, Any] | None = None,
                    loser_perf: dict[str, Any] | None = None, friendly: bool = False,
                    mode: str = "heads_up") -> dict[str, Any]:
    """Book one settled bot-vs-bot Rivals race: W/L, streaks, race history and both wallets.

    A friendly race is recorded with stake 0 and ``friendly=True``; W-L, streaks and
    time slips still update, and the zero wallet record calls are ignored.

    Milestone 49: ``mode`` is "heads_up" or "bracket". Wins, losses and the overall
    win/loss streak count both modes. The separate bracket streak increments only
    when a bracket race is won and resets to 0 on any loss (heads-up or bracket).
    """
    stake = int(stake)
    mode = "bracket" if str(mode) == "bracket" else "heads_up"
    wid, lid = int(winner["id"]), int(loser["id"])
    wname, lname = str(winner["name"]), str(loser["name"])
    wb = _bot(ledger, wid)
    wb["wins"] = int(wb.get("wins", 0)) + 1
    wstreak = int(wb.get("streak", 0))
    wb["streak"] = wstreak + 1 if wstreak > 0 else 1
    wb["best_win_streak"] = max(int(wb.get("best_win_streak", 0)), int(wb["streak"]))
    if mode == "bracket":
        wb["bracket_streak"] = int(wb.get("bracket_streak", 0)) + 1
        wb["best_bracket_win_streak"] = max(int(wb.get("best_bracket_win_streak", 0)),
                                             int(wb["bracket_streak"]))
    wb["last_race_at"] = float(now)
    wb["last_race_seq"] = int(seq)
    lb = _bot(ledger, lid)
    lb["losses"] = int(lb.get("losses", 0)) + 1
    lstreak = int(lb.get("streak", 0))
    lb["streak"] = lstreak - 1 if lstreak < 0 else -1
    lb["worst_loss_streak"] = min(int(lb.get("worst_loss_streak", 0)), int(lb["streak"]))
    lb["bracket_streak"] = 0
    lb["last_race_at"] = float(now)
    lb["last_race_seq"] = int(seq)
    race: dict[str, Any] = {
        "seq": int(seq), "at": float(now), "cycle": int(cycle), "mode": mode,
        "winner_id": wid, "winner_name": wname, "loser_id": lid, "loser_name": lname,
        "stake": stake, "sc_stake": int(sc_stake), "friendly": bool(friendly),
    }
    race.update(_race_perf_fields("winner", winner_perf, winner))
    race.update(_race_perf_fields("loser", loser_perf, loser))
    races = ledger.setdefault("races", [])
    races.append(race)
    if len(races) > MAX_RACE_HISTORY:
        del races[:len(races) - MAX_RACE_HISTORY]
    ledger["races_total"] = int(ledger.get("races_total", 0)) + 1
    tag = " (bracket)" if mode == "bracket" else ""
    record(ledger, wid, "race_win", stake, now, cycle, f"Beat {lname} at Rivals Strip{tag} (race #{int(seq)})")
    record(ledger, lid, "race_loss", -stake, now, cycle, f"Lost to {wname} at Rivals Strip{tag} (race #{int(seq)})")
    return race


def charge_rent(ledger: dict[str, Any], racers: list[dict[str, Any]], locations: list[dict[str, Any]],
                now: float, cycle: int = 0) -> list[dict[str, Any]]:
    """Charge weekly rent to every bot whose home charges it when a 7-day period rolls over.

    A wallet never goes below $0: a bot that cannot cover the full rent pays
    what it has (no debt is carried). Returns the list of actual charges. The
    rent clock keeps running in real time even while the servers are off; the
    next due time is stored in the ledger and saved with it.
    """
    now = float(now)
    loc_by_id = {int(loc["id"]): loc for loc in locations}
    try:
        due = float(ledger.get("rent_next_at") or 0)
    except (TypeError, ValueError):
        due = 0.0
    if due <= 0:
        ledger["rent_next_at"] = now + RENT_PERIOD_SECONDS
        return []
    charged: list[dict[str, Any]] = []
    weeks = 0
    while now >= due and weeks < MAX_RENT_WEEKS_PER_TICK:
        weeks += 1
        for racer in racers:
            loc = loc_by_id.get(int(racer.get("location_id", START_LOCATION_ID)) or START_LOCATION_ID)
            if not loc:
                continue
            rent = max(0, int(loc.get("weekly_rent", 0) or 0))
            if rent <= 0:
                continue
            wallet = _wallet(racer)
            pay = min(wallet, rent)
            if pay <= 0:
                continue
            racer["wallet"] = wallet - pay
            record(ledger, int(racer["id"]), "rent", -pay, now, cycle,
                   f"{loc['name']} rent (7-day charge)")
            charged.append({"id": int(racer["id"]), "name": str(racer.get("name", "")),
                            "location_id": int(loc["id"]), "location": str(loc["name"]),
                            "rent": rent, "paid": int(pay), "due_at": due})
        due += RENT_PERIOD_SECONDS
    ledger["rent_next_at"] = due if now < due else now + RENT_PERIOD_SECONDS
    return charged


# --- summaries / snapshots -----------------------------------------------------

def bot_financials(ledger: dict[str, Any], racer: dict[str, Any]) -> dict[str, Any]:
    """Money and W-L figures for one bot, derived from the ledger and its wallet."""
    rid = str(int(racer["id"]))
    wallet = _wallet(racer)
    try:
        opening = max(0, int((ledger.get("baseline") or {}).get(rid, wallet)))
    except (TypeError, ValueError):
        opening = wallet
    bot = _repair_bot((ledger.get("bots") or {}).get(rid))
    breakdown: dict[str, dict[str, Any]] = {}
    income = 0
    spending = 0
    for kind, val in bot["kinds"].items():
        count, total = int(val["count"]), int(val["total"])
        meta = KIND_META[kind]
        breakdown[kind] = {"label": meta["label"], "short": KIND_SHORT[kind],
                           "group": meta["group"], "count": count, "total": total}
        if kind in INCOME_KINDS:
            income += total
        elif kind in COST_KINDS:
            spending += -total
        elif kind == TOURNAMENT_KIND:
            if total >= 0:
                income += total
            else:
                spending += -total
    # Income - spending equals wallet - opening whenever every wallet movement
    # was booked. Report the wallet-based profit as the headline (what the bot
    # really has) and the ledger sum separately so any mismatch is visible.
    profit = wallet - opening
    ledger_profit = income - spending
    return {
        "opening_wallet": opening, "wallet": wallet,
        "profit": profit, "ledger_profit": ledger_profit,
        "income": income, "spending": spending,
        "breakdown": breakdown,
        "wins": int(bot["wins"]), "losses": int(bot["losses"]),
        "streak": int(bot["streak"]), "best_win_streak": int(bot["best_win_streak"]),
        "worst_loss_streak": int(bot["worst_loss_streak"]),
        "bracket_streak": int(bot.get("bracket_streak", 0)),
        "best_bracket_win_streak": int(bot.get("best_bracket_win_streak", 0)),
        "last_race_at": bot["last_race_at"], "last_race_seq": bot["last_race_seq"],
        "timing": {key: bot.get(key) for key in TIME_BOT_KEYS},
    }


def _meta(ledger: dict[str, Any]) -> dict[str, Any]:
    return {"started_at": float(ledger.get("started_at", 0) or 0),
            "rent_next_at": float(ledger.get("rent_next_at", 0) or 0),
            "rent_period_seconds": RENT_PERIOD_SECONDS,
            "event_seq": int(ledger.get("event_seq", 0) or 0),
            "races_total": int(ledger.get("races_total", 0) or 0),
            "timing_seq": int(ledger.get("timing_seq", 0) or 0),
            "times_total": int(ledger.get("times_total", 0) or 0)}


def _tournament_views(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    """Event-by-event tournament stats for the dashboard, including zero-row defaults."""
    raw = ledger.get("tournaments") if isinstance(ledger.get("tournaments"), dict) else {}
    known: dict[str, dict[str, Any]] = {}
    for tid, cfg in tournamentsim.DEFAULT_EVENTS.items():
        known[str(int(tid))] = {
            "ctid": int(tid), "name": str(cfg.get("name") or f"Tournament {tid}"),
            "difficulty": _int_val(cfg.get("difficulty"), 0),
            "rounds": max(1, _int_val(cfg.get("rounds"), 5)),
            "round_prize": max(0, _int_val(cfg.get("round_prize"), 0)),
            "first_prize": max(0, _int_val(cfg.get("first_prize"), 0)),
            "stack_first_prize": bool(cfg.get("stack_first_prize", False)),
        }
    for key, raw_ev in raw.items():
        if not isinstance(raw_ev, dict):
            continue
        ev = _repair_tournament_event(raw_ev)
        base = known.get(str(key), {})
        name = ev["name"] or base.get("name") or (f"Tournament {key}" if str(key).isdigit() else str(key))
        known[str(key)] = {
            "ctid": ev["ctid"] or _int_val(base.get("ctid"), 0),
            "name": name,
            "difficulty": ev["difficulty"] or _int_val(base.get("difficulty"), 0),
            "rounds": ev["rounds"] or _int_val(base.get("rounds"), 5),
            "round_prize": ev["round_prize"] if ev["round_prize"] else _int_val(base.get("round_prize"), 0),
            "first_prize": ev["first_prize"] if ev["first_prize"] else _int_val(base.get("first_prize"), 0),
            "stack_first_prize": bool(ev["stack_first_prize"] or base.get("stack_first_prize", False)),
            "entries": ev["entries"], "paid_entries": ev["paid_entries"], "titles": ev["titles"],
            "round_wins": ev["round_wins"], "round_losses": ev["round_losses"],
            "payout_total": ev["payout_total"],
            "first_cycle": ev["first_cycle"], "last_cycle": ev["last_cycle"],
        }
    out: list[dict[str, Any]] = []
    for key, ev in known.items():
        entries = max(0, int(ev.get("entries", 0) or 0))
        paid_entries = min(entries, max(0, int(ev.get("paid_entries", 0) or 0)))
        titles = min(entries, max(0, int(ev.get("titles", 0) or 0)))
        round_wins = max(0, int(ev.get("round_wins", 0) or 0))
        round_losses = max(0, int(ev.get("round_losses", 0) or 0))
        rounds_played = round_wins + round_losses
        payout_total = max(0, int(ev.get("payout_total", 0) or 0))
        ctid = max(0, int(ev.get("ctid", 0) or 0))
        out.append({
            "key": str(key), "id": ctid, "name": str(ev.get("name") or f"Tournament {key}"),
            "difficulty": max(0, int(ev.get("difficulty", 0) or 0)),
            "rounds": max(1, int(ev.get("rounds", 5) or 5)),
            "round_prize": max(0, int(ev.get("round_prize", 0) or 0)),
            "first_prize": max(0, int(ev.get("first_prize", 0) or 0)),
            "stack_first_prize": bool(ev.get("stack_first_prize", False)),
            "entries": entries, "paid_entries": paid_entries, "titles": titles,
            "title_rate": round(titles / entries, 4) if entries else None,
            "round_wins": round_wins, "round_losses": round_losses,
            "rounds_played": rounds_played,
            "round_win_rate": round(round_wins / rounds_played, 4) if rounds_played else None,
            "payout_total": payout_total,
            "avg_payout": round(payout_total / entries, 2) if entries else None,
            "first_cycle": ev.get("first_cycle"), "last_cycle": ev.get("last_cycle"),
        })
    out.sort(key=lambda e: (e["id"] if e["id"] > 0 else 999999, -e["difficulty"], e["name"].lower(), e["key"]))
    return out


def snapshot(ledger: dict[str, Any], racers: list[dict[str, Any]], locations: list[dict[str, Any]],
             sim_meta: dict[str, Any] | None = None, generated_at: float | None = None,
             source: str = "live", saved_at: float | None = None,
             activity_lookup: Any | None = None) -> dict[str, Any]:
    """Build the complete dashboard payload from live racers/ledger or a save file.

    ``activity_lookup(racer, cycle)`` returns the bot's activity for the shown
    cycle; the live sim passes its saved cycle plan, the offline save passes the
    saved plan, and without one the wallet-gated roll (planned_activity) is used.
    """
    now = float(time.time() if generated_at is None else generated_at)
    meta = dict(sim_meta or {})
    sim_meta = meta
    cycle = int(meta.get("current_cycle") or 0)
    loc_by_id = {int(loc["id"]): loc for loc in locations}
    ladder = list(locations)
    ladder_ids = [int(loc["id"]) for loc in ladder]
    car_name = str(meta.get("bot_car_name") or DEFAULT_CAR_NAME)
    car_price = int(meta.get("bot_car_price") or DEFAULT_CAR_PRICE)

    racer_views: list[dict[str, Any]] = []
    totals: dict[str, Any] = {
        "wallet_total": 0, "opening_total": 0, "profit_total": 0, "ledger_profit_total": 0,
        "income_total": 0, "spending_total": 0,
        "bots_in_lobby": 0, "bots_in_team_race": 0, "bots_with_home": 0, "homes_bought": 0, "cars_bought": 0,
        "cars_owned_total": 0, "rent_paid_total": 0,
        "parts_bought": 0, "parts_spent_total": 0, "bots_with_parts": 0,
        "timing_runs_total": 0,
        "fastest_et": None, "fastest_et_bot": None, "fastest_et_id": None,
        "fastest_rt": None, "fastest_rt_bot": None, "fastest_rt_id": None,
        "fastest_total": None, "fastest_total_bot": None, "fastest_total_id": None,
        "best_trap": None, "best_trap_bot": None, "best_trap_id": None,
        "category_totals": {}, "by_location": {}, "racers": len(racers),
    }
    cat_totals: dict[str, int] = {}
    by_loc: dict[str, int] = {str(int(loc["id"])): 0 for loc in ladder}
    for r in racers:
        rid = int(r["id"])
        fin = bot_financials(ledger, r)
        try:
            lid = int(r.get("location_id", START_LOCATION_ID) or START_LOCATION_ID)
        except (TypeError, ValueError):
            lid = START_LOCATION_ID
        loc = loc_by_id.get(lid) or (ladder[0] if ladder else {"id": 0, "name": "?", "move_fee_cash": 0,
                                                                "weekly_rent": 0, "parking_spaces": 0,
                                                                "rent_source": "none"})
        lid = int(loc["id"])
        idx = ladder_ids.index(lid) if lid in ladder_ids else 0
        next_loc = None
        if idx + 1 < len(ladder):
            nl = ladder[idx + 1]
            next_loc = {"id": int(nl["id"]), "name": str(nl["name"]),
                        "move_fee_cash": int(nl["move_fee_cash"]),
                        "weekly_rent": int(nl["weekly_rent"]),
                        "parking_spaces": int(nl["parking_spaces"])}
        if cycle > 0:
            activity = (activity_lookup(r, cycle) if activity_lookup is not None
                        else economy.planned_activity(r, cycle))
        else:
            lobby_ids = {int(x) for x in (meta.get("rivals_lobby_ids") or [])}
            team_ids = {int(x) for x in (meta.get("team_race_ids") or [])}
            activity = "team_race" if rid in team_ids else ("rivals" if rid in lobby_ids else "tournament")
        in_lobby = activity == "rivals"
        in_team_race = activity == "team_race"
        since = r.get("location_since")
        try:
            since_f = float(since) if since is not None else None
        except (TypeError, ValueError):
            since_f = None
        cars_owned = max(1, int(r.get("cars_owned", 1) or 1))
        breakdown = fin["breakdown"]
        # Build / parts / timing views (Milestone 24). Raw racer records already carry
        # fitted, spare and history details from PlayerSim or the save file.
        fitted = copy.deepcopy(r.get("parts_fitted") or [])
        spares = copy.deepcopy(r.get("parts_spare") or [])
        history = copy.deepcopy(r.get("parts_history") or [])
        bias = carparts.normalize_bias(r.get("build_bias"), rid)
        bias_info = carparts.BIAS_INFO.get(bias, {"label": bias.title(), "strategy": ""})
        ambition = carparts.ambition_for(rid)
        ambition_info = carparts.AMBITION_INFO.get(ambition, {"label": ambition.title(), "strategy": ""})

        def _num(key: str, default: float) -> float:
            try:
                return float(r.get(key, default) if r.get(key) is not None else default)
            except (TypeError, ValueError):
                return default

        stock_weight = _num("stock_weight", _num("weight", 0.0))
        stock_hp = _num("stock_hp", _num("hp", 0.0))
        cur_weight = _num("weight", stock_weight)
        cur_hp = _num("hp", stock_hp)
        car_view = {
            "system": int(r.get("car_system", 1) or 1),
            "system_name": str(r.get("car_system_name") or "NA / headers"),
            "stock_weight": stock_weight, "stock_hp": stock_hp,
            "weight": cur_weight, "hp": cur_hp,
            "weight_change_lb": round(cur_weight - stock_weight, 2),
            "power_gain_pct": round((cur_hp / stock_hp - 1.0) * 100.0, 2) if stock_hp > 0 else 0.0,
            "rt": _num("rt", 0.0), "et": _num("et", 0.0), "bt": _num("bt", 0.0), "ts": _num("ts", 0.0),
            "et_offset": _num("et_offset", 0.0),
        }
        parts_bought_count = int(breakdown.get("part_purchase", {}).get("count", 0))
        parts_spent = -int(breakdown.get("part_purchase", {}).get("total", 0))
        view = {
            "id": rid, "name": str(r.get("name", f"Bot {rid}")),
            "style": str(r.get("style", "")), "style_label": str(r.get("style_label", "")),
            "strategy": str(r.get("strategy", "")),
            "color": "#" + str(r.get("color", "888888")), "model": int(r.get("model", 0) or 0),
            "model_name": str(r.get("model_name", "")),
            "sc": int(r.get("sc", 0) or 0), "cars_owned": cars_owned,
            "member": bool(r.get("member", True)),
            "wallet": fin["wallet"], "opening_wallet": fin["opening_wallet"],
            "profit": fin["profit"], "ledger_profit": fin["ledger_profit"],
            "income": fin["income"], "spending": fin["spending"],
            "wins": fin["wins"], "losses": fin["losses"], "streak": fin["streak"],
            "best_win_streak": fin["best_win_streak"], "worst_loss_streak": fin["worst_loss_streak"],
            "bracket_streak": fin["bracket_streak"],
            "best_bracket_win_streak": fin["best_bracket_win_streak"],
            "last_race_at": fin["last_race_at"], "last_race_seq": fin["last_race_seq"],
            "activity": activity, "in_lobby": in_lobby, "in_team_race": in_team_race,
            "location_id": lid, "location_name": str(loc["name"]), "location_since": since_f,
            "location": {"id": lid, "name": str(loc["name"]),
                         "move_fee_cash": int(loc.get("move_fee_cash", 0)),
                         "weekly_rent": int(loc.get("weekly_rent", 0)),
                         "parking_spaces": int(loc.get("parking_spaces", 0)),
                         "rent_source": str(loc.get("rent_source", "")),
                         "fee_source": str(loc.get("fee_source", ""))},
            "next_location": next_loc,
            "homes_bought": int(breakdown.get("location_purchase", {}).get("count", 0)),
            "cars_bought": int(breakdown.get("car_purchase", {}).get("count", 0)),
            "build_bias": bias, "build_bias_label": bias_info["label"],
            "build_strategy": str(bias_info.get("strategy", "")),
            "shop_ambition": ambition, "shop_ambition_label": ambition_info["label"],
            "shop_strategy": str(ambition_info.get("strategy", "")),
            "parts_fitted": fitted, "parts_spare": spares, "parts_history": history,
            "parts_count": len(fitted), "parts_spare_count": len(spares),
            "parts_bought_count": parts_bought_count, "parts_spent": parts_spent,
            "car": car_view, "timing": dict(fin["timing"]),
            "breakdown": breakdown,
        }
        racer_views.append(view)
        totals["wallet_total"] += fin["wallet"]
        totals["opening_total"] += fin["opening_wallet"]
        totals["profit_total"] += fin["profit"]
        totals["ledger_profit_total"] += fin["ledger_profit"]
        totals["income_total"] += fin["income"]
        totals["spending_total"] += fin["spending"]
        totals["cars_owned_total"] += cars_owned
        if in_lobby:
            totals["bots_in_lobby"] += 1
        if in_team_race:
            totals["bots_in_team_race"] += 1
        if lid != START_LOCATION_ID:
            totals["bots_with_home"] += 1
        totals["homes_bought"] += view["homes_bought"]
        totals["cars_bought"] += view["cars_bought"]
        totals["rent_paid_total"] += -int(breakdown.get("rent", {}).get("total", 0))
        totals["parts_bought"] += parts_bought_count
        totals["parts_spent_total"] += parts_spent
        if view["parts_count"]:
            totals["bots_with_parts"] += 1
        totals["timing_runs_total"] += int(view["timing"].get("runs") or 0)
        by_loc[str(lid)] = by_loc.get(str(lid), 0) + 1
        for kind, cat in breakdown.items():
            cat_totals[kind] = cat_totals.get(kind, 0) + int(cat["total"])
    totals["category_totals"] = cat_totals
    totals["by_location"] = by_loc
    totals["race_wins_total"] = sum(v["wins"] for v in racer_views)
    totals["race_losses_total"] = sum(v["losses"] for v in racer_views)

    # Tournament breakdown (Milestone 30): per-event counts from the permanent
    # ledger block, plus all-time payout totals from the per-bot ledger kinds.
    tour_events = _tournament_views(ledger)
    tour_entries = sum(e["entries"] for e in tour_events)
    tour_paid = sum(e["paid_entries"] for e in tour_events)
    tour_titles = sum(e["titles"] for e in tour_events)
    tour_rw = sum(e["round_wins"] for e in tour_events)
    tour_rl = sum(e["round_losses"] for e in tour_events)
    tour_payout = sum(e["payout_total"] for e in tour_events)
    tour_firsts = [int(e["first_cycle"]) for e in tour_events if e.get("first_cycle") is not None]
    tour_lasts = [int(e["last_cycle"]) for e in tour_events if e.get("last_cycle") is not None]
    paid_brackets_all = sum(int((v.get("breakdown") or {}).get("tournament", {}).get("count", 0) or 0)
                            for v in racer_views)
    totals["tournaments"] = {
        "events": tour_events,
        "entries": tour_entries, "paid_entries": tour_paid, "titles": tour_titles,
        "title_rate": round(tour_titles / tour_entries, 4) if tour_entries else None,
        "round_wins": tour_rw, "round_losses": tour_rl,
        "rounds_played": tour_rw + tour_rl,
        "round_win_rate": round(tour_rw / (tour_rw + tour_rl), 4) if (tour_rw + tour_rl) else None,
        "payout_total": tour_payout,
        "avg_payout": round(tour_payout / tour_entries, 2) if tour_entries else None,
        "all_time_payout": max(0, int(cat_totals.get(TOURNAMENT_KIND, 0) or 0)),
        "all_time_paid_entries": paid_brackets_all,
        "first_cycle": min(tour_firsts) if tour_firsts else None,
        "last_cycle": max(tour_lasts) if tour_lasts else None,
    }

    def _best(metric: str, higher: bool = False) -> tuple[float | None, int | None, str | None]:
        rows = [(float(v["timing"][metric]), int(v["id"]), str(v["name"])) for v in racer_views
                if v["timing"].get(metric) is not None]
        if not rows:
            return None, None, None
        rows.sort(key=lambda row: (-row[0] if higher else row[0], row[1]))
        return rows[0][0], rows[0][1], rows[0][2]

    for metric, prefix, higher in (("best_et", "fastest_et", False), ("best_rt", "fastest_rt", False),
                                   ("best_total", "fastest_total", False), ("best_ts", "best_trap", True)):
        val, bid, bname = _best(metric, higher=higher)
        totals[prefix] = val
        totals[prefix + "_id"] = bid
        totals[prefix + "_bot"] = bname

    ledger_meta = _meta(ledger)
    rent_next = ledger_meta["rent_next_at"]
    ledger_meta["next_rent_in"] = max(0, int(round(rent_next - now))) if rent_next > 0 else None

    sim_info = {
        "economy_cycle": int(sim_meta.get("economy_cycle", 0) or 0),
        "current_cycle": cycle or (int(sim_meta.get("economy_cycle", 0) or 0) + 1),
        "economy_cycle_seconds": int(sim_meta.get("economy_cycle_seconds", economy.ECONOMY_CYCLE_SECONDS) or economy.ECONOMY_CYCLE_SECONDS),
        "next_economy_in": sim_meta.get("next_economy_in"),
        "bot_race_seq": int(sim_meta.get("bot_race_seq", 0) or 0),
        "bot_race_held": bool(sim_meta.get("bot_race_held", False)),
        "next_bot_race_in": sim_meta.get("next_bot_race_in"),
        "bot_race_gap_seconds": sim_meta.get("bot_race_gap_seconds") or
                                [economy.BOT_RACE_MIN_GAP_SECONDS, economy.BOT_RACE_MAX_GAP_SECONDS],
        "bot_race_stakes": sim_meta.get("bot_race_stakes") or dict(economy.STYLE_STAKES),
        "bot_car_name": car_name, "bot_car_price": car_price,
        "bot_parts_enabled": bool(sim_meta.get("bot_parts_enabled", True)),
        "rivals_lobby_ids": sim_meta.get("rivals_lobby_ids") or [v["id"] for v in racer_views if v["in_lobby"]],
    }
    recent_events = [copy.deepcopy(ev) for ev in reversed((ledger.get("recent") or [])[-90:]) if isinstance(ev, dict)]
    recent_races = [copy.deepcopy(rc) for rc in reversed((ledger.get("races") or [])[-45:]) if isinstance(rc, dict)]
    recent_times = [copy.deepcopy(t) for t in reversed((ledger.get("times") or [])[-70:]) if isinstance(t, dict)]
    part_feed: list[dict[str, Any]] = []
    for v in racer_views:
        for ev in v.get("parts_history") or []:
            if not isinstance(ev, dict):
                continue
            item = copy.deepcopy(ev)
            item["bot_id"] = v["id"]
            item["bot_name"] = v["name"]
            item["model_name"] = v["model_name"]
            item["color"] = v["color"]
            item["town_name"] = str(ev.get("town_name") or v["location_name"])
            part_feed.append(item)
    part_feed.sort(key=lambda e: (float(e.get("at") or 0.0), int(e.get("seq") or 0)), reverse=True)
    # In-game teams (Milestone 31): the dashboard shows exactly the teams in the
    # live Team HQ registry and tags each bot with its current in-game team.
    team_rows = teams.dashboard_rows(ledger.get("teams"), racers)
    team_by_bot: dict[str, dict[str, Any]] = {}
    for tv in team_rows:
        for tm in tv.get("roster") or []:
            team_by_bot[str(tm.get("i"))] = {"team_id": tv["id"], "team_name": tv["name"],
                                             "team_role": int(tm.get("tr") or 0)}
    for rv in racer_views:
        rv.update(team_by_bot.get(str(rv.get("id")), {"team_id": 0, "team_name": "", "team_role": 0}))
    out: dict[str, Any] = {
        "ok": True,
        "source": source,
        "sim_online": source == "live",
        "generated_at": now,
        "saved_at": None if saved_at is None else float(saved_at),
        "sim": sim_info,
        "ledger": ledger_meta,
        "locations": [{
            "id": int(loc["id"]), "name": str(loc["name"]),
            "move_fee_cash": int(loc.get("move_fee_cash", 0)),
            "move_fee_points": int(loc.get("move_fee_points", 0) or 0),
            "weekly_rent": int(loc.get("weekly_rent", 0)),
            "parking_spaces": int(loc.get("parking_spaces", 0)),
            "rent_source": str(loc.get("rent_source", "")),
            "fee_source": str(loc.get("fee_source", "")),
            "bots": int(by_loc.get(str(int(loc["id"])), 0)),
        } for loc in ladder],
        "racers": racer_views,
        "teams": team_rows,
        "team_play": teams.play_summary(ledger.get("teams"), racers, now),
        "team_race_plan": copy.deepcopy(meta.get("team_race_plan")),
        "totals": totals,
        "recent_races": recent_races,
        "recent_events": recent_events,
        "recent_times": recent_times,
        "recent_part_history": part_feed[:90],
        "timing": {"timing_seq": int(ledger.get("timing_seq", 0) or 0),
                   "times_total": int(ledger.get("times_total", 0) or 0)},
    }
    return out


def snapshot_from_save(data: dict[str, Any], locations: list[dict[str, Any]],
                       generated_at: float | None = None) -> dict[str, Any]:
    """Build an offline dashboard snapshot from a saved playersim.json document.

    Marked ``source = "save"`` and ``sim_online = False``; timer fields are None
    because the simulator is not running. An old save without a ledger block is
    shown with zero profit and today's wallets as opening balances.
    """
    now = float(time.time() if generated_at is None else generated_at)
    cfg = data.get("config") if isinstance(data, dict) else None
    raw_racers = cfg.get("racers") if isinstance(cfg, dict) else None
    racers: list[dict[str, Any]] = []
    for item in raw_racers or []:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        r = dict(item)
        try:
            r["id"] = int(r["id"])
            r["wallet"] = max(0, int(r.get("wallet", 0) or 0))
            r["sc"] = int(r.get("sc", 0) or 0)
        except (TypeError, ValueError):
            continue
        try:
            r["cars_owned"] = max(1, int(r.get("cars_owned", 1) or 1))
        except (TypeError, ValueError):
            r["cars_owned"] = 1
        # Milestone 53: simulated players are members by default; old saves lack the flag.
        r["member"] = True if r.get("member") is None else bool(r.get("member"))
        style = str(r.get("style") or economy.style_for_racer(int(r["id"])))
        r["style"] = style
        try:
            info = economy.style_info(style)
            r.setdefault("style_label", info["style_label"])
            r.setdefault("strategy", info["strategy"])
        except Exception:
            pass
        racers.append(r)
    saved_at = data.get("saved_at") if isinstance(data, dict) else None
    try:
        saved_f = float(saved_at) if saved_at is not None else None
    except (TypeError, ValueError):
        saved_f = None
    base_time = saved_f if saved_f is not None else now
    raw_ledger = data.get("ledger") if isinstance(data, dict) else None
    if isinstance(raw_ledger, dict):
        try:
            # Work on a copy: this snapshot must never mutate or save anything.
            led = copy.deepcopy(raw_ledger)
            ensure_racers(led, racers, base_time)
        except Exception:
            led = new(racers, base_time)
    else:
        led = new(racers, base_time)
    cycle = 0
    seq = 0
    econ_seconds = economy.ECONOMY_CYCLE_SECONDS
    if isinstance(data, dict):
        try:
            cycle = int(data.get("economy_cycle", 0) or 0)
        except (TypeError, ValueError):
            cycle = 0
        try:
            seq = int(data.get("bot_race_seq", 0) or 0)
        except (TypeError, ValueError):
            seq = 0
        try:
            econ_seconds = int(data.get("economy_cycle_seconds", economy.ECONOMY_CYCLE_SECONDS) or economy.ECONOMY_CYCLE_SECONDS)
        except (TypeError, ValueError):
            econ_seconds = economy.ECONOMY_CYCLE_SECONDS
    car = data.get("bot_car") if isinstance(data, dict) and isinstance(data.get("bot_car"), dict) else {}
    sim_meta = {
        "economy_cycle": cycle, "current_cycle": cycle + 1,
        "economy_cycle_seconds": econ_seconds,
        "next_economy_in": None, "next_bot_race_in": None,
        "bot_race_seq": seq, "bot_race_held": False,
        "bot_car_price": int(car.get("price", DEFAULT_CAR_PRICE) or DEFAULT_CAR_PRICE),
        "bot_car_name": str(car.get("name") or DEFAULT_CAR_NAME),
    }
    # Saved activity plan for the shown cycle (Milestone 23); older saves or another
    # cycle fall back to the wallet-gated roll on the saved wallets.
    saved_plan: dict[int, str] = {}
    raw_activity = data.get("activity") if isinstance(data, dict) else None
    if isinstance(raw_activity, dict) and isinstance(raw_activity.get("bots"), dict):
        try:
            plan_cycle = int(raw_activity.get("cycle", -1))
        except (TypeError, ValueError):
            plan_cycle = -1
        if plan_cycle == cycle + 1:
            for key, act in raw_activity["bots"].items():
                if act in ("rivals", "tournament", "team_race"):
                    try:
                        saved_plan[int(key)] = str(act)
                    except (TypeError, ValueError):
                        continue
            saved_team_race = raw_activity.get("team_race")
            if isinstance(saved_team_race, dict):
                sim_meta["team_race_plan"] = copy.deepcopy(saved_team_race)
                sim_meta["team_race_ids"] = [int(x) for x in (saved_team_race.get("racer_ids") or [])
                                             if str(x).isdigit()]

    def _saved_activity(racer: dict[str, Any], _cycle: int) -> str:
        act = saved_plan.get(int(racer["id"]))
        return act if act else economy.planned_activity(racer, cycle + 1)

    snap = snapshot(led, racers, locations, sim_meta=sim_meta, generated_at=now,
                    source="save", saved_at=saved_f, activity_lookup=_saved_activity)
    snap["sim_online"] = False
    return snap


def empty_snapshot(locations: list[dict[str, Any]], generated_at: float | None = None,
                   reason: str = "No simulation save found yet.") -> dict[str, Any]:
    """Snapshot when there is no save file to read and the simulator is off."""
    now = float(time.time() if generated_at is None else generated_at)
    snap = snapshot(new([], now), [], locations, sim_meta={"economy_cycle": 0, "current_cycle": 1},
                    generated_at=now, source="save", saved_at=None)
    snap["sim_online"] = False
    snap["message"] = reason
    return snap
