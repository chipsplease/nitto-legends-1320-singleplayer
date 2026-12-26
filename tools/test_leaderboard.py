"""Offline checks for the in-game Leaderboard mock (Milestone 26).

Run:  python nitto1320/tools/test_leaderboard.py

Reconstructs the client's leaderboard XML contracts from misc/lb.swf and the
leaderboard sprites (no original server files exist), checks the pure ranking
builders, the propList replies from GameState and the player-sim dashboard bridge.
Uses temporary localhost servers only; never touches the live save or stack.
"""
from __future__ import annotations

import copy
import http.server
import json
import socketserver
import sys
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import leaderboard  # noqa: E402
import server  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def grab_d(reply: str) -> str:
    """Extract the Lingo string value of the propList "d" key (single- or double-quoted)."""
    marker = '"d",'
    i = reply.find(marker)
    if i < 0:
        return ""
    s = reply[i + len(marker):]
    if not s:
        return ""
    if s[0] == "'":
        j = s.find("'", 1)
        return s[1:j] if j > 0 else s[1:]
    if s[0] == '"':
        out: list[str] = []
        k = 1
        while k < len(s):
            ch = s[k]
            if ch == "\\" and k + 1 < len(s):
                out.append(s[k + 1])
                k += 2
                continue
            if ch == '"':
                break
            out.append(ch)
            k += 1
        return "".join(out)
    return s


MODELS = {
    1: {"id": 1, "name": "Acura Integra GSR", "cash": 9500},
    13: {"id": 13, "name": "Scion tC", "cash": 6500},
    47: {"id": 47, "name": "Nissan Sentra SE-R", "cash": 7000},
    3: {"id": 3, "name": "Ford Mustang GT", "cash": 11000},
}
LOCS = [
    {"id": 100, "name": "Toreno", "move_fee_cash": 0},
    {"id": 200, "name": "Newburge", "move_fee_cash": 500},
    {"id": 300, "name": "Creekside", "move_fee_cash": 15000},
    {"id": 400, "name": "Vista Heights", "move_fee_cash": 50000},
    {"id": 500, "name": "Diamond Point", "move_fee_cash": 500000},
]
SIM_VIEWS = [
    {"id": 5001, "name": "Alpha", "sc": 120, "wallet": 1000, "cars_owned": 2, "location_id": 200,
     "model": 13, "model_name": "Scion tC", "best_win_streak": 3,
     "car": {"system": 1, "et": 15.5, "system_name": "NA / headers"}, "timing": {"best_et": 14.222}},
    {"id": 5002, "name": "Bravo", "sc": 45, "wallet": 500, "cars_owned": 1, "location_id": 100,
     "model": 1, "model_name": "Acura Integra GSR", "best_win_streak": 5,
     "car": {"system": 2, "et": 13.4, "system_name": "Turbo"}, "timing": {"best_et": None}},
    {"id": 5003, "name": "Charlie", "sc": 120, "wallet": 0, "cars_owned": 1, "location_id": 300,
     "model": 47, "model_name": "Nissan Sentra SE-R", "best_win_streak": 5,
     "car": {"system": 3, "et": 14.8, "system_name": "Supercharger"}, "timing": {"best_et": 14.0}},
    {"id": 5004, "name": "Delta", "sc": 10, "wallet": 250, "cars_owned": 1, "location_id": 100,
     "model": 1, "model_name": "Acura Integra GSR", "best_win_streak": 0,
     "car": {"system": 1, "et": 15.0, "system_name": "NA / headers"}, "timing": {}},
    {"id": 5005, "name": "Echo & <'Friends'>", "sc": 10, "wallet": 0, "cars_owned": 1, "location_id": 100,
     "model": 47, "model_name": "Nissan Sentra SE-R", "best_win_streak": 0,
     "car": {"system": 1, "et": 15.8, "system_name": "NA / headers"}, "timing": {"best_et": 14.222}},
]
HUMANS = [
    {"id": "1", "name": "Tester", "sc": 45, "money": 0, "car_models": [1], "lid": 100},
    {"id": "2", "name": "Second <Racer>", "sc": 80, "money": 100, "car_models": [13, 3], "lid": 300},
]

BOARDS = leaderboard.build_boards(SIM_VIEWS, HUMANS, MODELS, bot_car_price=4500, locations=LOCS)

