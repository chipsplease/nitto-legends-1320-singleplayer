"""Offline checks for Milestone 50: Rivals Strip spectator HUD for simulated-player races.

Run:  python tools/test_spectator_hud.py

Asset-free: temp files only, never the live stack.  Covers the user-confirmed design:
- each bot's reaction time appears when that bot's car launches (green + its RT);
- when a bot crosses the line its lane shows ET and trap speed (the result-screen mph),
  per lane as each car crosses, before the RW result overlay;
- the spectator cheer/boo buttons disappear when the tree goes green for every watched
  bot race (heads-up and bracket, live watchers and mid-race joiners) and stay hidden;
- the stock-client carriers that make this work without changing the SWF:
  RR s=1 -> RacePlay.onRaceStart (hides voteBtns), HTRT r/rt -> htRTCB -> tripWire,
  RDONE -> raceQMHFinishCB -> crossWire, plus zero-based playback traces so the stock
  spectator controller reveals a lane's RT row the moment its d becomes > 0.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import economy  # noqa: E402
import rivals  # noqa: E402

FAILS: list[str] = []
CHECKS = [0]


def check(cond: bool, msg: str) -> None:
    CHECKS[0] += 1
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def near(a: float, b: float, tol: float = 0.002) -> bool:
    return abs(float(a) - float(b)) <= tol


LEAD_TRACE = float(economy.BOT_RACE_LIGHT_LEAD_SECONDS)       # 1.5 s: green at trace time 1.5
LEAD_PLAY = float(rivals.BOT_RACE_PLAYBACK_LEAD_S)             # 4.0 s: client spectator clock starts after I
STEP = float(economy.BOT_RACE_SAMPLE_MS) / 1000.0             # 0.2 s samples


def perf(rt: float, et: float, ts: float = 80.0) -> dict:
    return {"rt": rt, "et": et, "ts": ts, "total": round(rt + et, 6)}


def heads_event(rt1: float = 0.772, et1: float = 16.275, ts1: float = 88.28,
                rt2: float = 0.600, et2: float = 15.100, ts2: float = 90.00) -> dict:
    p1, p2 = perf(rt1, et1, ts1), perf(rt2, et2, ts2)
    tr = economy.race_traces(p1, p2)
    return {
        "seq": 901, "mode": "heads_up", "sample_ms": tr["sample_ms"], "duration_ms": tr["duration_ms"],
        "winner_id": 5001, "loser_id": 5002, "bet": 0, "stake": 0, "friendly": True,
        "r1": {"id": 5001, "name": "TurboTrent", "car_id": 90001, "model_name": "Scion tC",
               "rt": rt1, "et": et1, "ts": ts1, "dial_in": None, "breakout": False,
               "sc_before": 10, "sc_delta": 1, "wallet_delta": 0},
        "r2": {"id": 5002, "name": "BlazinBella", "car_id": 90002, "model_name": "Acura Integra GSR",
               "rt": rt2, "et": et2, "ts": ts2, "dial_in": None, "breakout": False,
               "sc_before": 10, "sc_delta": -1, "wallet_delta": 0},
        "trace": {"r1": tr["r1"], "r2": tr["r2"]},
    }


def bracket_event(rt1: float = 0.700, et1: float = 13.500, ts1: float = 100.0, dial1: float = 13.0,
                  rt2: float = 0.650, et2: float = 12.400, ts2: float = 101.0, dial2: float = 12.0) -> dict:
    p1, p2 = perf(rt1, et1, ts1), perf(rt2, et2, ts2)
    d1, d2 = economy.bracket_launch_delays(dial1, dial2)
    tr = economy.race_traces(p1, p2, d1, d2)
    return {
        "seq": 902, "mode": "bracket", "sample_ms": tr["sample_ms"], "duration_ms": tr["duration_ms"],
        "winner_id": 5002, "loser_id": 5001, "bet": 25, "stake": 25, "friendly": False,
        "r1": {"id": 5001, "name": "TurboTrent", "car_id": 90001, "model_name": "Scion tC",
               "rt": rt1, "et": et1, "ts": ts1, "dial_in": dial1, "breakout": not (et1 >= dial1),
               "sc_before": 10, "sc_delta": -2, "wallet_delta": -25},
        "r2": {"id": 5002, "name": "BlazinBella", "car_id": 90002, "model_name": "Acura Integra GSR",
               "rt": rt2, "et": et2, "ts": ts2, "dial_in": dial2, "breakout": not (et2 >= dial2),
               "sc_before": 8, "sc_delta": 2, "wallet_delta": 25},
        "trace": {"r1": tr["r1"], "r2": tr["r2"]},
    }


def cues_by_kind(event: dict) -> tuple[dict, list[dict], list[dict]]:
    cues = rivals.bot_race_hud_cues(event)
    green = [c for c in cues if c["kind"] == "green"]
    rts = [c for c in cues if c["kind"] == "rt"]
    fins = [c for c in cues if c["kind"] == "finish"]
    return green[0], rts, fins


# ====================================================================== pure cue plan (production timings)
ev = heads_event()
green, rts, fins = cues_by_kind(ev)
check(near(green["at"], LEAD_PLAY + LEAD_TRACE, 0.001)
      and green["fields"] == [("ac", "RR"), ("s", 1), ("t", 0), ("t2", 0)],
      f"green cue is RR s=1 at trace green (4.0 s lead + 1.5 s): {green}")
check(len(rts) == 2 and [(r["lane"], r["rt"]) for r in rts] == [(2, "0.600"), (1, "0.772")]
      and all(r["fields"][0] == ("ac", "HTRT") and r["fields"][1] == ("r", r["lane"])
              and r["fields"][2] == ("rt", r["rt"]) for r in rts),
      f"one HTRT cue per lane carries its lane and RT: {rts}")
check(near(rts[0]["at"], LEAD_PLAY + 2.0, 0.001) and near(rts[1]["at"], LEAD_PLAY + 2.2, 0.001),
      f"RT cues fire at each car's visual launch (sample boundary before the first moving sample): {[r['at'] for r in rts]}")
check(len(fins) == 2 and [(f["lane"], ET.fromstring(dict(f["fields"])["d"]).attrib["i"]) for f in fins]
      == [(2, "5002"), (1, "5001")],
      f"one RDONE cue per lane carries the lane and racer id: {fins}")
f2 = ET.fromstring(dict(fins[0]["fields"])["d"]).attrib
f1 = ET.fromstring(dict(fins[1]["fields"])["d"]).attrib
check(f2["et"] == "15.100" and f2["ts"] == "90.00" and f1["et"] == "16.275" and f1["ts"] == "88.28"
      and fins[0]["fields"][0] == ("ac", "RDONE") and fins[1]["fields"][0] == ("ac", "RDONE"),
      f"RDONE carries ET to 3 decimals and trap speed to 2 decimals (client zero-fills to 3): {f2} {f1}")
check(near(fins[0]["at"], LEAD_PLAY + LEAD_TRACE + 0.600 + 15.100, 0.02)
      and near(fins[1]["at"], LEAD_PLAY + LEAD_TRACE + 0.772 + 16.275, 0.02),
      f"finish cues fire at each car's line crossing (lead + RT + ET, linear interpolation of the 200 ms samples): {[f['at'] for f in fins]}")
check([c["kind"] for c in rivals.bot_race_hud_cues(ev)] == ["green", "rt", "rt", "finish", "finish"],
      "heads-up cue order is green, launch RTs, then line ET/trap speeds")
rw_at = LEAD_PLAY + float(ev["duration_ms"]) / 1000.0 + float(rivals.BOT_RACE_RESULT_MARGIN_S)
check(max(f["at"] for f in fins) < rw_at,
      f"both finish cues precede the RW result overlay ({max(f['at'] for f in fins):.3f} < {rw_at:.3f})")

# bracket race: the quicker-dial lane (lane 2, dial 12.0) waits out the 1.0 s handicap
bev = bracket_event()
bgreen, brts, bfins = cues_by_kind(bev)
check(near(bgreen["at"], LEAD_PLAY + LEAD_TRACE, 0.001) and len(brts) == 2 and len(bfins) == 2,
      f"bracket race has the same green + two RT + two finish cues: {bgreen['at']} {[r['lane'] for r in brts]} {[f['lane'] for f in bfins]}")
check([(r["lane"], near(r["at"], LEAD_PLAY + 2.2, 0.001)) for r in brts if r["lane"] == 1]
      == [(1, True)]
      and [(r["lane"], near(r["at"], LEAD_PLAY + 3.0, 0.001)) for r in brts if r["lane"] == 2]
      == [(2, True)],
      f"bracket RTs show when each car launches: slower-dial lane 1 at +2.2 s, delayed faster-dial lane 2 at +3.0 s: {[ (r['lane'], r['at']) for r in brts]}")
check(brts[0]["lane"] == 1 and brts[1]["lane"] == 2 and near(brts[0]["at"], 6.2, 0.001) and near(brts[1]["at"], 7.0, 0.001),
      f"bracket lane order is slower dial first: {[(r['lane'], r['at']) for r in brts]}")
bf = {f["lane"]: ET.fromstring(dict(f["fields"])["d"]).attrib for f in bfins}
check(near(bfins[0]["at"], LEAD_PLAY + 1.5 + 1.0 + 0.650 + 12.400, 0.02)
      and near(bfins[1]["at"], LEAD_PLAY + 1.5 + 0.700 + 13.500, 0.02)
      and bf[1]["et"] == "13.500" and bf[1]["ts"] == "100.00" and bf[2]["et"] == "12.400" and bf[2]["ts"] == "101.00",
      f"bracket finish cues include each lane's handicap delay and its own ET/trap speed: {[(f['lane'], f['at']) for f in bfins]}")

# compressed offline events scale every cue with their playback duration
comp = dict(ev)
comp["duration_ms"] = 1500
cgreen, crts, cfins = cues_by_kind(comp)
k = 1.5 / (float(ev["duration_ms"]) / 1000.0)
check(near(cgreen["at"], LEAD_PLAY + k * LEAD_TRACE, 0.002)
      and all(c["fields"] == o["fields"] and c["lane"] == o["lane"] for c, o in zip(cfins, fins))
      and [r["fields"] for r in crts] == [r["fields"] for r in rts]
      and max(f["at"] for f in cfins) <= LEAD_PLAY + 1.5 + 0.001
      and [c["kind"] for c in rivals.bot_race_hud_cues(comp)] == ["green", "rt", "rt", "finish", "finish"],
      f"compressed event cues scale with duration_ms and stay before RW: {[c['at'] for c in rivals.bot_race_hud_cues(comp)]}")

# no trace / malformed event: formula fallback keeps the same cue moments
bare = {"mode": "heads_up", "r1": {"id": 5001, "rt": 0.772, "et": 16.275, "ts": 88.28},
        "r2": {"id": 5002, "rt": 0.600, "et": 15.100, "ts": 90.00}}
bg, br, bfi = cues_by_kind(bare)
check(near(bg["at"], 5.5, 0.001) and [(r["lane"], round(r["at"], 1)) for r in br] == [(2, 6.0), (1, 6.2)]
      and near(bfi[0]["at"], LEAD_PLAY + 1.5 + 0.600 + 15.100, 0.002)
      and near(bfi[1]["at"], LEAD_PLAY + 1.5 + 0.772 + 16.275, 0.002),
      f"events without trace arrays fall back to lead + launch_delay + RT + ET: {[ (r['lane'], r['at']) for r in br]} {[f['at'] for f in bfi]}")

# ====================================================================== playback traces and the stock spectator controller
pb = rivals.bot_race_playback_traces(ev)
check(sorted(pb) == [1, 2] and all(len(pb[lane]) == len(ev["trace"][f"r{lane}"]) for lane in (1, 2)),
      "playback traces have the same samples as the event trace")
check(all(pb[lane][0] == 0.0 and abs(pb[lane][i] - round(ev["trace"][f"r{lane}"][i] + 1.8, 2)) < 1e-9
          for lane in (1, 2) for i in range(len(pb[lane]))),
      "playback traces are the event samples shifted +1.8 ft so a staged car sits at d = 0")
check(pb[1][-1] > 1320.0 and pb[2][-1] > 1320.0 and rivals.bot_race_playback_traces({}) == {},
      "playback traces cross the 1320 ft finish and an event without traces yields no playback trace")


def client_d(arr: list[float], t: float) -> float:
    """Mirror Race.setSpectatorController's linear interpolation (200 ms samples)."""
    if t <= 0.0:
        return float(arr[0])
    c = int(t / STEP)
    frac = (t - c * STEP) / STEP
    if c + 1 < len(arr):
        return float(arr[c]) + (float(arr[c + 1]) - float(arr[c])) * frac
    last = float(arr[-1]) - float(arr[-2])
    return float(arr[-1]) + last * (t - (len(arr) - 1) * STEP)


