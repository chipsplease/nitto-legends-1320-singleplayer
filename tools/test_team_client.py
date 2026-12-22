"""Offline checks for Team Rivals in the stock client's Team Rivals Strip room.

Run:  python tools/test_team_client.py

Covers: the seeded Team Rivals Strip room (room 2, Race Track area type 8); the
Team Rivals director that plays simulator Team Rivals races in the stock client
(TRRA roster card -> TRA/TRA match cards -> I traces -> R4T lights -> RW match
result -> TRF team result), replay on room entry, skipped races with no viewer,
newcomers joining at match boundaries; the Team Rivals room chat window carrying
the player's simulator team chat room and team election commands (open, status,
vote, tally, results) with the stock GC chat messages.  Uses fakes/tiny timings
only; never touches the live save, the running stack or any game asset.
"""
from __future__ import annotations

import copy
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import economy  # noqa: E402
import rivals as rivals_mod  # noqa: E402

FAILS: list[str] = []
CHECKS = [0]


def check(cond: bool, msg: str) -> None:
    CHECKS[0] += 1
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


FAST = {"poll": 0.02, "roster": 0.06, "attach_grace": 0.01, "preroll": 0.05,
        "lights_after_traces": 0.02, "play_lead": 0.02, "margin": 0.01,
        "match_hold": 0.01, "final_hold": 0.03}


economy.BOT_RACE_LIGHT_LEAD_SECONDS = 0.02   # tiny playback lead so director tests run in milliseconds


def racer(aid: int, name: str, car: int, team: int, rt: float, et: float, ts: float,
          dial: float = 0.0) -> dict:
    return {"id": aid, "name": name, "team_id": team, "car_id": car, "model": 13,
            "model_name": "Scion tC", "color": "1565C0", "sc": 10, "rt": rt, "et": et,
            "ts": ts, "total": round(rt + et, 3), "dial_in": dial, "breakout": False}


def make_race(rid: int = 6, mode: str = "heads_up", winner: str = "team1", tiny: bool = False) -> dict:
    if tiny:
        # Sub-second ET/RT values keep the real-timed playback loop fast in tests.
        if winner == "team1":
            a1 = racer(5003, "ClutchCody", 90003, 4, 0.070, 0.300, 95.0)
            b1 = racer(5011, "SleeperSeth", 90011, 9, 0.065, 0.310, 94.0)
            a2 = racer(5014, "DragDaisy", 90014, 4, 0.074, 0.320, 92.0)
            b2 = racer(5017, "TreadTroy", 90017, 9, 0.068, 0.360, 90.0)
        else:
            a1 = racer(5003, "ClutchCody", 90003, 4, 0.072, 0.310, 95.0)
            b1 = racer(5011, "SleeperSeth", 90011, 9, 0.065, 0.280, 94.0)
            a2 = racer(5014, "DragDaisy", 90014, 4, 0.076, 0.320, 92.0)
            b2 = racer(5017, "TreadTroy", 90017, 9, 0.068, 0.300, 90.0)
    else:
        a1 = racer(5003, "ClutchCody", 90003, 4, 0.700, 13.900, 95.0)
        b1 = racer(5011, "SleeperSeth", 90011, 9, 0.650, 14.100, 94.0)
        a2 = racer(5014, "DragDaisy", 90014, 4, 0.740, 14.200, 92.0)
        b2 = racer(5017, "TreadTroy", 90017, 9, 0.680, 14.600, 90.0)
    if mode == "bracket":
        a1["dial_in"], b1["dial_in"] = 13.444, 15.675
        a2["dial_in"], b2["dial_in"] = 14.693, 15.411
    side1 = "a" if winner == "team1" else "b"
    side2 = side1
    t1_time = round(a1["total"] + a2["total"], 3)
    t2_time = round(b1["total"] + b2["total"], 3)
    t1 = {"id": 4, "name": "Neon Ronin", "color": "1E88E5", "match_wins": 2 if winner == "team1" else 0,
          "total_time": t1_time, "wins_before": 0, "losses_before": 0, "wins_after": 1, "losses_after": 0}
    t2 = {"id": 9, "name": "Bloody Duckies", "color": "1565C0", "match_wins": 2 if winner == "team2" else 0,
          "total_time": t2_time, "wins_before": 0, "losses_before": 0, "wins_after": 0, "losses_after": 1}
    win_team, lose_team = (t1, t2) if winner == "team1" else (t2, t1)
    return {"id": rid, "at": 100.0, "cycle": 9, "mode": mode, "team1": t1, "team2": t2,
            "winner_id": win_team["id"], "winner_name": win_team["name"],
            "loser_id": lose_team["id"], "loser_name": lose_team["name"], "score": "2-0",
            "matches": [
                {"slot": 1, "a": a1, "b": b1, "winner_side": side1,
                 "winner_id": (a1 if side1 == "a" else b1)["id"],
                 "margin": round(abs(a1["total"] - b1["total"]), 3)},
                {"slot": 2, "a": a2, "b": b2, "winner_side": side2,
                 "winner_id": (a2 if side2 == "a" else b2)["id"],
                 "margin": round(abs(a2["total"] - b2["total"]), 3)},
            ],
            "clean_sweep": True,
            "summary": "Team Rivals: %s beat %s 2-0 (2 matches, %s)." % (
                win_team["name"], lose_team["name"], "bracket" if mode == "bracket" else "heads-up")}


