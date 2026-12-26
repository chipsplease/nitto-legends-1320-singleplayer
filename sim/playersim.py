"""Standalone simulated-player server for Nitto 1320 Legends.

Runs separately from the game-protocol mock server. It owns invented computer
racers, their cars/stats, the 30 Hz opponent traces and match scoring. The mock
server asks this service for players and match results, then translates them
into the game client's Lingo/XML protocol and real-account payouts.

Run:
    python nitto1320/sim/playersim.py --port 8766 [--save work/saves/default/playersim.json] [--reset]

With --save the simulated racers (including Street Credit, wallets and styles), their
tournament configs and the 6-minute economy clock are auto-saved after every change and
auto-loaded on the next start. --reset ignores an existing save and writes a fresh one.
Without --save (offline tests/library use) everything stays in memory.

Each simulated racer has a tracked wallet and a personal money-making style
(sim/economy.py). Milestone 23: the 39 bots are new rookies (sim/roster.py,
sim/tournaments.json) that start like a fresh account - $0 wallet, 0 Street
Credit, Toreno and one random starter car. Every 6-minute cycle a bot does
exactly one of three activities (Milestone 37, no overlap): it is either in a
24/7 computer tournament to earn money (Amateur, Sport or Pro: the highest tier
it can realistically win with its current car, a simulated seeded five-round
bracket at that event's difficulty, paying per-round prizes and the stacked
first-place purse on a championship), in the Rivals Strip lobby racing
head-to-head (no passive payout), or on one of the two whole bot teams picked
for that cycle's automatic Team Rivals match (team_race, no passive payout).
Milestone 47 makes tournaments live: a tournament bot is locked in at the cycle
start for at most the 6-minute cycle, its rounds are played one at a time 72 s
apart (R1 at +1:12 ... the final at +6:00), every won round pays its prize and
logs one mock time slip immediately, and a lost round stops the run early. A
Strip regular freed by an early exit gets one extra seeded Rivals-lobby roll;
a pass with a wallet covering its own stake puts it in the Rivals Strip lobby
for the rest of that cycle (non-Strip bots stay idle until the next cycle).
The whole-team pairing for a cycle is drawn first (seeded random pair of
eligible all-bot teams with 2+ racers); every racer on both teams gets
team_race. Everyone else uses the individual activity roll: Strip regulars
roll a style-weighted chance each cycle (hustlers/high rollers 75% Rivals,
grinders/savers 25% Rivals), but only enter the lobby when their wallet covers
their own style stake; otherwise they stay in a tournament. Non-Strip racers
are always tournament or team_race, never in the Rivals lobby. The plan is
made when a cycle starts (wallets and teams at that moment) and saved with the
state, along with the cycle's team pairing, so a mid-cycle race result never
changes the activity of the cycle it is already in. Every 30-60 s of live
server time two random bots currently in the Rivals lobby race heads-up; the
pairing is style-based friendly (no wager, no wallet move, SC still moves and
W-L counts) or a cash race for the higher of their two style stakes (both
wallets must cover it or the slot is skipped). Events are offered to the game
mock for full live display when a human is in the Rivals Strip lobby
(outcome-only otherwise), and wallets/SC auto-save.

HTTP JSON API (localhost by default):
    GET  /health                 service summary (includes economy/race timers)
    GET  /players                all simulated players (racer records + wallet/style)
    GET  /players/<id>           one simulated player
    GET  /players?car_id=<id>    simulated player by virtual car id
    GET  /rivals/players         simulated players present in the Rivals Strip lobby
    GET  /rivals/bot-race?after= latest bot race newer than sequence `after`
    GET  /tournaments            tournament configs keyed by id
    GET  /tournaments/<id>       one tournament config
    GET  /dashboard              dashboard snapshot: per-bot ledger, homes, W-L, live feeds
    GET  /teams                  Milestone 31 in-game teams (roster, roles, funds, apps, history)
    GET  /teams/<id>             one in-game team
    POST /teams/action           apply one team action (create/apply/respond/accept/role/kick/
                                 quit/stepdown/comment/color/deposit/withdraw/disburse)
    POST /match                  score a human run vs a simulated player
    POST /reload                 reload tournaments.json from disk and save if enabled

All racer names, stats, traces, wallets and style numbers are mock placeholders, not
recovered original server data. The ledger (sim/ledger.py) records every wallet
movement, bot-vs-bot wins/losses and neighborhood purchases in the same save file.
"""
from __future__ import annotations

import argparse
import base64
import copy
import http.server
import json
import math
import os
import random
import socketserver
import sys
import threading
import time
import urllib.parse
from collections import deque
from pathlib import Path
from typing import Any

import carparts
import carshop
import economy
import garage
import ledger
import nitrous
import plates
import streetcred
import teams
import tournamentsim
import usedcars as usedcars_mod

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TOURNAMENTS_PATH = HERE / "tournaments.json"
DEALER_PATH = ROOT / "mock" / "dealer.json"
WORLD_PATH = ROOT / "mock" / "world.json"
PARTS_PATH = ROOT / "mock" / "parts.json"
PLATES_PATH = ROOT / "mock" / "plates.json"
SAVE_VERSION = 1
ECONOMY_POLL_SECONDS = 2.0

# Milestone 23: every rookie bot starts at 0 Street Credit, like a fresh human
# account (newplayer.json start_sc = 0). The old hand-set placeholder SC spread
# went away with the old roster; configs can still set "sc" explicitly.
DEFAULT_RACER_SC = 0

# Milestone 53 (owner request: "Make it so all the simulated players are members
# by default"): every simulated racer is a club member unless a save or config
# explicitly marks it non-member. Members show in the Rivals Strip room list and
# chat as members (green) and pay the member Used Cars fees.
DEFAULT_RACER_MEMBER = True


def log(*parts: Any) -> None:
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


def _ct_trace(rt: float, et: float) -> str:
    """Synthetic 30 Hz distance trace (feet per tick, cumulative-summed by the Flash client).

    Race.as setAmComp() starts playing pp entries at the opponent's green light; tStartOpp =
    2000 + 1000*max(0,bkDiff) ms after the track clock. The recovered client sets the player's
    reaction clock (`timeGreen` in Lscr-102.js runLight) at the third amber, 500 ms before the
    green lamp. CPU reaction times use that same client scale
    (`rt = 0.5 + random(0, difficulty/2)/1000`), so the car must wait only
    `hold = max(0, rt - 0.5)` seconds after the opponent's green before covering 1320 ft over
    et seconds: d(t) = 1320*((t - hold)/et)^2. The client reads cumulative entry k at about
    (k-1)/30 s, so the trace adds one lead-in tick and only clears 1320 ft at or after
    hold + et. This is a mock curve, not original server telemetry.
    """
    rt = max(0.0, float(rt))
    et = max(0.01, float(et))
    hold = max(0.0, rt - 0.5)          # rt includes the 0.5 s amber3-to-green baseline
    j_cross = max(1, int(math.ceil((hold + et) * 30.0)))
    incs: list[float] = [0.0]           # entry 0: still staging at the green light
    prev = 0.0
    for j in range(1, j_cross):
        u = max(0.0, j / 30.0 - hold)
        # Cap below 1320 ft so 2-dp rounding can never trip crossWire (d > 1320) early.
        cum = round(min(1319.99, 1320.0 * (u / et) ** 2), 2)
        incs.append(round(cum - prev, 2))
        prev = cum
    incs.append(round(1320.06 - prev, 2))  # crossing tick; final increment forced > 0
    return ",".join(("%.2f" % v).rstrip("0").rstrip(".") or "0" for v in incs)


