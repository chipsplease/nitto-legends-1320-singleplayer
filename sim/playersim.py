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
                 buy_parts: bool = True, plates_path: Path | str | None = None) -> None:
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
        # Milestone 39: the Rivals Strip lobby is split into a race queue (the
        # racers in the Next Match panel, even-sized so every queued bot is in a
        # paired row) and idle spectators who stay in the room and can be
        # challenged by a human. A challenged spectator races the human and is
        # then added to the queue (the oldest queued bot steps back to spectate).
        self.rivals_queue_cycle = -1
        self.rivals_queue_ids: list[int] = []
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
                self._plan_activity_locked()
                self._save("fresh after failed load")
        else:
            self.economy_at = float(self._now())
            self.economy_cycle = 0
            self.bot_race_seq = 0
            self.bot_races.clear()
            self.ledger = ledger.new(self.racers, self.economy_at)
            self._plan_activity_locked()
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
            self._plan_activity_locked()
            self.rivals_queue_cycle = -1
            self.rivals_queue_ids = []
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
                                 "queued": [int(x) for x in self.rivals_queue_ids]},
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
            if added_racers or ledger_migrated or garage_backfilled:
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

    # --- economy and bot races ----------------------------------------------

    def _team_race_plan_locked(self, cycle: int) -> dict[str, Any] | None:
        """Pick the two whole bot teams for a cycle's automatic Team Rivals race."""
        block = self.ledger.get("teams") if isinstance(self.ledger, dict) else None
        try:
            return teams.auto_rivals_pair(block, self.racers, int(cycle))
        except Exception:
            return None

    def _plan_activity_locked(self) -> dict[int, str]:
        """Decide every bot's one activity for the next cycle.

        The cycle's automatic Team Rivals pairing is drawn first from the current
        team registry; every bot racer on those two whole teams gets ``team_race``
        for the cycle. Everyone else rolls the existing wallet-gated Rivals vs
        tournament activity, so no racer is in a tournament, the Rivals lobby and
        a team match at the same time.
        """
        cycle = int(self.economy_cycle) + 1
        team_plan = self._team_race_plan_locked(cycle)
        self.team_race = copy.deepcopy(team_plan) if isinstance(team_plan, dict) else None
        self.activity_cycle = cycle
        team_ids = (team_plan or {}).get("racer_ids") or []
        self.activities = economy.plan_activities(self.racers, cycle, team_racer_ids=team_ids)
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

    def _activity_of_locked(self, racer: dict[str, Any]) -> str:
        """This cycle's planned activity (falls back to a live roll if the plan is stale)."""
        cycle = int(self.economy_cycle) + 1
        if cycle == int(self.activity_cycle):
            act = self.activities.get(int(racer["id"]))
            if act in ("rivals", "tournament", "team_race"):
                return str(act)
        return economy.planned_activity(racer, cycle)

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

    def _reset_rivals_queue_locked(self, lobby_ids: list[int]) -> None:
        cycle = int(self.economy_cycle) + 1
        target = self._rivals_queue_target(len(lobby_ids))
        self.rivals_queue_cycle = cycle
        self.rivals_queue_ids = [int(x) for x in lobby_ids[:target]]

    def _sync_rivals_queue_locked(self) -> None:
        """Ensure the race-queue subset belongs to this cycle's lobby and has target size."""
        cycle = int(self.economy_cycle) + 1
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
            return
        self.rivals_queue_ids = ids

    def _rivals_queued_racers_locked(self) -> list[dict[str, Any]]:
        self._sync_rivals_queue_locked()
        queued = set(self.rivals_queue_ids)
        return [r for r in self._rivals_lobby_racers_locked() if int(r["id"]) in queued]

    def _rivals_queue_promote_locked(self, racer_id: int) -> bool:
        """Add a spectating lobby bot to the queue; the oldest queued bot steps back out."""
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
        ids = list(self.rivals_queue_ids) + [rid]
        while len(ids) > target:
            drop = next((i for i, x in enumerate(ids) if x != rid), None)
            if drop is None:
                break
            ids.pop(drop)
        if ids == self.rivals_queue_ids:
            return False
        self.rivals_queue_ids = ids
        self.rivals_queue_cycle = int(self.economy_cycle) + 1
        return True

    def _restore_rivals_queue_locked(self, raw: Any) -> None:
        self.rivals_queue_cycle = -1
        self.rivals_queue_ids = []
        if not isinstance(raw, dict):
            return
        try:
            cyc = int(raw.get("cycle", -1))
            ids = [int(x) for x in (raw.get("queued") or [])]
        except (TypeError, ValueError):
            return
        if cyc == int(self.economy_cycle) + 1:
            self.rivals_queue_cycle = cyc
            self.rivals_queue_ids = ids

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
        """Apply elapsed 6-minute economy cycles and any due bot race; auto-saves changes.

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
        with self.lock:
            if self.economy_at <= 0:
                self.economy_at = current
            else:
                elapsed = current - self.economy_at
                cycles = int(elapsed // economy.ECONOMY_CYCLE_SECONDS)
                if cycles > 0:
                    # Pay each cycle according to the single activity fixed when that
                    # cycle began: the current cycle uses the saved plan (including its
                    # whole-team pairing); any extra catch-up cycles draw their own
                    # team pairing and wallet-gated Rivals/tournament roll.
                    first_cycle = self.economy_cycle + 1
                    fixed_cycle = int(self.activity_cycle)
                    fixed_plan = dict(self.activities)
                    cycle_plans: dict[int, dict[str, Any] | None] = {}
                    cycle_team_ids: dict[int, set[int]] = {}
                    for cyc_i in range(first_cycle, first_cycle + cycles):
                        plan_i = None
                        if (cyc_i == fixed_cycle and isinstance(self.team_race, dict)
                                and int(self.team_race.get("cycle", -1)) == cyc_i):
                            plan_i = copy.deepcopy(self.team_race)
                        else:
                            plan_i = self._team_race_plan_locked(cyc_i)
                        cycle_plans[cyc_i] = plan_i
                        cycle_team_ids[cyc_i] = {int(x) for x in ((plan_i or {}).get("racer_ids") or [])}
                    latest_team_plan = cycle_plans.get(first_cycle + cycles - 1)

                    def decide_activity(racer: dict[str, Any], cycle: int) -> str:
                        cyc_i = int(cycle)
                        rid = int(racer["id"])
                        if rid in cycle_team_ids.get(cyc_i, set()):
                            return "team_race"
                        if cyc_i == fixed_cycle:
                            act = fixed_plan.get(rid)
                            if act in ("rivals", "tournament", "team_race"):
                                return str(act)
                        return economy.planned_activity(racer, cyc_i)

                    details = economy.advance_detailed(self.racers, first_cycle, cycles,
                                                       activity=decide_activity, events=self.tournaments)
                    self.economy_cycle += cycles
                    for item in details:
                        cyc_done = int(item["cycle"])
                        done_cycles.append(cyc_done)
                        results = item.get("tournaments") or {}
                        # Permanent per-event tournament stats (includes zero-prize brackets).
                        for rid, res in results.items():
                            if not isinstance(res, dict):
                                continue
                            ctid = int(res.get("ctid") or 0)
                            ledger.record_tournament(self.ledger, int(rid), res, cycle=cyc_done,
                                                     cfg=self.tournaments.get(ctid))
                        for rid, delta in item["deltas"].items():
                            res = results.get(int(rid)) or {}
                            note = "%s, cycle %d: %d round win(s)%s" % (
                                res.get("name", "Tournament"), cyc_done, int(res.get("rounds_won", 0)),
                                ", champion" if res.get("champion") else "")
                            ledger.record(self.ledger, rid, "tournament", int(delta), current,
                                          cycle=cyc_done, note=note)
                        # Track one mock time slip for every bot that ran a tournament in
                        # this cycle, using the car build it had during that cycle (parts
                        # are bought below, after these slips are recorded).
                        for racer in self.racers:
                            rid = int(racer["id"])
                            if decide_activity(racer, cyc_done) != "tournament":
                                continue
                            res = results.get(rid) or {}
                            run_rng = random.Random("nitto-tournament-time-%d-%d" % (cyc_done, rid))
                            perf = economy.race_performance(racer, run_rng)
                            note = "%s, cycle %d: %d round win(s)%s" % (
                                res.get("name", "Tournament"), cyc_done, int(res.get("rounds_won", 0)),
                                ", champion" if res.get("champion") else "")
                            ledger.record_time(self.ledger, racer, perf, now=current, cycle=cyc_done,
                                               source="tournament", note=note)
                            timed_runs += 1
                    cycle_now = int(self.economy_cycle) + 1
                    # Milestone 34: each bot may choose and buy one liked, faster,
                    # cash-priced dealer car it can afford while keeping its racing
                    # reserve; the old main car stays in the garage as a spare.
                    bought = carshop.shop_for_cars(self.racers, self.dealer_models, self.parts_catalog,
                                                   cycle=cycle_now, now=current)
                    for purchase in bought:
                        ledger.record(self.ledger, int(purchase["id"]), "car_purchase",
                                      -int(purchase["price"]), current, cycle=cycle_now,
                                      note="Bought a %s for $%s as a new race car; kept the %s as a spare"
                                           % (purchase["to_name"], format(int(purchase["price"]), ","),
                                              purchase["from_name"]))
                    # Original-style homes: no income, one trade-up step per cycle boundary
                    # when the wallet covers the next cash move-in fee (no cushion kept).
                    moved = economy.buy_locations(self.racers, self.locations, current)
                    for mv in moved:
                        ledger.record(self.ledger, int(mv["id"]), "location_purchase", -int(mv["price"]), current,
                                      cycle=cycle_now, note="Moved from %s to %s" % (mv["from_name"], mv["to_name"]))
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
                        ledger.record(self.ledger, rid, "part_purchase", -cost, current, cycle=cycle_now,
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
                                                             str(town["name"]), current, cycle_now, shop_rng,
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
                                ledger.record(self.ledger, rid, "part_purchase", -int(p["price"]), current,
                                              cycle=cycle_now, note=note)
                                part_purchases.append(p)
                    # The next cycle's activity is decided now, from the wallets after
                    # payouts and purchases; rookies below their stake go back to a tournament.
                    self._plan_activity_locked()
                    self.economy_at += cycles * economy.ECONOMY_CYCLE_SECONDS
                    applied_cycles = cycles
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
        if applied_cycles or race_seq or rent_charged or team_changed:
            reasons: list[str] = []
            if applied_cycles:
                reasons.append(f"economy +{applied_cycles} cycle(s)")
            if race_event is not None:
                reasons.append(f"bot race #{race_seq}")
            elif race_seq:
                reasons.append(f"bot race #{race_seq} skipped")
            if rent_charged:
                reasons.append("rent x%d" % len(rent_charged))
            if team_changed:
                reasons.append("team play")
            self._save("; ".join(reasons))
            for line in team_log:
                log("team play:", line)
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
        return bool(applied_cycles or race_seq or rent_charged or team_changed)

    def _rivals_lobby_racers_locked(self, cycle: int | None = None) -> list[dict[str, Any]]:
        """Strip regulars assigned to Rivals head-to-head for a cycle.

        The current cycle uses the saved activity plan (fixed at cycle start, so a
        bot that loses its stake mid-cycle stays in the lobby for that cycle); any
        other cycle asked for directly is rolled live from the current wallets.
        """
        cyc = int(self.economy_cycle) + 1 if cycle is None else int(cycle)
        if cyc == int(self.activity_cycle) and self.activities:
            plan = self.activities
            return [r for r in self.racers if plan.get(int(r["id"])) == "rivals"]
        return [r for r in self.racers if economy.planned_activity(r, cyc) == "rivals"]

    def rivals_lobby_ids(self, cycle: int | None = None) -> list[int]:
        with self.lock:
            return [int(r["id"]) for r in self._rivals_lobby_racers_locked(cycle)]

    def _run_bot_race_locked(self, now: float, seq: int) -> dict[str, Any] | None:
        """One heads-up Rivals Strip race: friendly (SC only) or a cash stake; caller holds lock.

        Only Strip regulars assigned to Rivals for the current cycle are in the
        lobby; if fewer than two are present, the slot is skipped. Pair and
        race-day RT/ET variation are deterministic for the persisted race
        sequence number. The style-based friendly roll runs before the stake
        check: a friendly race needs no wallet balance, moves no cash and still
        changes Street Credit and W-L; a cash race needs both wallets to cover
        the higher of the two style stakes or the slot is skipped.
        """
        lobby_bots = self._rivals_lobby_racers_locked()
        queued_bots = self._rivals_queued_racers_locked()
        if len(queued_bots) < 2:
            log("bot race #%d skipped: only %d queued Strip bot(s) waiting (lobby %d) for cycle %d"
                % (seq, len(queued_bots), len(lobby_bots), int(self.economy_cycle) + 1))
            return None
        rng = economy.race_rng(seq)
        a, b = rng.sample(queued_bots, 2)
        friendly = economy.race_friendly(str(a.get("style", "")), str(b.get("style", "")), rng)
        stake = 0 if friendly else economy.pair_stake(str(a.get("style", "")), str(b.get("style", "")))
        w1_before = max(0, int(a.get("wallet", 0)))
        w2_before = max(0, int(b.get("wallet", 0)))
        if not friendly and (w1_before < stake or w2_before < stake):
            log("bot race #%d skipped: %s ($%d) vs %s ($%d) cannot cover $%d stake"
                % (seq, a["name"], w1_before, b["name"], w2_before, stake))
            return None
        p1 = economy.race_performance(a, rng, use_nitrous=True)
        p2 = economy.race_performance(b, rng, use_nitrous=True)
        win1 = p1["total"] <= p2["total"]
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
        traces = economy.race_traces(p1, p2)

        def snap(racer: dict[str, Any], perf: dict[str, float], sc0: int, sc1: int,
                 w0: int, w1: int) -> dict[str, Any]:
            return {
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

        winner, loser = (a, b) if win1 else (b, a)
        event: dict[str, Any] = {
            "seq": int(seq),
            "created_at": float(now),
            "mode": "heads_up",
            "lobby": "Rivals Strip",
            "cycle": int(self.economy_cycle) + 1,
            "bet": int(stake),
            "stake": int(stake),
            "friendly": bool(friendly),
            "crowd": int(crowd),
            "winner_id": int(winner["id"]),
            "loser_id": int(loser["id"]),
            "win_side": 1 if win1 else 2,
            "sc_stake": int(sc["stake"]),
            "sample_ms": int(traces["sample_ms"]),
            "duration_ms": int(traces["duration_ms"]),
            "r1": snap(a, p1, sc1_before, sc1_after, w1_before, w1_after),
            "r2": snap(b, p2, sc2_before, sc2_after, w2_before, w2_after),
            "trace": {"r1": traces["r1"], "r2": traces["r2"]},
        }
        self.bot_races.append(event)
        # Persistent bookkeeping: time slips for both cars, then W-L, streaks, recent
        # race feed (with those times) and both wallet legs.
        race_cycle = int(self.economy_cycle) + 1
        ledger.record_time(self.ledger, a, p1, now=float(now), cycle=race_cycle, source="rivals",
                           race_seq=int(seq), note="Rivals Strip vs %s (race #%d)" % (b["name"], int(seq)))
        ledger.record_time(self.ledger, b, p2, now=float(now), cycle=race_cycle, source="rivals",
                           race_seq=int(seq), note="Rivals Strip vs %s (race #%d)" % (a["name"], int(seq)))
        winner_perf, loser_perf = (p1, p2) if win1 else (p2, p1)
        ledger.record_bot_race(self.ledger, seq=int(seq), now=float(now), cycle=race_cycle,
                               winner=winner, loser=loser, stake=int(stake), sc_stake=int(sc["stake"]),
                               winner_perf=winner_perf, loser_perf=loser_perf, friendly=bool(friendly))
        if friendly:
            log("bot race #%d: %s beat %s in a friendly race | rt/et %.3f/%.3f vs %.3f/%.3f | sc %d->%d vs %d->%d | wallets unchanged %d/%d"
                % (seq, winner["name"], loser["name"], p1["rt"], p1["et"], p2["rt"], p2["et"],
                   sc1_before, sc1_after, sc2_before, sc2_after, w1_after, w2_after))
        else:
            log("bot race #%d: %s beat %s for $%d | rt/et %.3f/%.3f vs %.3f/%.3f | sc %d->%d vs %d->%d | wallets %d->%d vs %d->%d"
                % (seq, winner["name"], loser["name"], stake, p1["rt"], p1["et"], p2["rt"], p2["et"],
                   sc1_before, sc1_after, sc2_before, sc2_after,
                   w1_before, w1_after, w2_before, w2_after))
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
        """Preview the next few bot races without changing wallets, SC or save state.

        Each upcoming slot uses the same sequence-seeded RNG as the real tick, so
        pairs, stakes and skips on a copy of the current lobby match what the sim
        will actually run as long as no human race or cycle boundary intervenes.
        Slots whose stake either wallet cannot cover are skipped (as in tick),
        the copied wallets are settled forward, and only races whose two racers
        are not already in an earlier queued race are returned (a racer queues
        for one race at a time), up to `limit` rows or the number of disjoint
        pairs the lobby allows.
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
            if len(queued) >= 2:
                copies = [dict(r) for r in queued]
                seen: set[tuple[int, int]] = set()
                queued_ids: set[int] = set()
                seq = int(self.bot_race_seq)
                scanned = 0
                while len(races) < limit and scanned < 256:
                    seq += 1
                    scanned += 1
                    rng = economy.race_rng(seq)
                    a, b = rng.sample(copies, 2)
                    friendly = economy.race_friendly(str(a.get("style", "")), str(b.get("style", "")), rng)
                    stake = 0 if friendly else economy.pair_stake(str(a.get("style", "")), str(b.get("style", "")))
                    w1 = max(0, int(a.get("wallet", 0)))
                    w2 = max(0, int(b.get("wallet", 0)))
                    if not friendly and (w1 < stake or w2 < stake):
                        continue
                    p1 = economy.race_performance(a, rng, use_nitrous=True)
                    p2 = economy.race_performance(b, rng, use_nitrous=True)
                    win1 = p1["total"] <= p2["total"]
                    for _racer, _perf in ((a, p1), (b, p2)):
                        _used = float(_perf.get("nitrous_used", 0.0) or 0.0)
                        if _used > 0.0:
                            _before = float(_racer.get("nitrous_remaining", 0.0) or 0.0)
                            _racer["nitrous_remaining"] = round(max(0.0, _before - _used), 3)
                    # Track the same wallet movement the real race will apply on copies
                    # (a friendly race moves no cash).
                    if not friendly:
                        a["wallet"] = w1 + stake if win1 else w1 - stake
                        b["wallet"] = w2 - stake if win1 else w2 + stake
                    id1, id2 = int(a["id"]), int(b["id"])
                    # A racer can be in only one pending race in the queue preview.
                    # This slot still settles the copied wallets above because the real
                    # sim will run it, but it is hidden until its racers are free again.
                    if id1 in queued_ids or id2 in queued_ids:
                        continue
                    key = (int(a["car_id"]), int(b["car_id"]))
                    if key in seen:
                        continue  # the client queue keys items by ordered car pair
                    seen.add(key)
                    queued_ids.update((id1, id2))

                    def preview(r: dict[str, Any]) -> dict[str, Any]:
                        return {
                            "id": int(r["id"]), "name": str(r["name"]),
                            "car_id": int(r["car_id"]), "model": int(r.get("model", 0)),
                            "model_name": str(r.get("model_name", "")),
                            "color": str(r.get("color", "")), "style": str(r.get("style", "")),
                        }

                    races.append({"seq": int(seq), "stake": int(stake), "bet": int(stake),
                                  "friendly": bool(friendly),
                                  "r1": preview(a), "r2": preview(b)})
            return {
                "ok": True,
                "seq": int(self.bot_race_seq),
                "cycle": cycle,
                "lobby_ids": [int(r["id"]) for r in lobby],
                "queued_ids": [int(r["id"]) for r in queued],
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
                "bot_race_stakes": dict(economy.STYLE_STAKES),
                "bot_race_held": bool(self._bot_holds_active_locked(now)),
                "current_cycle": int(self.economy_cycle) + 1,
                "rivals_lobby_ids": [int(r["id"]) for r in lobby],
                "rivals_queued_ids": [int(r["id"]) for r in lobby if int(r["id"]) in queue_set],
                "rivals_spectator_ids": [int(r["id"]) for r in lobby if int(r["id"]) not in queue_set],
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
        activity = self._activity_of_locked(racer)
        p = dict(racer)
        p["activity"] = activity
        p["in_lobby"] = activity == "rivals"
        p["in_team_race"] = activity == "team_race"
        p["cycle"] = cycle
        p.update(self._team_fields_locked(racer.get("id")))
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
            out = []
            cycle = int(self.economy_cycle) + 1
            for r in self._rivals_lobby_racers_locked(cycle):
                p = dict(r)
                p["lobby"] = "Rivals Strip"
                p["activity"] = "rivals"
                p["in_lobby"] = True
                p["in_queue"] = int(r["id"]) in queued
                p["spectating"] = not p["in_queue"]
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