def wait_until(fn, timeout: float = 4.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.01)
    return bool(fn())


# ============================================================ seeded room + area list
service = rivals_mod.RivalsService()
check(1 in service.rooms and 2 in service.rooms and service.next_room == 3,
      "RivalsService seeds Rivals Strip (1) and Team Rivals Strip (2); next_room is 3")
r2 = service.rooms[2]
check(r2["name"] == "Team Rivals Strip" and int(r2["rt"]) == 8 and int(r2["id"]) == 2,
      "room 2 is the Team Rivals Strip room in Race Track area type 8")
made = service.create_room("Test Room")
check(int(made["id"]) == 3 and int(made["rt"]) == 5, "create_room still defaults to Rivals Strip (rt 5) with next id 3")


def parse_props(fields: list[tuple[str, object]]) -> dict:
    d: dict[str, object] = {}
    for k, v in fields:
        d[k] = v
    return d


class Viewer:
    """Minimal stand-in for a RivalsClient watching room 2."""

    def __init__(self, name: str = "viewer"):
        self.name = name
        self.closed = False
        self.room_id = 2
        self.state = object()
        self.team_room_ready = True
        self.sent: list[dict] = []
        self.gcs: list[tuple] = []
        self.team_roster_ids: set[int] = set()
        self.roster_events: list[list[int]] = []

    def sync_team_roster(self, entries):
        desired = {int(p["id"]): p for p in (entries or []) if isinstance(p, dict) and p.get("id") is not None}
        if set(desired) != self.team_roster_ids:
            self.roster_events.append(sorted(desired))
        self.team_roster_ids = set(desired)

    def send(self, fields):
        self.sent.append(parse_props(fields))

    def send_gc(self, username, message, class_num=None, role=None):
        self.gcs.append((username, message, class_num, role))

    def acs(self) -> list[str]:
        return [str(m.get("ac")) for m in self.sent]

    def of(self, ac: str) -> list[dict]:
        return [m for m in self.sent if m.get("ac") == ac]


# ============================================================ XML builders
race_hu = make_race(6, "heads_up", "team1")
chal = rivals_mod.team_rivals_challenge_xml(race_hu, 30, 20)
cm = ET.fromstring(chal)
check(cm.tag == "m" and cm.attrib["id"] == "6" and cm.attrib["h"] == "1" and cm.attrib["r"] == "0"
      and cm.attrib["b"] == "0" and cm.attrib["ti1"] == "4" and cm.attrib["ti2"] == "9"
      and cm.attrib["sc1"] == "30" and cm.attrib["sc2"] == "20",
      "challenge XML root: id, heads-up flag h=1, friendly r=0 b=0, team ids and SC dials")
check(len(cm) == 2 and cm[0].tag == "r" and cm[0].attrib["ai1"] == "5003" and cm[0].attrib["ai2"] == "5011"
      and cm[0].attrib["aci1"] == "90003" and cm[0].attrib["aci2"] == "90011"
      and cm[1].attrib["ai1"] == "5014" and cm[1].attrib["ai2"] == "5017",
      "challenge XML carries one <r> per match: both racers' account ids and car ids (lane order)")
race_br = make_race(7, "bracket", "team2")
check(ET.fromstring(rivals_mod.team_rivals_challenge_xml(race_br)).attrib["h"] == "0",
      "bracket race challenge XML sets h=0 (isBracket in the client)")
tra_hu = ET.fromstring(rivals_mod.team_rivals_tra_xml(race_hu, race_hu["matches"][0], -1))
check(tra_hu.tag == "race" and tra_hu.attrib["r1id"] == "5003" and tra_hu.attrib["r2id"] == "5011"
      and tra_hu.attrib["r1cid"] == "90003" and tra_hu.attrib["r2cid"] == "90011"
      and tra_hu.attrib["b1"] == "-1" and tra_hu.attrib["b2"] == "-1" and tra_hu.attrib["td"] == "-1"
      and tra_hu.attrib["sc1"] == "10" and tra_hu.attrib["sc2"] == "10",
      "TRA XML: match racers, cars, dial-ins (-1 heads-up), SC and running score td")
tra_br = ET.fromstring(rivals_mod.team_rivals_tra_xml(race_br, race_br["matches"][0], 1))
check(tra_br.attrib["b1"] == "13.444" and tra_br.attrib["b2"] == "15.675" and tra_br.attrib["td"] == "1",
      "TRA XML for a bracket race carries both dial-ins (client shows them and applies bracket lag)")
rw = ET.fromstring(rivals_mod.team_rivals_rw_xml(race_hu["matches"][1], 0, 528, 528))
check(rw.tag == "result" and rw.attrib["wid"] == "5014" and rw.attrib["tt1"] == "0" and rw.attrib["tt2"] == "528"
      and rw.attrib["td"] == "528" and rw.attrib["et1"] == "14.200" and rw.attrib["et2"] == "14.600"
      and rw.attrib["c1"] == "0" and rw.attrib["m1"] == "0",
      "RW match result XML: winner racer id, tt gap on the winner lane, td sign for team2, zeros for money/SC")
