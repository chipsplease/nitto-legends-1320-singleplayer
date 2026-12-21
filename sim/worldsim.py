"""Simulated world for the Nitto 1320 player sim (Milestone 25, mock placeholders).

This module sits on top of the existing bot economy and turns the roster into a
small living in-game city. Everything in it is invented mock content, not
recovered original server data:

* one economy cycle (6 real minutes) is one world day; 7 days are a week, 4
  weeks a season, and Sunday (the last day of the week) is Race Night;
* residents live only in the game's world: home, town garage, dealership
  showroom, parts shop, town strip and a local hangout. There are NO outside
  jobs and NO wages; every wallet movement stays in the existing tournament,
  race, car-purchase, home and parts ledger. Each resident has a stable daily
  routine (where they spend mornings and afternoons), a crew, friends, a mood
  that moves with race and garage events, and a place to be during the day's
  three phases;
* every settled bot-vs-bot Rivals race becomes a story, a head-to-head record,
  mood changes and Race Night points (winner 3, loser 1);
* each week's Race Night crowns a Driver of the Week, town champions, a Crew
  Cup winner and the week's quickest pass / reaction / trap speed from real
  recorded time slips; the season champion is crowned after four weeks.

The world state lives inside the player-sim save under the top-level ``"world"``
key. Town names match mock/world.json; all venue, crew, mood and scoring labels
come from mock/townlife.json and are mock placeholders.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import time
from pathlib import Path
from typing import Any

import carparts
import economy
import teams

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TOWNLIFE_PATH = ROOT / "mock" / "townlife.json"
WORLD_VERSION = 1
FEED_LIMIT = 240
RACE_NIGHT_LIMIT = 24
SEASON_LIMIT = 16
MOOD_EVENT_LIMIT = 10
FRIEND_LIMIT = 8
START_LOCATION_ID = 100
ROUTINE_KINDS = ("home", "garage", "dealer", "shop", "hangout", "strip")

NOTES = [
    "Everything in this world is mock simulator content, not recovered original server or game data.",
    "Town names come from the game guide. Map layout, venues, friends, moods and Race Night scoring are invented mock placeholders, not recovered game data. Teams shown here are the in-game Team HQ teams (mock registry state), not recovered original server teams.",
    "Only the teams that exist in the in-game Team HQ registry appear on this page, including any player-created team. Old mock town crews are retired. Team points come from members' settled bot-vs-bot Rivals races.",
    "There are no outside jobs and no wages in this mock world. Residents spend their days at in-game places: home, town garage, dealership showroom, parts shop, town strip and a local hangout.",
    "Mock world calendar: one 6-minute economy cycle is one world day, a week is 7 days, a season is 4 weeks, and Race Night is Sunday (the last day of the week).",
    "Money moves only through the existing mock bot ledger (tournaments, Rivals races, bot car purchases, homes, parts and rent), so wallets and the ledger stay balanced. Bots choose cars from the mock dealer catalog as placeholders.",
]

# Town map anchor offsets in the 1200x700 world map coordinate space.
_VENUE_OFFSETS: dict[str, tuple[float, float]] = {
    "home": (-84, 16),
    "garage": (-46, 62),
    "dealer": (-62, -42),
    "hangout": (14, 62),
    "shop": (82, 28),
    "strip": (62, -44),
}

# Mood bands, highest floor first. Labels and colours are mock placeholders.
MOOD_BANDS: list[tuple[float, str, str]] = [
    (82.0, "Flying", "#4ade80"),
    (66.0, "Buzzing", "#a3e635"),
    (45.0, "Steady", "#38bdf8"),
    (28.0, "Restless", "#fbbf24"),
    (14.0, "Grumpy", "#fb923c"),
    (-1.0, "Burned out", "#f87171"),
]


# ---------------------------------------------------------------------------
# small helpers

def _h(*parts: Any) -> int:
    raw = ":".join(str(p) for p in parts).encode("utf-8", errors="replace")
    return int.from_bytes(hashlib.sha256(raw).digest()[:8], "big")


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def load_townlife(path: Path | str | None = None) -> dict[str, Any]:
    """Load mock/townlife.json (in-game venues, crews, calendar, scoring)."""
    p = Path(path) if path else TOWNLIFE_PATH
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("towns"), dict) or not isinstance(data.get("crews"), list):
        raise ValueError("townlife file must contain 'towns' and 'crews'")
    if not data["crews"]:
        raise ValueError("townlife file has no crews")
    return data


def mood_band(score: float) -> dict[str, Any]:
    s = float(score)
    for floor, label, color in MOOD_BANDS:
        if s >= floor:
            return {"label": label, "color": color}
    return {"label": MOOD_BANDS[-1][1], "color": MOOD_BANDS[-1][2]}


def weekday_index(cycle: int) -> int:
    return (max(1, int(cycle)) - 1) % 7


def week_global_for_cycle(cycle: int) -> int:
    return (max(1, int(cycle)) - 1) // 7 + 1


def week_bounds(week_global: int) -> tuple[int, int]:
    w = max(1, int(week_global))
    return (w - 1) * 7 + 1, w * 7


def week_start_cycle(cycle: int) -> int:
    return week_bounds(week_global_for_cycle(cycle))[0]


def season_for_week(week_global: int, townlife: dict[str, Any]) -> tuple[int, int]:
    """Return (season number, week within season) for a global week number."""
    weeks = max(1, _int(townlife.get("season_weeks", 4), 4))
    w = max(1, int(week_global))
    return (w - 1) // weeks + 1, (w - 1) % weeks + 1


def _season_length(townlife: dict[str, Any]) -> int:
    return 7 * max(1, _int(townlife.get("season_weeks", 4), 4))


def calendar_for_cycle(cycle: int, townlife: dict[str, Any]) -> dict[str, Any]:
    """Day/week/season labels for an absolute 1-based cycle number."""
    c = max(1, int(cycle))
    weekday_names = townlife.get("weekdays") or ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    wi = weekday_index(c)
    wk = week_global_for_cycle(c)
    season, week_in_season = season_for_week(wk, townlife)
    weeks_per_season = max(1, _int(townlife.get("season_weeks", 4), 4))
    season_len = weeks_per_season * 7
    season_start = (season - 1) * season_len + 1
    return {
        "day": c, "weekday": str(weekday_names[wi % len(weekday_names)]),
        "weekday_index": wi, "week": wk, "week_in_season": week_in_season,
        "week_global": wk, "season": season, "season_weeks": weeks_per_season,
        "season_start_cycle": season_start, "season_end_cycle": season_start + season_len - 1,
        "week_start_cycle": (wk - 1) * 7 + 1, "week_end_cycle": wk * 7,
        "race_night_weekday": _int(townlife.get("race_night_weekday", 6), 6),
    }


def phase_for_fraction(frac: float, townlife: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Pick the day phase (morning/afternoon/night) and a 24h clock label for a cycle fraction."""
    f = _clamp(float(frac), 0.0, 1.0)
    phases = townlife.get("phases") or []
    prev_until = 0.0
    out: dict[str, Any] | None = None
    for ph in phases:
        until = _float(ph.get("until", 1.0), 1.0)
        if f < until or until >= 1.0:
            prog = _clamp((f - prev_until) / max(1e-9, until - prev_until), 0.0, 1.0)
            out = {"id": str(ph.get("id", "night")), "label": str(ph.get("label", "Night")),
                   "headline": str(ph.get("headline", "")), "progress": round(prog, 3),
                   "start_hour": _float(ph.get("start_hour", 0.0), 0.0)}
            break
        prev_until = until
    if out is None:
        out = {"id": "night", "label": "Night", "headline": "Night at the strips", "progress": 0.5,
               "start_hour": 17.0}
    hour_float = (6.0 + f * 24.0) % 24.0
    hh = int(hour_float)
    mm = int((hour_float - hh) * 60.0)
    return out, "%02d:%02d" % (hh, mm)


# ---------------------------------------------------------------------------
# creation and normalization

def _crew_map(townlife: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(c["id"]): c for c in townlife["crews"]}


def _town_data(townlife: dict[str, Any], town_id: int) -> dict[str, Any]:
    towns = townlife.get("towns") or {}
    return towns.get(str(int(town_id))) or towns.get("100") or next(iter(towns.values()))


def _valid_town(townlife: dict[str, Any], town_id: int) -> int:
    towns = townlife.get("towns") or {}
    if str(int(town_id)) in towns:
        return int(town_id)
    return START_LOCATION_ID if str(START_LOCATION_ID) in towns else _int(next(iter(towns.keys()), START_LOCATION_ID), START_LOCATION_ID)


def _make_routine(rid: int) -> dict[str, str]:
    """Stable in-game daily routine: different morning and afternoon places."""
    kinds = list(ROUTINE_KINDS)
    morning = kinds[_h("routine", rid, "morning") % len(kinds)]
    idx = (_h("routine", rid, "afternoon") + _h("routine", rid, "mix")) % len(kinds)
    afternoon = kinds[idx]
    for step in range(len(kinds)):
        cand = kinds[(idx + step) % len(kinds)]
        if cand != morning:
            afternoon = cand
            break
    return {"morning": morning, "afternoon": afternoon}


def _normalize_routine(rid: int, raw: Any) -> dict[str, str]:
    default = _make_routine(rid)
    if not isinstance(raw, dict):
        return default
    out = dict(default)
    for slot in ("morning", "afternoon"):
        val = str(raw.get(slot, ""))
        if val in ROUTINE_KINDS:
            out[slot] = val
    if out["morning"] == out["afternoon"]:
        out["afternoon"] = next(k for k in ROUTINE_KINDS if k != out["morning"])
    return out


def _new_bot_record(rid: int, crew_id: str) -> dict[str, Any]:
    score = 50 + (_h("mood", rid) % 17) - 8
    return {
        "crew_id": str(crew_id), "routine": _make_routine(rid),
        "mood": {"score": float(score), "events": []},
        "friends": {}, "fresh_parts": None,
    }


def _link_friends(world: dict[str, Any], a: int, b: int, strength: int) -> bool:
    a, b = int(a), int(b)
    if a == b:
        return False
    ba = world["bots"].get(str(a)); bb = world["bots"].get(str(b))
    if not ba or not bb:
        return False
    s = int(_clamp(int(strength), 1, 100))
    fa = ba.setdefault("friends", {}); fb = bb.setdefault("friends", {})
    old_a = _int(fa.get(str(b), 0)); old_b = _int(fb.get(str(a), 0))
    new = max(old_a, old_b, s)
    changed = old_a != new or old_b != new
    fa[str(b)] = new; fb[str(a)] = new
    return changed


def are_friends(world: dict[str, Any], a: int, b: int) -> bool:
    ba = world["bots"].get(str(int(a)))
    if not ba:
        return False
    return str(int(b)) in (ba.get("friends") or {})


def _friend_strength_label(strength: int) -> str:
    if strength >= 80:
        return "Best friends"
    if strength >= 60:
        return "Close friends"
    return "Friends"


def feed_add(world: dict[str, Any], kind: str, text: str, now: float, cycle: int,
             bot_ids: list[int] | None = None, **extra: Any) -> dict[str, Any]:
    seq = int(world.get("feed_seq", 0) or 0) + 1
    world["feed_seq"] = seq
    entry: dict[str, Any] = {
        "seq": seq, "at": float(now), "cycle": int(cycle), "kind": str(kind),
        "text": str(text), "bot_ids": [int(x) for x in (bot_ids or [])],
    }
    entry.update(extra)
    feed = world.setdefault("feed", [])
    feed.append(entry)
    if len(feed) > FEED_LIMIT:
        del feed[:len(feed) - FEED_LIMIT]
    return entry


def _cycle_bucket(world: dict[str, Any], cycle: int) -> dict[str, Any]:
    cs = world.setdefault("cycle_stats", {})
    key = str(int(cycle))
    bucket = cs.get(key)
    if not isinstance(bucket, dict):
        bucket = {"points": {}, "wins": {}, "losses": {}, "bests": {}}
        cs[key] = bucket
    bucket.setdefault("points", {}); bucket.setdefault("wins", {})
    bucket.setdefault("losses", {}); bucket.setdefault("bests", {})
    return bucket


