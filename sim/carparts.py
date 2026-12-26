"""Simulated bots' town-shop car parts, fitted builds and mock car times (Milestone 24).

All numbers in mock/parts.json (prices, shop tiers, effect values) are editable
mock placeholders, not recovered original server data. This module adds the
simulator side of them:

* Which parts are sold in a town's shop. The original client lists a part in the
  shop at ``town_id`` when ``l == town_id`` or ``l <= town_id and brand == 66``
  (Nitto, brand 66, is sold at every location at or above its tier; other brands
  only at their own tier). A bot may shop at the parts shop in the town it lives
  in and at every shop in a town lower on the neighborhood ladder (Toreno <
  Newburge < Creekside < Vista Heights < Diamond Point). A part the current shop
  does not stock is bought from the town shop that sells it, preferring the
  current town first and then the nearest lower-ranked shop. Purchases are booked
  at the actual shop they came from. Crate engines (type "m") are not bought by
  bots here.
* A deterministic, mock performance model: fitted parts change effective weight,
  power, launch grip and FI boost, then bracket ET, trap speed and ET offset are
  recomputed with the same formulas the roster uses (bt = (weight/hp)^(1/3) *
  5.825, ts = (hp/weight)^(1/3) * 234). Reaction time is the driver's and stays
  unchanged. These are invented pacing numbers, not recovered game physics.
* Bot shopping: each bot has a build preference (power / launch / lightweight /
  balanced) and deterministic per-cycle randomness. Bots buy at most two
  upgrades per 6-minute cycle boundary, keep their own Rivals stake most of the
  time if they are about to race in the lobby, and keep fitted, spare (swapped
  out) and full history records so every purchase and swap is traceable.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import random
from pathlib import Path
from typing import Any

import economy
import nitrous

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULT_PARTS_PATH = ROOT / "mock" / "parts.json"
# Neighborhood ladder, lowest rank first. Callers with a custom world ladder (the
# live sim passes its ordered locations) can pass town_ladder= explicitly.
DEFAULT_TOWN_LADDER: tuple[tuple[int, str], ...] = (
    (100, "Toreno"), (200, "Newburge"), (300, "Creekside"), (400, "Vista Heights"), (500, "Diamond Point"),
)

BIAS_ORDER = ("power", "launch", "lightweight", "balanced")
BIAS_INFO: dict[str, dict[str, str]] = {
    "power": {"label": "Power", "strategy": "Chases horsepower: torque parts, cams, chips and forced induction."},
    "launch": {"label": "Launch", "strategy": "Chases traction: tires, wheels, suspension and grip parts."},
    "lightweight": {"label": "Lightweight", "strategy": "Chases weight loss: batteries, seats, hoods and light drivetrain parts."},
    "balanced": {"label": "Balanced", "strategy": "Takes the best all-round improvement per dollar."},
}
# Ambition decides whether a bot saves for a bigger goal before shopping: a home-saver
# banks for the next neighborhood; a kit-saver banks for the complete forced-induction
# kit sold in its town (falling back to the next home when no kit is sold, then spending
# freely once boosted); a free spender buys parts every boundary. Placeholder variety.
AMBITION_ORDER = ("home", "kit", "spender")
AMBITION_INFO: dict[str, dict[str, str]] = {
    "home": {"label": "Home saver", "strategy": "Banks cash for the next neighborhood before buying parts."},
    "kit": {"label": "Kit saver", "strategy": "Banks cash for a complete town-shop turbo/supercharger kit, then spends freely."},
    "spender": {"label": "Free spender", "strategy": "Buys parts whenever it can afford an upgrade."},
}

# Forced-induction systems from the client/mock catalog, with a safe fallback.
DEFAULT_SYSTEMS: dict[int, list[int]] = {1: [59], 2: [87, 86, 61, 62], 3: [81, 82]}
SYSTEM_LABELS = {1: "NA / headers", 2: "Turbo", 3: "Supercharger"}
FI_SINGLE_ALLOWED = (2, 3)       # systems whose parts can be swapped one slot at a time when already fitted
MAX_PARTS_PER_BOUNDARY = 2
MAX_SPARE_TRACKED = 200
MAX_HISTORY_TRACKED = 400
# Bots ignoring the lobby-stake reserve / window-shopping keeps them from acting in lockstep.
RIVALS_RESERVE_CHANCE = 0.70
WINDOW_SHOP_CHANCE = 0.10
THRIFT_RESERVE_CHANCE = 0.15

EFFECT_KEYS = ("torque_pct", "air_flow_add", "fuel_flow_add", "redline_add", "compression", "weight_lb",
               "disp_add", "air_hpi", "turbo_flow", "max_psi", "default_psi", "grip_add", "stick_add",
               "nitrous_tank", "nitrous_shot", "nitrous_bottles")


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def load_catalog(path: Path | str | None = None) -> dict[str, Any]:
    """Load and normalise mock/parts.json. Missing/unreadable files yield an empty catalog."""
    target = Path(path) if path else DEFAULT_PARTS_PATH
    empty: dict[str, Any] = {
        "loaded": False, "path": str(target), "parts": {}, "categories": {}, "groups": {},
        "systems": dict(DEFAULT_SYSTEMS), "systems_of_cat": {}, "trade_in_rate": 0.5,
    }
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return empty
    groups: dict[int, dict[str, Any]] = {}
    for g in raw.get("groups") or []:
        gid = _int(g.get("id"))
        if gid:
            groups[gid] = {"id": gid, "name": str(g.get("name", f"Group {gid}")),
                           "color": str(g.get("color", "888888"))}
    categories: dict[int, dict[str, Any]] = {}
    for c in raw.get("categories") or []:
        cid = _int(c.get("id"))
        if not cid:
            continue
        categories[cid] = {
            "id": cid, "group": _int(c.get("group")), "name": str(c.get("name", f"Category {cid}")),
            "req": [_int(x) for x in (c.get("req") or [])],
            "conflicts": [_int(x) for x in (c.get("conflicts") or [])],
        }
    parts: dict[int, dict[str, Any]] = {}
    for p in raw.get("parts") or []:
        pid = _int(p.get("id"))
        cid = _int(p.get("cat"))
        if not pid or cid not in categories:
            continue
        effects = {str(k): _float(v) for k, v in (p.get("effects") or {}).items()}
        parts[pid] = {
            "id": pid, "cat": cid, "cat_name": categories[cid]["name"],
            "group_name": groups.get(categories[cid]["group"], {}).get("name", ""),
            "ptype": str(p.get("type", "c")), "name": str(p.get("name", f"Part {pid}")),
            "cash": max(0, _int(p.get("cash", 0))), "points": _int(p.get("points", 0)),
            "lid": _int(p.get("lid", 100), 100), "brand": _int(p.get("brand", 66), 66),
            "effects": effects, "stock": bool(p.get("stock", False)),
            "desc": str(p.get("desc", "") or ""),
        }
    systems: dict[int, list[int]] = {}
    for key, val in (raw.get("systems") or {}).items():
        sid = _int(key, -1)
        cats = [_int(x) for x in ((val or {}).get("cats") or [])]
        if sid in (1, 2, 3) and cats:
            systems[sid] = cats
    if not systems:
        systems = dict(DEFAULT_SYSTEMS)
    systems_of_cat: dict[int, int] = {}
    for sid, cats in systems.items():
        for cid in cats:
            systems_of_cat[cid] = sid
    pricing = raw.get("pricing") if isinstance(raw.get("pricing"), dict) else {}
    return {
        "loaded": True, "path": str(target), "parts": parts, "categories": categories, "groups": groups,
        "systems": systems, "systems_of_cat": systems_of_cat,
        "trade_in_rate": _float(pricing.get("trade_in_rate"), 0.5),
    }


def bias_for(racer_id: int) -> str:
    """Deterministic placeholder build preference for a bot (varies across the roster)."""
    digest = hashlib.sha256(f"nitto-build-bias:{_int(racer_id)}".encode("ascii")).digest()
    return BIAS_ORDER[digest[0] % len(BIAS_ORDER)]


def normalize_bias(value: Any, racer_id: int) -> str:
    text = str(value or "").strip().lower()
    if text in BIAS_INFO:
        return text
    return bias_for(racer_id)


def ambition_for(racer_id: int) -> str:
    """Deterministic placeholder money ambition: home saver (20%), kit saver (35%), spender (45%)."""
    digest = hashlib.sha256(f"nitto-shop-ambition:{_int(racer_id)}".encode("ascii")).digest()
    roll = digest[0] % 100
    if roll < 20:
        return "home"
    if roll < 55:
        return "kit"
    return "spender"


def town_shop_stock_ids(catalog: dict[str, Any], town_id: int) -> set[int]:
    """Part ids on sale at the shop in town ``town_id`` (client stock rule; no crate engines)."""
    town = _int(town_id)
    out: set[int] = set()
    for part in (catalog.get("parts") or {}).values():
        if part.get("stock") or part.get("ptype") not in ("c", "e"):
            continue
        lid = _int(part.get("lid", 100), 100)
        brand = _int(part.get("brand", 66), 66)
        if lid == town or (lid <= town and brand == 66):
            out.add(_int(part["id"]))
    return out


def town_shop_stock(catalog: dict[str, Any], town_id: int) -> list[dict[str, Any]]:
    ids = town_shop_stock_ids(catalog, town_id)
    return [dict(catalog["parts"][pid]) for pid in sorted(ids) if pid in catalog.get("parts", {})]


def _ladder_entries(town_ladder: Any | None = None) -> list[tuple[int, str]]:
    """Normalise a ladder (ordered lowest rank first) to [(town_id, town_name), ...]."""
    if not town_ladder:
        return list(DEFAULT_TOWN_LADDER)
    out: list[tuple[int, str]] = []
    for item in town_ladder:
        if isinstance(item, dict):
            tid = _int(item.get("id", item.get("lid", 0)))
            name = str(item.get("name") or "")
        else:
            try:
                tid = _int(item[0])
                name = str(item[1]) if len(item) > 1 else ""
            except (TypeError, IndexError):
                continue
        if tid and not any(existing == tid for existing, _ in out):
            out.append((tid, name or f"Town {tid}"))
    return out or list(DEFAULT_TOWN_LADDER)


def shopping_towns(town_id: int, town_name: str = "", town_ladder: Any | None = None) -> list[dict[str, Any]]:
    """Shops a bot living in ``town_id`` may use, lowest rank first.

    Its own town plus every town lower on the neighborhood ladder. A town that is
    not on the ladder gets only its own shop.
    """
    towns = _ladder_entries(town_ladder)
    tid = _int(town_id)
    ids = [t[0] for t in towns]
    if tid not in ids:
        return [{"town_id": tid, "town_name": str(town_name or f"Town {tid}")}]
    idx = ids.index(tid)
    allowed = [{"town_id": t, "town_name": (str(town_name) if (t == tid and town_name) else nm)}
               for t, nm in towns[:idx + 1]]
    return allowed


def _part_sold_at(part: dict[str, Any], shop_town_id: int) -> bool:
    lid = _int(part.get("lid", 100), 100)
    brand = _int(part.get("brand", 66), 66)
    return lid == shop_town_id or (lid <= shop_town_id and brand == 66)


def bot_shop_offers(catalog: dict[str, Any], town_id: int, town_name: str = "",
                    town_ladder: Any | None = None) -> dict[int, dict[str, Any]]:
    """Map each part a bot can buy -> the shop it is bought from.

    Reachable shops are the bot's current town and every town lower on the ladder.
    The current town shop wins when it stocks the part; otherwise the nearest
    lower-ranked shop that stocks it is used (for another brand that is its tier
    town). Crate engines, factory stock internals and non c/e parts are excluded.
    """
    shops = shopping_towns(town_id, town_name, town_ladder)
    offers: dict[int, dict[str, Any]] = {}
    for pid, part in (catalog.get("parts") or {}).items():
        if not isinstance(part, dict) or part.get("stock") or part.get("ptype") not in ("c", "e"):
            continue
        for shop in reversed(shops):          # own town first, then nearest lower-ranked shop
            if _part_sold_at(part, int(shop["town_id"])):
                offers[_int(pid)] = {"town_id": int(shop["town_id"]), "town_name": str(shop["town_name"])}
                break
    return offers


def bot_shop_stock_ids(catalog: dict[str, Any], town_id: int, town_name: str = "",
                       town_ladder: Any | None = None) -> set[int]:
    """Part ids a bot living in ``town_id`` can buy from its town and lower-ranked shops."""
    return set(bot_shop_offers(catalog, town_id, town_name, town_ladder))


def bot_shop_stock(catalog: dict[str, Any], town_id: int, town_name: str = "",
                   town_ladder: Any | None = None) -> list[dict[str, Any]]:
    """Reachable stock as part copies with the shop they are bought from attached."""
    offers = bot_shop_offers(catalog, town_id, town_name, town_ladder)
    out: list[dict[str, Any]] = []
    for pid in sorted(offers):
        part = (catalog.get("parts") or {}).get(pid)
        if part is None:
            continue
        item = dict(part)
        item["shop_town_id"] = int(offers[pid]["town_id"])
        item["shop_town_name"] = str(offers[pid]["town_name"])
        out.append(item)
    return out


def _fitted_item(raw: Any, catalog: dict[str, Any]) -> dict[str, Any] | None:
    """Normalise one fitted/spare part record (dict or id) against the catalog."""
    if isinstance(raw, dict):
        pid = _int(raw.get("part_id", raw.get("id", 0)))
        base = dict(raw)
    else:
        pid = _int(raw)
        base = {}
    part = (catalog.get("parts") or {}).get(pid)
    if part is None:
        return None
    cat = _int(base.get("cat", part["cat"]), part["cat"])
    return {
        "part_id": pid, "name": str(base.get("name") or part["name"]),
        "cat": cat, "cat_name": str(base.get("cat_name") or part["cat_name"]),
        "price": max(0, _int(base.get("price", part["cash"]), part["cash"])),
        "lid": _int(base.get("lid", part["lid"]), part["lid"]),
        "brand": _int(base.get("brand", part["brand"]), part["brand"]),
        "bought_at": (float(base["bought_at"]) if base.get("bought_at") is not None else None),
        "bought_cycle": (_int(base["bought_cycle"]) if base.get("bought_cycle") is not None else None),
        "town_id": (_int(base["town_id"]) if base.get("town_id") is not None else None),
        "town_name": str(base.get("town_name") or ""),
        "system": str(base.get("system") or ""),
        "kit": bool(base.get("kit", False)),
    }


def normalize_fitted(raw: Any, catalog: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate fitted part records; keeps one part per category (last one wins)."""
    if not isinstance(raw, list):
        return []
    by_cat: dict[int, dict[str, Any]] = {}
    for entry in raw:
        item = _fitted_item(entry, catalog)
        if item is not None:
            by_cat[item["cat"]] = item
    return [by_cat[c] for c in sorted(by_cat)]


