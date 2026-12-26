"""In-game Viewer -> Racers search XML for the Nitto 1320 Legends mock (Milestone 28).

The stock client's Viewer window (classes.Viewer) opens on a search screen and calls:

* ``racersearch`` with ``st=<search text>&pn=<page>`` -> callback parses root
  attributes ``c`` (total matches) and ``p`` (current page), and one child per
  racer carrying ``i`` (racer id) and ``u`` (racer name).  The client assumes 20
  results per page (``totalSearchPages = Math.ceil(c / 20)``).
* ``racersearchnopage`` with ``st=<search text>`` -> same child nodes (``i``/``u``)
  without paging, used by the shared racer search dropdown.
* ``getuser`` with ``tid=<racer id>`` -> ``<user><row .../></user>`` used by the
  Viewer profile header; fields read by Viewer.initUser are ``i``, ``u``, ``sc``,
  ``ti``, ``tn``, ``w``, ``l`` and ``bg``.  Milestone 29 adds one location badge
  child node (``<b i="<badge id>" n="1" v="1"/>``) derived from the row's ``lid``.
* ``getuserremarks`` and ``getbuddies`` -> empty valid XML so opening a racer
  profile does not error when the mock has no remarks/buddies.
* ``teamsearch`` -> ``<teams c p><t i n/>...</teams>`` (Milestone 31): the
  simulated in-game teams, 20 per page (see ``mock/teamxml.py``); racer rows
  carry ``ti``/``tn`` so Viewer profiles show and link the racer's team.

Rows come from live local mock state only: the 39 simulated players from the
player-sim service (all of them, tournament ladder and extra Rivals regulars) and
real local accounts from STORE.accounts.  Search is a case-insensitive substring
match on the racer name; an empty search lists everyone sorted by name (invented
mock behaviour - the original server search rules are not archived).
"""
from __future__ import annotations

from typing import Any

PAGE_SIZE = 20
DROPDOWN_LIMIT = 20

# Location badges: original client badges.swf has the red/gold/blue/green rosette
# icons as badge IDs 6/7/8/9 (matching the official guide's neighborhood icon colours:
# Toreno red, Newburge gold, Creekside blue, Vista Heights green). The shipped
# badges.swf has no fifth rosette for Diamond Point; the dev cache's unused badge 5
# bitmap is patched with the official white/silver Diamond Point icon (see
# viewer.LOCATION_BADGES and MILESTONES.md Milestone 29).
LOCATION_BADGES: dict[int, dict[str, Any]] = {
    100: {"id": 6, "name": "Toreno", "desc": "Location badge: Toreno"},
    200: {"id": 7, "name": "Newburge", "desc": "Location badge: Newburge"},
    300: {"id": 8, "name": "Creekside", "desc": "Location badge: Creekside"},
    400: {"id": 9, "name": "Vista Heights", "desc": "Location badge: Vista Heights"},
    500: {"id": 5, "name": "Diamond Point", "desc": "Location badge: Diamond Point"},
}


def location_badge(lid: Any) -> dict[str, Any] | None:
    try:
        return LOCATION_BADGES.get(int(lid))
    except (TypeError, ValueError):
        return None


def location_badges_inner() -> str:
    """Login ``badges`` fixture entries so the client can show badge alt text."""
    return "".join(
        f"<b i='{LOCATION_BADGES[lid]['id']}' n='{LOCATION_BADGES[lid]['name']}' "
        f"d='{LOCATION_BADGES[lid]['desc']}'/>"
        for lid in sorted(LOCATION_BADGES, key=lambda k: int(LOCATION_BADGES[k]["id"]))
    )


