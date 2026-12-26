"""Simulated-player garage: every car a bot owns (Milestone 44, mock).

A simulated racer's main fields (``car_id``, ``model``, ``model_name``, ``color``
and its build) always describe the current race car. Bought or pink-slip cars
that are no longer the main car live in ``racer["garage"]`` as spare car records:

    {"slot": 1, "car_id": 96001, "model": 1, "model_name": "Acura Integra GSR",
     "color": "C62828"}

Spare records are ordered oldest to newest in the save; profile garage views
show the current car first and then the newest spare first. Spare virtual car
ids (``90000 + racer id + 1000 * slot``) are separate from the racer's stable
main virtual car id (``90000 + racer id``) so the stock Viewer car picker can key
every car node without breaking race references to the main car.

Older saves only stored ``cars_owned`` and no spare records. ``backfill_garage``
rebuilds known old cars from the ledger's ``car_purchase`` notes (the car kept
as a spare) and fills any still-missing slots with deterministic starter-car
placeholders, clearly mock data like the rest of the simulated players. All
cars share the racer's one fixed mock plate, matching the single-plate rule for
simulated racers.
"""
from __future__ import annotations

import copy
import random
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

_SIM_DIR = Path(__file__).resolve().parent
if str(_SIM_DIR) not in sys.path:
    sys.path.insert(0, str(_SIM_DIR))

STARTER_MODEL_IDS = (13, 1, 47)          # Scion tC, Acura Integra GSR, Nissan Sentra SE-R
DEFAULT_COLOR = "E0E0E0"
_KEPT_RE = re.compile(r"kept the (.+?) as a spare", re.IGNORECASE)


def _model_raw(dealer_models: dict[int, dict[str, Any]] | None, model_id: int) -> dict[str, Any] | None:
    if not isinstance(dealer_models, dict):
        return None
    raw = dealer_models.get(int(model_id))
    if raw is None:
        raw = dealer_models.get(str(model_id))
    return raw if isinstance(raw, dict) else None


def _clean_color(value: Any) -> str:
    text = str(value or "").strip().upper()
    if len(text) == 6 and all(ch in "0123456789ABCDEF" for ch in text):
        return text
    return ""


def _model_name(model_id: int, dealer_models: dict[int, dict[str, Any]] | None, fallback: str = "") -> str:
    raw = _model_raw(dealer_models, model_id)
    if raw is not None and raw.get("name"):
        return str(raw["name"])
    return str(fallback or f"Model {int(model_id)}")


def spare_car_id(racer_id: int, slot: int) -> int:
    """Stable virtual car id for one spare slot (never the racer's main id)."""
    return 90000 + int(racer_id) + 1000 * max(1, int(slot))


def deterministic_color(racer_id: int, model_id: int,
                        dealer_models: dict[int, dict[str, Any]] | None = None,
                        avoid: str = "") -> str:
    """Deterministic mock colour from the model's swatches (not game data)."""
    raw = _model_raw(dealer_models, model_id) or {}
    swatches = [_clean_color(c) for c in (raw.get("swatches") or [])]
    swatches = [c for c in swatches if c] or [DEFAULT_COLOR]
    avoid_clean = _clean_color(avoid)
    choices = [c for c in swatches if c != avoid_clean] or swatches
    rng = random.Random("nitto-garage-color-%d-%d" % (int(racer_id), int(model_id)))
    return str(rng.choice(choices))


def _next_slot(spares: list[dict[str, Any]]) -> int:
    return max((int(g.get("slot", 0) or 0) for g in spares), default=0) + 1


def _clean_spare_parts(raw: Any) -> list[dict[str, Any]]:
    """Installed part links kept on a spare car (validated fully by usedcars when listed)."""
    out: list[dict[str, Any]] = []
    if not isinstance(raw, (list, tuple)):
        return out
    for item in raw:
        if isinstance(item, dict):
            try:
                pid = int(item.get("part_id", item.get("id", 0)) or 0)
            except (TypeError, ValueError):
                pid = 0
            ptype = "e" if str(item.get("ptype") or item.get("pt") or "c").lower() == "e" else "c"
            color = str(item.get("color") or "0")
        else:
            try:
                pid = int(item or 0)
            except (TypeError, ValueError):
                pid = 0
            ptype, color = "c", "0"
        if pid > 0:
            out.append({"part_id": pid, "ptype": ptype, "color": color})
    return out