trf = ET.fromstring(rivals_mod.team_rivals_trf_xml(race_br, 391))
check(trf.tag == "m" and trf.attrib["id"] == "7" and trf.attrib["wid"] == "9" and trf.attrib["ti1"] == "4"
      and trf.attrib["ti2"] == "9" and trf.attrib["td"] == "391" and len(trf) == 2
      and trf[0].attrib["rt1"] == "0.700" and trf[0].attrib["et2"] == "14.100"
      and trf[0].attrib["bt1"] == "13.444" and trf[0].attrib["ts2"] == "94.00",
      "TRF team result XML: winning team id, both team ids, win gap and per-match RT/ET/TS/dial-in")


# ============================================================ director playback
class DirSim:
    def __init__(self, races):
        self.tp = {"rivals": copy.deepcopy(races)}

    def team_play(self):
        return copy.deepcopy(self.tp)

    def teams(self):
        return [{"id": 4, "sc": 30}, {"id": 9, "sc": 20}]


r5 = make_race(5, "heads_up", "team2", tiny=True)
r5["summary"] = "Team Rivals: Bloody Duckies beat Neon Ronin 2-0 (2 matches, heads-up)."
r6 = make_race(6, "heads_up", "team1", tiny=True)
r7_br = make_race(7, "bracket", "team2", tiny=True)
sim = DirSim([r5])
svc = rivals_mod.RivalsService()
director = rivals_mod.TeamRivalsDirector(svc, lambda: sim, lambda *a, **k: None, timings=FAST)
svc.team_director = director
got = director.poll_once()
check(got == [] and director.last_race_id == 5 and int(director.latest_race["id"]) == 5
      and not director.pending and director.hosted == 0,
      "director baselines existing races without replaying them; keeps the latest for room-entry replay")
v_a = Viewer("A")
svc.add_client(svc.rooms[2], v_a)
sim.tp = {"rivals": [copy.deepcopy(r6), copy.deepcopy(r5)]}
got = director.poll_once()
check([int(r["id"]) for r in got] == [6] and director.last_race_id == 6 and bool(director.pending) or director._host_thread is not None,
      "poll_once queues a newly recorded simulator Team Rivals race")
check(wait_until(lambda: len(svc.team_races_log) >= 1 and director.current is None
                 and (director._host_thread is None or not director._host_thread.is_alive())),
      "director hosts the race to the ready viewer in the Team Rivals Strip room")
acs = v_a.acs()
check(acs == ["TRRA", "TRA", "I", "I", "R4T", "RW", "TRA", "I", "I", "R4T", "RW", "TRF"],
      f"stock race sequence for a 2-match race: TRRA, then TRA/I/I/R4T/RW per match, then TRF (got {acs})")
p6 = [5003, 5011, 5014, 5017]
check(v_a.roster_events == [p6, []] and director.summary()["active_racer_ids"] == []
      and svc.team_races_log[0]["racer_ids"] == p6,
      f"Team Rivals Strip room list: the 4 match racers enter for race 6 and leave after the result; record lists them (events={v_a.roster_events})")
trra = ET.fromstring(str(v_a.of("TRRA")[0]["d"]))
check(trra.tag == "m" and trra.attrib["id"] == "6" and trra.attrib["h"] == "1" and trra.attrib["ti1"] == "4"
      and trra.attrib["ti2"] == "9" and trra.attrib["sc1"] == "30" and trra.attrib["sc2"] == "20"
      and int(v_a.of("TRRA")[0]["t"]) == 30,
      "TRRA carries the roster/cars challenge card with both team SC dials and response time t=30")
tras = [ET.fromstring(str(m["d"])) for m in v_a.of("TRA")]
check([t.attrib["r1id"] for t in tras] == ["5003", "5014"] and [t.attrib["r2id"] for t in tras] == ["5011", "5017"]
      and [t.attrib["td"] for t in tras] == ["0", "-1"],
      "each match gets its own TRA with that match's racers; td is the running match-wins margin before it")
ims = [ET.fromstring(str(m["d"])) for m in v_a.of("I")]
check(len(ims) == 4 and [i.attrib["r"] for i in ims] == ["1", "2", "1", "2"] and all(i.attrib["t"] == "0" for i in ims),
      "two I interpolated traces per match (lane 1 then lane 2, t=0)")
m1_traces = economy.race_traces({"rt": 0.070, "et": 0.300}, {"rt": 0.065, "et": 0.310})
got_r1 = [float(x) for x in ims[0].attrib["d"].split(",")]
check(len(got_r1) == len(m1_traces["r1"]) and abs(got_r1[-1] - float(m1_traces["r1"][-1])) < 0.05
      and got_r1[0] == round(economy.BOT_RACE_STAGED_DISTANCE, 2),
      "I traces are the economy race_delay_samples arrays for that match's RT/ET (staged at -13 ft, ending past 1320 ft)")
r4ts = v_a.of("R4T")
check(len(r4ts) == 2 and all(int(m.get("td")) == 0 and "guid" not in m for m in r4ts)
      and v_a.of("R3") == [],
      "R4T spectator tree lights per match with td=0 and no R3 player timer (progress gauge stays hidden)")