def xml_escape(value: Any) -> str:
    text = str(value if value is not None else "")
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def build_directory(sim_players: list[dict[str, Any]] | None,
                    human_players: list[dict[str, Any]] | None = None,
                    teams: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Merge simulated players and local accounts into Viewer entries.

    ``teams`` (Milestone 31) are the simulator's team views: each member gets the
    team id/name so Viewer profiles show the team crest and link to its page.
    """
    team_of: dict[str, tuple[int, str]] = {}
    for t in teams or []:
        if not isinstance(t, dict):
            continue
        tid = _int(t.get("id", 0), 0)
        if not tid:
            continue
        for m in t.get("members") or []:
            if isinstance(m, dict) and str(m.get("i", "")).strip():
                team_of[str(m.get("i")).strip()] = (tid, str(t.get("name") or ""))
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in sim_players or []:
        if not isinstance(p, dict) or p.get("id") is None:
            continue
        rid = _int(p.get("id"), 0)
        if not rid:
            continue
        key = str(rid)
        if key in seen:
            continue
        seen.add(key)
        ti = _int(p.get("team_id", p.get("ti", 0)), 0)
        tn = str(p.get("team_name", p.get("tn", "")) or "")
        if key in team_of:
            ti, tn = team_of[key]
        out.append({
            "id": key, "name": str(p.get("name") or f"Racer {rid}"), "kind": "sim",
            "sc": _int(p.get("sc", 0)), "lid": _int(p.get("location_id", 100), 100) or 100,
            "w": max(0, _int(p.get("wins", 0))), "l": max(0, _int(p.get("losses", 0))),
            # Milestone 53: simulated players are members by default (old callers
            # without the flag still get True); human accounts keep their own flag.
            "member": True if p.get("member") is None else bool(p.get("member")),
            "bg": "000000", "ti": ti, "tn": tn,
        })
    for h in human_players or []:
        if not isinstance(h, dict):
            continue
        hid = str(h.get("id", "")).strip()
        if not hid or hid in seen:
            continue
        seen.add(hid)
        ti = _int(h.get("ti", h.get("team_id", 0)), 0)
        tn = str(h.get("tn", h.get("team_name", "")) or "")
        if hid in team_of:
            ti, tn = team_of[hid]
        out.append({
            "id": hid, "name": str(h.get("name") or hid), "kind": "human",
            "sc": _int(h.get("sc", 0)), "lid": _int(h.get("lid", 100), 100) or 100,
            # Local mock accounts track W/L in GameState.wins/losses (Rivals races +
            # 24/7 tournament rounds); old saves default to 0-0.
            "w": max(0, _int(h.get("wins", 0))), "l": max(0, _int(h.get("losses", 0))),
            "member": bool(h.get("member", False)),
            "bg": "000000", "ti": ti, "tn": tn,
        })
    out.sort(key=lambda e: (e["name"].lower(), _int(e["id"], 0), e["kind"]))
    return out


def search(entries: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    q = str(query or "").strip().lower()
    if not q:
        return list(entries)
    return [e for e in entries if q in e["name"].lower()]


def racer_search_xml(entries: list[dict[str, Any]], query: str = "", page: Any = 1,
                     page_size: int = PAGE_SIZE) -> str:
    matches = search(entries, query)
    total = len(matches)
    pages = max(1, (total + page_size - 1) // page_size) if total else 1
    p = max(1, _int(page, 1))
    if p > pages:
        p = pages
    start = (p - 1) * page_size
    chunk = matches[start:start + page_size]
    rows = "".join(f'<r i="{xml_escape(e["id"])}" u="{xml_escape(e["name"])}"/>' for e in chunk)
    return f'<racers c="{total}" p="{p}">{rows}</racers>'


def racer_search_nopage_xml(entries: list[dict[str, Any]], query: str = "",
                            limit: int = DROPDOWN_LIMIT) -> str:
    matches = search(entries, query)
    rows = "".join(f'<r i="{xml_escape(e["id"])}" u="{xml_escape(e["name"])}"/>'
                   for e in matches[:max(0, int(limit))])
    return f'<racers c="{len(matches)}">{rows}</racers>'


def team_search_xml(teams: list[dict[str, Any]] | None, query: str = "",
                    page: Any = 1, page_size: int = PAGE_SIZE) -> str:
    """Viewer -> Teams search (Milestone 31): substring match on team name, 20 per page."""
    q = str(query or "").strip().lower()
    rows = [t for t in (teams or []) if isinstance(t, dict) and (not q or q in str(t.get("name", "")).lower())]
    rows.sort(key=lambda t: (str(t.get("name", "")).lower(), _int(t.get("id", 0), 0)))
    total = len(rows)
    pages = max(1, (total + page_size - 1) // page_size) if total else 1
    p = max(1, min(_int(page, 1), pages))
    start = (p - 1) * page_size
    chunk = rows[start:start + page_size]
    body = "".join(f'<t i="{_int(t.get("id", 0), 0)}" n="{xml_escape(t.get("name", ""))}"/>' for t in chunk)
    return f'<teams c="{total}" p="{p}">{body}</teams>'


def user_xml(entry: dict[str, Any]) -> str:
    lid = _int(entry.get("lid", 100), 100) or 100
    a = {
        "i": xml_escape(entry.get("id", "")), "u": xml_escape(entry.get("name", "")),
        "sc": _int(entry.get("sc", 0)), "lid": lid,
        "w": _int(entry.get("w", 0)), "l": _int(entry.get("l", 0)), "bg": entry.get("bg") or "000000",
        "mb": 1 if entry.get("member") else 0, "ti": _int(entry.get("ti", 0)), "tn": xml_escape(entry.get("tn", "")),
        "vip": 0, "r": 0, "act": 0, "t": 0,
    }
    attrs = " ".join(f'{k}="{v}"' for k, v in a.items())
    # UserInfo.showBadges reads <b i="badge id" n="count" v="1"/> children of this row.
    badge = None if entry.get("no_badge") else location_badge(lid)
    inner = f'<b i="{int(badge["id"])}" n="1" v="1"/>' if badge else ""
    return f"<user><row {attrs}>{inner}</row></user>"


def unknown_user_xml(tid: Any) -> str:
    return user_xml({"id": str(tid or "0"), "name": "Unknown Racer", "sc": 0, "lid": 100,
                     "w": -1, "l": 0, "bg": "000000", "no_badge": True})


def empty_remarks_xml() -> str:
    return "<remarks></remarks>"


def empty_buddies_xml() -> str:
    return "<buddies></buddies>"
