"""Simulated in-game teams for the Nitto 1320 Legends mock (Milestone 31).

Everything stored here is mock simulator state, NOT recovered original server data.
The stock client already contains the whole team feature set (Team HQ, Home ->
Team Status, Viewer -> Teams, Leaderboard team boards, Rivals team column and the
``TC``/``TDP``/``TW``/``TDB``/``TQ``/``TAT``/``TK``/``TCR``/``TUB``/``TL`` socket
commands).  This module supplies the server side of those calls.

Rules agreed with the user (2026-12-20):

* Creating a team requires **100 street credit** and nothing else.  The stock
  client's old "Member, 5,000 SC, account 14+ days" checks are not enforced by
  the mock; joining/applying has no SC minimum.  (The stock Create Team page text
  is baked into the SWF and still shows the old wording; the server enforces
  100 SC.)
* The 39 simulated players are seeded into six teams immediately as existing mock
  history (the chosen bot founders are exempt from the 100 SC check).  Some bots
  are leaders, a few are co-leaders or dealers, the rest are regular members.
* Team identities: ``Pure Insanity`` and ``Bloody Duckies`` and the anime-avatar
  team use the three original team avatars cached in ``cache/teamAvatars`` (ids
  2, 4, 9 from the GitHub cache repo ``Nev-l/nitto-legends-cache``).  The id-4
  art has no legible name, so "Neon Ronin" is a mock placeholder label.
  "Redline Dreams" is a documented team name from the archived 2011 Team
  Spotlight news post (no original logo cached; mock crest).  "Midnight Motors"
  and "Golden Hour" are fully mock teams.  Mottos/colours/founding dates are
  mock placeholders.
* Team treasuries only move when the local player deposits, withdraws or is
  disbursed team funds; bots never deposit.  Those transfers stay balanced with
  the local account wallet, and a disbursement to a bot is booked in the bot
  ledger as income kind ``team_disburse``.
* Bot leaders auto-accept applications from the local player (so Viewer -> Apply
  works without another human); the local player's leader can accept or decline
  applications from three simulated regulars who ask to join a newly created
  team.  These are mock placeholder behaviours.

Transaction history types follow ``Lookup.transactionName`` in the client:
1 = disbursement by leader, 2 = withdrawal, 3 = deposit, 4 = team win,
5 = team loss, 6 = new leader, 7 = quit team, 8 = kicked.
Team Rivals races (types 4/5, team wins/losses) are not simulated yet.
"""
from __future__ import annotations

import hashlib
import re
import time
from typing import Any

TEAMS_VERSION = 1
CREATE_SC_MIN = 100
MIN_TEAM_NAME = 3
MAX_TEAM_NAME = 24
MAX_AMOUNT = 1_000_000
HISTORY_LIMIT = 200
APPLICATION_LIMIT = 100
BOT_APPLICANTS_ON_CREATE = 3

ROLE_LEADER = 1
ROLE_CO_LEADER = 2
ROLE_DEALER = 3
ROLE_MEMBER = 4

DEFAULT_TEAM_COLOR = "6B7280"
TEAM_COLORS = ("F97316", "DC2626", "8B5CF6", "E11D48", "2563EB", "EAB308", "0D9488", "DB2777")

# Six bot teams covering the 39 simulated racers.  Leader ids were chosen from
# the regulars who had earned the most street credit in the live simulation on
# 2026-12-20; the rest of each roster is a fixed mock grouping (not based on
# where the racers live).  Teams 2/4/9 use the original cached team avatars.
BOT_TEAM_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "id": 2, "name": "Pure Insanity", "avatar": 2, "color": "F97316",
        "comment": "No brakes, no regrets.", "days_ago": 842,
        "leader": 5035, "co": (5034,), "dealers": (5006,),
        "members": (5001, 5007, 5010, 5013, 5018, 5023),
        "source": "cached original team avatar 2.jpg; name read from the avatar; motto/date/colour mock",
    },
    {
        "id": 9, "name": "Bloody Duckies", "avatar": 9, "color": "DC2626",
        "comment": "Quack first. Ask later.", "days_ago": 773,
        "leader": 5032, "co": (5038,), "dealers": (5008,),
        "members": (5004, 5009, 5012, 5017, 5021),
        "source": "cached original team avatar 9.jpg; name read from the avatar; motto/date/colour mock",
    },
    {
        "id": 4, "name": "Neon Ronin", "avatar": 4, "color": "8B5CF6",
        "comment": "Discipline in the dark.", "days_ago": 466,
        "leader": 5003, "co": (), "dealers": (5011,),
        "members": (5014, 5016, 5020, 5025, 5028),
        "source": "cached original team avatar 4.jpg (no legible name); team name/motto/date/colour mock",
    },
    {
        "id": 10, "name": "Redline Dreams", "avatar": 10, "color": "E11D48",
        "comment": "Still chasing the redline.", "days_ago": 1487,
        "leader": 5005, "co": (5019,), "dealers": (),
        "members": (5015, 5022, 5027, 5031),
        "source": "team name from archived 2011 Team Spotlight news; mock crest/motto/date/colour",
    },
    {
        "id": 11, "name": "Midnight Motors", "avatar": 11, "color": "2563EB",
        "comment": "The night is ours.", "days_ago": 231,
        "leader": 5039, "co": (), "dealers": (5024,),
        "members": (5026, 5030, 5037),
        "source": "fully mock team name, crest, motto, date and colour",
    },
    {
        "id": 12, "name": "Golden Hour", "avatar": 12, "color": "EAB308",
        "comment": "Last light, first across.", "days_ago": 96,
        "leader": 5002, "co": (), "dealers": (),
        "members": (5029, 5033, 5036),
        "source": "fully mock team name, crest, motto, date and colour",
    },
)

APPLICANT_COMMENTS = (
    "Let me in, I can run a clean 1320.",
    "Your setup looks serious. I want in.",
    "Been looking for a team like this.",
    "I'll bring the parts and the practice slips.",
    "Count me in for the next bracket.",
)

_NAME_RE = re.compile(r"^[A-Za-z0-9 ]+$")


# --- small helpers -------------------------------------------------------------

def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def date_str(ts: Any) -> str:
    """Format a timestamp the way the client's Viewer/Team HQ date fields expect."""
    try:
        return time.strftime("%m/%d/%Y %I:%M:%S %p", time.localtime(float(ts)))
    except (TypeError, ValueError, OSError, OverflowError):
        return "01/01/2026 12:00:00 AM"


def clean_team_name(raw: Any) -> str:
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    return text


