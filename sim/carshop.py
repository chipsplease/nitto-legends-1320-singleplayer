"""Simulated-player car shopping (Milestone 34, mock placeholders).

Teammate rule (2026-12-20): "Let them choose and buy different cars."

At each 6-minute economy cycle boundary, after tournament payouts and before
homes/parts/rent, every simulated racer looks at all cash-priced models in
``mock/dealer.json`` and may buy one it personally likes and can afford:

* the price is the dealer's full ``cash`` price; bots pay cash, no loans;
* the bot must keep a small racing reserve after the purchase
  (``max($200, 2 x its style stake)``) so it can still back a Rivals bet;
* the new car must be genuinely quicker in the simulator's mock ET formula,
  even after carrying the bot's fitted parts over to the new car;
* each bot has a deterministic taste seeded from its id (favourite makes,
  bodies, drivetrain) mixed with a style preference (high rollers lean toward
  pricier cars, grinders toward value, and so on), so bots choose different
  models rather than all buying the same car;
* the old car stays in the garage as a spare: ``cars_owned`` goes up by one,
  the old main car model is replaced by the new one and the bot's livery is
  repainted from the new model's swatches; the old car's model, name and colour
  are kept in ``racer["garage"]`` so profiles can show every car the bot owns;
* fitted/spare parts move across with the owner (mock simplification) and the
  effective stats are recomputed for the new stock platform.

Stock horsepower for the dealer catalog is invented from the model's mock
weight and 0-60 time (``weight * 3.2 / zero60^2``); these are placeholders for
the simulator, not recovered original server data. Dealer models with no cash
price (points-only / prize cars) cannot be bought by bots.
"""
from __future__ import annotations

import random
from typing import Any

import carparts
import economy
import garage

# Placeholder stock-power fit calibrated to the three starter cars:
# tC 161 hp (7.8 s), Integra 170 hp (7.1 s), Sentra SE-R 140 hp (7.6 s).
HP_FACTOR = 3.2
# Cash a bot must still have after buying a car (never spend the racing stake).
CASH_RESERVE = 200
# A new car must beat the bot's current effective ET by at least this much.
MIN_ET_GAIN = 0.05
DEFAULT_SWATCHES = ("111111", "C62828", "1565C0", "F9A825", "E0E0E0")


def estimate_stock_hp(weight: float, zero60: float) -> float:
    """Mock crank horsepower estimate for a dealer model (placeholder, not game data)."""
    w = max(1200.0, float(weight or 0.0))
    z = max(0.5, float(zero60 or 0.0))
    return round(max(30.0, w * HP_FACTOR / (z * z)), 2)


