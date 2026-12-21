"""XML builders for the in-game team feature (Milestone 31, mock data).

The stock client parses these replies in ``SectionTeamHQ``, ``HomeTeamStatus``,
``Viewer`` and the team boards of ``lb.swf``.  Shapes were read from the
decompiled ActionScript:

* ``getteaminfo`` -> ``<teams><t i n sc tf bg lc de tw tl><tm .../>...<b .../>...</t></teams>``
  (Team HQ + Viewer team profile + Leaderboard top team card).
* ``teaminfo`` -> ``<teams><t i n/>...</teams>`` (name lookup for Rivals/chat).
* ``getallmyapps`` -> ``<apps><a ti tn sc s n/>...</apps>`` (Home -> Team Status).
* ``getallteamapps`` -> ``<apps><a i u sc et s n/>...</apps>`` (Team HQ -> Applications).
* ``teamtrans`` -> ``<trans><rows><r d t u a/>...</rows></trans>`` (Team HQ -> Funds history).
* ``teamsearch`` -> ``<teams c p><t i n/>...</teams>`` (Viewer -> Teams).

All values are mock simulator state, not recovered original server data.
"""
from __future__ import annotations

import copy
from typing import Any, Iterable

TEAM_SEARCH_PAGE_SIZE = 20


def xml_escape(value: Any) -> str:
    text = str(value if value is not None else "")
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def _num(value: Any) -> str:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return "0"
    if f == int(f):
        return str(int(f))
    return ("%.2f" % f).rstrip("0").rstrip(".")


def _et(value: Any) -> str:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return "0"
    if f <= 0:
        return "0"
    return "%.3f" % f


def account_identities(accounts: Iterable[Any] | None) -> dict[str, dict[str, Any]]:
    """Map local account id -> {name, sc} so human team rows show live values."""
    out: dict[str, dict[str, Any]] = {}
    for st in accounts or []:
        if st is None:
            continue
        aid = str(getattr(st, "aid", "") or "").strip()
        if not aid:
            continue
        try:
            sc = max(0, int(getattr(st, "sc", 0) or 0))
        except (TypeError, ValueError):
            sc = 0
        out[aid] = {"name": str(getattr(st, "username", "") or aid), "sc": sc}
    return out


def apply_accounts(views: list[dict[str, Any]], accounts: Iterable[Any] | None) -> list[dict[str, Any]]:
    """Copy team views and override human member/applicant names and SC with live account values."""
    ids = account_identities(accounts)
    out: list[dict[str, Any]] = []
    for raw in views or []:
        if not isinstance(raw, dict):
            continue
        team = copy.deepcopy(raw)
        members = team.get("members") if isinstance(team.get("members"), list) else []
        for m in members:
            if not isinstance(m, dict):
                continue
            if m.get("kind") == "human" and str(m.get("i")) in ids:
                info = ids[str(m.get("i"))]
                m["n"] = info["name"]
                m["sc"] = info["sc"]
                m["et"] = 0.0
        for a in team.get("applications") or []:
            if isinstance(a, dict) and a.get("kind") == "human" and str(a.get("aid")) in ids:
                info = ids[str(a.get("aid"))]
                a["n"] = info["name"]
                a["sc"] = info["sc"]
                a["et"] = 0.0
        team["sc"] = sum(max(0, int(m.get("sc", 0) or 0)) for m in members if isinstance(m, dict))
        out.append(team)
    return out


def team_info_xml(team: dict[str, Any] | None) -> str:
    if not isinstance(team, dict):
        return "<teams></teams>"
    a = {
        "i": int(team.get("id", 0)), "n": xml_escape(team.get("name", "")),
        "sc": int(team.get("sc", 0) or 0), "tf": int(team.get("funds", 0) or 0),
        "bg": xml_escape(team.get("color") or "000000"),
        "lc": xml_escape(team.get("comment", "")),
        "de": xml_escape(team.get("created_date", "")),
        "tw": int(team.get("wins", 0) or 0), "tl": int(team.get("losses", 0) or 0),
    }
    attrs = " ".join(f'{k}="{v}"' for k, v in a.items())
    parts = [f"<teams><t {attrs}>"]
    for m in team.get("members") or []:
        if not isinstance(m, dict):
            continue
        parts.append(
            f'<tm i="{xml_escape(m.get("i", ""))}" un="{xml_escape(m.get("n", ""))}" '
            f'sc="{int(m.get("sc", 0) or 0)}" et="{_et(m.get("et", 0))}" '
            f'tr="{int(m.get("tr", 4) or 4)}" po="{_num(m.get("po", 0))}" '
            f'fu="{int(m.get("fu", 0) or 0)}" mbp="{int(m.get("mbp", -1))}"/>'
        )
    for b in team.get("badges") or []:
        if isinstance(b, dict):
            parts.append(f'<b i="{int(b.get("i", 0) or 0)}" n="{int(b.get("n", 1) or 1)}" v="{int(b.get("v", 1))}"/>')
    parts.append("</t></teams>")
    return "".join(parts)