def create(racers: list[dict[str, Any]], ledger: dict[str, Any], current_cycle: int, now: float,
           townlife: dict[str, Any], locations: list[dict[str, Any]],
           membership: dict[int, str] | None = None) -> dict[str, Any]:
    """Create a fresh world state for the current roster and backfill current-week stats.

    ``membership`` optionally maps bot id -> real team id (string) from the team
    registry; bots mapped to "" are free agents.  Without it the old mock crew
    hash assignment is used (tests/backward compatibility).
    """
    ids = sorted(int(r["id"]) for r in (racers or []))
    by_id = {int(r["id"]): r for r in (racers or [])}
    crew_ids = [str(c["id"]) for c in townlife["crews"]]
    counts = {cid: 0 for cid in crew_ids}
    world: dict[str, Any] = {
        "version": WORLD_VERSION, "created_at": float(now), "installed_cycle": max(1, int(current_cycle)),
        "bots": {}, "rivalries": {}, "feed": [], "feed_seq": 0, "cycle_stats": {},
        "seen_race_seq": 0, "seen_time_seq": 0,
        "season_points": {}, "season_wins": {}, "season_losses": {},
        "race_nights": [], "seasons": [], "season": 1,
    }

    def pick_crew(rid: int) -> str:
        if membership is not None and rid in membership:
            cid = str(membership[rid] or "")
            return cid if cid in counts else ""
        if not crew_ids:
            return ""
        return min(crew_ids, key=lambda c: (counts[c], _h("crewpick", rid, c)))

    for rid in sorted(ids, key=lambda r: (_h("crewdeal", r), r)):
        cid = pick_crew(rid)
        if cid:
            counts[cid] += 1
        world["bots"][str(rid)] = _new_bot_record(rid, cid)

    # Friends: pair teammates in a deterministic ring, then one friend outside the team
    # (same-town residents preferred). All links are symmetric.
    by_crew: dict[str, list[int]] = {cid: [] for cid in crew_ids}
    for rid in ids:
        cid = world["bots"][str(rid)]["crew_id"]
        if cid:
            by_crew.setdefault(cid, []).append(rid)
    for cid, members in by_crew.items():
        order = sorted(members, key=lambda r: (_h("crewring", r), r))
        for i in range(0, len(order) - 1, 2):
            a, b = order[i], order[i + 1]
            _link_friends(world, a, b, 45 + _h("fs", min(a, b), max(a, b)) % 26)
        if len(order) % 2 == 1 and len(order) > 1:
            _link_friends(world, order[-1], order[0], 45 + _h("fs", order[-1], order[0]) % 26)
    for rid in ids:
        my_crew = world["bots"][str(rid)]["crew_id"]
        my_town = _int(by_id[rid].get("location_id", START_LOCATION_ID), START_LOCATION_ID)
        candidates = [x for x in ids if x != rid and world["bots"][str(x)]["crew_id"] != my_crew]
        if candidates:
            best = min(candidates, key=lambda x: (0 if _int(by_id[x].get("location_id", START_LOCATION_ID), START_LOCATION_ID) == my_town else 1,
                                                  _h("cross", min(rid, x), max(rid, x))))
            _link_friends(world, rid, best, 35 + _h("fx", min(rid, best), max(rid, best)) % 26)

    feed_add(world, "world",
             "The city lights come on: %d residents, %d teams and %d neighborhoods are now living in the simulated world."
             % (len(ids), len(crew_ids), len(locations or [])), now, int(current_cycle))
    # Backfill kept history for rivalries / stories / moods; only current-week rows feed the points.
    ingest(world, ledger, racers, now, townlife, current_cycle=int(current_cycle),
           min_cycle=week_start_cycle(int(current_cycle)), locations=locations)
    return world


def normalize(saved: Any, racers: list[dict[str, Any]], ledger: dict[str, Any], current_cycle: int,
              now: float, townlife: dict[str, Any], locations: list[dict[str, Any]],
              membership: dict[int, str] | None = None) -> tuple[dict[str, Any], bool]:
    """Repair a loaded world block and add any new racers. Returns (world, changed)."""
    if not isinstance(saved, dict) or not isinstance(saved.get("bots"), dict):
        return create(racers, ledger, current_cycle, now, townlife, locations, membership=membership), True
    world = saved
    changed = False
    crew_ids = [str(c["id"]) for c in townlife["crews"]]
    crews = _crew_map(townlife)
    for key, default in (("feed", []), ("cycle_stats", {}), ("rivalries", {}), ("season_points", {}),
                         ("season_wins", {}), ("season_losses", {}), ("race_nights", []), ("seasons", [])):
        if not isinstance(world.get(key), type(default)):
            world[key] = default
            changed = True
    for key, default in (("feed_seq", 0), ("seen_race_seq", 0), ("seen_time_seq", 0), ("season", 1), ("version", WORLD_VERSION)):
        try:
            val = int(world.get(key, default) or 0)
        except (TypeError, ValueError):
            val = default
        if val != world.get(key):
            world[key] = val
            changed = True
    if "created_at" not in world:
        world["created_at"] = float(now); changed = True
    if "installed_cycle" not in world:
        world["installed_cycle"] = max(1, int(current_cycle)); changed = True

    by_id = {int(r["id"]): r for r in (racers or [])}
    ids = set(by_id.keys())
    for key in list(world["bots"].keys()):
        try:
            rid = int(key)
        except (TypeError, ValueError):
            rid = -1
        if rid not in ids:
            world["bots"].pop(key, None); changed = True
            continue
        b = world["bots"][key]
        desired: str | None = None
        if membership is not None and rid in membership:
            desired = str(membership[rid] or "")
            if desired and desired not in crews:
                desired = ""
        if not isinstance(b, dict):
            cid = desired if desired is not None else (crew_ids[0] if crew_ids else "")
            world["bots"][key] = _new_bot_record(rid, cid); changed = True
            continue
        if desired is not None:
            if str(b.get("crew_id")) != desired:
                b["crew_id"] = desired
                changed = True
        elif str(b.get("crew_id")) not in crews:
            counts = {cid: 0 for cid in crew_ids}
            for other in world["bots"].values():
                if isinstance(other, dict) and str(other.get("crew_id")) in counts:
                    counts[str(other["crew_id"])] += 1
            b["crew_id"] = min(crew_ids, key=lambda c: (counts[c], _h("crewpick", rid, c))) if crew_ids else ""
            changed = True
        routine = _normalize_routine(rid, b.get("routine"))
        if routine != b.get("routine"):
            b["routine"] = routine; changed = True
        mood = b.get("mood")
        if not isinstance(mood, dict):
            b["mood"] = {"score": float(50 + (_h("mood", rid) % 17) - 8), "events": []}; changed = True
        else:
            try:
                sc = float(mood.get("score", 50.0))
            except (TypeError, ValueError):
                sc = 50.0
            sc = _clamp(sc, 0.0, 100.0)
            if sc != mood.get("score"):
                mood["score"] = sc; changed = True
            evs = mood.get("events")
            if not isinstance(evs, list):
                mood["events"] = []; changed = True
            elif len(evs) > MOOD_EVENT_LIMIT:
                del evs[:len(evs) - MOOD_EVENT_LIMIT]; changed = True
        if not isinstance(b.get("friends"), dict):
            b["friends"] = {}; changed = True
        fp = b.get("fresh_parts")
        if fp is not None and not isinstance(fp, dict):
            b["fresh_parts"] = None; changed = True
        for legacy in ("job", "shift"):
            if legacy in b:
                b.pop(legacy, None); changed = True

    # Add racers that joined after the world was created.
    for rid in sorted(ids):
        if str(rid) not in world["bots"]:
            if membership is not None and rid in membership:
                cid = str(membership[rid] or "")
                if cid and cid not in crews:
                    cid = ""
            else:
                counts = {cid: 0 for cid in crew_ids}
                for b in world["bots"].values():
                    if isinstance(b, dict) and str(b.get("crew_id")) in counts:
                        counts[str(b["crew_id"])] += 1
                cid = min(crew_ids, key=lambda c: (counts[c], _h("crewpick", rid, c))) if crew_ids else ""
            world["bots"][str(rid)] = _new_bot_record(rid, cid)
            changed = True
    # New bots (and bots without any crew mate friends) get one link outside their crew.
    for key, b in world["bots"].items():
        rid = int(key)
        if b.get("friends"):
            continue
        others = [x for x in sorted(ids) if x != rid and world["bots"][str(x)]["crew_id"] != b["crew_id"]]
        if others:
            best = min(others, key=lambda x: _h("newfriend", min(rid, x), max(rid, x)))
            _link_friends(world, rid, best, 35 + _h("nf", min(rid, best), max(rid, best)) % 26)
            changed = True

    # Symmetric, existing friends only; drop stale ids, equalise pairs and cap.
    for key, b in world["bots"].items():
        if not isinstance(b, dict):
            continue
        friends = b.get("friends") or {}
        clean: dict[str, int] = {}
        for fkey, val in friends.items():
            try:
                fid = int(fkey); strength = int(_clamp(int(val), 1, 100))
            except (TypeError, ValueError):
                changed = True
                continue
            if fid == int(key) or fid not in ids:
                changed = True
                continue
            clean[str(fid)] = max(clean.get(str(fid), 0), strength)
        if len(clean) > FRIEND_LIMIT:
            clean = dict(sorted(clean.items(), key=lambda kv: (-kv[1], int(kv[0])))[:FRIEND_LIMIT])
            changed = True
        if clean != friends:
            b["friends"] = clean; changed = True
    for key, b in world["bots"].items():
        rid = int(key)
        for fkey, val in list((b.get("friends") or {}).items()):
            other = world["bots"].get(str(fkey))
            if other is None:
                continue
            other_f = other.setdefault("friends", {})
            cur = _int(other_f.get(str(rid), 0))
            best_val = max(int(val), cur)
            if int(val) != best_val or cur != best_val:
                changed = True
            other_f[str(rid)] = best_val
            b["friends"][str(fkey)] = best_val

    for key in list(world["rivalries"].keys()):
        riv = world["rivalries"].get(key)
        try:
            a_id, b_id = [int(x) for x in str(key).split(":", 1)]
        except (TypeError, ValueError):
            world["rivalries"].pop(key, None); changed = True; continue
        if a_id not in ids or b_id not in ids or a_id == b_id or not isinstance(riv, dict):
            world["rivalries"].pop(key, None); changed = True; continue
    for key, riv in world["rivalries"].items():
        for field in ("races", "a_wins", "b_wins", "close_finishes", "last_streak"):
            try:
                riv[field] = max(0, int(riv.get(field, 0) or 0))
            except (TypeError, ValueError):
                riv[field] = 0; changed = True

    feed = [ev for ev in (world.get("feed") or []) if isinstance(ev, dict)]
    if len(feed) > FEED_LIMIT:
        feed = feed[-FEED_LIMIT:]; changed = True
    # Backfilled race stories take the race's own settled time from the ledger when it is
    # still kept there, so a migrated save never shows old races at the migration minute.
    race_at_by_seq = {}
    for rc in (ledger.get("races") or []):
        if isinstance(rc, dict) and rc.get("at") is not None:
            race_at_by_seq[_int(rc.get("seq", 0))] = _float(rc.get("at"))
    for ev in feed:
        if ev.get("kind") == "race" and ev.get("race_seq") is not None:
            real_at = race_at_by_seq.get(_int(ev.get("race_seq")))
            if real_at is not None and abs(_float(ev.get("at"), 0.0) - real_at) > 0.001:
                ev["at"] = real_at; changed = True
    world["feed"] = feed
    for key, cap in (("race_nights", RACE_NIGHT_LIMIT), ("seasons", SEASON_LIMIT)):
        arr = world.get(key) or []
        if len(arr) > cap:
            world[key] = arr[-cap:]; changed = True
    if int(world.get("season", 1) or 1) < 1:
        world["season"] = 1; changed = True
    if membership is not None:
        # Milestone 31: the old location-based mock crews are gone.  Archives and
        # stories written before the switch must not keep presenting them as teams.
        valid = {str(c["id"]) for c in townlife["crews"]}
        if strip_legacy_crew_honours(world, valid):
            changed = True
    return world, changed