for lane in (1, 2):
    arr = pb[lane]
    rt_cue = next(c for c in rts if c["lane"] == lane)
    fin_cue = next(c for c in fins if c["lane"] == lane)
    launch_t = rt_cue["at"] - LEAD_PLAY
    cross_t = fin_cue["at"] - LEAD_PLAY
    # stock controller: RT row becomes visible when its interpolated d > 0
    d_visible = next((i * 0.002 for i in range(int((launch_t + 0.5) / 0.002) + 1)
                      if client_d(arr, i * 0.002) > 0.0), None)
    check(d_visible is not None and abs(d_visible - launch_t) <= STEP
          and client_d(arr, launch_t - 0.001) == 0.0 and client_d(arr, launch_t + 0.001) > 0.0,
          f"lane {lane}: stock spectator d becomes > 0 exactly at the RT cue's launch ({d_visible} vs {launch_t})")
    # stock controller: finish handling / RDONE at the moment interpolated d reaches 1320
    lo, hi = 0.0, len(arr) * STEP
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if client_d(arr, mid) >= 1320.0:
            hi = mid
        else:
            lo = mid
    check(abs(hi - cross_t) <= 0.002,
          f"lane {lane}: interpolated d reaches 1320 ft exactly at the RDONE cue ({hi:.4f} vs {cross_t:.4f})")
    check(client_d(arr, 0.0) == 0.0 and client_d(arr, 1.4) == 0.0 and client_d(arr, launch_t + 0.01) > 0.0,
          f"lane {lane}: car stays staged at 0 through the lights and moves at its launch")