rws = [ET.fromstring(str(m["d"])) for m in v_a.of("RW")]
check(len(rws) == 2 and all(r.tag == "result" for r in rws)
      and rws[0].attrib["wid"] == "5003" and rws[1].attrib["wid"] == "5014"
      and int(rws[0].attrib["td"]) < 0 and int(rws[1].attrib["td"]) < 0
      and rws[0].attrib["rt1"] == "0.070" and rws[0].attrib["et2"] == "0.310"
      and rws[1].attrib["rt1"] == "0.074" and rws[1].attrib["et2"] == "0.360",
      "RW match results: winners are the winning-side racers; td negative while team 1 wins; RT/ET from the race record")
trf_m = ET.fromstring(str(v_a.of("TRF")[0]["d"]))
check(trf_m.attrib["wid"] == "4" and trf_m.attrib["ti1"] == "4" and trf_m.attrib["ti2"] == "9"
      and int(trf_m.attrib["td"]) >= 0 and len(trf_m) == 2,
      "TRF names the winning team (4), both teams, and lists every match for the stock teamRivWin screen")
check(any("Team Rivals: Neon Ronin beat Bloody Duckies 2-0" in str(g[1]) and g[3] == "admin" for g in v_a.gcs),
      "race summary is posted to the room chat window as a red Team Rivals line")
rec = svc.team_races_log[0]
check(rec["race_id"] == 6 and rec["matches_played"] == 2 and rec["completed"] is True and rec["replay"] is False
      and svc.team_results and "Neon Ronin beat Bloody Duckies" in svc.team_results[-1],
      "hosted race is logged with race id, matches played, completion and result line")
check(v_a.room_id == 2 and all(v_a.gcs), "viewer stays in room 2 throughout")
v_a.room_id = 1
director.stop()
check(not director.is_running(), "director stops cleanly")


# ============================================================ bracket playback + no-viewer skip + replay on entry
sim2 = DirSim([copy.deepcopy(r5)])
svc2 = rivals_mod.RivalsService()
dir2 = rivals_mod.TeamRivalsDirector(svc2, lambda: sim2, lambda *a, **k: None, timings=FAST)
svc2.team_director = dir2
dir2.poll_once()
sim2.tp = {"rivals": [copy.deepcopy(r7_br), copy.deepcopy(r5)]}   # race 7 bracket, no viewer in room 2
got = dir2.poll_once()
check([int(r["id"]) for r in got] == [7], "director sees new bracket race 7 while the room is empty")
check(wait_until(lambda: dir2._host_thread is None or not dir2._host_thread.is_alive()),
      "no-viewer job finishes without hanging")
time.sleep(0.05)
check(not svc2.team_races_log and dir2.hosted == 0 and int(dir2.latest_race["id"]) == 7
      and int(dir2.last_race_id) == 7 and not dir2.pending,
      "race with nobody in the Team Rivals Strip is skipped (logged as latest replay only, not counted as hosted)")
v_b = Viewer("B")
svc2.add_client(svc2.rooms[2], v_b)
dir2.request_replay_for(v_b)
check(wait_until(lambda: len(svc2.team_races_log) >= 1 and dir2.current is None),
      "entering the idle Team Rivals Strip replays the latest race")
bacs = v_b.acs()
check(bacs == ["TRRA", "TRA", "I", "I", "R4T", "RW", "TRA", "I", "I", "R4T", "RW", "TRF"],
      f"replay uses the same full stock sequence (got {bacs})")
check(v_b.roster_events == [p6, []] and dir2.summary()["active_racer_ids"] == [],
      "replayed race also adds only its 4 match racers to the room and removes them after the result")
btras = [ET.fromstring(str(m["d"])) for m in v_b.of("TRA")]
check(btras[0].attrib["b1"] == "13.444" and btras[0].attrib["b2"] == "15.675"
      and btras[1].attrib["b1"] == "14.693" and btras[1].attrib["b2"] == "15.411",
      "bracket replay sends both dial-ins per match in TRA (stock race view shows DIAL IN and staggers the tree)")
brws = [ET.fromstring(str(m["d"])) for m in v_b.of("RW")]
check(brws[0].attrib["wid"] == "5011" and int(brws[0].attrib["td"]) > 0 and brws[1].attrib["wid"] == "5017",
      "bracket replay: team 2's racers win both matches; RW td positive for team 2")
btrf = ET.fromstring(str(v_b.of("TRF")[0]["d"]))
check(btrf.attrib["wid"] == "9" and btrf[0].attrib["bt1"] == "13.444" and btrf[0].attrib["bt2"] == "15.675",
      "bracket TRF names team 9 as winner and carries each match's dial-in")
rec2 = svc2.team_races_log[0]
check(rec2["race_id"] == 7 and rec2["replay"] is True and dir2.replays == 1 and dir2.hosted == 1,
      "replay is recorded separately (replay true, replays 1, hosted 1)")
v_b.room_id = 1
dir2.stop()