LEGACY_CREW_IDS = frozenset({"night_shift", "backfire_club", "rustbelt_rebels",
                             "creekside_current", "vista_vultures", "diamond_edge"})
LEGACY_CREW_NAMES = ("the night shift", "night shift", "backfire club", "rustbelt rebels",
                     "creekside current", "vista vultures", "diamond edge")


def _clear_legacy_crew_fields(row: Any, valid_ids: set[str]) -> bool:
    """Blank out crew_name/crew_id/crew_color on an archived row when it names an old mock crew."""
    if not isinstance(row, dict):
        return False
    cid = str(row.get("crew_id", "") or "")
    cname = str(row.get("crew_name", "") or "").strip().lower()
    legacy = (cid in LEGACY_CREW_IDS) or (cid and cid not in valid_ids) or (not cid and cname in LEGACY_CREW_NAMES)
    if not legacy:
        return False
    changed = False
    for key in ("crew_id", "crew_name", "crew_color"):
        if row.get(key):
            row[key] = ""
            changed = True
    return changed


def strip_legacy_crew_honours(world: dict[str, Any], valid_ids: set[str] | None = None) -> bool:
    """Remove pre-Milestone-31 location-crew honours/stories from a migrated world.

    Old Race Night / season archives keep their real race points and top-five
    racers, but a crew cup / crew title belonging to a removed mock crew is
    dropped (set to None) and old crew labels on rows are blanked.  Feed stories
    announcing an old mock crew or "Crew Cup" are removed.  Returns True if changed.
    """
    valid = {str(x) for x in (valid_ids or set())} - set(LEGACY_CREW_IDS)
    changed = False

    def bad_crew(node: Any) -> bool:
        if not isinstance(node, dict):
            return False
        cid = str(node.get("id", "") or "")
        return bool(cid) and (cid in LEGACY_CREW_IDS or cid not in valid)

    for rn in world.get("race_nights") or []:
        if not isinstance(rn, dict):
            continue
        if bad_crew(rn.get("crew_cup")):
            rn["crew_cup"] = None; changed = True
        # Old Race Night archives may carry sub-0.500 reactions (pre-floor bug); the
        # original 0.500 s baseline applies there too.
        qrt = rn.get("quickest_rt")
        if isinstance(qrt, dict):
            for key in ("value", "best_rt"):
                if qrt.get(key) is None:
                    continue
                try:
                    if float(qrt[key]) < 0.5 - 1e-9:
                        qrt[key] = 0.5; changed = True
                except (TypeError, ValueError):
                    pass
        for key in ("driver", "quickest", "best_trap", "quickest_rt"):
            if _clear_legacy_crew_fields(rn.get(key), valid):
                changed = True
        for key in ("top5", "town_champions"):
            for row in rn.get(key) or []:
                if _clear_legacy_crew_fields(row, valid):
                    changed = True
    for sn in world.get("seasons") or []:
        if not isinstance(sn, dict):
            continue
        if bad_crew(sn.get("crew_champion")):
            sn["crew_champion"] = None; changed = True
        for key in ("champion", "runner_up"):
            if _clear_legacy_crew_fields(sn.get(key), valid):
                changed = True
        for row in sn.get("top5") or []:
            if _clear_legacy_crew_fields(row, valid):
                changed = True
    feed = world.get("feed")
    if isinstance(feed, list):
        kept = []
        for ev in feed:
            if not isinstance(ev, dict):
                kept.append(ev)
                continue
            text = str(ev.get("text", "") or "")
            low = text.lower()
            if "crew cup" in low or "crew title" in low or any(name in low for name in LEGACY_CREW_NAMES):
                changed = True
                continue
            new_text = text.replace(" residents, 6 crews ", " residents, 6 teams ").replace(" crews and ", " teams and ")

            def _floor_light(match: "re.Match[str]") -> str:
                try:
                    return match.group(1) + ("0.500" if float(match.group(2)) < 0.5 - 1e-9 else match.group(2)) + " s"
                except ValueError:
                    return match.group(0)
            new_text = re.sub(r"(quickest light \S+ )(\d+\.\d+) s", _floor_light, new_text)
            if new_text != text:
                ev["text"] = new_text; changed = True
            kept.append(ev)
        if len(kept) != len(feed):
            world["feed"] = kept
    return changed


# ---------------------------------------------------------------------------
# moods, friendships and races

def _mood_add(world: dict[str, Any], rid: int, delta: float, text: str, now: float, cycle: int) -> None:
    b = world["bots"].get(str(int(rid)))
    if not b:
        return
    mood = b.setdefault("mood", {"score": 50.0, "events": []})
    score = _clamp(_float(mood.get("score", 50.0), 50.0) + float(delta), 0.0, 100.0)
    mood["score"] = round(score, 2)
    evs = mood.setdefault("events", [])
    evs.append({"at": float(now), "cycle": int(cycle), "delta": round(float(delta), 2), "text": str(text)})
    if len(evs) > MOOD_EVENT_LIMIT:
        del evs[:len(evs) - MOOD_EVENT_LIMIT]


def _mood_drift(world: dict[str, Any], rid: int) -> None:
    b = world["bots"].get(str(int(rid)))
    if not b:
        return
    mood = b.setdefault("mood", {"score": 50.0, "events": []})
    score = _float(mood.get("score", 50.0), 50.0)
    if score < 50.0:
        score = min(50.0, score + 1.0)
    elif score > 50.0:
        score = max(50.0, score - 1.0)
    mood["score"] = round(score, 2)


def note_day_mood(world: dict[str, Any], racers: list[dict[str, Any]], now: float, cycle: int,
                  tournament_deltas: dict[int, int] | None) -> None:
    """Daily mood step at a cycle boundary: drift home plus the tournament outcome."""
    if world is None:
        return
    deltas = tournament_deltas or {}
    for racer in racers:
        rid = int(racer["id"])
        if str(rid) not in world["bots"]:
            continue
        _mood_drift(world, rid)
        delta = int(deltas.get(rid, 0) or 0)
        if delta >= 350:
            _mood_add(world, rid, 2, "Big day in the bracket (+$%d)" % delta, now, cycle)
        elif delta < 0:
            _mood_add(world, rid, -3, "Rough day in the bracket (-$%d)" % abs(delta), now, cycle)


def rivalry_heat(riv: dict[str, Any]) -> int:
    races = _int(riv.get("races", 0)); aw = _int(riv.get("a_wins", 0)); bw = _int(riv.get("b_wins", 0))
    heat = races * 2 + min(aw, bw) * 2 + _int(riv.get("close_finishes", 0))
    if _int(riv.get("last_stake", 0)) >= 100:
        heat += 2
    margin = riv.get("last_margin")
    if margin is not None and _float(margin, 9.0) <= 0.10:
        heat += 2
    return int(heat)


def rivalry_label(heat: int) -> str:
    if heat >= 12:
        return "Heated rivalry"
    if heat >= 6:
        return "Rivalry"
    return "Rivals"


def _process_race(world: dict[str, Any], race: dict[str, Any], now: float, townlife: dict[str, Any],
                  racers_by_id: dict[int, dict[str, Any]], min_cycle: int | None = None) -> None:
    try:
        wid = int(race["winner_id"]); lid = int(race["loser_id"]); seq = int(race.get("seq", 0) or 0)
    except (KeyError, TypeError, ValueError):
        return
    if str(wid) not in world["bots"] or str(lid) not in world["bots"] or wid == lid:
        return
    a_id, b_id = (wid, lid) if wid < lid else (lid, wid)
    key = "%d:%d" % (a_id, b_id)
    riv = world["rivalries"].get(key)
    if not isinstance(riv, dict):
        riv = {"a_id": a_id, "b_id": b_id, "races": 0, "a_wins": 0, "b_wins": 0,
               "last_winner_id": None, "last_at": None, "last_stake": 0, "last_margin": None,
               "close_finishes": 0, "last_streak": 0}
        world["rivalries"][key] = riv
    prev_races = _int(riv.get("races", 0)); prev_winner = riv.get("last_winner_id")
    prev_streak = _int(riv.get("last_streak", 0))
    friends = are_friends(world, wid, lid)
    stake = max(0, _int(race.get("stake", 0)))
    cycle = _int(race.get("cycle", 0))
    try:
        race_at = float(race.get("at")) if race.get("at") is not None else float(now)
    except (TypeError, ValueError):
        race_at = float(now)
    w_total = race.get("winner_total"); l_total = race.get("loser_total")
    margin: float | None = None
    if w_total is not None and l_total is not None:
        try:
            margin = abs(float(w_total) - float(l_total))
        except (TypeError, ValueError):
            margin = None
    close = margin is not None and margin <= 0.08
    heat_before = rivalry_heat(riv)

    riv["races"] = prev_races + 1
    if wid == a_id:
        riv["a_wins"] = _int(riv.get("a_wins", 0)) + 1
    else:
        riv["b_wins"] = _int(riv.get("b_wins", 0)) + 1
    if close:
        riv["close_finishes"] = _int(riv.get("close_finishes", 0)) + 1
    streak = prev_streak + 1 if prev_winner == wid and prev_races > 0 else 1
    riv.update({"last_winner_id": wid, "last_at": race_at,
                "last_stake": stake, "last_margin": (round(margin, 3) if margin is not None else None),
                "last_streak": streak, "last_cycle": cycle or None, "last_race_seq": seq})
    heat_after = rivalry_heat(riv)

    if cycle > 0 and (min_cycle is None or cycle >= int(min_cycle)):
        bucket = _cycle_bucket(world, cycle)
        bucket["points"][str(wid)] = _int(bucket["points"].get(str(wid), 0)) + 3
        bucket["points"][str(lid)] = _int(bucket["points"].get(str(lid), 0)) + 1
        bucket["wins"][str(wid)] = _int(bucket["wins"].get(str(wid), 0)) + 1
        bucket["losses"][str(lid)] = _int(bucket["losses"].get(str(lid), 0)) + 1

    # Moods: the result itself plus a small ripple through each racer's friends.
    wname = str(race.get("winner_name") or racers_by_id.get(wid, {}).get("name") or wid)
    lname = str(race.get("loser_name") or racers_by_id.get(lid, {}).get("name") or lid)
    delta = 4 + (2 if (heat_before >= 6 or prev_races >= 3) else 0) + (1 if stake >= 100 else 0)
    _mood_add(world, wid, delta, "Beat %s at Rivals Strip (+$%d)" % (lname, stake), race_at, cycle or 0)
    _mood_add(world, lid, -delta, "Lost to %s at Rivals Strip (-$%d)" % (wname, stake), race_at, cycle or 0)
    for fkey in list((world["bots"][str(wid)].get("friends") or {}).keys()):
        fid = _int(fkey, -1)
        if fid != lid and str(fid) in world["bots"]:
            _mood_add(world, fid, 1, "Friend %s won at Rivals Strip" % wname, race_at, cycle or 0)
    for fkey in list((world["bots"][str(lid)].get("friends") or {}).keys()):
        fid = _int(fkey, -1)
        if fid != wid and str(fid) in world["bots"]:
            _mood_add(world, fid, -1, "Friend %s lost at Rivals Strip" % lname, race_at, cycle or 0)

    # Racing a friend is a friendly rivalry: the bond grows a little.
    if friends:
        fa = world["bots"][str(wid)].setdefault("friends", {})
        fb = world["bots"][str(lid)].setdefault("friends", {})
        new_strength = int(_clamp(max(_int(fa.get(str(lid), 50), 50), _int(fb.get(str(wid), 50), 50)) + 1, 1, 100))
        fa[str(lid)] = new_strength; fb[str(wid)] = new_strength

    # Story line from the real numbers.
    aw = _int(riv.get("a_wins", 0)); bw = _int(riv.get("b_wins", 0))
    a_name = str(racers_by_id.get(a_id, {}).get("name") or (wname if wid == a_id else lname))
    b_name = str(racers_by_id.get(b_id, {}).get("name") or (wname if wid == b_id else lname))
    if aw > bw:
        series = "%s lead %d-%d" % (a_name, aw, bw)
    elif bw > aw:
        series = "%s lead %d-%d" % (b_name, bw, aw)
    else:
        series = "series level at %d-%d" % (aw, bw)
    if margin is not None:
        by_txt = "by %.3f s" % margin
        apart = "%.3f s apart" % margin
    else:
        by_txt = "at Rivals Strip"
        apart = "at Rivals Strip"
    photo = "Photo finish: " if close else ""
    if prev_races == 0:
        text = "%sFirst meeting: %s beats %s %s for $%d." % (photo, wname, lname, by_txt, stake)
    elif prev_winner == wid:
        text = "%s%s makes it %d straight over %s, %s for $%d (%s)." % (photo, wname, streak, lname, apart, stake, series)
    elif prev_winner == lid:
        text = "%sPayback: %s turns the tables on %s, winning %s for $%d (%s)." % (photo, wname, lname, by_txt, stake, series)
    else:
        text = "%s%s beats %s %s for $%d (%s)." % (photo, wname, lname, by_txt, stake, series)
    if friends:
        text += " The two are friends off the strip."
    elif heat_after >= 12:
        text += " This one is turning into a proper rivalry."
    feed_add(world, "race", text, race_at, cycle or 0, bot_ids=[wid, lid], race_seq=seq,
             margin=(round(margin, 3) if margin is not None else None))


