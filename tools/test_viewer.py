"""Offline checks for Viewer -> Racers (Milestone 28).

Run:  python nitto1320/tools/test_viewer.py

Covers the client's racersearch / racersearchnopage XML contracts, pagination,
substring search, simulated-player + local-account directory, getuser profile
fields, empty remarks/buddies, Viewer garage car XML for a local account, and
that the live HTTP dispatch passes STORE.accounts and routes the new actions.
Uses an embedded player sim only; never touches the live save or stack.
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import server  # noqa: E402
import viewer  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def grab_d(reply: str) -> str:
    marker = '"d",'
    i = reply.find(marker)
    if i < 0:
        raise AssertionError(f"no d field in {reply[:160]!r}")
    j = i + len(marker)
    quote = reply[j]
    j += 1
    if quote == "'":
        end = reply.find("'", j)
        return reply[j:end]
    out = []
    while j < len(reply):
        ch = reply[j]
        if ch == "\\" and j + 1 < len(reply):
            out.append(reply[j + 1])
            j += 2
            continue
        if ch == '"':
            return "".join(out)
        out.append(ch)
        j += 1
    raise AssertionError("unterminated d field")


def prop(reply: str, name: str) -> str:
    import re
    m = re.search(r'"' + re.escape(name) + r'",(?:\'([^\']*)\'|"((?:[^"\\]|\\.)*)"|(-?[0-9.]+))', reply)
    if not m:
        raise AssertionError(f"property {name} not in {reply[:120]!r}")
    if m.group(1) is not None:
        return m.group(1)
    if m.group(3) is not None:
        return m.group(3)
    return m.group(2).replace('\\"', '"')


# --------------------------------------------------------------------------- module-level XML
esc = viewer.build_directory([],
                             [{"id": "7", "name": "R&D <\"Ace\"> 'Q'", "sc": 12, "lid": 100}])
x = ET.fromstring(viewer.racer_search_xml(esc, "", 1))
check(x.tag == "racers" and x.attrib == {"c": "1", "p": "1"}
      and x[0].attrib == {"i": "7", "u": "R&D <\"Ace\"> 'Q'"},
      f"racer search XML escapes names and carries i/u rows: {ET.tostring(x, encoding='unicode')}")
check("<" not in viewer.user_xml(esc[0]).split('u="')[1].split('"')[0]
      and "R&amp;D" in viewer.user_xml(esc[0]),
      "user XML escapes racer names")

entries = [{"id": str(i), "name": f"Racer {i:02d}", "kind": "sim", "sc": i, "lid": 100, "w": 1, "l": 2, "bg": "000000"} for i in range(1, 46)]
check(viewer.PAGE_SIZE == 20 and viewer.DROPDOWN_LIMIT == 20,
      "client pagination contract is 20 racers per page")
r = ET.fromstring(viewer.racer_search_xml(entries, "", 1))
check(r.attrib == {"c": "45", "p": "1"} and len(list(r)) == 20 and r[0].attrib["i"] == "1",
      "page 1 of 45 matches returns c=45 p=1 and 20 rows sorted in order")
r = ET.fromstring(viewer.racer_search_xml(entries, "", 3))
check(r.attrib == {"c": "45", "p": "3"} and len(list(r)) == 5 and r[0].attrib["i"] == "41",
      "page 3 returns the remaining 5 rows")
r = ET.fromstring(viewer.racer_search_xml(entries, "", 99))
check(r.attrib == {"c": "45", "p": "3"} and len(list(r)) == 5, "page beyond the last clamps to the last page")
r = ET.fromstring(viewer.racer_search_xml(entries, "racer 1", 1))
check(r.attrib["c"] == "10" and len(list(r)) == 10 and {c.attrib["i"] for c in r} == {str(i) for i in range(10, 20)},
      f"case-insensitive substring search matches Racer 10..19 for 'racer 1': {r.attrib}")
r = ET.fromstring(viewer.racer_search_nopage_xml(entries, "racer", limit=20))
check("p" not in r.attrib and r.attrib["c"] == "45" and len(list(r)) == 20,
      "racersearchnopage returns up to 20 <r i u> rows and total c without p")
r = ET.fromstring(viewer.racer_search_nopage_xml(entries, "zzz"))
check(r.attrib["c"] == "0" and len(list(r)) == 0, "no matches -> c=0 with no children")
r = ET.fromstring(viewer.team_search_xml([], "", 2))
check(r.tag == "teams" and r.attrib == {"c": "0", "p": "1"} and len(list(r)) == 0,
      "teamsearch with no teams returns a valid empty paged team list")
sample_teams = [{"id": 2, "name": "Pure Insanity"}, {"id": 9, "name": "Bloody Duckies"},
                {"id": 4, "name": "Neon Ronin"}]
r = ET.fromstring(viewer.team_search_xml(sample_teams, "insan", 1))
check(r.attrib == {"c": "1", "p": "1"} and r[0].attrib == {"i": "2", "n": "Pure Insanity"},
      "team search is a case-insensitive substring match with <t i n> rows")
r = ET.fromstring(viewer.team_search_xml(sample_teams, "", 1))
check(r.attrib["c"] == "3" and [c.attrib["n"] for c in r] == ["Bloody Duckies", "Neon Ronin", "Pure Insanity"],
      "team search lists all teams sorted by name when the query is empty")
u = ET.fromstring(viewer.user_xml({"id": "5003", "name": "ClutchCody", "sc": 55, "lid": 200, "w": 7, "l": 3, "bg": "000000"}))
row = u.find("row")
check(u.tag == "user" and row is not None and row.attrib["i"] == "5003" and row.attrib["u"] == "ClutchCody"
      and row.attrib["sc"] == "55" and row.attrib["w"] == "7" and row.attrib["l"] == "3"
      and len(row.attrib["bg"]) > 0 and row.attrib["ti"] == "0" and row.attrib["tn"] == "",
      f"user XML carries Viewer.initUser fields i/u/sc/w/l/bg/ti/tn: {row.attrib if row is not None else None}")
# Location badge status icons (IDs 6/7/8/9 = red/gold/blue/green rosettes in badges.swf;
# ID 5 bitmap patched to the official Diamond Point white/silver rosette).
loc_expect = {100: (6, "Toreno"), 200: (7, "Newburge"), 300: (8, "Creekside"),
              400: (9, "Vista Heights"), 500: (5, "Diamond Point")}
for lid, (bid, bname) in loc_expect.items():
    row = ET.fromstring(viewer.user_xml({"id": "9", "name": "HomeTest", "sc": 1, "lid": lid, "w": 1, "l": 1}))
    bnodes = row.findall("row/b")
    check(len(bnodes) == 1 and bnodes[0].attrib == {"i": str(bid), "n": "1", "v": "1"}
          and viewer.location_badge(lid)["name"] == bname,
          f"location lid {lid} ({bname}) produces profile badge <b i={bid} n=1 v=1>: {[b.attrib for b in bnodes]}")
unknown_u = ET.fromstring(viewer.unknown_user_xml(9999))
check(len(unknown_u.findall("row/b")) == 0, "unknown racer fallback row carries no invented location badge")
login_badges = viewer.location_badges_inner()
check(all(f"i='{b['id']}'" in login_badges and f"n='{b['name']}'" in login_badges
          for b in viewer.LOCATION_BADGES.values()),
      f"login badgesXML fixture lists all five location badges with names: {login_badges}")
# Patched client badge bitmap exists and dev cache keeps the backup original.
cache_badges = ROOT / "devclient" / "cache" / "badges" / "badges.swf"
backup_badges = ROOT / "work" / "client_backup" / "badges.swf.orig"
check(cache_badges.exists() and backup_badges.exists()
      and cache_badges.stat().st_size != backup_badges.stat().st_size,
      "dev cache badges.swf carries the Diamond Point badge5 bitmap patch; pristine backup kept")

# --------------------------------------------------------------------------- GameState + embedded sim
g = server.GameState(sim=server.EmbeddedPlayerSim())
other = server.GameState()
other.aid = "2"
other.guid = "MOCK-GUID-0002"
other.username = "ViewerTester"
other.sc = 12
other.wins = 4
other.losses = 2
acc = [g, other]
# Give one simulated racer a real ledger W/L record and verify it reaches the profile.
with g.sim._sim.lock:
    g.sim._sim.ledger["bots"]["5035"]["wins"] = 7
    g.sim._sim.ledger["bots"]["5035"]["losses"] = 3
    g.sim._sim.by_id[5035]["location_id"] = 200
    g.sim._sim.by_id[5039]["location_id"] = 500
    g.sim._sim.ledger["bots"]["5039"]["wins"] = 2
    g.sim._sim.ledger["bots"]["5039"]["losses"] = 1
entries_g = g._viewer_entries(acc)
check(len(entries_g) == 102 and {e["id"] for e in entries_g} >= {"1", "2", "5001", "5039", "5100"}
      and next(e for e in entries_g if e["id"] == "5001")["name"] == "TurboTrent"
      and next(e for e in entries_g if e["id"] == "2")["name"] == "ViewerTester",
      f"Viewer directory merges 100 simulated players and 2 real local accounts: {len(entries_g)} entries")
by_name = [e["name"] for e in entries_g]
check(by_name == sorted(by_name, key=str.lower), "Viewer directory is sorted by racer name")

reply = g.handle_http("racersearch", {"st": [""], "pn": ["1"]}, accounts=acc)
check(prop(reply, "s") == "1", "racersearch replies s=1")
root = ET.fromstring(grab_d(reply))
check(root.tag == "racers" and root.attrib == {"c": "102", "p": "1"} and len(list(root)) == 20,
      f"empty search page 1 lists all 102 racers, 20 rows: {root.attrib}")
reply = g.handle_http("racersearch", {"st": [""], "pn": ["3"]}, accounts=acc)
root = ET.fromstring(grab_d(reply))
check(root.attrib == {"c": "102", "p": "3"} and len(list(root)) == 20 and root[0].attrib["u"] == entries_g[40]["name"],
      "empty search page 3 returns rows 41-60")
reply = g.handle_http("racersearch", {"st": [""], "pn": ["6"]}, accounts=acc)
root = ET.fromstring(grab_d(reply))
check(root.attrib == {"c": "102", "p": "6"} and len(list(root)) == 2 and root[-1].attrib["u"] == entries_g[-1]["name"],
      "empty search page 6 returns the last two racers")
reply = g.handle_http("racersearch", {"st": ["pia"], "pn": ["1"]}, accounts=acc)
root = ET.fromstring(grab_d(reply))
check(root.attrib["c"] == "1" and root[0].attrib["i"] == "5035" and root[0].attrib["u"] == "PitLanePia",
      f"searching 'pia' finds simulated player PitLanePia: {ET.tostring(root, encoding='unicode')}")
reply = g.handle_http("racersearch", {"st": ["TURBO"], "pn": ["1"]}, accounts=acc)
root = ET.fromstring(grab_d(reply))
turbo_matches = {name for name in by_name if "turbo" in name.lower()}
check(root.attrib["c"] == str(len(turbo_matches)) and {c.attrib["u"] for c in root} == turbo_matches
      and "TurboTrent" in turbo_matches, f"search is case-insensitive: {sorted(turbo_matches)}")
reply = g.handle_http("racersearch", {"st": ["ViewerTester"], "pn": ["1"]}, accounts=acc)
root = ET.fromstring(grab_d(reply))
check(root.attrib["c"] == "1" and root[0].attrib["i"] == "2" and root[0].attrib["u"] == "ViewerTester",
      "searching a local account name finds that real local account")
reply = g.handle_http("racersearch", {"st": ["nobody-here"], "pn": ["1"]}, accounts=acc)
root = ET.fromstring(grab_d(reply))
check(root.attrib["c"] == "0" and root.attrib["p"] == "1" and len(list(root)) == 0,
      "no racer match returns c=0 p=1 with no rows")

reply = g.handle_http("racersearchnopage", {"st": ["t"]}, accounts=acc)
root = ET.fromstring(grab_d(reply))
check(prop(reply, "s") == "1" and root.tag == "racers" and "p" not in root.attrib
      and int(root.attrib["c"]) >= 1 and len(list(root)) == min(20, int(root.attrib["c"])),
      f"racersearchnopage returns matching <r> rows without paging: {root.attrib}")
reply = g.handle_http("teamsearch", {"st": [""], "pn": ["1"]}, accounts=acc)
root = ET.fromstring(grab_d(reply))
check(prop(reply, "s") == "1" and root.tag == "teams" and root.attrib["c"] == "10"
      and {c.attrib["n"] for c in root} >= {"Pure Insanity", "Bloody Duckies", "Neon Ronin",
                                            "Eastside Echo", "Carbon Dawn", "Violet Vipers", "Torque Theory"},
      f"teamsearch lists the ten seeded simulated teams (six original + four Milestone 51 teams): {root.attrib}")
reply = g.handle_http("teamsearch", {"st": ["duck"], "pn": ["1"]}, accounts=acc)
root = ET.fromstring(grab_d(reply))
check(root.attrib["c"] == "1" and root[0].attrib == {"i": "9", "n": "Bloody Duckies"},
      "teamsearch filters by substring")
u_sim = ET.fromstring(grab_d(g.handle_http("getuser", {"tid": ["5035"]}, accounts=acc)))
row_t = u_sim.find("row")
check(row_t is not None and row_t.attrib["ti"] == "2" and row_t.attrib["tn"] == "Pure Insanity",
      f"simulated racer profile carries their in-game team id/name: {row_t.attrib if row_t is not None else None}")

# getuser profile fields for a simulated player and a local account
reply = g.handle_http("getuser", {"tid": ["5035"]}, accounts=acc)
u_sim = ET.fromstring(grab_d(reply))
row = u_sim.find("row")
sim = g.sim.player(5035)
check(prop(reply, "s") == "1" and row is not None and row.attrib["i"] == "5035"
      and row.attrib["u"] == "PitLanePia" and row.attrib["sc"] == str(int(sim.get("sc", 0)))
      and row.attrib["w"] == "7" and row.attrib["l"] == "3"
      and row.attrib["bg"] == "000000"
      and [(b.attrib.get("i"), b.attrib.get("v")) for b in u_sim.findall("row/b")] == [("7", "1")],
      f"getuser sim player row carries real ledger W/L (7-3) and Newburge location badge 7: {row.attrib if row is not None else None} {[b.attrib for b in u_sim.findall('row/b')]}")
reply = g.handle_http("getuser", {"tid": ["5039"]}, accounts=acc)
u_5039 = ET.fromstring(grab_d(reply))
check(u_5039.find("row").attrib["lid"] == "500" and u_5039.find("row").attrib["w"] == "2"
      and u_5039.find("row").attrib["l"] == "1"
      and [(b.attrib.get("i"), b.attrib.get("v")) for b in u_5039.findall("row/b")] == [("5", "1")],
      "getuser for a Diamond Point simulated racer uses the patched Diamond Point badge id 5 and its W/L")
reply = g.handle_http("getuser", {"tid": ["2"]}, accounts=acc)
row = ET.fromstring(grab_d(reply)).find("row")
check(row is not None and row.attrib["i"] == "2" and row.attrib["u"] == "ViewerTester"
      and row.attrib["sc"] == "12" and row.attrib["w"] == "4" and row.attrib["l"] == "2"
      and row.attrib["bg"] == "000000" and row.attrib["lid"] == "100",
      f"getuser local account row comes from real account state including tracked W/L 4-2: {row.attrib if row is not None else None}")
reply = g.handle_http("getuser", {"tid": ["9999"]}, accounts=acc)
row = ET.fromstring(grab_d(reply)).find("row")
check(prop(reply, "s") == "1" and row is not None and row.attrib["u"] == "Unknown Racer",
      "getuser unknown racer still returns a parseable row for the client callback")

# Local account W/L tracker: tournament round wins/losses increment, saved and restored.
h = server.GameState()
check(getattr(h, "wins", None) == 0 and getattr(h, "losses", None) == 0, "new local account starts 0-0 in the W/L tracker")
h.ct_key = "333"
check(h.handle_http("ctjt", {"ctid": ["1"]}) == '"s",1', "W/L tracker rig: join Amateur")
check(h.handle_http("ctct", {"k": ["333"], "bt": ["12.5"], "acid": ["1"]}).startswith('"s",1'), "W/L tracker rig: enter qualifying")
h.handle_http("ctrt", {"caid": ["5001"]})
r_win = h.handle_http("ctst", {"et": ["12.55"], "rt": ["0.1"], "ts": ["101"]})
check(prop(r_win, "s") == "1" and h.wins == 1 and h.losses == 0, f"winning a tournament round increments local W/L wins: {h.wins}-{h.losses}")
h.handle_http("ctrt", {"caid": ["5001"]})
r_loss = h.handle_http("ctst", {"et": ["12.4"], "rt": ["0.1"], "ts": ["101"]})
check(prop(r_loss, "s") == "1" and h.wins == 1 and h.losses == 1, f"losing a tournament round (breakout) increments local losses: {h.wins}-{h.losses}")
acc_dict = server._account_to_dict(h)
check(acc_dict.get("wins") == 1 and acc_dict.get("losses") == 1, "account save dict includes tracked wins/losses")
h2 = server.GameState()
server._restore_account(h2, acc_dict)
check(h2.wins == 1 and h2.losses == 1, "restoring an account save restores wins/losses")
old_save_dict = dict(acc_dict)
old_save_dict.pop("wins", None)
old_save_dict.pop("losses", None)
h3 = server.GameState()
server._restore_account(h3, old_save_dict)
check(h3.wins == 0 and h3.losses == 0, "older account saves without W/L fields default to 0-0")

for action in ("getuserremarks", "getbuddies"):
    reply = g.handle_http(action, {"tid": ["5035"]}, accounts=acc)
    root = ET.fromstring(grab_d(reply))
    check(prop(reply, "s") == "1" and len(list(root)) == 0,
          f"{action} returns a valid empty XML root for a racer profile: {root.tag}")

# Viewer garage: existing sim car response + new local-account car response
reply = g.handle_http("getallotherusercars", {"tid": ["5004"]}, accounts=acc)
root = ET.fromstring(grab_d(reply))
check(prop(reply, "s") == "1" and root.tag == "garage" and root.attrib["i"] == "5004"
      and root.find("car") is not None, "getallotherusercars still returns a simulated racer's car")
# Multi-car simulated garage: current car first, then spares newest first; every car
# node has its own virtual car id, the spare's real model/name/colour and the bot plate.
with g.sim._sim.lock:
    multi = g.sim._sim.by_id[5004]
    multi["cars_owned"] = 3
    multi["garage"] = [
        {"slot": 1, "model": 1, "color": "1565C0"},
        {"slot": 2, "model": 44, "color": "F9A825"},
    ]
    cur_model, cur_name, cur_color = int(multi["model"]), str(multi["model_name"]), str(multi["color"])
reply = g.handle_http("getallotherusercars", {"tid": ["5004"]}, accounts=acc)
root = ET.fromstring(grab_d(reply))
cars = root.findall("car")
check(prop(reply, "s") == "1" and root.attrib == {"i": "5004", "dc": "90004"}
      and len(cars) == 3
      and [int(c.attrib["i"]) for c in cars] == [90004, 90000 + 5004 + 2000, 90000 + 5004 + 1000]
      and [int(c.attrib["ci"]) for c in cars] == [cur_model, 44, 1]
      and [c.attrib["n"] for c in cars] == [cur_name, "Honda Prelude VTEC", "Acura Integra GSR"]
      and [c.attrib["c"] for c in cars] == [cur_color, "F9A825", "1565C0"]
      and len({(c.attrib["pi"], c.attrib["pn"]) for c in cars}) == 1,
      f"getallotherusercars returns every owned car for a simulated player's profile Garage (current first, spares newest first, unique ids, same mock plate): {[dict(c.attrib) for c in cars]}")
# If an old/test record says it owns 2 cars but has no spare record yet, the view
# still shows two cars using the deterministic placeholder spare.
with g.sim._sim.lock:
    multi["cars_owned"] = 2
    multi["garage"] = []
reply = g.handle_http("getallotherusercars", {"tid": ["5004"]}, accounts=acc)
root = ET.fromstring(grab_d(reply))
cars = root.findall("car")
check(prop(reply, "s") == "1" and len(cars) == 2 and int(cars[0].attrib["ci"]) == cur_model
      and int(cars[1].attrib["ci"]) in (1, 13, 47) and cars[1].attrib["n"]
      and int(cars[1].attrib["i"]) != int(cars[0].attrib["i"]),
      f"cars_owned without spare records still renders a full placeholder spare in the Garage: {[dict(c.attrib) for c in cars]}")
reply = g.handle_http("getallotherusercars", {"tid": ["2"]}, accounts=acc)
root = ET.fromstring(grab_d(reply))
check(prop(reply, "s") == "1" and root.tag == "garage" and root.attrib["i"] == "2"
      and len(root.findall("car")) == len(other.cars) >= 1,
      "getallotherusercars returns a local account's own cars for Viewer -> Racers -> Garage")

src = Path(server.__file__).read_text(encoding="utf-8")
check("reply = state.handle_http(action, params, accounts=STORE.accounts)" in src
      and 'if action == "racersearch"' in src and 'if action == "racersearchnopage"' in src
      and 'if action == "getuserremarks"' in src and 'if action == "getbuddies"' in src,
      "HTTP dispatch passes STORE.accounts to racer search/profile and routes the Viewer actions")

if FAILS:
    print(f"\nVIEWER FAILED: {len(FAILS)} problem(s)")
    sys.exit(1)
print("viewer: all checks passed")