# ============================================================ newcomer joins at a match boundary + pending queue
SLOW = dict(FAST)
SLOW.update({"roster": 0.20, "preroll": 0.20, "match_hold": 0.02, "final_hold": 0.02})
sim3 = DirSim([copy.deepcopy(r5)])
svc3 = rivals_mod.RivalsService()
dir3 = rivals_mod.TeamRivalsDirector(svc3, lambda: sim3, lambda *a, **k: None, timings=SLOW)
svc3.team_director = dir3
dir3.poll_once()
v_c = Viewer("C")
svc3.add_client(svc3.rooms[2], v_c)
r8 = make_race(8, "heads_up", "team2", tiny=True)
r9 = make_race(9, "heads_up", "team1", tiny=True)
sim3.tp = {"rivals": [copy.deepcopy(r8), copy.deepcopy(r5)]}
dir3.poll_once()
time.sleep(0.06)
check(dir3.current is not None and int(dir3.current["id"]) == 8
      and dir3.summary()["active_racer_ids"] == p6
      and v_c.roster_events and v_c.roster_events[-1] == p6,
      f"while race 8 is playing its 4 match racers are the active Team Rivals Strip roster (events={v_c.roster_events})")
v_d = Viewer("D")
svc3.add_client(svc3.rooms[2], v_d)
# race 9 arrives while race 8 is still being hosted: it must wait in the queue.
sim3.tp = {"rivals": [copy.deepcopy(r9), copy.deepcopy(r8), copy.deepcopy(r5)]}
got = dir3.poll_once()
check([int(r["id"]) for r in got] == [9], "a second new race while one is hosting is queued, not dropped")
check(wait_until(lambda: len(svc3.team_races_log) >= 2 and dir3.current is None, timeout=8.0),
      "queued race is hosted after the current one finishes")
dacs = v_d.acs()
check(dacs[:3] == ["TRRA", "TRA", "I"] and len(v_d.of("R4T")) >= 1
      and all(int(m.get("td")) == 0 and "guid" not in m for m in v_d.of("R4T"))
      and v_d.of("R3") == [] and dacs.count("TRF") == 2,
      f"client entering during the roster intro is picked up at the first match boundary of the live race, starting with TRRA and match 1 (got {dacs[:6]})")
ids = [r["race_id"] for r in svc3.team_races_log]
check(ids == [8, 9], f"both races logged in order (got {ids})")
cacs = v_c.acs()
check(cacs.count("TRRA") == 2 and cacs.count("TRF") == 2, "original viewer gets the full sequence for both races")
v_c.room_id = 1
v_d.room_id = 1
dir3.stop()


# ============================================================ team room chat + elections in the stock chat window
class FakeTeamSim:
    def __init__(self):
        self.actions: list[tuple[str, dict]] = []
        self.tp = {"chat_rooms": [], "elections": {"active": [], "history": []}}
        self.codes = {"chat": 1, "election_start": 1, "election_vote": 1}

    def team_action(self, action, payload=None):
        self.actions.append((str(action), dict(payload or {})))
        code = self.codes.get(action, 1)
        out = {"ok": code == 1, "code": code}
        p = dict(payload or {})
        if action == "election_start" and code == 1:
            out["election"] = {"id": 9}
            if not any(int(e.get("team_id", 0)) == int(p.get("tid", 0) or 0) for e in self.tp["elections"]["active"]):
                self.tp["elections"]["active"] = [{
                    "id": 9, "team_id": int(p.get("tid", 0) or 0), "team_name": "Tester Playground",
                    "closes_in": 240, "votes_cast": 0, "eligible": 2,
                    "candidates": [{"aid": "5013", "name": "HemiHazel", "votes": 0},
                                   {"aid": "1", "name": "Tester", "votes": 0}],
                }]
        if action == "election_vote":
            out["candidate"] = p.get("candidate")
            if code == 1:
                for e in self.tp["elections"]["active"]:
                    if int(e.get("team_id", 0)) == int(p.get("tid", 0) or 0):
                        for c in e["candidates"]:
                            c["votes"] = 1 if str(c["aid"]) == str(p.get("candidate")) else 0
                        e["votes_cast"] = 1
        return out

    def team_play(self):
        return copy.deepcopy(self.tp)


class FakeTeamState:
    aid = "1"
    username = "Tester"

    def __init__(self, sim, team_id=13, team_name="Tester Playground"):
        self.sim = sim
        self.team_id = team_id
        self.team_name = team_name
        self.team_role = 1
        self.username = "Tester"

    def reconcile_team(self):
        return bool(self.team_id)


def make_rc(sim, state=None):
    sent: list[dict] = []
    rc = rivals_mod.RivalsClient(lambda fields: sent.append(parse_props(fields)), lambda *a, **k: None,
                                 rivals_mod.RivalsService())
    rc.bind("GUID-TEAM-CLIENT", state or FakeTeamState(sim))
    return rc, sent


tsim = FakeTeamSim()
tsim.tp["chat_rooms"] = [{
    "team_id": 13, "team_name": "Tester Playground", "message_count": 12,
    "messages": [{"id": 54, "name": "HemiHazel", "text": "Who's running the strip tonight?", "kind": "bot"},
                 {"id": 55, "name": "Tester", "text": "Hello from the dashboard!", "kind": "human"},
                 {"id": 56, "name": "HemiHazel", "text": "Red light on me last run.", "kind": "bot"}],
}]
tsim.tp["elections"]["history"] = [{"id": 7, "team_id": 13, "winner_name": "Tester", "leader_changed": False,
                                    "votes_cast": 2, "previous_leader_name": ""}]
rc, sent = make_rc(tsim)
rc.room_id = 2
rc.room_ready = True
rc.team_room_ready = True
check(rc._sync_team_membership() == 13 and rc.team_chat_tid == 13 and rc.team_chat_name == "Tester Playground",
      "entering the Team Rivals Strip reconciles the player's simulator team membership")
