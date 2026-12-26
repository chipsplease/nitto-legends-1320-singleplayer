"""Used Cars (classifieds) helpers for the simulated players (mock, Milestone 48).

The original client (1003 SWF) shows how its server-side Used Cars lot worked:

* a car is listed for six days for a non-refundable listing fee, and is locked
  (``lk="1"``) in the garage so it cannot be raced or modified meanwhile;
* the seller may allow cash offers only or also trade offers, and may put a
  password on a private listing;
* when a car sells, the seller pays a commission (a percentage of the sale
  price) and the buyer pays the listing price;
* accepted trades swap the two listed cars for a flat secure-trade fee;
* listings end as Listed, Expired, Sold, Traded or Retracted.

The original fee amounts were server-side and are not in the client, so the
numbers in ``mock/world.json`` (``usedcar``) are editable mock placeholders.
This module holds the shared pure helpers: config loading, model facts, bot
asking prices, the dealer-style car node for a listing, and password hashing.
The live market state lives in ``PlayerSim`` (``sim/playersim.py``).
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as _xml_text_escape

import carshop

ROOT = Path(__file__).resolve().parent.parent
WORLD_PATH = ROOT / "mock" / "world.json"

# Listing status names/codes match classes.mc.UCListing.listingStatusName.
STATUS_CODES: dict[str, int] = {
    "listed": 1, "expired": 2, "sold": 3, "traded": 4, "retracted": 5,
}
# Trade-offer status names/codes match classes.mc.UCMyTradesSent.tradeStatusName.
TRADE_STATUS_CODES: dict[str, int] = {
    "pending": 1, "accepted": 2, "declined": 3, "sold": 4, "traded": 5,
    "expired": 6, "retracted": 7,
}
ACTIVE_STATUSES = frozenset({"listed"})
CLOSED_STATUSES = frozenset({"expired", "sold", "traded", "retracted"})
# Synthetic account-car id range for listing snapshots (used by gettworacerscars
# when the client draws the two cars of a trade offer).  Real account cars are
# small ids and bot virtual cars start at 90000, so this range cannot collide.
ACI_BASE = 7000000

# Bot pacing (mock, user-visible only through listings and their timing).
USEDCAR_RELOAD_GRACE_SECONDS = 5.0   # after loading a save, give bots a moment before listing
BOT_RELIST_COOLDOWN_SECONDS = 600.0
BOT_FIRST_BUY_DELAY_MIN = 15.0
BOT_FIRST_BUY_DELAY_SPAN = 75.0
BOT_BUY_CHECK_MIN = 75.0
BOT_BUY_CHECK_SPAN = 60.0

DEFAULT_CONFIG: dict[str, Any] = {
    "listing_fee": 50,
    "member_listing_fee": 25,
    "sale_fee_pct": 5.0,
    "member_sale_fee_pct": 3.0,
    "trade_fee": 100,
    "member_trade_fee": 50,
    "listing_days": 6,
}


def _cfg_int(raw: dict[str, Any], key: str, default: int) -> int:
    try:
        return max(0, int(round(float(raw.get(key, default)))))
    except (TypeError, ValueError):
        return int(default)


def _cfg_float(raw: dict[str, Any], key: str, default: float) -> float:
    try:
        return max(0.0, float(raw.get(key, default)))
    except (TypeError, ValueError):
        return float(default)


def normalize_config(raw: Any) -> dict[str, Any]:
    """Normalized Used Cars fee/day config (percentages as fractions 0..1)."""
    src = raw if isinstance(raw, dict) else {}
    sale_pct = min(100.0, _cfg_float(src, "sale_fee_pct", DEFAULT_CONFIG["sale_fee_pct"]))
    member_pct = min(100.0, _cfg_float(src, "member_sale_fee_pct", DEFAULT_CONFIG["member_sale_fee_pct"]))
    return {
        "listing_fee": _cfg_int(src, "listing_fee", DEFAULT_CONFIG["listing_fee"]),
        "member_listing_fee": _cfg_int(src, "member_listing_fee", DEFAULT_CONFIG["member_listing_fee"]),
        "sale_fee_pct": sale_pct,
        "member_sale_fee_pct": member_pct,
        "sale_fee": sale_pct / 100.0,
        "member_sale_fee": member_pct / 100.0,
        "trade_fee": _cfg_int(src, "trade_fee", DEFAULT_CONFIG["trade_fee"]),
        "member_trade_fee": _cfg_int(src, "member_trade_fee", DEFAULT_CONFIG["member_trade_fee"]),
        "listing_days": max(1, _cfg_int(src, "listing_days", DEFAULT_CONFIG["listing_days"])),
    }


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    """Load the ``usedcar`` block from world.json (falling back to defaults)."""
    source = Path(path) if path is not None else WORLD_PATH
    try:
        world = json.loads(source.read_text(encoding="utf-8"))
    except Exception:
        world = {}
    return normalize_config(world.get("usedcar") if isinstance(world, dict) else None)


def config_from_world(world: Any) -> dict[str, Any]:
    if not isinstance(world, dict):
        return normalize_config(None)
    return normalize_config(world.get("usedcar"))


def listing_fee(cfg: dict[str, Any], member: bool = False) -> int:
    return int(cfg["member_listing_fee"] if member else cfg["listing_fee"])


def trade_fee(cfg: dict[str, Any], member: bool = False) -> int:
    return int(cfg["member_trade_fee"] if member else cfg["trade_fee"])


def sale_fee(cfg: dict[str, Any], price: int, member: bool = False) -> int:
    """Commission on a sale in whole dollars (rounded to nearest dollar)."""
    pct = float(cfg["member_sale_fee_pct"] if member else cfg["sale_fee_pct"])
    return max(0, int(round(max(0, int(price)) * pct / 100.0)))


def listing_duration(cfg: dict[str, Any]) -> float:
    return float(int(cfg["listing_days"])) * 86400.0


def status_code(status: str) -> int:
    return int(STATUS_CODES.get(str(status or "").lower(), 0))


def trade_status_code(status: str) -> int:
    return int(TRADE_STATUS_CODES.get(str(status or "").lower(), 0))


def public_view(listing: dict[str, Any] | None) -> dict[str, Any] | None:
    """Copy of a listing record without the password hash (for API replies)."""
    if not isinstance(listing, dict):
        return None
    out = dict(listing)
    out.pop("pw_hash", None)
    return out


def hash_password(password: Any) -> str:
    text = str(password or "")
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def password_matches(listing: dict[str, Any], password: Any) -> bool:
    if not listing.get("private"):
        return True
    want = str(listing.get("pw_hash") or "")
    if not want:
        return True
    return hash_password(password) == want


# ---------------------------------------------------------------- model facts

def _model(dealer_models: dict[int, dict[str, Any]] | None, model_id: Any) -> dict[str, Any] | None:
    if not isinstance(dealer_models, dict):
        return None
    try:
        mid = int(model_id)
    except (TypeError, ValueError):
        return None
    raw = dealer_models.get(mid)
    if raw is None:
        raw = dealer_models.get(str(mid))
    return raw if isinstance(raw, dict) else None


def model_name(dealer_models: dict[int, dict[str, Any]] | None, model_id: Any, fallback: str = "") -> str:
    raw = _model(dealer_models, model_id) or {}
    return str(raw.get("name") or fallback or f"Model {int(model_id or 0)}")


def engine_type_for_model(dealer_models: dict[int, dict[str, Any]] | None, model_id: Any) -> int:
    """Client engine-type filter: 1 = natural, 2 = turbocharged, 3 = supercharged."""
    raw = _model(dealer_models, model_id) or {}
    text = f"{raw.get('engine', '')} {raw.get('engine_code', '')} {raw.get('name', '')}".lower()
    if "supercharg" in text:
        return 3
    if "turbo" in text:
        return 2
    return 1


def model_power(dealer_models: dict[int, dict[str, Any]] | None, model_id: Any) -> tuple[int, int]:
    """(hp, torque) placeholder readout for a listing card."""
    raw = _model(dealer_models, model_id) or {}
    weight = float(raw.get("weight", 3000) or 3000)
    zero60 = float(raw.get("zero60", raw.get("st", 8.0)) or 8.0)
    try:
        hp = int(round(float(raw.get("hp", 0) or 0)))
    except (TypeError, ValueError):
        hp = 0
    if hp <= 0:
        hp = int(round(carshop.estimate_stock_hp(weight, zero60)))
    tq = int(round(hp * 0.92))
    return max(1, hp), max(1, tq)


def model_strength(dealer_models: dict[int, dict[str, Any]] | None, model_id: Any) -> float:
    """Lower is quicker: stock bracket-time proxy (mock, same cubic fit as carshop)."""
    raw = _model(dealer_models, model_id) or {}
    hp, _tq = model_power(dealer_models, model_id)
    weight = max(1.0, float(raw.get("weight", 3000) or 3000))
    return round(((weight / float(hp)) ** (1.0 / 3.0)) * 5.825, 4)


def model_cash_value(dealer_models: dict[int, dict[str, Any]] | None, model_id: Any) -> int:
    raw = _model(dealer_models, model_id) or {}
    try:
        cash = int(raw.get("cash", 0) or 0)
    except (TypeError, ValueError):
        cash = 0
    if cash > 0:
        return cash
    try:
        points = int(raw.get("points", 0) or 0)
    except (TypeError, ValueError):
        points = 0
    if points > 0:
        # mock points-to-cash guide value for points-only / prize models
        return points * 250
    return 4000


# ---------------------------------------------------------------- installed parts

# Parts travel with a used car: a listing snapshot, a spare car record and the
# buyer's new car all carry the same list of installed parts.  Each entry is
# {"part_id": int, "ptype": "c" (car part) | "e" (engine internal), "color": "0"}.
# Listing records also store the catalog name/category/value for display and pricing.
# The dollar values below are mock numbers: installed parts count at the same
# trade-in rate the game pays for parts and for a car sold at the dealership
# (mock/parts.json pricing.trade_in_rate, 50%).
BOT_BUY_MAX_PCT = 0.75          # bots will not pay more than 75% of a model's cash price + parts value
PART_VALUE_FALLBACK = 0.5

DEFAULT_SYSTEMS_CATS: dict[int, list[int]] = {1: [59], 2: [87, 86, 61, 62], 3: [81, 82]}


def _part_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _clean_part_color(value: Any) -> str:
    text = str(value or "").strip().upper()
    if len(text) == 6 and all(ch in "0123456789ABCDEF" for ch in text):
        return text
    return "0"


def _parts_table(catalog: Any) -> dict[Any, dict[str, Any]]:
    """Part lookup from a carparts catalog ({"parts": {...}, ...}) or a plain id map."""
    if isinstance(catalog, dict):
        inner = catalog.get("parts")
        if isinstance(inner, dict):
            return inner
        return catalog
    return {}


def _lookup_part(catalog: Any, part_id: int) -> dict[str, Any] | None:
    table = _parts_table(catalog)
    part = table.get(part_id)
    if part is None:
        part = table.get(str(part_id))
    return part if isinstance(part, dict) else None


def _systems_table(catalog: Any) -> dict[int, list[int]]:
    raw = catalog.get("systems") if isinstance(catalog, dict) else None
    out: dict[int, list[int]] = {}
    if isinstance(raw, dict):
        for key, val in raw.items():
            sid = _part_int(key, -1)
            if sid in (1, 2, 3):
                if isinstance(val, dict):
                    cats = val.get("cats") or []
                else:
                    cats = val or []
                cleaned = [_part_int(c) for c in cats if _part_int(c) > 0]
                if cleaned:
                    out[sid] = cleaned
    return out or {k: list(v) for k, v in DEFAULT_SYSTEMS_CATS.items()}


def _trade_rate(catalog: Any) -> float:
    if isinstance(catalog, dict) and catalog.get("trade_in_rate") is not None:
        try:
            rate = float(catalog.get("trade_in_rate"))
            if rate >= 0:
                return rate
        except (TypeError, ValueError):
            pass
    return PART_VALUE_FALLBACK


def listing_part_trade_in(part: dict[str, Any], rate: float = PART_VALUE_FALLBACK) -> int:
    """Mock trade-in value of one installed part (same 50% rule as spare parts)."""
    cash = max(0, _part_int(part.get("cash", part.get("price", 0))))
    return max(0, int(round(cash * max(0.0, float(rate)))))


def parts_from_car_xml(car_xml: Any) -> list[dict[str, Any]]:
    """Installed <p i=".." pt=".."/> part nodes from a saved <car> snapshot."""
    text = str(car_xml or "")
    entries: list[dict[str, Any]] = []
    if not text.strip():
        return entries
    nodes: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(text)
        for node in root.iter("p"):
            nodes.append(dict(node.attrib))
    except ET.ParseError:
        for match in re.finditer(r"<p\b([^>]*)>", text):
            attrs: dict[str, str] = {}
            for am in re.finditer(r'([A-Za-z_][\w:-]*)="([^"]*)"', match.group(1)):
                attrs[am.group(1)] = am.group(2)
            nodes.append(attrs)
    for attrs in nodes:
        pid = _part_int(attrs.get("i"))
        if pid <= 0:
            continue
        ptype = "e" if str(attrs.get("pt") or "c").strip().lower() == "e" else "c"
        entries.append({"part_id": pid, "ptype": ptype, "color": _clean_part_color(attrs.get("cc"))})
    return entries


# The stock client's Used Cars "Installed Parts" popup (UCListingDetail.showPartsList)
# prints the n attribute of EVERY child of the listing's <car> node.  Listing
# snapshots therefore carry only <p ... n="Name"/> part nodes as children, or a
# single <none n="No installed parts"/> marker for a stock car -- never the garage
# <parts/> / <decals/> placeholders (which rendered as "undefined undefined").
LISTING_NO_PARTS_NODE = '<none n="No installed parts"/>'
_LISTING_PLACEHOLDER_RE = re.compile(
    r"<parts\s*/>|<parts>\s*</parts>|<decals\s*/>|<decals>\s*</decals>")


def clean_listing_car_xml(car_xml: Any) -> str:
    """Return a listing-safe <car> snapshot: only installed <p> nodes (or the no-parts marker)."""
    text = _LISTING_PLACEHOLDER_RE.sub("", str(car_xml or ""))
    if not text.strip():
        return text
    if "<p " not in text and "<none " not in text and "</car>" in text:
        text = text.replace("</car>", LISTING_NO_PARTS_NODE + "</car>", 1)
    return text


def normalize_listing_parts(raw: Any, catalog: Any = None, car_xml: Any = "") -> list[dict[str, Any]]:
    """Validate the installed parts that belong to a listed / spared / bought car.

    Accepts a list of dicts (part_id/type/color) or ids, or parses the saved <car>
    snapshot when no list is stored.  Factory stock internals and unknown ids are
    dropped; one part per category is kept (last one wins), matching a real car.
    """
    entries: list[tuple[int, str, str]] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, dict):
                pid = _part_int(item.get("part_id", item.get("id", item.get("i", 0))))
                ptype = str(item.get("ptype") or item.get("pt") or item.get("type") or "c").strip().lower()
                color = _clean_part_color(item.get("color", item.get("cc", "0")))
            else:
                pid, ptype, color = _part_int(item), "c", "0"
            if pid > 0:
                entries.append((pid, ptype, color))
    if not entries and car_xml:
        for item in parts_from_car_xml(car_xml):
            entries.append((int(item["part_id"]), str(item["ptype"]), str(item.get("color") or "0")))
    if not entries:
        return []
    if catalog is None or not _parts_table(catalog):
        out: list[dict[str, Any]] = []
        seen: dict[tuple[str, int], dict[str, Any]] = {}
        for index, (pid, ptype, color) in enumerate(entries):
            kind = "e" if ptype == "e" else "c"
            rec = {"part_id": pid, "ptype": kind, "color": color}
            seen[(kind, index)] = rec
        for key in sorted(seen):
            out.append(seen[key])
        return out
    rate = _trade_rate(catalog)
    by_slot: dict[tuple[str, int], dict[str, Any]] = {}
    for pid, ptype, color in entries:
        part = _lookup_part(catalog, pid)
        if part is None or part.get("stock"):
            continue
        real_type = str(part.get("ptype", part.get("type", "c")) or "c").strip().lower()
        if real_type not in ("c", "e"):
            continue
        cat = _part_int(part.get("cat", 0))
        if cat <= 0:
            continue
        by_slot[(real_type, cat)] = {
            "part_id": pid, "ptype": real_type, "cat": cat,
            "name": str(part.get("name") or f"Part {pid}"),
            "price": max(0, _part_int(part.get("cash", 0))),
            "value": listing_part_trade_in(part, rate),
            "color": color,
        }
    # Car parts first, then engine internals, each by category, like a garage build.
    return sorted(by_slot.values(), key=lambda p: (0 if p["ptype"] == "c" else 1, int(p["cat"])))


def parts_trade_value(parts: Any, catalog: Any = None) -> int:
    """Total mock value of the installed parts (used to price a car with upgrades)."""
    total = 0
    if catalog is not None:
        for item in normalize_listing_parts(parts, catalog):
            total += max(0, _part_int(item.get("value", 0)))
        return total
    for item in (parts or []):
        if isinstance(item, dict):
            total += max(0, _part_int(item.get("value", 0)))
    return total


def parts_system(parts: Any, catalog: Any = None) -> int:
    """Forced-induction system id (1 NA / headers, 2 turbo, 3 supercharger) of a parts list."""
    items = normalize_listing_parts(parts, catalog) if catalog is not None else list(parts or [])
    cats = {_part_int(p.get("cat", 0)) for p in items if isinstance(p, dict)}
    systems = _systems_table(catalog)
    for sid in (2, 3):
        if any(c in cats for c in systems.get(sid, [])):
            return sid
    return 1


def engine_type_for_parts(dealer_models: dict[int, dict[str, Any]] | None, model_id: Any,
                          parts: Any, catalog: Any = None) -> int:
    """Browse filter engine type: turbo/supercharger when those parts are installed, else the model's."""
    sid = parts_system(parts, catalog)
    if sid in (2, 3):
        return sid
    return engine_type_for_model(dealer_models, model_id)


