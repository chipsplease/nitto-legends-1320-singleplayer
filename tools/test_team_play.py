"""Offline checks for Team play (TEAMS_VERSION 2, mock simulator state).

Run:  python tools/test_team_play.py

Covers: v1 -> v2 save migration preserving existing teams; Team Rivals races
(manual + one per economy cycle, heads-up/bracket, W-L, trophies); team chat
rooms (posting, scheduled bot reply, badges); team leadership elections (manual
and automatic, bot votes, human votes, tie-break, history, new leader); team
badges/trophies in XML, leaderboard and dashboard; custom team avatar uploads
(simulator action + stock-client uploadrequest -> /AccountUpload.aspx flow);
new bot-founded teams after the initial six (cooldown, roster capacity, caps);
persistence; and the live-sim HTTP + dashboard proxy endpoints.  Uses embedded
simulators, the tiny in-memory GameState and ephemeral localhost ports only and
never touches the live save or running stack.  Needs no game assets.
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import dashboard  # noqa: E402
import playersim  # noqa: E402
import rivals as rivals_mod  # noqa: E402
import server  # noqa: E402
import teams  # noqa: E402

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


def new_sim(tmp: Path, name: str, clock: list[float]) -> playersim.PlayerSim:
    return playersim.PlayerSim(save_path=tmp / name, now_fn=lambda: clock[0])


def tick_after(sim: playersim.PlayerSim, clock: list[float], seconds: float) -> None:
    clock[0] += float(seconds)
    sim.tick()


def team_block(sim: playersim.PlayerSim) -> dict:
    return sim.ledger["teams"]


def find_team(views: list[dict], tid) -> dict:
    return next(t for t in views if int(t["id"]) == int(tid))


def all_memberships(views: list[dict]) -> dict[str, str]:
    out: dict[str, str] = {}
    for t in views:
        for m in t["members"]:
            check(str(m["i"]) not in out, f"racer {m['i']} appears in exactly one team")
            out[str(m["i"])] = str(t["id"])
    return out


T0 = 1_800_000_000.0
tmp = Path(tempfile.mkdtemp(prefix="nitto_team_play_"))


def fake_jpeg(size: int = 700) -> bytes:
    return b"\xff\xd8\xff\xe0" + b"\x00" * max(0, size - 6) + b"\xff\xd9"


# =========================================================================== v1 migration
clock = [T0]
sim = new_sim(tmp, "migrate.json", clock)
fresh_block = copy.deepcopy(team_block(sim))
legacy = copy.deepcopy(fresh_block)
legacy["version"] = 1
for key in ("chat", "rivals", "elections", "bot_founded", "news", "news_seq"):
    legacy.pop(key, None)
for t in legacy["teams"].values():
    for key in ("origin", "founded_cycle", "avatar_custom", "avatar_updated_at", "election_id"):
        t.pop(key, None)
migrated, changed = teams.ensure(legacy, sim.racers, clock[0])
check(changed and migrated["version"] == teams.TEAMS_VERSION == 2, "v1 teams block migrates to version 2")
check([t["id"] for t in teams.views(migrated)] == [2, 4, 9, 10, 11, 12, 13, 14, 15, 16]
      and all(t["origin"] == "seed" for t in teams.views(migrated)),
      "v1 migration keeps all ten existing teams and marks them as seeded")
check(isinstance(migrated.get("chat"), dict) and isinstance(migrated.get("rivals"), dict)
      and isinstance(migrated.get("elections"), dict) and migrated.get("news") == [],
      "v1 migration adds neutral team play sections")
check(not teams.ensure(migrated, sim.racers, clock[0])[1], "migrated block is stable on a second ensure")
check(teams.ensure(None, sim.racers, clock[0])[0]["version"] == 2, "missing teams block seeds a v2 registry")

# =========================================================================== Team Rivals + cycle 1
clock = [T0]
sim = new_sim(tmp, "cycle.json", clock)
sim_racers = {int(r["id"]) for r in sim.racers}
res = sim.team_action("rivals_race", {"team1": 2, "team2": 9, "mode": "heads_up", "seed": "manual-1"})
race = res.get("race") or {}
views = sim.team_views()
check(res.get("ok") and res.get("code") == 1 and 2 <= len(race.get("matches") or []) <= 4,
      "manual Team Rivals race runs 2-4 matches between two teams")
check(race.get("mode") == "heads_up" and race.get("score") and race.get("summary", "").startswith("Team Rivals:"),
      "Team Rivals race records mode, score and summary")
ids = (race.get("team1") or {}).get("id"), (race.get("team2") or {}).get("id")
check(set(ids) == {2, 9} and race.get("winner_id") in ids and race.get("loser_id") in ids
      and race.get("winner_id") != race.get("loser_id"), "Team Rivals race has one winner and one loser")
m_wins = {ids[0]: 0, ids[1]: 0}
for m in race.get("matches") or []:
    a, b = m["a"], m["b"]
    check(a["team_id"] == ids[0] and b["team_id"] == ids[1] and a["id"] in sim_racers and b["id"] in sim_racers,
          "each Team Rivals match fields one bot racer from each team")
    check(a["id"] != b["id"] and a["rt"] >= 0.5 and b["rt"] >= 0.5 and a["et"] > 0 and b["et"] > 0,
          "match racers have reaction >= 0.500 s and positive ET")
    winner = a if m["winner_side"] == "a" else b
    loser = b if m["winner_side"] == "a" else a
    check(winner["total"] <= loser["total"] or abs(winner["total"] - loser["total"]) < 1e-9,
          "heads-up match winner has the lower RT+ET total")
    m_wins[a["team_id"] if m["winner_side"] == "a" else b["team_id"]] += 1
t1_wins, t2_wins = race["team1"]["match_wins"], race["team2"]["match_wins"]
if t1_wins != t2_wins:
    expected_winner = ids[0] if t1_wins > t2_wins else ids[1]
else:
    expected_winner = ids[0] if race["team1"]["total_time"] <= race["team2"]["total_time"] else ids[1]
winner_wins = t1_wins if expected_winner == ids[0] else t2_wins
loser_wins = t2_wins if expected_winner == ids[0] else t1_wins
check(t1_wins == m_wins[ids[0]] and t2_wins == m_wins[ids[1]]
      and race["winner_id"] == expected_winner and race["score"] == f"{winner_wins}-{loser_wins}",
      "team with the most match wins takes the Team Rivals race (combined time breaks a tie)")
winner_view = find_team(views, race["winner_id"])
loser_view = find_team(views, race["loser_id"])
check(winner_view["wins"] == 1 and winner_view["losses"] == 0 and loser_view["wins"] == 0 and loser_view["losses"] == 1,
      "Team Rivals race updates both teams' W-L records")
w_badge = {b["key"]: b for b in winner_view["badges"]}
l_badge = {b["key"]: b for b in loser_view["badges"]}
check(w_badge.get("rivals_win", {}).get("kind") == "trophy" and w_badge["rivals_win"]["n"] == 1
      and w_badge.get("rivals_debut", {}).get("n", 0) >= 1 and l_badge.get("rivals_debut", {}).get("n", 0) >= 1
      and "rivals_win" not in l_badge,
      "Team Rivals winner earns the trophy and both teams get the debut badge")
if race.get("clean_sweep"):
    check(w_badge.get("rivals_sweep", {}).get("n") == 1, "a clean sweep earns the Clean Sweep trophy")
bracket_res = sim.team_action("rivals_race", {"team1": 4, "team2": 10, "mode": "bracket", "seed": "manual-b"})
brace = bracket_res.get("race") or {}
check(bracket_res.get("ok") and brace.get("mode") == "bracket"
      and all(m["a"]["dial_in"] > 0 and m["b"]["dial_in"] > 0 for m in brace.get("matches") or [])
      and all(not (m["a"]["breakout"] and m["b"]["breakout"]) or m["winner_id"] in (m["a"]["id"], m["b"]["id"])
              for m in brace.get("matches") or []),
      "bracket Team Rivals race records dial-ins and breakout flags")
for m in brace.get("matches") or []:
    a, b = m["a"], m["b"]
    if a["breakout"] and not b["breakout"]:
        check(m["winner_side"] == "b", "bracket match: a breaking out loses to a clean run")
    elif b["breakout"] and not a["breakout"]:
        check(m["winner_side"] == "a", "bracket match: b breaking out loses to a clean run")
    elif not a["breakout"] and not b["breakout"]:
        check((m["winner_side"] == "a") == (a["total"] <= b["total"]), "bracket match without breakout: lower RT+ET wins")
check(sim.team_action("rivals_race", {"team1": 2, "team2": 2}).get("code") == -1, "Team Rivals refuses the same team twice (-1)")
check(sim.team_action("rivals_race", {"team1": 2, "team2": 999}).get("code") == 0, "Team Rivals refuses a missing team (0)")
# Manual creation of a human team with no bots -> cannot field 2 bot racers.
solo = copy.deepcopy(team_block(sim))
teams.create_team(solo, sim.racers, "Solo Humans", "77", creator_name="Solo", kind="human", now=clock[0], creator_sc=100)
solo_tid = max(int(k) for k in solo["teams"])
check(solo_tid == 17 and teams.start_team_rivals(solo, sim.racers, solo_tid, 2, now=clock[0])[0] == -2,
      f"Team Rivals refuses a team with fewer than 2 bot racers (-2): new human team id {solo_tid}")
# wallets and SC are untouched by friendly team races.
wallet_sig = [(r["id"], r["wallet"], r["sc"]) for r in sim.racers]
sim.team_action("rivals_race", {"team1": 11, "team2": 12, "mode": "heads_up"})
check([(r["id"], r["wallet"], r["sc"]) for r in sim.racers] == wallet_sig,
      "friendly Team Rivals races do not move bot wallets or street credit")
# determinism with a fixed seed
sim_b = new_sim(tmp, "determinism.json", [T0])
ra = sim_b.team_action("rivals_race", {"team1": 2, "team2": 9, "mode": "heads_up", "seed": "same"})["race"]
rb = new_sim(tmp, "determinism2.json", [T0]).team_action("rivals_race", {"team1": 2, "team2": 9, "mode": "heads_up", "seed": "same"})["race"]
check(ra["summary"] == rb["summary"] and ra["score"] == rb["score"] and ra["matches"] == rb["matches"],
      "Team Rivals race with the same seed and teams is deterministic")

# =========================================================================== cycle simulation
clock = [T0]
sim = new_sim(tmp, "autocycle.json", clock)
check(len(sim.team_views()) == 10 and not any(t["badges"] for t in sim.team_views()),
      "fresh simulator starts with ten clean seeded teams")
tick_after(sim, clock, 360)
block = team_block(sim)
tp = sim.team_play()
stats = tp["stats"]
views = sim.team_views()
check(len(tp["rivals"]) == 1 and stats["rivals_races"] == 1 and 2 <= len(tp["rivals"][0]["matches"]) <= 4,
      "first economy cycle runs exactly one automatic Team Rivals race")
r1 = tp["rivals"][0]
auto_ids = {r1["team1"]["id"], r1["team2"]["id"]}
auto_teams = [find_team(views, tid) for tid in auto_ids]
check(all(t["origin"] != "human" for t in auto_teams)
      and sum(t["wins"] for t in views) == 1 and sum(t["losses"] for t in views) == 1,
      "automatic Team Rivals race updates exactly one winner and one loser")
check(stats["chat_messages"] >= 10 and stats["chat_rooms"] == 10
      and all(len(c["messages"]) >= 1 for c in tp["chat_rooms"]),
      "cycle chatter posts at least one bot message in every team chat room")
check(all(m["kind"] == "bot" for c in tp["chat_rooms"] for m in c["messages"])
      and all(str(m["aid"]) in all_memberships(views) for c in tp["chat_rooms"] for m in c["messages"]),
      "cycle chatter messages come from current team members")
check(len(tp["elections"]["active"]) == 1 and stats["active_elections"] == 1
      and find_team(views, tp["elections"]["active"][0]["team_id"])["origin"] == "seed",
      f"cycle 1 opens one scheduled automatic election in a seeded bot team (id {tp['elections']['active'][0]['team_id'] if tp['elections']['active'] else None})")
e1 = tp["elections"]["active"][0]
elec_tid = int(e1["team_id"])
elec_n = len(find_team(views, elec_tid)["members"])
check(len(e1["candidates"]) == e1["eligible"] == elec_n == 10 and e1["votes_cast"] == 0
      and e1["closes_in"] > 0 and all(c["votes"] == 0 for c in e1["candidates"]),
      "automatic election lists every team member as a candidate with no votes at the bell")
check(stats["bot_founded_teams"] == 0 and len(sim.team_views()) == 10,
      "no bot-founded team appears before cycle 2")
counts_before = (len(team_block(sim)["rivals"]["races"]), tp["stats"]["chat_messages"],
                 len(tp["elections"]["history"]), len(team_block(sim)["rivals"]["races"][0]["matches"]))
sim.tick()
tp_same = sim.team_play()
check((len(tp_same["rivals"]), tp_same["stats"]["chat_messages"], len(tp_same["elections"]["history"])) ==
      counts_before[:3] and len(tp_same["elections"]["active"]) == 1,
      "ticking again in the same cycle does not duplicate races, messages or elections")
# Bots vote over time; no human is in team 11 so once every bot has voted it closes early.
tick_after(sim, clock, 130)
tp = sim.team_play()
check(len(tp["elections"]["active"]) == 0 and len(tp["elections"]["history"]) == 1,
      "team election closes once every member has voted")
hist = tp["elections"]["history"][0]
check(hist["team_id"] == elec_tid and hist["status"] == "decided" and hist["votes_cast"] == hist["eligible"] == elec_n == 10
      and hist["winner_aid"] and hist["winner_name"] and sum(c["votes"] for c in hist["candidates"]) == 10,
      "closed election records every vote and a winner")
t11 = find_team(sim.team_views(), elec_tid)
leader11 = next(m for m in t11["members"] if m["tr"] == 1)
check(str(leader11["i"]) == hist["winner_aid"] and sum(1 for m in t11["members"] if m["tr"] == 1) == 1,
      "election winner is the single team leader after the result")
cvote = {b["key"]: b for b in t11["badges"]}.get("crew_vote")
check(cvote and cvote["kind"] == "trophy" and cvote["n"] == 1, "holding an election awards the Crew Vote trophy")
if hist["leader_changed"]:
    old = next((m for m in t11["members"] if str(m["i"]) == hist["previous_leader_aid"]), None)
    old_backup = team_block(sim)["teams"][str(elec_tid)]["members"].get(hist["previous_leader_aid"])
    check(old_backup is not None and int(old_backup.get("tr", 0)) == teams.ROLE_DEALER,
          "replaced leader becomes a dealer")
    check(any(h["t"] == 6 and h["u"] == hist["winner_name"] for h in t11["history"]),
          "leader change books a New Leader transaction (type 6)")

# =========================================================================== bot-founded teams
# We are at T0 + 490 s, still in cycle 2 (boundary at 720 s). Advance to the cycle 2 boundary.
tick_after(sim, clock, 230)
tp = sim.team_play()
views = sim.team_views()
stats = tp["stats"]
check(stats["bot_founded_teams"] == 1 and len(views) == 11 and stats["rivals_races"] == 2,
      "cycle 2 founds the first new bot team and runs the second Team Rivals race")
new_team = find_team(views, 17)
check(new_team["origin"] == "bot" and new_team["name"] in teams.BOT_TEAM_NAMES and new_team["founded_cycle"] == 2
      and new_team["avatar"] == 17 and new_team["funds"] == 0 and new_team["wins"] + new_team["losses"] <= 1,
      "new bot-founded team has id 17, a mock name, cycle 2, default crest id, no funds and a clean W-L (or its first race)")
roles = sorted(m["tr"] for m in new_team["members"])
check(len(new_team["members"]) in (3, 4) and roles.count(1) == 1 and roles.count(2) <= 1
      and roles.count(4) >= 1 and all(m["kind"] == "bot" for m in new_team["members"]),
      "bot-founded team has one bot leader (and optionally a co-leader) plus regular bot members")
nb = {b["key"]: b for b in new_team["badges"]}
check(nb.get("founder", {}).get("n") == 1, "a newly founded team earns the Founding Crew badge")
memberships = all_memberships(views)
check(set(memberships) == {str(r["id"]) for r in sim.racers} and len(memberships) == 100,
      "all 100 simulated racers still belong to exactly one team after founding")
for t in views:
    leaders = [m for m in t["members"] if m["tr"] == 1]
    check(len(leaders) == 1 and len(t["members"]) >= 2,
          f"team {t['name']} keeps exactly one leader and at least two members")
founded_news = [n for n in tp["news"] if n["kind"] == "bot_team_founded"]
check(len(founded_news) == 1 and new_team["name"] in founded_news[0]["text"]
      and founded_news[0]["team_id"] == 17, "bot team founding is announced in team news")
check(any(b["key"] == "founder" for b in tp["badges"]) and any(t["name"] == new_team["name"] for t in views),
      "badge rollup and team views include the new bot-founded team")
# The human-created team on a separate simulator must not be raided by bot founding.
clock_h = [T0]
sim_h = new_sim(tmp, "human_safe.json", clock_h)
hr = sim_h.team_action("create", {"name": "Human Crew", "aid": "1", "creator_name": "Tester", "kind": "human", "creator_sc": 100})
htid = (hr.get("team") or {}).get("id")
hv0 = sim_h.team_views()
apps = find_team(hv0, htid)["applications"]
sim_h.team_action("respond", {"tid": htid, "applicant": apps[0]["aid"], "accept": True, "actor": "1"})
human_roster_before = sorted(m["i"] for m in find_team(sim_h.team_views(), htid)["members"])
for _ in range(3):
    tick_after(sim_h, clock_h, 360)
human_roster_after = sorted(m["i"] for m in find_team(sim_h.team_views(), htid)["members"])
check(human_roster_before == human_roster_after and len(human_roster_before) == 2,
      "bot-founded teams never pull members out of a human-led team")
check(any(t["origin"] == "bot" for t in sim_h.team_views()),
      "bot-founded teams still appear while a human-led team exists")
# Back on the main sim: cycle 3 and 4 are cooldown, cycle 5 founds the second new team.
tick_after(sim, clock, 360)
check(sim.team_play()["stats"]["bot_founded_teams"] == 1, "cycle 3 is inside the bot-founding cooldown")
tick_after(sim, clock, 360)
check(sim.team_play()["stats"]["bot_founded_teams"] == 1, "cycle 4 is still inside the bot-founding cooldown")
tick_after(sim, clock, 360)
tp = sim.team_play()
views = sim.team_views()
check(tp["stats"]["bot_founded_teams"] == 2 and find_team(views, 18)["origin"] == "bot"
      and find_team(views, 18)["founded_cycle"] == 5,
      "cycle 5 founds the second new bot team (id 18) after the 3-cycle cooldown")
check(len({t["name"] for t in views}) == len(views), "bot-founded team names are unique")
check(all_memberships(views) and all(len([m for m in t["members"] if m["tr"] == 1]) == 1 for t in views),
      "rosters stay valid after two bot-founded teams")
# Continue many cycles on a copy to verify the cap and roster invariants over time.
clock_c = [T0]
sim_c = new_sim(tmp, "cap.json", clock_c)
for _ in range(40):
    tick_after(sim_c, clock_c, 360)
tp_c = sim_c.team_play()
views_c = sim_c.team_views()
check(tp_c["stats"]["bot_founded_teams"] == teams.BOT_TEAM_MAX_FOUNDED
      and len(views_c) == 10 + teams.BOT_TEAM_MAX_FOUNDED
      and len(all_memberships(views_c)) == 100,
      "bot-founded teams stop at the configured cap with all racers still on one team each")
bot_ids = sorted(t["id"] for t in views_c if t["origin"] == "bot")
check(bot_ids == list(range(17, 17 + teams.BOT_TEAM_MAX_FOUNDED))
      and len({t["id"] for t in views_c}) == len(views_c)
      and len({t["name"] for t in views_c}) == len(views_c),
      "bot-founded teams get sequential unique ids and names after the initial six")
check(tp_c["stats"]["rivals_races"] == 40 and len(tp_c["rivals"]) == 12,
      "each cycle runs one Team Rivals race and the dashboard keeps the latest 12")

# =========================================================================== team chat rooms
clock = [T0]
sim = new_sim(tmp, "chat.json", clock)
block = team_block(sim)
# Add local account 1 as a human member of Pure Insanity (bot leader auto-accepts).
teams.add_application(block, 2, "1", name="Tester", kind="human", comment="hi", now=clock[0])
code_join, _ = teams.accept_application(block, sim.racers, 2, "1", name="Tester", now=clock[0])
check(code_join == 1, "human account 1 joins team 2 for chat tests")
res = sim.team_action("chat", {"tid": 2, "aid": "9999", "name": "Nobody", "text": "hello"})
check(res.get("code") == -1, "chat post by a non-member is refused (-1)")
res = sim.team_action("chat", {"tid": 999, "aid": "1", "text": "hello"})
check(res.get("code") == 0, "chat post to a missing team is refused (0)")
res = sim.team_action("chat", {"tid": 2, "aid": "1", "text": "   "})
check(res.get("code") == -2, "chat post with an empty message is refused (-2)")
res = sim.team_action("chat", {"tid": 2, "aid": "1", "name": "Tester", "text": "  Hello   team!  "})
msg = res.get("message") or {}
check(res.get("ok") and res.get("code") == 1 and msg.get("text") == "Hello team!" and msg.get("name") == "Tester"
      and msg.get("role") == teams.ROLE_MEMBER and msg.get("role_label") == "Member",
      "team member posts a cleaned chat message with author and role")
check(int(team_block(sim)["chat"]["rooms"]["2"]["total"]) == 1
      and any(b["key"] == "chat_first" for b in find_team(sim.team_views(), 2)["badges"]),
      "first chat message awards the Pit Talk badge")
pending = team_block(sim)["chat"]["pending_replies"]
check(len(pending) == 1 and pending[0]["team_id"] == 2 and pending[0]["due"] > clock[0],
      "a human chat message schedules a delayed bot reply")
tick_after(sim, clock, 1.0)
check(len(team_block(sim)["chat"]["pending_replies"]) == 1, "bot reply is not posted before its due time")
tick_after(sim, clock, 20.0)
check(not team_block(sim)["chat"]["pending_replies"], "scheduled bot reply is consumed once due")
room = next(c for c in sim.team_play()["chat_rooms"] if c["team_id"] == 2)
check(len(room["messages"]) == 2 and room["messages"][-1]["kind"] == "bot"
      and room["messages"][-1]["text"] in teams.BOT_REPLY_LINES
      and room["messages"][-1]["aid"] in {m["i"] for m in find_team(sim.team_views(), 2)["members"]},
      "bot teammate replies in the team chat room as a current member")
check(find_team(sim.team_views(), 2)["members"] and any(str(m["i"]) == "1" and m["kind"] == "human"
      for m in find_team(sim.team_views(), 2)["members"]), "human member stays listed in team views")
# Long message is trimmed to the 240-char limit and badge thresholds fire once.
long_res = sim.team_action("chat", {"tid": 2, "aid": "1", "name": "Tester", "text": "x" * 400})
check(long_res.get("ok") and len(long_res["message"]["text"]) == teams.TEAM_CHAT_MAX_LEN,
      "chat messages are capped at 240 characters")
room_raw = team_block(sim)["chat"]["rooms"]["2"]
room_raw["total"] = 24
r25 = sim.team_action("chat", {"tid": 2, "aid": "1", "name": "Tester", "text": "message 25"})
check(r25.get("ok") and int(room_raw["total"]) == 25
      and any(b["key"] == "chat_25" and b["n"] == 1 for b in find_team(sim.team_views(), 2)["badges"]),
      "25th chat message awards the Motor Mouth badge once")
room_raw["total"] = 99
sim.team_action("chat", {"tid": 2, "aid": "1", "name": "Tester", "text": "message 100"})
b100 = {b["key"]: b for b in find_team(sim.team_views(), 2)["badges"]}
check(int(room_raw["total"]) == 100 and b100.get("chat_100", {}).get("n") == 1
      and b100.get("chat_25", {}).get("n") == 1,
      "100th chat message awards the Pit Radio badge without re-awarding earlier badges")
# Cycle chatter triggers on the next cycle and trims retained messages to the limit.
for _ in range(3):
    tick_after(sim, clock, 360)
raw_msgs = team_block(sim)["chat"]["rooms"]["2"]["messages"]
check(len(raw_msgs) <= teams.TEAM_CHAT_LIMIT and int(team_block(sim)["chat"]["rooms"]["2"]["total"]) > 100,
      "chat rooms keep the latest messages within the history limit while totals keep counting")

# =========================================================================== elections (manual + votes)
clock = [T0]
sim = new_sim(tmp, "election.json", clock)
block = team_block(sim)
teams.add_application(block, 4, "1", name="Tester", kind="human", comment="hi", now=clock[0])
teams.accept_application(block, sim.racers, 4, "1", name="Tester", now=clock[0])
res = sim.team_action("election_start", {"tid": 4, "actor": "9999"})
check(res.get("code") == 0, "election cannot be started by a non-member (0)")
res = sim.team_action("election_start", {"tid": 4, "actor": "1"})
check(res.get("ok") and res.get("code") == 1 and res.get("election", {}).get("team_id") == 4,
      "a member can open a team leadership election")
eid = (res.get("election") or {}).get("id")
check(sim.team_action("election_start", {"tid": 4, "actor": "1"}).get("code") == -1,
      "a second election on the same team is refused while one is open (-1)")
check(sim.team_action("election_vote", {"tid": 4, "actor": "1", "candidate": "nobody"}).get("code") == -3,
      "voting for a non-candidate is refused (-3)")
check(sim.team_action("election_vote", {"tid": 4, "actor": "9999", "candidate": "5035"}).get("code") == 0,
      "voting by a non-member is refused (0)")
tick_after(sim, clock, 2.0)
active = sim.team_play()["elections"]["active"]
check(len(active) == 1 and active[0]["id"] == eid and active[0]["votes_cast"] == 0,
      "no bot votes are cast in the first two seconds of an election")
tick_after(sim, clock, 125.0)
tp = sim.team_play()
check(len(tp["elections"]["active"]) == 1 and tp["elections"]["active"][0]["votes_cast"] == 10
      and tp["elections"]["active"][0]["eligible"] == 11,
      "bots have all voted after ~2 minutes but a human non-voter keeps the election open")
ev = sim.team_action("election_vote", {"tid": 4, "actor": "1", "candidate": "5003"})
check(ev.get("ok") and ev.get("code") == 1 and ev.get("elections_closed"),
      "the human vote is accepted and closes the election once all 11 members have voted")
tp = sim.team_play()
hist = tp["elections"]["history"][0]
check(len(tp["elections"]["active"]) == 0 and hist["id"] == eid and hist["status"] == "decided"
      and hist["votes_cast"] == 11 and hist["eligible"] == 11 and len(hist["votes"]) == 11
      and any(v["voter"] == "1" and v["candidate"] == "5003" for v in hist["votes"]),
      "election history records all 11 votes including the human vote")
t4 = find_team(sim.team_views(), 4)
leaders = [m for m in t4["members"] if m["tr"] == 1]
check(len(leaders) == 1 and str(leaders[0]["i"]) == hist["winner_aid"],
      "election winner is the team's single leader")
check(any(b["key"] == "crew_vote" and b["n"] == 1 for b in t4["badges"]),
      "team election awards the Crew Vote trophy")
# Deadline test: a human member who never votes does not block the result forever.
sim.team_action("election_start", {"tid": 4, "actor": "1"})
eid2 = team_block(sim)["elections"]["active"]["4"]["id"]
tick_after(sim, clock, 125.0)
check(team_block(sim)["elections"]["active"].get("4", {}).get("id") == eid2,
      "open election with a silent human member waits for its deadline")
tick_after(sim, clock, teams.ELECTION_SECONDS)
closed2 = sim.team_play()["elections"]["history"][0]
check(closed2["id"] == eid2 and closed2["votes_cast"] == 10 and closed2["eligible"] == 11,
      "deadline closes the election using the 10 votes cast (bots) and ignores the silent member")
check(any(b["key"] == "crew_vote" and b["n"] == 2 for b in find_team(sim.team_views(), 4)["badges"]),
      "a second election increments the Crew Vote trophy count")
# Tie-break: two equal votes, higher SC wins; crafted via direct pure-function calls.
clock_t = [T0]
sim_t = new_sim(tmp, "tie.json", clock_t)
tb = team_block(sim_t)
teams.add_application(tb, 10, "1", name="Tester", kind="human", comment="", now=clock_t[0])
teams.accept_application(tb, sim_t.racers, 10, "1", name="Tester", now=clock_t[0])
t10 = tb["teams"]["10"]
t10["members"]["1"]["sc"] = 99999  # human Tester outranks all bots on the SC tie-break
teams.start_election(tb, 10, "1", clock_t[0])
t10["members"]["1"]["sc"] = 99999
# Force all votes to tie between Tester ("1") and 5005 in the election's own vote map.
tb["elections"]["active"]["10"]["votes"] = {"1": "1", "5005": "5005", "5015": "1", "5022": "5005", "5027": "1", "5031": "5005"}
# 3-3 tie; remaining bots have not voted, so mark due by moving time past the deadline.
tb["elections"]["active"]["10"]["closes_at"] = clock_t[0] + 1.0
tb["elections"]["active"]["10"]["votes"] = {"1": "1", "5005": "5005", "5015": "1", "5022": "5005", "5027": "1", "5031": "5005"}
clock_t[0] += 2.0
closed_t = teams.advance_elections(tb, sim_t.racers, clock_t[0])
check(len(closed_t) == 1 and closed_t[0]["winner_aid"] == "1"
      and all(c["votes"] == 3 for c in closed_t[0]["candidates"] if c["aid"] in ("1", "5005")),
      "election tie is broken by street credit (human Tester with 99,999 SC wins 3-3)")
check(closed_t[0]["leader_changed"] and tb["teams"]["10"]["members"]["1"]["tr"] == 1,
      "tie-break winner becomes leader when different from the incumbent")

# =========================================================================== badges / trophies in XML + leaderboard
clock = [T0]
sim = new_sim(tmp, "views.json", clock)
sim.team_action("rivals_race", {"team1": 2, "team2": 9, "mode": "heads_up", "seed": "views"})
views = sim.team_views()
win = next(t for t in views if t["wins"] == 1)
g = server.GameState(sim=server.EmbeddedPlayerSim())
g.sim._sim = sim
g.aid, g.username, g.sc = "1", "Tester", 100
info_reply = g.handle_http("getteaminfo", {"tid": [str(win["id"])]})
root = ET.fromstring(grab_d(info_reply))
t_node = root.find("t")
bnodes = t_node.findall("b") if t_node is not None else []
check(t_node is not None and t_node.attrib["i"] == str(win["id"])
      and t_node.attrib["tw"] == "1" and t_node.attrib["tl"] == "0",
      "getteaminfo XML exposes the Team Rivals W-L record in Team HQ")
check(len(bnodes) >= 2 and all(b.attrib.get("i") and b.attrib.get("n") and b.attrib.get("v") == "1" for b in bnodes),
      "team XML includes team badges/trophies as <b i n v/> nodes for the Trophy Room")
win_badge_ids = {str(b["i"]) for b in win["badges"]}
check({b.attrib["i"] for b in bnodes} <= win_badge_ids and "23" in {b.attrib["i"] for b in bnodes},
      "Team Rivals Cup trophy (badge 23) is present in the team XML")
# login badges fixture carries names for team badges too
g.tid_dummy = 0
login = g.login_xml()
check('i="23" n="Team Rivals Cup"' in login and 'i="27" n="Crew Vote"' in login,
      "login badges fixture includes team badge/trophy names for client tooltips")
# Leaderboard: Most Badges and Total Wins reflect team play.
lb = g.handle_http("getleaderboard", {"n": ["ttw"], "p": ["All"]})
lbw = ET.fromstring(grab_d(lb))
rows = lbw.findall("rows/r")
check(lbw.attrib.get("id") == "ttw" and rows and rows[0].attrib["n"] == win["name"] and rows[0].attrib["b"] == "1",
      "leaderboard Total Wins team board shows the Team Rivals winner on top")
lbb = ET.fromstring(grab_d(g.handle_http("getleaderboard", {"n": ["tmb"], "p": ["All"]})))
brows = lbb.findall("rows/r")
check(lbb.attrib.get("id") == "tmb" and brows and int(brows[0].attrib["b"]) >= 2,
      "leaderboard Most Badges team board counts team badges/trophies")
# Dashboard snapshot carries the new team fields and team_play summary.
dash = sim.dashboard()
check("team_play" in dash and dash["team_play"]["stats"]["rivals_races"] == 1
      and dash["team_play"]["rivals"][0]["winner_id"] == win["id"],
      "dashboard snapshot includes the team_play summary")
drow = next(t for t in dash["teams"] if t["id"] == win["id"])
check(drow.get("origin") == "seed" and drow.get("badge_total") == win["badge_total"]
      and drow.get("trophies") == win["trophies"] and drow.get("badges"),
      "dashboard team rows carry origin, badge_total, trophies and badges")
off = dashboard.offline_snapshot(tmp / "views.json", None, now=clock[0])
check(off.get("team_play", {}).get("stats", {}).get("rivals_races") == 1
      and next(t for t in off["teams"] if t["id"] == win["id"])["trophies"] == win["trophies"],
      "offline dashboard snapshot from the save carries the same team_play data")

# =========================================================================== avatar uploads (sim + GameState + stock upload flow)
clock = [T0]
sim = new_sim(tmp, "avatar.json", clock)
cr = sim.team_action("create", {"name": "Crest Crew", "aid": "1", "creator_name": "Tester", "kind": "human", "creator_sc": 100})
tid = (cr.get("team") or {}).get("id")
check(cr.get("ok") and tid == 17, "human leader creates team 17 for avatar tests")
check(sim.team_avatar_bytes(tid) is None, "new team has no uploaded custom crest yet")
check(sim.team_action("avatar_check", {"tid": tid, "actor": "1"}).get("code") == 1
      and sim.team_action("avatar_check", {"tid": tid, "actor": "2"}).get("code") == -1
      and sim.team_action("avatar_check", {"tid": 999, "actor": "1"}).get("code") == 0,
      "avatar_check allows only the leader (1 / -1 / 0)")
check(sim.team_action("set_avatar", {"tid": tid, "actor": "2", "data_b64": "//8="}).get("code") == -1,
      "non-leader avatar upload is refused (-1)")
import base64
not_jpeg = base64.b64encode(b"GIF89a not a jpeg").decode()
big = base64.b64encode(b"\xff\xd8\xff" + b"0" * (teams.AVATAR_MAX_BYTES + 5) + b"\xff\xd9").decode()
check(sim.team_action("set_avatar", {"tid": tid, "actor": "1", "data_b64": not_jpeg}).get("code") == -2,
      "non-JPEG team avatar is refused (-2)")
check(sim.team_action("set_avatar", {"tid": tid, "actor": "1", "data_b64": big}).get("code") == -3,
      "team avatar over 1 MB is refused (-3)")
jpeg = fake_jpeg(800)
up = sim.team_action("set_avatar", {"tid": tid, "actor": "1", "data_b64": base64.b64encode(jpeg).decode()})
check(up.get("ok") and up.get("code") == 1 and up.get("avatar_custom") and up.get("avatar_updated_at") == clock[0],
      "leader uploads a valid JPEG team avatar")
check(sim.team_avatar_bytes(tid) == jpeg, "uploaded avatar bytes are stored next to the save slot")
tview = find_team(sim.team_views(), tid)
check(tview["avatar_custom"] and tview["avatar_updated_at"] == clock[0]
      and any(b["key"] == "custom_crest" for b in tview["badges"]),
      "team view marks the custom crest and awards Own Identity")
# GameState stock-client flow: uploadrequest arms a pending upload, AccountUpload.aspx consumes it.
emb = server.EmbeddedPlayerSim()
emb._sim = new_sim(tmp, "game_avatar.json", [T0])
g = server.GameState(sim=emb)
g.aid, g.username, g.guid, g.sc, g.money = "1", "Tester", "GUID-AVATAR", 100, 5000
g.team_id = 0
res_create = g.team_command("TC", ["TC", "Upload Crew"], accounts=[g])
ctid = dict(res_create[1]).get("id")
check(res_create[0] == "TCRT" and dict(res_create[1]).get("s") == 1 and ctid == 17 and g.team_id == 17,
      "stock TC socket command creates team 17 in the embedded simulator")
reply = g.handle_http("uploadrequest", {"t": ["teamavatars"], "fn": ["mycrest.jpg"], "id": ["17"], "aid": ["1"], "sk": [g.guid]})
check(prop(reply, "s") == "1" and isinstance(g._pending_team_upload, dict) and g._pending_team_upload.get("tid") == 17,
      "uploadrequest approves the team leader and arms the pending crest upload")
reply_bad_type = g.handle_http("uploadrequest", {"t": ["avatars"], "fn": ["x.jpg"], "id": ["17"]})
check(prop(reply_bad_type, "s") == "0", "uploadrequest rejects unsupported avatar types")
g2 = server.GameState(sim=g.sim)
g2.aid, g2.username, g2.guid = "2", "NotLeader", "GUID-OTHER"
g2.team_id = 17
reply_other = g2.handle_http("uploadrequest", {"t": ["teamavatars"], "fn": ["x.jpg"], "id": ["17"]})
check(prop(reply_other, "s") == "-1" and g2._pending_team_upload is None,
      "uploadrequest refuses an account that is not the team leader (-1)")
boundary = "----NittoAvatarBoundary"
multipart = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"Filedata\"; filename=\"mycrest.jpg\"\r\n"
             f"Content-Type: image/jpeg\r\n\r\n").encode("latin-1") + fake_jpeg(900) + f"\r\n--{boundary}--\r\n".encode("latin-1")
status, info = g.accept_team_upload(multipart, f"multipart/form-data; boundary={boundary}")
check(status == 200 and info.get("ok") and info.get("tid") == 17 and info.get("bytes") == 900
      and g._pending_team_upload is None,
      "AccountUpload.aspx multipart file is stored for the pending team upload")
check(g.sim.team_avatar_bytes(17) == fake_jpeg(900), "mock GameState can read back the uploaded crest through the simulator")
status2, _ = g.accept_team_upload(multipart, f"multipart/form-data; boundary={boundary}")
check(status2 == 410, "a second POST without a new uploadrequest is refused (410)")
# Error statuses mirror the stock AvatarUploadBox errors.
g.handle_http("uploadrequest", {"t": ["teamavatars"], "fn": ["bad.jpg"], "id": ["17"]})
status_bad, _ = g.accept_team_upload(b"--B\r\nContent-Disposition: form-data; name=\"Filedata\"; filename=\"bad.jpg\"\r\n\r\nnot a jpeg\r\n--B--\r\n",
                                     "multipart/form-data; boundary=B")
check(status_bad == 408, "non-JPEG multipart upload returns HTTP 408")
g.handle_http("uploadrequest", {"t": ["teamavatars"], "fn": ["huge.jpg"], "id": ["17"]})
status_big, _ = g.accept_team_upload(b"\xff\xd8\xff" + b"0" * (teams.AVATAR_MAX_BYTES + 5) + b"\xff\xd9", "image/jpeg")
check(status_big == 406, "oversized upload returns HTTP 406")
# getteamavatarage reports the custom upload timestamp so cached crests refresh.
ages = g.handle_http("getteamavatarage", {"tids": ["17,2"]})
check("[2,1500000000]" in ages and "[17," in ages
      and "[17,1500000000]" not in ages,
      "getteamavatarage returns the uploaded team's new timestamp and the fixed base for defaults")
g.handle_http("uploadrequest", {"t": ["teamavatars"], "fn": ["again.jpg"], "id": ["17"]})
g.accept_team_upload(multipart, f"multipart/form-data; boundary={boundary}")
check(g.sim.team_avatar_bytes(17) == fake_jpeg(900), "a second upload overwrites the stored crest")

# =========================================================================== persistence
clock = [T0]
sim = new_sim(tmp, "persist.json", clock)
sim.team_action("create", {"name": "Persist Team", "aid": "1", "creator_name": "Tester", "kind": "human", "creator_sc": 100})
sim.team_action("set_avatar", {"tid": 17, "actor": "1", "data_b64": base64.b64encode(fake_jpeg(640)).decode()})
sim.team_action("chat", {"tid": 17, "aid": "1", "name": "Tester", "text": "saved message"})
sim.team_action("election_start", {"tid": 17, "actor": "1"})
tick_after(sim, clock, 360)
tick_after(sim, clock, 360)
before = sim.team_play()
data1 = json.loads((tmp / "persist.json").read_text(encoding="utf-8"))
check(data1["ledger"]["teams"]["version"] == 2 and "rivals" in data1["ledger"]["teams"]
      and "elections" in data1["ledger"]["teams"] and "chat" in data1["ledger"]["teams"],
      "team play state is saved in playersim.json under ledger.teams")
# reload the same save with the same clock: no repair churn
clock2 = [clock[0]]
sim2 = playersim.PlayerSim(save_path=tmp / "persist.json", now_fn=lambda: clock2[0])
check(sim2.loaded_from_save and sim2.ledger["teams"]["version"] == 2, "team play save reloads as version 2")
check(find_team(sim2.team_views(), 17)["avatar_custom"] and sim2.team_avatar_bytes(17) == fake_jpeg(640),
      "custom crest and team survive a save reload")
check(find_team(sim2.team_views(), 17)["name"] == "Persist Team"
      and any(m["text"] == "saved message" for m in team_block(sim2)["chat"]["rooms"].get("17", {}).get("messages", [])),
      "team chat messages survive a save reload")
after = sim2.team_play()
check(after["stats"]["rivals_races"] == before["stats"]["rivals_races"]
      and after["stats"]["bot_founded_teams"] == before["stats"]["bot_founded_teams"]
      and after["stats"]["chat_messages"] == before["stats"]["chat_messages"]
      and after["elections"]["history"] == before["elections"]["history"],
      "Team Rivals, chat, elections and bot-founded teams persist across reloads")
# Ensure a loaded block is not rewritten by repair on the next load.
raw_after = (tmp / "persist.json").read_text(encoding="utf-8")
clock3 = [clock[0] + 1]
sim3 = playersim.PlayerSim(save_path=tmp / "persist.json", now_fn=lambda: clock3[0])
raw_again = (tmp / "persist.json").read_text(encoding="utf-8")
check(json.loads(raw_after)["ledger"]["teams"] == json.loads(raw_again)["ledger"]["teams"],
      "a reloaded team play block is stable (no repair churn in playersim.json)")

# =========================================================================== mock socket Team Rivals panel replies
class _FakeSim:
    def rivals_players(self):
        return [
            {"id": 5035, "name": "PitLanePia", "team_id": 2},
            {"id": 5034, "name": "NitroNora", "team_id": 2},
            {"id": 5032, "name": "RevvinRhett", "team_id": 9},
            {"id": 5038, "name": "LaunchLuca", "team_id": 9},
        ]


class _FakeState:
    team_id = 4

    def __init__(self):
        self.sim = _FakeSim()

    def _team_views(self):
        return [
            {"id": 2, "name": "Pure Insanity", "sc": 50, "members": [{"i": "5035", "n": "PitLanePia", "tr": 1}]},
            {"id": 9, "name": "Bloody Duckies", "sc": 40, "members": [{"i": "5032", "n": "RevvinRhett", "tr": 1}]},
            {"id": 4, "name": "Neon Ronin", "sc": 30, "members": [{"i": "5003", "n": "ClutchCody", "tr": 1}]},
        ]


sent: list[list[tuple[str, object]]] = []
rc = rivals_mod.RivalsClient(lambda fields: sent.append(fields), lambda *a, **k: None, rivals_mod.RivalsService())
rc.bind("GUID-TR", _FakeState())
rc.room_id = 1
check(rc.handles("TRGT") and rc.handles("GTR") and rc.handles("TRPRQ") and rc.handles("TRRQ"),
      "RivalsClient handles the dormant Team Rivals panel commands")
rc.on_command("TRGT", ["TRGT"])
trgt = dict(sent[-1])
check(trgt.get("ac") == "TRGT" and "<t i=\"2\"" in str(trgt.get("d")) and "<t i=\"9\"" in str(trgt.get("d"))
      and "<t i=\"4\"" not in str(trgt.get("d")),
      "TRGT lists opposing teams with 2+ racers in the room (not own team or single-member teams)")
rc.on_command("GTR", ["GTR"])
gtr = dict(sent[-1])
check(gtr.get("ac") == "GTR" and gtr.get("d") == "<queue></queue>", "GTR returns an empty team rivals queue")
rc.on_command("TRPRQ", ["TRPRQ", "9"])
prq = dict(sent[-1])
check(prq.get("ac") == "TRPRQ" and prq.get("s") == 1, "TRPRQ accepts a valid opposing team pre-request")
rc.on_command("TRPRQ", ["TRPRQ", "4"])
check(dict(sent[-1]).get("s") == 0, "TRPRQ refuses challenging your own team")
rc.on_command("TRRQ", ["TRRQ", "9", "5035", "5032", "1", "1", "0", "1", "0"])
trrq = dict(sent[-1])
check(trrq.get("ac") == "TRRQ" and trrq.get("s") == 0 and "dashboard" in str(trrq.get("d")).lower(),
      "TRRQ returns a clear pointer to the Team play dashboard instead of hanging")

# =========================================================================== live HTTP sim + dashboard proxy
clock = [T0]
sim = new_sim(tmp, "http.json", clock)
sim_srv = playersim.create_server("127.0.0.1", 0, sim=sim)
sim_port = sim_srv.server_address[1]
sim_url = f"http://127.0.0.1:{sim_port}"
import threading
th_sim = threading.Thread(target=sim_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
th_sim.start()
try:
    with urllib.request.urlopen(sim_url + "/teams/play", timeout=5) as r:
        play_data = json.loads(r.read().decode("utf-8"))
    check(play_data.get("ok") and play_data["stats"]["teams_total"] == 10, "GET /teams/play returns the team play summary")
    req = urllib.request.Request(sim_url + "/teams/action",
                                 data=json.dumps({"action": "rivals_race", "team1": 2, "team2": 9, "mode": "heads_up"}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        rr = json.loads(r.read().decode("utf-8"))
    check(rr.get("ok") and rr.get("race", {}).get("winner_id") in (2, 9), "POST /teams/action runs a Team Rivals race over HTTP")
    reqc = urllib.request.Request(sim_url + "/teams/action",
                                  data=json.dumps({"action": "create", "name": "HTTP Crew", "aid": "1", "creator_name": "Tester", "kind": "human", "creator_sc": 100}).encode(),
                                  headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(reqc, timeout=5) as r:
        cr_http = json.loads(r.read().decode("utf-8"))
    htid = (cr_http.get("team") or {}).get("id")
    check(cr_http.get("ok") and htid, "team creation works over POST /teams/action")
    reqa = urllib.request.Request(sim_url + "/teams/action",
                                  data=json.dumps({"action": "set_avatar", "tid": htid, "actor": "1", "data_b64": base64.b64encode(fake_jpeg(760)).decode()}).encode(),
                                  headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(reqa, timeout=5) as r:
        ua = json.loads(r.read().decode("utf-8"))
    with urllib.request.urlopen(f"{sim_url}/teams/{htid}/avatar.jpg", timeout=5) as r:
        served = r.read()
        ctype = r.headers.get("Content-Type")
    check(ua.get("ok") and served == fake_jpeg(760) and ctype == "image/jpeg",
          "GET /teams/<id>/avatar.jpg serves the uploaded JPEG with image/jpeg")
    try:
        urllib.request.urlopen(f"{sim_url}/teams/2/avatar.jpg", timeout=5)
        no_avatar_status = 200
    except urllib.error.HTTPError as exc:
        no_avatar_status = exc.code
    check(no_avatar_status == 404, "GET /teams/<id>/avatar.jpg is 404 when no custom crest was uploaded")
    # Dashboard server proxying to the live sim.
    dash_srv = dashboard.create_server("127.0.0.1", 0, sim_url=sim_url, save_path=tmp / "http.json", timeout=2.0)
    dash_port = dash_srv.server_address[1]
    dash_url = f"http://127.0.0.1:{dash_port}"
    th_dash = threading.Thread(target=dash_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    th_dash.start()
    try:
        with urllib.request.urlopen(dash_url + "/", timeout=5) as r:
            html = r.read().decode("utf-8")
        check('id="teamPlayCard"' in html and "function renderTeamPlay" in html and "/api/team_action" in html
              and "Team Rivals races" in html and "Team chat rooms" in html and "Team elections" in html
              and "Badges, trophies" in html,
              "dashboard page contains the Team play card, forms and action JS")
        with urllib.request.urlopen(dash_url + "/data", timeout=5) as r:
            dash_data = json.loads(r.read().decode("utf-8"))
        check(dash_data.get("source") == "live" and dash_data.get("team_play", {}).get("stats", {}).get("rivals_races") == 1,
              "dashboard /data forwards the live team_play summary")
        prox = urllib.request.Request(dash_url + "/api/team_action",
                                     data=json.dumps({"action": "chat", "tid": 2, "aid": "5035", "text": "hello from dashboard test"}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(prox, timeout=5) as r:
            pj = json.loads(r.read().decode("utf-8"))
        check(pj.get("ok") and (pj.get("message") or {}).get("text") == "hello from dashboard test",
              "dashboard POST /api/team_action proxies chat actions to the live simulator")
        with urllib.request.urlopen(f"{dash_url}/teamavatar/{htid}.jpg", timeout=5) as r:
            prox_avatar = r.read()
        check(prox_avatar == fake_jpeg(760), "dashboard /teamavatar/<id>.jpg proxies the uploaded custom crest")
        prox2 = urllib.request.Request(dash_url + "/api/team_action",
                                      data=json.dumps({"action": "rivals_race", "team1": 2, "team2": 9}).encode(),
                                      headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(prox2, timeout=5) as r:
            pj2 = json.loads(r.read().decode("utf-8"))
        check(pj2.get("ok") and pj2.get("race", {}).get("summary"), "dashboard POST /api/team_action can run Team Rivals races")
    finally:
        dash_srv.shutdown()
        dash_srv.server_close()
finally:
    sim_srv.shutdown()
    sim_srv.server_close()
    shutil.rmtree(tmp, ignore_errors=True)

print("TEAM PLAY OK" if not FAILS else f"TEAM PLAY FAILED: {len(FAILS)} check(s)")
sys.exit(1 if FAILS else 0)