def normalize_spares(raw: Any, racer_id: int,
                     dealer_models: dict[int, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Validate saved spare-car records and resolve names/ids/colours."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    used_slots: set[int] = set()
    max_slot = 0
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            mid = int(item.get("model", 0) or 0)
        except (TypeError, ValueError):
            continue
        if mid <= 0:
            continue
        raw_model = _model_raw(dealer_models, mid)
        if dealer_models and raw_model is None:
            continue
        try:
            slot = int(item.get("slot", 0) or 0)
        except (TypeError, ValueError):
            slot = 0
        if slot <= 0 or slot in used_slots or slot > 900:
            slot = max_slot + 1
            while slot in used_slots:
                slot += 1
        used_slots.add(slot)
        max_slot = max(max_slot, slot)
        color = _clean_color(item.get("color")) or deterministic_color(int(racer_id), mid, dealer_models)
        name = str(item.get("model_name") or _model_name(mid, dealer_models))
        entry = {
            "slot": slot, "car_id": spare_car_id(racer_id, slot), "model": mid,
            "model_name": name, "color": color,
        }
        parts = _clean_spare_parts(item.get("parts"))
        if parts:
            entry["parts"] = parts
        out.append(entry)
    return out


def archive_current(racer: dict[str, Any],
                    dealer_models: dict[int, dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """Move the racer's old main car into the spare list before a replacement."""
    try:
        rid = int(racer.get("id", 0) or 0)
        model = int(racer.get("model", 0) or 0)
    except (TypeError, ValueError):
        return None
    if rid <= 0 or model <= 0:
        return None
    spares = normalize_spares(racer.get("garage") or [], rid, dealer_models)
    slot = _next_slot(spares)
    name = str(racer.get("model_name") or _model_name(model, dealer_models))
    color = _clean_color(racer.get("color")) or deterministic_color(rid, model, dealer_models)
    entry = {
        "slot": slot, "car_id": spare_car_id(rid, slot), "model": model,
        "model_name": name, "color": color,
    }
    spares.append(entry)
    racer["garage"] = spares
    return entry


def add_spare(racer: dict[str, Any], model: Any, color: Any = "",
              dealer_models: dict[int, dict[str, Any]] | None = None,
              name: Any = None, parts: Any = None) -> dict[str, Any] | None:
    """Add one known spare car (for example a pink-slip win); returns its record.

    ``parts`` keeps the installed parts that came with the car (for example a car a
    bot took in trade); they stay on the spare when it is listed for sale.
    """
    try:
        rid = int(racer.get("id", 0) or 0)
        mid = int(model)
    except (TypeError, ValueError):
        return None
    if rid <= 0 or mid <= 0:
        return None
    raw_model = _model_raw(dealer_models, mid)
    if dealer_models and raw_model is None:
        return None
    spares = normalize_spares(racer.get("garage") or [], rid, dealer_models)
    slot = _next_slot(spares)
    resolved_name = str(name or _model_name(mid, dealer_models, (raw_model or {}).get("name", "")))
    resolved_color = _clean_color(color) or deterministic_color(rid, mid, dealer_models)
    entry = {
        "slot": slot, "car_id": spare_car_id(rid, slot), "model": mid,
        "model_name": resolved_name, "color": resolved_color,
    }
    kept_parts = _clean_spare_parts(parts)
    if kept_parts:
        entry["parts"] = kept_parts
    spares.append(entry)
    racer["garage"] = spares
    return entry


def trim_spares(racer: dict[str, Any], target: int) -> bool:
    """Keep at most target spare cars (the most recently kept ones)."""
    target = max(0, int(target))
    spares = racer.get("garage")
    if not isinstance(spares, list):
        racer["garage"] = []
        return False
    if len(spares) <= target:
        return False
    racer["garage"] = spares[-target:] if target else []
    return True


def _fallback_model(racer: dict[str, Any], spares: list[dict[str, Any]],
                    dealer_models: dict[int, dict[str, Any]] | None, slot: int) -> int:
    candidates = [m for m in STARTER_MODEL_IDS if not dealer_models or _model_raw(dealer_models, m) is not None]
    if not candidates and isinstance(dealer_models, dict) and dealer_models:
        candidates = [int(k) for k in sorted(dealer_models, key=lambda x: int(x))[:3]]
    if not candidates:
        candidates = list(STARTER_MODEL_IDS)
    used = {int(racer.get("model", 0) or 0)} | {int(g.get("model", 0) or 0) for g in spares}
    preferred = [m for m in candidates if m not in used] or candidates
    rid = int(racer.get("id", 0) or 0)
    return int(preferred[(rid + int(slot) * 7) % len(preferred)])


def fill_spares(racer: dict[str, Any], dealer_models: dict[int, dict[str, Any]] | None = None,
                target: int | None = None) -> list[dict[str, Any]]:
    """Add deterministic placeholder old cars until the spare list reaches target."""
    rid = int(racer.get("id", 0) or 0)
    if target is None:
        target = max(0, int(racer.get("cars_owned", 1) or 1) - 1)
    target = max(0, int(target))
    spares = normalize_spares(racer.get("garage") or [], rid, dealer_models)
    added: list[dict[str, Any]] = []
    while len(spares) < target:
        slot = _next_slot(spares)
        mid = _fallback_model(racer, spares, dealer_models, slot)
        entry = {
            "slot": slot, "car_id": spare_car_id(rid, slot), "model": mid,
            "model_name": _model_name(mid, dealer_models),
            "color": deterministic_color(rid, mid, dealer_models),
        }
        spares.append(entry)
        added.append(entry)
    racer["garage"] = spares
    return added


def backfill_garage(racer: dict[str, Any], recent_events: list[Any] | None,
                    dealer_models: dict[int, dict[str, Any]] | None = None) -> bool:
    """Migrate an old save with cars_owned but no/partial spare records.

    Known cars are recovered oldest-first from that racer's ``car_purchase`` ledger
    notes ("kept the <name> as a spare"); any remaining gap is filled with
    deterministic mock starter-car spares. Returns True when the garage changed.
    """
    rid = int(racer.get("id", 0) or 0)
    before = copy.deepcopy(racer.get("garage")) if isinstance(racer.get("garage"), list) else None
    spares = normalize_spares(racer.get("garage") or [], rid, dealer_models)
    target = max(0, int(racer.get("cars_owned", 1) or 1) - 1)
    changed = False
    if len(spares) > target:
        spares = spares[-target:] if target else []
        changed = True
    if len(spares) < target:
        had_existing = bool(spares)
        known_count = 0
        by_name: dict[str, int] = {}
        if isinstance(dealer_models, dict):
            for key, raw in dealer_models.items():
                if isinstance(raw, dict) and raw.get("name"):
                    try:
                        mid = int(raw.get("id", key))
                    except (TypeError, ValueError):
                        mid = int(key)
                    by_name.setdefault(str(raw["name"]).strip().lower(), mid)
        existing_counts = Counter(int(g.get("model", 0) or 0) for g in spares)
        for ev in (recent_events or []):
            if not isinstance(ev, dict) or str(ev.get("kind")) != "car_purchase":
                continue
            try:
                if int(ev.get("bot_id", 0) or 0) != rid:
                    continue
            except (TypeError, ValueError):
                continue
            match = _KEPT_RE.search(str(ev.get("note") or ""))
            if not match:
                continue
            name = match.group(1).strip().lower()
            mid = by_name.get(name)
            if mid is None:
                continue
            if existing_counts[mid] > 0:
                existing_counts[mid] -= 1
                continue
            if len(spares) >= target:
                break
            slot = _next_slot(spares)
            spares.append({
                "slot": slot, "car_id": spare_car_id(rid, slot), "model": mid,
                "model_name": _model_name(mid, dealer_models, match.group(1).strip()),
                "color": deterministic_color(rid, mid, dealer_models),
            })
            known_count += 1
            changed = True
        while len(spares) < target:
            slot = _next_slot(spares)
            mid = _fallback_model(racer, spares, dealer_models, slot)
            spares.append({
                "slot": slot, "car_id": spare_car_id(rid, slot), "model": mid,
                "model_name": _model_name(mid, dealer_models),
                "color": deterministic_color(rid, mid, dealer_models),
            })
            changed = True
        if not had_existing and known_count and len(spares) > known_count:
            # Unknown older cars predate the ledger notes we recovered: keep them
            # oldest in the list so the newest known spare still shows right after
            # the current car in the Garage view.
            older = spares[known_count:]
            known = spares[:known_count]
            spares = older + known
            for index, entry in enumerate(spares, start=1):
                entry["slot"] = index
                entry["car_id"] = spare_car_id(rid, index)
    racer["garage"] = spares
    if before is None:
        changed = True
    elif spares != before:
        changed = True
    return changed


def view_cars(racer: dict[str, Any],
              dealer_models: dict[int, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """All cars for the Viewer profile Garage: current main first, then newest spare."""
    rid = int(racer.get("id", 0) or 0)
    cur_model = int(racer.get("model", 0) or 0)
    current = {
        "car_id": int(racer.get("car_id", 0) or 0), "model": cur_model,
        "model_name": str(racer.get("model_name") or _model_name(cur_model, dealer_models)),
        "color": _clean_color(racer.get("color")) or deterministic_color(rid, cur_model, dealer_models),
    }
    spares = normalize_spares(racer.get("garage") or [], rid, dealer_models)
    target = max(0, int(racer.get("cars_owned", 1) or 1) - 1)
    if len(spares) > target:
        spares = spares[-target:] if target else []
    if len(spares) < target:
        temp = dict(racer)
        temp["garage"] = copy.deepcopy(spares)
        fill_spares(temp, dealer_models, target)
        spares = temp["garage"]
    out = [current]
    for spare in reversed(spares):
        out.append({
            "car_id": int(spare["car_id"]), "model": int(spare["model"]),
            "model_name": str(spare.get("model_name") or _model_name(int(spare["model"]), dealer_models)),
            "color": str(spare.get("color") or deterministic_color(rid, int(spare["model"]), dealer_models)),
        })
    return out