# ====================================================================== director host: live timestamps of every cue
saved_timing = {}
TIMING_KEYS = ("BOT_RACE_RRA_DELAY_S", "BOT_RACE_INTRO_WAIT_S", "BOT_RACE_PLAYBACK_LEAD_S",
               "BOT_RACE_LIGHTS_DELAY_S", "BOT_RACE_RESULT_MARGIN_S", "BOT_RACE_RETURN_HOLD_S")
try:
    for name in TIMING_KEYS:
        saved_timing[name] = getattr(rivals, name)
    rivals.BOT_RACE_RRA_DELAY_S = 0.01
    rivals.BOT_RACE_INTRO_WAIT_S = 0.01
    rivals.BOT_RACE_RESULT_MARGIN_S = 0.05
    rivals.BOT_RACE_RETURN_HOLD_S = 0.03
    # keep production BOT_RACE_PLAYBACK_LEAD_S (4.0) and BOT_RACE_LIGHTS_DELAY_S (3.4) so the
    # measured wall-clock offsets are the real stock-client timeline (short race: ~2.7 s)
    hshort = heads_event(rt1=0.500, et1=0.500, ts1=60.0, rt2=0.700, et2=0.500, ts2=61.25)
    svc = rivals.RivalsService()
    logs_h: list[str] = []
    director = rivals.RivalsRaceDirector(svc, lambda: None, lambda *parts: logs_h.append(" ".join(str(p) for p in parts)))
    timed: list[tuple[float, dict]] = []

    def sink_send(fields: list[tuple[str, object]]) -> None:
        timed.append((time.monotonic(), {str(k): v for k, v in fields}))

    client = rivals.RivalsClient(sink_send, lambda *a, **k: None, svc, watch_bot_races=True)
    client.state = SimpleNamespace(aid="1", username="Tester")
    client.room_id = 1
    client.room_ready = True
    svc.add_client(svc.rooms[1], client)
    hrec = director.host_race(hshort, stop=threading.Event(), force_spectated=True)
    acs = [d.get("ac") for _t, d in timed if d.get("ac") != "GC"]
    check(acs == ["RRA", "RO", "I", "I", "R4T", "RR", "HTRT", "HTRT", "RDONE", "RDONE", "RW"],
          f"hosted heads-up race sends RRA, RO, I x2, R4T, RR green, 2 launch RTs, 2 line RDONEs, then RW: {acs}")
    t_i = next(t for t, d in timed if d.get("ac") == "I")
    arrivals = [(t - t_i, d) for t, d in timed]
    rr_arr = next((off, d) for off, d in arrivals if d.get("ac") == "RR")
    check(near(rr_arr[0], LEAD_PLAY + LEAD_TRACE, 0.20) and str(rr_arr[1].get("s")) == "1",
          f"RR green arrives at trace green 5.5 s after the traces: {rr_arr[0]:.3f} s")
    rt_arr = [(off, int(d.get("r", 0)), str(d.get("rt"))) for off, d in arrivals if d.get("ac") == "HTRT"]
    check(len(rt_arr) == 2 and near(rt_arr[0][0], 6.0, 0.20) and near(rt_arr[1][0], 6.2, 0.20)
          and rt_arr[0][1:] == (1, "0.500") and rt_arr[1][1:] == (2, "0.700"),
          f"launch RT cues arrive at 6.0 s (lane 1) and 6.2 s (lane 2) with the right values: {[(round(o, 3), l, r) for o, l, r in rt_arr]}")
    fin_arr = [(off, ET.fromstring(str(d.get("d"))).attrib) for off, d in arrivals if d.get("ac") == "RDONE"]
    check(len(fin_arr) == 2 and near(fin_arr[0][0], 6.5, 0.20) and near(fin_arr[1][0], 6.7, 0.20)
          and fin_arr[0][1].get("i") == "5001" and fin_arr[0][1].get("et") == "0.500" and fin_arr[0][1].get("ts") == "60.00"
          and fin_arr[1][1].get("i") == "5002" and fin_arr[1][1].get("et") == "0.500" and fin_arr[1][1].get("ts") == "61.25",
          f"line cues arrive per lane at 6.5 s and 6.7 s with ET/trap speed: {[(round(o, 3), a.get('i'), a.get('et'), a.get('ts')) for o, a in fin_arr]}")
    rw_arr = next(off for off, d in arrivals if d.get("ac") == "RW")
    check(rw_arr >= fin_arr[1][0] and near(rw_arr, LEAD_PLAY + 2.7 + 0.05, 0.25),
          f"RW follows both line cues and the result margin: {rw_arr:.3f} s")
    i_nodes = [ET.fromstring(str(d.get("d"))) for _off, d in arrivals if d.get("ac") == "I"]
    check(all(float(n.attrib["d"].split(",")[0]) == 0.0 for n in i_nodes),
          "hosted I traces start at d=0 (zero-based playback trace)")
    check(any("RR green: hide spectator cheer/boo buttons" in line for line in logs_h)
          and sum("HTRT lane" in line and "at launch" in line for line in logs_h) == 2
          and sum("RDONE lane" in line and "at the line" in line for line in logs_h) == 2
          and hrec["status"] == "finished",
          f"hosted race logs green, both RT launches and both line finishes: {[l for l in logs_h if 'RR' in l or 'HTRT' in l or 'RDONE' in l]}")
    client.close()
    client.close_timers()

    # ---------------------------------------------------------------- bracket host: final cue always before RW
    rivals.BOT_RACE_RETURN_HOLD_S = 0.03
    bev_host = bracket_event(rt1=0.600, et1=0.700, ts1=98.5, dial1=13.0,
                             rt2=0.500, et2=0.800, ts2=102.25, dial2=12.0)
    timed_b: list[tuple[float, dict]] = []

    def sink_send_b(fields: list[tuple[str, object]]) -> None:
        timed_b.append((time.monotonic(), {str(k): v for k, v in fields}))

    svc_b = rivals.RivalsService()
    director_b = rivals.RivalsRaceDirector(svc_b, lambda: None, lambda *a, **k: None)
    client_b = rivals.RivalsClient(sink_send_b, lambda *a, **k: None, svc_b, watch_bot_races=True)
    client_b.state = SimpleNamespace(aid="1", username="Tester")
    client_b.room_id = 1
    client_b.room_ready = True
    svc_b.add_client(svc_b.rooms[1], client_b)
    director_b.host_race(bev_host, stop=threading.Event(), force_spectated=True)
    acs_b = [d.get("ac") for _t, d in timed_b if d.get("ac") != "GC"]
    t_ib = next(t for t, d in timed_b if d.get("ac") == "I")
    arr_b = [(t - t_ib, d) for t, d in timed_b if d.get("ac") != "GC"]
    # Lane 1 dial 13.0 leaves first: RT at 2.0 s, line at 2.8 s. Lane 2 dial 12.0 waits 1.0 s:
    # its RT cue at 3.0 s comes after lane 1's line cue at 2.8 s (cues are chronological).
    check(acs_b == ["RRA", "RO", "I", "I", "R4T", "RR", "HTRT", "RDONE", "HTRT", "RDONE", "RW"],
          f"hosted bracket race sends the full spectator HUD sequence in playback order: {acs_b}")
    rt_b = [(off, int(d.get("r", 0)), str(d.get("rt"))) for off, d in arr_b if d.get("ac") == "HTRT"]
    fin_b = [(off, ET.fromstring(str(d.get("d"))).attrib) for off, d in arr_b if d.get("ac") == "RDONE"]
    check(near(rt_b[0][0], 6.0, 0.2) and near(rt_b[1][0], 7.0, 0.2)
          and rt_b[0][1:] == (1, "0.600") and rt_b[1][1:] == (2, "0.500"),
          f"bracket RTs arrive with each lane's own launch: {[(round(o, 3), l, r) for o, l, r in rt_b]}")
    # lane 1 finishes 1.5+0.6+0.7 = 2.8 s -> 6.8 s; lane 2 finishes 1.5+1.0+0.5+0.8 = 3.8 s -> 7.8 s
    check(near(fin_b[0][0], 6.8, 0.2) and near(fin_b[1][0], 7.8, 0.2)
          and fin_b[0][1].get("et") == "0.700" and fin_b[0][1].get("ts") == "98.50"
          and fin_b[1][1].get("et") == "0.800" and fin_b[1][1].get("ts") == "102.25",
          f"bracket ET/trap cues arrive per lane at 6.8 s and 7.8 s: {[(round(o, 3), a.get('i'), a.get('et'), a.get('ts')) for o, a in fin_b]}")
    rw_b = next(off for off, d in arr_b if d.get("ac") == "RW")
    check(rw_b >= fin_b[1][0] and acs_b.index("R4T") < acs_b.index("RR") < min(i for i, a in enumerate(acs_b) if a == "HTRT")
          and fin_b[1][0] >= fin_b[0][0],
          f"bracket RW follows the last line cue and RR sits between R4T and the launches: rw {rw_b:.3f} vs last line {fin_b[1][0]:.3f}")
    client_b.close()
    client_b.close_timers()

    # ---------------------------------------------------------------- mid-race joiner catch-up gets the same cues
    rivals.BOT_RACE_PLAYBACK_LEAD_S = 0.20
    rivals.BOT_RACE_LIGHTS_DELAY_S = 0.05
    rivals.BOT_RACE_RESULT_MARGIN_S = 0.03
    rivals.BOT_RACE_RETURN_HOLD_S = 0.02
    jshort = heads_event(rt1=0.500, et1=0.500, ts1=70.0, rt2=0.500, et2=0.500, ts2=71.5)
    jshort["duration_ms"] = 800     # compressed playback for this offline check
    jshort["seq"] = 77
    svc_j = rivals.RivalsService()
    director_j = rivals.RivalsRaceDirector(svc_j, lambda: None, lambda *a, **k: None)
    jsink: list[dict] = []
    jclient = SimpleNamespace(closed=False, room_id=1, state=SimpleNamespace(username="Late"), ro_load_estimate=0,
                              send_bot_race=lambda fields: jsink.append({str(k): v for k, v in fields}) or True,
                              _human_race_pending=lambda: False)
    jsession = {"stop": threading.Event(), "sim": None, "event": jshort, "rec": {"bet": 0}, "seq": 77,
                "accepting": True, "joiners": [], "viewers": set(), "served": set(), "client": jclient}
    director_j.session = jsession
    jentry = {"client": jclient, "name": "Late", "rw_sent": False, "thread": None}
    director_j._run_joiner(jsession, jclient, jentry)
    jacs = [d.get("ac") for d in jsink]
    check(jacs == ["RRA", "RO", "I", "I", "R4T", "RR", "HTRT", "HTRT", "RDONE", "RDONE", "RW"],
          f"mid-race joiner catch-up sends the same full spectator HUD sequence: {jacs}")
    ji = [d for d in jsink if d.get("ac") == "I"]
    check(all(float(ET.fromstring(str(d["d"])).attrib["d"].split(",")[0]) == 0.0 for d in ji)
          and [str(d.get("rt")) for d in jsink if d.get("ac") == "HTRT"] == ["0.500", "0.500"]
          and all(ET.fromstring(str(d.get("d"))).attrib["et"] == "0.500"
                  and ET.fromstring(str(d.get("d"))).attrib["ts"] in ("70.00", "71.50")
                  for d in jsink if d.get("ac") == "RDONE")
          and any(str(d.get("s")) == "1" for d in jsink if d.get("ac") == "RR"),
          "joiner I traces are zero-based and its RR/HTRT/RDONE carry green, RT and ET/trap fields")
    check(jentry["rw_sent"] is True,
          "joiner entry marks RW sent")

    # ---------------------------------------------------------------- legacy per-client bot display path too
    lsink: list[dict] = []
    lclient = rivals.RivalsClient(lambda f: lsink.append({str(k): v for k, v in f}), lambda *a, **k: None,
                                  rivals.RivalsService(), watch_bot_races=False)
    lclient.state = SimpleNamespace(username="Tester")
    lclient.room_id = 1
    lclient._run_bot_race_display(dict(jshort, seq=78), threading.Event())
    lacs = [d.get("ac") for d in lsink]
    check(lacs == ["RRA", "RO", "I", "I", "R4T", "RR", "HTRT", "HTRT", "RDONE", "RDONE", "RW"],
          f"legacy per-client bot display also sends the full spectator HUD sequence: {lacs}")
    lclient.close()
finally:
    for name, value in saved_timing.items():
        setattr(rivals, name, value)

if FAILS:
    print(f"SPECTATOR HUD FAILED: {len(FAILS)} check(s) failed ({CHECKS[0]} checks)")
    sys.exit(1)
print(f"SPECTATOR HUD OK: {CHECKS[0]} checks passed (launch RT, line ET + trap speed, green cheer/boo hide, "
      f"zero-based playback traces, live + bracket host and mid-race joiners)")