# ------------------------------------------------------------ menu XML contract
menu_xml = leaderboard.menu_xml(BOARDS["car_models"])
menu = ET.fromstring(menu_xml)
check(menu.tag == "lbm" and menu.attrib.get("tc") == "50" and menu.attrib.get("ttc") == "3"
      and len(list(menu)) == 5,
      f"menu root is <lbm tc=.. ttc=..> with the five menu children: {menu.tag} {menu.attrib}")
check({c.tag: c.attrib.get("id") for c in menu} == {
    "racerCategoriesMenu": "racerCategoriesMenu", "teamCategoriesMenu": "teamCategoriesMenu",
    "periodMenu": "periodMenu", "periodMenu2": "periodMenu2", "carMenu": "carMenu"},
    "every menu element carries id=<menu name> so Flash's built-in XML.idMap.<menu> resolves it")
periods = list(menu.find("periodMenu"))
periods2 = list(menu.find("periodMenu2"))
cars = list(menu.find("carMenu"))
racer_cats = [c.attrib.get("n") for c in menu.find("racerCategoriesMenu")]
team_cats = [c.attrib.get("n") for c in menu.find("teamCategoriesMenu")]
check(len(periods) == 1 and periods[0].attrib == {"n": "Overall", "t": "All", "c": "0"}
      and len(periods2) == 1 and periods2[0].attrib == {"n": "Overall", "t": "All", "c": "0"},
      f"period menus (racer + team) default to Overall with t=All, c=0 so the client uses total mode: {[p.attrib for p in periods]}")
check(racer_cats == ["Top Racers Based on Street Credit", "Top Ballers Based on Net Wealth",
                     "Top King of the Hill Streaks", "Fastest Cars"]
      and team_cats == ["Top Teams Based on Street Credit", "Top Teams Based on Wealth Gain", "Fastest Teams",
                        "Biggest Teams", "Most Badges", "Total Wins"],
      f"lb.swf Category dropdown menus are present in listTypeXML order (racerCategoriesMenu 4 entries, teamCategoriesMenu 6 entries): {racer_cats} / {team_cats}")
check(cars and cars[0].attrib == {"n": "All Cars", "cid": "0"}
      and [(c.attrib["n"], c.attrib["cid"]) for c in cars[1:]]
      == [("Acura Integra GSR", "1"), ("Ford Mustang GT", "3"), ("Nissan Sentra SE-R", "47"), ("Scion tC", "13")],
      f"car menu starts with All Cars (cid 0) and lists every owned model by name/cid: {[c.attrib for c in cars]}")
escaped_menu = leaderboard.menu_xml([(99, "Car & <'Test'>")])
check(ET.fromstring(escaped_menu).find("carMenu")[1].attrib["n"] == "Car & <'Test'>"
      and "'" not in escaped_menu[escaped_menu.index("Car"):escaped_menu.index("Test")],
      "menu labels are XML-escaped (apostrophes become &#39; so the Lingo single-quoted propList value stays intact)")

# ------------------------------------------------------------ SC board
sc_root = ET.fromstring(leaderboard.content_xml(BOARDS, "sc", "All", 0, 0, 0))
sc_rows = list(sc_root[0])
check(sc_root.tag == "lbm" and sc_root.attrib.get("id") == "sc" and len(sc_rows) == 7,
      f"SC XML root id=sc with one row per simulated player and local account: {len(sc_rows)} rows")
check([r.attrib["n"] for r in sc_rows] == ["Alpha", "Charlie", "Second <Racer>", "Bravo", "Tester", "Delta", "Echo & <'Friends'>"]
      and [r.attrib["sc"] for r in sc_rows] == ["120", "120", "80", "45", "45", "10", "10"]
      and [r.attrib["tf"] for r in sc_rows] == ["1", "1", "0", "0", "0", "0", "0"]
      and [r.attrib["i"] for r in sc_rows][2] == "2" and sc_rows[-1].attrib["n"] == "Echo & <'Friends'>",
      f"SC rows sort by score descending, keep ties in name order, flag all tied leaders and round-trip escaped names: {[(r.attrib['n'], r.attrib['sc'], r.attrib['tf']) for r in sc_rows]}")

