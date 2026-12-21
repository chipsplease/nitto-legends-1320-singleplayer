"""Fresh rookie roster generator for the simulated players (Milestone 23).

Everything produced here is mock placeholder data, not recovered original server
data. The generator replaces the 39 simulated racers with new rookie bots that
start like a fresh human account:

* $0 wallet, 0 Street Credit, home Toreno, exactly one car;
* that car is a random pick from the same three starter models and paint
  swatches a new account picks from in the Create an Account showroom
  (mock/newplayer.json + mock/dealer.json: Scion tC, Acura Integra GSR,
  Nissan Sentra SE-R at the time of writing);
* the stock horsepower numbers for those three cars are approximate real-world
  crank figures used as placeholders for the sim's weight/hp bracket formula;
* reaction time and ET offset are invented per-bot driver numbers inside the
  same ranges the old hand-written roster used, so the 24/7 ladder still has a
  spread of drivers.

The roster keeps the 39 roster slots: 31 tournament-ladder bots (5001-5031,
tournament=true) plus 8 extra Rivals Strip regulars (5032-5039,
tournament=false) because the tournament bracket, the Rivals lobby rotation and
the saved-state format are all keyed on those slots. Names, cars, colours and
stats are all new; no old bot survives a wipe.

Run:
    python nitto1320/sim/roster.py                 # print a summary, do not write
    python nitto1320/sim/roster.py --write         # rewrite the racers in sim/tournaments.json
    python nitto1320/sim/roster.py --write --seed another-seed
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import economy  # noqa: E402

NEWPLAYER_PATH = ROOT / "mock" / "newplayer.json"
DEALER_PATH = ROOT / "mock" / "dealer.json"
CONFIG_PATH = HERE / "tournaments.json"
DEFAULT_SEED = "nitto-rookies-v1"

LADDER_IDS = list(range(5001, 5032))          # 31-seat tournament ladder
EXTRA_STRIP_IDS = list(range(5032, 5040))     # 8 extra Rivals Strip regulars
STRIP_IDS = LADDER_IDS[:8] + EXTRA_STRIP_IDS  # 16 Rivals Strip regulars (roll between lobby/tournament)
FIRST_ID = 5001
CARS_OWNED = 1
START_WALLET = 0
START_SC = 0

# Fallback copy of the fresh-account starter list if newplayer.json is unreadable.
DEFAULT_STARTER_MODELS = [13, 1, 47]

# Approximate real-world crank horsepower for the three starter cars, used only
# as a mock placeholder for the sim's bracket timing (NOT recovered game data).
# Scion tC (2.4L I4) ~161 hp, Acura Integra GSR (1.8L B18C1) ~170 hp,
# Nissan Sentra SE-R (2.0L SR20DE) ~140 hp. Unknown starter models fall back to
# weight / 18 lb per hp.
STARTER_HP: dict[int, int] = {13: 161, 1: 170, 47: 140}

# Mock driver numbers: reaction time includes the client's 0.5 s amber-to-green
# baseline; ET offset is added to the weight/hp bracket time. Ranges match the
# old placeholder roster so races still have a believable spread.
RT_RANGE = (0.52, 0.94)
ET_OFFSET_RANGE = (0.10, 0.60)

# New rookie handles for slots 5001-5039 (all different from the old roster).
ROOKIE_NAMES: list[str] = [
    "TurboTrent", "BlazinBella", "ClutchCody", "NitroNora", "DriftDuke",
    "RevRosa", "BurnoutBeau", "RedlineRhea", "PistonPaige", "TorqueTate",
    "SleeperSeth", "OctaneOlive", "HemiHazel", "DragDaisy", "LaunchLuca",
    "WheelieWynn", "TreadTroy", "SmokySasha", "GearheadGwen", "AxleAustin",
    "CoupeCleo", "RatchetRemy", "FlyinFaye", "StockSonia", "TachoTess",
    "V8Vera", "WrenchWalt", "BracketBree", "ApexAxl", "GreenLightGale",
    "ShiftShay", "RevvinRhett", "BurnoutBrody", "SixSpeedSyd", "PitLanePia",
    "DriftDella", "RedeyeRico", "LugnutLena", "FlagDropFinn",
]

ROOKIE_NOTE = (
    "Rookie roster (Milestone 23, mock placeholders, NOT recovered original server data): all 39 simulated "
    "racers were wiped and replaced by new bots that start like a fresh account: $0 wallet, 0 Street Credit, "
    "home Toreno and exactly one random starter car (Scion tC, Acura Integra GSR or Nissan Sentra SE-R; model, "
    "weight and paint swatches come from mock/newplayer.json + mock/dealer.json, the same list the Create an "
    "Account showroom offers). Stock horsepower numbers are approximate real-world crank figures used only for "
    "the sim's bracket formula; reaction time and ET offset are invented per-driver placeholders. The 39 slots "
    "stay: 5001-5031 are the 31-seat tournament ladder (tournament=true) and 5032-5039 are extra Rivals Strip "
    "regulars (tournament=false). Every bot starts in a 24/7 tournament (Amateur/Sport/Pro chosen by simulated ability); a Strip regular only enters the "
    "Rivals lobby in a cycle when its wallet covers its style stake (see sim/economy.py)."
)


def _starter_catalog(newplayer_path: Path | str | None = None,
                     dealer_path: Path | str | None = None) -> list[dict[str, Any]]:
    """Starter showroom entries: model id/name/weight/hp and paint swatches, in new-account order."""
    np_path = Path(newplayer_path) if newplayer_path else NEWPLAYER_PATH
    dl_path = Path(dealer_path) if dealer_path else DEALER_PATH
    try:
        newplayer = json.loads(np_path.read_text(encoding="utf-8"))
    except Exception:
        newplayer = {}
    try:
        dealer = json.loads(dl_path.read_text(encoding="utf-8"))
    except Exception:
        dealer = {}
    models = {int(m["id"]): m for m in (dealer.get("models") or []) if isinstance(m, dict) and "id" in m}
    out: list[dict[str, Any]] = []
    for raw_id in (newplayer.get("starter_models") or DEFAULT_STARTER_MODELS):
        mid = int(raw_id)
        model = models.get(mid)
        if not model:
            continue
        swatches = [str(c).strip().upper() for c in (model.get("swatches") or [])
                    if isinstance(c, str) and len(str(c).strip()) == 6]
        weight = float(model.get("weight") or 0)
        if not swatches or weight <= 0:
            continue
        out.append({
            "model": mid,
            "model_name": str(model.get("name", "")),
            "weight": weight,
            "hp": int(STARTER_HP.get(mid, round(weight / 18.0))),
            "swatches": swatches,
        })
    if not out:
        raise ValueError("no usable starter cars found in newplayer.json/dealer.json")
    return out


def generate_rookies(seed: str = DEFAULT_SEED, newplayer_path: Path | str | None = None,
                     dealer_path: Path | str | None = None) -> dict[str, Any]:
    """Build the 39-bot rookie roster deterministically from `seed`.

    Returns {"seed", "starter_models", "racers"}: the racer dicts use the
    sim/tournaments.json shape (id, car_id, name, model, color, weight, hp, rt,
    et_offset, sc, style, wallet, cars_owned, tournament).
    """
    seed_text = str(seed)
    catalog = _starter_catalog(newplayer_path, dealer_path)
    rng = random.Random(f"{seed_text}")
    names = list(ROOKIE_NAMES)
    if len(names) != len(LADDER_IDS) + len(EXTRA_STRIP_IDS) or len(set(names)) != len(names):
        raise ValueError("ROOKIE_NAMES must hold 39 distinct handles")
    racers: list[dict[str, Any]] = []
    for index, rid in enumerate(LADDER_IDS + EXTRA_STRIP_IDS):
        starter = rng.choice(catalog)
        color = rng.choice(starter["swatches"])
        rt = round(rng.uniform(*RT_RANGE), 3)
        et_offset = round(rng.uniform(*ET_OFFSET_RANGE), 3)
        style = economy.style_for_racer(rid, index)
        racers.append({
            "id": rid,
            "car_id": 90000 + rid - 5000,   # 5001 -> 90001 ... 5039 -> 90039 (old virtual car ids)
            "name": names[index],
            "model": int(starter["model"]),
            "color": color,
            "weight": float(starter["weight"]),
            "hp": int(starter["hp"]),
            "rt": rt,
            "et_offset": et_offset,
            "sc": START_SC,
            "style": style,
            "wallet": START_WALLET,
            "cars_owned": CARS_OWNED,
            "tournament": rid < EXTRA_STRIP_IDS[0],
        })
    return {"seed": seed_text, "starter_models": [int(s["model"]) for s in catalog], "racers": racers}


def rookie_summary(roster: dict[str, Any]) -> dict[str, Any]:
    racers = roster["racers"]
    by_model: dict[int, int] = {}
    by_style: dict[str, int] = {}
    for r in racers:
        by_model[int(r["model"])] = by_model.get(int(r["model"]), 0) + 1
        by_style[str(r["style"])] = by_style.get(str(r["style"]), 0) + 1
    return {
        "seed": roster["seed"],
        "racers": len(racers),
        "starter_models": roster["starter_models"],
        "by_model": by_model,
        "by_style": by_style,
        "wallet_total": sum(int(r["wallet"]) for r in racers),
        "sc_total": sum(int(r["sc"]) for r in racers),
    }


def write_roster(config_path: Path | str | None = None, seed: str = DEFAULT_SEED,
                 newplayer_path: Path | str | None = None,
                 dealer_path: Path | str | None = None) -> dict[str, Any]:
    """Replace the racers (and the roster note) in tournaments.json; returns the roster."""
    path = Path(config_path) if config_path else CONFIG_PATH
    cfg = json.loads(path.read_text(encoding="utf-8"))
    roster = generate_rookies(seed, newplayer_path=newplayer_path, dealer_path=dealer_path)
    cfg["_note"] = ROOKIE_NOTE
    cfg["rookie_roster"] = {
        "seed": roster["seed"],
        "starter_models": roster["starter_models"],
        "start_wallet": START_WALLET,
        "start_sc": START_SC,
        "cars_owned": CARS_OWNED,
        "hp_note": "Approximate real-world crank horsepower for the starter cars; mock placeholder, not game data.",
    }
    cfg["racers"] = roster["racers"]
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return roster


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Generate the rookie simulated-player roster (mock placeholders)")
    ap.add_argument("--seed", default=DEFAULT_SEED, help=f"random seed for car/colour/skill picks (default {DEFAULT_SEED})")
    ap.add_argument("--config", default="", help="tournaments.json to rewrite with --write (default sim/tournaments.json)")
    ap.add_argument("--newplayer", default="", help="newplayer.json with starter_models (default mock/newplayer.json)")
    ap.add_argument("--dealer", default="", help="dealer.json with starter models/swatches (default mock/dealer.json)")
    ap.add_argument("--write", action="store_true", help="rewrite the racers in the config file")
    args = ap.parse_args(argv)
    kwargs = {"seed": args.seed}
    if args.newplayer:
        kwargs["newplayer_path"] = args.newplayer
    if args.dealer:
        kwargs["dealer_path"] = args.dealer
    if args.write:
        roster = write_roster(args.config or None, **kwargs)
        print(f"wrote {len(roster['racers'])} rookie racers (seed {roster['seed']}) to {args.config or CONFIG_PATH}")
    else:
        roster = generate_rookies(**kwargs)
    summary = rookie_summary(roster)
    print("rookies: {racers} | by model {by_model} | by style {by_style} | wallet total ${wallet_total} | SC total {sc_total}".format(**summary))
    for r in roster["racers"]:
        print(f"  {r['id']} {r['name']:<14} model {r['model']:>2} #{r['color']} {r['weight']:.0f} lb {r['hp']} hp rt {r['rt']:.3f} et+{r['et_offset']:.3f} {r['style']:<11} ${r['wallet']} {'ladder' if r['tournament'] else 'Strip regular'}")


if __name__ == "__main__":
    main()