def ingest(world: dict[str, Any], ledger: dict[str, Any], racers: list[dict[str, Any]], now: float,
           townlife: dict[str, Any], current_cycle: int | None = None, min_cycle: int | None = None,
           locations: list[dict[str, Any]] | None = None) -> dict[str, int]:
    """Consume new ledger race rows and time slips into world stories, rivalries and weekly stats."""
    racers_by_id = {int(r["id"]): r for r in (racers or [])}
    new_races = 0
    seen_race = _int(world.get("seen_race_seq", 0))
    races = [r for r in (ledger.get("races") or [])
             if isinstance(r, dict) and _int(r.get("seq", 0)) > seen_race]
    races.sort(key=lambda r: _int(r.get("seq", 0)))
    for rc in races:
        seq = _int(rc.get("seq", 0))
        _process_race(world, rc, now, townlife, racers_by_id, min_cycle=min_cycle)
        world["seen_race_seq"] = max(seen_race, seq)
        seen_race = _int(world["seen_race_seq"])
        new_races += 1

    new_times = 0
    seen_time = _int(world.get("seen_time_seq", 0))
    times = [t for t in (ledger.get("times") or [])
             if isinstance(t, dict) and _int(t.get("seq", 0)) > seen_time]
    times.sort(key=lambda t: _int(t.get("seq", 0)))
    for t in times:
        seq = _int(t.get("seq", 0)); cyc = _int(t.get("cycle", 0))
        if cyc > 0 and (min_cycle is None or cyc >= int(min_cycle)):
            rid = _int(t.get("bot_id", 0))
            if str(rid) in world["bots"]:
                bucket = _cycle_bucket(world, cyc)
                bests = bucket.setdefault("bests", {})
                entry = bests.get(str(rid))
                if not isinstance(entry, dict):
                    entry = {}
                et = _float(t.get("et", 0.0)); rt = _float(t.get("rt", 0.0)); ts = _float(t.get("ts", 0.0))
                entry["best_et"] = (min(_float(entry["best_et"]), et) if entry.get("best_et") is not None else et)
                entry["best_rt"] = (min(_float(entry["best_rt"]), rt) if entry.get("best_rt") is not None else rt)
                entry["best_ts"] = (max(_float(entry["best_ts"]), ts) if entry.get("best_ts") is not None else ts)
                entry["slips"] = _int(entry.get("slips", 0)) + 1
                bests[str(rid)] = entry
        seen_time = max(seen_time, seq)
        world["seen_time_seq"] = seen_time
        new_times += 1
    return {"races": new_races, "times": new_times}


# ---------------------------------------------------------------------------
# weekly standings, Race Night and seasons

def aggregate_cycles(world: dict[str, Any], start_cycle: int, end_cycle: int) -> dict[int, dict[str, Any]]:
    """Sum weekly points/wins/losses and best time slips per bot over a cycle range."""
    agg: dict[int, dict[str, Any]] = {}
    cs = world.get("cycle_stats") or {}
    for cyc in range(int(start_cycle), int(end_cycle) + 1):
        bucket = cs.get(str(cyc))
        if not isinstance(bucket, dict):
            continue
        for section in ("points", "wins", "losses"):
            for key, val in (bucket.get(section) or {}).items():
                try:
                    rid = int(key)
                except (TypeError, ValueError):
                    continue
                item = agg.setdefault(rid, {"points": 0, "wins": 0, "losses": 0,
                                            "best_et": None, "best_rt": None, "best_ts": None})
                item[section] += int(val or 0)
        for key, best in (bucket.get("bests") or {}).items():
            try:
                rid = int(key)
            except (TypeError, ValueError):
                continue
            item = agg.setdefault(rid, {"points": 0, "wins": 0, "losses": 0,
                                        "best_et": None, "best_rt": None, "best_ts": None})
            if isinstance(best, dict):
                for metric, lower in (("best_et", True), ("best_rt", True), ("best_ts", False)):
                    if best.get(metric) is None:
                        continue
                    val = _float(best[metric])
                    old = item.get(metric)
                    if old is None or (val < old if lower else val > old):
                        item[metric] = val
    return agg


def _meta(rid: int, racers_by_id: dict[int, dict[str, Any]], world: dict[str, Any],
          loc_by_id: dict[int, dict[str, Any]], townlife: dict[str, Any]) -> dict[str, Any]:
    r = racers_by_id.get(rid, {})
    b = world["bots"].get(str(rid), {})
    crews = _crew_map(townlife)
    crew = crews.get(str(b.get("crew_id")), {})
    roles = (townlife or {}).get("team_roles") or {}
    role_name = str(roles.get(str(rid)) or ("Member" if crew else "Free agent"))
    lid = _int(r.get("location_id", START_LOCATION_ID), START_LOCATION_ID) or START_LOCATION_ID
    loc = loc_by_id.get(lid) or {"id": lid, "name": "Toreno"}
    return {
        "id": rid, "name": str(r.get("name", "Bot %d" % rid)),
        "color": "#" + str(r.get("color", "888888")).lstrip("#"),
        "town_id": int(loc["id"]), "town_name": str(loc["name"]),
        "crew_id": str(crew.get("id", "")), "crew_name": str(crew.get("name", "")),
        "crew_color": str(crew.get("color", "#8b98aa")), "crew_role": role_name,
        "model_name": str(r.get("model_name", "")),
    }


def _rank_key(v: dict[str, Any]) -> tuple:
    et = v.get("best_et")
    return (-int(v.get("points", 0)), -int(v.get("wins", 0)), (float(et) if et is not None else 1e9), int(v["id"]))