rc._team_room_tick(tsim.tp, first=True)
gcs = [(m.get("m"), m.get("u"), m.get("c")) for m in sent if m.get("ac") == "GC"]
check(len(gcs) == 4 and all(c == 7 for _, _, c in gcs[:1]),
      f"first team room tick sends one admin banner and the latest history lines as GC (got {len(gcs)})")
check("Team chat: Tester Playground" in str(gcs[0][0]) and "vote" in str(gcs[0][0]).lower(),
      "banner names the team chat room and explains the vote/call election commands")
check("HemiHazel" in str(gcs[1][1]) and "Who's running the strip tonight?" in str(gcs[1][0])
      and "Tester" in str(gcs[2][1]) and "Hello from the dashboard!" in str(gcs[2][0])
      and "Red light on me" in str(gcs[3][0]) and all(c == 6 for _, _, c in gcs[1:]),
      "history shows the last team chat messages in the stock chat window with member colour")
check(not any("Election #7 result" in str(m.get("m")) for m in sent),
      "old decided elections from before entry are not re-announced as new results")
sent.clear()
tsim.tp["chat_rooms"][0]["messages"].append({"id": 57, "name": "HemiHazel", "text": "I'm in for the next run.", "kind": "bot"})
tsim.tp["elections"]["active"] = [{
    "id": 9, "team_id": 13, "team_name": "Tester Playground", "closes_in": 220, "votes_cast": 0, "eligible": 2,
    "candidates": [{"aid": "5013", "name": "HemiHazel", "role_label": "Member", "votes": 0},
                   {"aid": "1", "name": "Tester", "role_label": "Leader", "votes": 0}],
}]
rc._team_room_tick(tsim.tp, first=False)
texts = [str(m.get("m")) for m in sent if m.get("ac") == "GC"]
check(any("I'm in for the next run." in t for t in texts), "new team chat messages (bot chatter/replies) are pushed as GC")
check(sum("Election #9 is open for Tester Playground" in t for t in texts) == 1
      and any("Candidates: HemiHazel, Tester" in t for t in texts) and any("vote <name>" in t for t in texts),
      "a newly opened team election is announced in the chat window with candidates and voting hint")
sent.clear()
rc._team_room_tick(tsim.tp, first=False)
check(not [m for m in sent if m.get("ac") == "GC"], "ticking again with unchanged chat/election data sends nothing")
tsim.tp["elections"]["active"][0]["votes_cast"] = 1
tsim.tp["elections"]["active"][0]["candidates"][1]["votes"] = 1
rc._team_room_tick(tsim.tp, first=False)
texts = [str(m.get("m")) for m in sent if m.get("ac") == "GC"]
check(len(texts) == 1 and "Election #9 tally: HemiHazel 0, Tester 1 (1/2 voted" in texts[0] and "s left" in texts[0],
      f"changed votes push exactly one live tally line (got {texts})")
sent.clear()
tsim.tp["elections"]["active"] = []
tsim.tp["elections"]["history"].insert(0, {"id": 9, "team_id": 13, "winner_name": "Tester",
                                           "leader_changed": False, "votes_cast": 2,
                                           "previous_leader_name": "Tester"})
rc._team_room_tick(tsim.tp, first=False)
texts = [str(m.get("m")) for m in sent if m.get("ac") == "GC"]
check(len(texts) == 1 and "Election #9 result: Tester stays leader of Tester Playground (2 votes cast)." in texts[0],
      f"a decided election posts its result in the chat window (got {texts})")
sent.clear()
tsim.tp["elections"]["history"].insert(0, {"id": 10, "team_id": 13, "winner_name": "HemiHazel",
                                           "leader_changed": True, "votes_cast": 2,
                                           "previous_leader_name": "Tester"})
rc._team_room_tick(tsim.tp, first=False)
texts = [str(m.get("m")) for m in sent if m.get("ac") == "GC"]
check(any("HemiHazel is the new leader of Tester Playground, replacing Tester" in t for t in texts),
      "a leader change is announced by name in the chat window")

# --- SRC in room 2: chat messages and election commands go to the simulator ---
tsim.actions.clear()
tsim.codes = {"chat": 1, "election_start": 1, "election_vote": 1}
sent.clear()
rc.on_src(["SRC", urllib.parse.quote("Hey team, testing from the stock client!")])
check(tsim.actions and tsim.actions[-1] == ("chat", {"tid": 13, "aid": "1", "name": "Tester",
                                                    "text": "Hey team, testing from the stock client!"}),
      "typing in the Team Rivals room chat posts to the simulator team chat room as the player")
check(not sent, "the chat post itself is not echoed directly (the team room poller shows the stored message once)")
rc.on_src(["SRC", urllib.parse.quote("call election")])
check(tsim.actions[-1][0] == "election_start" and tsim.actions[-1][1]["tid"] == 13
      and tsim.actions[-1][1]["actor"] == "1" and tsim.actions[-1][1]["name"] == "Tester",
      "typing 'call election' opens a team election for the player's team")
