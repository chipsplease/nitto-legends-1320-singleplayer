"""In-game Leaderboard XML builders for the Nitto 1320 Legends mock (Milestone 26).

Reconstructed from the client only (no original server files exist):
``devclient/cache/misc/lb.swf`` (leaderboard window) and the leaderboard sprites
in ``out/1003_ui_as`` call two HTTP actions and parse the returned XML:

* ``getleaderboardmenu`` -> ``d`` is an XML menu whose root element carries
  ``tc`` (row cap) and ``ttc`` (top-position count). Each menu is a child element
  with an ``id`` attribute matching its role - ``id="racerCategoriesMenu"``,
  ``id="teamCategoriesMenu"``, ``id="periodMenu"``, ``id="periodMenu2"`` (children
  ``p`` with ``n`` label, ``t`` period type, ``c`` period number) and
  ``id="carMenu"`` (children ``c`` with ``n`` label, ``cid`` car id; 0 = all cars) -
  because the client reads them through Flash's built-in ``XML.idMap`` index
  (``menuXML.idMap.racerCategoriesMenu`` etc.), which is keyed by ``id`` attributes.
* ``getleaderboard`` with ``n`` report, ``t`` period type, ``p`` period number,
  ``cid`` car filter and ``b`` team-fastest bracket flag -> ``d`` is XML whose
  root has ``id`` equal to the report id. The client parses each report:
    - ``sc``: ``<rows><r i n tf sc/>...</rows>`` (Street Credit total)
    - ``ba``: ``<rows><r i n tf nw nc lid/>...</rows>`` (net wealth, car count, home id)
    - ``ks``: ``<g t="b">...</g><g t="h"><r i n tf s/>...</g>`` (bracket group MUST
      be first, head-to-head second; the client picks them by index)
    - ``fc``: ``<g e="n">...</g><g e="t">...</g><g e="s">...</g>`` with rows
      ``<r i n tf et c ac/>`` (engine groups n/t/s; ET, car model id, account car id)
    - team boards (Milestone 31): ``tsc`` ``<rows><r i n sc/>``, ``tba``
      ``<r i n f/>`` (funds + members' net wealth, mock placeholder), ``tft``
      three empty groups (team races not simulated), ``ta`` ``<r i n m/>``,
      ``tmb`` ``<r i n b/>``, ``ttw`` ``<r i n b/>``.  Before M31 these were
      valid empty structures; the shapes in ``_empty_content`` remain the
      non-Overall period/empty fallbacks.

All ranking values come from real mock state: simulated players (SC, wallet,
cars, home, best recorded ET or current build ET, best bot-race win streak) and
real local accounts (SC, money, owned cars, home). Net wealth, the KOTH streak
mapping and the single "Overall" period are mock placeholders, labelled in the
docs. Everything here is mock data, not recovered original server values.
"""
from __future__ import annotations

from typing import Any

TOP_COUNT = 50
TOP_TOP_COUNT = 3
CAR_VALUE_RATE = 0.6          # same mock 60% cash car value rate the mock sell formula uses
PERIOD_OPTIONS: tuple[tuple[str, str, int], ...] = (("Overall", "All", 0),)
REPORTS = ("sc", "ba", "ks", "fc", "tsc", "tba", "tft", "ta", "tmb", "ttw")
RACER_CATEGORIES = (
    "Top Racers Based on Street Credit",
    "Top Ballers Based on Net Wealth",
    "Top King of the Hill Streaks",
    "Fastest Cars",
)
TEAM_CATEGORIES = (
    "Top Teams Based on Street Credit",
    "Top Teams Based on Wealth Gain",
    "Fastest Teams",
    "Biggest Teams",
    "Most Badges",
    "Total Wins",
)
TEAM_REPORTS = ("tsc", "tba", "tft", "ta", "tmb", "ttw")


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


def xml_escape(value: Any) -> str:
    """Escape an XML attribute value, including apostrophes (keeps Lingo single-quote replies safe)."""
    text = str(value if value is not None else "")
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def engine_code(system: Any = None, name: Any = "") -> str:
    """Client engine-group code: n = NA, t = Turbo, s = Supercharger."""
    s = _int(system, 0)
    if s in (1, 2, 3):
        return {1: "n", 2: "t", 3: "s"}[s]
    low = str(name or "").lower()
    if "turbo" in low:
        return "t"
    if "super" in low or "blower" in low:
        return "s"
    return "n"