def _weekly_views(world: dict[str, Any], racers: list[dict[str, Any]], agg: dict[int, dict[str, Any]],
                  townlife: dict[str, Any], locations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    racers_by_id = {int(r["id"]): r for r in (racers or [])}
    loc_by_id = {int(l["id"]): l for l in (locations or [])}
    views: list[dict[str, Any]] = []
    for racer in racers or []:
        rid = int(racer["id"])
        a = agg.get(rid, {})
        view = _meta(rid, racers_by_id, world, loc_by_id, townlife)
        view.update({
            "points": int(a.get("points", 0)), "wins": int(a.get("wins", 0)), "losses": int(a.get("losses", 0)),
            "best_et": a.get("best_et"),
            "best_rt": (max(0.5, float(a["best_rt"])) if a.get("best_rt") is not None else None),
            "best_ts": a.get("best_ts"),
        })
        views.append(view)
    views.sort(key=_rank_key)
    for i, v in enumerate(views):
        v["rank"] = i + 1
    return views


def _crew_cup_table(world: dict[str, Any], views: list[dict[str, Any]], townlife: dict[str, Any]) -> list[dict[str, Any]]:
    table = []
    for crew in townlife["crews"]:
        cid = str(crew["id"])
        members = [v for v in views if v["crew_id"] == cid]
        table.append({
            "id": cid, "name": str(crew["name"]), "color": str(crew.get("color", "#8b98aa")),
            "points": sum(m["points"] for m in members), "wins": sum(m["wins"] for m in members),
            "losses": sum(m["losses"] for m in members), "members": len(members),
        })
    table.sort(key=lambda c: (-c["points"], -c["wins"], c["id"]))
    return table


def crown_week(world: dict[str, Any], week_global: int, racers: list[dict[str, Any]], now: float,
               townlife: dict[str, Any], locations: list[dict[str, Any]]) -> dict[str, Any]:
    """Close a week: archive Race Night honours, add points to the season and post stories."""
    wk = max(1, int(week_global))
    start, end = week_bounds(wk)
    agg = aggregate_cycles(world, start, end)
    season, wis = season_for_week(wk, townlife)
    views = _weekly_views(world, racers, agg, townlife, locations)

    def brief(v: dict[str, Any] | None) -> dict[str, Any] | None:
        if not v:
            return None
        return {k: v.get(k) for k in ("id", "name", "points", "wins", "losses", "best_et", "town_id",
                                      "town_name", "crew_id", "crew_name", "crew_color", "color", "model_name")}

    driver = brief(views[0] if views else None)
    town_champs: list[dict[str, Any]] = []
    for loc in locations or []:
        lid = int(loc["id"])
        cand = [v for v in views if int(v["town_id"]) == lid]
        top = cand[0] if cand else None
        town_champs.append({
            "town_id": lid, "town_name": str(loc["name"]),
            "bot_id": (top["id"] if top else None), "bot_name": (top["name"] if top else None),
            "points": (top["points"] if top else 0), "wins": (top["wins"] if top else 0),
            "losses": (top["losses"] if top else 0), "best_et": (top["best_et"] if top else None),
            "color": (top["color"] if top else None),
        })
    crew_table = _crew_cup_table(world, views, townlife)
    crew_cup = dict(crew_table[0]) if crew_table else None

    def speed_honor(metric: str, lower_better: bool, unit: str) -> dict[str, Any] | None:
        rows = [v for v in views if v.get(metric) is not None]
        if not rows:
            return None
        rows.sort(key=lambda v: ((float(v[metric]) if lower_better else -float(v[metric])), int(v["id"])))
        v = rows[0]
        val = round(float(v[metric]), 3)
        if metric == "best_rt":
            val = max(0.5, val)  # original 0.500 s reaction floor
        return {"bot_id": v["id"], "bot_name": v["name"], "value": val,
                "unit": unit, metric: val, "color": v["color"],
                "town_name": v["town_name"], "crew_name": v["crew_name"]}

    quickest = speed_honor("best_et", True, "s")
    best_trap = speed_honor("best_ts", False, "mph")
    quickest_rt = speed_honor("best_rt", True, "s")
    top5 = [{"rank": i + 1, "id": v["id"], "name": v["name"], "points": v["points"], "wins": v["wins"],
             "losses": v["losses"], "best_et": v["best_et"], "crew_name": v["crew_name"],
             "town_name": v["town_name"], "color": v["color"]} for i, v in enumerate(views[:5])]
    entry: dict[str, Any] = {
        "season": season, "week": wk, "week_in_season": wis, "cycle": end, "at": float(now),
        "label": "Week %d Race Night" % wk, "season_label": "Season %d, week %d" % (season, wis),
        "driver": driver, "town_champions": town_champs, "crew_cup": crew_cup,
        "quickest": quickest, "best_trap": best_trap, "quickest_rt": quickest_rt, "top5": top5,
    }
    nights = world.setdefault("race_nights", [])
    nights.append(entry)
    if len(nights) > RACE_NIGHT_LIMIT:
        del nights[:len(nights) - RACE_NIGHT_LIMIT]

    sp = world.setdefault("season_points", {}); sw = world.setdefault("season_wins", {})
    sl = world.setdefault("season_losses", {})
    for v in views:
        k = str(v["id"])
        sp[k] = _int(sp.get(k, 0)) + int(v["points"])
        sw[k] = _int(sw.get(k, 0)) + int(v["wins"])
        sl[k] = _int(sl.get(k, 0)) + int(v["losses"])

    if driver:
        feed_add(world, "race_night",
                 "Week %d Race Night (Season %d, week %d): %s takes Driver of the Week with %d pts (%dW-%dL)."
                 % (wk, season, wis, driver["name"], driver["points"], driver["wins"], driver["losses"]),
                 now, end, bot_ids=[driver["id"]], week=wk, season_number=season)
    if crew_cup:
        feed_add(world, "race_night",
                 "%s win the Team Cup in week %d with %d pts." % (crew_cup["name"], wk, crew_cup["points"]),
                 now, end, week=wk, season_number=season)
    honors = []
    if quickest:
        honors.append("quickest pass %s %.3f s" % (quickest["bot_name"], quickest["value"]))
    if best_trap:
        honors.append("best trap %s %.2f mph" % (best_trap["bot_name"], best_trap["value"]))
    if quickest_rt:
        honors.append("quickest light %s %.3f s" % (quickest_rt["bot_name"], quickest_rt["value"]))
    if honors:
        feed_add(world, "race_night", "Week %d speed honours: %s." % (wk, "; ".join(honors)),
                 now, end, week=wk, season_number=season)
    champs = [tc for tc in town_champs if tc.get("bot_id") is not None]
    if champs:
        feed_add(world, "race_night",
                 "Week %d town champions: %s." % (wk, "; ".join("%s, %s (%d pts)" % (tc["town_name"], tc["bot_name"], tc["points"]) for tc in champs)),
                 now, end, week=wk, season_number=season)

    cs = world.get("cycle_stats") or {}
    for key in list(cs.keys()):
        if _int(key, 0) <= end:
            cs.pop(key, None)
    return entry


def end_season(world: dict[str, Any], season_num: int, cyc_end: int, racers: list[dict[str, Any]], now: float,
               townlife: dict[str, Any], locations: list[dict[str, Any]]) -> dict[str, Any]:
    """Close a season: crown the champion and crew champion, archive and reset."""
    season = max(1, int(season_num))
    racers_by_id = {int(r["id"]): r for r in (racers or [])}
    loc_by_id = {int(l["id"]): l for l in (locations or [])}
    rows: list[dict[str, Any]] = []
    for racer in racers or []:
        rid = int(racer["id"])
        v = _meta(rid, racers_by_id, world, loc_by_id, townlife)
        v.update({"points": _int((world.get("season_points") or {}).get(str(rid), 0)),
                  "wins": _int((world.get("season_wins") or {}).get(str(rid), 0)),
                  "losses": _int((world.get("season_losses") or {}).get(str(rid), 0))})
        rows.append(v)
    rows.sort(key=_rank_key)

    def row_brief(v: dict[str, Any] | None) -> dict[str, Any] | None:
        if not v:
            return None
        return {k: v.get(k) for k in ("id", "name", "points", "wins", "losses", "color", "town_name", "town_id",
                                      "crew_name", "crew_id", "crew_color", "model_name")}

    champion = row_brief(rows[0] if rows else None)
    runner_up = row_brief(rows[1] if len(rows) > 1 else None)
    crew_table = _crew_cup_table(world, rows, townlife)
    crew_champion = dict(crew_table[0]) if crew_table else None
    entry = {
        "season": season, "start_cycle": (season - 1) * _season_length(townlife) + 1, "end_cycle": int(cyc_end),
        "at": float(now), "champion": champion, "runner_up": runner_up, "crew_champion": crew_champion,
        "top5": [{"rank": i + 1, "id": v["id"], "name": v["name"], "points": v["points"], "wins": v["wins"],
                  "losses": v["losses"], "crew_name": v["crew_name"], "color": v["color"]} for i, v in enumerate(rows[:5])],
    }
    seasons = world.setdefault("seasons", [])
    seasons.append(entry)
    if len(seasons) > SEASON_LIMIT:
        del seasons[:len(seasons) - SEASON_LIMIT]
    if champion:
        line = "Season %d is in the books: %s takes the title with %d pts (%dW-%dL)" % (
            season, champion["name"], champion["points"], champion["wins"], champion["losses"])
        if runner_up:
            line += ", ahead of %s (%d pts)" % (runner_up["name"], runner_up["points"])
        line += "."
        feed_add(world, "season", line, now, int(cyc_end), bot_ids=[champion["id"]], season_number=season)
    if crew_champion:
        feed_add(world, "season",
                 "%s win the Season %d team title with %d pts." % (crew_champion["name"], season, crew_champion["points"]),
                 now, int(cyc_end), season_number=season)
    world["season_points"] = {}; world["season_wins"] = {}; world["season_losses"] = {}
    world["season"] = season + 1
    return entry


def on_boundary(world: dict[str, Any], racers: list[dict[str, Any]], ledger: dict[str, Any],
                locations: list[dict[str, Any]], done_cycles: list[int], cycle_now: int, now: float,
                townlife: dict[str, Any], bought: list[Any] | None = None,
                moved: list[dict[str, Any]] | None = None, part_purchases: list[dict[str, Any]] | None = None,
                car_name: str = "Honda CRX Si", car_price: int = 4500) -> dict[str, Any]:
    """World side of a cycle boundary: stories, fresh-parts flags, Race Night and seasons."""
    racers_by_id = {int(r["id"]): r for r in (racers or [])}
    bought = list(bought or [])
    moved = list(moved or [])
    part_purchases = list(part_purchases or [])
    result: dict[str, Any] = {"race_nights": [], "seasons": [], "ingested": {}}
    result["ingested"] = ingest(world, ledger, racers, now, townlife, current_cycle=int(cycle_now), locations=locations)

    # Fresh-parts errand flags only live for the day after purchase.
    for b in world["bots"].values():
        if not isinstance(b, dict):
            continue
        fp = b.get("fresh_parts")
        if isinstance(fp, dict) and _int(fp.get("cycle", 0)) != int(cycle_now):
            b["fresh_parts"] = None

    for mv in moved:
        rid = int(mv.get("id", 0) or 0)
        racer = racers_by_id.get(rid, {})
        name = str(mv.get("name") or racer.get("name") or rid)
        feed_add(world, "home",
                 "%s packed up in %s and moved to %s ($%s). The car has a new driveway." % (
                     name, mv.get("from_name", "?"), mv.get("to_name", "?"), format(_int(mv.get("price", 0)), ",")),
                 now, int(cycle_now), bot_ids=[rid], town_id=mv.get("to_id"))
        _mood_add(world, rid, 8, "Moved into a new place in %s" % mv.get("to_name", "a new neighborhood"), now, int(cycle_now))
    for item in bought:
        if isinstance(item, dict):
            rid = int(item.get("id", 0) or 0)
            racer = racers_by_id.get(rid, {})
            name = str(item.get("name") or racer.get("name") or rid)
            to_name = str(item.get("to_name") or racer.get("model_name") or car_name)
            from_name = str(item.get("from_name") or "")
            price = int(item.get("price", car_price) or 0)
            if from_name:
                text = ("%s bought a different car: a %s ($%s) is the new race car; the %s stays as a spare."
                        % (name, to_name, format(price, ","), from_name))
            else:
                text = "%s bought a %s ($%s) as a new race car." % (name, to_name, format(price, ","))
            feed_add(world, "car", text, now, int(cycle_now), bot_ids=[rid],
                     model_id=int(item.get("to_model", 0) or 0), model_name=to_name)
            _mood_add(world, rid, 5, "Bought a new car: %s" % to_name, now, int(cycle_now))
        else:
            # Legacy int list fallback (older callers/tests passing bought bot ids).
            rid = int(item)
            racer = racers_by_id.get(rid, {})
            name = str(racer.get("name") or rid)
            feed_add(world, "car",
                     "%s bought another car for the garage: a %s ($%s)." % (name, car_name, format(int(car_price), ",")),
                     now, int(cycle_now), bot_ids=[rid])
            _mood_add(world, rid, 5, "Bought another car", now, int(cycle_now))

    by_bot: dict[int, list[dict[str, Any]]] = {}
    for p in part_purchases:
        by_bot.setdefault(int(p.get("bot_id", 0)), []).append(p)
    for rid, items in by_bot.items():
        racer = racers_by_id.get(rid, {})
        name = str(racer.get("name") or rid)
        b = world["bots"].get(str(rid))
        if not b:
            continue
        total = sum(_int(p.get("price", 0)) for p in items)
        names_all = [str(p.get("name", "part")) for p in items]
        # Remember which shop each part came from. A bot may buy at its town shop and
        # at lower-ranked town shops, so one morning parts run can visit several shops.
        shops: list[dict[str, Any]] = []
        shop_groups: dict[tuple[int, str], dict[str, Any]] = {}
        for p in items:
            sid = _int(p.get("town_id", 0), 0)
            sname = str(p.get("town_name") or "town")
            key = (sid, sname)
            grp = shop_groups.get(key)
            if grp is None:
                grp = {"town_id": sid, "town_name": sname, "names": []}
                shop_groups[key] = grp
                shops.append(grp)
            grp["names"].append(str(p.get("name", "part")))
        b["fresh_parts"] = {"cycle": int(cycle_now), "names": names_all, "shops": shops}
        if len(items) == 1:
            p = items[0]
            town_name = str(p.get("town_name") or "town")
            text = "%s stopped by %s Parts Shop and fitted %s ($%s)" % (name, town_name, p.get("name", "a part"), format(_int(p.get("price", 0)), ","))
            if p.get("kit_label"):
                text += ", a complete %s kit" % p["kit_label"]
            if p.get("swapped_out"):
                text += ", swapping out %s" % ", ".join(str(x) for x in p["swapped_out"])
            text += "."
        elif len(shops) == 1:
            town_name = shops[0]["town_name"]
            joined = " and ".join("%s ($%s)" % (p.get("name", "part"), format(_int(p.get("price", 0)), ",")) for p in items)
            text = "%s spent $%s at %s Parts Shop on %s" % (name, format(total, ","), town_name, joined)
            swaps: list[str] = []
            for p in items:
                for s in p.get("swapped_out") or []:
                    if str(s) not in swaps:
                        swaps.append(str(s))
            if swaps:
                text += "; swapped out: %s" % ", ".join(swaps)
            text += "."
        else:
            # Several shops in one parts run: name the actual shop for every part.
            parts_txt = "; ".join("%s ($%s) at %s Parts Shop" % (
                p.get("name", "part"), format(_int(p.get("price", 0)), ","), str(p.get("town_name") or "town")) for p in items)
            kit_labels = [str(p.get("kit_label")) for p in items if p.get("kit_label")]
            lead = "built a complete %s kit from several shops" % kit_labels[0] if kit_labels else "went parts shopping"
            text = "%s %s: %s" % (name, lead, parts_txt)
            swaps = []
            for p in items:
                for s in p.get("swapped_out") or []:
                    if str(s) not in swaps:
                        swaps.append(str(s))
            if swaps:
                text += "; swapped out: %s" % ", ".join(swaps)
            text += "."
        feed_add(world, "parts", text, now, int(cycle_now), bot_ids=[rid], town_id=shops[0]["town_id"])
        for p in items:
            _mood_add(world, rid, 6 if p.get("kit") else 3,
                      "Bought %s ($%s)" % (p.get("name", "a part"), format(_int(p.get("price", 0)), ",")), now, int(cycle_now))

    for cyc in sorted({int(c) for c in (done_cycles or [])}):
        if cyc > 0 and cyc % 7 == 0:
            wk = cyc // 7
            entry = crown_week(world, wk, racers, now, townlife, locations)
            result["race_nights"].append(entry)
            weeks_per_season = max(1, _int(townlife.get("season_weeks", 4), 4))
            if (wk - 1) % weeks_per_season == weeks_per_season - 1:
                result["seasons"].append(end_season(world, (wk - 1) // weeks_per_season + 1, cyc, racers, now, townlife, locations))

    keep_from = week_start_cycle(max(1, int(cycle_now)))
    cs = world.get("cycle_stats") or {}
    for key in list(cs.keys()):
        if _int(key, 0) < keep_from:
            cs.pop(key, None)
    return result


# ---------------------------------------------------------------------------
# map anchors and places

def _venue_anchors(locations: list[dict[str, Any]], townlife: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    anchors: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}
    for loc in locations or []:
        lid = int(loc["id"]); name = str(loc["name"])
        town = _town_data(townlife, lid)
        mp = town.get("map") or {}
        cx, cy = _float(mp.get("x"), 200.0), _float(mp.get("y"), 500.0)

        def add(key: str, kind: str, aname: str, note: str) -> dict[str, Any]:
            dx, dy = _VENUE_OFFSETS[kind]
            a = {"id": key, "kind": kind, "town_id": lid, "town_name": name, "name": aname, "note": note,
                 "x": round(cx + dx, 1), "y": round(cy + dy, 1)}
            anchors.append(a); by_key[key] = a
            return a

        add("%d:home" % lid, "home", "Homes in %s" % name, "Residential streets")
        garage = town.get("garage") or {}
        add("%d:garage" % lid, "garage", str(garage.get("name", "%s Garage" % name)), str(garage.get("note", "Town garages")))
        dealer = town.get("dealership") or {}
        add("%d:dealer" % lid, "dealer", str(dealer.get("name", "%s Motors" % name)), str(dealer.get("note", "Town dealership")))
        hang = town.get("hangout") or {}
        add("%d:hangout" % lid, "hangout", str(hang.get("name", "Hangout")), str(hang.get("note", "Town hangout")))
        add("%d:shop" % lid, "shop", "%s Parts Shop" % name, "The town parts shop")
        strip = town.get("strip") or {}
        add("%d:strip" % lid, "strip", str(strip.get("name", "%s Strip" % name)), str(strip.get("note", "Town strip")))
    return anchors, by_key


def _pin_xy(anchor: dict[str, Any], rid: int) -> tuple[float, float]:
    r = 9.0 + (_h("pinr", rid, anchor["id"]) % 79) / 10.0
    ang = (_h("pina", rid, anchor["id"]) % 360) * math.pi / 180.0
    return round(float(anchor["x"]) + math.cos(ang) * r, 1), round(float(anchor["y"]) + math.sin(ang) * r * 0.72, 1)


def _place_for(rid: int, b: dict[str, Any], racer: dict[str, Any], activity: str, phase_id: str, cycle: int,
               by_anchor_key: dict[str, dict[str, Any]], townlife: dict[str, Any],
               loc_by_id: dict[int, dict[str, Any]]) -> dict[str, Any]:
    town_id = _int(racer.get("location_id", START_LOCATION_ID), START_LOCATION_ID) or START_LOCATION_ID
    town_name = str((loc_by_id.get(town_id) or {}).get("name") or town_id)
    town = _town_data(townlife, town_id)
    routine = _normalize_routine(rid, b.get("routine"))
    fallback = next(iter(by_anchor_key.values()), None)
    if fallback is None:
        fallback = {"id": "unknown", "kind": "home", "town_id": town_id, "town_name": town_name,
                    "name": "Home", "note": "", "x": 200.0, "y": 500.0}

    def anchor_in(tid: int, kind: str) -> dict[str, Any]:
        found = by_anchor_key.get("%d:%s" % (int(tid), kind))
        if found is not None:
            return found
        for cand in by_anchor_key.values():
            if cand["town_id"] == int(tid) and cand["kind"] == kind:
                return cand
        for cand in by_anchor_key.values():
            if cand["kind"] == kind:
                return cand
        return fallback

    def anchor(kind: str) -> dict[str, Any]:
        return anchor_in(town_id, kind)

    home, shop, garage = anchor("home"), anchor("shop"), anchor("garage")
    fresh = b.get("fresh_parts") if isinstance(b.get("fresh_parts"), dict) else None
    fresh_names = [str(x) for x in (fresh or {}).get("names") or []]
    # The errand list carries per-shop groups (parts may come from the town shop or
    # from lower-ranked shops). Old saves without "shops" fall back to the home shop.
    fresh_shops: list[dict[str, Any]] = []
    if isinstance(fresh, dict):
        raw_shops = fresh.get("shops")
        if isinstance(raw_shops, list):
            for item in raw_shops:
                if not isinstance(item, dict):
                    continue
                names = [str(x) for x in (item.get("names") or []) if str(x)]
                if not names:
                    continue
                sid = _int(item.get("town_id", town_id), town_id)
                sname = str(item.get("town_name") or (loc_by_id.get(sid) or {}).get("name") or town_name)
                fresh_shops.append({"town_id": sid, "town_name": sname, "names": names})
        if not fresh_shops and fresh_names:
            fresh_shops = [{"town_id": town_id, "town_name": town_name, "names": fresh_names}]
    fresh_here = bool(fresh and _int(fresh.get("cycle", -1)) == int(cycle) and fresh_shops)
    kind = "home"
    if fresh_here and phase_id == "morning":
        first_shop = fresh_shops[0]
        a = anchor_in(first_shop["town_id"], "shop"); kind = "shop"
        all_names = [nm for grp in fresh_shops for nm in grp["names"]]
        shown = ", ".join(all_names[:2]) + (" +%d more" % (len(all_names) - 2) if len(all_names) > 2 else "")
        if len(fresh_shops) == 1:
            status = "Collecting new parts: %s" % shown
        else:
            shop_list = " and ".join("%s Parts Shop" % grp["town_name"] for grp in fresh_shops)
            status = "Parts run to %s: %s" % (shop_list, shown)
    elif fresh_here and phase_id == "afternoon":
        a = garage; kind = "garage"
        first_name = (fresh_shops[0]["names"] or fresh_names or ["new parts"])[0]
        status = "Installing %s at %s" % (first_name, garage["name"])
    elif phase_id in ("morning", "afternoon"):
        kind = routine[phase_id]
        a = anchor(kind)
        if kind == "home":
            status = "Taking it easy at home"
        elif kind == "garage":
            status = "Wrenching on the car at %s" % a["name"]
        elif kind == "dealer":
            status = "Window-shopping at %s" % a["name"]
        elif kind == "shop":
            status = "Browsing the shelves at %s" % a["name"]
        elif kind == "hangout":
            status = "Hanging out at %s" % a["name"]
        else:
            status = "Getting some laps in at %s" % a["name"]
    else:
        if activity == "rivals":
            a = by_anchor_key.get("100:strip") or anchor("strip"); kind = "strip"
            status = "Looking for a Rivals race at Rivals Strip"
        else:
            a = anchor("strip"); kind = "strip"
            status = "Running a tournament bracket at %s" % a["name"]
    x, y = _pin_xy(a, rid)
    return {"venue_id": a["id"], "kind": kind, "town_id": int(a["town_id"]), "town_name": a["town_name"],
            "name": a["name"], "status": status, "x": x, "y": y}


def _routine_labels(rid: int, b: dict[str, Any], town_id: int, townlife: dict[str, Any],
                    loc_by_id: dict[int, dict[str, Any]]) -> dict[str, dict[str, str]]:
    routine = _normalize_routine(rid, b.get("routine"))
    town = _town_data(townlife, town_id)
    town_name = str((loc_by_id.get(town_id) or {}).get("name") or town_id)

    def label(kind: str) -> str:
        if kind == "home":
            return "At home"
        if kind == "garage":
            return str((town.get("garage") or {}).get("name", "Town garage"))
        if kind == "dealer":
            return str((town.get("dealership") or {}).get("name", "Dealership"))
        if kind == "shop":
            return "%s Parts Shop" % town_name
        if kind == "hangout":
            return str((town.get("hangout") or {}).get("name", "Hangout"))
        return str((town.get("strip") or {}).get("name", "Strip"))

    return {slot: {"kind": routine[slot], "label": label(routine[slot])} for slot in ("morning", "afternoon")}


# ---------------------------------------------------------------------------
# snapshots

def _clock(world: dict[str, Any], current_cycle: int, townlife: dict[str, Any], frac: float,
           cycle_remaining: int | None, seconds: int, source: str) -> tuple[dict[str, Any], dict[str, Any]]:
    cycle = max(1, int(current_cycle))
    cal = calendar_for_cycle(cycle, townlife)
    phase, time_label = phase_for_fraction(frac, townlife)
    race_wd = _int(townlife.get("race_night_weekday", 6), 6)
    days_to = (race_wd - cal["weekday_index"]) % 7
    night_cycle = cycle + days_to
    night_cal = calendar_for_cycle(night_cycle, townlife)
    in_sec = None
    if cycle_remaining is not None:
        in_sec = int(days_to * seconds + max(0, int(cycle_remaining)))
    tonight = days_to == 0
    next_night = {
        "cycle": night_cycle, "day": night_cycle, "weekday": night_cal["weekday"],
        "week": night_cal["week"], "week_in_season": night_cal["week_in_season"],
        "season": night_cal["season"], "days_away": days_to, "tonight": tonight,
        "in_seconds": in_sec,
        "label": "Tonight" if tonight else ("In 1 day" if days_to == 1 else "In %d days" % days_to),
        "title": "Race Night tonight" if tonight else "Race Night is %s" % ("in 1 day" if days_to == 1 else "in %d days" % days_to),
    }
    clock = {
        "source": source, "cycle": cycle, "cycle_seconds": int(seconds),
        "seconds_to_next_day": (max(0, int(cycle_remaining)) if cycle_remaining is not None else None),
        "progress": round(_clamp(frac, 0.0, 1.0), 4), "time_label": time_label,
        "phase": phase,
        "day": cal["day"], "weekday": cal["weekday"], "weekday_index": cal["weekday_index"],
        "week": cal["week"], "week_global": cal["week_global"], "week_in_season": cal["week_in_season"],
        "season": cal["season"], "season_weeks": cal["season_weeks"],
        "season_start_cycle": cal["season_start_cycle"], "season_end_cycle": cal["season_end_cycle"],
        "week_start_cycle": cal["week_start_cycle"], "week_end_cycle": cal["week_end_cycle"],
        "race_night_today": tonight, "next_race_night": next_night,
    }
    return clock, cal


def _phase_frac(cycle_remaining: int | None, seconds: int, source: str, frac: float | None) -> float:
    if frac is not None:
        return _clamp(float(frac), 0.0, 1.0)
    if source == "live" and cycle_remaining is not None:
        return _clamp(1.0 - (float(cycle_remaining) / float(max(1, seconds))), 0.0, 1.0)
    return 0.80  # offline snapshot: show the city after dark as last saved


def snapshot(world: dict[str, Any], racers: list[dict[str, Any]], ledger: dict[str, Any],
             locations: list[dict[str, Any]], townlife: dict[str, Any], now: float, *,
             current_cycle: int, activity_lookup: Any | None = None,
             cycle_remaining: int | None = None, cycle_seconds: int | None = None,
             source: str = "live", saved_at: float | None = None,
             offline_reason: str | None = None, phase_fraction: float | None = None) -> dict[str, Any]:
    """Build the full World page payload from live or saved world state."""
    cycle = max(1, int(current_cycle))
    seconds = int(cycle_seconds or economy.ECONOMY_CYCLE_SECONDS)
    frac = _phase_frac(cycle_remaining, seconds, source, phase_fraction)
    clock, cal = _clock(world, cycle, townlife, frac, cycle_remaining, seconds, source)
    phase = clock["phase"]
    loc_by_id = {int(l["id"]): l for l in (locations or [])}
    racers_by_id = {int(r["id"]): r for r in (racers or [])}
    world = world if isinstance(world, dict) else {}
    bots_world = world.get("bots") or {}
    ledger_bots = (ledger or {}).get("bots") or {}

    anchors, by_key = _venue_anchors(locations or [], townlife)
    town_cards: list[dict[str, Any]] = []
    for loc in locations or []:
        lid = int(loc["id"]); town = _town_data(townlife, lid); mp = town.get("map") or {}
        town_cards.append({
            "id": lid, "name": str(loc["name"]), "tagline": str(town.get("tagline", "")),
            "accent": str(town.get("accent", "#8b98aa")),
            "x": _float(mp.get("x"), 200.0), "y": _float(mp.get("y"), 500.0),
            "radius": _float(mp.get("radius"), 126.0),
            "hangout": (town.get("hangout") or {}).get("name", ""),
            "garage": (town.get("garage") or {}).get("name", ""),
            "dealership": (town.get("dealership") or {}).get("name", ""),
            "strip": (town.get("strip") or {}).get("name", ""),
            "shop_name": "%s Parts Shop" % loc["name"],
            "residents_count": sum(1 for r in racers or [] if _int(r.get("location_id", START_LOCATION_ID), START_LOCATION_ID) == lid),
        })

    week_start, week_end = cal["week_start_cycle"], cal["week_end_cycle"]
    agg = aggregate_cycles(world, week_start, week_end)
    season_closed_points = world.get("season_points") or {}
    season_closed_wins = world.get("season_wins") or {}
    season_closed_losses = world.get("season_losses") or {}
    standings_meta: dict[int, dict[str, Any]] = {}
    for racer in racers or []:
        rid = int(racer["id"])
        a = agg.get(rid, {})
        pts = int(a.get("points", 0)); w = int(a.get("wins", 0)); ls = int(a.get("losses", 0))
        standings_meta[rid] = {
            "week_points": pts, "week_wins": w, "week_losses": ls,
            "season_points": _int(season_closed_points.get(str(rid), 0)) + pts,
            "season_wins": _int(season_closed_wins.get(str(rid), 0)) + w,
            "season_losses": _int(season_closed_losses.get(str(rid), 0)) + ls,
            "week_best_et": a.get("best_et"),
        "week_best_rt": (max(0.5, float(a["best_rt"])) if a.get("best_rt") is not None else None),
        "week_best_ts": a.get("best_ts"),
        }
    week_order = sorted((int(r["id"]) for r in racers or []),
                        key=lambda i: (-standings_meta[i]["week_points"], -standings_meta[i]["week_wins"],
                                       (standings_meta[i]["week_best_et"] if standings_meta[i]["week_best_et"] is not None else 1e9), i))
    season_order = sorted((int(r["id"]) for r in racers or []),
                          key=lambda i: (-standings_meta[i]["season_points"], -standings_meta[i]["season_wins"], i))
    week_rank = {rid: i + 1 for i, rid in enumerate(week_order)}
    season_rank = {rid: i + 1 for i, rid in enumerate(season_order)}

    # Real team leaders come from the team registry (passed in the dynamic townlife).
    crew_leader: dict[str, int] = {}
    for c in townlife["crews"]:
        cid = str(c["id"])
        lid_val = _int(c.get("leader_id", 0), 0)
        if lid_val and str(lid_val) in (bots_world or {}) and str(lid_val) in {str(int(r["id"])) for r in racers or []}:
            crew_leader[cid] = lid_val

    rivalry_views: list[dict[str, Any]] = []
    rival_links: dict[int, list[dict[str, Any]]] = {}
    for key, riv in (world.get("rivalries") or {}).items():
        if not isinstance(riv, dict) or _int(riv.get("races", 0)) <= 0:
            continue
        a_id = _int(riv.get("a_id", 0)); b_id = _int(riv.get("b_id", 0))
        if a_id not in racers_by_id or b_id not in racers_by_id:
            continue
        heat = rivalry_heat(riv); aw = _int(riv.get("a_wins", 0)); bw = _int(riv.get("b_wins", 0))
        a_name = str(racers_by_id[a_id].get("name", a_id)); b_name = str(racers_by_id[b_id].get("name", b_id))
        base = {"a_id": a_id, "a_name": a_name, "b_id": b_id, "b_name": b_name, "a_wins": aw, "b_wins": bw,
                "a_color": "#" + str(racers_by_id[a_id].get("color", "888888")).lstrip("#"),
                "b_color": "#" + str(racers_by_id[b_id].get("color", "888888")).lstrip("#"),
                "races": _int(riv.get("races", 0)), "heat": heat, "label": rivalry_label(heat),
                "last_at": riv.get("last_at"), "last_margin": riv.get("last_margin"),
                "last_stake": _int(riv.get("last_stake", 0)), "last_winner_id": riv.get("last_winner_id"),
                "last_streak": _int(riv.get("last_streak", 0)), "close_finishes": _int(riv.get("close_finishes", 0))}
        rivalry_views.append(base)
        for me, other, my_wins, their_wins, opp_name in ((a_id, b_id, aw, bw, b_name), (b_id, a_id, bw, aw, a_name)):
            rival_links.setdefault(me, []).append({
                "id": other, "name": opp_name, "color": "#" + str(racers_by_id[other].get("color", "888888")).lstrip("#"),
                "heat": heat, "label": rivalry_label(heat), "races": base["races"],
                "my_wins": my_wins, "their_wins": their_wins,
                "last_at": base["last_at"], "last_margin": base["last_margin"], "last_stake": base["last_stake"],
                "last_winner_id": base["last_winner_id"], "last_winner_name": a_name if base["last_winner_id"] == a_id else b_name,
                "last_streak": base["last_streak"],
                "record": "%d-%d" % (my_wins, their_wins),
            })
    for rid in rival_links:
        rival_links[rid].sort(key=lambda x: (-x["heat"], -x["races"], -(x["last_at"] or 0), x["id"]))
    rivalry_views.sort(key=lambda x: (-x["heat"], -x["races"], -(x["last_at"] or 0), x["a_id"], x["b_id"]))

    activity_by_id: dict[int, str] = {}
    places: dict[int, dict[str, Any]] = {}
    routines: dict[int, dict[str, dict[str, str]]] = {}
    for racer in racers or []:
        rid = int(racer["id"])
        b = bots_world.get(str(rid)) or {}
        act = str(activity_lookup(racer, cycle)) if activity_lookup is not None else economy.planned_activity(racer, cycle)
        activity_by_id[rid] = act
        places[rid] = _place_for(rid, b, racer, act, phase["id"], cycle, by_key, townlife, loc_by_id)
        tid = _int(racer.get("location_id", START_LOCATION_ID), START_LOCATION_ID) or START_LOCATION_ID
        routines[rid] = _routine_labels(rid, b, tid, townlife, loc_by_id)

    residents: list[dict[str, Any]] = []
    for racer in racers or []:
        rid = int(racer["id"]); b = bots_world.get(str(rid)) or {}
        meta = _meta(rid, racers_by_id, world, loc_by_id, townlife)
        town_id = meta["town_id"]
        mood_obj = b.get("mood") if isinstance(b.get("mood"), dict) else {"score": 50.0, "events": []}
        score = round(_clamp(_float(mood_obj.get("score", 50.0), 50.0), 0.0, 100.0), 1)
        band = mood_band(score)
        events = [copy.deepcopy(e) for e in (mood_obj.get("events") or []) if isinstance(e, dict)]
        events = list(reversed(events[-8:]))
        friends: list[dict[str, Any]] = []
        for fkey, strength in (b.get("friends") or {}).items():
            fid = _int(fkey, -1); other = racers_by_id.get(fid)
            if not other:
                continue
            strength_i = int(_clamp(_int(strength, 50), 1, 100))
            friends.append({"id": fid, "name": str(other.get("name", fid)),
                            "color": "#" + str(other.get("color", "888888")).lstrip("#"),
                            "strength": strength_i, "label": _friend_strength_label(strength_i),
                            "town_name": str((loc_by_id.get(_int(other.get("location_id", START_LOCATION_ID), START_LOCATION_ID)) or {}).get("name", ""))})
        friends.sort(key=lambda f: (-f["strength"], f["id"]))
        my_rivals = rival_links.get(rid, [])
        place = places[rid]
        fresh = b.get("fresh_parts") if isinstance(b.get("fresh_parts"), dict) else {}
        fresh_here = bool(fresh and _int(fresh.get("cycle", -1)) == cycle and (fresh.get("names") or []))
        if phase["id"] == "afternoon" and place["kind"] == "hangout" and not fresh_here:
            here = [f for f in friends if places.get(f["id"], {}).get("venue_id") == place["venue_id"] and places.get(f["id"], {}).get("kind") == "hangout"]
            if here:
                place = dict(place)
                place["status"] += " with %s%s" % (here[0]["name"], (" and %d more" % (len(here) - 1)) if len(here) > 1 else "")
        led = ledger_bots.get(str(rid)) or {}
        crew = _crew_map(townlife).get(str(b.get("crew_id")), {})
        crew_id = str(crew.get("id", ""))
        roles_map = (townlife or {}).get("team_roles") or {}
        role = str(roles_map.get(str(rid)) or ("Member" if crew else "Free agent"))
        st = standings_meta[rid]
        bias = carparts.normalize_bias(racer.get("build_bias"), rid)
        bias_info = carparts.BIAS_INFO.get(bias, {"label": bias.title()})
        part_count = len(racer.get("parts_fitted") or [])
        resident = {
            **meta,
            "style": str(racer.get("style", "")),
            "style_label": str(racer.get("style_label") or economy.style_info(str(racer.get("style", "")))["style_label"]),
            "activity": activity_by_id[rid], "in_lobby": activity_by_id[rid] == "rivals",
            "wallet": max(0, _int(racer.get("wallet", 0))), "sc": _int(racer.get("sc", 0)),
            "wins": _int(led.get("wins", 0)), "losses": _int(led.get("losses", 0)), "streak": _int(led.get("streak", 0)),
            "cars_owned": max(1, _int(racer.get("cars_owned", 1), 1)),
            "best_et": led.get("best_et"), "best_rt": led.get("best_rt"), "best_ts": led.get("best_ts"),
            "car": {"hp": round(_float(racer.get("hp", 0.0)), 1), "stock_hp": round(_float(racer.get("stock_hp", racer.get("hp", 0.0))), 1),
                    "et": round(_float(racer.get("et", 0.0)), 3), "rt": round(_float(racer.get("rt", 0.0)), 3),
                    "ts": round(_float(racer.get("ts", 0.0)), 2), "system_name": str(racer.get("car_system_name", "NA / headers")),
                    "bias": bias, "bias_label": str(bias_info.get("label", bias.title())), "parts_count": part_count},
            "routine": routines[rid],
            "crew": {"id": crew_id, "name": str(crew.get("name", "")), "motto": str(crew.get("motto", "")),
                     "color": str(crew.get("color", "#8b98aa")), "role": role,
                     "rival_id": str(crew.get("rival_id", "")),
                     "rival_name": str((_crew_map(townlife).get(str(crew.get("rival_id"))) or {}).get("name", "")),
                     "home_town_id": _int(crew.get("home_town_id", 0)),
                     "home_town_name": str((loc_by_id.get(_int(crew.get("home_town_id", 0))) or {}).get("name", "")),
                     "leader_id": crew_leader.get(crew_id),
                     "is_leader": crew_leader.get(crew_id) == rid},
            "mood": {"score": score, "label": band["label"], "color": band["color"],
                     "reason": (events[0]["text"] if events else "Quiet day in town"), "events": events},
            "friends": friends,
            "rival": (my_rivals[0] if my_rivals else None),
            "rivals": my_rivals[:4],
            "place": place,
            "points_week": st["week_points"], "points_season": st["season_points"],
            "wins_week": st["week_wins"], "losses_week": st["week_losses"],
            "season_wins": st["season_wins"], "season_losses": st["season_losses"],
            "best_week_et": st["week_best_et"], "best_week_rt": st["week_best_rt"], "best_week_ts": st["week_best_ts"],
            "week_rank": week_rank[rid], "season_rank": season_rank[rid],
        }
        residents.append(resident)
    residents.sort(key=lambda v: (-v["points_week"], -v["points_season"], v["id"]))

    crews: list[dict[str, Any]] = []
    crews_meta = _crew_map(townlife)
    for crew in townlife["crews"]:
        cid = str(crew["id"]); members = [r for r in residents if r["crew"]["id"] == cid]
        leader = crew_leader.get(cid)
        rival = crews_meta.get(str(crew.get("rival_id")), {})
        crews.append({
            "id": cid, "name": str(crew["name"]), "motto": str(crew.get("motto", "")), "color": str(crew.get("color", "#8b98aa")),
            "home_town_id": _int(crew.get("home_town_id", 0)),
            "home_town_name": str((loc_by_id.get(_int(crew.get("home_town_id", 0))) or {}).get("name", "")),
            "rival_id": str(rival.get("id", "")), "rival_name": str(rival.get("name", "")), "rival_color": str(rival.get("color", "")),
            "mock_origin": True, "is_human_led": leader is None,
            "points_week": sum(m["points_week"] for m in members), "points_season": sum(m["points_season"] for m in members),
            "wins_week": sum(m["wins_week"] for m in members), "losses_week": sum(m["losses_week"] for m in members),
            "avg_mood": round(sum(m["mood"]["score"] for m in members) / len(members), 1) if members else 0.0,
            "leader_id": leader,
            "leader_name": (str(crew.get("leader_name")) if crew.get("leader_name") else
                            (next((m["name"] for m in members if m["id"] == leader), None))),
            # In-game Team HQ registry extras (Milestone 31): live in-game values.
            "sc": _int(crew.get("sc", 0)), "funds": _int(crew.get("funds", 0)),
            "wins": _int(crew.get("wins", 0)), "losses": _int(crew.get("losses", 0)),
            "created_at": _float(crew.get("created_at", 0.0), 0.0),
            "created_date": str(crew.get("created_date") or ""),
            "avatar": _int(crew.get("avatar", 0)),
            "member_count": _int(crew.get("member_count", len(members)), len(members)),
            "leaders": _int(crew.get("leaders", 0)), "co_leaders": _int(crew.get("co_leaders", 0)),
            "dealers": _int(crew.get("dealers", 0)), "regulars": _int(crew.get("regulars", 0)),
            "members": [{"id": m["id"], "name": m["name"], "color": m["color"], "model_name": m["model_name"],
                         "town_id": m["town_id"], "town_name": m["town_name"], "role": m["crew"]["role"],
                         "sc": m["sc"],
                         "points_week": m["points_week"], "points_season": m["points_season"],
                         "wins_week": m["wins_week"], "losses_week": m["losses_week"], "best_et": m["best_et"],
                         "mood": {"label": m["mood"]["label"], "color": m["mood"]["color"], "score": m["mood"]["score"]}}
                        for m in sorted(members, key=lambda x: ({"Leader": 0, "Co-Leader": 1, "Dealer": 2, "Member": 3}.get(x["crew"]["role"], 9),
                                                                -x["points_week"], -x["points_season"], x["id"]))],
        })
    crews.sort(key=lambda c: (-c["points_week"], -c["points_season"], -c["wins_week"], c["id"]))

    weekly_standings = [{"rank": v["week_rank"], "id": v["id"], "name": v["name"], "color": v["color"],
                         "points": v["points_week"], "season_points": v["points_season"],
                         "wins": v["wins_week"], "losses": v["losses_week"], "best_et": v["best_week_et"],
                         "town_id": v["town_id"], "town_name": v["town_name"],
                         "crew_id": v["crew"]["id"], "crew_name": v["crew"]["name"], "crew_color": v["crew"]["color"],
                         "mood_label": v["mood"]["label"], "mood_color": v["mood"]["color"]}
                        for v in sorted(residents, key=lambda x: x["week_rank"])]
    season_standings = [{"rank": v["season_rank"], "id": v["id"], "name": v["name"], "color": v["color"],
                         "points": v["points_season"], "week_points": v["points_week"],
                         "wins": v["season_wins"], "losses": v["season_losses"], "best_et": v["best_et"],
                         "town_id": v["town_id"], "town_name": v["town_name"],
                         "crew_id": v["crew"]["id"], "crew_name": v["crew"]["name"], "crew_color": v["crew"]["color"],
                         "mood_label": v["mood"]["label"], "mood_color": v["mood"]["color"]}
                        for v in sorted(residents, key=lambda x: x["season_rank"])]

    town_leaders: list[dict[str, Any]] = []
    for town in town_cards:
        cand = [v for v in residents if v["town_id"] == town["id"]]
        cand.sort(key=lambda x: (-x["points_week"], -x["wins_week"], (x["best_week_et"] if x["best_week_et"] is not None else 1e9), x["id"]))
        top = cand[0] if cand else None
        town_leaders.append({"town_id": town["id"], "town_name": town["name"], "color": town["accent"],
                             "residents": len(cand), "bot_id": (top["id"] if top else None), "bot_name": (top["name"] if top else None),
                             "points": (top["points_week"] if top else 0), "wins": (top["wins_week"] if top else 0),
                             "losses": (top["losses_week"] if top else 0), "best_et": (top["best_week_et"] if top else None),
                             "bot_color": (top["color"] if top else None), "crew_name": (top["crew"]["name"] if top else None)})

    def _honor(metric: str, field: str, lower: bool, unit: str) -> dict[str, Any] | None:
        rows = [v for v in residents if v[field] is not None]
        if not rows:
            return None
        rows.sort(key=lambda v: ((float(v[field]) if lower else -float(v[field])), v["id"]))
        v = rows[0]
        val = round(float(v[field]), 3)
        if field == "best_week_rt":
            val = max(0.5, val)  # original 0.500 s reaction floor
        return {"bot_id": v["id"], "bot_name": v["name"], "value": val, "unit": unit,
                "metric": metric, "color": v["color"], "town_name": v["town_name"], "crew_name": v["crew"]["name"]}

    week_honors_quickest = _honor("et", "best_week_et", True, "s")
    week_honors_trap = _honor("ts", "best_week_ts", False, "mph")
    week_honors_rt = _honor("rt", "best_week_rt", True, "s")

    feed = [copy.deepcopy(ev) for ev in reversed((world.get("feed") or [])[-100:]) if isinstance(ev, dict)]
    race_nights = [copy.deepcopy(e) for e in reversed((world.get("race_nights") or [])[-12:]) if isinstance(e, dict)]
    seasons = [copy.deepcopy(e) for e in reversed((world.get("seasons") or [])[-8:]) if isinstance(e, dict)]

    mood_counts_map: dict[str, dict[str, Any]] = {}
    for r in residents:
        lbl = r["mood"]["label"]
        mc = mood_counts_map.setdefault(lbl, {"label": lbl, "color": r["mood"]["color"], "count": 0})
        mc["count"] += 1
    mood_order = [band[1] for band in MOOD_BANDS]
    mood_counts = sorted(mood_counts_map.values(), key=lambda m: (-m["count"], mood_order.index(m["label"]) if m["label"] in mood_order else 99))
    avg_mood = round(sum(r["mood"]["score"] for r in residents) / len(residents), 1) if residents else 0.0
    present_counts = {"home": 0, "garage": 0, "dealer": 0, "shop": 0, "hangout": 0, "strip": 0}
    for r in residents:
        k = r["place"]["kind"]
        present_counts[k] = present_counts.get(k, 0) + 1
    friend_edges = sum(len((b.get("friends") or {})) for b in bots_world.values() if isinstance(b, dict)) // 2
    totals = {
        "residents": len(residents), "towns": len(town_cards), "crews": len(crews),
        "avg_mood": avg_mood, "mood_counts": mood_counts, "feed_count": len(world.get("feed") or []),
        "rivalries": len(rivalry_views), "friend_links": int(friend_edges),
        "places_now": present_counts,
        "week_points_total": sum(v["points_week"] for v in residents),
        "race_nights_crowned": len(world.get("race_nights") or []),
        "seasons_completed": len(world.get("seasons") or []),
    }
    current_night = race_nights[0] if race_nights else None
    return {
        "ok": True, "source": source, "sim_online": source == "live",
        "generated_at": float(now), "saved_at": (float(saved_at) if saved_at is not None else None),
        "offline_reason": offline_reason, "notes": list(NOTES),
        "clock": clock, "towns": town_cards, "venues": anchors,
        "residents": residents, "crews": crews, "rivalries": rivalry_views,
        "feed": feed, "race_nights": race_nights, "seasons": seasons,
        "standings": {
            "week_label": "Week %d (Season %d, week %d)" % (cal["week_global"], cal["season"], cal["week_in_season"]),
            "week_number": cal["week_global"], "week_in_season": cal["week_in_season"], "season": cal["season"],
            "season_weeks": cal["season_weeks"], "week_points": weekly_standings, "season_points": season_standings,
            "crews": [{k: c[k] for k in ("id", "name", "color", "points_week", "points_season", "wins_week", "losses_week", "avg_mood", "leader_name")}
                      | {"members": len(c["members"])} for c in crews],
            "town_leaders": town_leaders,
            "quickest": week_honors_quickest, "best_trap": week_honors_trap, "quickest_rt": week_honors_rt,
            "scoring": dict(townlife.get("scoring") or {}),
            "latest_night": current_night,
        },
        "totals": totals,
    }


def snapshot_from_save(data: dict[str, Any], locations: list[dict[str, Any]], townlife: dict[str, Any],
                       generated_at: float | None = None, reason: str = "Simulator offline") -> dict[str, Any]:
    """Offline world snapshot from a saved playersim.json (read-only; works on copies)."""
    now = float(time.time() if generated_at is None else generated_at)
    if not isinstance(data, dict) or not isinstance(data.get("world"), dict):
        return empty_snapshot(townlife, now, "No simulated world is saved yet. Start the stack and the city will appear here.")
    saved_at = data.get("saved_at")
    try:
        saved_f = float(saved_at) if saved_at is not None else None
    except (TypeError, ValueError):
        saved_f = None
    try:
        cycle = int(data.get("economy_cycle", 0) or 0) + 1
    except (TypeError, ValueError):
        cycle = 1
    raw_racers = ((data.get("config") or {}).get("racers")) if isinstance(data.get("config"), dict) else None
    racers: list[dict[str, Any]] = []
    for item in raw_racers or []:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        r = dict(item)
        try:
            r["id"] = int(r["id"]); r["wallet"] = max(0, _int(r.get("wallet", 0)))
            r["sc"] = _int(r.get("sc", 0))
            r["location_id"] = _int(r.get("location_id", START_LOCATION_ID), START_LOCATION_ID) or START_LOCATION_ID
        except (TypeError, ValueError):
            continue
        style = str(r.get("style") or economy.style_for_racer(int(r["id"])))
        r["style"] = style
        try:
            info = economy.style_info(style)
            r.setdefault("style_label", info["style_label"])
        except Exception:
            pass
        racers.append(r)
    raw_ledger = data.get("ledger")
    led = copy.deepcopy(raw_ledger) if isinstance(raw_ledger, dict) else {"bots": {}, "races": [], "times": []}
    base_time = saved_f if saved_f is not None else now
    # Milestone 31: offline World uses the saved Team HQ teams instead of the old
    # town-based mock crews whenever the ledger carries a teams block.
    membership = None
    block = led.get("teams") if isinstance(led, dict) else None
    if isinstance(block, dict) and isinstance(block.get("teams"), dict) and block.get("teams"):
        townlife = teams.world_townlife(townlife, block, racers)
        membership = teams.bot_membership(block, racers)
    world, _ = normalize(copy.deepcopy(data["world"]), racers, led, cycle, base_time, townlife, locations,
                         membership=membership)
    saved_plan: dict[int, str] = {}
    raw_activity = data.get("activity") if isinstance(data, dict) else None
    if isinstance(raw_activity, dict) and isinstance(raw_activity.get("bots"), dict):
        try:
            plan_cycle = int(raw_activity.get("cycle", -1))
        except (TypeError, ValueError):
            plan_cycle = -1
        if plan_cycle == cycle:
            for key, act in raw_activity["bots"].items():
                if act in ("rivals", "tournament"):
                    saved_plan[_int(key, -1)] = str(act)

    def _saved_activity(racer: dict[str, Any], _cycle: int) -> str:
        act = saved_plan.get(int(racer["id"]))
        return act if act else economy.planned_activity(racer, cycle)

    snap = snapshot(world, racers, led, locations, townlife, now, current_cycle=cycle,
                    activity_lookup=_saved_activity, cycle_remaining=None, source="save",
                    saved_at=saved_f, offline_reason=reason)
    snap["sim_online"] = False
    return snap


def empty_snapshot(townlife: dict[str, Any], generated_at: float | None = None,
                   message: str = "No simulated world save found yet.") -> dict[str, Any]:
    now = float(time.time() if generated_at is None else generated_at)
    return {
        "ok": True, "source": "save", "sim_online": False, "generated_at": now, "saved_at": None,
        "offline_reason": message, "message": message, "notes": list(NOTES),
        "clock": None, "towns": [], "venues": [], "residents": [], "crews": [], "rivalries": [],
        "feed": [], "race_nights": [], "seasons": [], "standings": None,
        "totals": {"residents": 0, "towns": 0, "crews": 0, "avg_mood": 0.0,
                   "mood_counts": [], "feed_count": 0, "rivalries": 0, "friend_links": 0, "places_now": {},
                   "week_points_total": 0, "race_nights_crowned": 0, "seasons_completed": 0},
    }