# ------------------------------------------------------------ BA board (mock net wealth)
ba_root = ET.fromstring(leaderboard.content_xml(BOARDS, "ba", "All", 0, 0, 0))
ba_rows = list(ba_root[0])
by_name = {r.attrib["n"]: r.attrib for r in ba_rows}
# Expected mock net wealth = cash + 60% * dealer cash price of owned cars + home move-in fee.
check(ba_root.attrib.get("id") == "ba" and len(ba_rows) == 7
      and by_name["Alpha"]["nw"] == str(1000 + round(6500 * 0.6) + round(4500 * 0.6) + 500)
      and by_name["Alpha"]["nc"] == "2" and by_name["Alpha"]["lid"] == "200"
      and by_name["Bravo"]["nw"] == str(500 + round(9500 * 0.6)) and by_name["Bravo"]["nc"] == "1"
      and by_name["Tester"]["nw"] == str(round(9500 * 0.6)) and by_name["Tester"]["nc"] == "1"
      and by_name["Second <Racer>"]["nw"] == str(100 + round((6500 + 11000) * 0.6) + 15000)
      and by_name["Second <Racer>"]["nc"] == "2" and by_name["Second <Racer>"]["lid"] == "300",
      f"net wealth rows carry nw/nc/lid from the mock formula (cash + 60% car cash value + home move fee): {[(r.attrib['n'], r.attrib['nw'], r.attrib['nc'], r.attrib['lid']) for r in ba_rows]}")
check([int(r.attrib["nw"]) for r in ba_rows] == sorted([int(r.attrib["nw"]) for r in ba_rows], reverse=True)
      and ba_rows[0].attrib["tf"] == "1" and by_name["Second <Racer>"]["tf"] == "1"
      and sum(1 for r in ba_rows if r.attrib["tf"] == "1") == 1,
      f"net wealth board is sorted highest first and flags the leader: {[(r.attrib['n'], r.attrib['nw'], r.attrib['tf']) for r in ba_rows]}")

# ------------------------------------------------------------ KS board (mock H2H streak; bracket group must be index 0)
ks_root = ET.fromstring(leaderboard.content_xml(BOARDS, "ks", "All", 0, 0, 0))
ks_groups = list(ks_root)
check(ks_root.attrib.get("id") == "ks" and len(ks_groups) == 2
      and ks_groups[0].attrib.get("t") == "b" and len(list(ks_groups[0])) == 0
      and ks_groups[1].attrib.get("t") == "h",
      f"KOTH XML has bracket group at index 0 (empty) and H2H group at index 1, matching the client's index switch: {[g.attrib for g in ks_groups]}")
ks_rows = list(ks_groups[1])
check([(r.attrib["n"], r.attrib["s"], r.attrib["tf"]) for r in ks_rows] == [("Bravo", "5", "1"), ("Charlie", "5", "1"), ("Alpha", "3", "0")],
      f"H2H streak rows use best bot-race win streak, sort descending, exclude zero streaks and flag tied leaders: {[(r.attrib['n'], r.attrib['s'], r.attrib['tf']) for r in ks_rows]}")
ks_empty = ET.fromstring(leaderboard.content_xml(BOARDS, "ks", "Day", 1, 0, 0))
check(ks_empty.attrib.get("id") == "ks" and [len(list(g)) for g in ks_empty] == [0, 0],
      "unsupported KOTH periods return a valid empty two-group XML (no fake gains)")

# ------------------------------------------------------------ FC board (Fastest Cars, engine groups and car filter)
fc_root = ET.fromstring(leaderboard.content_xml(BOARDS, "fc", "All", 0, 0, 0))
fc_groups = list(fc_root)
grouped = {g.attrib.get("e"): list(g) for g in fc_groups}
check(fc_root.attrib.get("id") == "fc" and [g.attrib.get("e") for g in fc_groups] == ["n", "t", "s"],
      f"FC XML groups cars by engine code in client order n/t/s: {[g.attrib for g in fc_groups]}")
check([(r.attrib["n"], r.attrib["et"], r.attrib["tf"]) for r in grouped["n"]]
      == [("Alpha", "14.222", "0"), ("Echo & <'Friends'>", "14.222", "0"), ("Delta", "15.000", "0")]
      and [(r.attrib["n"], r.attrib["et"], r.attrib["tf"]) for r in grouped["t"]] == [("Bravo", "13.400", "1")]
      and [(r.attrib["n"], r.attrib["et"], r.attrib["tf"]) for r in grouped["s"]] == [("Charlie", "14.000", "0")],
      f"FC rows use best recorded ET when present and build ET otherwise, sorted quickest first, leader flagged: {[(r.attrib['n'], r.attrib['et'], r.attrib['tf']) for g in fc_groups for r in g]}")