def model_stock_numbers(dealer_models: dict[int, dict[str, Any]] | None, model_id: Any) -> tuple[float, float]:
    raw = _model(dealer_models, model_id) or {}
    weight = float(raw.get("weight", 3000) or 3000)
    zero60 = float(raw.get("zero60", raw.get("st", 8.0)) or 8.0)
    hp = float(raw.get("hp", 0) or 0) or carshop.estimate_stock_hp(weight, zero60)
    return weight, hp


def fitted_for_parts(parts: Any, catalog: Any) -> list[dict[str, Any]]:
    """Bot-style fitted records for a listing/spare parts list."""
    import carparts
    items = normalize_listing_parts(parts, catalog)
    return carparts.normalize_fitted([{"part_id": p["part_id"]} for p in items], catalog)


def model_et(dealer_models: dict[int, dict[str, Any]] | None, model_id: Any, parts: Any = None,
             catalog: Any = None, stock_rt: float = 0.6, stock_et_offset: float = 0.2,
             effective: bool = False) -> float:
    """Mock ET for a stock model carrying `parts` (no nitrous unless effective=True)."""
    import carparts
    weight, hp = model_stock_numbers(dealer_models, model_id)
    fitted = fitted_for_parts(parts or [], catalog) if catalog else []
    stats = carparts.compute_car_stats(weight, hp, stock_rt, stock_et_offset, fitted, catalog or {})
    if effective:
        stats = carparts.effective_stats(stats)
    return float(stats["et"])


