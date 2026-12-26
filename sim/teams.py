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
* The 100 simulated players are seeded into ten teams of ten immediately as existing
  mock history (Milestone 51: the original six teams 2, 4, 9, 10, 11, 12 are topped
  up and four new teams 13-16 added, so every bot belongs to exactly one team).
  The chosen bot founders are exempt from the 100 SC check.  Some bots are leaders,
  a few are co-leaders or dealers, the rest are regular members.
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

Team play additions (TEAMS_VERSION 2): Team Rivals races, team chat rooms,
team leadership elections, team badges/trophies, custom team avatar tracking
and new bot-founded teams after the initial ten seeded teams.  All values remain mock
simulator state, not recovered original server records.  The original game
guide listed team racing as "Coming Soon" and the client's election UI was for
moderator elections, so the rules here are explicit local-sandbox rules.
"""
from __future__ import annotations

import hashlib
import random
import re
import time
from typing import Any

import economy

TEAMS_VERSION = 2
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

# Team play (TEAMS_VERSION 2).  All thresholds are local-sandbox rules.
TEAM_CHAT_LIMIT = 120
TEAM_CHAT_MAX_LEN = 240
TEAM_RIVALS_LIMIT = 60
TEAM_ELECTION_HISTORY_LIMIT = 60
TEAM_NEWS_LIMIT = 120
ELECTION_SECONDS = 240.0
AVATAR_MAX_BYTES = 1_000_000
TEAM_RIVALS_MIN_MATCHES = 2
TEAM_RIVALS_MAX_MATCHES = 4
BOT_TEAM_FOUND_FIRST_CYCLE = 2
BOT_TEAM_FOUND_COOLDOWN = 3
BOT_TEAM_MAX_FOUNDED = 6

# Mock badge/trophy catalogue.  IDs 21-29 are placeholders (only location badge
# IDs 5-9 were recovered from the stock client's badge art).
BADGE_CATALOG: dict[str, dict[str, Any]] = {
    "founder": {"i": 21, "name": "Founding Crew", "desc": "Founded a new team in the local 1320 Legends sandbox.", "kind": "badge"},
    "rivals_debut": {"i": 22, "name": "Strip Challengers", "desc": "Took a team into a Team Rivals race.", "kind": "badge"},
    "rivals_win": {"i": 23, "name": "Team Rivals Cup", "desc": "Won a Team Rivals race (mock trophy).", "kind": "trophy"},
    "rivals_sweep": {"i": 24, "name": "Clean Sweep", "desc": "Won every match of a Team Rivals race.", "kind": "trophy"},
    "chat_first": {"i": 25, "name": "Pit Talk", "desc": "Posted the first message in a team chat room.", "kind": "badge"},
    "chat_25": {"i": 26, "name": "Motor Mouth", "desc": "Reached 25 messages in a team chat room.", "kind": "badge"},
    "crew_vote": {"i": 27, "name": "Crew Vote", "desc": "Held a team leadership election.", "kind": "trophy"},
    "custom_crest": {"i": 28, "name": "Own Identity", "desc": "Uploaded a custom team avatar.", "kind": "badge"},
    "chat_100": {"i": 29, "name": "Pit Radio", "desc": "Reached 100 messages in a team chat room.", "kind": "badge"},
}
BADGE_BY_ID = {int(v["i"]): dict(v, key=k) for k, v in BADGE_CATALOG.items()}

BOT_TEAM_NAMES = (
    "Back Alley Kings", "Carbon Dawn", "Eastside Echo", "Torque Theory", "Violet Vipers",
    "Static Kings", "Chrome Saints", "Night Owls", "Redline Rejects", "Late Shift Legends",
    # Milestone 51: six more mock names so the ten seeded teams use the first ten and
    # bot-founded teams still have unused names to pick from.
    "Asphalt Angels", "Midnight Mufflers", "Octane Outlaws", "Garage Ghosts",
    "Twin Turbo Tribe", "Sunday Drivers",
)
BOT_TEAM_MOTTOS = (
    "Built after midnight, tuned by sunrise.", "Loud pipes, quiet confidence.",
    "Our block, our strip.", "Torque is a love language.", "Violet lights, redline nights.",
    "Noise complaints welcome.", "Chrome up, heads down.", "We race when the city sleeps.",
    "Rejected by everyone but the finish line.", "The late shift always shows up.",
    "Halos polished, tires warm.", "Quiet cars finish last.", "Wanted in three towns.",
    "You hear us before you see us.", "Two spools, one family.", "Weekend warriors, weekday dreams.",
)
BOT_CHAT_LINES = (
    "Who's running the strip tonight?",
    "Fresh tune is ready. Somebody line up.",
    "That last pass was clean. 60-foot felt hooked.",
    "Team meeting at the garage after this bracket.",
    "I'm calling heads-up. No bracket games.",
    "Somebody check the tire pressure before we launch.",
    "We need two more racers for the next challenge.",
    "Red light on me last run. Won't happen again.",
    "Who's got the fastest slip on the team this week?",
    "Crew funds are solid. Keep the passes clean.",
    "I saw the new team rolling through the strip.",
    "Shift light is set, clutch is warm. Let's go.",
)
BOT_REPLY_LINES = (
    "Copy that. Let's line them up.",
    "I'm in. Give me five minutes to warm the tires.",
    "Say less. I'll take the second match.",
    "You bring the car, I'll bring the tune.",
    "Let's keep it clean and hit our shifts.",
    "Count me in for the next challenge.",
)

# Ten bot teams covering the 100 simulated racers (Milestone 51): ten members
# each, every bot on exactly one team.  The original six teams (ids 2, 4, 9, 10,
# 11, 12) keep their names, leaders and original members and were topped up to
# ten with new 5040+ bots; teams 13-16 are four new mock teams using the unused
# BOT_TEAM_NAMES entries.  Teams 2/4/9 use the original cached team avatars; the
# rest use mock crests.  Leader ids on the original six are the bots that earned
# the most street credit in the old live simulation on 2026-12-20; the rest is a
# fixed mock grouping (not based on where the racers live).
BOT_TEAM_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "id": 2, "name": "Pure Insanity", "avatar": 2, "color": "F97316",
        "comment": "No brakes, no regrets.", "days_ago": 842,
        "leader": 5035, "co": (5034,), "dealers": (5006,),
        "members": (5001, 5007, 5010, 5013, 5018, 5023, 5042),
        "source": "cached original team avatar 2.jpg; name read from the avatar; motto/date/colour mock",
    },
    {
        "id": 9, "name": "Bloody Duckies", "avatar": 9, "color": "DC2626",
        "comment": "Quack first. Ask later.", "days_ago": 773,
        "leader": 5032, "co": (5038,), "dealers": (5008,),
        "members": (5004, 5009, 5012, 5017, 5021, 5043, 5046),
        "source": "cached original team avatar 9.jpg; name read from the avatar; motto/date/colour mock",
    },
    {
        "id": 4, "name": "Neon Ronin", "avatar": 4, "color": "8B5CF6",
        "comment": "Discipline in the dark.", "days_ago": 466,
        "leader": 5003, "co": (), "dealers": (5011,),
        "members": (5014, 5016, 5020, 5025, 5028, 5040, 5044, 5041),
        "source": "cached original team avatar 4.jpg (no legible name); team name/motto/date/colour mock",
    },
    {
        "id": 10, "name": "Redline Dreams", "avatar": 10, "color": "E11D48",
        "comment": "Still chasing the redline.", "days_ago": 1487,
        "leader": 5005, "co": (5019,), "dealers": (),
        "members": (5015, 5022, 5027, 5031, 5047, 5051, 5045, 5048),
        "source": "team name from archived 2011 Team Spotlight news; mock crest/motto/date/colour",
    },
    {
        "id": 11, "name": "Midnight Motors", "avatar": 11, "color": "2563EB",
        "comment": "The night is ours.", "days_ago": 231,
        "leader": 5039, "co": (), "dealers": (5024,),
        "members": (5026, 5030, 5037, 5052, 5057, 5050, 5049, 5055),
        "source": "fully mock team name, crest, motto, date and colour",
    },
    {
        "id": 12, "name": "Golden Hour", "avatar": 12, "color": "EAB308",
        "comment": "Last light, first across.", "days_ago": 96,
        "leader": 5002, "co": (), "dealers": (),
        "members": (5029, 5033, 5036, 5053, 5058, 5054, 5056, 5060, 5061),
        "source": "fully mock team name, crest, motto, date and colour",
    },
    {
        "id": 13, "name": "Eastside Echo", "avatar": 13, "color": "0D9488",
        "comment": "Our block, our strip.", "days_ago": 620,
        "leader": 5059, "co": (5062,), "dealers": (5063,),
        "members": (5064, 5065, 5066, 5067, 5068, 5069, 5073),
        "source": "Milestone 51: fully mock team name, crest, motto, date and colour",
    },
    {
        "id": 14, "name": "Carbon Dawn", "avatar": 14, "color": "DB2777",
        "comment": "Loud pipes, quiet confidence.", "days_ago": 388,
        "leader": 5070, "co": (5071,), "dealers": (5072,),
        "members": (5074, 5075, 5076, 5077, 5078, 5079, 5081),
        "source": "Milestone 51: fully mock team name, crest, motto, date and colour",
    },
    {
        "id": 15, "name": "Violet Vipers", "avatar": 15, "color": "65A30D",
        "comment": "Violet lights, redline nights.", "days_ago": 154,
        "leader": 5080, "co": (5082,), "dealers": (5083,),
        "members": (5084, 5085, 5086, 5087, 5088, 5089, 5091),
        "source": "Milestone 51: fully mock team name, crest, motto, date and colour",
    },
    {
        "id": 16, "name": "Torque Theory", "avatar": 16, "color": "475569",
        "comment": "Torque is a love language.", "days_ago": 57,
        "leader": 5090, "co": (5092,), "dealers": (5093,),
        "members": (5094, 5095, 5096, 5097, 5098, 5099, 5100),
        "source": "Milestone 51: fully mock team name, crest, motto, date and colour",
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


def _blank_team(tid: int, name: str, avatar: int, color: str, comment: str, created_at: float,
                origin: str = "seed", founded_cycle: int = 0) -> dict[str, Any]:
    return {
        "id": int(tid), "name": str(name), "avatar": int(avatar or tid), "bg": color or DEFAULT_TEAM_COLOR,
        "lc": str(comment or ""), "created_at": float(created_at), "de": date_str(created_at),
        "funds": 0, "wins": 0, "losses": 0, "badges": [],
        "origin": origin if origin in ("seed", "human", "bot") else "seed",
        "founded_cycle": int(founded_cycle or 0),
        "avatar_custom": False, "avatar_updated_at": 0.0, "election_id": 0,
        "members": {}, "applications": [], "history": [], "app_seq": 0, "hist_seq": 0,
        "mock_origin": True,
    }


def _member(aid: Any, kind: str, role: int, seq: int, name: str = "", sc: int = 0) -> dict[str, Any]:
    return {
        "i": str(aid), "kind": "bot" if kind == "bot" else "human", "n": str(name or ""),
        "tr": int(role), "fu": 0, "mbp": -1, "joined_seq": int(seq), "sc": max(0, _int(sc)),
    }


def blank_block() -> dict[str, Any]:
    return {
        "version": TEAMS_VERSION, "next_id": 13, "next_seq": 1, "teams": {},
        "chat": {"next_id": 1, "rooms": {}, "pending_replies": []},
        "rivals": {"next_id": 1, "last_cycle": 0, "races": [], "total_races": 0},
        "elections": {"next_id": 1, "active": {}, "history": []},
        "bot_founded": {"last_cycle": 0, "count": 0},
        "news": [], "news_seq": 0,
    }


def _repair_badge(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    key = str(raw.get("key") or "")
    defn = BADGE_CATALOG.get(key)
    if defn is None:
        by_id = BADGE_BY_ID.get(_int(raw.get("i"), -1))
        if by_id is not None:
            key = str(by_id["key"])
            defn = BADGE_CATALOG[key]
    if defn is None:
        i = _int(raw.get("i"), 0)
        if i <= 0:
            return None
        return {
            "i": i, "key": key or ("badge_%d" % i), "n": max(1, _int(raw.get("n"), 1)),
            "v": 1 if _int(raw.get("v"), 1) != 0 else 0,
            "name": str(raw.get("name") or raw.get("title") or ("Badge %d" % i))[:80],
            "desc": str(raw.get("desc") or raw.get("description") or "")[:200],
            "kind": "trophy" if str(raw.get("kind")) == "trophy" else "badge",
            "first_at": _float(raw.get("first_at"), 0.0), "last_at": _float(raw.get("last_at"), 0.0),
        }
    return {
        "i": int(defn["i"]), "key": key, "n": max(1, _int(raw.get("n"), 1)),
        "v": 1 if _int(raw.get("v"), 1) != 0 else 0,
        "name": str(defn["name"]), "desc": str(defn["desc"]), "kind": str(defn["kind"]),
        "first_at": _float(raw.get("first_at"), 0.0), "last_at": _float(raw.get("last_at"), 0.0),
    }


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
    origin = str(raw.get("origin") or "seed")
    if origin not in ("seed", "human", "bot"):
        origin = "seed"
    team = _blank_team(tid, name, _int(raw.get("avatar"), tid) or tid,
                       clean_color(raw.get("bg")) or DEFAULT_TEAM_COLOR,
                       str(raw.get("lc", "") or "")[:255], created_at,
                       origin=origin, founded_cycle=_int(raw.get("founded_cycle"), 0))
    team["de"] = str(raw.get("de") or date_str(created_at))
    team["funds"] = max(0, min(MAX_AMOUNT, _int(raw.get("funds"), 0)))
    team["wins"] = max(0, _int(raw.get("wins"), 0))
    team["losses"] = max(0, _int(raw.get("losses"), 0))
    team["avatar_custom"] = bool(raw.get("avatar_custom"))
    team["avatar_updated_at"] = max(0.0, _float(raw.get("avatar_updated_at"), 0.0))
    team["election_id"] = max(0, _int(raw.get("election_id"), 0))
    badges = raw.get("badges")
    team["badges"] = [b for b in (_repair_badge(x) for x in badges) if b is not None] if isinstance(badges, list) else []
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


def clean_chat_text(raw: Any, limit: int = TEAM_CHAT_MAX_LEN) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _repair_chat(raw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"next_id": 1, "rooms": {}, "pending_replies": []}
    if not isinstance(raw, dict):
        return out
    next_id = max(1, _int(raw.get("next_id"), 1))
    rooms_raw = raw.get("rooms") if isinstance(raw.get("rooms"), dict) else {}
    for key, val in rooms_raw.items():
        if not isinstance(val, dict):
            continue
        tid = _int(val.get("team_id", key), 0)
        if tid <= 0:
            continue
        msgs: list[dict[str, Any]] = []
        for m in val.get("messages") or []:
            if not isinstance(m, dict):
                continue
            mid = _int(m.get("id"), 0)
            aid = str(m.get("aid", "") or "").strip()
            text = clean_chat_text(m.get("text"))
            if mid <= 0 or not aid or not text:
                continue
            role = _int(m.get("role"), ROLE_MEMBER)
            if role not in ROLE_LABELS:
                role = ROLE_MEMBER
            msgs.append({
                "id": mid, "at": _float(m.get("at"), 0.0), "aid": aid,
                "name": str(m.get("name", "") or "")[:40],
                "kind": "bot" if str(m.get("kind")) == "bot" else "human",
                "role": role, "text": text,
            })
            next_id = max(next_id, mid + 1)
        msgs.sort(key=lambda m: int(m["id"]))
        msgs = msgs[-TEAM_CHAT_LIMIT:]
        total = max(len(msgs), _int(val.get("total"), len(msgs)))
        out["rooms"][str(tid)] = {"team_id": tid, "messages": msgs, "total": total}
    pending: list[dict[str, Any]] = []
    for p in raw.get("pending_replies") or []:
        if not isinstance(p, dict):
            continue
        tid = _int(p.get("team_id"), 0)
        aid = str(p.get("aid", "") or "").strip()
        text = clean_chat_text(p.get("text"))
        if tid <= 0 or not aid or not text:
            continue
        pending.append({"due": _float(p.get("due"), 0.0), "team_id": tid, "aid": aid,
                        "text": text, "reply_to": _int(p.get("reply_to"), 0)})
    out["pending_replies"] = pending[-100:]
    out["next_id"] = next_id
    return out


def _repair_rivals(raw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"next_id": 1, "last_cycle": 0, "races": [], "total_races": 0}
    if not isinstance(raw, dict):
        return out
    races: list[dict[str, Any]] = []
    for r in raw.get("races") or []:
        if not isinstance(r, dict) or _int(r.get("id"), 0) <= 0:
            continue
        races.append(dict(r))
    races = races[-TEAM_RIVALS_LIMIT:]
    out["races"] = races
    out["next_id"] = max([1, _int(raw.get("next_id"), 1)] + [_int(r.get("id"), 0) + 1 for r in races])
    out["last_cycle"] = max(0, _int(raw.get("last_cycle"), 0))
    out["total_races"] = max(len(races), _int(raw.get("total_races"), len(races)))
    return out


def _repair_elections(raw: Any, teams: dict[str, dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"next_id": 1, "active": {}, "history": []}
    if not isinstance(raw, dict):
        return out
    nxt = max(1, _int(raw.get("next_id"), 1))
    active_raw = raw.get("active") if isinstance(raw.get("active"), dict) else {}
    for key, val in active_raw.items():
        if not isinstance(val, dict):
            continue
        tid = _int(val.get("team_id", key), 0)
        eid = _int(val.get("id"), 0)
        if tid <= 0 or eid <= 0 or str(tid) not in teams:
            continue
        candidates = [str(c).strip() for c in (val.get("candidates") or []) if str(c).strip()]
        votes: dict[str, str] = {}
        if isinstance(val.get("votes"), dict):
            for k, v in val["votes"].items():
                ks, vs = str(k).strip(), str(v).strip()
                if ks and vs:
                    votes[ks] = vs
        out["active"][str(tid)] = {
            "id": eid, "team_id": tid, "started_at": _float(val.get("started_at"), 0.0),
            "closes_at": _float(val.get("closes_at"), 0.0), "started_by": str(val.get("started_by", "") or ""),
            "candidates": candidates, "votes": votes,
        }
        nxt = max(nxt, eid + 1)
    hist: list[dict[str, Any]] = []
    for h in raw.get("history") or []:
        if isinstance(h, dict) and _int(h.get("id"), 0) > 0:
            hist.append(dict(h))
            nxt = max(nxt, _int(h.get("id"), 0) + 1)
    out["history"] = hist[-TEAM_ELECTION_HISTORY_LIMIT:]
    out["next_id"] = nxt
    return out


def _repair_bot_founded(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {"last_cycle": 0, "count": 0}
    return {"last_cycle": max(0, _int(raw.get("last_cycle"), 0)),
            "count": max(0, min(BOT_TEAM_MAX_FOUNDED, _int(raw.get("count"), 0)))}


def _repair_news(raw: Any, raw_seq: Any) -> tuple[list[dict[str, Any]], int]:
    news: list[dict[str, Any]] = []
    seq = max(0, _int(raw_seq, 0))
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        s = _int(item.get("seq"), 0)
        if s <= 0:
            continue
        news.append({"seq": s, "at": _float(item.get("at"), 0.0), "kind": str(item.get("kind", "") or ""),
                     "text": str(item.get("text", "") or "")[:300], "team_id": _int(item.get("team_id"), 0)})
        seq = max(seq, s)
    return news[-TEAM_NEWS_LIMIT:], seq


def ensure(raw: Any, racers: list[dict[str, Any]], now: float) -> tuple[dict[str, Any], bool]:
    """Validate a saved teams block; seed it once for older saves. Returns (block, changed).

    Version 1 saves are migrated in place: all existing teams survive and gain the
    version 2 team-play sections with neutral defaults.
    """
    if (not isinstance(raw, dict) or not isinstance(raw.get("teams"), dict)
            or raw.get("version") not in (1, TEAMS_VERSION)):
        return seed(racers, now), True
    racer_ids = {_int(r.get("id"), 0) for r in (racers or []) if isinstance(r, dict)}
    block = blank_block()
    teams: dict[str, dict[str, Any]] = {}
    for key, val in raw["teams"].items():
        team = _repair_team(val, racer_ids, set(teams))
        if team is None:
            continue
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
    block["chat"] = _repair_chat(raw.get("chat"))
    block["rivals"] = _repair_rivals(raw.get("rivals"))
    block["elections"] = _repair_elections(raw.get("elections"), teams)
    block["bot_founded"] = _repair_bot_founded(raw.get("bot_founded"))
    block["news"], block["news_seq"] = _repair_news(raw.get("news"), raw.get("news_seq"))
    changed = raw.get("version") != TEAMS_VERSION or json_differs(raw, block)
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
        badges = [b for b in (_repair_badge(x) for x in (t.get("badges") or [])) if b is not None]
        badge_total = sum(max(1, _int(b.get("n"), 1)) for b in badges)
        trophies = sum(max(1, _int(b.get("n"), 1)) for b in badges if b.get("kind") == "trophy")
        out.append({
            "id": int(t["id"]), "name": str(t["name"]), "avatar": _int(t.get("avatar"), int(t["id"])) or int(t["id"]),
            "color": str(t.get("bg") or DEFAULT_TEAM_COLOR), "comment": str(t.get("lc") or ""),
            "created_at": _float(t.get("created_at"), 0.0), "created_date": str(t.get("de") or date_str(t.get("created_at"))),
            "funds": funds, "wins": max(0, _int(t.get("wins"), 0)), "losses": max(0, _int(t.get("losses"), 0)),
            "sc": sum(int(m["sc"]) for m in members), "badge_count": len(badges), "badge_total": badge_total,
            "trophies": trophies, "badges": badges,
            "origin": str(t.get("origin") or "seed"), "founded_cycle": max(0, _int(t.get("founded_cycle"), 0)),
            "avatar_custom": bool(t.get("avatar_custom")),
            "avatar_updated_at": max(0.0, _float(t.get("avatar_updated_at"), 0.0)),
            "election_id": max(0, _int(t.get("election_id"), 0)),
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
            "badge_total": max(0, _int(tv.get("badge_total"), 0)),
            "trophies": max(0, _int(tv.get("trophies"), 0)),
            "origin": str(tv.get("origin") or "seed"),
            "founded_cycle": max(0, _int(tv.get("founded_cycle"), 0)),
            "avatar_custom": bool(tv.get("avatar_custom")),
            "avatar_updated_at": max(0.0, _float(tv.get("avatar_updated_at"), 0.0)),
            "badges": [dict(b) for b in (tv.get("badges") or []) if isinstance(b, dict)],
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
    origin = "bot" if kind == "bot" else "human"
    team = _blank_team(tid, clean, tid, color, "", now_f, origin=origin)
    seq = int(block.get("next_seq", 1) or 1)
    block["next_seq"] = seq + 1
    m = _member(aid_s, "bot" if kind == "bot" else "human", ROLE_LEADER, seq, creator_name, _int(creator_sc, 0))
    team["members"][aid_s] = m
    block.setdefault("teams", {})[str(tid)] = team
    award_badge(team, "founder", now_f)
    add_news(block, "team_founded",
             "%s founded the team %s." % (creator_name or ("Racer " + aid_s), clean), now_f, tid)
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
                _cleanup_team_refs(block, t["id"])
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
        _cleanup_team_refs(block, team["id"])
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


# --- team play (TEAMS_VERSION 2): news, badges, chat, elections, rivals -------

def _display_name(member: dict[str, Any] | None, rmap: dict[str, dict[str, Any]]) -> str:
    if not member:
        return ""
    aid = str(member.get("i") or "")
    if member.get("kind") == "bot" and aid in rmap:
        return str(rmap[aid].get("name") or member.get("n") or ("Racer " + aid))
    return str(member.get("n") or ("Racer " + aid))


def _cleanup_team_refs(block: dict[str, Any], tid: Any) -> None:
    key = str(_int(tid, 0))
    chat = block.get("chat")
    if isinstance(chat, dict):
        if isinstance(chat.get("rooms"), dict):
            chat["rooms"].pop(key, None)
        if isinstance(chat.get("pending_replies"), list):
            chat["pending_replies"] = [p for p in chat["pending_replies"]
                                       if str(p.get("team_id")) != key]
    elections = block.get("elections")
    if isinstance(elections, dict) and isinstance(elections.get("active"), dict):
        elections["active"].pop(key, None)


def add_news(block: dict[str, Any], kind: str, text: str, now: float, team_id: Any = 0) -> dict[str, Any]:
    seq = max(0, _int(block.get("news_seq"), 0)) + 1
    block["news_seq"] = seq
    entry = {"seq": seq, "at": float(now), "kind": str(kind), "text": str(text)[:300],
             "team_id": _int(team_id, 0)}
    news = block.setdefault("news", [])
    news.append(entry)
    if len(news) > TEAM_NEWS_LIMIT:
        del news[:len(news) - TEAM_NEWS_LIMIT]
    return entry


def award_badge(team: dict[str, Any], key: str, now: float, amount: int = 1) -> dict[str, Any] | None:
    defn = BADGE_CATALOG.get(str(key))
    if defn is None or amount <= 0:
        return None
    ts = float(now)
    for b in team.setdefault("badges", []):
        if isinstance(b, dict) and b.get("key") == key:
            b["n"] = max(1, _int(b.get("n"), 1)) + int(amount)
            b["last_at"] = ts
            return b
    entry = {
        "i": int(defn["i"]), "key": str(key), "n": int(amount), "v": 1,
        "name": str(defn["name"]), "desc": str(defn["desc"]), "kind": str(defn["kind"]),
        "first_at": ts, "last_at": ts,
    }
    team["badges"].append(entry)
    return entry


# --- team chat rooms ----------------------------------------------------------

def _chat_room_for(block: dict[str, Any], tid: Any) -> dict[str, Any]:
    chat = block.setdefault("chat", {"next_id": 1, "rooms": {}, "pending_replies": []})
    rooms = chat.setdefault("rooms", {})
    room = rooms.get(str(_int(tid, 0)))
    if not isinstance(room, dict):
        room = {"team_id": _int(tid, 0), "messages": [], "total": 0}
        rooms[str(_int(tid, 0))] = room
    room.setdefault("messages", [])
    room.setdefault("total", len(room["messages"]))
    return room


def _append_chat_locked(block: dict[str, Any], team: dict[str, Any], rmap: dict[str, dict[str, Any]],
                        member: dict[str, Any], text: str, now: float) -> dict[str, Any]:
    clean = clean_chat_text(text)
    chat = block.setdefault("chat", {"next_id": 1, "rooms": {}, "pending_replies": []})
    room = _chat_room_for(block, team["id"])
    next_id = max(_int(chat.get("next_id"), 1),
                  max((_int(m.get("id"), 0) for m in room["messages"]), default=0) + 1)
    chat["next_id"] = next_id + 1
    role = _int(member.get("tr"), ROLE_MEMBER)
    if role not in ROLE_LABELS:
        role = ROLE_MEMBER
    aid = str(member.get("i"))
    msg = {"id": next_id, "at": float(now), "aid": aid, "name": _display_name(member, rmap),
           "kind": "bot" if member.get("kind") == "bot" else "human", "role": role, "text": clean}
    room["messages"].append(msg)
    if len(room["messages"]) > TEAM_CHAT_LIMIT:
        del room["messages"][:len(room["messages"]) - TEAM_CHAT_LIMIT]
    room["total"] = max(_int(room.get("total"), 0), len(room["messages"]) - 1) + 1
    total = room["total"]
    for threshold, key in ((1, "chat_first"), (25, "chat_25"), (100, "chat_100")):
        if total == threshold:
            badge = award_badge(team, key, now)
            if badge is not None:
                add_news(block, "badge", "%s earned the %s team badge." % (team["name"], badge["name"]), now, team["id"])
    view = dict(msg)
    view["role_label"] = ROLE_LABELS.get(role, "Member")
    return view


def team_chat_post(block: dict[str, Any], racers: list[dict[str, Any]], tid: Any, aid: Any, text: Any,
                   now: float = 0.0, name: str = "") -> tuple[int, dict[str, Any]]:
    """Post a message to a team's chat room. Codes: 1 ok, 0 team missing, -1 not a member, -2 empty."""
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0, {}
    member = team["members"].get(str(aid))
    if member is None:
        return -1, {}
    if member.get("kind") != "bot" and name:
        member["n"] = str(name)
    clean = clean_chat_text(text)
    if not clean:
        return -2, {}
    now_f = float(now) if now else time.time()
    rmap = _racer_map(racers)
    view = _append_chat_locked(block, team, rmap, member, clean, now_f)
    bots = sorted((m for m in team["members"].values()
                   if m.get("kind") == "bot" and str(m.get("i")) in rmap),
                  key=lambda m: str(m.get("i")))
    if bots and member.get("kind") != "bot":
        pick = bots[_hash_int("chat-reply", team["id"], view["id"]) % len(bots)]
        line = BOT_REPLY_LINES[_hash_int("chat-line", team["id"], view["id"]) % len(BOT_REPLY_LINES)]
        due = now_f + 1.6 + (_hash_int("chat-due", team["id"], view["id"]) % 12) / 10.0
        pending = block.setdefault("chat", {}).setdefault("pending_replies", [])
        pending.append({"due": due, "team_id": int(team["id"]), "aid": str(pick.get("i")),
                        "text": line, "reply_to": view["id"]})
        if len(pending) > 100:
            del pending[:len(pending) - 100]
    return 1, {"message": view}