def cash_models(dealer_models: dict[int, dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Every dealer model a bot can buy with cash, sorted by model id."""
    out: list[dict[str, Any]] = []
    for raw_id in sorted((dealer_models or {}).keys(), key=lambda value: int(value)):
        raw = dealer_models.get(raw_id) or {}
        try:
            mid = int(raw.get("id", raw_id))
            price = int(raw.get("cash", 0) or 0)
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        try:
            weight = float(raw.get("weight", 0) or 0)
            zero60 = float(raw.get("zero60", raw.get("st", 0)) or 0)
        except (TypeError, ValueError):
            continue
        if weight <= 0 or zero60 <= 0:
            continue
        swatches = [str(c).strip().upper() for c in (raw.get("swatches") or [])
                    if isinstance(c, str) and len(str(c).strip()) == 6
                    and all(ch in "0123456789ABCDEF" for ch in str(c).strip().upper())]
        if not swatches:
            swatches = list(DEFAULT_SWATCHES)
        hp = estimate_stock_hp(weight, zero60)
        out.append({
            "id": mid,
            "name": str(raw.get("name") or ("Model %d" % mid)),
            "price": price,
            "weight": weight,
            "zero60": zero60,
            "hp": hp,
            "make": str(raw.get("make") or ""),
            "body": str(raw.get("body") or ""),
            "drive": str(raw.get("drive") or ""),
            "year": int(raw.get("year", 0) or 0),
            "grade": str(raw.get("grade") or ""),
            "swatches": swatches,
        })
    return out


def reserve_for(racer: dict[str, Any]) -> int:
    """Cash a bot keeps after a car purchase so it can still back a race."""
    try:
        stake = int(economy.style_stake(str(racer.get("style") or "grinder")))
    except Exception:
        stake = 25
    return max(int(CASH_RESERVE), 2 * stake)


def taste_for(racer_id: int, models: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministic personal taste for one bot (mock): makes, bodies and drivetrain."""
    rid = int(racer_id or 0)
    makes = sorted({str(m.get("make") or "") for m in models if m.get("make")})
    bodies = sorted({str(m.get("body") or "") for m in models if m.get("body")})
    drives = sorted({str(m.get("drive") or "") for m in models if m.get("drive")})
    rng = random.Random("nitto-car-taste-%d" % rid)
    fav_makes = set(rng.sample(makes, k=min(2, len(makes)))) if makes else set()
    fav_bodies = set(rng.sample(bodies, k=min(2, len(bodies)))) if bodies else set()
    fav_drive = rng.choice(drives) if drives else ""
    return {"makes": fav_makes, "bodies": fav_bodies, "drive": fav_drive}


def _score(racer: dict[str, Any], model: dict[str, Any], stats: dict[str, Any],
           current_et: float, budget: int, taste: dict[str, Any]) -> float:
    gain = max(0.0, float(current_et) - float(stats.get("et", current_et)))
    score = 0.0
    if model.get("make") in taste.get("makes", ()):
        score += 4.0
    if model.get("body") in taste.get("bodies", ()):
        score += 3.0
    if model.get("drive") and model.get("drive") == taste.get("drive"):
        score += 2.0
    if int(model.get("year", 0) or 0) >= 2000:
        score += 0.5
    value = min(1.0, max(0.0, float(model.get("price", 0)) / max(1, int(budget))))
    style = str(racer.get("style") or "")
    if style == "high_roller":
        score += 2.5 * value + 2.0 * gain
    elif style == "hustler":
        score += 3.0 * gain + 1.0 * value
    elif style == "grinder":
        score += 2.5 * gain + 1.5 * (1.0 - value)
    else:  # saver
        score += 1.5 * gain + 2.5 * (1.0 - value)
    return score


def choose_car(racer: dict[str, Any], models: list[dict[str, Any]],
               catalog: dict[str, Any]) -> dict[str, Any] | None:
    """Best cash car this bot would like to buy right now, or None if it is saving.

    Returns ``{model, stats, score}`` without touching the racer.
    """
    current_id = int(racer.get("model", 0) or 0)
    current_et = float(racer.get("et", 0.0) or 0.0)
    if current_et <= 0:
        return None
    wallet = max(0, int(racer.get("wallet", 0) or 0))
    reserve = reserve_for(racer)
    budget = wallet - reserve
    if budget <= 0:
        return None
    fitted = carparts.normalize_fitted(racer.get("parts_fitted"), catalog)
    stock_rt = float(racer.get("stock_rt", racer.get("rt", 0.6)) or 0.6)
    stock_et_off = float(racer.get("stock_et_offset", racer.get("et_offset", 0.2)) or 0.2)
    taste = taste_for(int(racer.get("id", 0) or 0), models)
    best: dict[str, Any] | None = None
    best_key: tuple[float, float, int, int] | None = None
    for model in models:
        if int(model["id"]) == current_id:
            continue
        price = int(model["price"])
        if price > budget:
            continue
        stats = carparts.compute_car_stats(float(model["weight"]), float(model["hp"]),
                                          stock_rt, stock_et_off, fitted, catalog)
        if current_et - float(stats["et"]) < MIN_ET_GAIN:
            continue
        score = _score(racer, model, stats, current_et, budget, taste)
        key = (round(score, 6), -float(stats["et"]), -price, -int(model["id"]))
        if best_key is None or key > best_key:
            best_key = key
            best = {"model": model, "stats": stats, "score": round(score, 4)}
    return best


def pick_color(racer_id: int, model: dict[str, Any], old_color: str = "") -> str:
    """Deterministic repaint from the new model's swatches, avoiding the old colour."""
    swatches = list(model.get("swatches") or DEFAULT_SWATCHES)
    choices = [c for c in swatches if c != str(old_color or "").upper()] or swatches
    rng = random.Random("nitto-car-paint-%d-%d" % (int(racer_id or 0), int(model.get("id", 0))))
    return str(rng.choice(choices))


def shop_for_cars(racers: list[dict[str, Any]], dealer_models: dict[int, dict[str, Any]] | None,
                  catalog: dict[str, Any], cycle: int = 0, now: float | None = None) -> list[dict[str, Any]]:
    """Let each bot buy at most one liked, affordable, faster car; returns purchase records.

    Mutates the racers in place (wallet, cars_owned, model/model_name/color,
    stock fields and effective stats). The caller books the ledger rows and
    passes the purchase records to the World layer.
    """
    models = cash_models(dealer_models)
    if not models:
        return []
    purchases: list[dict[str, Any]] = []
    for racer in racers:
        choice = choose_car(racer, models, catalog)
        if not choice:
            continue
        model = choice["model"]
        price = int(model["price"])
        wallet = max(0, int(racer.get("wallet", 0) or 0))
        if wallet < price + reserve_for(racer):
            continue
        rid = int(racer.get("id", 0) or 0)
        old_model_name = str(racer.get("model_name") or "")
        old_model = int(racer.get("model", 0) or 0)
        old_owned = max(1, int(racer.get("cars_owned", 1) or 1))
        old_et = float(racer.get("et", 0.0) or 0.0)
        old_hp = float(racer.get("hp", 0.0) or 0.0)
        old_color = str(racer.get("color") or "")
        # Keep the old main car as a spare record (model/name/colour + spare id)
        # before the main fields switch to the newly bought car.
        garage.archive_current(racer, dealer_models)
        racer["wallet"] = wallet - price
        racer["cars_owned"] = old_owned + 1
        racer["model"] = int(model["id"])
        racer["model_name"] = str(model["name"])
        racer["color"] = pick_color(rid, model, old_color)
        racer["stock_weight"] = float(model["weight"])
        racer["stock_hp"] = float(model["hp"])
        # stock_rt and stock_et_offset stay the same driver placeholders; parts follow the owner.
        stats = carparts.apply_stats_to_racer(racer, catalog)
        purchases.append({
            "id": rid,
            "name": str(racer.get("name") or rid),
            "from_model": old_model,
            "from_name": old_model_name,
            "to_model": int(model["id"]),
            "to_name": str(model["name"]),
            "price": price,
            "color": str(racer["color"]),
            "cars_before": old_owned,
            "cars_after": old_owned + 1,
            "et_before": round(old_et, 3),
            "et_after": round(float(stats["et"]), 3),
            "hp_before": round(old_hp, 2),
            "hp_after": round(float(stats["hp"]), 2),
            "cycle": int(cycle or 0),
            "at": float(now or 0.0),
        })
    return purchases