def _load_dealer_models(path: Path) -> dict[int, dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        dealer = json.load(f)
    return {int(m["id"]): m for m in dealer.get("models", [])}


class PlayerSim:
    """Validated simulated-player roster, tournament configs, match scoring and wallets/economy."""

    def __init__(self, config_path: Path | str | None = None, dealer_path: Path | str | None = None,
                 save_path: Path | str | None = None, reset: bool = False, now_fn: Any | None = None,
                 world_path: Path | str | None = None, parts_path: Path | str | None = None,
                 buy_parts: bool = True, plates_path: Path | str | None = None,
                 usedcars_enabled: bool = True) -> None:
        self.config_path = Path(config_path) if config_path else TOURNAMENTS_PATH
        self.dealer_path = Path(dealer_path) if dealer_path else DEALER_PATH
        self.world_path = Path(world_path) if world_path else WORLD_PATH
        self.parts_path = Path(parts_path) if parts_path else PARTS_PATH
        self.parts_catalog = carparts.load_catalog(self.parts_path)
        # Mock plates: every simulated racer carries a fixed plate (home-town style + hashed
        # number) stored in the save, like an account car's plate. See sim/plates.py.
        self.plates_path = Path(plates_path) if plates_path else PLATES_PATH
        self.plate_styles = plates.load_plate_styles(self.plates_path)
        self.save_path = Path(save_path) if save_path else None
        # Uploaded custom team crests live next to the save slot (local sandbox only).
        avatar_parent = self.save_path.parent if self.save_path else (Path(__file__).resolve().parent.parent / "work")
        self.team_avatar_dir = Path(avatar_parent) / "teamavatars"
        # Bots buy town-shop parts at cycle boundaries by default; tests isolating other
        # boundary rules can switch it off without changing anything else.
        self.buy_parts = bool(buy_parts)
        self._now = now_fn or time.time
        self.lock = threading.RLock()
        self._save_lock = threading.Lock()
        self.tournaments: dict[int, dict[str, Any]] = {}
        self.racers: list[dict[str, Any]] = []
        self.by_id: dict[int, dict[str, Any]] = {}
        self.by_car: dict[int, dict[str, Any]] = {}
        self.cfg: dict[str, Any] = {}
        self.economy_at = 0.0
        self.economy_cycle = 0
        # Activity plan for the current cycle (decided from wallets and the
        # cycle's Team Rivals team pairing when the cycle starts; persisted as
        # "activity": {"cycle", "bots", "team_race"} in the save file). Every bot
        # has exactly one activity: tournament, rivals or team_race.
        self.activity_cycle = 0
        self.activities: dict[int, str] = {}
        self.team_race: dict[str, Any] | None = None
        # Milestone 47: live tournament runs for the current cycle. Each
        # tournament-activity bot has a run with its seeded five-round bracket
        # revealed one round every 72 s (final at +6:00); a loss stops the run
        # early. extra_lobby holds Strip regulars freed by an early exit that
        # passed their one extra Rivals lobby roll (per-cycle state).
        self.tournament_cycle = -1
        self.tournament_runs: dict[int, dict[str, Any]] = {}
        self.extra_lobby: dict[int, dict[str, Any]] = {}
        # Milestone 39: the Rivals Strip lobby is split into a race queue (the
        # racers in the Next Match panel, even-sized so every queued bot is in a
        # paired row) and idle spectators who stay in the room and can be
        # challenged by a human. A challenged spectator races the human and is
        # then added to the queue (the oldest queued bot steps back to spectate).
        # Milestone 49: every queued bot is booked into exactly ONE pending race
        # (rivals_booked: fixed pair, mode coin, friendly/cash plan), so no bot is
        # ever queued for a heads-up race and a bracket race at once. The two racers
        # of the race in progress are marked rivals_racing: they are left out of the
        # pending bookings and cannot accept a human challenge until that race ends.
        self.rivals_queue_cycle = -1
        self.rivals_queue_ids: list[int] = []
        self.rivals_racing: dict[int, dict[str, Any]] = {}
        self.rivals_booked: list[dict[str, Any]] = []
        self.rivals_booked_cycle = -1
        self.rivals_booked_free: tuple[int, ...] = ()
        self.rivals_booking_round = 0
        self.bot_race_at = 0.0
        self.bot_race_seq = 0
        self.bot_races: deque[dict[str, Any]] = deque(maxlen=32)
        # Short leases set by a viewing client: while any lease is live the sim does
        # not settle a new bot race, so one display finishes before the next race.
        self.bot_holds: dict[str, float] = {}
        self.loaded_from_save = False
        # Milestone 34: bots shop the full cash-priced dealer catalog at cycle
        # boundaries (sim/carshop.py). car_price/car_name remain the cheapest car
        # placeholder used for spare-car net-worth valuation and older metadata.
        self.car_price, self.car_name = self._cheapest_car_price()
        self.dealer_models: dict[int, dict[str, Any]] = _load_dealer_models(self.dealer_path)
        # Neighborhood ladder: names/cash fees/parking from the official guide data in
        # mock/world.json; bots pay cash only, never income, rent every 7 real days.
        self.locations = ledger.load_locations(self.world_path)
        # Milestone 48: Used Cars (classifieds). Bot listings and sales live here;
        # human account cars stay locked in their own garage on the mock server.
        self.usedcars_enabled = bool(usedcars_enabled)
        self.usedcar_cfg = usedcars_mod.load_config(self.world_path)
        self.usedcar_listings: dict[int, dict[str, Any]] = {}
        self.usedcar_next_id = 1
        self.usedcar_next_list_at: dict[int, float] = {}
        self.usedcar_next_buy_at: dict[int, float] = {}
        self.usedcar_trades: dict[int, dict[str, Any]] = {}
        self.usedcar_next_trade_id = 1
        self.ledger: dict[str, Any] = {}
        self.load_config(self._read_base_config())
        if self.save_path and not reset and self.save_path.exists():
            if self._load_saved():
                self.loaded_from_save = True
            else:
                self.economy_at = float(self._now())
                self.economy_cycle = 0
                self.bot_race_seq = 0
                self.bot_races.clear()
                self.ledger = ledger.new(self.racers, self.economy_at)
                self._plan_activity_locked(started_at=self.economy_at)
                self._save("fresh after failed load")
        else:
            self.economy_at = float(self._now())
            self.economy_cycle = 0
            self.bot_race_seq = 0
            self.bot_races.clear()
            self.ledger = ledger.new(self.racers, self.economy_at)
            self._plan_activity_locked(started_at=self.economy_at)
            if self.save_path:
                self._save("reset" if reset else "fresh start")
        # Offline time never accrues bot races; resume with a fresh 30-60 s gap.
        self.bot_race_at = float(self._now()) + economy.race_gap_seconds()

    def _read_base_config(self) -> dict[str, Any]:
        if self.config_path.exists():
            with self.config_path.open("r", encoding="utf-8") as f:
                return json.load(f)
        return {"tournaments": {}, "racers": []}

    def _cheapest_car_price(self) -> tuple[int, str]:
        """Cheapest cash-priced dealer model: legacy spare-car net-worth placeholder."""
        try:
            models = _load_dealer_models(self.dealer_path)
            options = [(int(m.get("cash", 0) or 0), str(m.get("name", ""))) for m in models.values()
                       if int(m.get("cash", 0) or 0) > 0]
            if options:
                price, name = min(options)
                return price, name
        except Exception:
            pass
        return 4500, "Honda CRX Si"

    def _racer_plate(self, raw: dict[str, Any], rid: int, location_id: int) -> tuple[int, str]:
        """Keep a stored valid racer plate, otherwise assign the mock stock plate for its home town."""
        return plates.racer_plate(
            {"id": rid, "location_id": location_id,
             "plate_id": raw.get("plate_id"), "plate_num": raw.get("plate_num")},
            self.plate_styles,
        )

    def load_config(self, cfg: dict[str, Any], dealer_path: Path | str | None = None) -> dict[str, Any]:
        """Validate and apply a tournaments config atomically. Raises ValueError on bad data."""
        models_by_id = _load_dealer_models(Path(dealer_path) if dealer_path else self.dealer_path)
        loc_ids = {int(loc["id"]) for loc in self.locations}
        tournaments: dict[int, dict[str, Any]] = {}
        for tid_raw, tc in (cfg.get("tournaments") or {}).items():
            tid = int(tid_raw)
            tournaments[tid] = {
                "id": tid,
                "name": str(tc.get("name", "Tournament")),
                "class": str(tc.get("class", "")),
                "difficulty": int(tc.get("difficulty", 0)),
                "rounds": int(tc.get("rounds", 5)),
                "round_prize": int(tc.get("round_prize", 0)),
                "first_prize": int(tc.get("first_prize", 0)),
                "enabled": bool(tc.get("enabled", False)),
                "stack_first_prize": bool(tc.get("stack_first_prize", False)),
            }
        racers: list[dict[str, Any]] = []
        by_id: dict[int, dict[str, Any]] = {}
        by_car: dict[int, dict[str, Any]] = {}
        for index, raw in enumerate(cfg.get("racers") or []):
            rid = int(raw["id"])
            car_id = int(raw["car_id"])
            model_id = int(raw["model"])
            name = str(raw["name"]).strip()
            color = str(raw.get("color", "C62828")).upper()
            if rid in by_id:
                raise ValueError(f"duplicate computer racer id {rid}")
            if car_id in by_car:
                raise ValueError(f"duplicate computer racer car id {car_id}")
            if car_id < 90000:
                raise ValueError(f"computer racer car id {car_id} must be >= 90000")
            if not name:
                raise ValueError("computer racer without a name")
            if len(color) != 6 or any(ch not in "0123456789ABCDEF" for ch in color):
                raise ValueError(f"computer racer {name}: bad color {color}")
            if model_id not in models_by_id:
                raise ValueError(f"computer racer {name}: unknown model {model_id}")
            # Stock weight/hp/RT/ET-offset are the base build. A saved or edited racer can
            # carry fitted parts; effective numbers are recomputed from stock + parts with
            # the same placeholder model the shop uses, so old stock racers are unchanged.
            stock_weight = float(raw.get("stock_weight", raw["weight"]))
            stock_hp = float(raw.get("stock_hp", raw["hp"]))
            if stock_weight <= 0 or stock_hp <= 0:
                raise ValueError(f"computer racer {name}: weight/hp must be positive")
            stock_rt = round(float(raw.get("stock_rt", raw.get("rt", 0.6))), 3)
            stock_et_off = round(float(raw.get("stock_et_offset", raw.get("et_offset", 0.2))), 3)
            if stock_rt < 0 or stock_et_off < 0:
                raise ValueError(f"computer racer {name}: negative rt/et_offset")
            fitted = carparts.normalize_fitted(raw.get("parts_fitted"), self.parts_catalog)
            spares = carparts.normalize_spares(raw.get("parts_spare"), self.parts_catalog)
            history = carparts.normalize_history(raw.get("parts_history"))
            build_bias = carparts.normalize_bias(raw.get("build_bias"), rid)
            perf = carparts.compute_car_stats(stock_weight, stock_hp, stock_rt, stock_et_off,
                                              fitted, self.parts_catalog)
            weight, hp, rt = float(perf["weight"]), float(perf["hp"]), float(perf["rt"])
            et_off, bt, et, ts = (float(perf["et_offset"]), float(perf["bt"]),
                                  float(perf["et"]), float(perf["ts"]))
            n_shot = float(perf.get("nitrous_shot", 0.0) or 0.0)
            n_tank = float(perf.get("nitrous_tank", 0.0) or 0.0)
            raw_n_rem = raw.get("nitrous_remaining")
            try:
                n_rem = float(raw_n_rem) if raw_n_rem not in (None, "") else n_tank
            except (TypeError, ValueError):
                n_rem = n_tank
            n_rem = 0.0 if n_tank <= 0 else max(0.0, min(n_tank, n_rem))
            sc = int(raw.get("sc", DEFAULT_RACER_SC))
            if sc < 0:
                raise ValueError(f"computer racer {name}: negative street credit")
            style_raw = raw.get("style")
            if style_raw not in (None, ""):
                style = str(style_raw).strip().lower().replace(" ", "_").replace("-", "_")
                if style not in economy.STYLES:
                    raise ValueError(f"computer racer {name}: unknown style {style_raw!r}")
            else:
                style = economy.style_for_racer(rid, index)
            if raw.get("wallet") is None:
                wallet = economy.seed_wallet(style)
            else:
                try:
                    wallet = int(raw["wallet"])
                except (TypeError, ValueError):
                    raise ValueError(f"computer racer {name}: bad wallet {raw.get('wallet')!r}") from None
                if wallet < 0:
                    raise ValueError(f"computer racer {name}: negative wallet")
            if raw.get("cars_owned") is None:
                cars_owned = 1
            else:
                try:
                    cars_owned = int(raw["cars_owned"])
                except (TypeError, ValueError):
                    raise ValueError(f"computer racer {name}: bad cars_owned {raw.get('cars_owned')!r}") from None
                if cars_owned < 1:
                    raise ValueError(f"computer racer {name}: must own at least one car")
            member_raw = raw.get("member")
            member = DEFAULT_RACER_MEMBER if member_raw is None else bool(member_raw)
            if raw.get("location_id") in (None, ""):
                location_id = int(ledger.START_LOCATION_ID)
            else:
                try:
                    location_id = int(raw["location_id"])
                except (TypeError, ValueError):
                    raise ValueError(f"computer racer {name}: bad location_id {raw.get('location_id')!r}") from None
                if location_id not in loc_ids:
                    raise ValueError(f"computer racer {name}: unknown location_id {location_id}")
            location_since = raw.get("location_since")
            if location_since in (None, ""):
                location_since = None
            else:
                try:
                    location_since = float(location_since)
                except (TypeError, ValueError):
                    raise ValueError(f"computer racer {name}: bad location_since {raw.get('location_since')!r}") from None
                if not math.isfinite(location_since) or location_since < 0:
                    raise ValueError(f"computer racer {name}: bad location_since {location_since!r}")
            tournament_ok = bool(raw.get("tournament", True))
            plate_id, plate_num = self._racer_plate(raw, rid, location_id)
            garage_spares = garage.normalize_spares(raw.get("garage") or [], rid, models_by_id)
            racer = {
                "id": rid, "car_id": car_id, "name": name, "model": model_id,
                "model_name": str(models_by_id[model_id].get("name", raw.get("model_name", ""))),
                "color": color, "plate_id": plate_id, "plate_num": plate_num,
                "weight": weight, "hp": hp, "rt": rt, "bt": bt, "et": et, "ts": ts,
                "et_offset": et_off, "total": round(rt + et - bt, 3), "pp": _ct_trace(rt, et), "sc": sc,
                "stock_weight": stock_weight, "stock_hp": stock_hp, "stock_rt": stock_rt,
                "stock_et_offset": stock_et_off, "car_system": int(perf["system"]),
                "car_system_name": str(perf["system_name"]), "build_bias": build_bias,
                "nitrous_shot": round(n_shot, 2), "nitrous_tank": round(n_tank, 2),
                "nitrous_bottles": int(perf.get("nitrous_bottles", 0) or 0),
                "nitrous_remaining": round(n_rem, 3),
                "parts_fitted": fitted, "parts_spare": spares, "parts_history": history,
                "garage": garage_spares,
                "style": style, "wallet": wallet, "cars_owned": cars_owned,
                "member": member,
                "location_id": location_id, "location_since": location_since,
                "tournament": tournament_ok, **economy.style_info(style),
            }
            racers.append(racer)
            by_id[rid] = racer
            by_car[car_id] = racer
        n_tournament = sum(1 for r in racers if r.get("tournament", True))
        if racers and n_tournament != 31:
            # The client's bracket has 32 seats: 31 tournament-roster racers + the player.
            # The ranking-board animation and bracket generator assume exactly 31 entries
            # from ctgr. Extra Rivals Strip regulars (tournament=false, ids 5032-5039) are
            # simulated lobby/economy bots and are filtered out of ctgr by the game mock.
            raise ValueError(f"24/7 tournaments need exactly 31 computer racers, found {n_tournament} "
                             f"(plus {len(racers) - n_tournament} extra lobby bot(s))")
        with self.lock:
            self.cfg = cfg
            self.tournaments = tournaments
            self.racers = racers
            self.by_id = by_id
            self.by_car = by_car
        return self.summary(advance=False)

    def reload(self) -> dict[str, Any]:
        """Reload tournaments.json from disk (base placeholders), reset clocks; saves if enabled."""
        self.load_config(self._read_base_config())
        now = float(self._now())
        with self.lock:
            self.economy_at = now
            self.economy_cycle = 0
            self.bot_race_seq = 0
            self.bot_races.clear()
            self.bot_holds.clear()
            self.ledger = ledger.new(self.racers, now)
            self._plan_activity_locked(started_at=now)
            self.rivals_queue_cycle = -1
            self.rivals_queue_ids = []
            self.rivals_racing = {}
            self.rivals_booked = []
            self.rivals_booked_cycle = -1
            self.rivals_booked_free = ()
            self.rivals_booking_round = 0
            self.usedcar_listings = {}
            self.usedcar_next_id = 1
            self.usedcar_next_list_at = {}
            self.usedcar_next_buy_at = {}
            self.usedcar_trades = {}
            self.usedcar_next_trade_id = 1
            self.bot_race_at = now + economy.race_gap_seconds()
            self.loaded_from_save = False
        self._save("reload base config")
        return self.summary(advance=False)

    # --- persistence: one JSON file owned by this process (auto-save / auto-load) ---

    def _export_config_locked(self) -> dict[str, Any]:
        tournaments: dict[str, dict[str, Any]] = {}
        for tid, tc in sorted(self.tournaments.items()):
            tournaments[str(tid)] = {k: tc.get(k) for k in (
                "name", "class", "difficulty", "rounds", "round_prize", "first_prize", "enabled",
                "stack_first_prize")}
        racers = [{
            "id": int(r["id"]), "car_id": int(r["car_id"]), "name": r["name"], "model": int(r["model"]),
            "color": r["color"], "plate_id": int(r.get("plate_id", 0) or 0),
            "plate_num": str(r.get("plate_num") or ""),
            "nitrous_remaining": round(float(r.get("nitrous_remaining", 0.0) or 0.0), 3),
            "weight": float(r["weight"]), "hp": float(r["hp"]),
            "rt": float(r["rt"]),
            "et_offset": float(r.get("et_offset", round(float(r["et"]) - float(r["bt"]), 3))),
            "stock_weight": float(r.get("stock_weight", r["weight"])),
            "stock_hp": float(r.get("stock_hp", r["hp"])),
            "stock_rt": float(r.get("stock_rt", r["rt"])),
            "stock_et_offset": float(r.get("stock_et_offset", r.get("et_offset", 0.2))),
            "car_system": int(r.get("car_system", 1) or 1),
            "car_system_name": str(r.get("car_system_name") or "NA / headers"),
            "build_bias": str(r.get("build_bias") or carparts.bias_for(int(r["id"]))),
            "parts_fitted": copy.deepcopy(r.get("parts_fitted") or []),
            "parts_spare": copy.deepcopy(r.get("parts_spare") or []),
            "parts_history": copy.deepcopy(r.get("parts_history") or []),
            "garage": copy.deepcopy(r.get("garage") or []),
            "sc": int(r["sc"]), "style": r["style"], "wallet": int(r["wallet"]),
            "cars_owned": int(r.get("cars_owned", 1)),
            "member": bool(r.get("member", DEFAULT_RACER_MEMBER)),
            "location_id": int(r.get("location_id", ledger.START_LOCATION_ID)),
            "location_since": (float(r["location_since"]) if r.get("location_since") is not None else None),
            "tournament": bool(r.get("tournament", True)),
        } for r in self.racers]
        return {
            "tournaments": tournaments,
            "racers": racers,
        }

    def export_state(self) -> dict[str, Any]:
        with self.lock:
            out: dict[str, Any] = {
                "version": SAVE_VERSION,
                "saved_at": float(self._now()),
                "economy_cycle": int(self.economy_cycle),
                "economy_cycle_seconds": economy.ECONOMY_CYCLE_SECONDS,
                "bot_race_seq": int(self.bot_race_seq),
                "bot_car": {"name": str(self.car_name), "price": int(self.car_price)},
                "config": self._export_config_locked(),
                "ledger": copy.deepcopy(self.ledger),
                "activity": {"cycle": int(self.activity_cycle),
                             "bots": {str(rid): act for rid, act in sorted(self.activities.items())},
                             "team_race": copy.deepcopy(self.team_race)},
                "rivals_queue": {"cycle": int(self.rivals_queue_cycle),
                                 "queued": [int(x) for x in self.rivals_queue_ids],
                                 "racing": {str(rid): copy.deepcopy(info)
                                            for rid, info in sorted(self.rivals_racing.items())},
                                 "booked": copy.deepcopy(self.rivals_booked),
                                 "booked_cycle": int(self.rivals_booked_cycle),
                                 "booked_free": [int(x) for x in self.rivals_booked_free],
                                 "booking_round": int(self.rivals_booking_round)},
                "tournament_runs": {
                    "cycle": int(self.tournament_cycle),
                    "runs": {str(rid): copy.deepcopy(run)
                             for rid, run in sorted(self.tournament_runs.items())},
                    "released": {str(rid): copy.deepcopy(info)
                                 for rid, info in sorted(self.extra_lobby.items())},
                },
                "usedcars": {
                    "next_id": int(self.usedcar_next_id),
                    "listings": {str(lid): copy.deepcopy(listing)
                                 for lid, listing in sorted(self.usedcar_listings.items())},
                    "next_list_at": {str(rid): float(at) for rid, at in sorted(self.usedcar_next_list_at.items())},
                    "next_buy_at": {str(rid): float(at) for rid, at in sorted(self.usedcar_next_buy_at.items())},
                    "trades": {str(tid): copy.deepcopy(trade)
                               for tid, trade in sorted(self.usedcar_trades.items())},
                    "next_trade_id": int(self.usedcar_next_trade_id),
                },
            }
            return out

    def _save(self, reason: str = "") -> bool:
        if not self.save_path:
            return False
        try:
            with self._save_lock:
                data = self.export_state()
                self.save_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.save_path.with_name(self.save_path.name + f".tmp{os.getpid()}")
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                os.replace(tmp, self.save_path)
            log("SAVE player-sim", reason, "racers", len(data["config"]["racers"]),
                "cycle", data["economy_cycle"], "->", self.save_path)
            return True
        except Exception as exc:
            log("SAVE FAILED player-sim", reason, repr(exc))
            return False

    def _load_saved(self) -> bool:
        try:
            data = json.loads(self.save_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("save is not a JSON object")
            if int(data.get("version", 0)) != SAVE_VERSION:
                raise ValueError(f"unsupported save version {data.get('version')!r}")
            cfg = data.get("config")
            if not isinstance(cfg, dict):
                raise ValueError("save has no config")
            cycle = int(data.get("economy_cycle", 0))
            if cycle < 0:
                raise ValueError("negative economy cycle")
            race_seq = int(data.get("bot_race_seq", 0))
            if race_seq < 0:
                raise ValueError("negative bot race sequence")
            # Merge racers added to the base config after this save was written (for
            # example the 8 extra Strip regulars 5032-5039): saved records win for ids
            # already present, new base-config racers join with their seed wallet/SC/style.
            base_cfg = self._read_base_config()
            saved_racers = [r for r in (cfg.get("racers") or []) if isinstance(r, dict)]
            saved_ids = {int(r.get("id", 0)) for r in saved_racers}
            added_racers = [dict(r) for r in (base_cfg.get("racers") or [])
                            if isinstance(r, dict) and int(r.get("id", 0)) not in saved_ids]
            merged_cfg = dict(cfg)
            merged_cfg["racers"] = saved_racers + added_racers
            # Editable event settings (enabled flags, payouts, difficulty, stack rule) come
            # from the base tournaments.json so Milestone 27 enables Sport/Pro and the new
            # payout rules on older saves too; saved data keeps any unknown extra events.
            base_events = dict(base_cfg.get("tournaments") or {})
            saved_events = dict(cfg.get("tournaments") or {})
            saved_events.update({str(k): dict(v) for k, v in base_events.items()})
            merged_cfg["tournaments"] = saved_events
            self.load_config(merged_cfg)
            now = float(self._now())
            ledger_migrated = False
            raw_ledger = data.get("ledger")
            if isinstance(raw_ledger, dict):
                try:
                    self.ledger, repaired = ledger.ensure_racers(raw_ledger, self.racers, now)
                    ledger_migrated = bool(repaired)
                except Exception as exc:
                    log("player-sim save: ledger block unusable (%r); starting a fresh ledger baseline" % (exc,))
                    self.ledger = ledger.new(self.racers, now)
                    ledger_migrated = True
            else:
                # A save written before the ledger existed: today's wallets become the
                # opening balances, so profit counts from this upgrade onward.
                self.ledger = ledger.new(self.racers, now)
                ledger_migrated = True
            # Older saves stored only cars_owned. Rebuild each bot's spare-car list
            # from known car_purchase notes and deterministic mock placeholders so
            # Viewer -> profile -> Garage can show every car the bot owns.
            garage_backfilled = 0
            recent_events = self.ledger.get("recent") if isinstance(self.ledger, dict) else []
            for racer in self.racers:
                if garage.backfill_garage(racer, recent_events, self.dealer_models):
                    garage_backfilled += 1
            if garage_backfilled:
                log("player-sim save migration: garages backfilled for", garage_backfilled, "bot(s)")
            with self.lock:
                self.economy_cycle = cycle
                self.bot_race_seq = race_seq
                self.bot_races.clear()
                self.bot_holds.clear()
                # Restore the saved activity plan for the current cycle; old saves without
                # one (or a stale cycle) get a fresh plan from the loaded wallets, where
                # rookies at $0 all go to tournaments.
                self._restore_activity_locked(data.get("activity"))
                self._restore_rivals_queue_locked(data.get("rivals_queue"))
                # Offline time does not accrue: the living economy resumes from now.
                self.economy_at = now
                # Live tournament progress (Milestone 47): keep resolved rounds and
                # paid prizes, re-anchor pending rounds so the next one is due 72 s
                # after the reload and the last one no later than the cycle end.
                # Saves written before live runs existed start fresh runs from now.
                runs_restored = self._restore_tournament_runs_locked(data.get("tournament_runs"), now)
                self._restore_usedcars_locked(data.get("usedcars"), now)
            if added_racers or ledger_migrated or garage_backfilled or not runs_restored:
                reasons: list[str] = []
                if added_racers:
                    reasons.append("added %d racer(s)" % len(added_racers))
                    log("player-sim save migration: added %d new racer(s) %s"
                        % (len(added_racers), [int(r["id"]) for r in added_racers]))
                if ledger_migrated and not added_racers:
                    reasons.append("ledger block %d bots" % len(self.racers))
                    log("player-sim save migration: ledger block initialised or upgraded for",
                        len(self.racers), "bot(s)")
                elif raw_ledger is None:
                    reasons.append("ledger baseline %d bots" % len(self.racers))
                if garage_backfilled:
                    reasons.append("garages %d bots" % garage_backfilled)
                if not runs_restored:
                    reasons.append("tournament runs %d bots" % len(self.tournament_runs))
                    log("player-sim save migration: live tournament runs started for", len(self.tournament_runs), "bot(s)")
                self._save("save migration: " + ", ".join(reasons or ["ledger"]))
            log("LOADED player-sim save", self.save_path, "racers", len(self.racers), "cycle", cycle,
                "bot_race_seq", race_seq)
            return True
        except Exception as exc:
            log("LOAD FAILED player-sim", self.save_path, repr(exc), "- starting from base config")
            try:
                self.save_path.replace(self.save_path.with_name(self.save_path.name + ".corrupt"))
            except OSError:
                pass
            self.load_config(self._read_base_config())
            return False

    # --- Used Cars (classifieds, Milestone 48) --------------------------------

    def _restore_usedcars_locked(self, raw: Any, now: float) -> None:
        """Restore saved listings, fee/expiry records, and bot market schedules."""
        self.usedcar_listings = {}
        self.usedcar_next_id = 1
        self.usedcar_next_list_at = {}
        self.usedcar_next_buy_at = {}
        self.usedcar_trades = {}
        self.usedcar_next_trade_id = 1
        if not isinstance(raw, dict):
            return
        saved = raw.get("listings") if isinstance(raw.get("listings"), dict) else {}
        max_id = 0
        for key, rec in saved.items():
            try:
                lid = int(key)
            except (TypeError, ValueError):
                continue
            if lid <= 0 or not isinstance(rec, dict):
                continue
            try:
                model = int(rec.get("model", 0) or 0)
                price = int(rec.get("price", 0) or 0)
            except (TypeError, ValueError):
                continue
            if model <= 0 or price < 0:
                continue
            status = str(rec.get("status") or "listed").lower()
            if status not in usedcars_mod.STATUS_CODES:
                status = "listed"
            seller_kind = str(rec.get("seller_kind") or "bot").lower()
            if seller_kind not in ("bot", "account"):
                seller_kind = "bot"
            et = int(rec.get("engine_type", 0) or 0)
            if et not in (1, 2, 3):
                et = usedcars_mod.engine_type_for_model(self.dealer_models, model)
            hp, tq = usedcars_mod.model_power(self.dealer_models, model)
            try:
                closed_at = float(rec["closed_at"]) if rec.get("closed_at") is not None else None
            except (TypeError, ValueError):
                closed_at = None
            try:
                source_slot = int(rec["source_slot"]) if rec.get("source_slot") is not None else None
            except (TypeError, ValueError):
                source_slot = None
            # Listing snapshots carry only installed part nodes (or the no-parts marker):
            # strip garage <parts/>/<decals/> placeholders from older saves so the stock
            # client's "Installed Parts" popup never shows "undefined".
            car_xml = usedcars_mod.clean_listing_car_xml(rec.get("car_xml") or "")
            # Older saves predate the parts list; recover installed parts from the car snapshot.
            parts = usedcars_mod.normalize_listing_parts(rec.get("parts"), self.parts_catalog, car_xml=car_xml)
            norm = {
                "id": lid,
                "seller_kind": seller_kind,
                "seller_id": str(rec.get("seller_id") or ""),
                "seller_name": str(rec.get("seller_name") or ""),
                "model": model,
                "model_name": str(rec.get("model_name") or usedcars_mod.model_name(self.dealer_models, model)),
                "color": str(rec.get("color") or "E0E0E0").upper(),
                "price": price,
                "private": bool(rec.get("private", False)),
                "pw_hash": str(rec.get("pw_hash") or ""),
                "trades": bool(rec.get("trades", True)),
                "status": status,
                "created_at": float(rec.get("created_at") or now),
                "expires_at": float(rec.get("expires_at") or now),
                "closed_at": closed_at,
                "source_car_id": int(rec.get("source_car_id", 0) or 0),
                "source_slot": source_slot,
                "source": copy.deepcopy(rec.get("source")) if isinstance(rec.get("source"), dict) else {},
                "engine_type": et,
                "hp": int(rec.get("hp") or hp),
                "tq": int(rec.get("tq") or tq),
                "car_xml": car_xml,
                "parts": parts,
                "aci": int(rec.get("aci") or usedcars_mod.aci_for_listing(lid)),
                "buyer_kind": rec.get("buyer_kind"),
                "buyer_id": rec.get("buyer_id"),
                "buyer_name": rec.get("buyer_name"),
                "fee_paid": int(rec.get("fee_paid", 0) or 0),
                "sale_fee": int(rec.get("sale_fee", 0) or 0),
                "proceeds": int(rec.get("proceeds", 0) or 0),
                "payout_due": bool(rec.get("payout_due", seller_kind == "account")),
                "payout_settled": bool(rec.get("payout_settled", False)),
            }
            self.usedcar_listings[lid] = norm
            max_id = max(max_id, lid)
        try:
            next_id = int(raw.get("next_id", 0) or 0)
        except (TypeError, ValueError):
            next_id = 0
        self.usedcar_next_id = max(1, next_id, max_id + 1)
        for field, attr in (("next_list_at", "usedcar_next_list_at"),
                            ("next_buy_at", "usedcar_next_buy_at")):
            source = raw.get(field) if isinstance(raw.get(field), dict) else {}
            out: dict[int, float] = {}
            for key, value in source.items():
                try:
                    out[int(key)] = float(value)
                except (TypeError, ValueError):
                    continue
            setattr(self, attr, out)
        # Trade offers: restore the pending and closed offer history.
        saved_trades = raw.get("trades") if isinstance(raw.get("trades"), dict) else {}
        max_trade_id = 0
        for key, tr in saved_trades.items():
            try:
                tid = int(key)
            except (TypeError, ValueError):
                continue
            if tid <= 0 or not isinstance(tr, dict):
                continue
            status = str(tr.get("status") or "pending").lower()
            if status not in usedcars_mod.TRADE_STATUS_CODES:
                status = "expired"
            try:
                offer_id = int(tr.get("offer_listing_id", 0) or 0)
                target_id = int(tr.get("target_listing_id", 0) or 0)
            except (TypeError, ValueError):
                continue
            if offer_id <= 0 or target_id <= 0:
                continue
            def _restore_snapshot(raw_snap: Any) -> dict[str, Any]:
                snap = copy.deepcopy(raw_snap) if isinstance(raw_snap, dict) else {}
                snap["parts"] = usedcars_mod.normalize_listing_parts(snap.get("parts"), self.parts_catalog)
                return snap
            norm_trade = {
                "id": tid, "status": status, "offer_listing_id": offer_id,
                "target_listing_id": target_id,
                "offerer_kind": str(tr.get("offerer_kind") or "account").lower(),
                "offerer_id": str(tr.get("offerer_id") or ""),
                "offerer_name": str(tr.get("offerer_name") or ""),
                "target_kind": str(tr.get("target_kind") or "bot").lower(),
                "target_id": str(tr.get("target_id") or ""),
                "target_name": str(tr.get("target_name") or ""),
                "created_at": float(tr.get("created_at") or now),
                "closed_at": (float(tr["closed_at"]) if tr.get("closed_at") is not None else None),
                "fee": int(tr.get("fee", 0) or 0), "fee_paid": bool(tr.get("fee_paid", False)),
                "fee_payer": str(tr.get("fee_payer") or ""),
                "delivered_offerer": bool(tr.get("delivered_offerer", False)),
                "delivered_target": bool(tr.get("delivered_target", False)),
                "offer_snapshot": _restore_snapshot(tr.get("offer_snapshot")),
                "target_snapshot": _restore_snapshot(tr.get("target_snapshot")),
            }
            self.usedcar_trades[tid] = norm_trade
            max_trade_id = max(max_trade_id, tid)
        try:
            next_tid = int(raw.get("next_trade_id", 0) or 0)
        except (TypeError, ValueError):
            next_tid = 0
        self.usedcar_next_trade_id = max(1, next_tid, max_trade_id + 1)
        # Offline time never accrues market activity: after a load, bots wait a short
        # grace before listing due spares (so reloading a snapshot does not immediately
        # change the garage before the user has even seen it).
        grace = float(now) + usedcars_mod.USEDCAR_RELOAD_GRACE_SECONDS
        for racer in self.racers:
            rid = self._int_or_zero(racer.get("id"))
            self.usedcar_next_list_at[rid] = max(self.usedcar_next_list_at.get(rid, 0.0), grace)

    def _close_pending_trades_locked(self, listing_ids: Any, now: float,
                                     keep_trade_id: int | None = None) -> int:
        """Expire pending trade offers that mention any of the closed listings (lock held)."""
        ids = {self._int_or_zero(x) for x in (listing_ids or [])}
        if not ids:
            return 0
        closed = 0
        for trade in self.usedcar_trades.values():
            if trade.get("status") != "pending":
                continue
            if keep_trade_id is not None and int(trade.get("id", 0) or 0) == int(keep_trade_id):
                continue
            if int(trade.get("offer_listing_id", 0) or 0) in ids \
                    or int(trade.get("target_listing_id", 0) or 0) in ids:
                trade["status"] = "expired"
                trade["closed_at"] = float(now)
                closed += 1
        return closed

    def _expire_usedcars_locked(self, now: float) -> list[str]:
        """Close active listings whose six days are up; return log lines (lock held)."""
        lines: list[str] = []
        closed_ids: list[int] = []
        for listing in self.usedcar_listings.values():
            if listing.get("status") != "listed":
                continue
            try:
                if float(now) < float(listing.get("expires_at", 0.0) or 0.0):
                    continue
            except (TypeError, ValueError):
                continue
            listing["status"] = "expired"
            listing["closed_at"] = float(now)
            closed_ids.append(int(listing.get("id", 0) or 0))
            if listing.get("seller_kind") == "bot":
                rid = self._int_or_zero(listing.get("seller_id"))
                seller = self.by_id.get(rid)
                if seller is not None:
                    garage.add_spare(seller, listing.get("model"), listing.get("color"), self.dealer_models,
                                     name=listing.get("model_name"), parts=listing.get("parts"))
                    seller["cars_owned"] = 1 + len(seller.get("garage") or [])
                lines.append("usedcar expired: %s's %s listing #%s returned to its garage"
                             % (listing.get("seller_name"), listing.get("model_name"), listing.get("id")))
            else:
                lines.append("usedcar expired: %s's %s listing #%s ended"
                             % (listing.get("seller_name"), listing.get("model_name"), listing.get("id")))
        if closed_ids:
            self._close_pending_trades_locked(closed_ids, now)
        return lines

    @staticmethod
    def _int_or_zero(value: Any) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _racer_is_member(racer: dict[str, Any] | None) -> bool:
        """Simulated players are members by default (Milestone 53); an explicit flag wins."""
        if not isinstance(racer, dict):
            return False
        value = racer.get("member")
        return DEFAULT_RACER_MEMBER if value is None else bool(value)

    def _bot_active_listing_locked(self, rid: int) -> dict[str, Any] | None:
        for listing in self.usedcar_listings.values():
            if listing.get("status") == "listed" and listing.get("seller_kind") == "bot" \
                    and self._int_or_zero(listing.get("seller_id")) == int(rid):
                return listing
        return None

    def _car_model_et_locked(self, racer: dict[str, Any], model_id: int, parts: Any = None) -> float:
        """Mock ET a bot would run in a stock model carrying the given installed parts."""
        stock_rt = float(racer.get("stock_rt", racer.get("rt", 0.6)) or 0.6)
        stock_off = float(racer.get("stock_et_offset", racer.get("et_offset", 0.2)) or 0.2)
        return usedcars_mod.model_et(self.dealer_models, model_id, parts or [], self.parts_catalog,
                                     stock_rt=stock_rt, stock_et_offset=stock_off)

    def _bot_listable_spare_locked(self, racer: dict[str, Any]) -> dict[str, Any] | None:
        """Pick a spare to list: never the bot's quickest car (or a tie for it) and never its main car.

        Bots only ever list garage spares, so the current race car always stays.
        The quickest car in the whole garage (main with its fitted build, plus
        every spare with the parts installed on it) is excluded, so a bot cannot
        sell its best car even if a spare with upgrades outclasses the main.
        """
        spares = [g for g in (racer.get("garage") or [])
                  if isinstance(g, dict) and self._int_or_zero(g.get("model")) > 0]
        if not spares:
            return None
        main_model = self._int_or_zero(racer.get("model"))
        main_et = self._car_model_et_locked(racer, main_model, racer.get("parts_fitted")) if main_model > 0 else 0.0
        if main_et <= 0.0:
            main_et = float(racer.get("et", 0.0) or 0.0)
        ets: list[float] = []
        for spare in spares:
            parts = usedcars_mod.normalize_listing_parts(spare.get("parts"), self.parts_catalog)
            ets.append(self._car_model_et_locked(racer, self._int_or_zero(spare.get("model")), parts))
        best_et = min([main_et] + ets) if main_et > 0.0 else min(ets)
        eligible = [g for g, et in zip(spares, ets) if et > best_et + 1e-9]
        if not eligible:
            return None
        key = "%s:%s:%s" % (int(racer.get("id", 0) or 0), int(self.economy_cycle), len(spares))
        rng = random.Random("usedcar-pick:" + key)
        return rng.choice(eligible)

    def _create_bot_listing_locked(self, racer: dict[str, Any], spare: dict[str, Any], now: float) -> dict[str, Any]:
        """List one bot spare: charge the listing fee, remove it from the garage, save the record."""
        rid = int(racer["id"])
        lid = int(self.usedcar_next_id)
        self.usedcar_next_id = lid + 1
        mid = self._int_or_zero(spare.get("model"))
        model_name = str(spare.get("model_name") or usedcars_mod.model_name(self.dealer_models, mid))
        color = str(spare.get("color") or "E0E0E0").upper()
        parts = usedcars_mod.normalize_listing_parts(spare.get("parts"), self.parts_catalog)
        parts_value = usedcars_mod.parts_trade_value(parts, self.parts_catalog)
        price = usedcars_mod.bot_listing_price(racer, mid, self.dealer_models, lid, parts_value)
        hp, tq = usedcars_mod.model_power(self.dealer_models, mid)
        et = usedcars_mod.engine_type_for_parts(self.dealer_models, mid, parts, self.parts_catalog)
        car = dict(spare)
        car["car_id"] = int(spare.get("car_id", 0) or 0)
        car["model"] = mid
        car["model_name"] = model_name
        car["color"] = color
        fee = usedcars_mod.listing_fee(self.usedcar_cfg, self._racer_is_member(racer))
        wallet = max(0, int(racer.get("wallet", 0) or 0))
        slot = self._int_or_zero(spare.get("slot"))
        listing = {
            "id": lid, "seller_kind": "bot", "seller_id": str(rid),
            "seller_name": str(racer.get("name") or rid), "model": mid, "model_name": model_name,
            "color": color, "price": price, "private": False, "pw_hash": "", "trades": True,
            "status": "listed", "created_at": float(now),
            "expires_at": float(now) + usedcars_mod.listing_duration(self.usedcar_cfg),
            "closed_at": None, "source_car_id": int(spare.get("car_id", 0) or 0),
            "source_slot": slot, "source": {"kind": "bot_spare", "slot": slot, "model": mid,
                                              "model_name": model_name, "color": color,
                                              "parts": copy.deepcopy(parts)},
            "engine_type": et, "hp": hp, "tq": tq,
            "car_xml": usedcars_mod.bot_car_xml(racer, car, self.dealer_models, self.plate_styles,
                                                parts=parts, catalog=self.parts_catalog),
            "parts": parts,
            "aci": usedcars_mod.aci_for_listing(lid), "buyer_kind": None, "buyer_id": None,
            "buyer_name": None, "fee_paid": fee, "sale_fee": 0, "proceeds": 0,
            "payout_due": False, "payout_settled": False,
        }
        racer["garage"] = [g for g in (racer.get("garage") or [])
                           if self._int_or_zero(g.get("slot")) != slot or not isinstance(g, dict)]
        racer["cars_owned"] = 1 + len(racer.get("garage") or [])
        racer["wallet"] = wallet - fee
        self.usedcar_listings[lid] = listing
        self.usedcar_next_list_at[rid] = float(now) + usedcars_mod.BOT_RELIST_COOLDOWN_SECONDS
        ledger.record(self.ledger, rid, "usedcar_fee", -fee, now, cycle=int(self.economy_cycle) + 1,
                      note="Listed a %s on Used Cars (#%d) for $%s (listing fee $%d)"
                           % (model_name, lid, format(price, ","), fee))
        return listing

    def _maybe_create_bot_listings_locked(self, now: float, lines: list[str]) -> bool:
        changed = False
        for racer in sorted(self.racers, key=lambda r: int(r["id"])):
            rid = int(racer["id"])
            fee = usedcars_mod.listing_fee(self.usedcar_cfg, self._racer_is_member(racer))
            if self._bot_active_listing_locked(rid) is not None:
                continue
            due = self.usedcar_next_list_at.get(rid)
            if due is not None and now < due:
                continue
            if int(racer.get("wallet", 0) or 0) < fee:
                continue
            spare = self._bot_listable_spare_locked(racer)
            if spare is None:
                continue
            listing = self._create_bot_listing_locked(racer, spare, now)
            lines.append("usedcar list: %s listed a %s (#%d) for $%s (fee $%d)"
                         % (listing["seller_name"], listing["model_name"], listing["id"],
                            format(int(listing["price"]), ","), fee))
            changed = True
        return changed

    def _estimate_usedcar_et_locked(self, racer: dict[str, Any], mid: int, incoming_parts: Any = None) -> float | None:
        """Mock ET a bot would run in a used model: its fitted parts plus any parts on the car."""
        raw = self.dealer_models.get(int(mid)) or {}
        if not isinstance(raw, dict) or not raw:
            return None
        weight = float(raw.get("weight", 3000) or 3000)
        zero60 = float(raw.get("zero60", raw.get("st", 8.0)) or 8.0)
        hp = float(raw.get("hp", 0) or 0) or carshop.estimate_stock_hp(weight, zero60)
        stock_rt = float(racer.get("stock_rt", racer.get("rt", 0.6)) or 0.6)
        stock_off = float(racer.get("stock_et_offset", racer.get("et_offset", 0.2)) or 0.2)
        fitted = carparts.normalize_fitted(racer.get("parts_fitted"), self.parts_catalog)
        try:
            if incoming_parts:
                fitted, _kept, _removed = carparts.merge_fitted_parts(fitted, incoming_parts, self.parts_catalog)
            stats = carparts.compute_car_stats(weight, hp, stock_rt, stock_off, fitted, self.parts_catalog)
            return float(stats["et"])
        except Exception:
            return None

    def _complete_usedcar_sale_to_bot_locked(self, listing: dict[str, Any], buyer: dict[str, Any],
                                             now: float, lines: list[str]) -> bool:
        """One bot buys an active listing: pays the price, upgrades its main car, seller is paid."""
        if listing.get("status") != "listed":
            return False
        buyer_id = int(buyer["id"])
        price = int(listing.get("price", 0) or 0)
        wallet = max(0, int(buyer.get("wallet", 0) or 0))
        reserve = carshop.reserve_for(buyer)
        if price <= 0 or wallet < price + reserve:
            return False
        mid = int(listing["model"])
        raw = self.dealer_models.get(mid) or self.dealer_models.get(str(mid)) or {}
        name = str(listing.get("model_name") or raw.get("name") or usedcars_mod.model_name(self.dealer_models, mid))
        color = str(listing.get("color") or "E0E0E0").upper()
        # Bot sellers are members by default and pay the member commission; human
        # account sellers keep the non-member rate here (the mock settles their fees).
        seller = (self.by_id.get(self._int_or_zero(listing.get("seller_id")))
                  if listing.get("seller_kind") == "bot" else None)
        fee = usedcars_mod.sale_fee(self.usedcar_cfg, price, self._racer_is_member(seller))
        proceeds = max(0, price - fee)
        buyer["wallet"] = wallet - price
        cycle_now = int(self.economy_cycle) + 1
        ledger.record(self.ledger, buyer_id, "usedcar_purchase", -price, now, cycle=cycle_now,
                      note="Bought a used %s from %s for $%s" % (name, listing.get("seller_name"), format(price, ",")))
        # The old main car becomes a garage spare; the used car is the new race car.
        garage.archive_current(buyer, self.dealer_models)
        weight = float(raw.get("weight", 3000) or 3000)
        zero60 = float(raw.get("zero60", raw.get("st", 8.0)) or 8.0)
        hp = float(raw.get("hp", 0) or 0) or carshop.estimate_stock_hp(weight, zero60)
        buyer["model"] = mid
        buyer["model_name"] = name
        buyer["color"] = color
        buyer["stock_weight"] = weight
        buyer["stock_hp"] = hp
        # Installed parts on the bought car transfer to the buyer's build; the buyer's
        # replaced/conflicting parts move to its spare parts.
        car_parts = usedcars_mod.normalize_listing_parts(
            listing.get("parts"), self.parts_catalog, car_xml=str(listing.get("car_xml") or ""))
        if car_parts:
            carparts.merge_parts_into_racer(buyer, car_parts, self.parts_catalog, now=now, cycle=cycle_now)
        carparts.apply_stats_to_racer(buyer, self.parts_catalog)
        buyer["cars_owned"] = 1 + len(buyer.get("garage") or [])
        listing["status"] = "sold"
        listing["closed_at"] = float(now)
        listing["buyer_kind"] = "bot"
        listing["buyer_id"] = str(buyer_id)
        listing["buyer_name"] = str(buyer.get("name") or buyer_id)
        listing["sale_fee"] = fee
        listing["proceeds"] = proceeds
        self._close_pending_trades_locked([listing.get("id")], now)
        if listing.get("seller_kind") == "bot":
            if seller is not None:
                seller["wallet"] = int(seller.get("wallet", 0) or 0) + proceeds
                ledger.record(self.ledger, int(seller["id"]), "usedcar_sale", proceeds, now, cycle=cycle_now,
                              note="Sold a %s to %s for $%s (after $%d fee)"
                                   % (name, buyer.get("name"), format(price, ","), fee))
            listing["payout_due"] = False
            listing["payout_settled"] = False
        else:
            # Human sellers are credited by the mock server when it syncs account sales.
            listing["payout_due"] = True
            listing["payout_settled"] = False
        self.usedcar_next_buy_at[buyer_id] = float(now) + usedcars_mod.BOT_BUY_CHECK_MIN + 60.0
        lines.append("usedcar sold: %s bought %s's %s (#%s) for $%s; seller net $%s"
                     % (buyer.get("name"), listing.get("seller_name"), name, listing.get("id"),
                        format(price, ","), format(proceeds, ",")))
        return True

    def _maybe_bot_buy_usedcars_locked(self, now: float, lines: list[str]) -> bool:
        changed = False
        for racer in self.racers:
            rid = int(racer["id"])
            if rid not in self.usedcar_next_buy_at:
                # Stagger first checks over the next ~15-90 s so the lot has buyers during a cycle.
                delay = usedcars_mod.BOT_FIRST_BUY_DELAY_MIN + \
                    ((rid * 37 + int(self.economy_cycle) * 11) % int(usedcars_mod.BOT_FIRST_BUY_DELAY_SPAN))
                self.usedcar_next_buy_at[rid] = float(now) + delay
        for racer in sorted(self.racers, key=lambda r: int(r["id"])):
            rid = int(racer["id"])
            due = self.usedcar_next_buy_at.get(rid, float(now) + 999.0)
            if now < due:
                continue
            self.usedcar_next_buy_at[rid] = float(now) + usedcars_mod.BOT_BUY_CHECK_MIN + \
                ((rid * 53 + int(now // 7)) % int(usedcars_mod.BOT_BUY_CHECK_SPAN))
            wallet = max(0, int(racer.get("wallet", 0) or 0))
            budget = wallet - carshop.reserve_for(racer)
            if budget <= 0:
                continue
            current_et = float(racer.get("et", 0.0) or 0.0)
            if current_et <= 0:
                continue
            owned_models = {self._int_or_zero(racer.get("model"))}
            owned_models.update(self._int_or_zero(g.get("model")) for g in (racer.get("garage") or [])
                                if isinstance(g, dict))
            best: dict[str, Any] | None = None
            best_key: tuple[float, int, int] | None = None
            for lid, listing in sorted(self.usedcar_listings.items()):
                if listing.get("status") != "listed" or listing.get("private"):
                    continue
                if listing.get("seller_kind") == "bot" and self._int_or_zero(listing.get("seller_id")) == rid:
                    continue
                price = int(listing.get("price", 0) or 0)
                if price <= 0 or price > budget:
                    continue
                mid = int(listing.get("model", 0) or 0)
                if mid <= 0 or mid in owned_models:
                    continue
                car_parts = usedcars_mod.normalize_listing_parts(listing.get("parts"), self.parts_catalog)
                parts_value = usedcars_mod.parts_trade_value(car_parts, self.parts_catalog)
                if price > usedcars_mod.bot_max_used_price(self.dealer_models, mid, parts_value):
                    continue
                est_et = self._estimate_usedcar_et_locked(racer, mid, car_parts)
                if est_et is None:
                    continue
                gain = current_et - est_et
                if gain < carshop.MIN_ET_GAIN:
                    continue
                key = (round(gain, 6), -price, int(lid))
                if best_key is None or key > best_key:
                    best_key = key
                    best = listing
            if best is not None and self._complete_usedcar_sale_to_bot_locked(best, racer, now, lines):
                changed = True
        return changed

    def _advance_usedcars_locked(self, now: float) -> tuple[bool, list[str]]:
        """Per-tick Used Cars work: expire old listings, create bot listings, let bots buy (lock held)."""
        if not self.usedcars_enabled:
            return False, []
        lines = self._expire_usedcars_locked(now)
        changed = bool(lines)
        if self._maybe_create_bot_listings_locked(now, lines):
            changed = True
        if self._maybe_bot_buy_usedcars_locked(now, lines):
            changed = True
        if self._maybe_bots_respond_to_trades_locked(now, lines):
            changed = True
        return changed, lines

    # --- Used Cars trade offers (barter between two active listings) ----------

    def _trade_snapshot_locked(self, listing: dict[str, Any]) -> dict[str, Any]:
        snap = {k: copy.deepcopy(listing.get(k)) for k in (
            "id", "aci", "model", "model_name", "color", "price", "engine_type", "hp", "tq",
            "seller_kind", "seller_id", "seller_name", "trades", "private")}
        snap["parts"] = copy.deepcopy(listing.get("parts") or [])
        return snap

    def _maybe_bots_respond_to_trades_locked(self, now: float, lines: list[str]) -> bool:
        """Bot listing owners answer pending trade offers: accept a quicker car (fee covered) else decline."""
        changed = False
        for trade in list(self.usedcar_trades.values()):
            if trade.get("status") != "pending":
                continue
            offer = self.usedcar_listings.get(self._int_or_zero(trade.get("offer_listing_id")))
            target = self.usedcar_listings.get(self._int_or_zero(trade.get("target_listing_id")))
            if offer is None or target is None or offer.get("status") != "listed" \
                    or target.get("status") != "listed":
                trade["status"] = "expired"
                trade["closed_at"] = float(now)
                lines.append("usedcar trade #%s expired: a listed car is no longer available" % trade.get("id"))
                changed = True
                continue
            if not offer.get("trades") or not target.get("trades"):
                trade["status"] = "declined"
                trade["closed_at"] = float(now)
                changed = True
                continue
            if trade.get("target_kind") != "bot":
                continue          # another human account answers its own incoming offers
            bot = self.by_id.get(self._int_or_zero(trade.get("target_id")))
            if bot is None:
                trade["status"] = "declined"
                trade["closed_at"] = float(now)
                changed = True
                continue
            # Compare what each listed car runs with its own installed parts, not the
            # bare model: a slower model with upgrades can be the quicker trade.
            offer_parts = usedcars_mod.normalize_listing_parts(offer.get("parts"), self.parts_catalog)
            target_parts = usedcars_mod.normalize_listing_parts(target.get("parts"), self.parts_catalog)
            offered_et = self._car_model_et_locked(bot, self._int_or_zero(offer.get("model")), offer_parts)
            target_et = self._car_model_et_locked(bot, self._int_or_zero(target.get("model")), target_parts)
            wallet = max(0, int(bot.get("wallet", 0) or 0))
            fee = usedcars_mod.trade_fee(self.usedcar_cfg, self._racer_is_member(bot))
            accept = (offered_et < target_et - 1e-9) and wallet >= fee
            if accept:
                bot["wallet"] = wallet - fee
                ledger.record(self.ledger, int(bot["id"]), "usedcar_fee", -fee, now,
                              cycle=int(self.economy_cycle) + 1,
                              note="Secure trade fee: traded %s for %s"
                                   % (target.get("model_name"), offer.get("model_name")))
                # The traded-in car keeps the parts installed on it; if the bot lists that
                # spare later, the parts are sold with it and priced into the asking price.
                garage.add_spare(bot, offer.get("model"), offer.get("color"), self.dealer_models,
                                 name=offer.get("model_name"), parts=offer_parts)
                bot["cars_owned"] = 1 + len(bot.get("garage") or [])
                for lst, other in ((target, offer), (offer, target)):
                    lst["status"] = "traded"
                    lst["closed_at"] = float(now)
                    lst["buyer_kind"] = "bot"
                    lst["buyer_id"] = str(bot["id"])
                    lst["buyer_name"] = str(bot.get("name") or bot["id"])
                    lst["sale_fee"] = 0
                    lst["proceeds"] = 0
                    lst["payout_due"] = False
                trade["status"] = "traded"
                trade["closed_at"] = float(now)
                trade["fee"] = fee
                trade["fee_paid"] = True
                trade["fee_payer"] = "bot"
                trade["delivered_target"] = True     # the bot already has the offered car as a spare
                trade["delivered_offerer"] = False   # the server sync hands the listed bot car to the human
                self._close_pending_trades_locked([offer.get("id"), target.get("id")], now,
                                                  keep_trade_id=int(trade["id"]))
                lines.append("usedcar trade: %s accepted %s's offer: %s traded for %s (fee $%d)"
                             % (bot.get("name"), trade.get("offerer_name"), target.get("model_name"),
                                offer.get("model_name"), fee))
            else:
                trade["status"] = "declined"
                trade["closed_at"] = float(now)
                lines.append("usedcar trade declined: %s declined %s's offer of %s for %s"
                             % (bot.get("name"), trade.get("offerer_name"), offer.get("model_name"),
                                target.get("model_name")))
            changed = True
        return changed

    def usedcar_trade_request(self, offer_listing_id: Any, target_listing_id: Any, offerer_id: Any,
                              offerer_name: Any, password: Any = "") -> dict[str, Any]:
        """Make a trade offer: my active listing (cid1) for another active listing (cid2)."""
        now = float(self._now())
        offer_id = self._int_or_zero(offer_listing_id)
        target_id = self._int_or_zero(target_listing_id)
        oid = str(offerer_id if offerer_id is not None else "").strip()
        lines: list[str] = []
        with self.lock:
            exp = self._expire_usedcars_locked(now)
            lines.extend(exp)
            offer = self.usedcar_listings.get(offer_id)
            target = self.usedcar_listings.get(target_id)
            if offer_id <= 0 or target_id <= 0 or offer is None or target is None:
                result = {"ok": False, "error": "Trade offer cannot be found."}
            elif offer_id == target_id or (str(offer.get("seller_kind")) == "account" and str(offer.get("seller_id")) == oid
                                          and str(target.get("seller_kind")) == "account" and str(target.get("seller_id")) == oid):
                result = {"ok": False, "error": "You cannot trade a car for another of your own listings."}
            elif offer.get("seller_kind") != "account" or str(offer.get("seller_id")) != oid:
                result = {"ok": False, "error": "You can only offer a car from your own listing."}
            elif offer.get("status") != "listed" or target.get("status") != "listed":
                result = {"ok": False, "error": "One of these listings is no longer active."}
            elif not offer.get("trades") or not target.get("trades"):
                result = {"ok": False, "error": "One of these sellers is not accepting trade offers."}
            elif not usedcars_mod.password_matches(target, password):
                result = {"ok": False, "error": "Incorrect password for this private listing."}
            else:
                duplicate = any(
                    tr.get("status") == "pending" and int(tr.get("offer_listing_id", 0) or 0) == offer_id
                    and int(tr.get("target_listing_id", 0) or 0) == target_id
                    for tr in self.usedcar_trades.values())
                if duplicate:
                    result = {"ok": False, "error": "You already have a pending trade offer for this listing."}
                else:
                    tid = int(self.usedcar_next_trade_id)
                    self.usedcar_next_trade_id = tid + 1
                    trade = {
                        "id": tid, "status": "pending", "offer_listing_id": offer_id,
                        "target_listing_id": target_id,
                        "offerer_kind": "account", "offerer_id": oid,
                        "offerer_name": str(offerer_name or offer.get("seller_name") or "Racer"),
                        "target_kind": str(target.get("seller_kind") or "bot"),
                        "target_id": str(target.get("seller_id") or ""),
                        "target_name": str(target.get("seller_name") or "Racer"),
                        "created_at": now, "closed_at": None, "fee": 0, "fee_paid": False,
                        "fee_payer": "", "delivered_offerer": False, "delivered_target": False,
                        "offer_snapshot": self._trade_snapshot_locked(offer),
                        "target_snapshot": self._trade_snapshot_locked(target),
                    }
                    self.usedcar_trades[tid] = trade
                    result = {"ok": True, "trade": copy.deepcopy(trade)}
                    lines.append("usedcar trade offer #%d: %s offers %s (#%d) for %s's %s (#%d)"
                                 % (tid, trade["offerer_name"], offer.get("model_name"), offer_id,
                                    trade["target_name"], target.get("model_name"), target_id))
            if exp:
                self._save("used cars expired on trade request")
        for line in lines:
            log(line)
        if result.get("ok"):
            self._save("used car trade offer created")
        return result

    def usedcar_trade_find(self, offer_listing_id: Any, target_listing_id: Any,
                           pending_only: bool = True) -> dict[str, Any] | None:
        oid = self._int_or_zero(offer_listing_id)
        tid = self._int_or_zero(target_listing_id)
        with self.lock:
            for trade in sorted(self.usedcar_trades.values(),
                                key=lambda tr: -int(tr.get("id", 0) or 0)):
                if int(trade.get("offer_listing_id", 0) or 0) != oid \
                        or int(trade.get("target_listing_id", 0) or 0) != tid:
                    continue
                if pending_only and trade.get("status") != "pending":
                    continue
                return copy.deepcopy(trade)
        return None

    def usedcar_trade_pending(self, target_listing_id: Any, account_id: Any) -> list[dict[str, Any]]:
        """Pending offers other racers made on one of this account's listings (newest first)."""
        tid = self._int_or_zero(target_listing_id)
        aid = str(account_id if account_id is not None else "").strip()
        now = float(self._now())
        with self.lock:
            exp = self._expire_usedcars_locked(now)
            out = [copy.deepcopy(tr) for tr in sorted(self.usedcar_trades.values(),
                                                      key=lambda tr: -int(tr.get("id", 0) or 0))
                   if tr.get("status") == "pending" and tr.get("target_kind") == "account"
                   and str(tr.get("target_id")) == aid
                   and int(tr.get("target_listing_id", 0) or 0) == tid]
            if exp:
                self._save("used cars expired on pending trades")
            return out

    def usedcar_trade_outgoing(self, offerer_id: Any) -> list[dict[str, Any]]:
        """Every trade offer this account sent (pending and closed), newest first."""
        oid = str(offerer_id if offerer_id is not None else "").strip()
        now = float(self._now())
        with self.lock:
            exp = self._expire_usedcars_locked(now)
            out = [copy.deepcopy(tr) for tr in sorted(self.usedcar_trades.values(),
                                                      key=lambda tr: -int(tr.get("id", 0) or 0))
                   if tr.get("offerer_kind") == "account" and str(tr.get("offerer_id")) == oid]
            if exp:
                self._save("used cars expired on outgoing trades")
            return out

    def usedcar_trades_for_account(self, account_id: Any) -> list[dict[str, Any]]:
        """Trades where this account is the offerer or the target (used by the server sync)."""
        aid = str(account_id if account_id is not None else "").strip()
        now = float(self._now())
        with self.lock:
            exp = self._expire_usedcars_locked(now)
            out = [copy.deepcopy(tr) for tr in sorted(self.usedcar_trades.values(),
                                                      key=lambda tr: -int(tr.get("id", 0) or 0))
                   if (tr.get("offerer_kind") == "account" and str(tr.get("offerer_id")) == aid)
                   or (tr.get("target_kind") == "account" and str(tr.get("target_id")) == aid)]
            for tr in out:
                # Trades saved before parts were recorded in snapshots: fall back to the
                # listing's own parts so the receiving garage still gets them.
                for snap_key, list_key in (("offer_snapshot", "offer_listing_id"),
                                           ("target_snapshot", "target_listing_id")):
                    snap = tr.get(snap_key)
                    lst = self.usedcar_listings.get(self._int_or_zero(tr.get(list_key)))
                    if isinstance(snap, dict) and isinstance(lst, dict) and not snap.get("parts") and lst.get("parts"):
                        snap["parts"] = copy.deepcopy(lst.get("parts"))
            if exp:
                self._save("used cars expired on account trades")
            return out

    def usedcar_trade_cancel(self, offer_listing_id: Any, target_listing_id: Any,
                             offerer_id: Any) -> dict[str, Any]:
        """Withdraw my pending outgoing trade offer."""
        now = float(self._now())
        oid = self._int_or_zero(offer_listing_id)
        tid = self._int_or_zero(target_listing_id)
        aid = str(offerer_id if offerer_id is not None else "").strip()
        changed = False
        with self.lock:
            exp = self._expire_usedcars_locked(now)
            trade = None
            for tr in self.usedcar_trades.values():
                if tr.get("status") == "pending" and int(tr.get("offer_listing_id", 0) or 0) == oid \
                        and int(tr.get("target_listing_id", 0) or 0) == tid \
                        and tr.get("offerer_kind") == "account" and str(tr.get("offerer_id")) == aid:
                    trade = tr
                    break
            if trade is None:
                result = {"ok": False, "error": "Trade offer cannot be found."}
            else:
                trade["status"] = "retracted"
                trade["closed_at"] = now
                result = {"ok": True, "trade": copy.deepcopy(trade)}
                changed = True
        if changed:
            self._save("used car trade offer cancelled")
        for line in exp:
            log(line)
        return result

    def usedcar_trade_respond(self, offer_listing_id: Any, target_listing_id: Any, accept: Any,
                              actor_id: Any, actor_name: Any = "") -> dict[str, Any]:
        """Accept or decline an incoming offer on one of this account's listings."""
        now = float(self._now())
        oid = self._int_or_zero(offer_listing_id)
        tid = self._int_or_zero(target_listing_id)
        aid = str(actor_id if actor_id is not None else "").strip()
        want_accept = bool(accept)
        changed = False
        with self.lock:
            exp = self._expire_usedcars_locked(now)
            trade = None
            for tr in self.usedcar_trades.values():
                if tr.get("status") == "pending" and int(tr.get("offer_listing_id", 0) or 0) == oid \
                        and int(tr.get("target_listing_id", 0) or 0) == tid \
                        and tr.get("target_kind") == "account" and str(tr.get("target_id")) == aid:
                    trade = tr
                    break
            if trade is None:
                result = {"ok": False, "error": "Trade offer cannot be found."}
            elif not want_accept:
                trade["status"] = "declined"
                trade["closed_at"] = now
                result = {"ok": True, "accepted": False, "trade": copy.deepcopy(trade)}
                changed = True
            else:
                offer = self.usedcar_listings.get(oid)
                target = self.usedcar_listings.get(tid)
                if offer is None or target is None or offer.get("status") != "listed" \
                        or target.get("status") != "listed":
                    trade["status"] = "expired"
                    trade["closed_at"] = now
                    result = {"ok": False, "error": "This trade offer is no longer active."}
                    changed = True
                elif not offer.get("trades") or not target.get("trades"):
                    trade["status"] = "declined"
                    trade["closed_at"] = now
                    result = {"ok": False, "error": "One of these sellers is not accepting trade offers."}
                    changed = True
                else:
                    fee = usedcars_mod.trade_fee(self.usedcar_cfg, False)
                    offer["status"] = "traded"
                    offer["closed_at"] = now
                    offer["buyer_kind"] = "account"
                    offer["buyer_id"] = str(trade.get("target_id"))
                    offer["buyer_name"] = str(trade.get("target_name") or actor_name or "Racer")
                    offer["sale_fee"] = 0
                    offer["proceeds"] = 0
                    offer["payout_due"] = False
                    target["status"] = "traded"
                    target["closed_at"] = now
                    target["buyer_kind"] = "account"
                    target["buyer_id"] = str(trade.get("offerer_id"))
                    target["buyer_name"] = str(trade.get("offerer_name") or "Racer")
                    target["sale_fee"] = 0
                    target["proceeds"] = 0
                    target["payout_due"] = False
                    trade["status"] = "traded"
                    trade["closed_at"] = now
                    trade["fee"] = fee
                    trade["fee_paid"] = False
                    trade["fee_payer"] = "target_account"
                    trade["delivered_offerer"] = False
                    trade["delivered_target"] = False
                    self._close_pending_trades_locked([oid, tid], now, keep_trade_id=int(trade["id"]))
                    result = {"ok": True, "accepted": True, "fee": fee, "trade": copy.deepcopy(trade)}
                    changed = True
        if changed:
            self._save("used car trade offer answered")
        for line in exp:
            log(line)
        if result.get("ok") and result.get("accepted"):
            log("usedcar trade: %s accepted %s's offer: %s (#%d) traded for %s (#%d)"
                % (actor_name or aid, result["trade"].get("offerer_name"),
                   result["trade"].get("target_snapshot", {}).get("model_name"), tid,
                   result["trade"].get("offer_snapshot", {}).get("model_name"), oid))
        return result

    def usedcar_trade_ack(self, trade_id: Any, side: Any = "both") -> dict[str, Any]:
        """Mark that the server has handed the swapped cars to the right garages."""
        tid = self._int_or_zero(trade_id)
        which = str(side or "both").lower()
        changed = False
        with self.lock:
            trade = self.usedcar_trades.get(tid)
            if trade is None:
                return {"ok": False, "error": "Trade offer cannot be found."}
            if which in ("offerer", "both") and not trade.get("delivered_offerer"):
                trade["delivered_offerer"] = True
                changed = True
            if which in ("target", "both") and not trade.get("delivered_target"):
                trade["delivered_target"] = True
                changed = True
            out = copy.deepcopy(trade)
        if changed:
            self._save("used car trade delivery acknowledged")
        return {"ok": True, "trade": out}

    # --- Used Cars public operations (HTTP relay / server account actions) -----

    def _finish_usedcar_read_locked(self, expired_lines: list[str], reason: str) -> None:
        if expired_lines:
            self._save(reason)
            for line in expired_lines:
                log(line)

    def usedcar_browse(self, model: Any = 0, engine: Any = 0, page: Any = 1) -> dict[str, Any]:
        """Active public listings, filtered by model id and engine type (1/2/3), 15 per page."""
        try:
            model_i = int(model or 0)
            engine_i = int(engine or 0)
            page_i = max(1, int(page or 1))
        except (TypeError, ValueError):
            raise ValueError("bad used-car filter") from None
        now = float(self._now())
        with self.lock:
            exp = self._expire_usedcars_locked(now)
            items = [lst for lst in self.usedcar_listings.values() if lst.get("status") == "listed"]
            if model_i > 0:
                items = [lst for lst in items if int(lst.get("model", 0) or 0) == model_i]
            if engine_i > 0:
                items = [lst for lst in items if int(lst.get("engine_type", 0) or 0) == engine_i]
            items.sort(key=lambda lst: (-float(lst.get("created_at", 0.0) or 0.0), -int(lst.get("id", 0) or 0)))
            total = len(items)
            page_size = 15
            pages = max(1, (total + page_size - 1) // page_size)
            page_i = min(page_i, pages)
            start = (page_i - 1) * page_size
            page_items = [usedcars_mod.public_view(lst) for lst in items[start:start + page_size]]
            self._finish_usedcar_read_locked(exp, "used cars expired on browse")
        return {"ok": True, "page": page_i, "pages": pages, "total": total, "listings": page_items}

    def usedcar_get(self, listing_id: Any) -> dict[str, Any] | None:
        now = float(self._now())
        with self.lock:
            exp = self._expire_usedcars_locked(now)
            rec = self.usedcar_listings.get(self._int_or_zero(listing_id))
            out = usedcars_mod.public_view(rec) if rec is not None else None
            self._finish_usedcar_read_locked(exp, "used cars expired on detail")
            return out

    def usedcar_history(self, seller_kind: Any, seller_id: Any) -> list[dict[str, Any]]:
        """All of one seller's listings, newest first (bot garage or a human account)."""
        kind = str(seller_kind or "").strip().lower()
        ident = str(seller_id if seller_id is not None else "").strip()
        now = float(self._now())
        with self.lock:
            exp = self._expire_usedcars_locked(now)
            items = [lst for lst in self.usedcar_listings.values()
                     if str(lst.get("seller_kind")) == kind and str(lst.get("seller_id")) == ident]
            items.sort(key=lambda lst: (-float(lst.get("created_at", 0.0) or 0.0), -int(lst.get("id", 0) or 0)))
            out = [usedcars_mod.public_view(lst) for lst in items]
            self._finish_usedcar_read_locked(exp, "used cars expired on history")
            return out

    def usedcar_car_xml(self, aci: Any) -> str | None:
        """Saved <car> snapshot for a listing's synthetic account-car id (trade views)."""
        lid = usedcars_mod.listing_id_from_aci(aci)
        if lid is None:
            return None
        with self.lock:
            rec = self.usedcar_listings.get(lid)
            if rec is None:
                return None
            return str(rec.get("car_xml") or "") or None

    def usedcar_create_account(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Record a human account's listing (the mock server already validated and charged the fee)."""
        now = float(self._now())
        try:
            price = int(payload.get("price", 0) or 0)
            model = int(payload.get("model", 0) or 0)
        except (TypeError, ValueError):
            return {"ok": False, "error": "Invalid listing details."}
        if price < 1 or price > 99_999_999:
            return {"ok": False, "error": "Enter a valid price between $1 and $99,999,999."}
        if model <= 0:
            return {"ok": False, "error": "This car is invalid."}
        private = bool(payload.get("private", False))
        password = str(payload.get("password") or "")
        if private and len(password) < 5:
            return {"ok": False, "error": "Private listing passwords must be at least 5 characters long."}
        color = str(payload.get("color") or "E0E0E0").strip().upper()
        if len(color) != 6 or any(ch not in "0123456789ABCDEF" for ch in color):
            color = "E0E0E0"
        car_xml = str(payload.get("car_xml") or "")
        if not car_xml.strip():
            return {"ok": False, "error": "This car is invalid."}
        car_xml = usedcars_mod.clean_listing_car_xml(car_xml)
        # Installed parts travel with the car: store them explicitly (and recover them
        # from the <car> snapshot for callers that only send car_xml).
        parts = usedcars_mod.normalize_listing_parts(payload.get("parts"), self.parts_catalog, car_xml=car_xml)
        try:
            engine_type = int(payload.get("engine_type", 0) or 0)
        except (TypeError, ValueError):
            engine_type = 0
        if engine_type not in (1, 2, 3):
            engine_type = usedcars_mod.engine_type_for_parts(self.dealer_models, model, parts, self.parts_catalog)
        hp, tq = usedcars_mod.model_power(self.dealer_models, model)
        try:
            hp = int(payload.get("hp") or hp)
            tq = int(payload.get("tq") or tq)
        except (TypeError, ValueError):
            pass
        exp: list[str] = []
        with self.lock:
            exp = self._expire_usedcars_locked(now)
            lid = int(self.usedcar_next_id)
            self.usedcar_next_id = lid + 1
            listing = {
                "id": lid, "seller_kind": "account", "seller_id": str(payload.get("seller_id") or ""),
                "seller_name": str(payload.get("seller_name") or "Racer"), "model": model,
                "model_name": str(payload.get("model_name") or usedcars_mod.model_name(self.dealer_models, model)),
                "color": color, "price": price, "private": private,
                "pw_hash": usedcars_mod.hash_password(password) if private else "",
                "trades": bool(payload.get("trades", True)), "status": "listed", "created_at": now,
                "expires_at": now + usedcars_mod.listing_duration(self.usedcar_cfg), "closed_at": None,
                "source_car_id": int(self._int_or_zero(payload.get("source_car_id"))),
                "source_slot": None, "source": {"kind": "account_car"},
                "engine_type": engine_type, "hp": max(1, hp), "tq": max(1, tq),
                "car_xml": car_xml, "parts": parts, "aci": usedcars_mod.aci_for_listing(lid),
                "buyer_kind": None, "buyer_id": None, "buyer_name": None,
                "fee_paid": int(self._int_or_zero(payload.get("fee_paid"))), "sale_fee": 0,
                "proceeds": 0, "payout_due": False, "payout_settled": False,
            }
            self.usedcar_listings[lid] = listing
            out = usedcars_mod.public_view(listing)
        if exp:
            log("\n".join(exp))
        self._save("used car listed by account %s" % listing["seller_id"])
        log("usedcar list: account %s listed a %s (#%d) for $%s"
            % (listing["seller_name"], listing["model_name"], lid, format(price, ",")))
        return {"ok": True, "listing": out}

    def usedcar_buy(self, listing_id: Any, buyer_kind: Any, buyer_id: Any, buyer_name: Any,
                    password: Any = "") -> dict[str, Any]:
        """Buy an active listing. Bot buyers pay from their wallet; account buyers are settled by the server."""
        now = float(self._now())
        lid = self._int_or_zero(listing_id)
        kind = str(buyer_kind or "").strip().lower()
        bid = str(buyer_id if buyer_id is not None else "").strip()
        lines: list[str] = []
        with self.lock:
            exp = self._expire_usedcars_locked(now)
            lines.extend(exp)

            def _fail(message: str) -> dict[str, Any]:
                self._finish_usedcar_read_locked(exp, "used cars expired on buy")
                return {"ok": False, "error": message}

            listing = self.usedcar_listings.get(lid)
            if listing is None:
                return _fail("This listing is invalid.")
            if listing.get("status") == "expired":
                return _fail("This listing has expired.")
            if listing.get("status") != "listed":
                return _fail("This car is no longer available.")
            seller_matches = (str(listing.get("seller_id")) == bid)
            if kind == "bot":
                buyer = self.by_id.get(self._int_or_zero(bid))
                if buyer is None:
                    return _fail("That racer was not found.")
                if listing.get("seller_kind") == "bot" and seller_matches:
                    return _fail("You cannot buy your own listing.")
                if not usedcars_mod.password_matches(listing, password):
                    return _fail("Incorrect password for this private listing.")
                if not self._complete_usedcar_sale_to_bot_locked(listing, buyer, now, lines):
                    return _fail("That racer cannot afford this car right now.")
                changed = True
            elif kind == "account":
                if listing.get("seller_kind") == "account" and seller_matches:
                    return _fail("You cannot buy your own listing.")
                if not usedcars_mod.password_matches(listing, password):
                    return _fail("Incorrect password for this private listing.")
                price = int(listing.get("price", 0) or 0)
                seller = (self.by_id.get(self._int_or_zero(listing.get("seller_id")))
                          if listing.get("seller_kind") == "bot" else None)
                fee = usedcars_mod.sale_fee(self.usedcar_cfg, price, self._racer_is_member(seller))
                proceeds = max(0, price - fee)
                listing["status"] = "sold"
                listing["closed_at"] = now
                listing["buyer_kind"] = "account"
                listing["buyer_id"] = bid
                listing["buyer_name"] = str(buyer_name or "Racer")
                listing["sale_fee"] = fee
                listing["proceeds"] = proceeds
                self._close_pending_trades_locked([listing.get("id")], now)
                if listing.get("seller_kind") == "bot":
                    if seller is not None:
                        seller["wallet"] = int(seller.get("wallet", 0) or 0) + proceeds
                        ledger.record(self.ledger, int(seller["id"]), "usedcar_sale", proceeds, now,
                                      cycle=int(self.economy_cycle) + 1,
                                      note="Sold a %s to %s for $%s (after $%d fee)"
                                           % (listing.get("model_name"), listing.get("buyer_name"),
                                              format(price, ","), fee))
                    listing["payout_due"] = False
                else:
                    listing["payout_due"] = True
                listing["payout_settled"] = False
                lines.append("usedcar sold: account %s bought %s's %s (#%s) for $%s; seller net $%s"
                             % (listing.get("buyer_name"), listing.get("seller_name"), listing.get("model_name"),
                                listing.get("id"), format(price, ","), format(proceeds, ",")))
                changed = True
            else:
                return _fail("That buyer is not valid.")
            result = {"ok": True, "listing": usedcars_mod.public_view(listing)}
            if kind == "bot":
                result["wallet"] = int(self.by_id[self._int_or_zero(bid)].get("wallet", 0) or 0)
        if changed:
            self._save("used car bought by %s %s" % (kind, bid))
        for line in lines:
            log(line)
        return result

    def usedcar_cancel(self, listing_id: Any, seller_kind: Any, seller_id: Any) -> dict[str, Any]:
        """Retract a listing. A bot's un-sold spare goes back to its garage; the server unlocks an account car."""
        now = float(self._now())
        lid = self._int_or_zero(listing_id)
        kind = str(seller_kind or "").strip().lower()
        sid = str(seller_id if seller_id is not None else "").strip()
        lines: list[str] = []
        changed = False
        with self.lock:
            exp = self._expire_usedcars_locked(now)
            lines.extend(exp)
            listing = self.usedcar_listings.get(lid)
            if listing is None:
                self._finish_usedcar_read_locked(exp, "used cars expired on cancel")
                return {"ok": False, "error": "This listing is invalid."}
            if str(listing.get("seller_kind")) != kind or str(listing.get("seller_id")) != sid:
                self._finish_usedcar_read_locked(exp, "used cars expired on cancel")
                return {"ok": False, "error": "You can only cancel your own listing."}
            status = str(listing.get("status"))
            if status in ("listed", "expired", "retracted"):
                if status == "listed":
                    listing["status"] = "retracted"
                    listing["closed_at"] = now
                    self._close_pending_trades_locked([lid], now)
                    if kind == "bot":
                        seller = self.by_id.get(self._int_or_zero(sid))
                        if seller is not None:
                            garage.add_spare(seller, listing.get("model"), listing.get("color"), self.dealer_models,
                                             name=listing.get("model_name"), parts=listing.get("parts"))
                            seller["cars_owned"] = 1 + len(seller.get("garage") or [])
                    lines.append("usedcar retracted: %s took %s (#%s) off the lot"
                                 % (listing.get("seller_name"), listing.get("model_name"), lid))
                    changed = True
                result = {"ok": True, "listing": usedcars_mod.public_view(listing)}
            else:
                self._finish_usedcar_read_locked(exp, "used cars expired on cancel")
                return {"ok": False, "error": "This listing is no longer active."}
        if changed:
            self._save("used car listing cancelled")
        elif exp:
            self._finish_usedcar_read_locked(exp, "used cars expired on cancel")
        for line in lines:
            log(line)
        return result

    def usedcar_settle(self, listing_ids: Any) -> dict[str, Any]:
        """Mark human-account sale payouts as collected by the mock server."""
        if not isinstance(listing_ids, (list, tuple)):
            listing_ids = []
        settled: list[int] = []
        with self.lock:
            for raw in listing_ids:
                lid = self._int_or_zero(raw)
                rec = self.usedcar_listings.get(lid)
                if rec is None or rec.get("seller_kind") != "account":
                    continue
                if rec.get("payout_settled"):
                    continue
                rec["payout_settled"] = True
                rec["payout_due"] = False
                settled.append(lid)
        if settled:
            self._save("used car account payouts settled")
        return {"ok": True, "settled": settled}

    # --- economy and bot races ----------------------------------------------

    def _team_race_plan_locked(self, cycle: int) -> dict[str, Any] | None:
        """Pick the two whole bot teams for a cycle's automatic Team Rivals race."""
        block = self.ledger.get("teams") if isinstance(self.ledger, dict) else None
        try:
            return teams.auto_rivals_pair(block, self.racers, int(cycle))
        except Exception:
            return None

    def _savings_goal_locked(self, racer: dict[str, Any]) -> int:
        """Cash this bot is banking toward right now (0 when free to spend).

        Milestone 51: a home saver banks the next neighborhood's move-in fee, a
        kit saver the cheapest complete turbo/supercharger kit reachable from its
        town (or the next home fee where no kit is sold), and a kit saver that
        already has its turbo/supercharger fitted spends freely again. A bot that
        is short of its goal stays out of cash Rivals races for the cycle so the
        money it is saving cannot be lost at the Strip (sim/economy.py
        plan_activities / select_lobby_bots use this and the 20-bot lobby cap).
        """
        locs = self.locations or []
        if not locs:
            return 0
        try:
            town_id = int(racer.get("location_id", ledger.START_LOCATION_ID) or ledger.START_LOCATION_ID)
        except (TypeError, ValueError):
            town_id = int(ledger.START_LOCATION_ID)
        order = {int(loc.get("id", 0)): i for i, loc in enumerate(locs)}
        idx = order.get(town_id, 0)
        town = locs[idx] if 0 <= idx < len(locs) else {"name": "Toreno", "id": town_id}
        next_fee = int(locs[idx + 1].get("move_fee_cash", 0) or 0) if idx + 1 < len(locs) else 0
        try:
            return int(carparts.savings_goal_for(racer, self.parts_catalog, town_id, str(town.get("name", "")),
                                                 next_home_fee=next_fee, town_ladder=locs) or 0)
        except Exception:
            return 0

    def _plan_activity_locked(self, started_at: float | None = None) -> dict[int, str]:
        """Decide every bot's one activity for the next cycle.

        The cycle's automatic Team Rivals pairing is drawn first from the current
        team registry; every bot racer on those two whole teams gets ``team_race``
        for the cycle. Everyone else rolls the existing wallet-gated Rivals vs
        tournament activity, so no racer is in a tournament, the Rivals lobby and
        a team match at the same time. Milestone 51: bots short of their home or
        kit savings goal go to a tournament instead of a cash Rivals cycle, and at
        most 20 bots (round-robin across the four styles) get the Rivals lobby per
        cycle. With ``started_at`` (the cycle start time) every tournament-activity
        bot is immediately locked into a fresh live tournament run for that cycle.
        """
        cycle = int(self.economy_cycle) + 1
        team_plan = self._team_race_plan_locked(cycle)
        self.team_race = copy.deepcopy(team_plan) if isinstance(team_plan, dict) else None
        self.activity_cycle = cycle
        team_ids = (team_plan or {}).get("racer_ids") or []
        self.activities = economy.plan_activities(self.racers, cycle, team_racer_ids=team_ids,
                                                  savings_fn=self._savings_goal_locked)
        if started_at is not None:
            self._start_cycle_tournaments_locked(cycle, float(started_at))
        else:
            # Plan redrawn without a cycle clock (tests / migration): any old runs
            # are stale and will be started by _ensure_tournament_runs_locked.
            self.tournament_cycle = -1
            self.tournament_runs = {}
            self.extra_lobby = {}
        return dict(self.activities)

    @staticmethod
    def _valid_team_race_plan(raw: Any, cycle: int, racer_ids: set[int]) -> dict[str, Any] | None:
        """Validate a saved whole-team pairing for a cycle; None when unusable."""
        if not isinstance(raw, dict):
            return None
        try:
            if int(raw.get("cycle", -1)) != int(cycle):
                return None
            tids = [int(x) for x in (raw.get("team_ids") or [])[:2]]
            rids = sorted({int(x) for x in (raw.get("racer_ids") or [])})
        except (TypeError, ValueError):
            return None
        if len(tids) != 2 or tids[0] <= 0 or tids[1] <= 0 or tids[0] == tids[1]:
            return None
        if not rids or not set(rids).issubset(racer_ids):
            return None
        mode = str(raw.get("mode") or "heads_up")
        if mode not in ("heads_up", "bracket"):
            return None
        names = [str(x) for x in (raw.get("team_names") or [])[:2]]
        while len(names) < 2:
            names.append("")
        return {"cycle": int(cycle), "team_ids": tids, "team_names": names, "racer_ids": rids,
                "mode": mode, "seed": str(raw.get("seed") or ("auto-%d" % int(cycle))),
                "signed_up": True}

    def _restore_activity_locked(self, raw: Any) -> bool:
        """Load a saved single-activity plan for this cycle; otherwise plan fresh."""
        cycle = int(self.economy_cycle) + 1
        if isinstance(raw, dict) and isinstance(raw.get("bots"), dict):
            try:
                saved_cycle = int(raw.get("cycle", -1))
            except (TypeError, ValueError):
                saved_cycle = -1
            if saved_cycle == cycle:
                plan: dict[int, str] = {}
                ok = True
                known = {int(r["id"]) for r in self.racers}
                for racer in self.racers:
                    act = raw["bots"].get(str(int(racer["id"])))
                    if act not in ("rivals", "tournament", "team_race"):
                        ok = False
                        break
                    plan[int(racer["id"])] = str(act)
                team_plan = (self._valid_team_race_plan(raw.get("team_race"), cycle, known)
                             if ok else None)
                team_act_ids = {rid for rid, act in plan.items() if act == "team_race"}
                # Older saves have no whole-team pairing: replan so the cycle's two
                # teams get team-race activity instead of being in tournaments/lobby.
                if ok and team_plan is not None and team_act_ids == set(team_plan["racer_ids"]):
                    self.activity_cycle = cycle
                    self.activities = plan
                    self.team_race = team_plan
                    return True
        self._plan_activity_locked()
        return False

    # --- live tournament runs (Milestone 47) ---------------------------------
    # A bot on tournament activity is locked in from the cycle start (t=0) for at
    # most the 6-minute cycle. Its seeded bracket is drawn once from the existing
    # bracket model (tournamentsim.simulate_cycle), then rounds are played one at a
    # time 72 s apart: R1 at +1:12, R2 at +2:24, R3 at +3:36, R4 at +4:48 and the
    # final R5 at +6:00. Each won round pays its round prize at once and logs one
    # time slip; the stacked first-place purse is part of the fifth-round prize.
    # A lost round stops the run early: the bracket is booked (stats + money entry),
    # the lock ends, and a Strip regular gets one extra seeded roll of its style's
    # lobby chance. A pass with enough wallet for its stake puts it in the Rivals
    # Strip lobby for the rest of the cycle; non-Strip bots just idle until the
    # next cycle.

    def _run_next_round_at(self, run: dict[str, Any]) -> float | None:
        """Next round's due time on the live cycle clock (None once finished)."""
        if run.get("finished"):
            return None
        return float(self.economy_at) + int(run.get("round_index", 1)) * float(run["round_seconds"])

    def _make_tournament_run_locked(self, racer: dict[str, Any], cycle: int,
                                    started_at: float) -> dict[str, Any]:
        """Draw one bot's seeded bracket and schedule it across the 6-minute cycle."""
        res = tournamentsim.simulate_cycle(racer, self.racers, self.tournaments, int(cycle))
        ctid = int(res.get("ctid") or 0)
        cfg = self.tournaments.get(ctid) or tournamentsim.DEFAULT_EVENTS.get(ctid) or {}
        rounds = max(1, int(res.get("rounds") or cfg.get("rounds") or 5))
        champion = bool(res.get("champion"))
        wins = int(res.get("rounds_won", 0) or 0)
        matches = [dict(m) for m in (res.get("matches") or []) if isinstance(m, dict)]
        prizes: list[int] = []
        for k in range(1, rounds + 1):
            if k <= wins or champion:
                prizes.append(int(tournamentsim.round_prize_for(cfg, k, bool(champion and k == rounds))))
            else:
                prizes.append(0)
        return {
            "rid": int(racer["id"]), "cycle": int(cycle), "ctid": ctid,
            "name": str(res.get("name") or cfg.get("name") or "Tournament"),
            "class": str(res.get("class") or cfg.get("class") or ""),
            "difficulty": int(res.get("difficulty") or cfg.get("difficulty") or 0),
            "rounds": rounds, "started_at": float(started_at),
            "round_seconds": economy.ECONOMY_CYCLE_SECONDS / float(rounds),
            "round_index": 1, "matches": matches, "prizes": prizes,
            "rounds_won": 0, "prize_paid": 0, "finished": False, "status": "running",
            "eliminated_round": None, "ended_at": None, "champion": False,
        }

    def _start_cycle_tournaments_locked(self, cycle: int, started_at: float) -> None:
        cycle = int(cycle)
        self.tournament_cycle = cycle
        self.tournament_runs = {}
        self.extra_lobby = {}
        for racer in self.racers:
            rid = int(racer["id"])
            if self.activities.get(rid) != "tournament":
                continue
            self.tournament_runs[rid] = self._make_tournament_run_locked(racer, cycle, started_at)

    def _ensure_tournament_runs_locked(self, started_at: float) -> bool:
        """Make sure the current cycle's live tournament runs exist (never replans).

        A manual clock jump or test rig can leave the saved plan belonging to a
        different cycle; then there is nothing to play until the next boundary.
        """
        cycle = int(self.economy_cycle) + 1
        if int(self.activity_cycle) != cycle:
            return False
        if int(self.tournament_cycle) == cycle:
            # A run belongs to a bot whose saved plan still says tournament; drop
            # runs for any bot whose plan was edited to rivals/team_race.
            stray = [rid for rid in self.tournament_runs if self.activities.get(int(rid)) != "tournament"]
            stray_extra = [rid for rid in self.extra_lobby
                           if self.activities.get(int(rid)) != "tournament" or rid not in economy.STRIP_REGULAR_IDS]
            if stray or stray_extra:
                for rid in stray:
                    self.tournament_runs.pop(rid, None)
                for rid in stray_extra:
                    self.extra_lobby.pop(rid, None)
                return True
            if self.tournament_runs or self.extra_lobby or not any(a == "tournament" for a in self.activities.values()):
                return False
        self._start_cycle_tournaments_locked(cycle, float(started_at))
        return True

    def _restore_tournament_runs_locked(self, raw: Any, now: float) -> bool:
        """Restore saved live tournament runs for the current cycle, else start fresh.

        Pending rounds are re-anchored so the next round is due one 72 s spacing
        after the reload and the last round no later than the new cycle end. Older
        saves without live runs start fresh runs for the current cycle from ``now``.
        """
        cycle = int(self.economy_cycle) + 1
        self.tournament_cycle = -1
        self.tournament_runs = {}
        self.extra_lobby = {}
        restored = False
        try:
            if isinstance(raw, dict) and int(raw.get("cycle", -1)) == cycle and isinstance(raw.get("runs"), dict):
                runs: dict[int, dict[str, Any]] = {}
                for key, rr in raw["runs"].items():
                    if not isinstance(rr, dict):
                        continue
                    try:
                        rid = int(key)
                    except (TypeError, ValueError):
                        continue
                    if rid not in self.by_id or self.activities.get(rid) != "tournament":
                        continue
                    rounds = max(1, int(rr.get("rounds") or 5))
                    rec = copy.deepcopy(rr)
                    rec["rid"] = rid
                    rec["cycle"] = int(rec.get("cycle") or cycle)
                    rec["ctid"] = int(rec.get("ctid") or 0)
                    rec["rounds"] = rounds
                    rec["round_index"] = max(1, min(rounds + 1, int(rec.get("round_index") or 1)))
                    rs = float(rec.get("round_seconds") or (economy.ECONOMY_CYCLE_SECONDS / float(rounds)))
                    rec["round_seconds"] = rs if rs > 0 else economy.ECONOMY_CYCLE_SECONDS / float(rounds)
                    rec["matches"] = [dict(m) for m in (rec.get("matches") or []) if isinstance(m, dict)]
                    prizes = rec.get("prizes") if isinstance(rec.get("prizes"), list) else []
                    rec["prizes"] = [max(0, int(x or 0)) for x in prizes[:rounds]]
                    while len(rec["prizes"]) < rounds:
                        rec["prizes"].append(0)
                    rec["rounds_won"] = max(0, min(rounds, int(rec.get("rounds_won") or 0)))
                    rec["prize_paid"] = max(0, int(rec.get("prize_paid") or 0))
                    rec["finished"] = bool(rec.get("finished"))
                    rec["champion"] = bool(rec.get("champion"))
                    rec["status"] = str(rec.get("status") or ("running" if not rec["finished"] else
                                                              ("champion" if rec["champion"] else "eliminated")))
                    if not rec["finished"] and rec["round_index"] > rounds:
                        rec["finished"] = True
                        rec["status"] = "eliminated"
                    if not rec["finished"]:
                        # The cycle clock restarts at reload (economy_at = now), so the
                        # pending rounds keep the 72 s spacing from that cycle start:
                        # next round due in one spacing, last one no later than +6:00.
                        rec["started_at"] = float(now)
                        rec["ended_at"] = None
                    else:
                        rec["started_at"] = float(rec.get("started_at") or now)
                        rec["ended_at"] = float(rec.get("ended_at") or now)
                    runs[rid] = rec
                for racer in self.racers:
                    rid = int(racer["id"])
                    if self.activities.get(rid) == "tournament" and rid not in runs:
                        runs[rid] = self._make_tournament_run_locked(racer, cycle, float(now))
                self.tournament_cycle = cycle
                self.tournament_runs = runs
                released = raw.get("released")
                if isinstance(released, dict):
                    for key, info in released.items():
                        try:
                            rid = int(key)
                        except (TypeError, ValueError):
                            continue
                        if rid in self.by_id and rid in economy.STRIP_REGULAR_IDS:
                            rec = copy.deepcopy(info) if isinstance(info, dict) else {}
                            rec["cycle"] = cycle
                            self.extra_lobby[rid] = rec
                restored = True
        except Exception:
            restored = False
            self.tournament_runs = {}
            self.extra_lobby = {}
        if not restored:
            self.tournament_cycle = -1
            self._start_cycle_tournaments_locked(cycle, float(now))
        return restored

    def _resolve_tournament_rounds_locked(self, upto_time: float) -> tuple[int, list[str]]:
        """Play every tournament round due at or before ``upto_time`` in time order."""
        cycle = int(self.economy_cycle) + 1
        if int(self.tournament_cycle) != cycle:
            return 0, []
        resolved = 0
        logs: list[str] = []
        cutoff = float(upto_time) + 1e-6
        while True:
            due: list[tuple[float, int]] = []
            for rid in sorted(self.tournament_runs):
                nxt = self._run_next_round_at(self.tournament_runs[rid])
                if nxt is not None and nxt <= cutoff:
                    due.append((nxt, rid))
            if not due:
                break
            at, rid = min(due)
            run = self.tournament_runs[rid]
            racer = self.by_id.get(rid)
            if racer is None:
                run["finished"] = True
                run["status"] = "eliminated"
                continue
            self._play_tournament_round_locked(run, racer, at, logs)
            resolved += 1
        return resolved, logs

    def _play_tournament_round_locked(self, run: dict[str, Any], racer: dict[str, Any],
                                      at: float, logs: list[str]) -> None:
        rid = int(racer["id"])
        cycle = int(run["cycle"])
        round_no = int(run["round_index"])
        rounds = int(run["rounds"])
        matches = run.get("matches") or []
        if round_no > len(matches) or round_no > rounds:
            self._finish_tournament_run_locked(run, racer, at, False, logs=logs,
                                               eliminated_round=min(round_no, rounds))
            return
        match = matches[round_no - 1]
        opp = str(match.get("opponent_name") or "opponent")
        if match.get("won"):
            prize = int(run["prizes"][round_no - 1]) if round_no - 1 < len(run["prizes"]) else 0
            if prize > 0:
                racer["wallet"] = max(0, int(racer.get("wallet", 0) or 0)) + prize
                run["prize_paid"] = int(run.get("prize_paid", 0)) + prize
            run["rounds_won"] = int(run.get("rounds_won", 0)) + 1
            run_rng = random.Random("nitto-tournament-time-%d-%d-r%d" % (cycle, rid, round_no))
            perf = economy.race_performance(racer, run_rng)
            note = "%s, cycle %d: round %d/%d won vs %s" % (run["name"], cycle, round_no, rounds, opp)
            if round_no >= rounds:
                note += ", champion"
            ledger.record_time(self.ledger, racer, perf, now=float(at), cycle=cycle,
                               source="tournament", note=note)
            run["round_index"] = round_no + 1
            logs.append("tournament round: %s (%s, cycle %d) won round %d/%d vs %s, +$%d"
                        % (racer.get("name", rid), run.get("name", "Tournament"), cycle, round_no,
                           rounds, opp, prize))
            if round_no >= rounds:
                self._finish_tournament_run_locked(run, racer, at, True, logs=logs)
            return
        logs.append("tournament round: %s (%s, cycle %d) lost round %d/%d vs %s, stops early"
                    % (racer.get("name", rid), run.get("name", "Tournament"), cycle, round_no,
                       rounds, opp))
        run["round_index"] = round_no + 1
        self._finish_tournament_run_locked(run, racer, at, False, logs=logs, eliminated_round=round_no)

    def _finish_tournament_run_locked(self, run: dict[str, Any], racer: dict[str, Any], at: float,
                                      champion: bool, logs: list[str],
                                      eliminated_round: int | None = None) -> None:
        if run.get("finished"):
            return
        rid = int(racer["id"])
        cycle = int(run["cycle"])
        rounds = int(run.get("rounds") or 5)
        run["finished"] = True
        run["champion"] = bool(champion)
        run["status"] = "champion" if champion else "eliminated"
        run["ended_at"] = float(at)
        if not champion:
            run["eliminated_round"] = int(eliminated_round or (int(run.get("rounds_won", 0)) + 1))
        wins = rounds if champion else max(0, min(rounds, int(run.get("rounds_won", 0))))
        run["rounds_won"] = wins
        played = run.get("matches") or []
        if champion:
            revealed = played[:wins]
        else:
            revealed = played[:wins + 1] if wins + 1 <= len(played) else played[:wins]
        res = {
            "ctid": int(run.get("ctid") or 0), "name": str(run.get("name") or "Tournament"),
            "class": str(run.get("class") or ""), "difficulty": int(run.get("difficulty") or 0),
            "rounds": rounds, "rounds_won": wins, "champion": bool(champion),
            "prize": int(run.get("prize_paid") or 0), "matches": revealed,
        }
        ledger.record_tournament(self.ledger, rid, res, cycle=cycle,
                                 cfg=self.tournaments.get(int(run.get("ctid") or 0)))
        paid = int(run.get("prize_paid") or 0)
        if paid > 0:
            note = "%s, cycle %d: %d round win(s)%s" % (
                run.get("name", "Tournament"), cycle, wins, ", champion" if champion else "")
            ledger.record(self.ledger, rid, "tournament", paid, float(at), cycle=cycle, note=note)
        if not champion:
            self._try_release_to_lobby_locked(run, racer, at, logs)

    def _try_release_to_lobby_locked(self, run: dict[str, Any], racer: dict[str, Any],
                                     at: float, logs: list[str]) -> None:
        """One extra Rivals-lobby roll for a Strip regular after an early exit."""
        rid = int(racer["id"])
        cycle = int(run["cycle"])
        if int(self.activity_cycle) != cycle or int(self.tournament_cycle) != cycle:
            return
        end_at = float(self.economy_at) + float(run["round_seconds"]) * int(run["rounds"])
        if float(at) >= end_at - 1e-6:
            run["release"] = "no time left"
            return
        if rid not in economy.STRIP_REGULAR_IDS:
            run["release"] = "not a Strip regular"
            return
        round_no = int(run.get("eliminated_round") or 0)
        planned_lobby = sum(1 for a in self.activities.values() if a == "rivals")
        seats_left = int(economy.LOBBY_BOT_LIMIT) - planned_lobby - len(self.extra_lobby)
        wallet = max(0, int(racer.get("wallet", 0) or 0))
        saving = self._savings_goal_locked(racer) > wallet
        if (economy.released_lobby_roll(racer, cycle) and economy.can_afford_rivals(racer)
                and not saving and seats_left > 0):
            self.extra_lobby[rid] = {"rid": rid, "cycle": cycle, "at": float(at),
                                     "failed_round": round_no}
            run["release"] = "joined Rivals lobby"
            logs.append("tournament release: %s failed round %d and passed its extra lobby roll; joins Rivals Strip for the rest of cycle %d"
                        % (racer.get("name", rid), round_no, cycle))
        else:
            if not economy.released_lobby_roll(racer, cycle) or not economy.can_afford_rivals(racer):
                why = "extra lobby roll missed or wallet below stake"
                run["release"] = "extra lobby roll missed"
            elif saving:
                why = "saving toward a home or kit goal"
                run["release"] = "saving toward a goal"
            else:
                why = "Rivals lobby full (%d bots)" % int(economy.LOBBY_BOT_LIMIT)
                run["release"] = "lobby full"
            logs.append("tournament release: %s failed round %d; %s; idle for the rest of cycle %d"
                        % (racer.get("name", rid), round_no, why, cycle))

    def _tournament_view_locked(self, racer: dict[str, Any]) -> dict[str, Any] | None:
        """Public snapshot of a racer's current-cycle live tournament run (no future results)."""
        cycle = int(self.economy_cycle) + 1
        if int(self.tournament_cycle) != cycle:
            return None
        rid = int(racer["id"])
        run = self.tournament_runs.get(rid)
        if not isinstance(run, dict):
            return None
        finished = bool(run.get("finished"))
        rounds = int(run.get("rounds") or 5)
        round_index = int(run.get("round_index") or 1)
        matches = run.get("matches") or []
        played_count = min(len(matches), max(0, round_index - 1))
        next_at = self._run_next_round_at(run)
        rs = float(run.get("round_seconds") or 0.0)
        started = float(self.economy_at) if not finished else float(run.get("started_at") or 0.0)
        end_at = started + rs * rounds
        return {
            "ctid": int(run.get("ctid") or 0), "name": str(run.get("name") or ""),
            "class": str(run.get("class") or ""), "difficulty": int(run.get("difficulty") or 0),
            "rounds": rounds, "round": (rounds if finished and run.get("champion") else
                                        (played_count if finished else min(round_index, rounds))),
            "rounds_played": played_count, "rounds_won": int(run.get("rounds_won", 0) or 0),
            "champion": bool(run.get("champion")), "finished": finished,
            "status": str(run.get("status") or "running"),
            "eliminated_round": run.get("eliminated_round"),
            "started_at": started, "round_seconds": rs,
            "next_round_at": next_at,
            "next_round_in": (max(0, int(round(next_at - float(self._now())))) if next_at is not None else None),
            "locked_in": not finished,
            "locked_until": (end_at if not finished else float(run.get("ended_at") or end_at)),
            "max_lock_until": end_at,
            "prize_won": int(run.get("prize_paid", 0) or 0),
            "released_to_lobby": (int(self.tournament_cycle) == cycle and rid in self.extra_lobby),
            "release": str(run.get("release") or ""),
            "matches": [{
                "round": int(m.get("round") or i + 1), "opponent_id": int(m.get("opponent_id") or 0),
                "opponent_name": str(m.get("opponent_name") or ""), "won": bool(m.get("won")),
                "own_total": m.get("own_total"), "opponent_total": m.get("opponent_total"),
            } for i, m in enumerate(matches[:played_count])],
        }

    def _fallback_plan_locked(self, cycle: int) -> dict[int, str]:
        """Cycle plan from current wallets when no saved plan belongs to `cycle`.

        Uses the same capped, style-balanced lobby pick as plan_activities (without a
        savings goal, which is only known when the real plan is made at a boundary),
        memoised for the current wallet snapshot so per-racer views stay cheap.
        """
        sig = tuple(int(r.get("wallet", 0) or 0) for r in self.racers)
        cached = getattr(self, "_fallback_plan_cache", None)
        if (cached is not None and cached[0] == int(cycle) and cached[1] == sig
                and len(cached[2]) == len(self.racers)):
            return cached[2]
        plan = economy.plan_activities(self.racers, int(cycle))
        self._fallback_plan_cache = (int(cycle), sig, plan)
        return plan

    def _planned_activity_of_locked(self, racer: dict[str, Any]) -> str:
        """The cycle-start plan for this racer (before any early-exit lobby release)."""
        cycle = int(self.economy_cycle) + 1
        if cycle == int(self.activity_cycle):
            act = self.activities.get(int(racer["id"]))
            if act in ("rivals", "tournament", "team_race"):
                return str(act)
        return self._fallback_plan_locked(cycle).get(int(racer["id"]), "tournament")

    def _activity_of_locked(self, racer: dict[str, Any]) -> str:
        """Effective activity now: a tournament bot freed into the lobby counts as rivals."""
        cycle = int(self.economy_cycle) + 1
        if int(self.tournament_cycle) == cycle and int(racer["id"]) in self.extra_lobby:
            return "rivals"
        return self._planned_activity_of_locked(racer)

    @staticmethod
    def _rivals_queue_target(n_lobby: int) -> int:
        """Even number of lobby bots in the race queue, keeping idle spectators when possible."""
        n = max(0, int(n_lobby))
        if n <= 1:
            return 0
        if n <= 3:
            return 2
        spectators = max(1, n // 4)
        queued = n - spectators
        if queued % 2:
            queued -= 1
        return max(2, min(n, queued))

    def _invalidate_rivals_bookings_locked(self) -> None:
        self.rivals_booked = []
        self.rivals_booked_cycle = -1
        self.rivals_booked_free = ()

    def _reset_rivals_queue_locked(self, lobby_ids: list[int]) -> None:
        cycle = int(self.economy_cycle) + 1
        target = self._rivals_queue_target(len(lobby_ids))
        self.rivals_queue_cycle = cycle
        self.rivals_queue_ids = [int(x) for x in lobby_ids[:target]]
        self._invalidate_rivals_bookings_locked()

    def _expire_rivals_racing_locked(self, now: float) -> bool:
        """Release racers whose bot race is over.

        A racing lock lasts until the race's playback window has passed
        (settle time + trace duration + 1 s), and is held longer while a viewer
        lease is live so a spectated race counts as unfinished until its display
        and post-result hold end. Returns True when any racer was released.
        """
        if not self.rivals_racing:
            return False
        if self._bot_holds_active_locked(now):
            return False
        changed = False
        for rid in list(self.rivals_racing):
            ent = self.rivals_racing[rid]
            if float(now) >= float(ent.get("until", 0.0) or 0.0):
                self.rivals_racing.pop(rid, None)
                changed = True
        return changed

    def _regenerate_rivals_bookings_locked(self, force: bool = False) -> bool:
        """Pair every free queued bot into exactly ONE pending race (booked plan).

        A pending race is a fixed pair plus its mode coin (heads-up or bracket
        dial-in) and friendly/cash plan (stake). Bots currently racing are left out
        until their race is over; idle spectators are never booked. The shuffle and
        rolls are seeded from the cycle, race sequence and booking round, so the
        preview rows are real commitments: the first row settles in the next slot.
        Regeneration runs only when the free set changes (race starts/finishes,
        queue change) or with force=True (a slot was skipped).
        """
        cycle = int(self.economy_cycle) + 1
        queued = [int(x) for x in self.rivals_queue_ids]
        racing = set(self.rivals_racing.keys())
        free = tuple(rid for rid in queued if rid not in racing)
        if (not force and self.rivals_booked_cycle == cycle
                and self.rivals_booked_free == free):
            return False
        self.rivals_booking_round = int(self.rivals_booking_round) + 1
        rnd = int(self.rivals_booking_round)
        rng = random.Random("nitto-rivals-bookings-%d-%d-%d" % (cycle, int(self.bot_race_seq), rnd))
        pool = list(free)
        rng.shuffle(pool)
        booked: list[dict[str, Any]] = []
        for i in range(0, len(pool) - 1, 2):
            id1, id2 = int(pool[i]), int(pool[i + 1])
            a = self.by_id.get(id1) or {}
            b = self.by_id.get(id2) or {}
            style1, style2 = str(a.get("style", "")), str(b.get("style", ""))
            friendly = economy.race_friendly(style1, style2, rng)
            bracket = economy.race_bracket(rng)
            stake = 0 if friendly else economy.pair_stake(style1, style2)
            booked.append({"r1": id1, "r2": id2, "mode": "bracket" if bracket else "heads_up",
                           "friendly": bool(friendly), "stake": int(stake)})
        self.rivals_booked = booked
        self.rivals_booked_cycle = cycle
        self.rivals_booked_free = free
        return True

    def _sync_rivals_queue_locked(self) -> None:
        """Validate the race queue, release finished races and book every free queued bot.

        Every queued bot is booked into at most one pending race; racers of the
        race in progress stay in the queue (in_queue=True, racing=True) but are
        not in any pending booking until they finish.
        """
        now = float(self._now())
        cycle = int(self.economy_cycle) + 1
        self._expire_rivals_racing_locked(now)
        lobby_ids = [int(r["id"]) for r in self._rivals_lobby_racers_locked(cycle)]
        lobby_set = set(lobby_ids)
        target = self._rivals_queue_target(len(lobby_ids))
        ids: list[int] = []
        seen: set[int] = set()
        for raw in self.rivals_queue_ids:
            rid = int(raw)
            if rid in lobby_set and rid not in seen:
                ids.append(rid)
                seen.add(rid)
        if (self.rivals_queue_cycle != cycle or len(ids) != len(self.rivals_queue_ids)
                or len(ids) != target):
            self._reset_rivals_queue_locked(lobby_ids)
            queued_set = set(self.rivals_queue_ids)
            for rid in list(self.rivals_racing):
                if rid not in queued_set:
                    self.rivals_racing.pop(rid, None)
        else:
            self.rivals_queue_ids = ids
            queued_set = set(ids)
            for rid in list(self.rivals_racing):
                if rid not in queued_set:
                    self.rivals_racing.pop(rid, None)
        self._regenerate_rivals_bookings_locked()

    def _rivals_queued_racers_locked(self) -> list[dict[str, Any]]:
        self._sync_rivals_queue_locked()
        queued = set(self.rivals_queue_ids)
        return [r for r in self._rivals_lobby_racers_locked() if int(r["id"]) in queued]

    def _rivals_queue_promote_locked(self, racer_id: int) -> bool:
        """Add a spectating lobby bot to the queue; the oldest free queued bot steps back out.

        Never demotes a bot that is currently racing (it stays until its race is
        over); if every other queued bot is racing the oldest one still steps out.
        """
        rid = int(racer_id)
        lobby_ids = [int(r["id"]) for r in self._rivals_lobby_racers_locked()]
        if rid not in lobby_ids:
            return False
        self._sync_rivals_queue_locked()
        if rid in self.rivals_queue_ids:
            return False
        target = self._rivals_queue_target(len(lobby_ids))
        if target <= 0:
            return False
        racing = set(self.rivals_racing.keys())
        ids = list(self.rivals_queue_ids) + [rid]
        while len(ids) > target:
            drop = next((i for i, x in enumerate(ids) if x != rid and x not in racing), None)
            if drop is None:
                drop = next((i for i, x in enumerate(ids) if x != rid), None)
            if drop is None:
                break
            ids.pop(drop)
        if ids == self.rivals_queue_ids:
            return False
        self.rivals_queue_ids = ids
        self.rivals_queue_cycle = int(self.economy_cycle) + 1
        self._regenerate_rivals_bookings_locked(force=True)
        return True

    def _restore_rivals_queue_locked(self, raw: Any) -> None:
        self.rivals_queue_cycle = -1
        self.rivals_queue_ids = []
        self.rivals_racing = {}
        self._invalidate_rivals_bookings_locked()
        self.rivals_booking_round = 0
        if not isinstance(raw, dict):
            return
        try:
            cyc = int(raw.get("cycle", -1))
            ids = [int(x) for x in (raw.get("queued") or [])]
        except (TypeError, ValueError):
            return
        if cyc != int(self.economy_cycle) + 1:
            return
        self.rivals_queue_cycle = cyc
        self.rivals_queue_ids = ids
        racing_raw = raw.get("racing")
        if isinstance(racing_raw, dict):
            for key, ent in racing_raw.items():
                if not isinstance(ent, dict):
                    continue
                try:
                    rid = int(key)
                    seq = int(ent.get("seq", 0) or 0)
                    until = float(ent.get("until", 0.0) or 0.0)
                except (TypeError, ValueError):
                    continue
                self.rivals_racing[rid] = {"seq": seq, "until": until}
        try:
            self.rivals_booking_round = int(raw.get("booking_round", 0) or 0)
        except (TypeError, ValueError):
            self.rivals_booking_round = 0
        booked_raw = raw.get("booked")
        if isinstance(booked_raw, list):
            booked: list[dict[str, Any]] = []
            for b in booked_raw:
                if not isinstance(b, dict):
                    continue
                try:
                    r1, r2 = int(b["r1"]), int(b["r2"])
                    stake = max(0, int(b.get("stake", 0) or 0))
                except (KeyError, TypeError, ValueError):
                    continue
                booked.append({"r1": r1, "r2": r2,
                               "mode": "bracket" if str(b.get("mode")) == "bracket" else "heads_up",
                               "friendly": bool(b.get("friendly", False)), "stake": stake})
            try:
                self.rivals_booked_cycle = int(raw.get("booked_cycle", -1))
                self.rivals_booked_free = tuple(int(x) for x in (raw.get("booked_free") or []))
            except (TypeError, ValueError):
                self.rivals_booked_cycle = -1
                self.rivals_booked_free = ()
            self.rivals_booked = booked

    def _bot_holds_active_locked(self, now: float) -> bool:
        """Drop expired bot-race holds; report whether any live lease remains."""
        if self.bot_holds:
            for token in [t for t, until in self.bot_holds.items() if until <= now]:
                self.bot_holds.pop(token, None)
        return bool(self.bot_holds)

    def hold_bot_races(self, token: str, seconds: float = 0.0) -> dict[str, Any]:
        """Lease a pause on settling new bot races while a client shows the last one.

        One Rivals-strip race display lasts about 45 s, longer than the 30-60 s gap
        between bot races, so without a hold the next race would settle mid-display
        and the viewer would drop it as stale. A positive `seconds` sets or renews
        this client's lease; zero releases it. Leases expire on their own (up to
        300 s) so a crashed or disconnected viewer cannot stall the sim's races. A
        race already due when the last hold ends settles on the next tick, with its
        event time set to that moment.
        """
        token = str(token or "").strip()
        if not token or len(token) > 80:
            raise ValueError("hold token must be 1-80 characters")
        try:
            seconds = float(seconds)
        except (TypeError, ValueError):
            raise ValueError("hold seconds must be a number") from None
        if not math.isfinite(seconds) or seconds < 0 or seconds > 300:
            raise ValueError("hold seconds must be between 0 and 300")
        now = float(self._now())
        with self.lock:
            self._bot_holds_active_locked(now)
            if seconds > 0:
                self.bot_holds[token] = now + seconds
            else:
                self.bot_holds.pop(token, None)
            held = self._bot_holds_active_locked(now)
            return {"ok": True, "token": token, "seconds": seconds,
                    "held": held, "bot_race_seq": int(self.bot_race_seq)}

    def grant_bot_wallets(self, amount: float) -> dict[str, Any]:
        """Give every simulated racer the same cash grant and auto-save the result.

        A one-off injection (for example $1,000 each so bots that lost their wallet
        can cover the $15-$100 lobby stakes again). Wallets, SC, styles, cars and
        the race sequence are otherwise untouched; the reply lists the new wallets
        so callers can verify the grant. ``amount`` must be a whole number 1-1000000.
        """
        try:
            value = float(amount)
        except (TypeError, ValueError):
            raise ValueError("grant amount must be a number") from None
        if not math.isfinite(value) or value <= 0 or value > 1_000_000 or int(value) != value:
            raise ValueError("grant amount must be a whole number between 1 and 1000000")
        grant = int(value)
        now = float(self._now())
        with self.lock:
            wallets: dict[str, int] = {}
            for racer in self.racers:
                racer["wallet"] = max(0, int(racer.get("wallet", 0))) + grant
                ledger.record(self.ledger, int(racer["id"]), "wallet_grant", grant, now,
                              cycle=int(self.economy_cycle) + 1, note="Admin wallet grant (+$%d)" % grant)
                wallets[str(int(racer["id"]))] = int(racer["wallet"])
            result = {
                "ok": True, "amount": grant, "racers": len(self.racers),
                "granted": grant * len(self.racers),
                "wallet_total": sum(wallets.values()),
                "bot_race_seq": int(self.bot_race_seq), "wallets": wallets,
            }
        result["saved"] = bool(self._save("wallet grant +$%d x%d" % (grant, result["racers"])))
        log("wallet grant +$%d to %d bot(s), total +$%d" % (grant, result["racers"], result["granted"]))
        return result

    def tick(self, now: float | None = None) -> bool:
        """Apply elapsed 6-minute economy cycles, live tournament rounds and any due bot race; auto-saves changes.

        Every tournament-activity bot is locked into its seeded bracket from the
        cycle start. Rounds are played one at a time 72 s apart (round 1 at +1:12
        ... the final at +6:00): each won round pays its prize and logs one time
        slip at once, a loss stops the run early, and a freed Strip regular gets
        one extra Rivals-lobby roll for the rest of the cycle. At the cycle
        boundary the next plan is drawn and the next cycle's runs begin.

        Bot races are scheduled every 30-60 s of live server time. If the clock jumps
        far ahead (test rig, suspend), only one race runs and the next gap starts now,
        so there is never an offline or catch-up burst. While a viewer holds a
        bot-race lease (see hold_bot_races) a due race waits, unsettled and with the
        sequence number unchanged, until the last lease ends or expires.
        """
        current = float(self._now() if now is None else now)
        applied_cycles = 0
        latest_team_plan: dict[str, Any] | None = None
        bought: list[dict[str, Any]] = []
        moved: list[dict[str, Any]] = []
        part_purchases: list[dict[str, Any]] = []
        nitrous_refills: list[dict[str, Any]] = []
        timed_runs = 0
        rent_charged: list[dict[str, Any]] = []
        race_seq = 0
        race_event: dict[str, Any] | None = None
        done_cycles: list[int] = []
        team_changed = False
        team_log: list[str] = []
        round_log: list[str] = []
        rounds_resolved = 0
        runs_started = False
        usedcars_changed = False
        usedcar_log: list[str] = []
        with self.lock:
            if self.economy_at <= 0:
                self.economy_at = current
            runs_started = self._ensure_tournament_runs_locked(self.economy_at)
            elapsed = current - self.economy_at
            cycles = int(elapsed // economy.ECONOMY_CYCLE_SECONDS) if elapsed > 0 else 0
            times_before = int(self.ledger.get("times_total", 0) or 0)
            for ci in range(cycles):
                cycle_done = int(self.economy_cycle) + 1
                boundary_at = float(self.economy_at) + (ci + 1) * economy.ECONOMY_CYCLE_SECONDS
                # Settle this cycle's live tournament rounds in time order (round 5
                # lands exactly on the boundary). Each won round pays its prize and
                # logs its time slip as it is played.
                n_done, rlog = self._resolve_tournament_rounds_locked(boundary_at)
                rounds_resolved += n_done
                round_log.extend(rlog)
                timed_runs += int(self.ledger.get("times_total", 0) or 0) - times_before
                times_before = int(self.ledger.get("times_total", 0) or 0)
                # Remember the Team Rivals pairing of this completed cycle before the
                # next cycle's plan replaces self.team_race.
                latest_team_plan = copy.deepcopy(self.team_race)
                self.economy_cycle = cycle_done
                done_cycles.append(cycle_done)
                cycle_now = int(self.economy_cycle) + 1
                # Milestone 34: each bot may choose and buy one liked, faster,
                # cash-priced dealer car it can afford while keeping its racing
                # reserve; the old main car stays in the garage as a spare.
                bought_i = carshop.shop_for_cars(self.racers, self.dealer_models, self.parts_catalog,
                                                 cycle=cycle_now, now=boundary_at)
                for purchase in bought_i:
                    ledger.record(self.ledger, int(purchase["id"]), "car_purchase",
                                  -int(purchase["price"]), boundary_at, cycle=cycle_now,
                                  note="Bought a %s for $%s as a new race car; kept the %s as a spare"
                                       % (purchase["to_name"], format(int(purchase["price"]), ","),
                                          purchase["from_name"]))
                bought.extend(bought_i)
                # A bot that just bought a new car keeps its freshly archived old car in the
                # garage for a while before offering it on Used Cars; this also keeps the
                # boundary's car-shopping results intact until the next listing window.
                for purchase in bought_i:
                    self.usedcar_next_list_at[int(purchase["id"])] = \
                        boundary_at + usedcars_mod.BOT_RELIST_COOLDOWN_SECONDS
                # Original-style homes: no income, one trade-up step per cycle boundary
                # when the wallet covers the next cash move-in fee (no cushion kept).
                moved_i = economy.buy_locations(self.racers, self.locations, boundary_at)
                for mv in moved_i:
                    ledger.record(self.ledger, int(mv["id"]), "location_purchase", -int(mv["price"]),
                                  boundary_at, cycle=cycle_now,
                                  note="Moved from %s to %s" % (mv["from_name"], mv["to_name"]))
                moved.extend(moved_i)
                # Repair Shop nitrous refills: bots with a nitrous kit top the bottle up with
                # cash at the cycle boundary when they can afford the mock refill price.
                for racer in self.racers:
                    tank = float(racer.get("nitrous_tank", 0.0) or 0.0)
                    if tank <= 0:
                        continue
                    rem = max(0.0, min(tank, float(racer.get("nitrous_remaining", 0.0) or 0.0)))
                    missing = tank - rem
                    if missing <= 0.05:
                        continue
                    cost, _pts = nitrous.refill_price(missing)
                    if cost <= 0 or int(racer.get("wallet", 0) or 0) < cost:
                        continue
                    rid = int(racer["id"])
                    racer["wallet"] = int(racer.get("wallet", 0) or 0) - cost
                    racer["nitrous_remaining"] = round(tank, 3)
                    ledger.record(self.ledger, rid, "part_purchase", -cost, boundary_at, cycle=cycle_now,
                                  note="Refilled nitrous at the Repair Shop (%.2f lb for $%d)" % (missing, cost))
                    nitrous_refills.append({"id": rid, "name": str(racer.get("name", "")),
                                            "lb": round(missing, 2), "price": int(cost)})
                # Town-shop parts: each bot can buy upgrades from the shop in the town
                # it now lives in and from shops lower on the ladder, using what is
                # left after payouts/cars/homes. Each purchase is booked at the shop it
                # actually came from.
                if self.buy_parts:
                    loc_by_id = {int(loc["id"]): loc for loc in self.locations}
                    loc_order = {int(loc["id"]): i for i, loc in enumerate(self.locations)}
                    for racer in self.racers:
                        if int(racer.get("wallet", 0) or 0) <= 0:
                            continue
                        rid = int(racer["id"])
                        town_id = int(racer.get("location_id", ledger.START_LOCATION_ID)
                                      or ledger.START_LOCATION_ID)
                        town = loc_by_id.get(town_id) or {"name": "Toreno", "id": town_id}
                        t_idx = loc_order.get(town_id, 0)
                        next_fee = (int(self.locations[t_idx + 1].get("move_fee_cash", 0))
                                    if t_idx + 1 < len(self.locations) else 0)
                        shop_rng = random.Random("nitto-parts-%d-%d" % (rid, cycle_now))
                        res = carparts.buy_parts_for_bot(racer, self.parts_catalog, town_id,
                                                         str(town["name"]), boundary_at, cycle_now, shop_rng,
                                                         next_home_fee=next_fee, town_ladder=self.locations)
                        for p in res["purchases"]:
                            # Milestone 25 follow-up: a bot may shop at its own town's
                            # shop and at any lower-ranked town shop, so book the part
                            # at the shop it actually came from (p["town_name"]).
                            shop_town_name = str(p.get("town_name") or town["name"])
                            note = "Bought %s at %s Parts Shop" % (p["name"], shop_town_name)
                            if p.get("kit_label"):
                                note += " (%s kit)" % p["kit_label"]
                            if p.get("swapped_out"):
                                note += "; swapped out " + ", ".join(p["swapped_out"])
                            ledger.record(self.ledger, rid, "part_purchase", -int(p["price"]), boundary_at,
                                          cycle=cycle_now, note=note)
                            part_purchases.append(p)
                # The next cycle's activity is decided now from the wallets after
                # payouts and purchases; tournament bots are locked into fresh runs
                # from the boundary, extra lobby releases reset for the new cycle.
                self.economy_at = boundary_at
                self._plan_activity_locked(started_at=boundary_at)
            if cycles > 0:
                applied_cycles = cycles
            # Play rounds due inside the current (possibly partial) cycle up to `current`.
            n_now, rlog_now = self._resolve_tournament_rounds_locked(
                min(current, float(self.economy_at) + economy.ECONOMY_CYCLE_SECONDS))
            rounds_resolved += n_now
            round_log.extend(rlog_now)
            timed_runs += int(self.ledger.get("times_total", 0) or 0) - times_before
            # Rent is real-time weekly (7 days); a wallet never goes below $0.
            rent_charged = ledger.charge_rent(self.ledger, self.racers, self.locations, current,
                                              cycle=int(self.economy_cycle) + 1)
            if self.bot_race_at <= 0:
                self.bot_race_at = current + economy.race_gap_seconds()
            elif current >= self.bot_race_at and not self._bot_holds_active_locked(current):
                self.bot_race_seq += 1
                race_seq = self.bot_race_seq
                race_event = self._run_bot_race_locked(current, race_seq)
                self.bot_race_at = current + economy.race_gap_seconds()
            # Team play (TEAMS_VERSION 2): one cycle's worth of bot chatter,
            # elections, Team Rivals races and new bot-founded teams; plus
            # time-based due chat replies and closing elections on every tick.
            block = self.ledger.get("teams")
            if not isinstance(block, dict) or not isinstance(block.get("teams"), dict):
                block = teams.seed(self.racers, current)
                self.ledger["teams"] = block
                team_changed = True
            if applied_cycles:
                cyc = int(self.economy_cycle)
                ev = teams.simulate_cycle(block, self.racers, current, cyc,
                                          team_race_plan=latest_team_plan)
                team_changed = True
                if ev.get("founded"):
                    f = ev["founded"]
                    team_log.append("team founded: %s (#%d) by %s with %d other(s), cycle %d" % (
                        f.get("name"), int(f.get("id") or 0), f.get("founder_name"), int(f.get("size", 1)) - 1, cyc))
                if ev.get("rivals"):
                    team_log.append("team rivals #%s: %s" % (ev["rivals"].get("id"), ev["rivals"].get("summary")))
                if ev.get("election_started"):
                    e = ev["election_started"]
                    team_log.append("team election #%d opened for %s" % (int(e.get("id", 0)), e.get("team_name")))
                if int(ev.get("chats", 0) or 0) > 0:
                    team_log.append("team chat: %d bot message(s)" % int(ev["chats"]))
            adv = teams.advance_time(block, self.racers, current)
            if adv.get("changed"):
                team_changed = True
                if adv.get("chat_added"):
                    team_log.append("team chat: %d scheduled reply(ies) posted" % int(adv["chat_added"]))
                for entry in adv.get("elections_closed") or []:
                    team_log.append("team election #%d decided for %s: %s (%s)" % (
                        int(entry.get("id") or 0), entry.get("team_name"), entry.get("winner_name") or "no winner",
                        "leader changed" if entry.get("leader_changed") else entry.get("status")))
            # Used Cars: expire six-day listings, add eligible bot spares and let due bot buyers
            # upgrade, all after this tick's payouts/shopping so wallets are current.
            usedcars_changed, usedcar_log = self._advance_usedcars_locked(current)
        if applied_cycles or race_seq or rent_charged or team_changed or rounds_resolved or runs_started \
                or usedcars_changed:
            reasons: list[str] = []
            if applied_cycles:
                reasons.append(f"economy +{applied_cycles} cycle(s)")
            if rounds_resolved:
                reasons.append(f"tournament rounds x{rounds_resolved}")
            if runs_started:
                reasons.append("tournament runs started")
            if race_event is not None:
                reasons.append(f"bot race #{race_seq}")
            elif race_seq:
                reasons.append(f"bot race #{race_seq} skipped")
            if rent_charged:
                reasons.append("rent x%d" % len(rent_charged))
            if team_changed:
                reasons.append("team play")
            if usedcars_changed:
                reasons.append("used cars")
            self._save("; ".join(reasons))
            for line in round_log:
                log(line)
            for line in team_log:
                log("team play:", line)
            for line in usedcar_log:
                log(line)
            if bought:
                log("economy: bots bought %d car(s) for $%d:" % (
                    len(bought), sum(int(p.get("price", 0) or 0) for p in bought)),
                    ", ".join("%s %s -> %s ($%d)" % (p.get("name"), p.get("from_name"), p.get("to_name"),
                                                     int(p.get("price", 0) or 0)) for p in bought))
            if moved:
                log("economy: bots moved home: " + ", ".join(
                    "%s %s->%s ($%d)" % (mv["name"], mv["from_name"], mv["to_name"], mv["price"]) for mv in moved))
            if part_purchases:
                log("economy: bots bought %d part(s) for $%d at town shops (%d bots), %d time slip(s) recorded"
                    % (len(part_purchases), sum(int(p["price"]) for p in part_purchases),
                       len({int(p["bot_id"]) for p in part_purchases}), timed_runs))
            if nitrous_refills:
                log("economy: bots refilled nitrous: " + ", ".join(
                    "%s %.2f lb ($%d)" % (x["name"], x["lb"], x["price"]) for x in nitrous_refills))
            if rent_charged:
                log("economy: rent charged to %d bot(s), total $%d" % (
                    len(rent_charged), sum(int(c["paid"]) for c in rent_charged)))
        return bool(applied_cycles or race_seq or rent_charged or team_changed or rounds_resolved or runs_started
                    or usedcars_changed)

    def _rivals_lobby_racers_locked(self, cycle: int | None = None) -> list[dict[str, Any]]:
        """Strip regulars assigned to Rivals head-to-head for a cycle.

        The current cycle uses the saved activity plan (fixed at cycle start, so a
        bot that loses its stake mid-cycle stays in the lobby for that cycle); any
        other cycle asked for directly is rolled live from the current wallets.
        """
        cyc = int(self.economy_cycle) + 1 if cycle is None else int(cycle)
        if cyc == int(self.activity_cycle) and self.activities:
            plan = self.activities
            lobby = [r for r in self.racers if plan.get(int(r["id"])) == "rivals"]
            # Milestone 47: Strip regulars freed by an early tournament exit who
            # passed their one extra lobby roll join the room after the planned
            # Rivals bots, for the rest of this cycle only.
            if cyc == int(self.tournament_cycle) and self.extra_lobby:
                seen = {int(r["id"]) for r in lobby}
                for rid in self.extra_lobby:
                    if int(rid) in seen:
                        continue
                    r = self.by_id.get(int(rid))
                    if r is not None and plan.get(int(rid)) == "tournament":
                        lobby.append(r)
            return lobby
        # Other cycles: the same capped, style-balanced pick plan_activities makes
        # (no savings goal is known for a future cycle, so only the roll + cap apply).
        plan = self._fallback_plan_locked(cyc)
        return [r for r in self.racers if plan.get(int(r["id"])) == "rivals"]

    def rivals_lobby_ids(self, cycle: int | None = None) -> list[int]:
        with self.lock:
            return [int(r["id"]) for r in self._rivals_lobby_racers_locked(cycle)]

    def _run_bot_race_locked(self, now: float, seq: int) -> dict[str, Any] | None:
        """One Rivals Strip bot race (heads-up or bracket dial-in): friendly (SC only) or cash stake.

        Caller holds the lock. Only Strip regulars assigned to Rivals for the
        current cycle are in the lobby. Milestone 49 queue rule: queued bots are
        booked into pending races (one per bot); the first booking is the race
        that runs in this slot. A slot with no free queued pair is skipped, and a
        booked cash race whose stake either wallet cannot cover is skipped and the
        pending bookings are rolled anew. The two racers of the settled race are
        marked as racing until its playback window is over: they stay out of the
        pending bookings and cannot accept a human challenge meanwhile.

        Pair, mode, friendly/cash plan and stake come from the booking; the
        race-day RT/ET variation is deterministic for the persisted race sequence
        number. A friendly race needs no wallet balance, moves no cash and still
        changes Street Credit and W-L.

        Milestone 49 (user-confirmed): about half of bot races are bracket
        dial-in races. Each bot dials its own bt and sprays nitrous exactly like a
        heads-up pass; lowest rt + et - dial-in wins, a red light or a breakout
        (et quicker than the dial-in) loses, both-out goes to the bot closer to
        its dial-in, then lower reaction time, then a seeded pick. W-L and overall
        streak count both modes; the separate bracket win streak extends only on a
        bracket win and resets on any loss.
        """
        self._sync_rivals_queue_locked()
        lobby_bots = self._rivals_lobby_racers_locked()
        queued_bots = self._rivals_queued_racers_locked()
        if len(queued_bots) < 2 or not self.rivals_booked:
            log("bot race #%d skipped: no free queued Strip bot pair (lobby %d, queued %d, racing %d) for cycle %d"
                % (seq, len(lobby_bots), len(queued_bots), len(self.rivals_racing),
                   int(self.economy_cycle) + 1))
            return None
        booking = self.rivals_booked.pop(0)
        a = self.by_id.get(int(booking.get("r1", 0) or 0))
        b = self.by_id.get(int(booking.get("r2", 0) or 0))
        queued_set = set(int(x) for x in self.rivals_queue_ids)
        if (a is None or b is None or int(a["id"]) == int(b["id"])
                or int(a["id"]) not in queued_set or int(b["id"]) not in queued_set):
            log("bot race #%d skipped: booked pair is no longer in the race queue" % seq)
            self._regenerate_rivals_bookings_locked(force=True)
            return None
        friendly = bool(booking.get("friendly", False))
        bracket = str(booking.get("mode")) == "bracket"
        stake = 0 if friendly else max(0, int(booking.get("stake", 0) or 0))
        w1_before = max(0, int(a.get("wallet", 0)))
        w2_before = max(0, int(b.get("wallet", 0)))
        if not friendly and (w1_before < stake or w2_before < stake):
            log("bot race #%d skipped: %s ($%d) vs %s ($%d) cannot cover $%d stake"
                % (seq, a["name"], w1_before, b["name"], w2_before, stake))
            self._regenerate_rivals_bookings_locked(force=True)
            return None
        rng = economy.race_rng(seq)
        p1 = economy.race_performance(a, rng, use_nitrous=True)
        p2 = economy.race_performance(b, rng, use_nitrous=True)
        mode = "bracket" if bracket else "heads_up"
        dial1 = dial2 = None
        delay1 = delay2 = 0.0
        if bracket:
            # Dial-in = the bot's own bt (the number a human bracket challenge
            # would show for it). Nitrous stays a gamble: the sprayed ET can land
            # under the dial-in and break out.
            dial1 = round(float(a.get("bt") or 0.0) or float(p1["et"]), 3)
            dial2 = round(float(b.get("bt") or 0.0) or float(p2["et"]), 3)
            verdict = economy.judge_bracket(p1, p2, dial1, dial2, rng)
            win1 = bool(verdict["win1"])
            delay1, delay2 = economy.bracket_launch_delays(dial1, dial2)
            winner_reason = str(verdict["winner_reason"])
            loser_reason = str(verdict["loser_reason"])
        else:
            verdict = None
            win1 = p1["total"] <= p2["total"]
            winner_reason, loser_reason = "lower rt+et", "slower rt+et"
        for _racer, _perf in ((a, p1), (b, p2)):
            _used = float(_perf.get("nitrous_used", 0.0) or 0.0)
            if _used > 0.0:
                _before = float(_racer.get("nitrous_remaining", 0.0) or 0.0)
                _racer["nitrous_remaining"] = round(max(0.0, _before - _used), 3)
        sc1_before = max(0, int(a.get("sc", 0)))
        sc2_before = max(0, int(b.get("sc", 0)))
        crowd = max(0, len(lobby_bots) - 2)   # other lobby bots as mock crowd
        sc = streetcred.sc_deltas(sc1_before, sc2_before, win1, bet=stake, crowd=crowd)
        sc1_after = max(0, sc1_before + int(sc["player_delta"]))
        sc2_after = max(0, sc2_before + int(sc["opponent_delta"]))
        if friendly:
            w1_after, w2_after = w1_before, w2_before
        else:
            w1_after = w1_before + stake if win1 else w1_before - stake
            w2_after = w2_before - stake if win1 else w2_before + stake
        a["sc"], a["wallet"] = sc1_after, w1_after
        b["sc"], b["wallet"] = sc2_after, w2_after
        traces = economy.race_traces(p1, p2, delay1, delay2)

        def side_sample(racer_perf: dict[str, float], dial: float | None, breakout: bool,
                        foul: bool, corrected: float | None, won: bool) -> dict[str, Any] | None:
            if dial is None:
                return None
            if won:
                outcome = "win"
            elif breakout:
                outcome = "breakout"
            elif foul:
                outcome = "red light"
            else:
                outcome = "slower dial-in total"
            return {"dial_in": float(dial), "breakout": bool(breakout), "foul": bool(foul),
                    "corrected_total": float(corrected), "outcome": outcome}

        sample1 = side_sample(p1, dial1, bool(verdict and verdict["breakout1"]),
                              bool(verdict and verdict["foul1"]), verdict and verdict["total1"], bool(win1))
        sample2 = side_sample(p2, dial2, bool(verdict and verdict["breakout2"]),
                              bool(verdict and verdict["foul2"]), verdict and verdict["total2"], not bool(win1))

        def snap(racer: dict[str, Any], perf: dict[str, float], sc0: int, sc1: int,
                 w0: int, w1: int, sample: dict[str, Any] | None, won: bool) -> dict[str, Any]:
            row = {
                "id": int(racer["id"]), "name": str(racer["name"]), "car_id": int(racer["car_id"]),
                "model": int(racer["model"]), "model_name": str(racer.get("model_name", "")),
                "color": str(racer.get("color", "")), "style": str(racer.get("style", "")),
                "style_label": str(racer.get("style_label", "")),
                "rt": float(perf["rt"]), "et": float(perf["et"]), "ts": float(perf["ts"]),
                "total": float(perf["total"]),
                "weight": float(racer.get("weight", 0.0)), "hp": float(racer.get("hp", 0.0)),
                "car_system": str(racer.get("car_system_name", "")),
                "sc_before": int(sc0), "sc_delta": int(sc1 - sc0), "sc_after": int(sc1),
                "wallet_before": int(w0), "wallet_delta": int(w1 - w0), "wallet_after": int(w1),
                "nitrous_used": round(float(perf.get("nitrous_used", 0.0) or 0.0), 2),
                "nitrous_left": round(float(racer.get("nitrous_remaining", 0.0) or 0.0), 2),
            }
            if sample is not None:
                row.update(sample)
            else:
                row.update({"dial_in": None, "breakout": False, "foul": False,
                            "corrected_total": None, "outcome": "win" if won else "loss"})
            return row

        winner, loser = (a, b) if win1 else (b, a)
        event: dict[str, Any] = {
            "seq": int(seq),
            "created_at": float(now),
            "mode": mode,
            "lobby": "Rivals Strip",
            "cycle": int(self.economy_cycle) + 1,
            "bet": int(stake),
            "stake": int(stake),
            "friendly": bool(friendly),
            "crowd": int(crowd),
            "winner_id": int(winner["id"]),
            "loser_id": int(loser["id"]),
            "win_side": 1 if win1 else 2,
            "winner_reason": winner_reason,
            "loser_reason": loser_reason,
            "sc_stake": int(sc["stake"]),
            "sample_ms": int(traces["sample_ms"]),
            "duration_ms": int(traces["duration_ms"]),
            "r1": snap(a, p1, sc1_before, sc1_after, w1_before, w1_after, sample1, bool(win1)),
            "r2": snap(b, p2, sc2_before, sc2_after, w2_before, w2_after, sample2, not bool(win1)),
            "trace": {"r1": traces["r1"], "r2": traces["r2"]},
        }
        self.bot_races.append(event)
        # Persistent bookkeeping: time slips for both cars, then W-L, streaks, recent
        # race feed (with those times) and both wallet legs.
        race_cycle = int(self.economy_cycle) + 1
        slip = ("Rivals Strip bracket vs %s (race #%d)" if bracket else "Rivals Strip vs %s (race #%d)")
        ledger.record_time(self.ledger, a, p1, now=float(now), cycle=race_cycle, source="rivals",
                           race_seq=int(seq), note=slip % (b["name"], int(seq)))
        ledger.record_time(self.ledger, b, p2, now=float(now), cycle=race_cycle, source="rivals",
                           race_seq=int(seq), note=slip % (a["name"], int(seq)))
        winner_perf, loser_perf = (p1, p2) if win1 else (p2, p1)
        ledger.record_bot_race(self.ledger, seq=int(seq), now=float(now), cycle=race_cycle,
                               winner=winner, loser=loser, stake=int(stake), sc_stake=int(sc["stake"]),
                               winner_perf=winner_perf, loser_perf=loser_perf, friendly=bool(friendly),
                               mode=mode)
        if bracket:
            mode_txt = ("in a %s bracket race (dials %.3f vs %.3f, %s)"
                        % ("friendly" if friendly else "$%d" % stake, float(dial1), float(dial2),
                           winner_reason))
            if friendly:
                log("bot race #%d: %s beat %s %s | rt/et %.3f/%.3f vs %.3f/%.3f | sc %d->%d vs %d->%d | wallets unchanged %d/%d"
                    % (seq, winner["name"], loser["name"], mode_txt, p1["rt"], p1["et"], p2["rt"], p2["et"],
                       sc1_before, sc1_after, sc2_before, sc2_after, w1_after, w2_after))
            else:
                log("bot race #%d: %s beat %s %s | rt/et %.3f/%.3f vs %.3f/%.3f | sc %d->%d vs %d->%d | wallets %d->%d vs %d->%d"
                    % (seq, winner["name"], loser["name"], mode_txt, p1["rt"], p1["et"], p2["rt"], p2["et"],
                       sc1_before, sc1_after, sc2_before, sc2_after,
                       w1_before, w1_after, w2_before, w2_after))
        elif friendly:
            log("bot race #%d: %s beat %s in a friendly race | rt/et %.3f/%.3f vs %.3f/%.3f | sc %d->%d vs %d->%d | wallets unchanged %d/%d"
                % (seq, winner["name"], loser["name"], p1["rt"], p1["et"], p2["rt"], p2["et"],
                   sc1_before, sc1_after, sc2_before, sc2_after, w1_after, w2_after))
        else:
            log("bot race #%d: %s beat %s for $%d | rt/et %.3f/%.3f vs %.3f/%.3f | sc %d->%d vs %d->%d | wallets %d->%d vs %d->%d"
                % (seq, winner["name"], loser["name"], stake, p1["rt"], p1["et"], p2["rt"], p2["et"],
                   sc1_before, sc1_after, sc2_before, sc2_after,
                   w1_before, w1_after, w2_before, w2_after))
        # Milestone 49: the booked race is now on track. Both racers stay marked as
        # racing (out of the pending Next Match rows, and they cannot accept a human
        # challenge) until its playback window is over; move them to the back of the
        # queue order and rebook the remaining free queued bots (one race per bot).
        until = float(now) + float(traces["duration_ms"]) / 1000.0 + 1.0
        pair_ids = (int(a["id"]), int(b["id"]))
        for _rid in pair_ids:
            self.rivals_racing[_rid] = {"seq": int(seq), "until": until}
        self.rivals_queue_ids = [int(x) for x in self.rivals_queue_ids if int(x) not in pair_ids] + list(pair_ids)
        self._regenerate_rivals_bookings_locked(force=True)
        return event

    def bot_race_event(self, after: int | None = None) -> dict[str, Any]:
        """Latest bot-race event newer than sequence `after` (None for baseline query).

        The game mock polls this to host every bot-vs-bot PvP race in the game's
        Rivals Strip room, with or without a spectator. Calling with after=None
        returns only the current sequence (baseline). With ``after=N`` the reply
        carries ``events``: every retained event with ``seq > N`` in order (plus
        ``event`` = the latest one for older callers), so the Rivals race director
        never misses a race between polls. Old events stay in memory (deque max 32).
        """
        self.tick()
        cutoff: int | None = None
        if after is not None:
            cutoff = int(after)
            if cutoff < 0:
                raise ValueError("after must be >= 0")
        with self.lock:
            seq = int(self.bot_race_seq)
            event: dict[str, Any] | None = None
            events: list[dict[str, Any]] = []
            if cutoff is not None:
                events = [item for item in self.bot_races if int(item.get("seq", 0)) > cutoff]
                events.sort(key=lambda item: int(item.get("seq", 0)))
                event = events[-1] if events else None
            return {"ok": True, "seq": seq, "event": event, "events": events}

    def upcoming_bot_races(self, limit: int = 4) -> dict[str, Any]:
        """The pending booked bot races shown in the lobby's Next Match queue.

        Milestone 49 queue rule: every free queued bot is booked into exactly ONE
        pending race (a fixed pair, one mode -- heads-up or bracket dial-in -- and
        its friendly/cash stake plan), so a bot is never queued for two races or
        for both modes. Bots racing right now are left out until their race is
        over, and idle spectators are never booked. The rows are those real
        bookings in order: the first row is the race that settles in the next
        slot (a booked cash race whose stake either wallet cannot cover is
        skipped when its slot comes and the bookings are rolled anew). Calling
        this never changes wallets, SC or save state; like every reader it may
        settle a race that is already due.
        """
        limit = max(1, min(12, int(limit)))
        self.tick()
        with self.lock:
            self._sync_rivals_queue_locked()
            lobby = self._rivals_lobby_racers_locked()
            queued_set = set(self.rivals_queue_ids)
            queued = [r for r in lobby if int(r["id"]) in queued_set]
            spectators = [r for r in lobby if int(r["id"]) not in queued_set]
            cycle = int(self.economy_cycle) + 1
            races: list[dict[str, Any]] = []
            for idx, booking in enumerate(self.rivals_booked[:limit]):
                ra = self.by_id.get(int(booking.get("r1", 0) or 0))
                rb = self.by_id.get(int(booking.get("r2", 0) or 0))
                if ra is None or rb is None:
                    continue
                bracket = str(booking.get("mode")) == "bracket"

                def preview(r: dict[str, Any], dial: float | None) -> dict[str, Any]:
                    return {
                        "id": int(r["id"]), "name": str(r["name"]),
                        "car_id": int(r["car_id"]), "model": int(r.get("model", 0)),
                        "model_name": str(r.get("model_name", "")),
                        "color": str(r.get("color", "")), "style": str(r.get("style", "")),
                        "dial_in": float(dial) if dial is not None else None,
                    }

                dial1 = round(float(ra.get("bt") or 0.0) or 0.0, 3) if bracket else None
                dial2 = round(float(rb.get("bt") or 0.0) or 0.0, 3) if bracket else None
                stake = max(0, int(booking.get("stake", 0) or 0))
                races.append({"seq": int(self.bot_race_seq) + 1 + idx,
                              "stake": int(stake), "bet": int(stake),
                              "friendly": bool(booking.get("friendly", False)),
                              "mode": "bracket" if bracket else "heads_up",
                              "r1": preview(ra, dial1), "r2": preview(rb, dial2)})
            return {
                "ok": True,
                "seq": int(self.bot_race_seq),
                "cycle": cycle,
                "lobby_ids": [int(r["id"]) for r in lobby],
                "queued_ids": [int(r["id"]) for r in queued],
                "racing_ids": sorted(int(x) for x in self.rivals_racing),
                "spectator_ids": [int(r["id"]) for r in spectators],
                "races": races,
            }

    def summary(self, advance: bool = True) -> dict[str, Any]:
        if advance:
            self.tick()
        now = float(self._now())
        with self.lock:
            self._sync_rivals_queue_locked()
            queue_set = set(self.rivals_queue_ids)
            lobby = self._rivals_lobby_racers_locked()
            out: dict[str, Any] = {
                "ok": True,
                "service": "nitto-player-sim",
                "racers": len(self.racers),
                "players": len(self.racers),
                "tournament_racers": sum(1 for r in self.racers if r.get("tournament", True)),
                "tournaments": len(self.tournaments),
                "enabled": [tid for tid, cfg in sorted(self.tournaments.items()) if cfg.get("enabled")],
                "economy_cycle": int(self.economy_cycle),
                "economy_cycle_seconds": economy.ECONOMY_CYCLE_SECONDS,
                "bot_car_price": int(self.car_price),
                "bot_parts_enabled": bool(self.buy_parts),
                "bot_parts_catalog_parts": len((self.parts_catalog or {}).get("parts") or {}),
                "bot_race_seq": int(self.bot_race_seq),
                "bot_race_gap_seconds": [economy.BOT_RACE_MIN_GAP_SECONDS, economy.BOT_RACE_MAX_GAP_SECONDS],
                "bot_race_bracket_chance": float(economy.BOT_RACE_BRACKET_CHANCE),
                "bot_race_stakes": dict(economy.STYLE_STAKES),
                "bot_race_held": bool(self._bot_holds_active_locked(now)),
                "current_cycle": int(self.economy_cycle) + 1,
                "rivals_lobby_ids": [int(r["id"]) for r in lobby],
                "rivals_queued_ids": [int(r["id"]) for r in lobby if int(r["id"]) in queue_set],
                "rivals_racing_ids": sorted(int(x) for x in self.rivals_racing),
                "rivals_pending": [
                    {"seq": int(self.bot_race_seq) + 1 + idx, "r1": int(b["r1"]), "r2": int(b["r2"]),
                     "mode": str(b["mode"]), "friendly": bool(b["friendly"]), "stake": int(b["stake"])}
                    for idx, b in enumerate(self.rivals_booked)],
                "rivals_spectator_ids": [int(r["id"]) for r in lobby if int(r["id"]) not in queue_set],
                "rivals_released_ids": sorted(int(rid) for rid in self.extra_lobby
                                             if int(self.tournament_cycle) == int(self.economy_cycle) + 1),
                "tournament_round_seconds": economy.ECONOMY_CYCLE_SECONDS / 5.0,
                "tournament_running_ids": (sorted(int(rid) for rid, run in self.tournament_runs.items()
                                                  if not run.get("finished"))
                                           if int(self.tournament_cycle) == int(self.economy_cycle) + 1 else []),
                "team_race_plan": copy.deepcopy(self.team_race),
                "team_race_ids": list((self.team_race or {}).get("racer_ids") or []),
                "ledger_started_at": float(self.ledger.get("started_at", 0) or 0),
                "rent_next_at": float(self.ledger.get("rent_next_at", 0) or 0),
                "bots_with_home": sum(1 for r in self.racers
                                      if int(r.get("location_id", ledger.START_LOCATION_ID)) != ledger.START_LOCATION_ID),
            }
            if self.economy_at > 0:
                remaining = self.economy_at + economy.ECONOMY_CYCLE_SECONDS - now
                out["next_economy_in"] = max(0, int(round(remaining)))
            if self.bot_race_at > 0:
                out["next_bot_race_in"] = max(0, int(round(self.bot_race_at - now)))
            return out

    def dashboard(self) -> dict[str, Any]:
        """Dashboard snapshot: per-bot ledger, homes, cars, W-L records and live feeds.

        Advances the sim first (exactly like /health does), so a poll can settle a due
        bot race, economy cycle or rent charge when no hold is active.
        """
        self.tick()
        now = float(self._now())
        with self.lock:
            meta = self.summary(advance=False)
            meta["bot_car_price"] = int(self.car_price)
            meta["bot_car_name"] = str(self.car_name)
            meta["bot_parts_enabled"] = bool(self.buy_parts)
            snap = ledger.snapshot(self.ledger, self.racers, self.locations, sim_meta=meta,
                                   generated_at=now, source="live",
                                   activity_lookup=lambda racer, _cycle: self._activity_of_locked(racer))
            snap["sim_online"] = True
            for view_row in snap.get("racers") or []:
                rid = int(view_row.get("id") or 0)
                rr = self.by_id.get(rid)
                if rr is not None:
                    view_row["tournament_run"] = self._tournament_view_locked(rr)
                    view_row["planned_activity"] = self._planned_activity_of_locked(rr)
                    view_row["released_from_tournament"] = bool(
                        int(self.tournament_cycle) == int(self.economy_cycle) + 1 and rid in self.extra_lobby)
            return snap

    # --- in-game teams (Milestone 31, mock state) ---------------------------

    def _team_views_locked(self) -> list[dict[str, Any]]:
        block = self.ledger.get("teams")
        if not isinstance(block, dict) or not isinstance(block.get("teams"), dict):
            block = teams.seed(self.racers, float(self._now()))
            self.ledger["teams"] = block
        return teams.views(block, self.racers)

    def team_views(self) -> list[dict[str, Any]]:
        """All in-game teams with resolved rosters, applications and funds history."""
        self.tick()
        with self.lock:
            return self._team_views_locked()

    def _credit_bot_team_funds_locked(self, rid: int, amount: int, now: float, team_name: str, note: str = "") -> None:
        if amount <= 0:
            return
        racer = self.by_id.get(int(rid))
        if racer is None:
            return
        racer["wallet"] = int(racer.get("wallet", 0) or 0) + int(amount)
        ledger.record(self.ledger, int(rid), "team_disburse", int(amount), now,
                      cycle=int(self.economy_cycle) + 1,
                      note=note or ("Team funds from %s" % (team_name or "team")))

    def team_action(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Apply one team action to the persistent registry (mock; called by the mock server).

        Returns ``{"ok": bool, "code": int, ...}``; the code values are the ones the
        stock client's callbacks understand.
        """
        p = dict(payload or {})
        act = str(action or "").strip().lower()
        now = float(self._now())
        with self.lock:
            block = self.ledger.get("teams")
            if not isinstance(block, dict) or not isinstance(block.get("teams"), dict):
                block = teams.seed(self.racers, now)
                self.ledger["teams"] = block
            code = 0
            extra: dict[str, Any] = {}
            changed = False
            if act == "create":
                code, extra = teams.create_team(block, self.racers, p.get("name"), p.get("aid"),
                                                creator_name=str(p.get("creator_name") or ""),
                                                kind=str(p.get("kind") or "human"), now=now,
                                                creator_sc=p.get("creator_sc"))
            elif act == "apply":
                code, extra = teams.add_application(block, int(p.get("tid") or 0), p.get("aid"),
                                                   name=str(p.get("name") or ""), kind=str(p.get("kind") or "human"),
                                                   comment=str(p.get("comment") or ""), now=now,
                                                   sc=int(p.get("sc") or 0))
            elif act == "respond":
                code, extra = teams.respond_application(block, self.racers, p.get("tid"), p.get("applicant"),
                                                        bool(p.get("accept")), actor=p.get("actor"), now=now)
            elif act == "accept":
                code, extra = teams.accept_application(block, self.racers, p.get("tid"), p.get("aid"),
                                                       name=str(p.get("name") or ""), now=now)
            elif act == "delete_application":
                code = teams.delete_application(block, p.get("tid"), p.get("aid"))
            elif act == "role":
                code, extra = teams.change_role(block, p.get("tid"), p.get("actor"), p.get("target"),
                                                p.get("role"), p.get("max_bet", -1), now=now)
            elif act == "max_bet":
                code, extra = teams.update_max_bet(block, p.get("tid"), p.get("actor"), p.get("target"),
                                                   p.get("max_bet"))
            elif act == "kick":
                code, extra = teams.kick_member(block, p.get("tid"), p.get("actor"), p.get("target"), now=now)
            elif act == "quit":
                code, extra = teams.quit_team(block, p.get("tid"), p.get("aid"), now=now)
            elif act == "stepdown":
                code, extra = teams.step_down(block, p.get("tid"), p.get("aid"), now=now)
            elif act == "comment":
                code = teams.set_comment(block, p.get("tid"), p.get("actor"), p.get("text"))
            elif act == "color":
                code = teams.set_color(block, p.get("tid"), p.get("actor"), p.get("bg"))
            elif act == "deposit":
                code, extra = teams.deposit(block, p.get("tid"), p.get("aid"), p.get("amount"), now=now,
                                            actor_name=str(p.get("actor_name") or ""), actor_sc=p.get("actor_sc"))
            elif act == "withdraw":
                code, extra = teams.withdraw(block, p.get("tid"), p.get("aid"), p.get("amount"), now=now)
            elif act == "disburse":
                code, extra = teams.disburse(block, p.get("tid"), p.get("actor"), p.get("target"),
                                             p.get("amount"), now=now)
            elif act == "chat":
                code, extra = teams.team_chat_post(block, self.racers, p.get("tid"), p.get("aid"),
                                                   p.get("text"), now=now, name=str(p.get("name") or ""))
            elif act == "election_start":
                code, extra = teams.start_election(block, p.get("tid"), p.get("actor"), now=now,
                                                   seconds=p.get("seconds"))
            elif act == "election_vote":
                code, extra = teams.election_vote(block, p.get("tid"), p.get("actor"), p.get("candidate"), now=now)
            elif act == "rivals_race":
                code, extra = teams.start_team_rivals(block, self.racers, p.get("team1"), p.get("team2"),
                                                      now=now, mode=str(p.get("mode") or "heads_up"),
                                                      seed=p.get("seed"), cycle=int(self.economy_cycle) + 1)
            elif act == "avatar_check":
                code = teams.avatar_upload_allowed(block, p.get("tid"), p.get("actor"))
            elif act == "set_avatar":
                allowed = teams.avatar_upload_allowed(block, p.get("tid"), p.get("actor"))
                data: bytes | None = None
                raw_b64 = p.get("data_b64")
                if isinstance(raw_b64, str) and raw_b64:
                    try:
                        data = base64.b64decode(raw_b64, validate=True)
                    except Exception:
                        data = None
                if allowed != 1:
                    code = allowed
                elif data is None:
                    code = -2
                else:
                    vcode, _vmsg = teams.validate_avatar_image(data)
                    if vcode == -1:
                        code = -2
                    elif vcode == -2:
                        code = -3
                    else:
                        try:
                            tid_i = int(p.get("tid") or 0)
                            self.team_avatar_dir.mkdir(parents=True, exist_ok=True)
                            path = self.team_avatar_dir / f"{tid_i}.jpg"
                            tmp = path.with_name(path.name + f".tmp{os.getpid()}")
                            tmp.write_bytes(data)
                            os.replace(tmp, path)
                            code, extra = teams.mark_avatar_uploaded(block, tid_i, p.get("actor"), now)
                            extra["bytes"] = len(data)
                        except Exception as exc:
                            code, extra = -4, {"error": "avatar write failed: %s" % (type(exc).__name__,)}
            else:
                return {"ok": False, "code": 0, "error": "unknown team action", "action": act}
            if act in ("election_vote", "election_start"):
                closed_now = teams.advance_elections(block, self.racers, now)
                if closed_now:
                    extra["elections_closed"] = closed_now
            if code == 1 and act != "avatar_check":
                changed = True
                if act == "disburse" and extra.get("credit_kind") == "bot":
                    try:
                        tid = int(p.get("tid") or 0)
                        team = (block.get("teams") or {}).get(str(tid)) or {}
                        self._credit_bot_team_funds_locked(int(extra.get("credit_aid") or 0),
                                                           int(extra.get("credit_amount") or 0), now,
                                                           str(team.get("name") or ""))
                        extra["bot_credited"] = int(extra.get("credit_amount") or 0)
                    except (TypeError, ValueError):
                        pass
            out = {"ok": code == 1, "code": int(code), "action": act}
            out.update(extra)
        if changed:
            self._save("team " + act)
        return out

    def team_play(self) -> dict[str, Any]:
        """Team play snapshot: chat rooms, elections, Team Rivals races, badges and news."""
        self.tick()
        with self.lock:
            return teams.play_summary(self.ledger.get("teams"), self.racers, float(self._now()))

    def team_avatar_bytes(self, tid: Any) -> bytes | None:
        """Stored custom JPEG crest for a team, or None when the team uses a bundled/default crest."""
        try:
            tid_i = int(tid)
        except (TypeError, ValueError):
            return None
        if tid_i <= 0:
            return None
        try:
            return (self.team_avatar_dir / f"{tid_i}.jpg").read_bytes()
        except OSError:
            return None

    def _team_fields_locked(self, rid: Any) -> dict[str, Any]:
        team, member = teams.member_of(self.ledger.get("teams") or teams.blank_block(), rid)
        if team is None or member is None:
            return {"team_id": 0, "team_name": "", "team_role": 0}
        return {"team_id": int(team["id"]), "team_name": str(team["name"]), "team_role": int(member.get("tr", 0))}

    def _with_activity_locked(self, racer: dict[str, Any]) -> dict[str, Any]:
        cycle = int(self.economy_cycle) + 1
        rid = int(racer["id"])
        planned = self._planned_activity_of_locked(racer)
        in_extra = int(self.tournament_cycle) == cycle and rid in self.extra_lobby
        activity = "rivals" if in_extra else planned
        p = dict(racer)
        p["activity"] = activity
        p["planned_activity"] = planned
        p["in_lobby"] = activity == "rivals"
        p["in_team_race"] = activity == "team_race"
        p["released_from_tournament"] = bool(in_extra)
        run_view = self._tournament_view_locked(racer)
        p["tournament_run"] = run_view
        p["locked_in"] = bool(run_view and run_view.get("locked_in"))
        p["locked_until"] = (run_view.get("locked_until") if run_view else None)
        p["cycle"] = cycle
        p.update(self._team_fields_locked(rid))
        return p

    def players(self) -> list[dict[str, Any]]:
        self.tick()
        with self.lock:
            return [self._with_activity_locked(r) for r in self.racers]

    def player(self, racer_id: int) -> dict[str, Any] | None:
        self.tick()
        with self.lock:
            r = self.by_id.get(int(racer_id))
            return self._with_activity_locked(r) if r is not None else None

    def player_by_car(self, car_id: int) -> dict[str, Any] | None:
        self.tick()
        with self.lock:
            r = self.by_car.get(int(car_id))
            return self._with_activity_locked(r) if r is not None else None

    def rivals_players(self) -> list[dict[str, Any]]:
        """The simulated players currently in the Rivals Strip lobby.

        Only Strip regulars whose activity for the current 6-minute cycle is
        'rivals' (the style-weighted roll) appear here; bots assigned to a
        tournament bracket for the cycle are absent from the lobby. Their stats,
        cars, names, wallets and styles remain mock placeholders. Kept separate
        from /players so lobby membership stays independent of the tournament
        roster.
        """
        self.tick()
        with self.lock:
            self._sync_rivals_queue_locked()
            queued = set(self.rivals_queue_ids)
            racing = self.rivals_racing
            out = []
            cycle = int(self.economy_cycle) + 1
            for r in self._rivals_lobby_racers_locked(cycle):
                p = dict(r)
                rid = int(r["id"])
                p["lobby"] = "Rivals Strip"
                p["activity"] = "rivals"
                p["in_lobby"] = True
                p["in_queue"] = rid in queued
                # Milestone 49: a racing bot is committed to the race on track; a
                # queued bot is committed to its one booked pending race. Only an
                # idle spectator (not queued, not racing) can accept a human challenge.
                p["racing"] = rid in racing
                if p["racing"]:
                    p["racing_seq"] = int(racing[rid].get("seq", 0) or 0)
                p["spectating"] = (not p["in_queue"]) and (not p["racing"])
                p["released_from_tournament"] = bool(int(self.tournament_cycle) == cycle and rid in self.extra_lobby)
                if p["released_from_tournament"]:
                    p["tournament_run"] = self._tournament_view_locked(r)
                p["cycle"] = cycle
                p.update(self._team_fields_locked(r.get("id")))
                out.append(p)
            return out

    def tournaments_map(self) -> dict[int, dict[str, Any]]:
        with self.lock:
            return {tid: dict(tc) for tid, tc in self.tournaments.items()}

    def tournament(self, ctid: int) -> dict[str, Any] | None:
        with self.lock:
            tc = self.tournaments.get(int(ctid))
            return dict(tc) if tc is not None else None

    def ct_racer(self, ctid: int, racer_id: int) -> dict[str, Any] | None:
        """A simulated racer's event-difficulty-scaled opponent profile/trace for ctrt."""
        self.tick()
        with self.lock:
            racer = self.by_id.get(int(racer_id))
            if racer is None:
                return None
            cfg = self.tournaments.get(int(ctid)) or tournamentsim.DEFAULT_EVENTS.get(int(ctid))
            if cfg is None:
                return None
            scaled = tournamentsim.scale_stats(racer, cfg.get("difficulty"))
            out = dict(racer)
            out.update({
                "rt": scaled["rt"], "et": scaled["et"], "bt": scaled["bt"], "ts": scaled["ts"],
                "et_offset": scaled["et_offset"], "total": scaled["total"],
                "pp": _ct_trace(float(scaled["rt"]), float(scaled["et"])),
                "ctid": int(ctid), "difficulty": int(scaled["difficulty"]),
                "event_name": str(cfg.get("name", "Tournament")),
            })
            return out

    def match(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Score a player's run against a simulated opponent.

        mode="bracket" (default): lower (rt + et - dial-in) wins; a breakout or red light
        loses; ties go against the player. Any other mode (heads_up / pink_slips / fun):
        lower raw (rt + et) wins, with only a red light losing. Raises ValueError for bad
        input and LookupError for an unknown player.
        """
        if not isinstance(payload, dict):
            raise ValueError("expected a JSON object")
        mode = str(payload.get("mode", "bracket")).strip().lower()
        heads_up = mode not in ("bracket", "handicap", "handicapped")
        try:
            rid = int(payload["opponent_id"])
            bt_player = 0.0 if heads_up else float(payload["player_bt"])
            rt = float(payload["player_rt"])
            et = float(payload["player_et"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("opponent_id, player_rt and player_et (plus player_bt for bracket) are required numbers") from exc
        if (not (math.isfinite(bt_player) and math.isfinite(rt) and math.isfinite(et))
                or (not heads_up and (bt_player <= 0 or bt_player > 60))
                or et <= 0 or et > 120 or rt < -10 or rt > 60):
            raise ValueError("race telemetry out of range")
        self.tick()
        sc_changed = False
        wallet_changed = False
        cars_changed = False
        queue_changed = False
        nitrous_changed = False
        nitrous_used = 0.0
        with self.lock:
            racer = self.by_id.get(rid)
            if racer is None:
                raise LookupError(f"unknown simulated player {rid}")
            ctid_raw = payload.get("ctid")
            ctid = None if ctid_raw in (None, "") else int(ctid_raw)
            if ctid is not None:
                # 24/7 tournament race: opponents use the event's difficulty-scaled stats.
                cfg = self.tournaments.get(ctid) or tournamentsim.DEFAULT_EVENTS.get(ctid)
                diff = cfg.get("difficulty") if cfg else tournamentsim.AMATEUR_DIFFICULTY
                scaled = tournamentsim.scale_stats(racer, diff)
                opp_rt, opp_et, opp_bt = scaled["rt"], scaled["et"], scaled["bt"]
            else:
                opp_rt, opp_et, opp_bt = racer["rt"], racer["et"], racer["bt"]
            opp_ts_adj = float(racer.get("ts", 0.0) or 0.0)
            if heads_up and ctid is None:
                # A bot with a filled nitrous kit sprays on a heads-up pass: its ET/TS
                # improves and the pass burns tank fuel (bracket dial-in totals ignore power).
                adj = economy.nitrous_adjusted(racer, opp_et, opp_ts_adj)
                if adj["active"]:
                    opp_et = float(adj["et"])
                    opp_ts_adj = float(adj["ts"])
                    nitrous_used = float(adj["used"])
            if heads_up:
                opp_total = opp_rt + opp_et
            else:
                opp_total = opp_rt + opp_et - opp_bt
            opp_id, opp_name = racer["id"], racer["name"]
            if heads_up:
                player_total = rt + et
                breakout = False
                foul = rt < 0
                win = (not foul) and (player_total < opp_total)
                reason = "foul/red light" if foul else ("win" if win else "slower elapsed time")
            else:
                player_total = rt + et - bt_player
                breakout = et < bt_player - 1e-9
                foul = rt < 0
                win = (not breakout) and (not foul) and (player_total < opp_total)
                reason = ("breakout" if breakout else "foul/red light" if foul else
                          "win" if win else "slower dial-in total")
            if nitrous_used > 0.0:
                before_n = float(racer.get("nitrous_remaining", 0.0) or 0.0)
                after_n = round(max(0.0, before_n - nitrous_used), 3)
                racer["nitrous_remaining"] = after_n
                nitrous_changed = after_n != before_n
            result: dict[str, Any] = {
                "ok": True, "win": win, "reason": reason, "mode": "heads_up" if heads_up else "bracket",
                "player_total": round(player_total, 6), "opponent_total": round(opp_total, 6),
                "opponent_id": opp_id, "opponent_name": opp_name,
                "opponent_et": round(float(opp_et), 3), "opponent_ts": round(float(opp_ts_adj), 2),
            }
            if nitrous_used > 0.0:
                result["opponent_nitrous_used"] = round(nitrous_used, 3)
                result["opponent_nitrous_left"] = round(float(racer.get("nitrous_remaining", 0.0) or 0.0), 3)
            # Street Credit is scored only when the caller asks for it (Rivals races).
            # Tournament /match calls omit these fields so the simulated racer's SC
            # and the player's SC are untouched, matching the 24/7 tournament reports.
            if payload.get("street_cred"):
                # Same symmetric Elo rule for every racer: `player_sc` is the caller's
                # racer, `racer["sc"]` is this simulated racer. No player-type bias.
                player_sc = max(0, int(payload.get("player_sc", 0)))
                bet = float(payload.get("bet", 0.0))
                crowd = int(payload.get("crowd", 0))
                opp_sc_before = max(0, int(racer.get("sc", 0)))
                sc = streetcred.sc_deltas(player_sc, opp_sc_before, win, bet=bet, crowd=crowd)
                racer["sc"] = max(0, opp_sc_before + int(sc["opponent_delta"]))
                sc_changed = int(racer["sc"]) != opp_sc_before
                result.update({
                    "street_cred": True,
                    "sc_stake": sc["stake"],
                    "sc_k": sc["k"],
                    "sc_expected_player": sc["expected_player"],
                    "sc_bet_mult": sc["bet_mult"],
                    "sc_crowd_mult": sc["crowd_mult"],
                    "player_sc_before": sc["player_before"],
                    "player_sc_delta": sc["player_delta"],
                    "player_sc_after": sc["player_after"],
                    "opponent_sc_before": sc["opponent_before"],
                    "opponent_sc_delta": sc["opponent_delta"],
                    "opponent_sc_after": sc["opponent_after"],
                    "player_level": sc["player_level"],
                    "opponent_level": sc["opponent_level"],
                })
                # A Rivals money wager settles against the simulated racer's wallet too:
                # the winner collects the stake, the loser pays it (never below $0).
                if bet > 0:
                    amount = int(round(bet))
                    wallet_before = max(0, int(racer.get("wallet", 0)))
                    wallet_after = max(0, wallet_before - amount) if win else wallet_before + amount
                    racer["wallet"] = wallet_after
                    wallet_changed = wallet_after != wallet_before
                    if wallet_changed:
                        # Money moves through the ledger, but W-L stays bot-vs-bot only
                        # (user choice): a race against a human books cash, not a record.
                        delta = int(wallet_after - wallet_before)
                        if win:
                            kind, note = "human_race_loss", "Lost $%d to a human racer at Rivals Strip" % -delta
                        else:
                            kind, note = "human_race_win", "Won $%d from a human racer at Rivals Strip" % delta
                        ledger.record(self.ledger, int(racer["id"]), kind, delta, float(self._now()),
                                      cycle=int(self.economy_cycle) + 1, note=note)
                    result.update({
                        "opponent_wallet_before": wallet_before,
                        "opponent_wallet_delta": wallet_after - wallet_before,
                        "opponent_wallet_after": wallet_after,
                    })
                # Pink slips: the loser gives up one car, but the sim racer never drops
                # below its one identity race car. A bot with only that car should have
                # been refused at challenge time (Rivals checks cars_owned >= 2).
                if bet == -1:
                    cars_before = max(1, int(racer.get("cars_owned", 1)))
                    cars_after = max(1, cars_before - 1) if win else cars_before + 1
                    racer["cars_owned"] = cars_after
                    if cars_after < cars_before:
                        # The bot keeps its main race car; one spare leaves the garage.
                        garage.trim_spares(racer, cars_after - 1)
                    elif cars_after > cars_before:
                        # Bot wins the human's raced car: add its real mock model/colour
                        # when the caller supplied it, otherwise a deterministic spare.
                        garage.trim_spares(racer, cars_before - 1)
                        human_car = payload.get("player_car")
                        if isinstance(human_car, dict):
                            garage.add_spare(racer, human_car.get("model"), human_car.get("color"),
                                             self.dealer_models, name=human_car.get("name"))
                        garage.fill_spares(racer, self.dealer_models, target=cars_after - 1)
                        garage.trim_spares(racer, cars_after - 1)
                    cars_changed = cars_after != cars_before
                    result.update({
                        "opponent_cars_before": cars_before,
                        "opponent_cars_delta": cars_after - cars_before,
                        "opponent_cars_after": cars_after,
                    })
            if payload.get("rivals_queue_after"):
                # A human Rivals race: a spectating lobby bot is added to the
                # race queue afterwards (an already queued bot stays put).
                self._sync_rivals_queue_locked()
                if self._rivals_queue_promote_locked(rid):
                    queue_changed = True
                result["rivals_in_queue"] = rid in self.rivals_queue_ids
                result["rivals_queue_ids"] = [int(x) for x in self.rivals_queue_ids]
        if sc_changed or wallet_changed or cars_changed or queue_changed or nitrous_changed:
            self._save("match " + str(opp_id))
        return result


class PlayerSimHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: N802
        log("HTTP-RAW", fmt % args)

    def _send_json(self, status: int, obj: Any) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception as exc:
            raise ValueError(f"bad json: {exc}") from exc
        if not isinstance(payload, dict):
            raise ValueError("expected a JSON object")
        return payload

    @staticmethod
    def _segments(path: str) -> list[str]:
        return [urllib.parse.unquote(s) for s in urllib.parse.urlsplit(path).path.strip("/").split("/") if s]

    def do_GET(self) -> None:  # noqa: N802
        sim: PlayerSim = self.server.sim  # type: ignore[attr-defined]
        split = urllib.parse.urlsplit(self.path)
        segs = self._segments(self.path)
        try:
            if not segs or segs == ["health"]:
                self._send_json(200, sim.summary())
                return
            if segs == ["players"]:
                qs = urllib.parse.parse_qs(split.query)
                if "car_id" in qs:
                    p = sim.player_by_car(int(qs["car_id"][0]))
                    if p is None:
                        self._send_json(404, {"ok": False, "error": "simulated player not found"})
                    else:
                        self._send_json(200, {"ok": True, "player": p})
                else:
                    self._send_json(200, {"ok": True, "players": sim.players()})
                return
            if len(segs) == 2 and segs[0] == "players":
                p = sim.player(int(segs[1]))
                if p is None:
                    self._send_json(404, {"ok": False, "error": "simulated player not found"})
                else:
                    self._send_json(200, {"ok": True, "player": p})
                return
            if segs == ["usedcars"]:
                qs = urllib.parse.parse_qs(split.query)
                try:
                    model = int(qs["model"][0]) if "model" in qs else 0
                    engine = int(qs["engine"][0]) if "engine" in qs else 0
                    page = int(qs["page"][0]) if "page" in qs else 1
                    self._send_json(200, sim.usedcar_browse(model, engine, page))
                except (TypeError, ValueError):
                    self._send_json(400, {"ok": False, "error": "bad used-car filter"})
                return
            if len(segs) == 3 and segs[0] == "usedcars" and segs[1] == "listing":
                rec = sim.usedcar_get(int(segs[2]))
                if rec is None:
                    self._send_json(404, {"ok": False, "error": "listing not found"})
                else:
                    self._send_json(200, {"ok": True, "listing": rec})
                return
            if len(segs) == 3 and segs[0] == "usedcars" and segs[1] == "car":
                xml = sim.usedcar_car_xml(int(segs[2]))
                if not xml:
                    self._send_json(404, {"ok": False, "error": "listing car not found"})
                else:
                    self._send_json(200, {"ok": True, "car_xml": xml})
                return
            if segs == ["usedcars", "history"]:
                qs = urllib.parse.parse_qs(split.query)
                kind = (qs.get("seller_kind") or [""])[0]
                sid = (qs.get("seller_id") or [""])[0]
                self._send_json(200, {"ok": True, "listings": sim.usedcar_history(kind, sid)})
                return
            if segs == ["usedcars", "trades"]:
                qs = urllib.parse.parse_qs(split.query)
                aid = (qs.get("account") or [""])[0]
                self._send_json(200, {"ok": True, "trades": sim.usedcar_trades_for_account(aid)})
                return
            if segs == ["usedcars", "trades", "outgoing"]:
                qs = urllib.parse.parse_qs(split.query)
                aid = (qs.get("account") or [""])[0]
                self._send_json(200, {"ok": True, "trades": sim.usedcar_trade_outgoing(aid)})
                return
            if segs == ["usedcars", "trades", "pending"]:
                qs = urllib.parse.parse_qs(split.query)
                lid = int((qs.get("listing_id") or ["0"])[0])
                aid = (qs.get("account") or [""])[0]
                self._send_json(200, {"ok": True, "trades": sim.usedcar_trade_pending(lid, aid)})
                return
            if segs == ["usedcars", "trades", "find"]:
                qs = urllib.parse.parse_qs(split.query)
                oid = int((qs.get("offer_listing_id") or ["0"])[0])
                tid = int((qs.get("target_listing_id") or ["0"])[0])
                pending_only = (qs.get("pending_only") or ["1"])[0] not in ("0", "false", "False")
                tr = sim.usedcar_trade_find(oid, tid, pending_only)
                self._send_json(200, {"ok": True, "trade": tr})
                return
            if segs == ["rivals", "players"]:
                self._send_json(200, {"ok": True, "players": sim.rivals_players()})
                return
            if segs == ["dashboard"]:
                self._send_json(200, sim.dashboard())
                return
            if segs == ["teams"]:
                self._send_json(200, {"ok": True, "teams": sim.team_views()})
                return
            if segs == ["teams", "play"]:
                self._send_json(200, sim.team_play())
                return
            if len(segs) == 3 and segs[0] == "teams" and segs[2] in ("avatar", "avatar.jpg"):
                try:
                    tid = int(segs[1])
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "bad team id"})
                    return
                avatar = sim.team_avatar_bytes(tid)
                if avatar is None:
                    self._send_json(404, {"ok": False, "error": "no custom team avatar"})
                else:
                    self._send_bytes(200, avatar, "image/jpeg")
                return
            if len(segs) == 2 and segs[0] == "teams":
                try:
                    tid = int(segs[1])
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "bad team id"})
                    return
                team = next((t for t in sim.team_views() if int(t.get("id", 0)) == tid), None)
                if team is None:
                    self._send_json(404, {"ok": False, "error": "team not found"})
                else:
                    self._send_json(200, {"ok": True, "team": team})
                return
            if segs == ["rivals", "bot-race"]:
                qs = urllib.parse.parse_qs(split.query)
                after = int(qs["after"][0]) if "after" in qs else None
                if after is not None and after < 0:
                    raise ValueError("negative after")
                self._send_json(200, sim.bot_race_event(after))
                return
            if segs == ["rivals", "upcoming"]:
                qs = urllib.parse.parse_qs(split.query)
                try:
                    limit = int(qs["limit"][0]) if "limit" in qs else 4
                except (TypeError, ValueError):
                    raise ValueError("bad limit") from None
                if limit < 1 or limit > 12:
                    raise ValueError("limit out of range")
                self._send_json(200, sim.upcoming_bot_races(limit))
                return
            if segs == ["tournaments"]:
                self._send_json(200, {"ok": True,
                                      "tournaments": {str(tid): tc for tid, tc in sim.tournaments_map().items()}})
                return
            if len(segs) == 2 and segs[0] == "tournaments":
                tc = sim.tournament(int(segs[1]))
                if tc is None:
                    self._send_json(404, {"ok": False, "error": "tournament not found"})
                else:
                    self._send_json(200, {"ok": True, "tournament": tc})
                return
            if len(segs) == 4 and segs[0] == "tournaments" and segs[2] == "racers":
                p = sim.ct_racer(int(segs[1]), int(segs[3]))
                if p is None:
                    self._send_json(404, {"ok": False, "error": "tournament racer not found"})
                else:
                    self._send_json(200, {"ok": True, "player": p})
                return
            self._send_json(404, {"ok": False, "error": "not found"})
        except ValueError:
            self._send_json(400, {"ok": False, "error": "bad id"})
        except Exception as exc:
            log("GET error", self.path, repr(exc))
            self._send_json(500, {"ok": False, "error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        sim: PlayerSim = self.server.sim  # type: ignore[attr-defined]
        segs = self._segments(self.path)
        if segs == ["match"]:
            try:
                result = sim.match(self._read_json())
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except LookupError as exc:
                self._send_json(404, {"ok": False, "error": str(exc)})
            else:
                self._send_json(200, result)
            return
        if segs == ["reload"]:
            try:
                self._read_json()
                summary = sim.reload()
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                log("reload failed", repr(exc))
                self._send_json(500, {"ok": False, "error": str(exc)})
            else:
                log("reloaded", self.server.sim.config_path)  # type: ignore[attr-defined]
                self._send_json(200, summary)
            return
        if segs == ["rivals", "hold"]:
            try:
                payload = self._read_json()
                token = payload.get("token")
                seconds = payload.get("seconds", 0)
                if not isinstance(token, str):
                    raise ValueError("token must be a string")
                if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
                    raise ValueError("seconds must be a number")
                result = sim.hold_bot_races(token, float(seconds))
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            else:
                self._send_json(200, result)
            return
        if segs == ["players", "grant"]:
            try:
                payload = self._read_json()
                amount = payload.get("amount")
                if isinstance(amount, bool) or not isinstance(amount, (int, float)):
                    raise ValueError("amount must be a number")
                result = sim.grant_bot_wallets(amount)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            else:
                self._send_json(200, result)
            return
        if segs == ["usedcars", "list"]:
            try:
                payload = self._read_json()
                result = sim.usedcar_create_account(payload)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            else:
                self._send_json(200, result)
            return
        if segs == ["usedcars", "buy"]:
            try:
                payload = self._read_json()
                result = sim.usedcar_buy(payload.get("listing_id"), payload.get("buyer_kind"),
                                         payload.get("buyer_id"), payload.get("buyer_name"),
                                         payload.get("password", ""))
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            else:
                self._send_json(200, result)
            return
        if segs == ["usedcars", "cancel"]:
            try:
                payload = self._read_json()
                result = sim.usedcar_cancel(payload.get("listing_id"), payload.get("seller_kind"),
                                            payload.get("seller_id"))
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            else:
                self._send_json(200, result)
            return
        if segs == ["usedcars", "settle"]:
            try:
                payload = self._read_json()
                result = sim.usedcar_settle(payload.get("listing_ids"))
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            else:
                self._send_json(200, result)
            return
        if segs == ["usedcars", "trade", "request"]:
            try:
                payload = self._read_json()
                result = sim.usedcar_trade_request(payload.get("offer_listing_id"), payload.get("target_listing_id"),
                                                   payload.get("offerer_id"), payload.get("offerer_name"),
                                                   payload.get("password", ""))
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            else:
                self._send_json(200, result)
            return
        if segs == ["usedcars", "trade", "respond"]:
            try:
                payload = self._read_json()
                result = sim.usedcar_trade_respond(payload.get("offer_listing_id"), payload.get("target_listing_id"),
                                                   bool(payload.get("accept")), payload.get("actor_id"),
                                                   payload.get("actor_name", ""))
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            else:
                self._send_json(200, result)
            return
        if segs == ["usedcars", "trade", "cancel"]:
            try:
                payload = self._read_json()
                result = sim.usedcar_trade_cancel(payload.get("offer_listing_id"), payload.get("target_listing_id"),
                                                  payload.get("offerer_id"))
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            else:
                self._send_json(200, result)
            return
        if segs == ["usedcars", "trade", "ack"]:
            try:
                payload = self._read_json()
                result = sim.usedcar_trade_ack(payload.get("trade_id"), payload.get("side", "both"))
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            else:
                self._send_json(200, result)
            return
        if segs == ["teams", "action"]:
            try:
                payload = self._read_json()
                action = payload.pop("action", None)
                if not isinstance(action, str) or not action.strip():
                    raise ValueError("action must be a string")
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            try:
                result = sim.team_action(action, payload)
            except Exception as exc:
                log("team action error", action, repr(exc))
                self._send_json(500, {"ok": False, "code": 0, "error": str(exc)})
            else:
                self._send_json(200, result)
            return
        self._send_json(404, {"ok": False, "error": "not found"})


class PlayerSimHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def create_server(host: str = "127.0.0.1", port: int = 8766, sim: PlayerSim | None = None) -> PlayerSimHTTPServer:
    if sim is None:
        sim = PlayerSim()
    srv = PlayerSimHTTPServer((host, port), PlayerSimHandler)
    srv.sim = sim  # type: ignore[attr-defined]
    return srv


def main() -> None:
    ap = argparse.ArgumentParser(description="Nitto 1320 simulated-player server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--config", default="", help="tournaments.json path (default: sim/tournaments.json)")
    ap.add_argument("--dealer", default="", help="dealer.json path (default: mock/dealer.json)")
    ap.add_argument("--world", default="", help="world.json path with the neighborhood ladder (default: mock/world.json)")
    ap.add_argument("--parts", default="", help="parts.json path for town shops and bot builds (default: mock/parts.json)")
    ap.add_argument("--save", default="", help="JSON save file for auto-load/auto-save (default: memory only)")
    ap.add_argument("--reset", action="store_true", help="ignore an existing --save file and start fresh, replacing it")
    args = ap.parse_args()
    save_path = None
    if args.save:
        raw_save = Path(args.save).expanduser()
        save_path = raw_save if raw_save.is_absolute() else (ROOT / raw_save)
    sim = PlayerSim(config_path=args.config or None, dealer_path=args.dealer or None,
                    save_path=save_path, reset=args.reset, world_path=args.world or None,
                    parts_path=args.parts or None)
    srv = create_server(args.host, args.port, sim)
    s = sim.summary(advance=False)
    log("player simulation server starting", f"{args.host}:{args.port}",
        "racers", s["racers"], "enabled", s["enabled"], "config", sim.config_path)
    log("player-sim persistence:", ("save " + str(save_path) + (" (loaded)" if sim.loaded_from_save else " (fresh)"))
        if save_path else "memory only", "| economy cycle", economy.ECONOMY_CYCLE_SECONDS, "s")
    stop_event = threading.Event()

    def _economy_loop() -> None:
        while not stop_event.wait(ECONOMY_POLL_SECONDS):
            try:
                sim.tick()
            except Exception as exc:
                log("economy tick error", repr(exc))

    threading.Thread(target=_economy_loop, name="player-sim-economy", daemon=True).start()
    log("listening")
    try:
        srv.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        stop_event.set()
        log("shutting down")
        srv.shutdown()


if __name__ == "__main__":
    main()