gc = [str(m.get("m")) for m in sent if m.get("ac") == "GC"]
check(any("Election #9 opened for Tester Playground" in t for t in gc), "'call election' confirms the opened election in chat")
sent.clear()
rc.on_src(["SRC", urllib.parse.quote("election")])
gc = [str(m.get("m")) for m in sent if m.get("ac") == "GC"]
check(any("Election #9: HemiHazel (0), Tester (0). 0/2 voted, 240 s left. Type 'vote <name>'." in t for t in gc),
      f"'election' prints the candidates, votes cast and time left (got {gc})")
sent.clear()
tsim.actions.clear()
rc.on_src(["SRC", urllib.parse.quote("vote HemiHazel")])
check(tsim.actions and tsim.actions[-1] == ("election_vote", {"tid": 13, "actor": "1", "candidate": "5013"}),
      "'vote HemiHazel' casts an election_vote for that candidate's aid")
gc = [str(m.get("m")) for m in sent if m.get("ac") == "GC"]
check(any("Vote recorded for HemiHazel in election #9" in t for t in gc)
      and any("change it until the election closes" in t for t in gc),
      "vote confirmation explains the vote can be changed until the election closes")
sent.clear()
tsim.actions.clear()
rc.on_src(["SRC", urllib.parse.quote("vote Tester")])
check(tsim.actions and tsim.actions[-1][1]["candidate"] == "1",
      "voting by account id works and re-voting is passed to the simulator (change vote)")
sent.clear()
tsim.actions.clear()
rc.on_src(["SRC", urllib.parse.quote("vote Nobody")])
check(not tsim.actions and any("Candidates: HemiHazel, Tester" in str(m.get("m")) for m in sent if m.get("ac") == "GC"),
      "an unknown candidate gets the candidate list and casts no vote")
tsim.codes["election_vote"] = -2
sent.clear()
rc.on_src(["SRC", urllib.parse.quote("vote Tester")])
check(any("That election just closed." in str(m.get("m")) for m in sent if m.get("ac") == "GC"),
      "a closed-election reply is explained in chat")
tsim.codes["election_vote"] = 1
sent.clear()
tsim.actions.clear()
tsim.tp["elections"]["active"] = []
rc.on_src(["SRC", urllib.parse.quote("vote Tester")])
check(not tsim.actions and any("No team election is open" in str(m.get("m")) for m in sent if m.get("ac") == "GC"),
      "voting with no open election explains how to open one and calls no action")
sent.clear()
rc.on_src(["SRC", urllib.parse.quote("help")])
check(any("Team chat commands" in str(m.get("m")) for m in sent if m.get("ac") == "GC"),
      "'help' lists the team chat commands in the stock chat window")
tsim.codes["chat"] = -1
sent.clear()
rc.on_src(["SRC", urllib.parse.quote("not allowed")])
check(any("you are not a member of that team" in str(m.get("m")) for m in sent if m.get("ac") == "GC"),
      "a refused chat post (not a member) produces an explanatory system line")
tsim.codes["chat"] = 1
rc.on_src(["SRC", urllib.parse.quote("   ")])
check(len(tsim.actions) == 1, "blank chat input does nothing")

# --- player not on a team ---
tsim2 = FakeTeamSim()
rc2, sent2 = make_rc(tsim2, FakeTeamState(tsim2, team_id=0, team_name=""))
rc2.room_id = 2
rc2._team_room_tick(tsim2.tp, first=True)
gc = [str(m.get("m")) for m in sent2 if m.get("ac") == "GC"]
check(len(gc) == 1 and "not on a team" in gc[0], "no team: room chat explains that team chat/elections need a team")
sent2.clear()
rc2.on_src(["SRC", urllib.parse.quote("hello")])
check(not tsim2.actions and any("Only team members" in str(m.get("m")) for m in sent2 if m.get("ac") == "GC"),
      "no team: posting in the room chat does not call the simulator")

# --- GTR in room 2: immediate queue reply, then LRCU push + chat thread; room 1 unchanged ---
tsim3 = FakeTeamSim()
rc3, sent3 = make_rc(tsim3)
rc3.room_id = 2
rc3.service.add_client(rc3.service.rooms[2], rc3)
rc3.on_command("GTR", ["GTR"])
check(rc3.room_ready and rc3.team_room_ready and rc3._team_thread is not None
      and sent3[-1].get("ac") == "GTR" and sent3[-1].get("d") == "<queue></queue>",
      "GTR in the Team Rivals Strip replies with an empty team-rivals queue and marks the room ready")
check(wait_until(lambda: any(m.get("ac") == "LRCU" for m in sent3), timeout=2.0),
      "the users list (LRCU) is pushed shortly after GTR so the stock room can fetch team info and build its lists")
rc3.close()
rc1, sent1 = make_rc(FakeTeamSim())
rc1.room_id = 1
rc1.on_command("GTR", ["GTR"])
check(sent1[-1].get("ac") == "GTR" and sent1[-1].get("d") == "<queue></queue>" and not rc1.team_room_ready,
      "GTR outside the Team Rivals Strip keeps the old queue reply and does not start team room chat")