check(all(r.attrib.get("ac") == "0" for g in fc_groups for r in g)
      and all("c" in r.attrib and "i" in r.attrib for g in fc_groups for r in g)
      and grouped["t"][0].attrib.get("i") == "5002",
      "FC rows carry i/n/tf/et/c/ac with ac=0 for simulated-player cars (no account car click)")
fc_cid = ET.fromstring(leaderboard.content_xml(BOARDS, "fc", "All", 0, 47, 0))
cid_rows = [r for g in fc_cid for r in g]
check(sorted((r.attrib["n"], r.attrib["c"]) for r in cid_rows) == [("Charlie", "47"), ("Echo & <'Friends'>", "47")],
      f"FC car filter cid=47 limits rows to Nissan Sentra SE-R owners: {[(r.attrib['n'], r.attrib['c']) for r in cid_rows]}")
fc_none = ET.fromstring(leaderboard.content_xml(BOARDS, "fc", "All", 0, 99999, 0))
check([len(list(g)) for g in fc_none] == [0, 0, 0] and [g.attrib.get("e") for g in fc_none] == ["n", "t", "s"],
      "FC filter for a model nobody owns returns a valid empty three-group XML")
check(all(r.attrib["c"] in {str(cid) for cid, _ in BOARDS["car_models"]} | {"0"}
        for g in fc_groups for r in g),
      "every FC row car id has a name in the menu carMenu")

# ------------------------------------------------------------ team boards valid empty XML + period fallback
for rep in ("tsc", "tba", "ta", "tmb", "ttw"):
    t_root = ET.fromstring(leaderboard.content_xml(BOARDS, rep, "All", 0, 0, 0))
    check(t_root.attrib.get("id") == rep and len(list(t_root)) == 1 and len(list(t_root[0])) == 0,
          f"team board {rep} returns valid empty rows XML: {ET.tostring(t_root, encoding='unicode')[:80]}")
tft_root = ET.fromstring(leaderboard.content_xml(BOARDS, "tft", "All", 0, 0, 0))
check(tft_root.attrib.get("id") == "tft" and len(list(tft_root[0])) == 3
      and all(len(list(g)) == 0 for g in tft_root[0]),
      "team fastest board tft has three empty 2v2/3v3/4v4 groups the client indexes by listNum")
sc_gain = ET.fromstring(leaderboard.content_xml(BOARDS, "sc", "Day", 1, 0, 0))
ba_gain = ET.fromstring(leaderboard.content_xml(BOARDS, "ba", "Week", 7, 0, 0))
check(len(list(sc_gain[0])) == 0 and len(list(ba_gain[0])) == 0,
      "unsupported SC/BA periods return empty rows rather than mislabelling all-time totals as gains")
sc_blank = ET.fromstring(leaderboard.content_xml(BOARDS, "sc", "", 0, 0, 0))
check(len(list(sc_blank[0])) == 7 and len(list(ET.fromstring(leaderboard.content_xml(BOARDS, "sc", "all", 0, 0, 0))[0])) == 7,
      "blank/lower-case All period still serves all-time totals")

# ------------------------------------------------------------ raw /players shape fallback
raw_players = [
    {"id": 6001, "name": "RawTurbo", "wallet": 300, "sc": 5, "cars_owned": 1, "location_id": 100,
     "model": 1, "model_name": "Acura Integra GSR", "et": 13.75, "car_system": 2, "car_system_name": "Turbo"},
    {"id": 6002, "name": "RawNA", "wallet": 0, "sc": 0, "cars_owned": 1, "location_id": 100,
     "model": 13, "model_name": "Scion tC", "et": 15.25, "car_system": 1, "car_system_name": "NA / headers"},
]
raw_boards = leaderboard.build_boards(raw_players, [], MODELS, bot_car_price=4500, locations=LOCS)
raw_fc = ET.fromstring(leaderboard.content_xml(raw_boards, "fc", "All", 0, 0, 0))
raw_groups = {g.attrib.get("e"): list(g) for g in raw_fc}
check([(r.attrib["n"], r.attrib["et"]) for r in raw_groups["t"]] == [("RawTurbo", "13.750")]
      and [(r.attrib["n"], r.attrib["et"]) for r in raw_groups["n"]] == [("RawNA", "15.250")]
      and raw_groups["s"] == [],
      "raw /players racer fallback (car_system + et) still groups FC rows correctly")