def valid_team_name(raw: Any) -> tuple[bool, str]:
    name = clean_team_name(raw)
    if len(name) < MIN_TEAM_NAME or len(name) > MAX_TEAM_NAME:
        return False, name
    if not _NAME_RE.match(name):
        return False, name
    return True, name


def clean_color(raw: Any) -> str:
    text = str(raw or "").strip().lstrip("#").upper()
    if len(text) == 6 and all(ch in "0123456789ABCDEF" for ch in text):
        return text
    return ""


def _hash_int(*parts: Any) -> int:
    return int(hashlib.sha1(":".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12], 16)


def _blank_team(tid: int, name: str, avatar: int, color: str, comment: str, created_at: float) -> dict[str, Any]:
    return {
        "id": int(tid), "name": str(name), "avatar": int(avatar or tid), "bg": color or DEFAULT_TEAM_COLOR,
        "lc": str(comment or ""), "created_at": float(created_at), "de": date_str(created_at),
        "funds": 0, "wins": 0, "losses": 0, "badges": [],
        "members": {}, "applications": [], "history": [], "app_seq": 0, "hist_seq": 0,
        "mock_origin": True,
    }


def _member(aid: Any, kind: str, role: int, seq: int, name: str = "", sc: int = 0) -> dict[str, Any]:
    return {
        "i": str(aid), "kind": "bot" if kind == "bot" else "human", "n": str(name or ""),
        "tr": int(role), "fu": 0, "mbp": -1, "joined_seq": int(seq), "sc": max(0, _int(sc)),
    }


def blank_block() -> dict[str, Any]:
    return {"version": TEAMS_VERSION, "next_id": 13, "next_seq": 1, "teams": {}}


# --- seed / migration ----------------------------------------------------------

def seed(racers: list[dict[str, Any]], now: float) -> dict[str, Any]:
    """Fresh team registry with six simulated bot teams (mock backstory)."""
    block = blank_block()
    ids = {_int(r.get("id"), 0) for r in (racers or []) if isinstance(r, dict)}
    seq = 1
    for tpl in BOT_TEAM_TEMPLATES:
        leader = _int(tpl["leader"])
        co = [_int(x) for x in tpl["co"]]
        dealers = [_int(x) for x in tpl["dealers"]]
        ordered = [leader] + co + dealers + [_int(x) for x in tpl["members"]]
        ordered = [rid for rid in ordered if rid in ids]
        if not ordered:
            continue
        created_at = float(now) - float(tpl["days_ago"]) * 86400.0 - (int(tpl["id"]) * 977)
        team = _blank_team(tpl["id"], tpl["name"], tpl["avatar"], tpl["color"], tpl["comment"], created_at)
        for pos, rid in enumerate(ordered):
            if pos == 0:
                role = ROLE_LEADER
            elif rid in co:
                role = ROLE_CO_LEADER
            elif rid in dealers:
                role = ROLE_DEALER
            else:
                role = ROLE_MEMBER
            m = _member(rid, "bot", role, seq)
            if role == ROLE_DEALER:
                # Mock dealer max-bet percentage: 25/50/75 by slot for variety.
                m["mbp"] = (25, 50, 75)[seq % 3]
            team["members"][str(rid)] = m
            seq += 1
        block["teams"][str(team["id"])] = team
    block["next_seq"] = seq + 1
    block["next_id"] = max([13] + [int(t["id"]) + 1 for t in block["teams"].values()])
    return block