def bot_max_used_price(dealer_models: dict[int, dict[str, Any]] | None, model_id: Any,
                       parts_value: int = 0) -> int:
    """Highest asking price a bot will pay: 75% of model cash plus the parts trade-in value."""
    base = model_cash_value(dealer_models, model_id)
    return int(round(base * BOT_BUY_MAX_PCT)) + max(0, int(parts_value))


def bot_listing_price(racer: dict[str, Any], model_id: Any, dealer_models: dict[int, dict[str, Any]] | None,
                      seq: int = 0, parts_value: int = 0) -> int:
    """Deterministic used asking price set by a bot (rounded to $25), plus installed parts value."""
    base = model_cash_value(dealer_models, model_id)
    style = str(racer.get("style") or "grinder").lower()
    low, high = {
        "grinder": (0.45, 0.60),
        "saver": (0.50, 0.64),
        "hustler": (0.52, 0.68),
        "high_roller": (0.60, 0.75),
    }.get(style, (0.50, 0.65))
    rng = random.Random(f"usedcar-price:{int(racer.get('id', 0) or 0)}:{int(model_id)}:{int(seq)}")
    pct = rng.uniform(low, high)
    price = int(round((base * pct + max(0, int(parts_value))) / 25.0)) * 25
    return max(100, price)