check(ET.fromstring(leaderboard.content_xml(raw_boards, "ks", "All", 0, 0, 0))[1].attrib.get("t") == "h"
      and len(list(ET.fromstring(leaderboard.content_xml(raw_boards, "ks", "All", 0, 0, 0))[1])) == 0,
      "raw /players rows without ledger streaks give an empty H2H streak group")
unknown = ET.fromstring(leaderboard.content_xml(BOARDS, "bogus", "All", 0, 0, 0))
check(unknown.attrib.get("id") == "sc" and len(list(unknown[0])) == 7,
      "an unknown report id falls back to a valid SC payload")

# ------------------------------------------------------------ GameState propList replies + multiple real accounts
class FakeSim:
    def __init__(self, racers):
        self.racers = racers
        self.dashboard_calls = 0

    def dashboard(self):
        self.dashboard_calls += 1
        return {"ok": True, "racers": copy.deepcopy(self.racers), "sim": {"bot_car_price": 4500}}

    def players(self):
        raise AssertionError("leaderboard should prefer the dashboard payload when available")

    def summary(self):
        return {"ok": True, "bot_car_price": 4500}


g = server.GameState(sim=FakeSim(SIM_VIEWS))
g.aid, g.username, g.sc, g.money, g.lid = "1", "Tester", 45, 0, 100
g.cars = [server.Car(i=1, sel=1, model=1, name="Acura Integra GSR")]
other = SimpleNamespace(aid="2", username="Second <Racer>", sc=80, money=100, lid=300,
                        cars=[SimpleNamespace(model=13), SimpleNamespace(model=3)], impounded={})

r_menu = g.handle_http("getleaderboardmenu", {}, accounts=[g, other])
m_xml = grab_d(r_menu)
check(r_menu.startswith('"s",1,"d",') and m_xml.startswith("<lbm ") and "'" not in m_xml,
      f"getleaderboardmenu propList reply carries s=1 and a single-quote-safe XML string: {r_menu[:120]}")
m_root = ET.fromstring(m_xml)
check(m_root.tag == "lbm" and m_root.attrib.get("tc") == "50" and len(list(m_root.find("carMenu"))) == 5
      and len(list(m_root.find("racerCategoriesMenu"))) == 4 and len(list(m_root.find("teamCategoriesMenu"))) == 6
      and all(c.attrib.get("id") == c.tag for c in m_root),
      "menu reply from GameState includes id-tagged categories and all cars owned by simulated players and real accounts")

r_sc = g.handle_http("getleaderboard", {"n": ["sc"], "t": ["All"], "p": ["0"], "cid": ["0"], "b": ["0"]},
                     accounts=[g, other])
sc_gs = ET.fromstring(grab_d(r_sc))
check(r_sc.startswith('"s",1,"d",') and len(list(sc_gs[0])) == 7
      and [r.attrib["n"] for r in list(sc_gs[0])][:3] == ["Alpha", "Charlie", "Second <Racer>"],
      f"getleaderboard n=sc with accounts=[self, other] ranks 5 simulated players and 2 real accounts: {[(r.attrib['n'], r.attrib['sc']) for r in list(sc_gs[0])]}")
r_sc_self = g.handle_http("getleaderboard", {"n": ["sc"], "t": ["All"], "p": ["0"], "cid": ["0"], "b": ["0"]})
check(len(list(ET.fromstring(grab_d(r_sc_self))[0])) == 6,
      "direct GameState call without accounts defaults to the current account only (plus simulated players)")
r_ba = g.handle_http("getleaderboard", {"n": ["ba"], "t": ["All"], "p": ["0"], "cid": ["0"], "b": ["0"]},
                     accounts=[g, other])