# --- room 2 roster: only humans plus racers in the active match; full LRCU snapshots add/remove them ---
svc_r = rivals_mod.RivalsService()
dir_r = rivals_mod.TeamRivalsDirector(svc_r, None, lambda *a, **k: None, timings=FAST)
svc_r.team_director = dir_r
sink_r: list[dict] = []
rc_human = rivals_mod.RivalsClient(lambda fields: sink_r.append(parse_props(fields)), lambda *a, **k: None, svc_r)
rc_human.bind("HUMAN", FakeTeamState(tsim))
rc_human.room_id = 2
svc_r.add_client(svc_r.rooms[2], rc_human)
sink_v: list[dict] = []
rc_view = rivals_mod.RivalsClient(lambda fields: sink_v.append(parse_props(fields)), lambda *a, **k: None, svc_r)
rc_view.bind("VIEW", FakeTeamState(tsim))
rc_view.room_id = 2
room2 = svc_r.rooms[2]
idle_users = ET.fromstring(rc_view.users_xml(room2))
idle_ids = [u.attrib["i"] for u in idle_users]
check(idle_ids == ["1"] and not any(i in rc_view.users_xml(room2) for i in ("5001", "5003", "5039")),
      f"Team Rivals Strip is empty between matches: only the human Tester is listed, none of the 39 simulated racers: {idle_ids}")
act = [
    {"id": 5003, "name": "ClutchCody", "team_id": 4, "car_id": 90003, "role": "player"},
    {"id": 5011, "name": "SleeperSeth", "team_id": 9, "car_id": 90011, "role": "player"},
]
with dir_r.lock:
    dir_r.active_racers = {int(p["id"]): p for p in act}
active_users = ET.fromstring(rc_view.users_xml(room2))
by_id = {u.attrib["i"]: u.attrib for u in active_users}
check(list(by_id) == ["1", "5003", "5011"] and by_id["5003"]["ti"] == "4" and by_id["5011"]["ti"] == "9"
      and len(active_users) == 3,
      f"during a match the Team Rivals Strip lists only Tester and the match racers with their team ids: {list(by_id)}")
rc_view.team_roster_ids = set()
sink_v.clear()
rc_view.sync_team_roster(act)
lrcu_sync = [m for m in sink_v if m.get("ac") == "LRCU"]
sync_nodes = ET.fromstring(str(lrcu_sync[0]["d"])) if lrcu_sync else ET.Element("empty")
check(len(sink_v) == 1 and len(lrcu_sync) == 1
      and [u.attrib["i"] for u in sync_nodes] == ["1", "5003", "5011"]
      and all(sync_nodes[i].attrib.get("ti") == ti and sync_nodes[i].attrib.get("un")
              for i, ti in ((1, "4"), (2, "9")))
      and rc_view.team_roster_ids == {5003, 5011},
      f"sync_team_roster sends a full LRCU snapshot with humans + match racers (no UCU batch, whose stock loop skips alternating nodes): {[u.attrib['i'] for u in sync_nodes]}")
sink_v.clear()
rc_view.sync_team_roster(act)
check(not sink_v, "syncing the same match roster again sends nothing (no duplicate LRCU for a mid-race newcomer)")
sink_v.clear()
rc_view.sync_team_roster([])
lrcu_idle_sync = [m for m in sink_v if m.get("ac") == "LRCU"]
idle_nodes = ET.fromstring(str(lrcu_idle_sync[0]["d"])) if lrcu_idle_sync else ET.Element("empty")
check(len(lrcu_idle_sync) == 1 and [u.attrib["i"] for u in idle_nodes] == ["1"]
      and rc_view.team_roster_ids == set(),
      "after the WINNING TEAM hold sync_team_roster sends an LRCU snapshot with only the human left")
sink_v.clear()
rc_view.sync_team_roster(act)
sink_v.clear()
rc_view.send_users(room2)
lrcu = [m for m in sink_v if m.get("ac") == "LRCU"]
lrcu_ids = [u.attrib["i"] for u in ET.fromstring(str(lrcu[0]["d"]))] if lrcu else []
check(lrcu_ids == ["1", "5003", "5011"] and rc_view.team_roster_ids == {5003, 5011},
      f"full LRCU sent to a client entering mid-match already includes the active match racers: {lrcu_ids}")
sink_v.clear()
rc_view.sync_team_roster(act)
check(not sink_v, "a client whose LRCU already listed the active match racers gets no duplicate sync when attached at the next boundary")
rc_view.on_lrcr2(["LRCR2", "5", "8"])
lr = [m for m in sink_v if m.get("ac") == "LRCR2"]
node = ET.fromstring(str(lr[0]["d"])) if lr else ET.Element("empty")
r2node = [r for r in node if r.attrib.get("cid") == "2"]
check(bool(r2node) and r2node[0].attrib.get("rc") == "3",
      f"LRCR2 area 8 counts Team Rivals Strip occupants as humans + active match racers only (Tester + 2): {r2node[0].attrib if r2node else None}")
with dir_r.lock:
    dir_r.active_racers = {}
sink_v.clear()
rc_view.on_lrcr2(["LRCR2", "5", "8"])
node_idle = ET.fromstring(str([m for m in sink_v if m.get("ac") == "LRCR2"][0]["d"]))
r2idle = [r for r in node_idle if r.attrib.get("cid") == "2"]
check(bool(r2idle) and r2idle[0].attrib.get("rc") == "1",
      f"between matches the room count drops back to just the human(s) in the room: {r2idle[0].attrib if r2idle else None}")

print(f"test_team_client: {CHECKS[0]} checks, {len(FAILS)} failed")
if FAILS:
    sys.exit(1)