def advance_chat(block: dict[str, Any], racers: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    chat = block.get("chat")
    if not isinstance(chat, dict):
        return []
    pending = chat.get("pending_replies") or []
    due: list[dict[str, Any]] = []
    keep: list[dict[str, Any]] = []
    for p in pending:
        if isinstance(p, dict) and _float(p.get("due"), 0.0) <= float(now):
            due.append(p)
        elif isinstance(p, dict):
            keep.append(p)
    chat["pending_replies"] = keep
    if not due:
        return []
    rmap = _racer_map(racers)
    added: list[dict[str, Any]] = []
    for p in sorted(due, key=lambda x: (_float(x.get("due"), 0.0), _int(x.get("reply_to"), 0))):
        team = (block.get("teams") or {}).get(str(_int(p.get("team_id"), 0)))
        if team is None:
            continue
        member = team["members"].get(str(p.get("aid")))
        if member is None or member.get("kind") != "bot":
            continue
        added.append(_append_chat_locked(block, team, rmap, member, str(p.get("text") or ""), now))
    return added


# --- team elections -----------------------------------------------------------

def _election_bot_due(started_at: float, eid: Any, tid: Any, aid: Any) -> float:
    max_delay = max(1, min(120, int(ELECTION_SECONDS * 0.55)))
    return float(started_at) + 3.0 + float(_hash_int("team-election-due", eid, tid, aid) % max_delay)


def start_election(block: dict[str, Any], tid: Any, actor: Any, now: float = 0.0,
                   seconds: float | None = None) -> tuple[int, dict[str, Any]]:
    """Open a team leadership election. Codes: 1 ok, 0 not allowed/missing team, -1 already open, -2 too few members."""
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0, {}
    actor_s = str(actor)
    if actor_s not in team["members"]:
        return 0, {}
    elections = block.setdefault("elections", {"next_id": 1, "active": {}, "history": []})
    active = elections.setdefault("active", {})
    if str(team["id"]) in active:
        return -1, {}
    members = sorted(team["members"].values(),
                     key=lambda m: (_int(m.get("tr"), 4), _int(m.get("joined_seq"), 0), str(m.get("i"))))
    if len(members) < 2:
        return -2, {}
    nf = float(now) if now else time.time()
    eid = max(_int(elections.get("next_id"), 1),
              max((_int(e.get("id"), 0) for e in active.values() if isinstance(e, dict)), default=0) + 1,
              max((_int(h.get("id"), 0) for h in elections.get("history", []) if isinstance(h, dict)), default=0) + 1)
    elections["next_id"] = eid + 1
    duration = float(ELECTION_SECONDS if seconds is None else seconds)
    election = {"id": eid, "team_id": int(team["id"]), "started_at": nf, "closes_at": nf + duration,
                "started_by": actor_s, "candidates": [str(m.get("i")) for m in members], "votes": {}}
    active[str(team["id"])] = election
    add_news(block, "election", "%s opened a leadership election." % team["name"], nf, team["id"])
    return 1, {"election": dict(election)}


def election_vote(block: dict[str, Any], tid: Any, actor: Any, candidate: Any, now: float = 0.0) -> tuple[int, dict[str, Any]]:
    """Vote in an active team election. Codes: 1 ok, 0 not a member, -1 no election, -2 closed, -3 bad candidate."""
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0, {}
    actor_s = str(actor)
    if actor_s not in team["members"]:
        return 0, {}
    election = (block.get("elections") or {}).get("active", {}).get(str(team["id"]))
    if not isinstance(election, dict):
        return -1, {}
    nf = float(now) if now else time.time()
    if nf >= _float(election.get("closes_at"), 0.0):
        return -2, {}
    cand_s = str(candidate)
    if cand_s not in (election.get("candidates") or []) or cand_s not in team["members"]:
        return -3, {}
    votes = election.setdefault("votes", {})
    votes[actor_s] = cand_s
    return 1, {"candidate": cand_s, "votes_cast": len(votes)}


def _finish_election(block: dict[str, Any], racers: list[dict[str, Any]], tid: Any, now: float) -> dict[str, Any] | None:
    elections = block.setdefault("elections", {"next_id": 1, "active": {}, "history": []})
    active = elections.setdefault("active", {})
    election = active.pop(str(_int(tid, 0)), None)
    if not isinstance(election, dict):
        return None
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    nf = float(now)
    if team is None:
        return None
    rmap = _racer_map(racers)
    members = team["members"]
    votes = election.get("votes") if isinstance(election.get("votes"), dict) else {}
    cands = [c for c in (election.get("candidates") or []) if c in members]
    tally: dict[str, int] = {c: 0 for c in cands}
    vote_rows: list[dict[str, Any]] = []
    for voter, cand in votes.items():
        if voter in members and cand in tally:
            tally[cand] += 1
            vote_rows.append({"voter": voter, "voter_name": _display_name(members[voter], rmap),
                              "candidate": cand, "candidate_name": _display_name(members[cand], rmap)})
    vote_rows.sort(key=lambda r: (r["voter_name"].lower(), r["voter"]))
    total_votes = sum(tally.values())
    winner = ""
    if cands and total_votes > 0:
        def _rank(c: str) -> tuple[Any, ...]:
            m = members[c]
            r = rmap.get(c, {})
            sc = max(0, _int(r.get("sc", m.get("sc", 0)), 0))
            return (-tally[c], -sc, -_int(m.get("fu"), 0), _int(m.get("joined_seq"), 0), c)
        winner = min(cands, key=_rank)
    cur_leader = next((m for m in members.values() if _int(m.get("tr"), 0) == ROLE_LEADER), None)
    old_aid = str(cur_leader.get("i")) if cur_leader else ""
    old_name = _display_name(cur_leader, rmap) if cur_leader else ""
    winner_name = ""
    changed = False
    status = "canceled"
    if winner:
        winner_m = members[winner]
        winner_name = _display_name(winner_m, rmap)
        changed = winner != old_aid
        if changed:
            if cur_leader is not None:
                cur_leader["tr"] = ROLE_DEALER
                cur_leader["mbp"] = -1
            winner_m["tr"] = ROLE_LEADER
            winner_m["mbp"] = -1
            _add_history(block, team, 6, winner_name, 0, nf)
        award_badge(team, "crew_vote", nf)
        team["election_id"] = _int(election.get("id"), 0)
        status = "decided"
        if changed:
            text = "%s: %s elected team leader, replacing %s (%d of %d votes cast)." % (
                team["name"], winner_name, old_name or "nobody", total_votes, len(members))
        else:
            text = "%s: %s won the leadership election and stays leader (%d of %d votes cast)." % (
                team["name"], winner_name, total_votes, len(members))
    else:
        text = "%s leadership election ended without a winner." % team["name"]
    entry = {
        "id": _int(election.get("id"), 0), "team_id": int(team["id"]), "team_name": team["name"],
        "started_at": _float(election.get("started_at"), 0.0), "closed_at": nf, "status": status,
        "started_by": str(election.get("started_by") or ""),
        "candidates": [{"aid": c, "name": _display_name(members[c], rmap), "votes": tally[c]} for c in cands],
        "votes": vote_rows, "votes_cast": total_votes, "eligible": len(members),
        "winner_aid": winner, "winner_name": winner_name,
        "previous_leader_aid": old_aid, "previous_leader_name": old_name,
        "leader_changed": bool(changed),
    }
    hist = elections.setdefault("history", [])
    hist.append(entry)
    if len(hist) > TEAM_ELECTION_HISTORY_LIMIT:
        del hist[:len(hist) - TEAM_ELECTION_HISTORY_LIMIT]
    add_news(block, "election", text, nf, team["id"])
    return entry


def advance_elections(block: dict[str, Any], racers: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    elections = block.get("elections")
    if not isinstance(elections, dict) or not isinstance(elections.get("active"), dict):
        return []
    active = elections["active"]
    events: list[dict[str, Any]] = []
    nf = float(now)
    for key in list(active.keys()):
        election = active.get(key)
        if not isinstance(election, dict):
            active.pop(key, None)
            continue
        tid = _int(election.get("team_id", key), 0)
        team = (block.get("teams") or {}).get(str(tid))
        if team is None:
            active.pop(key, None)
            continue
        members = team["members"]
        cands = [c for c in (election.get("candidates") or []) if c in members]
        election["candidates"] = cands
        votes = election.setdefault("votes", {})
        for voter in list(votes.keys()):
            if voter not in members or votes.get(voter) not in cands:
                votes.pop(voter, None)
        if len(cands) < 2:
            entry = _finish_election(block, racers, tid, nf)
            if entry:
                events.append(entry)
            continue
        started_at = _float(election.get("started_at"), nf)
        for m in list(members.values()):
            aid = str(m.get("i"))
            if m.get("kind") != "bot" or aid in votes:
                continue
            if nf >= _election_bot_due(started_at, election.get("id", 0), tid, aid):
                pool = [c for c in cands if c != aid] or cands
                votes[aid] = pool[_hash_int("team-election-vote", election.get("id", 0), tid, aid) % len(pool)]
        all_voted = bool(members) and all(str(m.get("i")) in votes for m in members.values())
        if nf >= _float(election.get("closes_at"), started_at + ELECTION_SECONDS) or all_voted:
            entry = _finish_election(block, racers, tid, nf)
            if entry:
                events.append(entry)
    return events


# --- Team Rivals races --------------------------------------------------------

def _team_bots(team: dict[str, Any], rmap: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted((m for m in (team.get("members") or {}).values()
                   if m.get("kind") == "bot" and str(m.get("i")) in rmap),
                  key=lambda m: str(m.get("i")))


def _racer_brief(member: dict[str, Any], racer: dict[str, Any], tid: int) -> dict[str, Any]:
    return {
        "id": int(racer["id"]), "name": str(racer.get("name") or _display_name(member, {})),
        "team_id": int(tid), "car_id": int(racer.get("car_id", 0) or 0),
        "model": int(racer.get("model", 0) or 0), "model_name": str(racer.get("model_name", "") or ""),
        "color": str(racer.get("color", "") or ""), "sc": max(0, _int(racer.get("sc", 0), 0)),
    }


def _side_result(brief: dict[str, Any], perf: dict[str, Any], dial: float, breakout: bool) -> dict[str, Any]:
    out = dict(brief)
    out.update({"rt": float(perf["rt"]), "et": float(perf["et"]), "ts": float(perf["ts"]),
                "total": float(perf["total"]), "dial_in": round(float(dial), 3), "breakout": bool(breakout)})
    return out


def _run_team_rivals(block: dict[str, Any], racers: list[dict[str, Any]], t1: dict[str, Any],
                     t2: dict[str, Any], now: float, cycle: int, bracket: bool, seed: Any) -> dict[str, Any]:
    rmap = _racer_map(racers)
    b1, b2 = _team_bots(t1, rmap), _team_bots(t2, rmap)
    count = min(len(b1), len(b2), TEAM_RIVALS_MAX_MATCHES)
    n = min(count, 3)
    if count >= 4 and _hash_int("team-rivals-count", seed) % 4 == 0:
        n = 4
    rng = random.Random("nitto-team-rivals-%s" % (seed,))
    picks1 = rng.sample(b1, n)
    picks2 = rng.sample(b2, n)
    matches: list[dict[str, Any]] = []
    wins1 = wins2 = 0
    time1 = time2 = 0.0
    for slot in range(n):
        m1, m2 = picks1[slot], picks2[slot]
        r1, r2 = rmap[str(m1["i"])], rmap[str(m2["i"])]
        p1, p2 = economy.race_performance(r1, rng), economy.race_performance(r2, rng)
        if bracket:
            d1 = round(float(p1["et"]) + 0.04 + rng.random() * 0.14, 3)
            d2 = round(float(p2["et"]) + 0.04 + rng.random() * 0.14, 3)
            bo1, bo2 = float(p1["et"]) < d1, float(p2["et"]) < d2
            if bo1 and bo2:
                win1 = abs(float(p1["et"]) - d1) < abs(float(p2["et"]) - d2)
            elif bo1:
                win1 = False
            elif bo2:
                win1 = True
            else:
                win1 = float(p1["total"]) <= float(p2["total"])
        else:
            d1 = d2 = 0.0
            bo1 = bo2 = False
            win1 = float(p1["total"]) <= float(p2["total"])
        side_a = _side_result(_racer_brief(m1, r1, t1["id"]), p1, d1, bo1)
        side_b = _side_result(_racer_brief(m2, r2, t2["id"]), p2, d2, bo2)
        if win1:
            wins1 += 1
        else:
            wins2 += 1
        time1 += float(p1["total"])
        time2 += float(p2["total"])
        matches.append({"slot": slot + 1, "a": side_a, "b": side_b,
                        "winner_side": "a" if win1 else "b",
                        "winner_id": side_a["id"] if win1 else side_b["id"],
                        "margin": round(abs(float(p1["total"]) - float(p2["total"])), 3)})
    if wins1 != wins2:
        winner_first = wins1 > wins2
    elif abs(time1 - time2) > 1e-9:
        winner_first = time1 < time2
    else:
        winner_first = int(t1["id"]) < int(t2["id"])
    winner, loser = (t1, t2) if winner_first else (t2, t1)
    w_wins, l_wins = (wins1, wins2) if winner_first else (wins2, wins1)
    rivals = block.setdefault("rivals", {"next_id": 1, "last_cycle": 0, "races": [], "total_races": 0})
    races = rivals.setdefault("races", [])
    rid = max([_int(rivals.get("next_id"), 1)] + [_int(r.get("id"), 0) + 1 for r in races if isinstance(r, dict)])
    rivals["next_id"] = rid + 1
    rivals["total_races"] = max(_int(rivals.get("total_races"), len(races)), len(races)) + 1
    w_before, l_before = _int(winner.get("wins"), 0), _int(loser.get("losses"), 0)
    winner["wins"] = _int(winner.get("wins"), 0) + 1
    loser["losses"] = _int(loser.get("losses"), 0) + 1
    for team in (t1, t2):
        award_badge(team, "rivals_debut", now)
    award_badge(winner, "rivals_win", now)
    sweep = w_wins == n
    if sweep:
        award_badge(winner, "rivals_sweep", now)
    mode = "bracket" if bracket else "heads_up"
    summary = "Team Rivals: %s beat %s %d-%d (%d match%s, %s)%s." % (
        winner["name"], loser["name"], w_wins, l_wins, n, "" if n == 1 else "es",
        "bracket" if bracket else "heads-up", ", clean sweep" if sweep else "")
    race = {
        "id": rid, "at": float(now), "cycle": int(cycle), "mode": mode,
        "team1": {"id": int(t1["id"]), "name": t1["name"], "color": t1.get("bg", DEFAULT_TEAM_COLOR),
                  "match_wins": wins1, "total_time": round(time1, 3),
                  "wins_before": _int(t1.get("wins"), 0) - (1 if winner_first else 0),
                  "losses_before": _int(t1.get("losses"), 0) - (0 if winner_first else 1)},
        "team2": {"id": int(t2["id"]), "name": t2["name"], "color": t2.get("bg", DEFAULT_TEAM_COLOR),
                  "match_wins": wins2, "total_time": round(time2, 3),
                  "wins_before": _int(t2.get("wins"), 0) - (0 if winner_first else 1),
                  "losses_before": _int(t2.get("losses"), 0) - (1 if winner_first else 0)},
        "winner_id": int(winner["id"]), "winner_name": winner["name"],
        "loser_id": int(loser["id"]), "loser_name": loser["name"],
        "score": "%d-%d" % (w_wins, l_wins), "matches": matches, "clean_sweep": bool(sweep),
        "summary": summary,
    }
    race["team1"]["wins_after"] = _int(t1.get("wins"), 0)
    race["team1"]["losses_after"] = _int(t1.get("losses"), 0)
    race["team2"]["wins_after"] = _int(t2.get("wins"), 0)
    race["team2"]["losses_after"] = _int(t2.get("losses"), 0)
    races.append(race)
    if len(races) > TEAM_RIVALS_LIMIT:
        del races[:len(races) - TEAM_RIVALS_LIMIT]
    add_news(block, "team_rivals", summary, now, winner["id"])
    return race


def start_team_rivals(block: dict[str, Any], racers: list[dict[str, Any]], team1: Any, team2: Any,
                      now: float = 0.0, mode: str = "heads_up", seed: Any = None,
                      cycle: int = 0) -> tuple[int, dict[str, Any]]:
    """Run a manual Team Rivals race. Codes: 1 ok, 0 team missing, -1 same team, -2 not enough bot racers."""
    t1 = (block.get("teams") or {}).get(str(_int(team1, 0)))
    t2 = (block.get("teams") or {}).get(str(_int(team2, 0)))
    if t1 is None or t2 is None:
        return 0, {}
    if t1 is t2:
        return -1, {}
    rmap = _racer_map(racers)
    if len(_team_bots(t1, rmap)) < TEAM_RIVALS_MIN_MATCHES or len(_team_bots(t2, rmap)) < TEAM_RIVALS_MIN_MATCHES:
        return -2, {}
    nf = float(now) if now else time.time()
    rivals = block.setdefault("rivals", {"next_id": 1, "last_cycle": 0, "races": [], "total_races": 0})
    rid = max([_int(rivals.get("next_id"), 1)] + [_int(r.get("id"), 0) + 1 for r in rivals.get("races", []) if isinstance(r, dict)])
    actual_seed = seed if seed is not None else "%d-%s-%s-%s" % (rid, t1["id"], t2["id"], int(nf))
    bracket = str(mode or "").strip().lower() in ("bracket", "brkt", "2")
    race = _run_team_rivals(block, racers, t1, t2, nf, cycle, bracket, actual_seed)
    return 1, {"race": race}


def auto_rivals_pair(block: dict[str, Any], racers: list[dict[str, Any]], cycle: int) -> dict[str, Any] | None:
    """Pick the two whole bot teams that play the automatic Team Rivals race for a cycle.

    Eligible teams have only bot members and at least two bot racers. The pair is
    a deterministic seeded sample of eligible teams (one match per cycle; repeat
    matchups are possible). The returned plan names both teams, every bot racer on
    them (the activity assignment for the cycle), the race mode and the seed.
    """
    if not isinstance(block, dict) or not isinstance(block.get("teams"), dict):
        return None
    rmap = _racer_map(racers)
    eligible: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for t in iter_teams(block):
        members = list((t.get("members") or {}).values())
        bots = _team_bots(t, rmap)
        if members and all(m.get("kind") == "bot" for m in members) and len(bots) >= TEAM_RIVALS_MIN_MATCHES:
            eligible.append((t, bots))
    if len(eligible) < 2:
        return None
    rng = random.Random("nitto-team-rivals-auto-%d" % int(cycle))
    pick1, pick2 = rng.sample(eligible, 2)
    t1, bots1 = pick1
    t2, bots2 = pick2
    bracket = (int(cycle) % 3 == 0)
    return {
        "cycle": int(cycle),
        "team_ids": [int(t1["id"]), int(t2["id"])],
        "team_names": [str(t1.get("name") or ""), str(t2.get("name") or "")],
        "racer_ids": sorted(int(m["i"]) for m in bots1 + bots2),
        "mode": "bracket" if bracket else "heads_up",
        "seed": "auto-%d" % int(cycle),
        "signed_up": True,
    }


def _auto_team_rivals(block: dict[str, Any], racers: list[dict[str, Any]], now: float, cycle: int,
                      plan: dict[str, Any] | None = None) -> dict[str, Any] | None:
    rivals = block.setdefault("rivals", {"next_id": 1, "last_cycle": 0, "races": [], "total_races": 0})
    last = _int(rivals.get("last_cycle"), 0)
    rivals["last_cycle"] = max(last, int(cycle))
    if last >= int(cycle):
        return None
    if plan is None:
        plan = auto_rivals_pair(block, racers, cycle)
    if not isinstance(plan, dict):
        return None
    try:
        tid1, tid2 = (int(x) for x in (plan.get("team_ids") or [])[:2])
    except (TypeError, ValueError):
        return None
    teams_by_id = block.get("teams") or {}
    t1 = teams_by_id.get(str(tid1))
    t2 = teams_by_id.get(str(tid2))
    if not isinstance(t1, dict) or not isinstance(t2, dict) or t1 is t2:
        return None
    bracket = str(plan.get("mode") or "").lower() == "bracket"
    seed = str(plan.get("seed") or ("auto-%d" % int(cycle)))
    return _run_team_rivals(block, racers, t1, t2, now, cycle, bracket, seed)


# --- new bot-founded teams after the initial ten seeded teams -----------------

def maybe_found_bot_team(block: dict[str, Any], racers: list[dict[str, Any]], now: float,
                         cycle: int) -> dict[str, Any] | None:
    if not isinstance(block, dict) or not isinstance(block.get("teams"), dict):
        return None
    bf = block.setdefault("bot_founded", {"last_cycle": 0, "count": 0})
    count = max(0, _int(bf.get("count"), 0))
    if count >= BOT_TEAM_MAX_FOUNDED or int(cycle) < BOT_TEAM_FOUND_FIRST_CYCLE:
        return None
    last = _int(bf.get("last_cycle"), 0)
    if last and int(cycle) - last < BOT_TEAM_FOUND_COOLDOWN:
        return None
    rmap = _racer_map(racers)
    active_elections = set(str(k) for k in ((block.get("elections") or {}).get("active") or {}))
    bot_teams = []
    for t in iter_teams(block):
        members = list(t["members"].values())
        if (len(members) >= 3 and all(m.get("kind") == "bot" for m in members)
                and str(t["id"]) not in active_elections):
            bot_teams.append(t)
    if len(bot_teams) < 2:
        return None
    capacity = {str(t["id"]): max(0, len(t["members"]) - 2) for t in bot_teams}
    candidates = [(str(m["i"]), str(t["id"])) for t in bot_teams for m in t["members"].values()
                  if _int(m.get("tr"), ROLE_MEMBER) != ROLE_LEADER and str(m["i"]) in rmap]
    if not candidates:
        return None
    candidates.sort(key=lambda x: (_hash_int("nitto-bot-founder", cycle, count, x[0]), x[0]))
    founder_aid, founder_tid = candidates[0]
    if capacity.get(founder_tid, 0) <= 0:
        return None
    capacity[founder_tid] -= 1
    want = 4 if _hash_int("nitto-bot-team-size", cycle, count) % 2 == 0 else 3
    selected: list[tuple[str, str]] = [(founder_aid, founder_tid)]
    pool = sorted((x for x in candidates if x[0] != founder_aid),
                  key=lambda x: (_hash_int("nitto-bot-recruit", cycle, count, x[0]), x[0]))
    for aid, otid in pool:
        if len(selected) >= want:
            break
        if capacity.get(otid, 0) <= 0:
            continue
        selected.append((aid, otid))
        capacity[otid] -= 1
    if len(selected) < 3:
        return None
    taken = {str(t["name"]).lower() for t in iter_teams(block)}
    names = [n for n in BOT_TEAM_NAMES if n.lower() not in taken]
    if not names:
        return None
    name = names[_hash_int("nitto-bot-team-name", cycle, count) % len(names)]
    tid = max([13, _int(block.get("next_id"), 13)] + [int(k) + 1 for k in block["teams"] if str(k).isdigit()])
    block["next_id"] = tid + 1
    nf = float(now) if now else time.time()
    color = TEAM_COLORS[(tid + count) % len(TEAM_COLORS)]
    motto = BOT_TEAM_MOTTOS[BOT_TEAM_NAMES.index(name) % len(BOT_TEAM_MOTTOS)]
    team = _blank_team(tid, name, tid, color, motto, nf, origin="bot", founded_cycle=int(cycle))
    seq = max(1, _int(block.get("next_seq"), 1))
    left_names: list[str] = []
    for idx, (aid, otid) in enumerate(selected):
        old = block["teams"].get(otid)
        if old is None:
            continue
        old_member = old["members"].pop(aid, None)
        if old_member is not None:
            fu = max(0, _int(old_member.get("fu"), 0))
            if old["members"]:
                _redistribute_forfeit(old, fu, aid)
                if fu:
                    _add_history(block, old, 7, _display_name(old_member, rmap), -fu, nf)
            else:
                _cleanup_team_refs(block, old["id"])
                block["teams"].pop(otid, None)
            if idx == 0:
                left_names.append(str(old.get("name") or ""))
        role = ROLE_LEADER if idx == 0 else (ROLE_CO_LEADER if idx == 1 else ROLE_MEMBER)
        team["members"][aid] = _member(aid, "bot", role, seq, str(rmap[aid].get("name") or ""))
        seq += 1
    block["next_seq"] = seq
    block["teams"][str(tid)] = team
    award_badge(team, "founder", nf)
    bf["count"] = count + 1
    bf["last_cycle"] = int(cycle)
    founder_name = str(rmap[founder_aid].get("name") or founder_aid)
    add_news(block, "bot_team_founded",
             "New team founded: %s by %s with %d other racer%s." % (
                 name, founder_name, len(selected) - 1, "" if len(selected) == 2 else "s"),
             nf, tid)
    return {"id": tid, "name": name, "founder_id": founder_aid, "founder_name": founder_name,
            "size": len(selected), "cycle": int(cycle), "origin": "bot"}


# --- cycle / time simulation and dashboard summary ----------------------------

def simulate_cycle(block: dict[str, Any], racers: list[dict[str, Any]], now: float, cycle: int,
                   team_race_plan: dict[str, Any] | None = None) -> dict[str, Any]:
    """Apply one economy cycle's mock team play (chat, elections, Rivals, new teams).

    Called once per completed economy cycle by PlayerSim.tick.  After a long
    downtime only the latest cycle's activity runs, so missed cycles never cause
    a burst of races, messages or teams. ``team_race_plan`` is the whole-team
    pairing chosen when that cycle started (the two teams whose members spent
    the cycle on team-race activity); without it a pair is drawn deterministically.
    """
    events: dict[str, Any] = {"founded": None, "chats": 0, "election_started": None, "rivals": None}
    if not isinstance(block, dict) or not isinstance(block.get("teams"), dict):
        return events
    rmap = _racer_map(racers)
    nf = float(now)
    # Run the cycle's whole-team match before any new bot-founded team moves racers
    # at this boundary, so the teams that signed up for the cycle still have the
    # members that earned team-race activity for it.
    race = _auto_team_rivals(block, racers, nf, cycle, plan=team_race_plan)
    if race is not None:
        events["rivals"] = {"id": race["id"], "summary": race["summary"],
                            "winner_id": race["winner_id"], "loser_id": race["loser_id"],
                            "team_ids": [int((race.get("team1") or {}).get("id", 0) or 0),
                                         int((race.get("team2") or {}).get("id", 0) or 0)],
                            "racer_ids": [int(m["id"]) for mt in (race.get("matches") or [])
                                          for m in ((mt.get("a") or {}), (mt.get("b") or {}))
                                          if isinstance(m, dict) and m.get("id") is not None]}
    founded = maybe_found_bot_team(block, racers, nf, cycle)
    if founded:
        events["founded"] = founded
    for team in iter_teams(block):
        bots = _team_bots(team, rmap)
        if not bots:
            continue
        rng = random.Random("nitto-team-chat-%d-%d" % (int(cycle), int(team["id"])))
        count = 1 if rng.random() < 0.65 else 2
        for k in range(count):
            m = bots[rng.randrange(len(bots))]
            line = BOT_CHAT_LINES[rng.randrange(len(BOT_CHAT_LINES))]
            _append_chat_locked(block, team, rmap, m, line, nf + k * 0.01)
            events["chats"] = _int(events.get("chats"), 0) + 1
    elections = block.setdefault("elections", {"next_id": 1, "active": {}, "history": []})
    if not elections.get("active"):
        for team in iter_teams(block):
            tid = int(team["id"])
            members = team["members"]
            if len(members) < 4 or not any(m.get("kind") == "bot" for m in members.values()):
                continue
            if (int(cycle) + tid) % 4 != 0:
                continue
            leader = next((m for m in members.values() if _int(m.get("tr"), 0) == ROLE_LEADER), None)
            actor = str((leader or next(iter(members.values())))["i"])
            code, extra = start_election(block, tid, actor, nf)
            if code == 1:
                events["election_started"] = {"id": _int(extra["election"]["id"], 0), "team_id": tid,
                                              "team_name": team["name"]}
                break
    return events


def advance_time(block: dict[str, Any], racers: list[dict[str, Any]], now: float) -> dict[str, Any]:
    """Apply time-based team play: due chat replies and open elections."""
    if not isinstance(block, dict):
        return {"changed": False, "chat_added": 0, "elections_closed": []}
    added = advance_chat(block, racers, now)
    closed = advance_elections(block, racers, now)
    return {"changed": bool(added or closed), "chat_added": len(added), "elections_closed": closed}


def play_summary(block: dict[str, Any] | None, racers: list[dict[str, Any]] | None, now: float) -> dict[str, Any]:
    """JSON-friendly Team play dashboard data built from the persisted registry."""
    out: dict[str, Any] = {
        "ok": True, "stats": {}, "rivals": [], "chat_rooms": [], "elections": {"active": [], "history": []},
        "badges": [], "news": [], "bot_founded": [],
    }
    if not isinstance(block, dict) or not isinstance(block.get("teams"), dict):
        return out
    rmap = _racer_map(racers)
    teams = sorted((t for t in block["teams"].values() if isinstance(t, dict)), key=lambda t: _int(t.get("id"), 0))
    team_by_id = {str(t["id"]): t for t in teams}
    # Chat rooms (one per team, even before the first message).
    chat = block.get("chat") if isinstance(block.get("chat"), dict) else {}
    rooms = chat.get("rooms") if isinstance(chat.get("rooms"), dict) else {}
    chat_total = 0
    for t in teams:
        tid = str(t["id"])
        room = rooms.get(tid) if isinstance(rooms.get(tid), dict) else {}
        members = t.get("members") or {}
        msgs = []
        for m in (room.get("messages") or [])[-30:]:
            if not isinstance(m, dict):
                continue
            role = _int(m.get("role"), ROLE_MEMBER)
            aid = str(m.get("aid") or "")
            name = str(m.get("name") or "")
            if m.get("kind") == "bot" and aid in rmap and rmap[aid].get("name"):
                name = str(rmap[aid]["name"])
            msgs.append({"id": _int(m.get("id"), 0), "at": _float(m.get("at"), 0.0), "aid": aid,
                         "name": name, "kind": str(m.get("kind") or "human"),
                         "role": role, "role_label": ROLE_LABELS.get(role, "Member"),
                         "text": str(m.get("text") or "")})
        total = max(len(room.get("messages") or []), _int(room.get("total"), 0))
        chat_total += total
        out["chat_rooms"].append({
            "team_id": int(t["id"]), "team_name": str(t["name"]), "color": str(t.get("bg") or DEFAULT_TEAM_COLOR),
            "member_count": len(members), "message_count": total, "messages": msgs,
        })
    # Active elections and history.
    elections = block.get("elections") if isinstance(block.get("elections"), dict) else {}
    active = elections.get("active") if isinstance(elections.get("active"), dict) else {}
    active_views: list[dict[str, Any]] = []
    for key, e in active.items():
        if not isinstance(e, dict):
            continue
        team = team_by_id.get(str(_int(e.get("team_id", key), 0)))
        if team is None:
            continue
        members = team.get("members") or {}
        votes = e.get("votes") if isinstance(e.get("votes"), dict) else {}
        counts: dict[str, int] = {c: 0 for c in (e.get("candidates") or []) if c in members}
        for voter, cand in votes.items():
            if voter in members and cand in counts:
                counts[cand] += 1
        candidates = [{"aid": c, "name": _display_name(members.get(c), rmap),
                       "role": _int((members.get(c) or {}).get("tr"), ROLE_MEMBER),
                       "role_label": ROLE_LABELS.get(_int((members.get(c) or {}).get("tr"), ROLE_MEMBER), "Member"),
                       "votes": counts[c]} for c in counts]
        candidates.sort(key=lambda c: (-c["votes"], c["name"].lower(), c["aid"]))
        starter = members.get(str(e.get("started_by") or ""))
        closes_at = _float(e.get("closes_at"), 0.0)
        active_views.append({
            "id": _int(e.get("id"), 0), "team_id": int(team["id"]), "team_name": str(team["name"]),
            "team_color": str(team.get("bg") or DEFAULT_TEAM_COLOR),
            "started_at": _float(e.get("started_at"), 0.0), "closes_at": closes_at,
            "closes_in": max(0, int(round(closes_at - float(now)))) if closes_at > 0 else 0,
            "started_by": str(e.get("started_by") or ""), "started_by_name": _display_name(starter, rmap),
            "candidates": candidates, "votes_cast": sum(counts.values()), "eligible": len(members),
        })
    active_views.sort(key=lambda e: (e["closes_at"], e["id"]))
    history = [dict(h) for h in (elections.get("history") or []) if isinstance(h, dict)][-15:]
    history.reverse()
    out["elections"] = {"active": active_views, "history": history}
    # Team Rivals races, newest first.
    rivals = block.get("rivals") if isinstance(block.get("rivals"), dict) else {}
    races = [dict(r) for r in (rivals.get("races") or []) if isinstance(r, dict)]
    out["rivals"] = list(reversed(races[-12:]))
    # Badge/trophy rollup.
    badge_map: dict[str, dict[str, Any]] = {}
    for t in teams:
        for b in (t.get("badges") or []):
            if not isinstance(b, dict):
                continue
            key = str(b.get("key") or ("badge_%s" % _int(b.get("i"), 0)))
            entry = badge_map.setdefault(key, {
                "key": key, "i": _int(b.get("i"), 0), "name": str(b.get("name") or key),
                "desc": str(b.get("desc") or ""), "kind": str(b.get("kind") or "badge"),
                "count": 0, "teams": [],
            })
            entry["count"] += max(1, _int(b.get("n"), 1))
            entry["teams"].append({"id": int(t["id"]), "name": str(t["name"]),
                                   "count": max(1, _int(b.get("n"), 1))})
    badges = sorted(badge_map.values(), key=lambda b: (0 if b["kind"] == "trophy" else 1, -b["count"], b["name"]))
    out["badges"] = badges
    news = [dict(n) for n in (block.get("news") or []) if isinstance(n, dict)][-30:]
    news.reverse()
    out["news"] = news
    bot_teams = [{"id": int(t["id"]), "name": str(t["name"]), "color": str(t.get("bg") or DEFAULT_TEAM_COLOR),
                  "founded_cycle": _int(t.get("founded_cycle"), 0),
                  "founded_at": _float(t.get("created_at"), 0.0),
                  "members": len(t.get("members") or {})}
                 for t in teams if str(t.get("origin")) == "bot"]
    out["bot_founded"] = bot_teams
    badge_count = sum(e["count"] for e in badges if e["kind"] != "trophy")
    trophy_count = sum(e["count"] for e in badges if e["kind"] == "trophy")
    out["stats"] = {
        "teams_total": len(teams),
        "bot_founded_teams": len(bot_teams),
        "rivals_races": max(len(races), _int(rivals.get("total_races"), len(races))),
        "rivals_recorded": len(races),
        "rivals_matches": sum(len(r.get("matches") or []) for r in races),
        "chat_rooms": len(teams),
        "chat_messages": chat_total,
        "active_elections": len(active_views),
        "elections_held": len(history),
        "elections_total": len(history) + len(active_views),
        "badges_awarded": badge_count,
        "trophies_awarded": trophy_count,
        "badge_kinds": len(badges),
        "custom_avatars": sum(1 for t in teams if t.get("avatar_custom")),
    }
    return out


# --- team avatar uploads ------------------------------------------------------

def avatar_upload_allowed(block: dict[str, Any], tid: Any, actor: Any) -> int:
    """Check whether an account may upload this team's crest. Codes: 1 yes, -1 not leader, 0 team missing."""
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return 0
    member = team["members"].get(str(actor))
    if member is None or _int(member.get("tr"), 0) != ROLE_LEADER:
        return -1
    return 1


def validate_avatar_image(data: Any) -> tuple[int, str]:
    """Validate a JPEG team avatar: max 1 MB. Codes: 1 ok, -1 not a JPEG, -2 too large."""
    if not isinstance(data, (bytes, bytearray)):
        return -1, "image data required"
    raw = bytes(data)
    if len(raw) > AVATAR_MAX_BYTES:
        return -2, "image larger than 1 MB"
    if len(raw) < 4 or raw[:3] != b"\xff\xd8\xff" or b"\xff\xd9" not in raw[-64:]:
        return -1, "JPG format required"
    return 1, "ok"


def mark_avatar_uploaded(block: dict[str, Any], tid: Any, actor: Any, now: float = 0.0) -> tuple[int, dict[str, Any]]:
    """Record a stored custom team avatar. Codes: 1 ok, 0 not allowed, -1 team missing."""
    team = (block.get("teams") or {}).get(str(_int(tid, 0)))
    if team is None:
        return -1, {}
    allowed = avatar_upload_allowed(block, tid, actor)
    if allowed != 1:
        return 0, {}
    nf = float(now) if now else time.time()
    team["avatar_custom"] = True
    team["avatar_updated_at"] = nf
    award_badge(team, "custom_crest", nf)
    add_news(block, "badge", "%s uploaded a custom team avatar." % team["name"], nf, team["id"])
    return 1, {"tid": int(team["id"]), "avatar_updated_at": nf, "avatar_custom": True}