def _home_values(locations: list[dict[str, Any]] | None) -> dict[int, int]:
    out: dict[int, int] = {}
    for loc in locations or []:
        if not isinstance(loc, dict):
            continue
        lid = _int(loc.get("id", loc.get("lid", 0)))
        if lid:
            out[lid] = max(0, _int(loc.get("move_fee_cash", 0)))
    return out


def _normalise_sim_racers(sim_racers: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Read either dashboard racer views or raw /players racer dicts."""
    out: list[dict[str, Any]] = []
    for r in sim_racers or []:
        if not isinstance(r, dict) or r.get("id") is None:
            continue
        rid = _int(r.get("id"), 0)
        if not rid:
            continue
        car = r.get("car") if isinstance(r.get("car"), dict) else {}
        timing = r.get("timing") if isinstance(r.get("timing"), dict) else {}
        et: float | None = None
        for cand in (timing.get("best_et"), car.get("et"), r.get("et")):
            if cand is None:
                continue
            val = _float(cand, 0.0)
            if val > 0:
                et = round(val, 3)
                break
        system = car.get("system", r.get("car_system", 1))
        sys_name = car.get("system_name", r.get("car_system_name", ""))
        out.append({
            "kind": "sim", "id": str(rid), "sort_id": rid,
            "name": str(r.get("name") or f"Racer {rid}"),
            "sc": _int(r.get("sc", 0)),
            "money": max(0, _int(r.get("wallet", 0))),
            "cars_owned": max(1, _int(r.get("cars_owned", 1), 1)),
            "lid": _int(r.get("location_id", 100), 100) or 100,
            "model": _int(r.get("model", 0)),
            "model_name": str(r.get("model_name") or ""),
            "et": et, "engine": engine_code(system, sys_name), "acid": 0,
            "best_streak": max(0, _int(r.get("best_win_streak", 0))),
            # Milestone 49: best streak of consecutive bracket dial-in wins (reset by any loss).
            "best_bracket_streak": max(0, _int(r.get("best_bracket_win_streak", 0))),
        })
    return out


def build_boards(sim_racers: list[dict[str, Any]] | None,
                 human_players: list[dict[str, Any]] | None,
                 models_by_id: dict[int, dict[str, Any]] | None,
                 bot_car_price: int = 4500,
                 locations: list[dict[str, Any]] | None = None,
                 teams: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Build sorted leaderboard rows from simulated players, real local accounts and teams.

    ``human_players`` items: {id, name, sc, money, car_models [model ids], lid}.
    ``teams`` (Milestone 31) are simulated in-game team views from the sim registry.
    Returns {"sc": [...], "ba": [...], "ks_h": [...], "fc": [...], "teams": [...], ...}.
    """
    models = models_by_id or {}
    homes = _home_values(locations)

    def car_cash(model_id: int) -> int:
        model = models.get(_int(model_id)) or {}
        return max(0, _int(model.get("cash", 0)))

    def model_name(model_id: int, fallback: str = "") -> str:
        model = models.get(_int(model_id)) or {}
        return str(model.get("name") or fallback or f"Car {model_id}")

    bots = _normalise_sim_racers(sim_racers)
    humans: list[dict[str, Any]] = []
    for h in human_players or []:
        if not isinstance(h, dict):
            continue
        hid = str(h.get("id", "")).strip()
        if not hid:
            continue
        car_models = [_int(m) for m in (h.get("car_models") or []) if _int(m) > 0]
        humans.append({
            "kind": "human", "id": hid, "sort_id": _int(hid, 0),
            "name": str(h.get("name") or hid), "sc": _int(h.get("sc", 0)),
            "money": max(0, _int(h.get("money", 0))), "cars_owned": len(car_models),
            "car_models": car_models, "lid": _int(h.get("lid", 100), 100) or 100,
            "et": None, "engine": "", "acid": 0, "best_streak": 0, "best_bracket_streak": 0,
        })

    def car_value(entry: dict[str, Any]) -> int:
        if entry["kind"] == "sim":
            total = car_cash(entry.get("model", 0))
            extra = max(0, entry["cars_owned"] - 1)
            total += extra * max(0, _int(bot_car_price, 4500))
        else:
            total = sum(car_cash(mid) for mid in entry.get("car_models") or [])
        return int(round(total * CAR_VALUE_RATE))

    for entry in bots + humans:
        entry["car_value"] = car_value(entry)
        entry["home_value"] = max(0, _int(homes.get(entry["lid"], 0)))
        entry["net_wealth"] = int(entry["money"] + entry["car_value"] + entry["home_value"])

    def sort_key(entry: dict[str, Any]) -> tuple:
        return (entry["name"].lower(), entry["sort_id"], entry["kind"])

    def mark_top(rows: list[dict[str, Any]], value_key: str) -> None:
        if not rows:
            return
        top = rows[0][value_key]
        for row in rows:
            row["tf"] = "1" if row[value_key] == top else "0"

    # Top Racers Based on Street Credit (copies so tf/rank are independent per board)
    sc_rows = sorted((dict(e) for e in bots + humans), key=lambda e: (-e["sc"], *sort_key(e)))
    for rank, row in enumerate(sc_rows, start=1):
        row["rank"] = rank
    mark_top(sc_rows, "sc")

    # Top Ballers Based on Net Wealth (mock formula: cash + 60% car cash value + home move fee)
    ba_rows = sorted((dict(e) for e in bots + humans), key=lambda e: (-e["net_wealth"], -e["cars_owned"], *sort_key(e)))
    for rank, row in enumerate(ba_rows, start=1):
        row["rank"] = rank
    mark_top(ba_rows, "net_wealth")

    # Top King of the Hill Streaks: mock H2H = best bot-vs-bot Rivals win streak
    # (heads-up and bracket together); Bracket (Milestone 49) = best consecutive
    # bracket dial-in win streak, reset by any loss.
    ks_h = [dict(e) for e in bots if e["best_streak"] > 0]
    ks_h.sort(key=lambda e: (-e["best_streak"], *sort_key(e)))
    for rank, row in enumerate(ks_h, start=1):
        row["rank"] = rank
    mark_top(ks_h, "best_streak")
    ks_b = [dict(e) for e in bots if e["best_bracket_streak"] > 0]
    ks_b.sort(key=lambda e: (-e["best_bracket_streak"], *sort_key(e)))
    for rank, row in enumerate(ks_b, start=1):
        row["rank"] = rank
    mark_top(ks_b, "best_bracket_streak")

    # Fastest Cars: best recorded ET slip if present, otherwise current build ET.
    fc_rows = [dict(e) for e in bots if e["et"] is not None]
    fc_rows.sort(key=lambda e: (e["et"], *sort_key(e)))
    if fc_rows:
        best_et = fc_rows[0]["et"]
        for rank, row in enumerate(fc_rows, start=1):
            row["rank"] = rank
            row["tf"] = "1" if abs(row["et"] - best_et) <= 0.0005 else "0"

    # Car filter menu: All Cars plus every model owned by any leaderboard participant.
    model_names: dict[int, str] = {}
    for entry in bots:
        if entry["model"] > 0:
            model_names.setdefault(entry["model"], model_name(entry["model"], entry["model_name"]))
    for entry in humans:
        for mid in entry.get("car_models") or []:
            if mid > 0:
                model_names.setdefault(mid, model_name(mid))
    car_models = sorted(model_names.items(), key=lambda kv: (kv[1].lower(), kv[0]))

    # Milestone 31: in-game team boards.  SC = live sum of member SC; wealth = team
    # funds + members' net wealth (mock placeholder for the original "Wealth Gain",
    # no historical snapshots exist); badges = team badge count; wins = team race
    # wins from the registry (Team Rivals racing is not simulated, so 0 for now).
    by_id: dict[str, dict[str, Any]] = {str(e["id"]): e for e in bots + humans}
    team_rows: list[dict[str, Any]] = []
    for t in teams or []:
        if not isinstance(t, dict):
            continue
        tmembers = [m for m in (t.get("members") or []) if isinstance(m, dict)]
        present = [by_id[str(m.get("i"))] for m in tmembers if str(m.get("i")) in by_id]
        sc_total = sum(int(e["sc"]) for e in present) if present else _int(t.get("sc", 0))
        wealth = max(0, _int(t.get("funds", 0))) + sum(int(e["net_wealth"]) for e in present)
        badges = _int(t.get("badge_count", len(t.get("badges") or [])), 0)
        team_rows.append({
            "id": str(_int(t.get("id", 0))), "name": str(t.get("name", "")),
            "sc": sc_total, "wealth": int(wealth), "funds": max(0, _int(t.get("funds", 0))),
            "members": len(tmembers), "badges": max(0, badges), "wins": max(0, _int(t.get("wins", 0))),
        })
    team_rows.sort(key=lambda e: (e["name"].lower(), _int(e["id"], 0)))
    return {
        "sc": sc_rows, "ba": ba_rows, "ks_h": ks_h, "ks_b": ks_b, "fc": fc_rows,
        "teams": team_rows,
        "car_models": car_models, "bots": len(bots), "humans": len(humans),
    }


def menu_xml(car_models: list[tuple[int, str]] | None = None, top_count: int = TOP_COUNT,
             top_top_count: int = TOP_TOP_COUNT) -> str:
    """XML for getleaderboardmenu (documents top caps, period menu and car menu)."""
    # The client reads tc/ttc from firstChild.attributes, then reaches each menu as
    # menuXML.idMap.<menu>.  Flash's XML.idMap is a built-in index of every element
    # that carries an ``id`` attribute, keyed by that id (the same mechanism the
    # login fixture uses with <login id="login"> etc.).  So the root is <lbm tc ttc>
    # and every menu element carries id="<menu name>"; lb.swf fills its Category and
    # Period dropdowns from racerCategoriesMenu/teamCategoriesMenu and
    # periodMenu/periodMenu2, and the racers frame 20 / teams frame 29 use carMenu /
    # periodMenu2.
    parts = [f'<lbm tc="{int(top_count)}" ttc="{int(top_top_count)}">']
    for menu_name, labels in (("racerCategoriesMenu", RACER_CATEGORIES), ("teamCategoriesMenu", TEAM_CATEGORIES)):
        parts.append(f'<{menu_name} id="{menu_name}">')
        for label in labels:
            parts.append(f'<c n="{xml_escape(label)}"/>')
        parts.append(f"</{menu_name}>")
    for menu_name in ("periodMenu", "periodMenu2"):
        parts.append(f'<{menu_name} id="{menu_name}">')
        for label, period_type, period_num in PERIOD_OPTIONS:
            parts.append(f'<p n="{xml_escape(label)}" t="{xml_escape(period_type)}" c="{int(period_num)}"/>')
        parts.append(f"</{menu_name}>")
    parts.append('<carMenu id="carMenu">')
    entries = [(0, "All Cars")] + [(int(cid), str(name)) for cid, name in (car_models or []) if int(cid) > 0]
    seen: set[int] = set()
    for cid, name in entries:
        if cid in seen:
            continue
        seen.add(cid)
        parts.append(f'<c n="{xml_escape(name)}" cid="{cid}"/>')
    parts.append("</carMenu></lbm>")
    return "".join(parts)


def _empty_content(report: str) -> str:
    if report == "ba":
        return '<lbm id="ba"><rows></rows></lbm>'
    if report == "fc":
        return '<lbm id="fc"><g e="n"></g><g e="t"></g><g e="s"></g></lbm>'
    if report == "ks":
        return '<lbm id="ks"><g t="b"></g><g t="h"></g></lbm>'
    if report == "tsc":
        return '<lbm id="tsc"><rows></rows></lbm>'
    if report == "tba":
        return '<lbm id="tba"><rows></rows></lbm>'
    if report == "tft":
        return '<lbm id="tft"><rows><g></g><g></g><g></g></rows></lbm>'
    if report in ("ta", "tmb", "ttw"):
        return f'<lbm id="{report}"><rows></rows></lbm>'
    return '<lbm id="sc"><rows></rows></lbm>'


def content_xml(boards: dict[str, Any], report: Any, period_type: Any = "All",
                period_num: Any = 0, car_id: Any = 0, bracket_flag: Any = 0) -> str:
    """XML for getleaderboard for the requested report, period and car filter."""
    rep = str(report or "").strip().lower()
    if rep not in REPORTS:
        rep = "sc"
    # Only the Overall period is implemented honestly (no historical snapshots exist).
    period = str(period_type or "").strip().lower()
    if rep in ("sc", "ba", "ks", "fc") and period not in ("", "all"):
        return _empty_content(rep)
    if rep in TEAM_REPORTS:
        # Milestone 31: real simulated teams on the team boards.  Only the Overall
        # period is implemented (no historical snapshots), and the Fastest Teams
        # board stays empty because Team Rivals races are not simulated yet.
        if period not in ("", "all"):
            return _empty_content(rep)
        if rep == "tft":
            return _empty_content(rep)
        key, attr = {"tsc": ("sc", "sc"), "tba": ("wealth", "f"), "ta": ("members", "m"),
                     "tmb": ("badges", "b"), "ttw": ("wins", "b")}[rep]
        rows = sorted((boards.get("teams") or []),
                      key=lambda e: (-_int(e.get(key, 0)), e["name"].lower(), _int(e["id"], 0)))
        parts = [f'<lbm id="{rep}"><rows>']
        for e in rows:
            parts.append(f'<r i="{xml_escape(e["id"])}" n="{xml_escape(e["name"])}" {attr}="{_int(e.get(key, 0))}"/>')
        parts.append("</rows></lbm>")
        return "".join(parts)
    if rep == "sc":
        rows = boards.get("sc") or []
        parts = ['<lbm id="sc"><rows>']
        for e in rows:
            parts.append(f'<r i="{xml_escape(e["id"])}" n="{xml_escape(e["name"])}" tf="{e.get("tf", "0")}" sc="{int(e["sc"])}"/>')
        parts.append("</rows></lbm>")
        return "".join(parts)
    if rep == "ba":
        rows = boards.get("ba") or []
        parts = ['<lbm id="ba"><rows>']
        for e in rows:
            parts.append(f'<r i="{xml_escape(e["id"])}" n="{xml_escape(e["name"])}" tf="{e.get("tf", "0")}" '
                         f'nw="{int(e["net_wealth"])}" nc="{int(e["cars_owned"])}" lid="{int(e["lid"])}"/>')
        parts.append("</rows></lbm>")
        return "".join(parts)
    if rep == "ks":
        parts = ['<lbm id="ks"><g t="b">']
        for e in boards.get("ks_b") or []:
            parts.append(f'<r i="{xml_escape(e["id"])}" n="{xml_escape(e["name"])}" tf="{e.get("tf", "0")}" s="{int(e["best_bracket_streak"])}"/>')
        parts.append('</g><g t="h">')
        for e in boards.get("ks_h") or []:
            parts.append(f'<r i="{xml_escape(e["id"])}" n="{xml_escape(e["name"])}" tf="{e.get("tf", "0")}" s="{int(e["best_streak"])}"/>')
        parts.append("</g></lbm>")
        return "".join(parts)
    # fc: Fastest Cars, optional car filter (cid 0 = all cars).
    cid_filter = _int(car_id, 0)
    rows = [e for e in (boards.get("fc") or []) if cid_filter <= 0 or _int(e.get("model")) == cid_filter]
    grouped: dict[str, list[dict[str, Any]]] = {"n": [], "t": [], "s": []}
    for e in rows:
        grouped.setdefault(e.get("engine", "n"), []).append(e)
    parts = ['<lbm id="fc">']
    for code in ("n", "t", "s"):
        parts.append(f'<g e="{code}">')
        for e in grouped.get(code, []):
            parts.append(f'<r i="{xml_escape(e["id"])}" n="{xml_escape(e["name"])}" tf="{e.get("tf", "0")}" '
                         f'et="{_float(e["et"]):.3f}" c="{int(e.get("model", 0))}" ac="{int(e.get("acid", 0))}"/>')
        parts.append("</g>")
    parts.append("</lbm>")
    return "".join(parts)