def teams_list_xml(views: list[dict[str, Any]], tids: Iterable[Any] | None = None) -> str:
    """``teaminfo`` name lookup: every requested team that exists."""
    wanted = None
    if tids is not None:
        wanted = {str(t).strip() for t in tids if str(t).strip()}
    rows = []
    for t in views or []:
        if not isinstance(t, dict):
            continue
        tid = str(t.get("id"))
        if wanted is not None and tid not in wanted:
            continue
        rows.append(f'<t i="{xml_escape(tid)}" n="{xml_escape(t.get("name", ""))}"/>')
    return "<teams>" + "".join(rows) + "</teams>"


def team_search_xml(views: list[dict[str, Any]], query: str = "", page: Any = 1,
                    page_size: int = TEAM_SEARCH_PAGE_SIZE) -> str:
    """Viewer -> Teams search: case-insensitive substring on the team name, 20 per page."""
    q = str(query or "").strip().lower()
    teams = [t for t in (views or []) if isinstance(t, dict) and (not q or q in str(t.get("name", "")).lower())]
    teams.sort(key=lambda t: (str(t.get("name", "")).lower(), int(t.get("id", 0) or 0)))
    total = len(teams)
    pages = max(1, (total + page_size - 1) // page_size) if total else 1
    try:
        p = int(page)
    except (TypeError, ValueError):
        p = 1
    p = max(1, min(p, pages))
    start = (p - 1) * page_size
    chunk = teams[start:start + page_size]
    rows = "".join(f'<t i="{int(t["id"])}" n="{xml_escape(t.get("name", ""))}"/>' for t in chunk)
    return f'<teams c="{total}" p="{p}">{rows}</teams>'


def my_apps_xml(views: list[dict[str, Any]], aid: Any) -> str:
    """Outgoing applications of one account (Home -> Team Status)."""
    aid_s = str(aid)
    rows: list[str] = []
    for t in views or []:
        if not isinstance(t, dict):
            continue
        for app in t.get("applications") or []:
            if not isinstance(app, dict) or str(app.get("aid")) != aid_s:
                continue
            rows.append(
                f'<a ti="{int(t.get("id", 0))}" tn="{xml_escape(t.get("name", ""))}" '
                f'sc="{int(t.get("sc", 0) or 0)}" s="{xml_escape(app.get("s", "Pending"))}" '
                f'n="{xml_escape(app.get("c", ""))}"/>'
            )
    return "<apps>" + "".join(rows) + "</apps>"


def team_apps_xml(team: dict[str, Any] | None) -> str:
    """Applications received by a team (Team HQ -> Applications)."""
    if not isinstance(team, dict):
        return "<apps></apps>"
    rows: list[str] = []
    for app in team.get("applications") or []:
        if not isinstance(app, dict):
            continue
        rows.append(
            f'<a i="{xml_escape(app.get("aid", ""))}" u="{xml_escape(app.get("n", ""))}" '
            f'sc="{int(app.get("sc", 0) or 0)}" et="{_et(app.get("et", 0))}" '
            f's="{xml_escape(app.get("s", "Pending"))}" n="{xml_escape(app.get("c", ""))}"/>'
        )
    return "<apps>" + "".join(rows) + "</apps>"


def trans_xml(team: dict[str, Any] | None) -> str:
    """Team funds history (Team HQ -> Funds). Newest first.

    The stock client's frame 52 calls ``drawFunds(teamXML.firstChild.firstChild,
    transXML.firstChild.firstChild)`` and then iterates ``rxml.childNodes``, so the
    rows must sit inside a wrapper container (``<trans><rows><r .../></rows></trans>``),
    not directly under the root.
    """
    if not isinstance(team, dict):
        return "<trans><rows></rows></trans>"
    rows: list[str] = []
    for h in team.get("history") or []:
        if not isinstance(h, dict):
            continue
        rows.append(
            f'<r d="{xml_escape(h.get("d", ""))}" t="{int(h.get("t", 3) or 3)}" '
            f'u="{xml_escape(h.get("u", ""))}" a="{int(h.get("a", 0) or 0)}"/>'
        )
    return "<trans><rows>" + "".join(rows) + "</rows></trans>"
