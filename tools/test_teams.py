"""Offline checks for in-game teams (Milestone 31, mock simulator state).

Run:  python nitto1320/tools/test_teams.py

Covers: six seeded bot teams over all 39 simulated racers; the 100 SC create rule
with Membership / 14-day checks removed; create/apply/accept/decline/kick/quit/
step-down/role/max-bet/comment/colour actions and their stock-client reply codes;
team funds deposit/withdraw/disburse with wallet + ledger balance; XML shapes for
Team HQ, Home -> Team Status and Viewer; Viewer team search + profile team fields;
Leaderboard team boards; dashboard Teams in game card and racer Team tags driven only
by the in-game team registry (live and offline); team avatars; persistence and old-save
migration (including the World page switching from town crews to real teams).  Uses embedded simulators
only and never touches the live save or stack.
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import server  # noqa: E402
import teamxml  # noqa: E402
import playersim  # noqa: E402
import teams  # noqa: E402
import ledger  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def prop(reply: str, key: str) -> str | None:
    marker = f'"{key}",'
    i = reply.find(marker)
    if i < 0:
        return None
    j = i + len(marker)
    if j < len(reply) and reply[j] == "'":
        end = reply.find("'", j + 1)
        return reply[j + 1:end]
    end = reply.find(",", j)
    return reply[j:] if end < 0 else reply[j:end]


def grab_d(reply: str) -> str:
    d = prop(reply, "d")
    if d is None:
        raise AssertionError(f"no d field in {reply[:160]!r}")
    return d


def new_state(sc: int = 0, money: int = 0, name: str = "Tester", aid: str = "1"):
    g = server.GameState(sim=server.EmbeddedPlayerSim())
    g.sc = sc
    g.money = money
    g.username = name
    g.aid = aid
    return g


clock = 1_800_000_000.0
tmp = Path(tempfile.mkdtemp(prefix="nitto_teams_"))

# --------------------------------------------------------------------------- seeded bot teams
sim = playersim.PlayerSim(save_path=tmp / "fresh.json", now_fn=lambda: clock)
views = sim.team_views()
check([t["id"] for t in views] == [2, 4, 9, 10, 11, 12],
      f"fresh simulator seeds six teams with ids 2,4,9,10,11,12: {[t['id'] for t in views]}")
check(teams.CREATE_SC_MIN == 100, "team creation threshold is 100 street credit")
all_members = [m["i"] for t in views for m in t["members"]]
check(len(all_members) == 39 and len(set(all_members)) == 39 and set(all_members) == {str(r["id"]) for r in sim.racers},
      "all 39 simulated racers belong to exactly one of the six teams")
role_counts = {r: sum(1 for t in views for m in t["members"] if m["tr"] == r) for r in (1, 2, 3, 4)}
check(role_counts[1] == 6 and role_counts[2] >= 1 and role_counts[3] >= 1 and role_counts[4] > role_counts[1]
      and all(sum(1 for m in t["members"] if m["tr"] == 1) == 1 for t in views),
      f"each team has one leader, some co-leaders/dealers, most are followers/members: {role_counts}")
check(all(m["mbp"] >= 0 for t in views for m in t["members"] if m["tr"] == 3)
      and all(m["mbp"] == -1 for t in views for m in t["members"] if m["tr"] != 3),
      "only dealers carry a dealer max-bet percentage (0..100)")
names = {t["name"] for t in views}
check({"Pure Insanity", "Bloody Duckies", "Neon Ronin", "Redline Dreams", "Midnight Motors", "Golden Hour"} == names,
      f"seeded team names include the cached-team names and mock teams: {sorted(names)}")
check(all(t["created_at"] <= clock - 14 * 86400 and " " in t["created_date"] for t in views),
      "mock founding dates are backdated with a time part (Viewer does substr to the first space)")
check(all(m["n"] and m["et"] > 0 for t in views for m in t["members"]), "bot members resolve live names and ET")
check(all(t["funds"] == 0 and t["wins"] == 0 and t["losses"] == 0 and not t["badges"] for t in views),
      "seeded team treasuries and team-race records start clean")

# --------------------------------------------------------------------------- create rule + Team Status
g = new_state(sc=99, money=5000)
g.member = False
check(g.team_command("TC", ["TC", "My Team"]) == ("TCRT", [("s", -5)]),
      "creating with 99 SC is refused (stock-client eligibility code -5)")
check(g.team_id == 0 and g.handle_http("getteaminfo", {"tid": ["13"]}).find("<t ") < 0,
      "refused creation leaves the account team-less and creates no team")

g.sc = 100
g.member = False
g.created = False  # account age/membership flags are ignored by the mock rule
ac, fields = g.team_command("TC", ["TC", "  Iron   Works  "])
tid = dict(fields).get("id")
check(ac == "TCRT" and dict(fields).get("s") == 1 and tid == 13 and g.team_id == 13 and g.team_role == 1
      and g.team_name == "Iron Works",
      f"100 SC creates a team (free, no membership/age check), cleaned name, leader role 1: {ac} {fields}")
login = g.login_xml()
check('ti="13"' in login and 'tr="1"' in login and 'tn="Iron Works"' in login,
      "login XML carries the account team id/role/name (ti/tr/tn)")
check(g.team_command("TC", ["TC", "Second Team"]) == ("TCRT", [("s", -1)]), "creating while on a team returns -1")

info_reply = g.handle_http("getteaminfo", {"tid": [str(tid)]})
info = ET.fromstring(grab_d(info_reply))
t_node = info.find("t")
check(info.tag == "teams" and t_node is not None and t_node.attrib["i"] == "13" and t_node.attrib["n"] == "Iron Works"
      and t_node.attrib["sc"] == "100" and t_node.attrib["tf"] == "0" and t_node.attrib["bg"] == "0D9488"
      and t_node.attrib["lc"] == "" and " " in t_node.attrib["de"] and t_node.attrib["tw"] == "0" and t_node.attrib["tl"] == "0",
      f"getteaminfo returns the stock Team HQ/Viewer <teams><t ...> shape: {t_node.attrib if t_node is not None else None}")
tms = t_node.findall("tm") if t_node is not None else []
check(len(tms) == 1 and tms[0].attrib["i"] == "1" and tms[0].attrib["un"] == "Tester" and tms[0].attrib["tr"] == "1"
      and tms[0].attrib["sc"] == "100" and tms[0].attrib["mbp"] == "-1",
      "team XML lists the leader as a <tm> child with i/un/sc/et/tr/po/fu/mbp")

apps_root = ET.fromstring(grab_d(g.handle_http("getallteamapps", {"tid": [str(tid)]})))
apps = apps_root.findall("a")
check(len(apps) == 3 and all(a.attrib["s"] == "Pending" and a.attrib["n"] for a in apps)
      and all(a.attrib["u"] and a.attrib["et"] for a in apps),
      f"a newly created human team receives three pending simulated applications: {[a.attrib['u'] for a in apps]}")

bot_a = apps[0].attrib["i"]
bot_b = apps[1].attrib["i"]
old_team_a = next(t for t in g._teams_raw() if any(m["i"] == bot_a for m in t["members"]))
old_team_b = next(t for t in g._teams_raw() if any(m["i"] == bot_b for m in t["members"]))
reply = g.handle_http("updateteamapp", {"aaid": [bot_a], "r": ["1"]})
view = next(t for t in g._team_views() if t["id"] == tid)
new_member = next((m for m in view["members"] if m["i"] == bot_a), None)
old_after = next(t for t in g._teams_raw() if t["id"] == old_team_a["id"])
check(prop(reply, "s") == "1" and new_member is not None and new_member["tr"] == 4
      and not any(m["i"] == bot_a for m in old_after["members"]) and old_after["funds"] == 0
      and all(a["aid"] != bot_a for a in view["applications"])
      and g.sim._sim.world["bots"][bot_a]["crew_id"] == str(tid),
      "accepting a simulated applicant moves that bot into the human team as a member, completes its application and updates the World team")
reply = g.handle_http("updateteamapp", {"aaid": [bot_b], "r": ["0"]})
view = next(t for t in g._team_views() if t["id"] == tid)
old_b_after = next(t for t in g._teams_raw() if t["id"] == old_team_b["id"])
check(prop(reply, "s") == "1"
      and next(a for a in view["applications"] if a["aid"] == bot_b)["s"] == "Declined"
      and any(m["i"] == bot_b for m in old_b_after["members"]),
      "declining a simulated applicant marks the application Declined and leaves the bot on its old team")
reply_again = g.handle_http("updateteamapp", {"aaid": [bot_b], "r": ["1"]})
check(prop(reply_again, "s") == "-1", "decided applications cannot be accepted/declined again")

# Leader controls: comment and colour.
check(prop(g.handle_http("updateleadercomments", {"lc": ["Welcome to Iron Works"]}), "s") == "1"
      and prop(g.handle_http("setteamcolor", {"tid": [str(tid)], "bg": ["12ab34"]}), "s") == "1",
      "leader comment and team colour updates succeed")
info = ET.fromstring(grab_d(g.handle_http("getteaminfo", {"tid": [str(tid)]}))).find("t")
check(info.attrib["lc"] == "Welcome to Iron Works" and info.attrib["bg"] == "12AB34",
      "getteaminfo reflects the saved leader comment and colour")

# --------------------------------------------------------------------------- team funds (leader)
g.money = 5000
check(g.team_command("TDP", ["TDP", "1000"]) == ("TDEP", [("s", 1)]) and g.money == 4000,
      "leader deposit moves $1,000 from the wallet into the team treasury")
trans = ET.fromstring(grab_d(g.handle_http("teamtrans", {"tid": [str(tid)]})))
rows = trans.findall("rows/r")
check(trans.tag == "trans" and trans.find("rows") is not None and len(rows) == 1
      and rows[0].attrib["t"] == "3" and rows[0].attrib["a"] == "1000" and rows[0].attrib["u"] == "Tester"
      and rows[0].attrib["d"],
      f"teamtrans returns <trans><rows><r .../> (firstChild.firstChild is the row container the client draws): {[c.tag for c in trans]}")
t_node = ET.fromstring(grab_d(g.handle_http("getteaminfo", {"tid": [str(tid)]}))).find("t")
me = next(m for m in t_node.findall("tm") if m.attrib["i"] == "1")
check(t_node.attrib["tf"] == "1000" and me.attrib["fu"] == "1000" and me.attrib["po"] == "100",
      "team XML shows treasury $1,000 and 100% ownership for the depositing leader")
check(g.team_command("TDP", ["TDP", "999999"]) == ("TDEP", [("s", -1)]) and g.money == 4000,
      "deposit above the wallet balance is refused (-1)")
check(g.team_command("TW", ["TW", "10"]) == ("TWDL", [("s", 0)]),
      "leader cannot use member Withdraw; the client offers Disburse instead")

check(g.team_command("TDB", ["TDB", "300", "1"]) == ("TDSP", [("s", 1)]) and g.money == 4300,
      "leader disburses $300 to themselves: wallet credited")
t_node = ET.fromstring(grab_d(g.handle_http("getteaminfo", {"tid": [str(tid)]}))).find("t")
me = next(m for m in t_node.findall("tm") if m.attrib["i"] == "1")
check(t_node.attrib["tf"] == "700" and me.attrib["fu"] == "700" and me.attrib["po"] == "100",
      "after self-disbursement the treasury is $700 and the leader keeps 100% ownership")
bot_wallet_before = int(g.sim._sim.by_id[int(bot_a)]["wallet"])
check(g.team_command("TDB", ["TDB", "200", bot_a]) == ("TDSP", [("s", 1)]) and g.money == 4300,
      "leader disburses $200 to the simulated member")
bot_rec = g.sim._sim.by_id[int(bot_a)]
fin = ledger.bot_financials(g.sim._sim.ledger, bot_rec)
check(int(bot_rec["wallet"]) == bot_wallet_before + 200
      and fin["breakdown"].get("team_disburse", {}).get("total") == 200
      and fin["ledger_profit"] == fin["profit"],
      f"bot recipient's wallet and ledger stay balanced as income kind team_disburse: {fin['breakdown'].get('team_disburse')} profit={fin['profit']} ledger={fin['ledger_profit']}")
t_node = ET.fromstring(grab_d(g.handle_http("getteaminfo", {"tid": [str(tid)]}))).find("t")
check(t_node.attrib["tf"] == "500", "treasury is $500 after the two disbursements")
check(g.team_command("TDB", ["TDB", "9999", bot_a]) == ("TDSP", [("s", -1)]), "disbursing more than the treasury returns -1")
check(g.sim.team_action("disburse", {"tid": tid, "actor": bot_a, "target": bot_a, "amount": 10}).get("code") == 0,
      "a non-leader cannot disburse team funds")
rows = ET.fromstring(grab_d(g.handle_http("teamtrans", {"tid": [str(tid)]}))).findall("rows/r")
check([r.attrib["t"] for r in rows] == ["1", "1", "3"] and [r.attrib["a"] for r in rows] == ["-200", "-300", "1000"],
      f"teamtrans lists transactions newest first with signed amounts: {[(r.attrib['t'], r.attrib['a']) for r in rows]}")

# Roles, dealer max bet, kick.
check(g.team_command("TCR", ["TCR", bot_a, "3", "40"]) == ("TCR", [("s", 1)]), "leader appoints the bot as dealer (TCR s=1)")
t_node = ET.fromstring(grab_d(g.handle_http("getteaminfo", {"tid": [str(tid)]}))).find("t")
bm = next(m for m in t_node.findall("tm") if m.attrib["i"] == bot_a)
check(bm.attrib["tr"] == "3" and bm.attrib["mbp"] == "40", "dealer role and max bet 40% reach team XML")
check(g.team_command("TUB", ["TUB", bot_a, "60"]) == ("TUB", [("s", 1)]), "leader updates dealer max bet (TUB s=1)")
check(g.team_command("TUB", ["TUB", bot_a, "101"]) == ("TUB", [("s", -3)]), "max bet above 100 is refused (-3)")
check(g.team_command("TUB", ["TUB", "1", "50"]) == ("TUB", [("s", -2)]), "max bet can only be set on a dealer (-2)")
check(g.team_command("TCR", ["TCR", bot_a, "1", "0"]) == ("TCR", [("s", -4)]), "cannot appoint another leader via role change")
check(g.team_command("TK", ["TK", "1"]) == ("TKCK", [("s", 0)]), "leader cannot kick themselves (0)")
check(g.team_command("TK", ["TK", bot_a]) == ("TKCK", [("s", 1)]), "leader kicks the dealer (TKCK s=1)")
view = next(t for t in g._team_views() if t["id"] == tid)
check(len(view["members"]) == 1 and g.sim._sim.world["bots"][bot_a]["crew_id"] == "",
      "kicked bot is removed from the team and becomes a free agent in the World")

# Quit forfeits ownership (stock dialog: "You will forfeit any ownership you have
# in the team, and the value will be divided among the remaining team members").
g.money = 4300
check(g.team_command("TDP", ["TDP", "100"]) == ("TDEP", [("s", 1)]) and g.money == 4200, "leader deposits $100 more")
check(g.team_command("TQ", ["TQ"]) == ("TQ", [("s", 1)]) and g.team_id == 0 and g.money == 4200,
      "quitting clears membership without a wallet refund: the leader's $600 share is forfeited to the team")
check(all(t["name"] != "Iron Works" for t in g._teams_raw()), "the sole-member team is disbanded on quit (forfeited funds leave with it)")
check(g.pop_team_pushes() == [("TNR", [("d", 0), ("m", 0)])],
      "quit queues the TNR d=0 push the stock client needs to clear its team state (teamRoleCB handles it)")
check('ti="0"' in g.login_xml() and 'tr="0"' in g.login_xml(), "login XML returns to ti=0 tr=0 after quitting")

# Duplicate/invalid names once team-less again.
g.sc = 100
check(g.team_command("TC", ["TC", "pure insanity"]) == ("TCRT", [("s", -2)]), "duplicate team name is refused case-insensitively (-2)")
check(g.team_command("TC", ["TC", "x"]) == ("TCRT", [("s", 0)])
      and g.team_command("TC", ["TC", "Bad!Name"]) == ("TCRT", [("s", 0)]),
      "too-short or non-alphanumeric names are refused (0)")

# --------------------------------------------------------------------------- apply / join / member funds
m = new_state(sc=0, money=2000)
reply = m.handle_http("addteamapp", {"tid": ["2"], "c": ["Ready to race"]})
check(prop(reply, "s") == "1" and m.team_id == 0, "an account with 0 SC can apply to a bot-led team (no SC minimum to join)")
apps_my = ET.fromstring(grab_d(m.handle_http("getallmyapps", {}))).findall("a")
check(len(apps_my) == 1 and apps_my[0].attrib["ti"] == "2" and apps_my[0].attrib["tn"] == "Pure Insanity"
      and apps_my[0].attrib["s"] == "Accepted" and apps_my[0].attrib["n"] == "Ready to race",
      f"Home -> Team Status shows the application auto-accepted by the bot leader: {[a.attrib for a in apps_my]}")
check(prop(m.handle_http("addteamapp", {"tid": ["2"], "c": ["again"]}), "s") == "-5",
      "a second pending/accepted application to the same team returns -5")
check(m.team_command("TAT", ["TAT", "2"]) == ("TACPT", [("s", 1)]) and m.team_id == 2 and m.team_role == 4
      and m.team_name == "Pure Insanity",
      "Join (TAT) makes the applicant a regular member (role 4) of Pure Insanity")
check(prop(m.handle_http("addteamapp", {"tid": ["9"], "c": ["switch?"]}), "s") == "-6",
      "an account already on a team cannot apply elsewhere (-6 Already on the Team)")
check(grab_d(m.handle_http("getallmyapps", {})) == "<apps></apps>", "joining clears outgoing applications")
check(prop(m.handle_http("deleteapp", {"tid": ["2"]}), "s") == "0",
      "a member with no application left cannot delete one")
info2 = ET.fromstring(grab_d(m.handle_http("getteaminfo", {"tid": ["2"]}))).find("t")
me2 = next(x for x in info2.findall("tm") if x.attrib["i"] == "1")
check(info2.attrib["i"] == "2" and me2.attrib["tr"] == "4" and me2.attrib["un"] == "Tester",
      "Pure Insanity team XML lists Tester as a regular member")
check(m.team_command("TDP", ["TDP", "400"]) == ("TDEP", [("s", 1)]) and m.money == 1600, "member deposits $400")
check(m.team_command("TDB", ["TDB", "50", "1"]) == ("TDSP", [("s", 0)]), "member cannot disburse team funds (0)")
check(m.team_command("TW", ["TW", "500"]) == ("TWDL", [("s", -1)]) and m.money == 1600,
      "member cannot withdraw more than their own share (-1)")
check(m.team_command("TW", ["TW", "150"]) == ("TWDL", [("s", 1)]) and m.money == 1750,
      "member withdraws $150 of their $400 share")
fin2 = ET.fromstring(grab_d(m.handle_http("getteaminfo", {"tid": ["2"]}))).find("t")
me2 = next(x for x in fin2.findall("tm") if x.attrib["i"] == "1")
check(fin2.attrib["tf"] == "250" and me2.attrib["fu"] == "250" and me2.attrib["po"] == "100",
      "member ownership updates after withdrawal ($250 of $250)")
rows = ET.fromstring(grab_d(m.handle_http("teamtrans", {"tid": ["2"]}))).findall("rows/r")
check([r.attrib["t"] for r in rows][:2] == ["2", "3"], "teamtrans shows the member's withdrawal then deposit")
check(m.team_command("TQ", ["TQ"]) == ("TQ", [("s", 1)]) and m.money == 1750 and m.team_id == 0,
      "member quits and forfeits the remaining $250 share (no wallet refund, stock Quit dialog rule)")
info2 = ET.fromstring(grab_d(m.handle_http("getteaminfo", {"tid": ["2"]}))).find("t")
leader2 = next(x for x in info2.findall("tm") if x.attrib["i"] == "5035")
hist2 = next(t for t in m._team_views() if t["id"] == 2)["history"]
check(info2.attrib["tf"] == "250" and all(x.attrib["i"] != "1" for x in info2.findall("tm"))
      and leader2.attrib["fu"] == "250" and leader2.attrib["po"] == "100"
      and hist2[0]["t"] == 7 and hist2[0]["a"] == -250,
      f"the forfeited $250 stays in Pure Insanity and passes to the remaining leader (treasury {info2.attrib['tf']}, leader fu {leader2.attrib['fu']}), logged as Quit team")

# --------------------------------------------------------------------------- step down / successor
s = new_state(sc=200, money=0, name="Boss")
ac, fields = s.team_command("TC", ["TC", "Successor Test"])
stid = dict(fields).get("id")
sapps = ET.fromstring(grab_d(s.handle_http("getallteamapps", {"tid": [str(stid)]}))).findall("a")
first, second = sapps[0].attrib["i"], sapps[1].attrib["i"]
for aid_app in (first, second):
    s.handle_http("updateteamapp", {"aaid": [aid_app], "r": ["1"]})
check(s.team_command("TCR", ["TCR", first, "2", "0"]) == ("TCR", [("s", 1)]), "leader appoints a co-leader")
check(s.team_command("TK", ["TK", "1"]) == ("TKCK", [("s", 0)]), "cannot kick self")
co_res = s.sim.team_action("kick", {"tid": stid, "actor": first, "target": "999999"})
check(co_res.get("code") == -2, "co-leader kicking a missing member returns -2")
co_forbid = s.sim.team_action("role", {"tid": stid, "actor": first, "target": second, "role": 3, "max_bet": 10})
check(co_forbid.get("code") == 1, "co-leader may appoint a regular member as dealer")
co_deny = s.sim.team_action("role", {"tid": stid, "actor": second, "target": first, "role": 4, "max_bet": 0})
check(co_deny.get("code") == 0, "a regular member cannot change roles")
check(prop(s.handle_http("updateleadercomments", {"lc": ["Step down soon"]}), "s") == "1",
      "leader comment is editable before step-down")
ac, fields = s.team_command("TL", ["TL"])
check(ac == "TLSD" and dict(fields).get("s") == 1 and s.team_role == 3 and s.team_id == stid,
      f"leader step-down succeeds (TLSD s=1); old leader becomes a dealer per client callback: role={s.team_role}")
st_after = ET.fromstring(grab_d(s.handle_http("getteaminfo", {"tid": [str(stid)]}))).find("t")
roles_after = {x.attrib["i"]: x.attrib["tr"] for x in st_after.findall("tm")}
check(roles_after[first] == "1" and roles_after["1"] == "3" and roles_after[second] == "3",
      f"successor is the highest-ranked member (co-leader), old leader becomes a dealer: {roles_after}")
# Forfeited ownership is split among the remaining members in proportion to their shares.
for who in (first, second):
    s.sim.team_action("deposit", {"tid": stid, "aid": who, "amount": 100, "actor_name": who, "actor_sc": 0})
s.sim.team_action("deposit", {"tid": stid, "aid": "1", "amount": 200, "actor_name": "Boss", "actor_sc": 200})
check(s.team_command("TQ", ["TQ"]) == ("TQ", [("s", 1)]) and s.team_id == 0,
      "old leader can quit after stepping down")
st_after2 = ET.fromstring(grab_d(s.handle_http("getteaminfo", {"tid": [str(stid)]}))).find("t")
by_id2 = {x.attrib["i"]: x for x in st_after2.findall("tm")}
check(by_id2[first].attrib["tr"] == "1" and by_id2[first].attrib["fu"] == "200" and by_id2[first].attrib["po"] == "50"
      and by_id2[second].attrib["fu"] == "200" and by_id2[second].attrib["po"] == "50"
      and st_after2.attrib["tf"] == "400",
      f"team remains led by the promoted co-leader; the old leader's $200 forfeited share is split $100/$100 across the two $100 owners (funds $400, 50/50): {[(x.attrib['i'], x.attrib['fu'], x.attrib['po']) for x in st_after2.findall('tm')]}")

# --------------------------------------------------------------------------- XML / avatar / Viewer / Leaderboard
av_dir = ROOT / "mock" / "teamavatars"
cache_dir = ROOT / "devclient" / "cache" / "teamAvatars"
for n in ("2", "4", "9", "10", "11", "12", "default"):
    f = av_dir / f"{n}.jpg"
    ok = f.exists() and f.stat().st_size > 500 and f.read_bytes()[:3] == b"\xff\xd8\xff" and f.read_bytes()[-2:] == b"\xff\xd9"
    check(ok, f"team avatar {n}.jpg is a valid JPEG in mock/teamavatars")
for n in ("2", "4", "9", "10", "11", "12"):
    cf = cache_dir / f"{n}.jpg"
    check(cf.exists() and cf.read_bytes()[:3] == b"\xff\xd8\xff" and cf.read_bytes() == (av_dir / f"{n}.jpg").read_bytes(),
          f"devclient cache teamAvatars/{n}.jpg matches the served original/mock crest")
age_reply = g.handle_http("getteamavatarage", {"tids": ["2,9,13"]})
check('"[2,1500000000]"' in age_reply.replace(" ", "") or "[2,1500000000]" in age_reply,
      f"getteamavatarage reports valid team avatar timestamps: {age_reply[:120]}")

v = new_state(sc=60, money=1000, name="LeaderTester")
check(prop(v.handle_http("addteamapp", {"tid": ["4"], "c": ["hello"]}), "s") == "1"
      and v.team_command("TAT", ["TAT", "4"]) == ("TACPT", [("s", 1)]),
      "LeaderTester joins Neon Ronin")
check(v.team_command("TDP", ["TDP", "500"]) == ("TDEP", [("s", 1)]), "LeaderTester deposits $500")
entries = v._viewer_entries()
me_entry = next(e for e in entries if e["id"] == "1")
bot_entry = next(e for e in entries if e["id"] == "5035")
check(me_entry["ti"] == 4 and me_entry["tn"] == "Neon Ronin" and bot_entry["ti"] == 2 and bot_entry["tn"] == "Pure Insanity",
      "Viewer directory carries team id/name for local accounts and simulated racers")
reply = v.handle_http("getuser", {"tid": ["1"]})
u = ET.fromstring(grab_d(reply)).find("row")
check(u is not None and u.attrib["ti"] == "4" and u.attrib["tn"] == "Neon Ronin",
      "getuser profile row exposes ti/tn so the Viewer shows the team crest and link")

reply = v.handle_http("getleaderboard", {"n": ["tsc"], "t": ["All"], "p": ["0"], "cid": ["0"], "b": ["0"]})
lb = ET.fromstring(grab_d(reply))
rows = lb.findall("rows/r")
check(lb.attrib["id"] == "tsc" and rows and rows[0].attrib["n"] == "Neon Ronin" and rows[0].attrib["sc"] == "60"
      and "i" in rows[0].attrib and "sc" in rows[0].attrib,
      f"Top Teams Based on Street Credit ranks real teams, live member SC sum: {[(r.attrib['n'], r.attrib['sc']) for r in rows[:3]]}")
reply = v.handle_http("getleaderboard", {"n": ["tba"], "t": ["All"], "p": ["0"], "cid": ["0"], "b": ["0"]})
lb = ET.fromstring(grab_d(reply))
rows = lb.findall("rows/r")
neon_ba = next((r for r in rows if r.attrib["n"] == "Neon Ronin"), None)
boards_v = v._leaderboard_boards()
board_row = next(b for b in boards_v["teams"] if b["name"] == "Neon Ronin")
check(lb.attrib["id"] == "tba" and neon_ba is not None and board_row["funds"] == 500
      and int(neon_ba.attrib["f"]) == board_row["wealth"] == 500 + sum(
          e["net_wealth"] for e in boards_v["sc"] if e["id"] in {m["i"] for m in next(t for t in v._team_views() if t["id"] == 4)["members"]})
      and [int(r.attrib["f"]) for r in rows] == sorted((int(r.attrib["f"]) for r in rows), reverse=True),
      f"Wealth board uses attr f = funds + members' net wealth (mock placeholder) sorted descending: {[(r.attrib['n'], r.attrib['f']) for r in rows[:3]]}")
reply = v.handle_http("getleaderboard", {"n": ["ta"], "t": ["All"], "p": ["0"], "cid": ["0"], "b": ["0"]})
lb = ET.fromstring(grab_d(reply))
rows = lb.findall("rows/r")
check(lb.attrib["id"] == "ta" and all("m" in r.attrib for r in rows)
      and [int(r.attrib["m"]) for r in rows] == sorted((int(r.attrib["m"]) for r in rows), reverse=True)
      and next(r for r in rows if r.attrib["n"] == "Neon Ronin").attrib["m"] == "8",
      f"Biggest Teams uses attr m (member count) sorted descending: {[(r.attrib['n'], r.attrib['m']) for r in rows[:3]]}")
for rep in ("tmb", "ttw"):
    lb = ET.fromstring(grab_d(v.handle_http("getleaderboard", {"n": [rep], "t": ["All"], "p": ["0"], "cid": ["0"], "b": ["0"]})))
    check(lb.attrib["id"] == rep and len(lb.findall("rows/r")) == 6 and all("b" in r.attrib for r in lb.findall("rows/r")),
          f"team board {rep} lists all six teams with attr b")
lb = ET.fromstring(grab_d(v.handle_http("getleaderboard", {"n": ["tft"], "t": ["All"], "p": ["0"], "cid": ["0"], "b": ["1"]})))
check(lb.attrib["id"] == "tft" and [len(g.findall("r")) for g in lb.findall("rows/g")] == [0, 0, 0],
      "Fastest Teams returns its three empty groups (team races are not simulated yet)")
lb = ET.fromstring(grab_d(v.handle_http("getleaderboard", {"n": ["tsc"], "t": ["Week"], "p": ["0"], "cid": ["0"], "b": ["0"]})))
check(lb.attrib["id"] == "tsc" and len(lb.findall("rows/r")) == 0, "non-Overall periods return an empty valid team board")
team_list = ET.fromstring(grab_d(v.handle_http("teaminfo", {"tids": ["4,999,2"]})))
check({(x.attrib["i"], x.attrib["n"]) for x in team_list} == {("4", "Neon Ronin"), ("2", "Pure Insanity")}
      and len(list(team_list)) == 2,
      "teaminfo returns only existing requested teams with i/n for chat/Rivals team names")

# --------------------------------------------------------------------------- persistence + old-save migration
save_path = tmp / "persist.json"
clock2 = [1_800_100_000.0]
p1 = playersim.PlayerSim(save_path=save_path, now_fn=lambda: clock2[0])
res = p1.team_action("create", {"name": "Persist Crew", "aid": "1", "creator_name": "Tester", "kind": "human", "creator_sc": 150})
ptid = int(res["team"]["id"])
p1.team_action("deposit", {"tid": ptid, "aid": "1", "amount": 700, "actor_name": "Tester", "actor_sc": 150})
p1.team_action("apply", {"tid": 2, "aid": "2", "name": "Second", "kind": "human", "comment": "hi", "sc": 10})
data = json.loads(save_path.read_text(encoding="utf-8"))
check("teams" in data["ledger"] and "Persist Crew" in json.dumps(data["ledger"]["teams"]),
      "teams are stored in the persistent ledger save")
clock2[0] += 5
p2 = playersim.PlayerSim(save_path=save_path, now_fn=lambda: clock2[0])
pv = next(t for t in p2.team_views() if t["id"] == ptid)
check(p2.loaded_from_save and pv["name"] == "Persist Crew" and pv["funds"] == 700
      and any(m["i"] == "1" and m["fu"] == 700 for m in pv["members"])
      and len(pv["applications"]) == 3,
      "team registry (created team, funds, applications) reloads from the save")
check(all(t["id"] in (2, 4, 9, 10, 11, 12, ptid) for t in p2.team_views()),
      "reload does not duplicate or reseed teams")

# Old save without a teams block: seeded once, then stable; world crews switch to real teams.
legacy = copy.deepcopy(data)
legacy["ledger"].pop("teams", None)
for key, wb in (legacy.get("world") or {}).get("bots", {}).items():
    wb["crew_id"] = "night_shift"
legacy_path = tmp / "legacy.json"
legacy_path.write_text(json.dumps(legacy), encoding="utf-8")
clock3 = [1_800_200_000.0]
p3 = playersim.PlayerSim(save_path=legacy_path, now_fn=lambda: clock3[0])
tv3 = p3.team_views()
w3 = p3.world_snapshot()
check([t["id"] for t in tv3] == [2, 4, 9, 10, 11, 12], "an old save without teams gains the six seeded bot teams on load")
check(bool(w3["crews"]) and all(c["id"] in {"2", "4", "9", "10", "11", "12"} for c in w3["crews"]) and len(w3["crews"]) == 6,
      "migrated World crews are the six Team HQ teams")
membership = {str(m["i"]): str(t["id"]) for t in tv3 for m in t["members"]}
check(all(membership.get(str(r["id"])) == p3.world["bots"][str(r["id"])]["crew_id"] for r in p3.racers),
      "old world records' crew_id values are rewritten to their real team ids on migration")
saved_after = json.loads(legacy_path.read_text(encoding="utf-8"))
again = playersim.PlayerSim(save_path=legacy_path, now_fn=lambda: clock3[0] + 1)
saved_again = json.loads(legacy_path.read_text(encoding="utf-8"))
check(again.loaded_from_save and saved_again["ledger"]["teams"] == saved_after["ledger"]["teams"],
      "a second load of the migrated save leaves the teams block unchanged")

# Legacy location-crew honours in pre-M31 archives/feed are stripped on migration.
worldsim = __import__("worldsim")
legacy_world = {
    "race_nights": [{"week": 8, "crew_cup": {"id": "vista_vultures", "name": "Vista Vultures", "points": 49},
                     "quickest_rt": {"bot_name": "WrenchWalt", "value": 0.447},
                     "driver": {"name": "RevvinRhett", "crew_id": "vista_vultures", "crew_name": "Vista Vultures"},
                     "top5": [{"name": "A", "crew_id": "night_shift", "crew_name": "The Night Shift", "crew_color": "#8b5cf6"},
                              {"name": "B", "crew_id": "2", "crew_name": "Pure Insanity", "crew_color": "#F97316"}]}],
    "seasons": [{"season": 2, "crew_champion": {"id": "backfire_club", "name": "Backfire Club"},
                 "top5": [{"name": "A", "crew_id": "backfire_club", "crew_name": "Backfire Club"},
                          {"name": "B", "crew_id": "9", "crew_name": "Bloody Duckies"}]}],
    "feed": [{"text": "Vista Vultures win the Crew Cup in week 8 with 49 pts.", "kind": "race_night"},
             {"text": "A real race story", "kind": "race"},
             {"text": "The city lights come on: 39 residents, 6 crews and 5 neighborhoods are now living.", "kind": "world"}],
}
cleaned = worldsim.strip_legacy_crew_honours(legacy_world, {"2", "4", "9", "10", "11", "12"})
rn0 = legacy_world["race_nights"][0]
check(cleaned and rn0["crew_cup"] is None and rn0["quickest_rt"]["value"] == 0.5
      and rn0["driver"]["crew_name"] == "" and rn0["driver"]["crew_id"] == ""
      and rn0["top5"][0]["crew_name"] == "" and rn0["top5"][0]["crew_id"] == ""
      and rn0["top5"][1]["crew_name"] == "Pure Insanity"
      and legacy_world["seasons"][0]["crew_champion"] is None
      and legacy_world["seasons"][0]["top5"][0]["crew_name"] == ""
      and legacy_world["seasons"][0]["top5"][1]["crew_name"] == "Bloody Duckies"
      and [ev["text"] for ev in legacy_world["feed"]] == ["A real race story",
          "The city lights come on: 39 residents, 6 teams and 5 neighborhoods are now living."],
      f"legacy location-crew honours and stories are stripped while real races, points and new teams stay: {legacy_world}")

# worldsim.normalize still works with membership overrides directly.
tl = teams.world_townlife(p3.townlife, p3.ledger["teams"], p3.racers)
mem = teams.bot_membership(p3.ledger["teams"], p3.racers)
wcopy = copy.deepcopy(p3.world)
wcopy["bots"]["5001"]["crew_id"] = "bogus"
wn, wch = __import__("worldsim").normalize(wcopy, p3.racers, p3.ledger, 2, clock3[0], tl, p3.locations, membership=mem)
check(wch and wn["bots"]["5001"]["crew_id"] == mem[5001], "worldsim.normalize applies team membership overrides")

# --------------------------------------------------------------------------- dashboard teams (in-game only)
dash_live = p2.dashboard()
tv_p2 = {t["id"]: t for t in p2.team_views()}
rows_live = {t["id"]: t for t in (dash_live.get("teams") or [])}
check(set(rows_live) == set(tv_p2),
      f"dashboard lists exactly the in-game team registry (got {sorted(rows_live)}, registry {sorted(tv_p2)})")
check(all(r["name"] == tv_p2[i]["name"] and r["funds"] == tv_p2[i]["funds"]
          and r["members"] == len(tv_p2[i]["members"]) and r["sc"] == tv_p2[i]["sc"]
          and r["leader_name"] == next(m["n"] for m in tv_p2[i]["members"] if m["tr"] == 1)
          and r["wins"] == tv_p2[i]["wins"] and r["losses"] == tv_p2[i]["losses"]
          for i, r in rows_live.items()),
      "dashboard team rows match Team HQ names, leaders, members, SC, funds and W-L")
mem_bot = {str(m["i"]): str(t["id"]) for t in tv_p2.values() for m in t["members"] if m["kind"] == "bot"}
check(len(dash_live["racers"]) == 39
      and all(str(r.get("team_id") or 0) == mem_bot.get(str(r["id"]), "0") for r in dash_live["racers"])
      and all(rows_live.get(r["team_id"], {}).get("name", "") == r.get("team_name", "") for r in dash_live["racers"]),
      "each simulated racer's dashboard team id/name matches the in-game registry")
check(not ({t["name"] for t in rows_live.values()} & {"The Night Shift", "Backfire Club", "Rustbelt Rebels",
                                                      "Creekside Current", "Vista Vultures", "Diamond Edge"}),
      "old World town crews never appear as dashboard teams")
off = ledger.snapshot_from_save(json.loads(save_path.read_text(encoding="utf-8")), p2.locations)
off_rows = {t["id"]: t for t in (off.get("teams") or [])}
check(off["source"] == "save" and set(off_rows) == set(rows_live)
      and {i: (t["name"], t["members"], t["funds"], t["sc"]) for i, t in off_rows.items()} ==
          {i: (t["name"], t["members"], t["funds"], t["sc"]) for i, t in rows_live.items()},
      "offline dashboard snapshot carries the same in-game teams from the save")
check({r["id"]: (r.get("team_id"), r.get("team_name")) for r in off["racers"]} ==
      {r["id"]: (r.get("team_id"), r.get("team_name")) for r in dash_live["racers"]},
      "offline dashboard tags racers with their in-game team")
pend = next(a for a in tv_p2[ptid]["applications"] if a["s"] == "Pending")
acc_dash = p2.team_action("respond", {"tid": ptid, "applicant": pend["aid"], "accept": True, "actor": "1"})
dash_after = p2.dashboard()
row_after = next(t for t in dash_after["teams"] if t["id"] == ptid)
bot_after = next(r for r in dash_after["racers"] if str(r["id"]) == pend["aid"])
tv_after = {t["id"]: t for t in p2.team_views()}
check(acc_dash.get("ok") and row_after["members"] == 2 and row_after["regulars"] == 1
      and bot_after["team_id"] == ptid and bot_after["team_name"] == "Persist Crew"
      and all(t["members"] == len(tv_after[t["id"]]["members"]) and t["sc"] == tv_after[t["id"]]["sc"]
              for t in dash_after["teams"]),
      "accepting a simulated applicant updates the dashboard Team card and racer Team column immediately")
world_after = p2.world_snapshot()
w_persist = next((c for c in world_after.get("crews") or [] if c["id"] == str(ptid)), None)
check(w_persist is not None and w_persist["name"] == "Persist Crew" and w_persist["leader_name"] == "Tester"
      and w_persist["is_human_led"] is True and w_persist["member_count"] == row_after["members"] == 2
      and w_persist["sc"] == row_after["sc"] and w_persist["funds"] == 700 and w_persist["regulars"] == 1
      and w_persist["funds"] == row_after["funds"] and w_persist["leaders"] == 1
      and all("role" in m and "sc" in m for m in w_persist["members"])
      and {c["id"] for c in world_after["crews"]} == {str(t["id"]) for t in tv_after.values()},
      "World page crew cards are the in-game registry teams, including a human-led player team and its live funds/SC/roles")
dash_html = (ROOT / "sim" / "dashboard.html").read_text(encoding="utf-8")
check("Teams in game" in dash_html and "function renderTeams" in dash_html and "function teamCell" in dash_html
      and "Array.isArray(data.teams) ? data.teams.slice() : null" in dash_html,
      "dashboard page renders the Teams in game card and Team column from data.teams (in-game registry only)")

print("TEAMS OK" if not FAILS else f"TEAMS FAILED: {len(FAILS)} check(s)")
sys.exit(1 if FAILS else 0)