ba_gs = {r.attrib["n"]: r.attrib for r in list(ET.fromstring(grab_d(r_ba))[0])}
check(ba_gs["Alpha"]["nw"] == "8100" and ba_gs["Alpha"]["nc"] == "2" and ba_gs["Alpha"]["lid"] == "200"
      and ba_gs["Second <Racer>"]["nw"] == "25600" and ba_gs["Tester"]["nw"] == "5700",
      f"BA reply from GameState computes cash + 60% car value + home move fee for bots and real accounts: {ba_gs}")
for rep in ("ks", "fc", "tsc", "tba", "tft", "ta", "tmb", "ttw"):
    rr = g.handle_http("getleaderboard", {"n": [rep], "t": ["All"], "p": ["0"], "cid": ["0"], "b": ["0"]},
                       accounts=[g, other])
    root = ET.fromstring(grab_d(rr))
    check(rr.startswith('"s",1,"d",') and root.attrib.get("id") == rep,
          f"getleaderboard n={rep} returns a valid XML payload with root id {rep}")
check(g.sim.dashboard_calls >= 8, "each leaderboard request reads the simulator dashboard payload")

# EmbeddedPlayerSim and HttpPlayerSimClient dashboard bridge
embedded = server.EmbeddedPlayerSim()
emb_dash = embedded.dashboard()
check(isinstance(emb_dash, dict) and emb_dash.get("ok") is True and len(emb_dash.get("racers") or []) == 100
      and "best_et" in (emb_dash["racers"][0].get("timing") or {}),
      "EmbeddedPlayerSim.dashboard() exposes the 100 simulated racer views with timing fields for the leaderboard")
check(callable(server.HttpPlayerSimClient.dashboard)
      and '"GET", "/dashboard"' in Path(server.__file__).read_text(encoding="utf-8"),
      "HttpPlayerSimClient.dashboard() is wired to GET /dashboard")


class MiniHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        body = json.dumps({"ok": True, "path": self.path, "racers": [{"id": 1}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class MiniServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


mini = MiniServer(("127.0.0.1", 0), MiniHandler)
threading.Thread(target=mini.serve_forever, daemon=True).start()
try:
    client = server.HttpPlayerSimClient(f"http://127.0.0.1:{mini.server_address[1]}", timeout=2.0)
    got = client.dashboard()
    check(got.get("ok") is True and got.get("path") == "/dashboard" and got.get("racers") == [{"id": 1}],
          f"HttpPlayerSimClient.dashboard() GETs /dashboard and returns its JSON: {got}")
finally:
    mini.shutdown()
    mini.server_close()

# Real embedding: GameState with the in-process sim produces 39 bot rows on SC/BA/FC and no crash on KS.
g_real = server.GameState(sim=server.EmbeddedPlayerSim())
real_menu = ET.fromstring(grab_d(g_real.handle_http("getleaderboardmenu", {})))
check(real_menu.tag == "lbm" and [c.attrib["cid"] for c in real_menu.find("carMenu")][:1] == ["0"],
      "real embedded GameState serves the leaderboard menu XML")
real_counts = {}
for rep in ("sc", "ba", "ks", "fc"):
    root = ET.fromstring(grab_d(g_real.handle_http("getleaderboard", {"n": [rep], "t": ["All"], "p": ["0"], "cid": ["0"], "b": ["0"]})))
    if rep in ("sc", "ba"):
        real_counts[rep] = len(list(root[0]))
    elif rep == "fc":
        real_counts[rep] = sum(len(list(g)) for g in root)
    else:
        real_counts[rep] = sum(len(list(g)) for g in root)
check(real_counts["sc"] == 101 and real_counts["ba"] == 101 and real_counts["fc"] == 100,
      f"real embedded leaderboard: 100 simulated players + Tester on SC/BA, 100 simulated cars on Fastest Cars: {real_counts}")
check(real_counts["ks"] == 0, f"fresh embedded rookies have no bot-race win streak yet so KOTH is empty: {real_counts['ks']}")
src_server = Path(server.__file__).read_text(encoding="utf-8")
check("reply = state.handle_http(action, params, accounts=STORE.accounts)" in src_server
      and 'if action == "getleaderboardmenu"' in src_server and 'if action == "getleaderboard"' in src_server,
      "mock HTTP dispatch routes getleaderboardmenu/getleaderboard and passes all real accounts from STORE")

if FAILS:
    print(f"\nLEADERBOARD FAILED: {len(FAILS)} problem(s)")
    sys.exit(1)
print("leaderboard: all checks passed")