# ---------------------------------------------------------------- listing XML

def _xml_esc(value: Any) -> str:
    return _xml_text_escape(str(value), {'"': '&quot;'})


def bot_car_xml(racer: dict[str, Any], car: dict[str, Any], dealer_models: dict[int, dict[str, Any]] | None,
                plate_styles: dict[int, dict[str, Any]] | None = None,
                parts: Any = None, catalog: Any = None) -> str:
    """Dealer/garage-shaped <car> node for a bot spare, used in listing detail."""
    import plates  # local import keeps this module free of cycles at import time

    mid = int(car.get("model", 0) or 0)
    color = str(car.get("color") or racer.get("color") or "E0E0E0").upper()
    name = str(car.get("model_name") or model_name(dealer_models, mid))
    car_id = int(car.get("car_id", 0) or int(racer.get("car_id", 0) or 0))
    try:
        plate_id, plate_num = plates.racer_plate(racer, plate_styles or {})
    except Exception:
        plate_id, plate_num = int(racer.get("plate_id", 0) or 0), str(racer.get("plate_num") or "")
    installed = normalize_listing_parts(parts, catalog) if (parts and catalog is not None) else []
    et = parts_system(installed, catalog) if installed else 1
    attrs = {
        "i": car_id, "sel": 0, "ci": mid, "ii": 0, "lk": 0, "td": 0, "tdex": 0,
        "tid": 0, "p": 0, "pp": 0, "rh": 0, "vw": 0, "ae": 0, "et": et,
        "c": color, "c2": color, "cc": color, "n": _xml_esc(name), "st": 1, "ty": 0,
        "li": 0, "fi": 0, "cp": 0, "mr": 0, "mn": 0, "pm": 0, "po": 0, "f": 0, "tm": 0,
        "fx": 0, "s": 0, "v": 0, "ct": 0, "d": 0, "ip": 0, "r": 0, "x": 0, "y": 0, "z": 0, "h": 0,
        "pi": plate_id, "pn": _xml_esc(plate_num),
    }
    attr_text = " ".join(f'{k}="{v}"' for k, v in attrs.items())
    nodes: list[str] = []
    for item in installed:
        pid = int(item["part_id"])
        part = _lookup_part(catalog, pid) or {}
        di = _part_int(part.get("di", 0))
        ps = part.get("ps", 0)
        nodes.append(
            f'<p ai="0" i="{pid}" ci="{int(item["cat"])}" n="{_xml_esc(item["name"])}" '
            f'in="1" cc="{_clean_part_color(item.get("color"))}" pdi="{di}" di="{di}" '
            f'pt="{item["ptype"]}" ps="{ps}" sl="10000"/>'
        )
    # Only part nodes (or the no-parts marker) as children: the listing "Installed Parts"
    # popup reads n from every child of <car> and would show undefined for placeholders.
    inner = "".join(nodes) if nodes else LISTING_NO_PARTS_NODE
    return f"<car {attr_text}>{inner}</car>"


def aci_for_listing(listing_id: Any) -> int:
    return int(ACI_BASE) + int(listing_id)


def listing_id_from_aci(aci: Any) -> int | None:
    try:
        value = int(aci)
    except (TypeError, ValueError):
        return None
    if value <= ACI_BASE:
        return None
    return value - ACI_BASE