def _repair_team(raw: Any, racer_ids: set[int], valid_ids: set[int]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    tid = _int(raw.get("id"), 0)
    name = clean_team_name(raw.get("name"))
    if tid <= 0 or not name:
        return None
    created_at = _float(raw.get("created_at"), 0.0) or time.time()
    team = _blank_team(tid, name, _int(raw.get("avatar"), tid) or tid,
                       clean_color(raw.get("bg")) or DEFAULT_TEAM_COLOR,
                       str(raw.get("lc", "") or "")[:255], created_at)
    team["de"] = str(raw.get("de") or date_str(created_at))
    team["funds"] = max(0, min(MAX_AMOUNT, _int(raw.get("funds"), 0)))
    team["wins"] = max(0, _int(raw.get("wins"), 0))
    team["losses"] = max(0, _int(raw.get("losses"), 0))
    badges = raw.get("badges")
    team["badges"] = [dict(b) for b in badges if isinstance(b, dict)] if isinstance(badges, list) else []
    team["app_seq"] = max(0, _int(raw.get("app_seq"), 0))
    team["hist_seq"] = max(0, _int(raw.get("hist_seq"), 0))
    members: dict[str, dict[str, Any]] = {}
    raw_members = raw.get("members") if isinstance(raw.get("members"), dict) else {}
    for key, val in raw_members.items():
        if not isinstance(val, dict):
            continue
        aid = str(val.get("i") if val.get("i") is not None else key).strip()
        kind = "bot" if str(val.get("kind", "bot")) == "bot" else "human"
        if not aid:
            continue
        if kind == "bot":
            rid = _int(aid, 0)
            if rid not in racer_ids or str(rid) in members:
                continue
            aid = str(rid)
        elif aid in members:
            continue
        role = _int(val.get("tr"), ROLE_MEMBER)
        if role not in (ROLE_LEADER, ROLE_CO_LEADER, ROLE_DEALER, ROLE_MEMBER):
            role = ROLE_MEMBER
        m = _member(aid, kind, role, max(1, _int(val.get("joined_seq"), 1)),
                    str(val.get("n", "") or ""), _int(val.get("sc"), 0))
        m["fu"] = max(0, _int(val.get("fu"), 0))
        mbp = _int(val.get("mbp"), -1)
        m["mbp"] = -1 if role != ROLE_DEALER else max(0, min(100, mbp if mbp >= 0 else 0))
        members[aid] = m
    if not members:
        return None
    # A team must have exactly one leader.
    leaders = [m for m in members.values() if m["tr"] == ROLE_LEADER]
    if len(leaders) != 1:
        order = sorted(members.values(), key=lambda m: (m["tr"], -m["fu"], m["joined_seq"], m["i"]))
        for m in members.values():
            if m["tr"] == ROLE_LEADER:
                m["tr"] = ROLE_MEMBER
        order[0]["tr"] = ROLE_LEADER
        order[0]["mbp"] = -1
        leaders = [order[0]]
    for m in members.values():
        if m["tr"] != ROLE_LEADER:
            m["mbp"] = max(0, min(100, m["mbp"])) if m["tr"] == ROLE_DEALER else -1
    team["members"] = members
    apps: list[dict[str, Any]] = []
    raw_apps = raw.get("applications") if isinstance(raw.get("applications"), list) else []
    for app in raw_apps:
        if not isinstance(app, dict):
            continue
        aid = str(app.get("aid", "") or "").strip()
        if not aid:
            continue
        status = str(app.get("s", "Pending") or "Pending")
        if status not in ("Pending", "Accepted", "Declined"):
            status = "Pending"
        apps.append({
            "aid": aid, "n": str(app.get("n", "") or ""), "kind": "bot" if str(app.get("kind")) == "bot" else "human",
            "c": str(app.get("c", "") or "")[:200], "s": status, "at": _float(app.get("at"), created_at),
            "seq": _int(app.get("seq"), 0), "sc": _int(app.get("sc"), 0),
        })
    # Completed simulated-member applications are not kept (the bot is already a member).
    apps = [a for a in apps if not (a.get("s") == "Accepted" and a.get("kind") == "bot" and a.get("aid") in members)]
    team["applications"] = apps[-APPLICATION_LIMIT:]
    hist: list[dict[str, Any]] = []
    raw_hist = raw.get("history") if isinstance(raw.get("history"), list) else []
    for h in raw_hist:
        if not isinstance(h, dict):
            continue
        hist.append({"seq": _int(h.get("seq"), 0), "at": _float(h.get("at"), created_at),
                     "t": max(1, min(8, _int(h.get("t"), 3))), "u": str(h.get("u", "") or ""),
                     "a": _int(h.get("a"), 0)})
    team["history"] = hist[-HISTORY_LIMIT:]
    return team


def ensure(raw: Any, racers: list[dict[str, Any]], now: float) -> tuple[dict[str, Any], bool]:
    """Validate a saved teams block; seed it once for older saves. Returns (block, changed)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("teams"), dict) or raw.get("version") != TEAMS_VERSION:
        return seed(racers, now), True
    racer_ids = {_int(r.get("id"), 0) for r in (racers or []) if isinstance(r, dict)}
    block = blank_block()
    teams: dict[str, dict[str, Any]] = {}
    changed = False
    for key, val in raw["teams"].items():
        team = _repair_team(val, racer_ids, set(teams))
        if team is None:
            changed = True
            continue
        if str(team["id"]) != str(key) or json_differs(val, team):
            changed = True
        teams[str(team["id"])] = team
    block["teams"] = teams
    seq_needed = 1
    for t in teams.values():
        seq_needed = max(seq_needed, _int(t.get("app_seq"), 0) + 1, _int(t.get("hist_seq"), 0) + 1)
        for m in t["members"].values():
            seq_needed = max(seq_needed, _int(m.get("joined_seq"), 0) + 1)
        for app in t["applications"]:
            seq_needed = max(seq_needed, _int(app.get("seq"), 0) + 1, _int(t.get("app_seq"), 0))
        for h in t["history"]:
            seq_needed = max(seq_needed, _int(h.get("seq"), 0) + 1, _int(t.get("hist_seq"), 0))
    block["next_seq"] = max(_int(raw.get("next_seq"), 1), seq_needed)
    block["next_id"] = max([13, _int(raw.get("next_id"), 13)] + [int(tid) + 1 for tid in teams])
    if _int(raw.get("next_seq"), 1) != block["next_seq"] or _int(raw.get("next_id"), 13) != block["next_id"]:
        changed = True
    if raw.get("version") != TEAMS_VERSION:
        changed = True
    return block, changed


def json_differs(a: Any, b: Any) -> bool:
    """Cheap structural inequality for repair detection (dict/list/scalar)."""
    if type(a) is not type(b):
        # int vs float is not a meaningful change for timestamps/amounts
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
            return float(a) != float(b)
        return True
    if isinstance(a, dict):
        if set(a.keys()) != set(b.keys()):
            return True
        return any(json_differs(a[k], b[k]) for k in a)
    if isinstance(a, list):
        if len(a) != len(b):
            return True
        return any(json_differs(x, y) for x, y in zip(a, b))
    return a != b


# --- lookups -------------------------------------------------------------------

def iter_teams(block: dict[str, Any]) -> list[dict[str, Any]]:
    teams = (block or {}).get("teams") or {}
    return [teams[k] for k in sorted(teams, key=lambda x: _int(x, 0))]


def team_of(block: dict[str, Any], aid: Any) -> dict[str, Any] | None:
    key = str(aid)
    for t in iter_teams(block):
        if key in (t.get("members") or {}):
            return t
    return None


def member_of(block: dict[str, Any], aid: Any) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    t = team_of(block, aid)
    if t is None:
        return None, None
    return t, t["members"].get(str(aid))


def role_of(block: dict[str, Any], aid: Any) -> int:
    _t, m = member_of(block, aid)
    return _int(m.get("tr"), 0) if m else 0


def name_taken(block: dict[str, Any], name: str, exclude_id: int = 0) -> bool:
    low = clean_team_name(name).lower()
    return any(t["name"].lower() == low and int(t["id"]) != int(exclude_id) for t in iter_teams(block))


def _next_app_seq(team: dict[str, Any]) -> int:
    team["app_seq"] = max(_int(team.get("app_seq"), 0), max((_int(a.get("seq"), 0) for a in team.get("applications", [])), default=0)) + 1
    return team["app_seq"]


def _next_hist_seq(block: dict[str, Any], team: dict[str, Any]) -> int:
    team["hist_seq"] = max(_int(team.get("hist_seq"), 0),
                           max((_int(h.get("seq", 0)) for h in team.get("history", [])), default=0)) + 1
    return team["hist_seq"]


def _add_history(block: dict[str, Any], team: dict[str, Any], t: int, user: str, amount: int, now: float) -> dict[str, Any]:
    entry = {"seq": _next_hist_seq(block, team), "at": float(now), "t": int(t), "u": str(user or ""), "a": int(amount)}
    team["history"].append(entry)
    if len(team["history"]) > HISTORY_LIMIT:
        del team["history"][:len(team["history"]) - HISTORY_LIMIT]
    return entry


def _racer_map(racers: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    return {str(_int(r.get("id"), 0)): r for r in (racers or []) if isinstance(r, dict) and _int(r.get("id"), 0)}


def views(block: dict[str, Any], racers: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Resolve teams into JSON-friendly views for the mock, world and tests."""
    rmap = _racer_map(racers)
    out: list[dict[str, Any]] = []
    for t in iter_teams(block):
        funds = max(0, _int(t.get("funds"), 0))
        members: list[dict[str, Any]] = []
        for m in sorted((t.get("members") or {}).values(),
                        key=lambda x: (_int(x.get("tr"), 9), _int(x.get("joined_seq"), 0), str(x.get("i")))):
            aid = str(m.get("i"))
            if m.get("kind") == "bot" and aid in rmap:
                r = rmap[aid]
                name = str(r.get("name") or m.get("n") or ("Racer " + aid))
                sc = max(0, _int(r.get("sc"), 0))
                et = round(_float(r.get("et"), 0.0), 3)
            else:
                name = str(m.get("n") or ("Racer " + aid))
                sc = max(0, _int(m.get("sc"), 0))
                et = 0.0
            fu = max(0, _int(m.get("fu"), 0))
            po = min(100.0, round(100.0 * fu / funds, 2)) if funds > 0 else 0.0
            members.append({
                "i": aid, "n": name, "kind": str(m.get("kind", "human")),
                "tr": _int(m.get("tr"), ROLE_MEMBER), "fu": fu, "po": po,
                "mbp": _int(m.get("mbp"), -1), "sc": sc, "et": et,
                "joined_seq": _int(m.get("joined_seq"), 0),
            })
        apps: list[dict[str, Any]] = []
        for a in sorted(t.get("applications") or [], key=lambda x: _int(x.get("seq"), 0)):
            aid = str(a.get("aid"))
            name = str(a.get("n") or "")
            sc = max(0, _int(a.get("sc"), 0))
            et = 0.0
            if a.get("kind") == "bot" and aid in rmap:
                name = str(rmap[aid].get("name") or name)
                sc = max(0, _int(rmap[aid].get("sc"), 0))
                et = round(_float(rmap[aid].get("et"), 0.0), 3)
            apps.append({"aid": aid, "n": name, "kind": str(a.get("kind", "human")), "c": str(a.get("c", "") or ""),
                         "s": str(a.get("s", "Pending")), "at": _float(a.get("at"), 0.0),
                         "seq": _int(a.get("seq"), 0), "sc": sc, "et": et})
        hist = []
        for h in sorted(t.get("history") or [], key=lambda x: _int(x.get("seq"), 0), reverse=True):
            hist.append({"seq": _int(h.get("seq"), 0), "d": date_str(h.get("at")), "t": _int(h.get("t"), 3),
                         "u": str(h.get("u", "") or ""), "a": _int(h.get("a"), 0), "at": _float(h.get("at"), 0.0)})
        badges = [dict(b) for b in (t.get("badges") or []) if isinstance(b, dict)]
        out.append({
            "id": int(t["id"]), "name": str(t["name"]), "avatar": _int(t.get("avatar"), int(t["id"])) or int(t["id"]),
            "color": str(t.get("bg") or DEFAULT_TEAM_COLOR), "comment": str(t.get("lc") or ""),
            "created_at": _float(t.get("created_at"), 0.0), "created_date": str(t.get("de") or date_str(t.get("created_at"))),
            "funds": funds, "wins": max(0, _int(t.get("wins"), 0)), "losses": max(0, _int(t.get("losses"), 0)),
            "sc": sum(int(m["sc"]) for m in members), "badge_count": len(badges), "badges": badges,
            "members": members, "applications": apps, "history": hist,
            "mock_origin": True,
        })
    return out


def dashboard_rows(block: dict[str, Any] | None, racers: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Compact in-game team rows for the simulated-players dashboard.

    Built from the same ``views`` call as Team HQ / Viewer / Leaderboard, so the
    dashboard lists exactly the teams that currently exist in the game and
    nothing else.  Rows are sorted by street credit, then member count, then
    name.  All values are mock simulator state, not recovered original server
    team records.
    """
    if not isinstance(block, dict) or not isinstance(block.get("teams"), dict):
        return []
    out: list[dict[str, Any]] = []
    for tv in views(block, racers):
        members = tv.get("members") or []
        leader = next((m for m in members if _int(m.get("tr"), 0) == ROLE_LEADER), None)
        counts = {"leaders": 0, "co_leaders": 0, "dealers": 0, "regulars": 0}
        for m in members:
            tr = _int(m.get("tr"), ROLE_MEMBER)
            if tr == ROLE_LEADER:
                counts["leaders"] += 1
            elif tr == ROLE_CO_LEADER:
                counts["co_leaders"] += 1
            elif tr == ROLE_DEALER:
                counts["dealers"] += 1
            else:
                counts["regulars"] += 1
        out.append({
            "id": int(tv["id"]), "name": str(tv["name"]), "color": str(tv["color"]),
            "avatar": int(tv.get("avatar") or 0), "comment": str(tv.get("comment") or ""),
            "created_at": float(tv.get("created_at") or 0.0),
            "created_date": str(tv.get("created_date") or ""),
            "leader_id": str(leader["i"]) if leader else "",
            "leader_name": str(leader["n"]) if leader else "",
            "members": len(members), **counts,
            "sc": max(0, _int(tv.get("sc"), 0)), "funds": max(0, _int(tv.get("funds"), 0)),
            "wins": max(0, _int(tv.get("wins"), 0)), "losses": max(0, _int(tv.get("losses"), 0)),
            "badge_count": max(0, _int(tv.get("badge_count"), 0)),
            "roster": [{"i": str(m.get("i") or ""), "n": str(m.get("n") or ""),
                        "tr": _int(m.get("tr"), ROLE_MEMBER), "sc": max(0, _int(m.get("sc"), 0)),
                        "fu": max(0, _int(m.get("fu"), 0)), "po": _float(m.get("po"), 0.0),
                        "kind": str(m.get("kind") or "bot")} for m in members],
        })
    out.sort(key=lambda t: (-t["sc"], -t["members"], t["name"].lower(), t["id"]))
    return out


def bot_membership(block: dict[str, Any], racers: list[dict[str, Any]] | None = None) -> dict[int, str]:
    """Map bot id -> team id (string) for the bots listed in ``racers``."""
    ids = {_int(r.get("id"), 0) for r in (racers or []) if isinstance(r, dict)}
    out: dict[int, str] = {}
    for t in iter_teams(block):
        for m in (t.get("members") or {}).values():
            if m.get("kind") != "bot":
                continue
            rid = _int(m.get("i"), 0)
            if rid in ids:
                out[rid] = str(t["id"])
    return out


def team_roles(block: dict[str, Any], racers: list[dict[str, Any]] | None = None) -> dict[int, int]:
    ids = {_int(r.get("id"), 0) for r in (racers or []) if isinstance(r, dict)}
    out: dict[int, int] = {}
    for t in iter_teams(block):
        for m in (t.get("members") or {}).values():
            if m.get("kind") == "bot":
                rid = _int(m.get("i"), 0)
                if rid in ids:
                    out[rid] = _int(m.get("tr"), ROLE_MEMBER)
    return out


ROLE_LABELS = {ROLE_LEADER: "Leader", ROLE_CO_LEADER: "Co-Leader", ROLE_DEALER: "Dealer", ROLE_MEMBER: "Member"}


def world_townlife(townlife: dict[str, Any] | None, block: dict[str, Any],
                   racers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Copy of townlife.json whose ``crews`` are the real simulated teams.

    worldsim keeps its historical ``crew_*`` field names, but the six
    location-based mock crews are gone: each entry is a real in-game team with
    its leader from the team registry.  ``team_roles`` maps bot id strings to
    role names for resident cards.
    """
    base = dict(townlife or {})
    rmap = _racer_map(racers)
    racer_ids = {_int(r.get("id"), 0) for r in (racers or []) if isinstance(r, dict)}
    crews: list[dict[str, Any]] = []
    role_names: dict[str, str] = {}
    # World cards carry the same live registry values as Team HQ / Viewer: name,
    # leader, roles, SC, funds, W-L and founding date.  Old town crews never enter.
    for tv in views(block, racers):
        members = tv.get("members") or []
        leader = next((m for m in members if _int(m.get("tr"), 0) == ROLE_LEADER), None)
        leader_id = 0
        if leader is not None and leader.get("kind") == "bot" and _int(leader.get("i"), 0) in racer_ids:
            leader_id = _int(leader.get("i"), 0)
        counts = {"leaders": 0, "co_leaders": 0, "dealers": 0, "regulars": 0}
        for m in members:
            tr = _int(m.get("tr"), ROLE_MEMBER)
            if tr == ROLE_LEADER:
                counts["leaders"] += 1
            elif tr == ROLE_CO_LEADER:
                counts["co_leaders"] += 1
            elif tr == ROLE_DEALER:
                counts["dealers"] += 1
            else:
                counts["regulars"] += 1
        crews.append({
            "id": str(tv["id"]), "name": str(tv["name"]), "motto": str(tv.get("comment") or ""),
            "color": "#" + (clean_color(tv.get("color")) or DEFAULT_TEAM_COLOR),
            "rival_id": "", "home_town_id": 0,
            "leader_id": leader_id,
            "leader_name": str(leader["n"]) if leader is not None else "",
            "sc": _int(tv.get("sc"), 0), "funds": _int(tv.get("funds"), 0),
            "wins": _int(tv.get("wins"), 0), "losses": _int(tv.get("losses"), 0),
            "created_at": _float(tv.get("created_at"), 0.0),
            "created_date": str(tv.get("created_date") or ""),
            "avatar": _int(tv.get("avatar"), 0), "member_count": len(members),
            **counts,
        })
        for m in members:
            if m.get("kind") == "bot":
                rid = _int(m.get("i"), 0)
                if rid in racer_ids or not rmap:
                    role_names[str(rid)] = ROLE_LABELS.get(_int(m.get("tr"), ROLE_MEMBER), "Member")
    base["crews"] = crews
    base["team_roles"] = role_names
    return base


# --- teams / applications ------------------------------------------------------

def _pick_applicant_bots(block: dict[str, Any], racers: list[dict[str, Any]], seed_tid: int, count: int) -> list[tuple[str, str]]:
    """Pick simulated regular members from other teams to apply to a new human team."""
    rmap = _racer_map(racers)
    candidates: list[tuple[int, int, int, str, str]] = []
    for t in iter_teams(block):
        for m in (t.get("members") or {}).values():
            if m.get("kind") != "bot" or _int(m.get("tr"), 9) != ROLE_MEMBER:
                continue
            aid = str(m.get("i"))
            if aid not in rmap:
                continue
            h = _hash_int("team-applicant", seed_tid, aid)
            candidates.append((h, int(t["id"]), _int(m.get("joined_seq"), 0), aid, str(rmap[aid].get("name") or "")))
    candidates.sort()
    picked: list[tuple[str, str]] = []
    used_teams: set[int] = set()
    for _h, old_tid, _seq, aid, name in candidates:
        if aid in {p[0] for p in picked}:
            continue
        if old_tid in used_teams and len(used_teams) < min(count, len({c[1] for c in candidates})):
            continue
        picked.append((aid, name))
        used_teams.add(old_tid)
        if len(picked) >= count:
            break
    if len(picked) < count:
        for _h, _old, _seq, aid, name in candidates:
            if aid not in {p[0] for p in picked}:
                picked.append((aid, name))
                if len(picked) >= count:
                    break
    return picked


def create_team(block: dict[str, Any], racers: list[dict[str, Any]], name: Any, aid: Any,
                creator_name: str = "", kind: str = "human", now: float = 0.0,
                creator_sc: Any = None) -> tuple[int, dict[str, Any]]:
    """Create a team. Status codes mirror the client's CB_createTeam switch.

    1 = success, 0 = invalid name, -1 = already on a team, -2 = name taken.
    """
    aid_s = str(aid)
    ok, clean = valid_team_name(name)
    if not ok:
        return 0, {}
    if team_of(block, aid_s) is not None:
        return -1, {}
    if name_taken(block, clean):
        return -2, {}
    now_f = float(now) if now else time.time()
    tid = max(int(block.get("next_id", 13) or 13), max((_int(k, 0) for k in (block.get("teams") or {})), default=0) + 1)
    block["next_id"] = tid + 1
    existing = len(block.get("teams") or {})
    color = TEAM_COLORS[existing % len(TEAM_COLORS)]
    team = _blank_team(tid, clean, tid, color, "", now_f)
    seq = int(block.get("next_seq", 1) or 1)
    block["next_seq"] = seq + 1
    m = _member(aid_s, "bot" if kind == "bot" else "human", ROLE_LEADER, seq, creator_name, _int(creator_sc, 0))
    team["members"][aid_s] = m
    block.setdefault("teams", {})[str(tid)] = team
    if kind != "bot":
        # Simulated regulars ask to join a new human team (mock activity).
        for idx, (bot_aid, bot_name) in enumerate(_pick_applicant_bots(block, racers, tid, BOT_APPLICANTS_ON_CREATE)):
            app = {"aid": bot_aid, "n": bot_name, "kind": "bot",
                   "c": APPLICANT_COMMENTS[(tid + idx) % len(APPLICANT_COMMENTS)],
                   "s": "Pending", "at": now_f + idx, "seq": _next_app_seq(team), "sc": 0}
            team["applications"].append(app)
    return 1, {"team": team}


def add_application(block: dict[str, Any], tid: Any, aid: Any, name: str = "", kind: str = "human",
                    comment: str = "", now: float = 0.0, sc: int = 0) -> tuple[int, dict[str, Any]]:
    """Apply to a team. Status codes mirror dialogJoinTeamContent.

    1 ok, 0 error, -5 already applied, -6 already a member.  There is no SC
    minimum to apply (user choice).  A human applicant to a bot-led team is
    auto-accepted by the bot leader so the local player can then Join.
    """
    aid_s = str(aid)
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0, {}
    if aid_s in team["members"] or team_of(block, aid_s) is not None:
        return -6, {}
    if any(str(a.get("aid")) == aid_s and a.get("s") in ("Pending", "Accepted") for a in team["applications"]):
        return -5, {}
    now_f = float(now) if now else time.time()
    leader = next((m for m in team["members"].values() if _int(m.get("tr"), 0) == ROLE_LEADER), {})
    status = "Pending"
    if kind != "bot" and leader.get("kind") == "bot":
        status = "Accepted"  # mock: bot leader auto-accepts local players
    app = {"aid": aid_s, "n": str(name or ""), "kind": "bot" if kind == "bot" else "human",
           "c": str(comment or "")[:200], "s": status, "at": now_f,
           "seq": _next_app_seq(team), "sc": max(0, _int(sc, 0))}
    team["applications"].append(app)
    if len(team["applications"]) > APPLICATION_LIMIT:
        del team["applications"][:len(team["applications"]) - APPLICATION_LIMIT]
    return 1, {"status": status}


def _find_app(team: dict[str, Any], aid: Any) -> dict[str, Any] | None:
    aid_s = str(aid)
    for app in team.get("applications", []):
        if str(app.get("aid")) == aid_s:
            return app
    return None


def delete_application(block: dict[str, Any], tid: Any, aid: Any) -> int:
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0
    before = len(team["applications"])
    team["applications"] = [a for a in team["applications"] if str(a.get("aid")) != str(aid)]
    return 1 if len(team["applications"]) != before else 0


def _move_bot(block: dict[str, Any], racers: list[dict[str, Any]], bot_aid: str, team: dict[str, Any],
              role: int = ROLE_MEMBER, name: str = "") -> None:
    for t in iter_teams(block):
        if t is team:
            continue
        if bot_aid in t["members"]:
            t["members"].pop(bot_aid, None)
            if not t["members"]:
                block["teams"].pop(str(t["id"]), None)
    if bot_aid not in team["members"]:
        seq = int(block.get("next_seq", 1) or 1)
        block["next_seq"] = seq + 1
        team["members"][bot_aid] = _member(bot_aid, "bot", role, seq, name)


def respond_application(block: dict[str, Any], racers: list[dict[str, Any]], tid: Any, applicant: Any,
                        accept: bool, actor: Any = None, now: float = 0.0) -> tuple[int, dict[str, Any]]:
    """Leader/co-leader accepts or declines an applicant.

    Status codes: 1 ok, 0 not allowed/team missing, -1 no pending application.
    Accepting a simulated bot makes it join immediately (leaving its old team).
    """
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0, {}
    actor_m = team["members"].get(str(actor)) if actor is not None else None
    if actor_m is not None and _int(actor_m.get("tr"), 0) not in (ROLE_LEADER, ROLE_CO_LEADER):
        return 0, {}
    app = _find_app(team, applicant)
    if app is None:
        return -1, {}
    if app.get("s") != "Pending":
        return -1, {}
    app["s"] = "Accepted" if accept else "Declined"
    extra: dict[str, Any] = {"applicant_kind": app.get("kind"), "aid": str(app.get("aid"))}
    if accept and app.get("kind") == "bot":
        _move_bot(block, racers, str(app.get("aid")), team, ROLE_MEMBER, str(app.get("n") or ""))
        # The simulated member joins immediately, so its application is complete
        # and is removed from the list (otherwise the stock Applications page would
        # show "Accepted: waiting for member" forever for a bot that never clicks Join).
        team["applications"] = [a for a in team["applications"] if str(a.get("aid")) != str(app.get("aid"))]
        extra["joined"] = True
    return 1, extra


def accept_application(block: dict[str, Any], racers: list[dict[str, Any]], tid: Any, aid: Any,
                       name: str = "", now: float = 0.0) -> tuple[int, dict[str, Any]]:
    """Applicant joins a team after an Accepted application (socket TAT).

    1 ok, 0 no valid application, -1 not accepted yet/denied, -2 already on a
    team.  Other applications of the same account are cleared on success.
    """
    aid_s = str(aid)
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0, {}
    app = _find_app(team, aid_s)
    if app is None:
        return 0, {}
    if app.get("s") != "Accepted":
        return -1, {}
    current = team_of(block, aid_s)
    if current is not None and current is not team:
        return -2, {}
    if current is team:
        team["applications"] = [a for a in team["applications"] if str(a.get("aid")) != aid_s]
        return 1, {"joined": True, "already": True}
    seq = int(block.get("next_seq", 1) or 1)
    block["next_seq"] = seq + 1
    kind = "bot" if app.get("kind") == "bot" else "human"
    m = _member(aid_s, kind, ROLE_MEMBER, seq, name or str(app.get("n") or ""), _int(app.get("sc"), 0))
    team["members"][aid_s] = m
    # Joining one team withdraws every application of that account.
    for t in iter_teams(block):
        t["applications"] = [a for a in t["applications"] if str(a.get("aid")) != aid_s]
    return 1, {"joined": True}


def _successor(team: dict[str, Any], exclude: str = "") -> dict[str, Any] | None:
    cands = [m for m in team["members"].values() if str(m.get("i")) != str(exclude)]
    if not cands:
        return None
    cands.sort(key=lambda m: ({ROLE_CO_LEADER: 0, ROLE_DEALER: 1, ROLE_MEMBER: 2}.get(_int(m.get("tr"), 4), 3),
                              -_int(m.get("fu"), 0), _int(m.get("joined_seq"), 0), str(m.get("i"))))
    return cands[0]


def _promote(team: dict[str, Any], new_leader: dict[str, Any]) -> None:
    for m in team["members"].values():
        if m is new_leader:
            m["tr"] = ROLE_LEADER
            m["mbp"] = -1
        elif _int(m.get("tr"), 0) == ROLE_LEADER:
            m["tr"] = ROLE_MEMBER
            m["mbp"] = -1


def _redistribute_forfeit(team: dict[str, Any], amount: int, exclude_aid: str) -> None:
    """Give a leaving member's forfeited ownership to the remaining members.

    Stock client quit dialog: "You will forfeit any ownership you have in the
    team, and the value will be divided among the remaining team members."
    Distributed in proportion to existing ownership; if nobody else owns a
    share, the current leader takes it.  Total ownership always equals funds.
    """
    if amount <= 0:
        return
    others = [m for m in team["members"].values() if str(m.get("i")) != str(exclude_aid)]
    if not others:
        return
    total_fu = sum(max(0, _int(m.get("fu"), 0)) for m in others)
    if total_fu <= 0:
        leader = next((m for m in others if _int(m.get("tr"), 0) == ROLE_LEADER), None)
        target = leader or sorted(others, key=lambda m: (_int(m.get("joined_seq"), 0), str(m.get("i"))))[0]
        target["fu"] = _int(target.get("fu"), 0) + amount
        return
    shares: list[tuple[int, int, dict[str, Any]]] = []
    given = 0
    for m in others:
        fu = max(0, _int(m.get("fu"), 0))
        num = amount * fu
        base = num // total_fu
        shares.append((num % total_fu, fu, m))
        given += base
        m["fu"] = fu + base
    remainder = amount - given
    # Largest fractional remainders first (deterministic tie-break by joined order/id).
    for rem, _fu, m in sorted(shares, key=lambda x: (-x[0], _int(x[2].get("joined_seq"), 0), str(x[2].get("i")))):
        if remainder <= 0:
            break
        m["fu"] = _int(m.get("fu"), 0) + 1
        remainder -= 1


def _remove_member(block: dict[str, Any], team: dict[str, Any], member: dict[str, Any], ttype: int,
                   actor_name: str, now: float) -> dict[str, Any]:
    """Remove a member; their ownership share is forfeited to the remaining team.

    No money is returned to the leaving wallet: the stock Quit dialog tells the
    player to withdraw their share first.  Team funds stay in the treasury and
    are redistributed among the members who remain.
    """
    aid = str(member.get("i"))
    forfeited = max(0, _int(member.get("fu"), 0))
    team["members"].pop(aid, None)
    disbanded = False
    if not team["members"]:
        block["teams"].pop(str(team["id"]), None)
        disbanded = True
    else:
        _redistribute_forfeit(team, forfeited, aid)
        if forfeited:
            _add_history(block, team, ttype, str(member.get("n") or actor_name or aid), -forfeited, now)
    return {"forfeited": forfeited, "disbanded": disbanded, "aid": aid, "kind": str(member.get("kind", "human"))}


def kick_member(block: dict[str, Any], tid: Any, actor: Any, target: Any, now: float = 0.0) -> tuple[int, dict[str, Any]]:
    """Kick a member. Status codes mirror teamKickCB."""
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return -2, {}
    actor_s, target_s = str(actor), str(target)
    if actor_s == target_s:
        return 0, {}
    a = team["members"].get(actor_s)
    if a is None:
        return -3, {}
    arole = _int(a.get("tr"), ROLE_MEMBER)
    if arole not in (ROLE_LEADER, ROLE_CO_LEADER):
        return -3, {}
    tgt = team["members"].get(target_s)
    if tgt is None:
        return -2, {}
    trole = _int(tgt.get("tr"), ROLE_MEMBER)
    if trole == ROLE_LEADER:
        return -1, {}
    if arole == ROLE_CO_LEADER and trole == ROLE_CO_LEADER:
        return -3, {}
    extra = _remove_member(block, team, tgt, 8, str(a.get("n") or actor_s), float(now) if now else time.time())
    return 1, extra


def quit_team(block: dict[str, Any], tid: Any, aid: Any, now: float = 0.0) -> tuple[int, dict[str, Any]]:
    """Quit a team; any owned funds are returned to the member (mock rule)."""
    aid_s = str(aid)
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0, {}
    m = team["members"].get(aid_s)
    if m is None:
        return 0, {}
    now_f = float(now) if now else time.time()
    if _int(m.get("tr"), 0) == ROLE_LEADER:
        nxt = _successor(team, exclude=aid_s)
        extra = _remove_member(block, team, m, 7, str(m.get("n") or aid_s), now_f)
        if nxt is not None:
            _promote(team, nxt)
            extra["new_leader"] = str(nxt.get("i"))
        return 1, extra
    extra = _remove_member(block, team, m, 7, str(m.get("n") or aid_s), now_f)
    return 1, extra


def step_down(block: dict[str, Any], tid: Any, aid: Any, now: float = 0.0) -> tuple[int, dict[str, Any]]:
    """Leader steps down: highest-ranked / richest / earliest member leads; old leader becomes dealer.

    1 ok, 0 not the leader, -1 nobody can replace the leader.
    """
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0, {}
    m = team["members"].get(str(aid))
    if m is None or _int(m.get("tr"), 0) != ROLE_LEADER:
        return 0, {}
    nxt = _successor(team, exclude=str(aid))
    if nxt is None:
        return -1, {}
    m["tr"] = ROLE_DEALER
    m["mbp"] = -1
    _promote(team, nxt)
    return 1, {"new_leader": str(nxt.get("i")), "new_leader_name": str(nxt.get("n") or "")}


def _actor_name(team: dict[str, Any], aid: str) -> str:
    m = team["members"].get(str(aid))
    return str(m.get("n") or aid) if m else str(aid)


def change_role(block: dict[str, Any], tid: Any, actor: Any, target: Any, role: Any, max_bet: Any = -1,
                now: float = 0.0) -> tuple[int, dict[str, Any]]:
    """Leader/co-leader changes a member's role (socket TCR). Codes mirror teamChangeRoleCB."""
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return -1, {}
    a = team["members"].get(str(actor))
    if a is None or _int(a.get("tr"), 0) not in (ROLE_LEADER, ROLE_CO_LEADER):
        return 0, {}
    tgt = team["members"].get(str(target))
    if tgt is None:
        return -1, {}
    arole = _int(a.get("tr"), 0)
    trole = _int(tgt.get("tr"), ROLE_MEMBER)
    role_i = _int(role, 0)
    if role_i not in (ROLE_CO_LEADER, ROLE_DEALER, ROLE_MEMBER):
        return -4, {}
    if trole == ROLE_LEADER:
        return -2, {}
    if arole == ROLE_CO_LEADER and (trole == ROLE_CO_LEADER or role_i == ROLE_CO_LEADER):
        return -3, {}
    tgt["tr"] = role_i
    if role_i == ROLE_DEALER:
        mb = _int(max_bet, 0)
        if mb < 0 or mb > 100:
            tgt["tr"] = trole
            return -4, {}
        tgt["mbp"] = mb
    else:
        tgt["mbp"] = -1
    return 1, {"target": str(target), "role": role_i}


def update_max_bet(block: dict[str, Any], tid: Any, actor: Any, target: Any, max_bet: Any) -> tuple[int, dict[str, Any]]:
    """Change a dealer's allowed bet percentage (socket TUB). Codes mirror teamUpdateDealerMaxBetCB."""
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return -1, {}
    a = team["members"].get(str(actor))
    if a is None or _int(a.get("tr"), 0) not in (ROLE_LEADER, ROLE_CO_LEADER):
        return 0, {}
    tgt = team["members"].get(str(target))
    if tgt is None:
        return -1, {}
    if _int(tgt.get("tr"), 0) != ROLE_DEALER:
        return -2, {}
    mb = _int(max_bet, -1)
    if mb < 0 or mb > 100:
        return -3, {}
    tgt["mbp"] = mb
    return 1, {"target": str(target), "max_bet": mb}


def set_comment(block: dict[str, Any], tid: Any, actor: Any, text: Any) -> int:
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0
    a = team["members"].get(str(actor))
    if a is None or _int(a.get("tr"), 0) != ROLE_LEADER:
        return 0
    team["lc"] = re.sub(r"[\x00-\x1f]+", " ", str(text or "")).strip()[:255]
    return 1


def set_color(block: dict[str, Any], tid: Any, actor: Any, bg: Any) -> int:
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0
    a = team["members"].get(str(actor))
    if a is None or _int(a.get("tr"), 0) != ROLE_LEADER:
        return 0
    color = clean_color(bg)
    if not color:
        return 0
    team["bg"] = color
    return 1


def _sync_human_identity(team: dict[str, Any], aid: str, name: str = "", sc: Any = None) -> None:
    m = team["members"].get(str(aid))
    if m is None:
        return
    if m.get("kind") != "bot":
        if name:
            m["n"] = str(name)
        if sc is not None:
            m["sc"] = max(0, _int(sc, 0))


# --- team funds ----------------------------------------------------------------

def deposit(block: dict[str, Any], tid: Any, aid: Any, amount: Any, now: float = 0.0,
            actor_name: str = "", actor_sc: Any = None) -> tuple[int, dict[str, Any]]:
    """Deposit wallet cash into the team treasury. Codes mirror teamDepositCB."""
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0, {}
    m = team["members"].get(str(aid))
    if m is None:
        return 0, {}
    try:
        amt = int(amount)
    except (TypeError, ValueError):
        return -2, {}
    if amt <= 0 or amt > MAX_AMOUNT or amt + _int(team.get("funds"), 0) > MAX_AMOUNT * 10:
        return -2, {}
    team["funds"] = _int(team.get("funds"), 0) + amt
    m["fu"] = _int(m.get("fu"), 0) + amt
    _sync_human_identity(team, str(aid), actor_name, actor_sc)
    _add_history(block, team, 3, actor_name or _actor_name(team, str(aid)), amt, float(now) if now else time.time())
    return 1, {"funds": team["funds"], "my_funds": m["fu"]}


def withdraw(block: dict[str, Any], tid: Any, aid: Any, amount: Any, now: float = 0.0) -> tuple[int, dict[str, Any]]:
    """Regular member/dealer withdraws up to their own ownership share. Codes mirror teamWithdrawalCB."""
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0, {}
    m = team["members"].get(str(aid))
    if m is None:
        return 0, {}
    if _int(m.get("tr"), 0) == ROLE_LEADER:
        return 0, {}  # the client only offers Disburse to leaders
    try:
        amt = int(amount)
    except (TypeError, ValueError):
        return -3, {}
    if amt <= 0 or amt > MAX_AMOUNT:
        return -3, {}
    if amt > _int(m.get("fu"), 0) or amt > _int(team.get("funds"), 0):
        return -1, {}
    team["funds"] = max(0, _int(team.get("funds"), 0) - amt)
    m["fu"] = max(0, _int(m.get("fu"), 0) - amt)
    _add_history(block, team, 2, str(m.get("n") or _actor_name(team, str(aid))), -amt, float(now) if now else time.time())
    return 1, {"funds": team["funds"], "my_funds": m["fu"]}


def disburse(block: dict[str, Any], tid: Any, actor: Any, target: Any, amount: Any, now: float = 0.0) -> tuple[int, dict[str, Any]]:
    """Leader pays team funds to a member. Codes mirror teamDisperseCB.

    1 ok, 0 not the leader, -1 insufficient funds, -2 member not found, -3 amount too large.
    The caller credits the target's wallet (human account or bot ledger).
    """
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0, {}
    a = team["members"].get(str(actor))
    if a is None or _int(a.get("tr"), 0) != ROLE_LEADER:
        return 0, {}
    tgt = team["members"].get(str(target))
    if tgt is None:
        return -2, {}
    try:
        amt = int(amount)
    except (TypeError, ValueError):
        return -3, {}
    if amt <= 0 or amt > MAX_AMOUNT:
        return -3, {}
    if amt > _int(team.get("funds"), 0):
        return -1, {}
    team["funds"] = _int(team.get("funds"), 0) - amt
    # Keep sum(member fu) == team funds (ownership percentages add up to 100%):
    # the recipient's own share absorbs the payout first; any remainder is taken
    # from the other owners starting with the largest holdings.
    used = min(_int(tgt.get("fu"), 0), amt)
    tgt["fu"] = _int(tgt.get("fu"), 0) - used
    remaining = amt - used
    if remaining > 0:
        others = sorted((m for m in team["members"].values() if m is not tgt and _int(m.get("fu"), 0) > 0),
                        key=lambda m: (-_int(m.get("fu"), 0), _int(m.get("joined_seq"), 0), str(m.get("i"))))
        for m in others:
            if remaining <= 0:
                break
            take = min(_int(m.get("fu"), 0), remaining)
            m["fu"] = _int(m.get("fu"), 0) - take
            remaining -= take
    _add_history(block, team, 1, str(tgt.get("n") or _actor_name(team, str(actor))), -amt, float(now) if now else time.time())
    return 1, {"funds": team["funds"], "credit_aid": str(target), "credit_kind": str(tgt.get("kind", "human")),
               "credit_amount": amt, "target_name": str(tgt.get("n") or "")}