def normalize_spares(raw: Any, catalog: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in raw:
        item = _fitted_item(entry, catalog)
        if item is None:
            continue
        if isinstance(entry, dict):
            item.update({
                "removed_at": (float(entry["removed_at"]) if entry.get("removed_at") is not None else None),
                "removed_cycle": (_int(entry["removed_cycle"]) if entry.get("removed_cycle") is not None else None),
                "replaced_by": [str(x) for x in (entry.get("replaced_by") or [])],
                "replaced_by_ids": [_int(x) for x in (entry.get("replaced_by_ids") or [])],
                "reason": str(entry.get("reason") or "Swapped out"),
            })
        else:
            item.update({"removed_at": None, "removed_cycle": None, "replaced_by": [],
                         "replaced_by_ids": [], "reason": "Swapped out"})
        out.append(item)
    if len(out) > MAX_SPARE_TRACKED:
        out = out[-MAX_SPARE_TRACKED:]
    return out


def normalize_history(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out = [dict(e) for e in raw if isinstance(e, dict)]
    if len(out) > MAX_HISTORY_TRACKED:
        out = out[-MAX_HISTORY_TRACKED:]
    return out


def fitted_ids(racer: dict[str, Any]) -> list[int]:
    out: list[int] = []
    for item in racer.get("parts_fitted") or []:
        pid = _int(item.get("part_id", item.get("id", 0))) if isinstance(item, dict) else _int(item)
        if pid:
            out.append(pid)
    return out


def owned_part_ids(racer: dict[str, Any]) -> set[int]:
    """Every part the bot has ever fitted or still holds as a spare (never buy twice)."""
    owned = set(fitted_ids(racer))
    for item in racer.get("parts_spare") or []:
        if isinstance(item, dict):
            pid = _int(item.get("part_id", item.get("id", 0)))
            if pid:
                owned.add(pid)
    for event in racer.get("parts_history") or []:
        if isinstance(event, dict):
            pid = _int(event.get("part_id", 0))
            if pid:
                owned.add(pid)
    return owned


def _effects_for(fitted: list[dict[str, Any]], catalog: dict[str, Any]) -> dict[str, float]:
    eff = {k: 0.0 for k in EFFECT_KEYS}
    for item in fitted:
        part = (catalog.get("parts") or {}).get(_int(item.get("part_id")))
        if not part:
            continue
        for key, val in (part.get("effects") or {}).items():
            if key in eff:
                eff[key] += _float(val)
    return eff


def _active_system(fitted: list[dict[str, Any]], catalog: dict[str, Any]) -> int:
    cats = {_int(item.get("cat")) for item in fitted}
    systems = catalog.get("systems") or DEFAULT_SYSTEMS
    for sid in (2, 3):
        if any(c in cats for c in systems.get(sid, [])):
            return sid
    return 1


def compute_car_stats(stock_weight: float, stock_hp: float, stock_rt: float, stock_et_offset: float,
                      fitted: list[dict[str, Any]], catalog: dict[str, Any]) -> dict[str, Any]:
    """Mock car performance from stock numbers plus fitted parts.

    With no fitted parts every value is identical to the stock roster formula.
    Parts are summed from mock/parts.json effects: torque / airflow / redline /
    displacement / compression / FI boost raise hp, weight_lb changes weight,
    grip_add and stick_add shrink the ET offset (launch), and bracket ET and trap
    speed use the roster's existing cube-root formulas. All placeholder numbers.
    """
    eff = _effects_for(fitted, catalog)
    system = _active_system(fitted, catalog)
    stock_weight = max(1.0, _float(stock_weight, 3000.0))
    stock_hp = max(1.0, _float(stock_hp, 150.0))
    stock_rt = max(0.0, _float(stock_rt, 0.6))
    stock_et_offset = max(0.0, _float(stock_et_offset, 0.2))

    fi_mult = 0.0
    if system in (2, 3):
        default_psi = eff["default_psi"] if eff["default_psi"] > 0 else (6.0 if system == 2 else 5.0)
        max_psi = eff["max_psi"] if eff["max_psi"] > 0 else default_psi
        boost = max(0.0, min(default_psi, max_psi))
        flow = eff["turbo_flow"] if eff["turbo_flow"] > 0 else (10.0 if system == 2 else 8.0)
        # One atmosphere is ~14.7 psi; a 30-flow turbo at 12 psi is roughly +70% power.
        fi_mult = 0.020 * boost * (flow / 10.0)
    power_mult = (1.0 + eff["torque_pct"] + 0.004 * eff["air_flow_add"] + 0.0015 * eff["fuel_flow_add"]
                  + 0.00003 * eff["redline_add"] + 0.25 * eff["disp_add"] + 0.01 * eff["compression"]
                  + fi_mult + eff["air_hpi"])
    power_mult = max(0.5, power_mult)
    weight = max(1200.0, stock_weight + eff["weight_lb"])
    hp = round(max(30.0, stock_hp * power_mult), 2)
    bt = round(((weight / hp) ** (1.0 / 3.0)) * 5.825, 3)
    ts = round(((hp / weight) ** (1.0 / 3.0)) * 234.0, 2)
    traction = min(0.35, max(0.0, eff["grip_add"] * 1.2 + eff["stick_add"] * 0.0012))
    et_offset = round(max(0.03, stock_et_offset * (1.0 - traction)), 3)
    et = round(bt + et_offset, 3)
    rt = round(stock_rt, 3)
    # Nitrous: a complete bottle (category 112) + jets/fogger (category 103) adds a mock shot
    # when the bottle has fuel. Candidate scoring assumes a full bottle; race use is per tank.
    n_shot = round(eff["nitrous_shot"], 2) if eff["nitrous_tank"] > 0 and eff["nitrous_shot"] > 0 else 0.0
    n_tank = round(eff["nitrous_tank"], 2) if n_shot > 0 else 0.0
    n_bottles = max(1, int(round(eff["nitrous_bottles"]))) if n_tank > 0 else 0
    if n_shot > 0:
        boosted = nitrous.boost_stats(weight, hp, et_offset, n_shot, 1.0)
        hp_n, et_n, ts_n = boosted["hp"], boosted["et"], boosted["ts"]
    else:
        hp_n, et_n, ts_n = hp, et, ts
    return {
        "weight": round(weight, 2), "hp": hp, "rt": rt, "et_offset": et_offset,
        "bt": bt, "et": et, "ts": ts, "total": round(rt + et - bt, 3),
        "heads_up_total": round(rt + et, 3), "system": system,
        "system_name": SYSTEM_LABELS.get(system, "NA / headers"),
        "power_mult": round(power_mult, 4), "traction": round(traction, 4), "effects": eff,
        "nitrous_shot": n_shot, "nitrous_tank": n_tank, "nitrous_bottles": n_bottles,
        "hp_nitrous": round(hp_n, 2), "et_nitrous": round(et_n, 3), "ts_nitrous": round(ts_n, 2),
    }


def effective_stats(stats: dict[str, Any]) -> dict[str, Any]:
    """Stats as a bot would run them with a full nitrous bottle (used for upgrade scoring)."""
    if float(stats.get("nitrous_shot", 0.0) or 0.0) > 0 and float(stats.get("nitrous_tank", 0.0) or 0.0) > 0:
        out = dict(stats)
        out["hp"] = stats.get("hp_nitrous", stats.get("hp", 0.0))
        out["et"] = stats.get("et_nitrous", stats.get("et", 0.0))
        out["ts"] = stats.get("ts_nitrous", stats.get("ts", 0.0))
        return out
    return stats


def apply_stats_to_racer(racer: dict[str, Any], catalog: dict[str, Any]) -> dict[str, Any]:
    """Recompute and store a racer's effective car numbers from stock fields + fitted parts."""
    fitted = normalize_fitted(racer.get("parts_fitted"), catalog)
    stock_weight = _float(racer.get("stock_weight", racer.get("weight", 3000.0)), 3000.0)
    stock_hp = _float(racer.get("stock_hp", racer.get("hp", 150.0)), 150.0)
    stock_rt = _float(racer.get("stock_rt", racer.get("rt", 0.6)), 0.6)
    stock_et_offset = _float(racer.get("stock_et_offset", racer.get("et_offset", 0.2)), 0.2)
    old_tank = _float(racer.get("nitrous_tank", 0.0))
    old_remaining = racer.get("nitrous_remaining")
    stats = compute_car_stats(stock_weight, stock_hp, stock_rt, stock_et_offset, fitted, catalog)
    racer["parts_fitted"] = fitted
    racer["stock_weight"] = stock_weight
    racer["stock_hp"] = stock_hp
    racer["stock_rt"] = round(stock_rt, 3)
    racer["stock_et_offset"] = round(stock_et_offset, 3)
    for key in ("weight", "hp", "rt", "et_offset", "bt", "et", "ts"):
        racer[key] = stats[key]
    racer["total"] = stats["total"]
    racer["car_system"] = stats["system"]
    racer["car_system_name"] = stats["system_name"]
    new_tank = _float(stats.get("nitrous_tank", 0.0))
    racer["nitrous_shot"] = _float(stats.get("nitrous_shot", 0.0))
    racer["nitrous_tank"] = new_tank
    racer["nitrous_bottles"] = _int(stats.get("nitrous_bottles", 0))
    if new_tank <= 0:
        racer["nitrous_remaining"] = 0.0
    elif old_tank != new_tank or old_remaining is None:
        # A new or different bottle arrives full.
        racer["nitrous_remaining"] = round(new_tank, 3)
    else:
        racer["nitrous_remaining"] = round(max(0.0, min(new_tank, _float(old_remaining, new_tank))), 3)
    return stats


def _fit_record(part: dict[str, Any], town_id: int | None = None, town_name: str = "",
                now: float | None = None, cycle: int | None = None, system_name: str = "",
                kit: bool = False) -> dict[str, Any]:
    return {
        "part_id": _int(part["id"]), "name": str(part["name"]), "cat": _int(part["cat"]),
        "cat_name": str(part.get("cat_name", "")), "price": max(0, _int(part.get("cash", 0))),
        "lid": _int(part.get("lid", 100), 100), "brand": _int(part.get("brand", 66), 66),
        "bought_at": (float(now) if now is not None else None),
        "bought_cycle": (int(cycle) if cycle is not None else None),
        "town_id": (int(town_id) if town_id is not None else None),
        "town_name": str(town_name), "system": str(system_name), "kit": bool(kit),
    }


def _candidate(racer: dict[str, Any], catalog: dict[str, Any], cur_stats: dict[str, Any],
               cur_map: dict[int, dict[str, Any]], new_parts: list[dict[str, Any]],
               bias: str, rng: random.Random, kind: str, system_id: int,
               replace_cats: set[int] | None = None) -> dict[str, Any] | None:
    """Build one hypothetical build, score it for the bot, or return None if it is not faster."""
    if replace_cats is None:
        replace_cats = set()
    new_map: dict[int, dict[str, Any]] = {}
    removed_cats: set[int] = set()
    for cat, item in cur_map.items():
        if cat in replace_cats:
            removed_cats.add(cat)
            continue
        new_map[cat] = item
    for part in new_parts:
        cat = _int(part["cat"])
        cat_def = (catalog.get("categories") or {}).get(cat, {})
        old = new_map.pop(cat, None)
        if old is not None:
            removed_cats.add(cat)
        for conflict in cat_def.get("conflicts", []):
            if conflict in new_map:
                new_map.pop(conflict, None)
                removed_cats.add(conflict)
        new_map[cat] = _fit_record(part)
    # Requirements are checked across the resulting build.
    for part in new_parts:
        cat_def = (catalog.get("categories") or {}).get(_int(part["cat"]), {})
        for req in cat_def.get("req", []):
            if req not in new_map:
                return None
    new_fitted = [new_map[c] for c in sorted(new_map)]
    new_stats = compute_car_stats(racer.get("stock_weight", racer.get("weight", 3000.0)),
                                  racer.get("stock_hp", racer.get("hp", 150.0)),
                                  racer.get("stock_rt", racer.get("rt", 0.6)),
                                  racer.get("stock_et_offset", racer.get("et_offset", 0.2)),
                                  new_fitted, catalog)
    cur_eff = effective_stats(cur_stats)
    new_eff = effective_stats(new_stats)
    et_gain = float(cur_eff["et"]) - float(new_eff["et"])
    ts_gain = float(new_eff["ts"]) - float(cur_eff["ts"])
    hp_gain = float(new_eff["hp"]) - float(cur_eff["hp"])
    # Grip-only parts (tires, wheels, springs) lower ET without adding power or
    # trap speed, so an ET improvement alone is enough to make a part an upgrade.
    if et_gain < 0.002:
        return None
    base = et_gain * 1000.0 + max(0.0, ts_gain) * 6.0 + max(0.0, hp_gain) * 0.08
    if base <= 0:
        return None
    # Bias: chase the effect signature this bot likes, with per-cycle random jitter.
    power_sig = 0.0
    launch_sig = 0.0
    light_sig = 0.0
    for part in new_parts:
        eff = part.get("effects") or {}
        power_sig += (max(0.0, _float(eff.get("torque_pct"))) * 100.0
                      + max(0.0, _float(eff.get("redline_add"))) / 100.0
                      + max(0.0, _float(eff.get("air_flow_add"))) * 0.6
                      + max(0.0, _float(eff.get("fuel_flow_add"))) * 0.25
                      + max(0.0, _float(eff.get("disp_add"))) * 8.0
                      + (max(0.0, _float(eff.get("max_psi"))) * 2.0 if system_id in (2, 3) else 0.0)
                      + max(0.0, _float(eff.get("air_hpi"))) * 150.0)
        launch_sig += max(0.0, _float(eff.get("grip_add"))) * 100.0 + max(0.0, _float(eff.get("stick_add"))) * 0.35
        light_sig += max(0.0, -_float(eff.get("weight_lb"))) * 0.45
        power_sig += max(0.0, _float(eff.get("nitrous_shot"))) * 1.2
    total_sig = power_sig + launch_sig + light_sig + 1.0
    if bias == "power":
        bias_mult = 1.05 + 0.55 * power_sig / total_sig
    elif bias == "launch":
        bias_mult = 1.05 + 0.65 * launch_sig / total_sig
    elif bias == "lightweight":
        bias_mult = 1.05 + 0.65 * light_sig / total_sig
    else:
        bias_mult = 1.0 + 0.18 * (power_sig + launch_sig + light_sig) / total_sig
    jitter = rng.uniform(0.65, 1.35)
    score = base * bias_mult * jitter
    price = sum(max(0, _int(p.get("cash", 0))) for p in new_parts)
    names = [str(p["name"]) for p in new_parts]
    actual_system = int(new_stats.get("system", 1) or 1)
    sys_name = SYSTEM_LABELS.get(actual_system, "NA / headers")
    is_nitrous = any(_int(p.get("cat")) in (nitrous.NITROUS_TANK_CAT, nitrous.NITROUS_SHOT_CAT)
                     for p in new_parts)
    if kind == "nitrous":
        label = "Nitrous kit: %s" % " + ".join(names)
    elif kind == "kit":
        label = "%s kit: %s" % (sys_name, " + ".join(names))
    else:
        label = names[0]
    return {
        "kind": kind, "system": actual_system, "system_name": sys_name, "parts": new_parts,
        "part_ids": [_int(p["id"]) for p in new_parts], "names": names, "label": label,
        "remove_cats": replace_cats | removed_cats, "price": price, "cost": price,
        "new_fitted": new_fitted, "new_stats": new_stats, "et_gain": round(et_gain, 4),
        "ts_gain": round(ts_gain, 3), "hp_gain": round(hp_gain, 2), "score": round(score, 4),
        "is_nitrous": bool(is_nitrous),
    }


def upgrade_candidates(racer: dict[str, Any], catalog: dict[str, Any], town_id: int,
                       rng: random.Random, town_name: str = "",
                       town_ladder: Any | None = None) -> list[dict[str, Any]]:
    """Every faster upgrade the bot can buy now from its town and lower-ranked shops.

    Single parts and complete FI kits are built from every reachable shop; each part
    copy carries ``shop_town_id`` / ``shop_town_name`` so the purchase is booked at
    the shop it actually comes from.
    """
    if not catalog or not catalog.get("loaded"):
        return []
    fitted = normalize_fitted(racer.get("parts_fitted"), catalog)
    cur_map = {int(item["cat"]): item for item in fitted}
    cur_stats = compute_car_stats(racer.get("stock_weight", racer.get("weight", 3000.0)),
                                  racer.get("stock_hp", racer.get("hp", 150.0)),
                                  racer.get("stock_rt", racer.get("rt", 0.6)),
                                  racer.get("stock_et_offset", racer.get("et_offset", 0.2)),
                                  fitted, catalog)
    system = int(cur_stats["system"])
    bias = normalize_bias(racer.get("build_bias"), _int(racer.get("id")))
    owned = owned_part_ids(racer)
    offers = bot_shop_offers(catalog, town_id, town_name, town_ladder)
    shop_parts: list[dict[str, Any]] = []
    for pid in sorted(offers):
        part = (catalog.get("parts") or {}).get(pid)
        if part is None:
            continue
        item = dict(part)
        item["shop_town_id"] = int(offers[pid]["town_id"])
        item["shop_town_name"] = str(offers[pid]["town_name"])
        shop_parts.append(item)
    systems = catalog.get("systems") or DEFAULT_SYSTEMS
    sys_of_cat = catalog.get("systems_of_cat") or {}
    candidates: list[dict[str, Any]] = []

    # Normal single parts (all non-FI categories), plus single FI slot swaps when the
    # car already has that forced-induction system fitted.
    for part in shop_parts:
        pid = _int(part["id"])
        if pid in owned or part.get("stock") or part.get("ptype") not in ("c", "e"):
            continue
        cat = _int(part["cat"])
        s_cat = int(sys_of_cat.get(cat, 0) or 0)
        if s_cat in FI_SINGLE_ALLOWED and system != s_cat:
            continue                      # needs the complete kit when the system is not fitted
        if cat == 23:                     # boost controller has no direct effect in this mock model
            continue
        if s_cat == 1 and system in FI_SINGLE_ALLOWED:
            continue                      # headers would mean stripping the FI kit (a downgrade)
        if not part.get("effects"):
            continue
        cand = _candidate(racer, catalog, cur_stats, cur_map, [part], bias, rng, "part", system if s_cat in FI_SINGLE_ALLOWED else 1)
        if cand is not None:
            candidates.append(cand)

    # Complete forced-induction kits when that system is not already fitted.
    for sysid in FI_SINGLE_ALLOWED:
        if system == sysid:
            continue
        cats = systems.get(sysid, [])
        if not cats:
            continue
        options: list[list[dict[str, Any]]] = []
        for cid in cats:
            opts = [p for p in shop_parts
                    if _int(p["cat"]) == cid and _int(p["id"]) not in owned and not p.get("stock")]
            if not opts:
                options = []
                break
            options.append(opts)
        if not options:
            continue
        replace: set[int] = set()
        for sid in (2, 3):
            if sid != sysid:
                replace.update(systems.get(sid, []))
        replace.update(systems.get(1, []))
        for combo in itertools.product(*options):
            if len({_int(p["id"]) for p in combo}) != len(combo):
                continue
            cand = _candidate(racer, catalog, cur_stats, cur_map, list(combo), bias, rng,
                              "kit", sysid, replace_cats=replace)
            if cand is not None:
                candidates.append(cand)

    # Complete nitrous kits (bottle + jets/fogger) when neither component is fitted yet.
    # If one component is already fitted, the single-part loop above can add the other.
    if nitrous.NITROUS_TANK_CAT not in cur_map and nitrous.NITROUS_SHOT_CAT not in cur_map:
        tanks = [p for p in shop_parts
                 if _int(p["cat"]) == nitrous.NITROUS_TANK_CAT and _int(p["id"]) not in owned
                 and not p.get("stock")]
        shots = [p for p in shop_parts
                 if _int(p["cat"]) == nitrous.NITROUS_SHOT_CAT and _int(p["id"]) not in owned
                 and not p.get("stock")]
        for tank, jet in itertools.product(tanks, shots):
            cand = _candidate(racer, catalog, cur_stats, cur_map, [tank, jet], bias, rng,
                              "nitrous", system)
            if cand is not None:
                candidates.append(cand)
    return candidates


def choose_candidate(racer: dict[str, Any], catalog: dict[str, Any], town_id: int,
                     budget: int, rng: random.Random,
                     kinds: tuple[str, ...] | None = None, town_name: str = "",
                     town_ladder: Any | None = None) -> dict[str, Any] | None:
    """Pick a faster upgrade the bot can afford, weighted by fit to its build bias."""
    budget = int(budget)
    if budget <= 0:
        return None
    affordable = [c for c in upgrade_candidates(racer, catalog, town_id, rng, town_name=town_name,
                                                 town_ladder=town_ladder)
                  if int(c["cost"]) <= budget and (kinds is None or c["kind"] in kinds)]
    if not affordable:
        return None
    weights = [max(0.05, float(c["score"])) ** 1.7 for c in affordable]
    total = sum(weights)
    roll = rng.random() * total
    acc = 0.0
    for cand, w in zip(affordable, weights):
        acc += w
        if roll <= acc:
            return cand
    return affordable[-1]


def _apply_candidate(racer: dict[str, Any], cand: dict[str, Any], catalog: dict[str, Any],
                     town_id: int, town_name: str, now: float, cycle: int) -> list[dict[str, Any]]:
    """Fit one chosen candidate, move replaced parts to spares and record the history."""
    old_map = {int(item["cat"]): item for item in normalize_fitted(racer.get("parts_fitted"), catalog)}
    remove_cats = {int(c) for c in cand.get("remove_cats") or set()}
    removed = [old_map[c] for c in sorted(old_map) if c in remove_cats]
    new_names = list(cand["names"])
    new_ids = list(cand["part_ids"])
    action = "replaced" if removed else "installed"
    is_nitro = bool(cand.get("is_nitrous"))
    is_kit = cand["kind"] in ("kit", "nitrous")
    if cand["kind"] == "nitrous":
        reason = "Installed %s" % cand["label"]
    elif cand["kind"] == "kit":
        reason = "Switched to complete %s kit" % cand["system_name"]
    else:
        reason = "Upgraded with %s" % ", ".join(new_names)
    spares = list(racer.get("parts_spare") or [])
    for item in removed:
        spare = dict(item)
        spare.update({
            "removed_at": float(now), "removed_cycle": int(cycle),
            "replaced_by": new_names, "replaced_by_ids": new_ids, "reason": reason,
        })
        spares.append(spare)
    if len(spares) > MAX_SPARE_TRACKED:
        spares = spares[-MAX_SPARE_TRACKED:]
    racer["parts_spare"] = spares

    default_shop_id = _int(town_id)
    default_shop_name = str(town_name or "")
    shop_for: dict[int, tuple[int, str]] = {}
    for part in cand.get("parts") or []:
        pid = _int(part.get("id", 0))
        sid = _int(part.get("shop_town_id"), default_shop_id) if part.get("shop_town_id") is not None else default_shop_id
        sname = str(part.get("shop_town_name") or default_shop_name)
        shop_for[pid] = (sid, sname)
    new_id_set = set(new_ids)
    now_fitted = [dict(item) for item in cand["new_fitted"]]
    for item in now_fitted:
        pid = _int(item["part_id"])
        if pid in new_id_set:
            sid, sname = shop_for.get(pid, (default_shop_id, default_shop_name))
            item.update({
                "bought_at": float(now), "bought_cycle": int(cycle), "town_id": sid,
                "town_name": sname, "system": str(cand["system_name"]),
                "kit": bool(is_kit),
            })
    racer["parts_fitted"] = now_fitted

    history = list(racer.get("parts_history") or [])
    next_seq = max([_int(e.get("seq", 0)) for e in history if isinstance(e, dict)] + [0]) + 1
    purchases: list[dict[str, Any]] = []
    old_summary = [{"part_id": _int(o["part_id"]), "name": str(o["name"]), "cat": _int(o["cat"]),
                    "cat_name": str(o.get("cat_name", ""))} for o in removed]
    for idx, part in enumerate(cand["parts"]):
        pid = _int(part["id"])
        price = max(0, _int(part.get("cash", 0)))
        shop_id, shop_name = shop_for.get(pid, (default_shop_id, default_shop_name))
        shop_label = "%s Parts Shop" % shop_name if shop_name else "the town shop"
        old_for_event = old_summary if idx == 0 else []
        note_tail = ""
        if idx == 0 and old_summary:
            note_tail = " (swapped out %s)" % ", ".join(o["name"] for o in old_summary)
        event = {
            "seq": next_seq, "at": float(now), "cycle": int(cycle), "action": action,
            "part_id": pid, "name": str(part["name"]), "cat": _int(part["cat"]),
            "cat_name": str(part.get("cat_name", "")), "price": price,
            "town_id": shop_id, "town_name": shop_name,
            "shop_name": "%s Parts Shop" % shop_name if shop_name else "Town Parts Shop",
            "system": str(cand["system_name"]), "kit": bool(is_kit),
            "old_parts": old_for_event,
            "note": ("Bought %s for $%d at %s%s" % (part["name"], price, shop_label, note_tail)),
        }
        history.append(event)
        next_seq += 1
        purchases.append({
            "bot_id": _int(racer.get("id")), "part_id": pid, "name": str(part["name"]),
            "cat": _int(part["cat"]), "cat_name": str(part.get("cat_name", "")),
            "price": int(price), "town_id": shop_id, "town_name": shop_name,
            "shop_name": "%s Parts Shop" % shop_name if shop_name else "Town Parts Shop",
            "system": str(cand["system_name"]), "kit": bool(is_kit),
            "action": action, "swapped_out": [o["name"] for o in old_summary] if idx == 0 else [],
            "at": float(now), "cycle": int(cycle), "old_parts": old_for_event,
            "kit_label": (str(cand["label"]) if is_nitro else str(cand["system_name"])) if is_kit else "",
        })
    if len(history) > MAX_HISTORY_TRACKED:
        history = history[-MAX_HISTORY_TRACKED:]
    racer["parts_history"] = history
    apply_stats_to_racer(racer, catalog)
    return purchases


def merge_fitted_parts(fitted: Any, incoming: Any, catalog: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Merge parts that arrive with a bought/traded car into an existing fitted build.

    Returns ``(new_fitted, incoming_kept, removed_bot_parts)``.  Incoming parts from
    the same category replace the bot's part, conflicts drop the bot's part, and a
    complete turbo/supercharger set replaces the bot's other forced-induction system
    (and headers), as the garage system wizard does.  Factory stock internals and
    unknown ids are ignored.  Nothing is mutated here.
    """
    parts_table = (catalog or {}).get("parts") or {}
    systems = (catalog or {}).get("systems") or DEFAULT_SYSTEMS
    cur = normalize_fitted(fitted, catalog) if catalog else []
    cur_map = {int(item["cat"]): item for item in cur}
    inc_by_cat: dict[int, dict[str, Any]] = {}
    for raw in (incoming or []):
        if isinstance(raw, dict):
            pid = _int(raw.get("part_id", raw.get("id", 0)))
        else:
            pid = _int(raw)
        part = parts_table.get(pid)
        if part is None or part.get("stock") or str(part.get("ptype", "c")) not in ("c", "e"):
            continue
        cat = _int(part["cat"])
        if cat <= 0:
            continue
        item = _fit_record(part)
        item["town_name"] = "Used Cars"
        inc_by_cat[cat] = item
    inc_items = [inc_by_cat[c] for c in sorted(inc_by_cat)]
    if not inc_items:
        return cur, [], []
    inc_sys = _active_system(inc_items, catalog)
    cur_sys = _active_system(cur, catalog)
    inc_cats = {int(i["cat"]) for i in inc_items}
    skip_incoming: set[int] = set()
    if inc_sys == 1 and cur_sys in (2, 3):
        # The car brings no FI system of its own (maybe just headers): keep the bot's kit.
        skip_incoming.update(set(systems.get(1, [])) & inc_cats)
    kept = [i for i in inc_items if int(i["cat"]) not in skip_incoming]
    drop: set[int] = set()
    if inc_sys in (2, 3):
        for sid in (1, 2, 3):
            if sid != inc_sys:
                drop.update(int(c) for c in systems.get(sid, []))
    for item in kept:
        cat = int(item["cat"])
        cat_def = (catalog.get("categories") or {}).get(cat, {})
        drop.add(cat)
        drop.update(int(c) for c in cat_def.get("conflicts", []))
    # Requirements are checked against the resulting build (all parts of one real car
    # satisfy them; a partial snapshot could not).
    while True:
        trial: dict[int, dict[str, Any]] = {c: v for c, v in cur_map.items() if c not in drop}
        for item in kept:
            trial[int(item["cat"])] = item
        missing = []
        for item in kept:
            cat_def = (catalog.get("categories") or {}).get(int(item["cat"]), {})
            if any(int(req) not in trial for req in cat_def.get("req", [])):
                missing.append(int(item["cat"]))
        if not missing:
            break
        bad = set(missing)
        for cid in missing:
            drop.discard(cid)          # leave the bot's own part in that slot if it had one
        kept = [i for i in kept if int(i["cat"]) not in bad]
        if not kept:
            return cur, [], []
    new_map: dict[int, dict[str, Any]] = {c: v for c, v in cur_map.items() if c not in drop}
    for item in kept:
        new_map[int(item["cat"])] = item
    incoming_ids = {int(i["part_id"]) for i in kept}
    removed = [cur_map[c] for c in sorted(cur_map)
               if c in drop and int(cur_map[c]["part_id"]) not in incoming_ids]
    return [new_map[c] for c in sorted(new_map)], kept, removed


def merge_parts_into_racer(racer: dict[str, Any], incoming: Any, catalog: dict[str, Any],
                           now: float | None = None, cycle: int | None = None,
                           reason: str = "Replaced by parts that came with a used car") -> dict[str, Any]:
    """Give a bot the installed parts that came with a car it bought or traded for.

    Replaced or conflicting parts the bot already had move to its spare parts (never
    duplicated); the bot's stats are recomputed.  Returns the parts added and removed.
    """
    if not catalog or not catalog.get("loaded"):
        return {"added": [], "added_ids": [], "removed": []}
    fitted = normalize_fitted(racer.get("parts_fitted"), catalog)
    new_fitted, kept, removed = merge_fitted_parts(fitted, incoming, catalog)
    if not kept and not removed:
        return {"added": [], "added_ids": [], "removed": []}
    spares = list(racer.get("parts_spare") or [])
    spare_ids = {_int(s.get("part_id", s.get("id", 0))) for s in spares if isinstance(s, dict)}
    fit_ids = {_int(i["part_id"]) for i in new_fitted}
    new_names = [str(i["name"]) for i in kept]
    new_ids = [int(i["part_id"]) for i in kept]
    for old in removed:
        pid = _int(old["part_id"])
        if pid in fit_ids or pid in spare_ids:
            continue
        spare = dict(old)
        spare.update({
            "removed_at": (float(now) if now is not None else None),
            "removed_cycle": (int(cycle) if cycle is not None else None),
            "replaced_by": new_names, "replaced_by_ids": new_ids, "reason": reason,
        })
        spares.append(spare)
        spare_ids.add(pid)
    if len(spares) > MAX_SPARE_TRACKED:
        spares = spares[-MAX_SPARE_TRACKED:]
    racer["parts_spare"] = spares
    racer["parts_fitted"] = new_fitted
    apply_stats_to_racer(racer, catalog)
    return {
        "added": new_names, "added_ids": new_ids,
        "removed": [str(o["name"]) for o in removed],
    }


def savings_goal_for(racer: dict[str, Any], catalog: dict[str, Any], town_id: int, town_name: str = "",
                     next_home_fee: int = 0, town_ladder: Any | None = None) -> int:
    """Cash a bot is banking toward right now: 0 when it is free to spend.

    Home savers bank the next neighborhood's cash move-in fee. Kit savers bank
    the cheapest complete turbo/supercharger kit reachable from their town,
    falling back to the next home fee where no kit is sold (for example Toreno).
    A kit saver that already has a turbo or supercharger fitted has reached its
    goal and spends freely again (0), as AMBITION_INFO says. Free spenders
    always return 0. Milestone 51: PlayerSim also uses this goal to keep a bot
    that is short of its goal out of cash Rivals races, so the savings it is
    banking cannot be lost at the Strip before it can buy the kit or home.
    """
    ambition = ambition_for(_int(racer.get("id")))
    if ambition == "spender":
        return 0
    home_goal = max(0, _int(next_home_fee))
    if ambition == "home":
        return home_goal
    fitted = normalize_fitted(racer.get("parts_fitted"), catalog)
    if _active_system(fitted, catalog or {}) in FI_SINGLE_ALLOWED:
        return 0
    kit_cost = cheapest_fi_kit_cost(catalog or {}, fitted, _int(town_id), town_name=town_name,
                                    town_ladder=town_ladder)
    return int(kit_cost if kit_cost > 0 else home_goal)


def buy_parts_for_bot(racer: dict[str, Any], catalog: dict[str, Any], town_id: int, town_name: str,
                      now: float, cycle: int, rng: random.Random,
                      max_parts: int = MAX_PARTS_PER_BOUNDARY,
                      next_home_fee: int = 0, town_ladder: Any | None = None) -> dict[str, Any]:
    """Let one bot buy up to ``max_parts`` upgrades; mutates racer/wallet.

    Reachable shops are the bot's current town and any town lower on the neighborhood
    ladder (``town_ladder``, lowest rank first; defaults to Toreno..Diamond Point).
    Each purchase is recorded at the shop it came from. A bot with an active savings
    goal (see AMBITION_INFO) keeps its whole wallet until it can afford the goal; once
    the goal is reached the reserve is released and the normal weighted shop pick
    runs (where a complete FI kit has a very high weight).
    """
    wallet = max(0, _int(racer.get("wallet", 0)))
    result: dict[str, Any] = {"purchases": [], "spent": 0, "reserve": 0, "skipped": "", "goal": 0,
                              "ambition": ""}
    if wallet <= 0 or not catalog or not catalog.get("loaded"):
        result["skipped"] = "no cash" if wallet <= 0 else "no parts catalog"
        return result
    if rng.random() < WINDOW_SHOP_CHANCE:
        result["skipped"] = "window shopping"
        return result
    rid = _int(racer.get("id"))
    style = str(racer.get("style") or "grinder")
    ambition = ambition_for(rid)
    result["ambition"] = ambition
    fitted = normalize_fitted(racer.get("parts_fitted"), catalog)
    kit_cost = cheapest_fi_kit_cost(catalog, fitted, town_id, town_name=town_name, town_ladder=town_ladder)
    goal = savings_goal_for(racer, catalog, town_id, town_name, next_home_fee=next_home_fee,
                            town_ladder=town_ladder)
    # While still short of the goal, bank everything. At or above it, release the
    # reserve so the shopping step can buy the goal (home purchases already happened
    # earlier at this boundary).
    if goal > wallet:
        result["goal"] = int(goal)
        result["reserve"] = int(goal)
        result["skipped"] = "saving toward goal"
        return result
    # A kit saver that just reached its target buys the complete kit first.
    kit_goal_due = bool(ambition == "kit" and goal > 0 and kit_cost > 0 and goal == kit_cost)
    reserve = 0
    if goal > 0:
        result["goal"] = int(goal)
    elif rid in economy.STRIP_REGULAR_IDS and economy.activity_for(racer, cycle) == "rivals":
        stake = economy.style_stake(style)
        if wallet >= stake and rng.random() < RIVALS_RESERVE_CHANCE:
            reserve = stake
    if rng.random() < THRIFT_RESERVE_CHANCE:
        reserve = min(wallet, reserve + rng.randint(10, 40))
    result["reserve"] = int(reserve)
    purchases: list[dict[str, Any]] = []
    spent = 0
    for _ in range(max(0, int(max_parts))):
        budget = int(racer.get("wallet", wallet)) - reserve
        if budget <= 0:
            break
        if kit_goal_due:
            cand = choose_candidate(racer, catalog, town_id, budget, rng, kinds=("kit",),
                                    town_name=town_name, town_ladder=town_ladder)
            kit_goal_due = False
            if cand is None:
                cand = choose_candidate(racer, catalog, town_id, budget, rng, town_name=town_name,
                                        town_ladder=town_ladder)
        else:
            cand = choose_candidate(racer, catalog, town_id, budget, rng, town_name=town_name,
                                    town_ladder=town_ladder)
        if cand is None:
            break
        bought = _apply_candidate(racer, cand, catalog, town_id, town_name, now, cycle)
        cost = sum(int(p["price"]) for p in bought)
        racer["wallet"] = max(0, int(racer.get("wallet", wallet)) - cost)
        spent += cost
        purchases.extend(bought)
    result["purchases"] = purchases
    result["spent"] = int(spent)
    if not purchases:
        result["skipped"] = result["skipped"] or "no affordable faster part in reachable shops"
    return result


def cheapest_fi_kit_cost(catalog: dict[str, Any], fitted: list[dict[str, Any]], town_id: int,
                         town_name: str = "", town_ladder: Any | None = None) -> int:
    """Cheapest complete forced-induction kit reachable from town for an NA car (0 if none).

    Reachable shops are the bot's current town and every town lower on the ladder.
    """
    if not catalog or not catalog.get("loaded"):
        return 0
    if _active_system(fitted, catalog) in FI_SINGLE_ALLOWED:
        return 0
    shop_ids = bot_shop_stock_ids(catalog, town_id, town_name, town_ladder)
    systems = catalog.get("systems") or DEFAULT_SYSTEMS
    best = 0
    for sysid in FI_SINGLE_ALLOWED:
        total = 0
        possible = True
        for cid in systems.get(sysid, []):
            prices = [max(0, _int(p.get("cash", 0))) for pid, p in (catalog.get("parts") or {}).items()
                      if pid in shop_ids and _int(p.get("cat")) == cid and not p.get("stock")]
            if not prices:
                possible = False
                break
            total += min(prices)
        if possible and total > 0 and (best == 0 or total < best):
            best = total
    return best


def part_history_text(event: dict[str, Any]) -> str:
    """Short human-readable line for one history event (used in logs/tests)."""
    name = str(event.get("name", "part"))
    old = event.get("old_parts") or []
    if old:
        return "%s -> %s" % (", ".join(str(o.get("name", "old part")) for o in old), name)
    return "installed %s" % name
