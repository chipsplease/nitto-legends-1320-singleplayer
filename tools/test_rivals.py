"""Offline checks for the simulated Rivals Strip lobby, challenge and race relay.

Run:  python nitto1320/tools/test_rivals.py
Starts sim/playersim.py on an ephemeral localhost port, then drives mock/rivals.py
through room list, join, lobby users, chat, challenges (fun, money, bracket, pink
slips), wager/pink-slip settlement, and the mock HTTP helpers those screens call.
No game client needed.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import economy  # noqa: E402
import playersim  # noqa: E402
import rivals  # noqa: E402
import server  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def prop(text: str, name: str) -> str:
    m = re.search(r'"' + re.escape(name) + r'",(?:\'([^\']*)\'|"((?:[^"\\]|\\.)*)"|(-?[0-9.]+))', text)
    if not m:
        raise AssertionError(f"property {name} not in {text[:160]!r}")
    if m.group(1) is not None:
        return m.group(1)
    if m.group(3) is not None:
        return m.group(3)
    return m.group(2)


srv = playersim.create_server("127.0.0.1", 0)
port = srv.server_address[1]
thread = threading.Thread(target=srv.serve_forever, name="test-rivals-sim", daemon=True)
thread.start()
base = f"http://127.0.0.1:{port}"
sim_engine = srv.sim
# Pin the test to cycle 4 and fund the Strip regulars (test rig: $1,000 each) because
# rookies start at $0 and only enter the Rivals lobby when they can cover their stake.
# With wallets funded, the cycle-4 plan fills the 20-bot lobby (the 80 other bots are
# in Amateur tournaments this cycle).
with sim_engine.lock:
    for rid in economy.STRIP_REGULAR_IDS:
        sim_engine.by_id[rid]["wallet"] = 1000
sim_engine.economy_cycle = 3
sim_engine._plan_activity_locked()     # pin the 20-bot cycle-4 lobby plan
sim_engine.bot_race_at = time.time() + 36000.0

SPECTATOR_RIG = (5001, 5004, 5006)
LOBBY20 = [int(p["id"]) for p in sim_engine.rivals_players()]
QUEUE_RIG = [rid for rid in LOBBY20 if rid not in SPECTATOR_RIG][:sim_engine._rivals_queue_target(len(LOBBY20))]


def rig_spectators() -> None:
    """Milestone 49 test rig: the bots challenged below (5001 TurboTrent, 5004 NitroNora,
    5006 RevRosa) sit as idle spectators. The 6 queued bots are booked into pending bot
    races and, under the new queue rule, decline a human challenge while queued or racing.
    After a human race the challenged spectator joins the queue and the oldest free queued
    bot steps out, so each challenge block resets the lobby split here."""
    with sim_engine.lock:
        sim_engine.rivals_queue_cycle = int(sim_engine.economy_cycle) + 1
        sim_engine.rivals_queue_ids = list(QUEUE_RIG)
        sim_engine.rivals_racing = {}
        sim_engine._invalidate_rivals_bookings_locked()
        sim_engine.bot_race_at = time.time() + 36000.0


def set_bot_sc(rid: int, sc: int) -> None:
    with sim_engine.lock:
        sim_engine.by_id[int(rid)]["sc"] = int(sc)


def bot_sc(rid: int) -> int:
    with sim_engine.lock:
        return int(sim_engine.by_id[int(rid)].get("sc", 0))


def bot_wallet(rid: int) -> int:
    with sim_engine.lock:
        return int(sim_engine.by_id[int(rid)].get("wallet", 0))


def set_bot_wallet(rid: int, amount: int) -> None:
    with sim_engine.lock:
        sim_engine.by_id[int(rid)]["wallet"] = int(amount)


def bot_cars(rid: int) -> int:
    with sim_engine.lock:
        return int(sim_engine.by_id[int(rid)].get("cars_owned", 1))


def set_bot_cars(rid: int, amount: int) -> None:
    with sim_engine.lock:
        sim_engine.by_id[int(rid)]["cars_owned"] = max(1, int(amount))


def bot_garage(rid: int) -> list[dict]:
    with sim_engine.lock:
        return [dict(x) for x in (sim_engine.by_id[int(rid)].get("garage") or [])]


def fresh_game(*, money: int = 25000, two_cars: bool = True) -> server.GameState:
    rig_spectators()
    g = server.GameState(sim=server.HttpPlayerSimClient(base, timeout=2.0))
    g.money = money
    g.points = 100
    if two_cars:
        ok, _ = g.dev_update({"add_car": {"model": 13, "color": "E0E0E0", "select": True}})
        check(ok, "test rig: added tC car #2")
    return g


def make_client(g: server.GameState, service: rivals.RivalsService | None = None):
    sink: list[list[tuple[str, object]]] = []
    logs: list[str] = []

    def send_props(fields: list[tuple[str, object]]) -> None:
        sink.append(list(fields))

    c = rivals.RivalsClient(send_props, lambda *parts: logs.append(" ".join(str(p) for p in parts)),
                            service or rivals.RivalsService())
    c.bind("MOCK-GUID-0001", g)
    return c, sink, logs


def msg(sink, ac: str) -> dict | None:
    for fields in reversed(sink):
        d = {str(k): v for k, v in fields}
        if d.get("ac") == ac:
            return d
    return None


def msgs(sink, ac: str) -> list[dict]:
    return [{str(k): v for k, v in fields} for fields in sink if dict(fields).get("ac") == ac]


try:
    # ------------------------------------------------------------ HTTP helpers
    g = fresh_game()
    r = g.handle_http("teaminfo", {"tids": ["1"]})
    check('"d",\'<teams></teams>\'' in r,
          f"teaminfo has no Rivals Strip Locals team (lobby bots are individuals): {r}")
    r = g.handle_http("getavatarage", {"tids": ["1,5001,5031,5032,5033,5034,5035,5036,5037,5038,5039"]})
    check("[5032,1500000000]" in r and "[5039,1500000000]" in r and r.count(",1500000000]") == 8
          and "5001" not in r and "5031" not in r and "[1," not in r,
          f"getavatarage marks the 8 new bots' original cached avatars valid and leaves ids without valid cached art on the default portrait: {r[:260]}")
    r = g.handle_http("getallotherusercars", {"tid": ["5004"]})
    check(prop(r, "s") == "1" and '<garage i="5004" dc="90004"><car i="90004"' in prop(r, "d"),
          f"getallotherusercars returns NitroNora's virtual starter car XML: {r[:140]}")
    r = g.handle_http("getracerscars", {"acids": ["90004,90001"]})
    x = ET.fromstring(prop(r, "d"))
    check(prop(r, "s") == "1" and len(x) == 2 and x[0].attrib["i"] == "90004" and x[1].attrib["i"] == "90001",
          f"getracerscars returns one car node per virtual car id: {prop(r, 'd')[:120]}")
    r = g.handle_http("gettworacerscars", {"r1acid": ["90004"], "r2acid": ["2"]})
    x = ET.fromstring(prop(r, "d"))
    check(x[0].attrib["i"] == "90004" and x[1].attrib["i"] == "2",
          "gettworacerscars resolves sim virtual car + human car in requested order")

    # ---------------------------------------------------- lobby join/users/chat
    g = fresh_game()
    c, sink, logs = make_client(g)
    c.on_command("LRCR2", ["LRCR2", "5", "5"])
    d = msg(sink, "LRCR2")
    check(d is not None and '<r cid="1"' in str(d["d"]) and 'rn="Rivals Strip"' in str(d["d"])
          and 'cy="20"' in str(d["d"]) and 'sm="1"' in str(d["d"]),
          f"LRCR2 lists the Rivals Strip room: {d}")
    # The same LRCR2 action is used by Spectator Arena (type 7), Team Rivals (8),
    # KOTH (3/6) and Live Tournaments (10/11/12). The Rivals Strip room (rt=5)
    # must only appear in the Rivals Strip list (type 5); Team Rivals (type 8)
    # lists its own Team Rivals Strip room (seeded cid=2, rt=8) instead.
    sink.clear()
    c.on_command("LRCR2", ["LRCR2", "5", "8"])
    team_area = msg(sink, "LRCR2")
    txml = ET.fromstring(str(team_area["d"])) if team_area is not None else None
    check(team_area is not None and txml is not None and len(txml) == 1
          and txml[0].attrib.get("cid") == "2" and txml[0].attrib.get("rn") == "Team Rivals Strip"
          and txml[0].attrib.get("rt") == "8"
          and "Rivals Strip" not in str(team_area.get("d", "")).replace("Team Rivals Strip", ""),
          f"LRCR2 type 8 lists only the Team Rivals Strip room: {team_area}")
    for area_type in ("7", "3", "6", "10", "11", "12", "20"):
        sink.clear()
        c.on_command("LRCR2", ["LRCR2", "5", area_type])
        other = msg(sink, "LRCR2")
        oxml = ET.fromstring(str(other["d"])) if other is not None else None
        check(other is not None and oxml is not None and oxml.tag == "rooms"
              and len(oxml) == 0 and "Rivals Strip" not in str(other.get("d", "")),
              f"LRCR2 area type {area_type} does not list the Rivals Strip room: {other}")
    sink.clear()
    c.on_command("LRCR2", ["LRCR2", "5", "5"])
    d5 = msg(sink, "LRCR2")
    check(d5 is not None and 'rn="Rivals Strip"' in str(d5.get("d", "")),
          f"LRCR2 type 5 still lists the Rivals Strip room after area filtering: {d5}")
    sink.clear()
    c.on_command("JRC", ["JRC", "5", "1", "", "0"])
    jr = msg(sink, "JR")
    check(jr is not None and str(jr.get("s")) == "1" and c.room_id == 1, f"JRC -> JR s=1 + room 1: {jr}")

    sink.clear()
    c.on_command("GR", ["GR"])
    lcu = msg(sink, "LRCU")
    lr = msg(sink, "LR")
    check(lcu is not None and lr is not None, "GR sends LRCU users then LR queue")
    users_xml = str(lcu["d"]) if lcu else ""
    us = ET.fromstring(users_xml) if users_xml else ET.Element("empty")
    names = [u.attrib.get("un") for u in list(us)]
    ids = [u.attrib.get("i") for u in list(us)]
    lobby_names = {str(sim_engine.by_id[rid]["name"]) for rid in LOBBY20}
    check(len(LOBBY20) == 20 and len(us) == 21 and set(names) == lobby_names | {"Tester"}
          and "Tester" in names and "TurboTrent" in names and "NitroNora" in names and "RevRosa" in names
          and ids[0] == "1" and us[0].attrib.get("ti") == "0"
          and all(u.attrib.get("ti") in {"2", "4", "9", "10", "11", "12", "13", "14", "15", "16"} for u in list(us)[1:])
          and us[0].attrib.get("ms") == "0"
          and all(u.attrib.get("ms") == "1" for u in list(us)[1:]),
          f"lobby user list includes Tester (individual ti=0, non-member ms=0) + all 20 cycle-4 head-to-head rookie bots (members by default, ms=1) with their real in-game team ids: {len(us)} names={names} ti={[u.attrib.get('ti') for u in list(us)]} ms={[u.attrib.get('ms') for u in list(us)]}")
    check(lr is not None and str(lr["d"]).startswith("<queue") and str(lr["d"]).endswith("</queue>")
          and "Rivals Strip Locals" not in users_xml,
          f"GR queue starts empty and the Locals team is gone: {lr}")
    rns = msgs(sink, "RN")
    qpairs = []
    for m in rns:
        root = ET.fromstring(str(m["d"]))
        node = root[0]
        qpairs.append((node.attrib.get("i"), node.attrib.get("icid"), node.attrib.get("ci"), node.attrib.get("cicid")))
    check(1 <= len(rns) <= rivals.BOT_RACE_UPCOMING_LIMIT and len(set(qpairs)) == len(qpairs)
          and all(i in ids and ci in ids for i, _, ci, _ in qpairs)
          and len({u for i, icid, ci, cicid in qpairs for u in (i, ci)}) == 2 * len(qpairs)
          and len({car for i, icid, ci, cicid in qpairs for car in (icid, cicid)}) == 2 * len(qpairs),
          f"GR pushes upcoming bot races as RN queue items (unique ordered pairs, each racer queued once): {qpairs}")
    check(c.room_id == 1 and all(f.get("ac") != "JR" for f in [msg(sink, "LRCU") or {}]),
          "GR keeps the joined Rivals room")
    c.close_timers()  # cancel the scheduled lobby greeting chat timers for a deterministic sink

    sink.clear()
    c.on_command("LRCU", ["LRCU"])
    check(msg(sink, "LRCU") is not None and "Tester" in str(msg(sink, "LRCU")["d"]),
          "LRCU request returns the lobby users again")
    sink.clear()
    c.on_command("SRC", ["SRC", "hello%20strip"])
    gc = msg(sink, "GC")
    check(gc is not None and 'Tester</font>' in str(gc.get("u")) and 'color="#000000"' in str(gc.get("u"))
          and str(gc.get("m")).endswith("hello strip</font>") and str(gc.get("c")) == "5",
          f"SRC chat is echoed as a black player-coloured GC from the human: {gc}")
    c.close_timers()

    # --------------------------------------------------- friend heads-up race
    g = fresh_game()
    c, sink, logs = make_client(g)
    c.on_command("JRC", ["JRC", "5", "1", "", "0"])
    sink.clear()
    c.on_command("RRQ", ["RRQ", "2", "5004", "90004", "0", "-1"])
    rrq = msg(sink, "RRQ")
    check(rrq is not None and str(rrq.get("s")) == "0" and c.pending is not None
          and c.pending["mode"] == "heads_up" and c.pending["bot"]["id"] == 5004,
          f"valid RRQ creates a heads-up challenge silently: {rrq}")
    c.accept_challenge(c.pending)
    c.close_timers()
    rra = msg(sink, "RRA")
    rx = str(rra["d"]) if rra else ""
    check(rra is not None and 'r1id="5004"' in rx and 'r1cid="90004"' in rx
          and 'r2id="1"' in rx and 'r2cid="2"' in rx and 'b1="-1.0"' in rx and 'bt="0.0"' in rx,
          f"accepted challenge announces RRA with both cars (bot r1, human r2): {rx}")

    # RO's t is the 30 s window + 2 s client lead-in + expected race-view load time.
    # The live client takes ~11 s to finish loading the race view before its first engine S.
    c.ro_load_estimate = 11.0
    sink.clear()
    c.on_command("RO", ["RO"])
    ro = msg(sink, "RO")
    check(ro is not None and str(ro.get("t")) == "43" and c.pending["phase"] == "ro"
          and rivals.STAGING_SECONDS == 30 and rivals.RO_COUNTDOWN_T == 32,
          f"RO replies t=43 (30 s window + 2 s client lead-in + 11 s view-load estimate): {ro}")
    check(not c.pending.get("staging_thread") and msg(sink, "IO") is None,
          "RO alone does not start opponent creep IO (the race view is still loading)")
    c.on_command("S", ["S", "-13", "0", "0"])   # first engine position report: view is running
    check(c.pending.get("view_ready") and c.pending.get("staging_thread") is not None
          and c.pending["staging_thread"].is_alive(),
          "first S engine sample starts the simulated opponent staging/creep thread")
    c.close_timers()

    sink.clear()
    c.on_command("RR", ["RR", "0", "md5"])
    rr = msg(sink, "RR")
    check(rr is not None and str(rr.get("s")) == "1" and str(rr.get("t")) == "0",
          f"RIVREADY replies RR s=1 to start the client race clock: {rr}")
    time.sleep(0.16)
    ur = msg(sink, "UR")
    or_ = msg(sink, "OR")
    check(ur is not None and str(ur.get("guid")) == c.pending["guid"] and str(ur.get("td")) == "0"
          and or_ is not None and str(or_.get("td")) == "0",
          f"heads-up lights: UR (player tree, guid) + OR (opponent tree) both td=0: UR={ur} OR={or_}")
    c.close_timers()

    # Bracket lane stagger: slower (higher dial-in) car gets the zero-delay tree; the other
    # lane's td is 1500 ms + the dial-in difference so its green/timeGreen shifts by that delta.
    for mode, hd, bd, exp in (
        ("heads_up", -1.0, -1.0, (0, 0, 1.5, 1.5)),
        ("bracket", 13.0, 12.625, (0, 1875, 1.5, 1.875)),   # human slower -> human first
        ("bracket", 12.0, 13.2, (2700, 0, 2.7, 1.5)),       # bot slower -> bot first
        ("bracket", 14.5, 14.5, (0, 0, 1.5, 1.5)),          # equal dial-ins -> together
    ):
        plan = rivals.rivals_light_plan(mode, hd, bd)
        got = (plan["human_td"], plan["bot_td"], plan["human_timegreen_s"], plan["bot_timegreen_s"])
        check(got == exp, f"light plan {mode} {hd} vs {bd}: {got} != {exp}")

    sink.clear()
    c.on_command("RIVRT", ["RIVRT", "0.5", c.pending["guid"]])
    check(abs(c.pending["human_rt"] - 0.5) < 1e-9, "RIVRT stores the human reaction time")
    c.on_command("RD", ["RD", "12.800", "90.00"])
    rw = msg(sink, "RW")
    rx = str(rw["d"]) if rw else ""
    check(rw is not None and 'wid="1"' in rx and 'r1id="5004"' in rx and 'r2id="1"' in rx
          and 'rt2="0.500"' in rx and 'et2="12.800"' in rx and 'm2="0"' in rx and c.pending is None,
          f"RD posts RW with human winner, telemetry and zero fun-race payout: {rx}")
    check(getattr(g, "wins", -1) == 1 and getattr(g, "losses", -1) == 0,
          f"a settled human Rivals win increments the local account profile W/L tracker to 1-0: {getattr(g,'wins',None)}-{getattr(g,'losses',None)}")
    before_hold_probe = len(sink)
    refused_rra = c.send_bot_race([("ac", "RRA"), ("d", "<race/>")])
    check(c._human_race_pending() and c.pending is None
          and c.human_result_until > time.monotonic() and not refused_rra
          and len(sink) == before_hold_probe,
          "after RD the human finish screen holds the room: a lobby RRA is refused during the result window")
    c.close()

    # A new challenge during the result window takes over immediately and clears the hold.
    g_hold = fresh_game()
    c_hold, sink_hold, _ = make_client(g_hold)
    c_hold.on_command("JRC", ["JRC", "5", "1", "", "0"])
    c_hold.on_command("RRQ", ["RRQ", "2", "5004", "90004", "0", "-1"])
    c_hold.accept_challenge(c_hold.pending); c_hold.close_timers()
    c_hold.on_command("RIVRT", ["RIVRT", "0.5", ""]); c_hold.on_command("RD", ["RD", "12.800", "90.00"])
    held_after_rw = c_hold._human_race_pending() and c_hold.pending is None
    # Milestone 49: NitroNora just raced the human and joined the race queue, so it is
    # booked for a bot race now and declines an immediate rematch until that race is done.
    sink_hold.clear()
    c_hold.on_command("RRQ", ["RRQ", "2", "5004", "90004", "0", "-1"])
    declined = msg(sink_hold, "RRQ")
    check(held_after_rw and declined is not None and str(declined.get("s")) == "-1" and c_hold.pending is None
          and c_hold._human_race_pending(),
          f"the bot that just raced the human is now queued for its own race and declines a rematch until it finishes: {declined}")
    # A still-idle spectator accepts during the result hold, clears it and owns the room.
    sink_hold.clear()
    c_hold.on_command("RRQ", ["RRQ", "2", "5001", "90001", "0", "-1"])
    retry = msg(sink_hold, "RRQ")
    check(retry is not None and str(retry.get("s")) == "0"
          and c_hold.pending is not None and c_hold.pending["bot"]["id"] == 5001
          and c_hold.human_result_until == 0.0,
          f"an idle spectator accepts during the human result hold, clears it and owns the room: {retry}")
    c_hold.close()

    # -------------------------------------- opponent creep into pre-stage / stage
    # Creep profile in real seconds: parked at -13, rolls forward, enters pre-stage (-3 < d < 0)
    # before staged (-2 < d < 1), settles at STAGED_D=-1.8, well inside the 30 s window.
    climb = rivals.STAGING_CLIMB
    near = lambda a, b: abs(a - b) < 1e-6
    check(near(rivals.creep_distance(0.0), -13.0) and near(rivals.creep_distance(1.9), -3.3)
          and near(rivals.creep_distance(4.5), rivals.STAGED_D) and near(rivals.STAGED_D, -1.8)
          and near(rivals.creep_distance(30.0), -1.8),
          "creep profile: -13 ft start, -3.3 after 1.9 s, settled -1.8 ft staged by 4.5 s and held")
    samples = [(k / 100.0, rivals.creep_distance(k / 100.0)) for k in range(0, 1201)]
    pre_idx = next((k for k, (_, d) in enumerate(samples) if -3.0 < d < 0.0), None)
    staged_idx = next((k for k, (_, d) in enumerate(samples) if -2.0 < d < 1.0), None)
    check(pre_idx is not None and staged_idx is not None and pre_idx < staged_idx
          and samples[pre_idx][0] < 3.0 and samples[staged_idx][0] < rivals.STAGING_SECONDS,
          f"pre-stage lamp (-3 < d < 0) comes on before staged lamp (-2 < d < 1) inside 30 s: "
          f"pre at {samples[pre_idx][0] if pre_idx is not None else None}s, staged at {samples[staged_idx][0] if staged_idx is not None else None}s")
    check(all(b[1] >= a[1] - 1e-9 for a, b in zip(samples, samples[1:])) and -13.0 <= samples[-1][1] <= -1.8,
          "opponent creep is monotonic forward from -13 ft and never passes the staged spot")

    g = fresh_game()
    c, sink, logs = make_client(g)
    c.ro_load_estimate = 1.0   # pretend the last race view took 1 s to load
    c.STAGING_CLIMB = [(t / 8.0, d) for t, d in rivals.STAGING_CLIMB]   # compressed for the test clock
    c.on_command("JRC", ["JRC", "5", "1", "", "0"])
    c.on_command("RRQ", ["RRQ", "2", "5004", "90004", "0", "-1"])
    c.accept_challenge(c.pending); c.close_timers()
    sink.clear()
    c.on_command("RO", ["RO"])
    ro = msg(sink, "RO")
    check(ro is not None and str(ro.get("t")) == "33",
          f"staging rig RO t=33 = 30 s window + 2 s lead-in + 1 s load estimate: {ro}")
    check(msgs(sink, "IO") == [], "no staging IO before the first S (view still loading)")
    time.sleep(1.02)                      # the client spends ~1 s loading the race view
    c.on_command("S", ["S", "-13", "0", "0"])   # first S: view is running, start the clock
    load = c.pending["view_ready_t0"] - c.pending["ro_t0"]
    visible = int(ro["t"]) - int(load) - 2     # client's RaceTreeLights formula
    check(c.pending.get("view_ready") and 0.98 <= load <= 1.3
          and abs(c.ro_load_estimate - load) < 1e-6 and visible == rivals.STAGING_SECONDS,
          f"view-ready starts the countdown at 30 s: ro_t={ro.get('t')} load={load:.3f}s visible={visible}")
    hints = [str(x.get("m", "")) for x in msgs(sink, "GC")]
    check(any("30 seconds" in h for h in hints), f"lobby hint announces the 30 s staging window: {hints}")
    time.sleep(0.88)
    ios = msgs(sink, "IO")
    ds = [float(d["d"]) for d in ios]
    check(len(ios) >= 12 and all(str(d.get("t")) == "0" and float(d.get("v", "nan")) == 0.0
                                 and float(d.get("a", "nan")) == 0.0 for d in ios),
          f"staging stream: {len(ios)} IO pre-stage samples with t=0, v=0, a=0 (client clock is 0 before lights)")
    check(ds and ds[0] <= -12.5 and any(-3.0 < d < -2.0 for d in ds) and abs(ds[-1] - rivals.STAGED_D) < 1e-6,
          f"IO d creeps {ds[0] if ds else None} -> pre-stage -> {ds[-1] if ds else None} (staged); first/last = {ds[:2]} ... {ds[-2:]}")
    fp = next((k for k, d in enumerate(ds) if -3.0 < d < 0.0), None)
    fs = next((k for k, d in enumerate(ds) if -2.0 < d < 1.0), None)
    check(fp is not None and fs is not None and fp < fs and ds[-1] == rivals.STAGED_D
          and sum(1 for i in range(len(ds) - 1) if ds[i] == rivals.STAGED_D and ds[i + 1] == rivals.STAGED_D) >= 1,
          f"creep reaches pre-stage lamp sample {fp} before staged lamp sample {fs}, then holds staged")
    check(any("pre-stage lamp on" in line for line in logs) and any("staged lamp on" in line for line in logs),
          f"staging log records pre-stage then staged lamp events: {logs[-4:]}")
    # Staging uses t=0 only; once the human stages (RR) the stream stops and the trees start.
    sink.clear()
    c.on_command("RR", ["RR", "0", "md5"])
    st_thread = c.pending["staging_thread"]
    time.sleep(0.16)
    ur, or_ = msg(sink, "UR"), msg(sink, "OR")
    check(ur is not None and or_ is not None and c.pending["staging_stop"].is_set() and not st_thread.is_alive(),
          f"RR stops the staging thread and starts UR/OR lights: UR={ur and ur.get('td')} OR={or_ and or_.get('td')} alive={st_thread.is_alive()}")
    hold = msgs(sink, "IO")
    check(len(hold) >= 1 and all(str(d.get("t")) != "0" and abs(float(d["d"]) + 1.8) < 1e-6
                                 and float(d.get("v", "nan")) == 0.0 and float(d.get("a", "nan")) == 0.0 for d in hold),
          f"after RR the t=0 staging stream is replaced by staged-hold IO (t>0, d=-1.8, v=0, a=0) until launch: {len(hold)} samples, last={hold[-1] if hold else None}")
    n_io = len(hold)
    time.sleep(0.25)
    later = msgs(sink, "IO")
    check(len(later) > n_io and all(abs(float(d["d"]) + 1.8) < 1e-6 and float(d.get("v", "nan")) == 0.0 for d in later),
          "bot keeps streaming the staged hold (no gap, no leap) during the countdown before launch")
    c.close()

    # Staging timeout cleanup: the client's timeout is local, so the mock must stop the
    # bot stream and clear the pending race itself.
    g = fresh_game()
    c, sink, logs = make_client(g)
    c.on_command("JRC", ["JRC", "5", "1", "", "0"])
    c.on_command("RRQ", ["RRQ", "2", "5004", "90004", "0", "-1"])
    c.accept_challenge(c.pending); c.close_timers()
    c.on_command("RO", ["RO"]); msg(sink, "RO")
    c.on_command("S", ["S", "-13", "0", "0"])
    race_stage = c.pending
    th = race_stage["staging_thread"]
    c._expire_staging_if_waiting(race_stage)
    check(th is not None and race_stage["staging_stop"].is_set() and race_stage.get("finished")
          and c.pending is None,
          "staging expiry marks the race finished, stops bot staging and clears pending")
    time.sleep(0.12)
    check(not th.is_alive() and any("staging expired" in line for line in logs),
          f"staging expiry stops the bot staging thread and logs it: alive={th.is_alive()} {logs[-2:]}")
    sink.clear()
    c.on_command("RRQ", ["RRQ", "2", "5004", "90004", "0", "-1"])
    check(str((msg(sink, "RRQ") or {}).get("s")) == "0" and c.pending is not None,
          "after a staging timeout the player can start a new challenge without leaving the room")
    c.close()

    # --------------------------------------------------- Street Credit (Elo)
    # Formula checks derived from the official guide + public 0.9.12.9 screenshot.
    sc_shot = rivals.streetcred.sc_deltas(2, 34, True, bet=0, crowd=7)
    check(sc_shot["player_delta"] == 1 and sc_shot["opponent_delta"] == -1 and sc_shot["stake"] == 1,
          f"screenshot calibration: Noob 2 beats Noob 34 -> +1 / -1: {sc_shot}")
    sc_shot_loss = rivals.streetcred.sc_deltas(2, 34, False, bet=0, crowd=7)
    check(sc_shot_loss["player_delta"] == -1 and sc_shot_loss["opponent_delta"] == 1,
          f"Noob 2 loses to Noob 34 -> -1 / +1: {sc_shot_loss}")
    up = rivals.streetcred.sc_deltas(850, 2140, True, bet=0, crowd=7)
    fav_loss = rivals.streetcred.sc_deltas(2140, 850, False, bet=0, crowd=7)
    dog_loss = rivals.streetcred.sc_deltas(850, 2140, False, bet=0, crowd=7)
    check(up["player_delta"] == 23 and up["opponent_delta"] == -23
          and fav_loss["player_delta"] == -23 and fav_loss["opponent_delta"] == 23
          and dog_loss["player_delta"] == -1 and dog_loss["opponent_delta"] == 1,
          f"Elo upset: Novice 850 beating Pro 2140 +23, Pro 2140 losing to 850 -23, underdog losing costs only -1: {up} {fav_loss} {dog_loss}")
    wager_stakes = [rivals.streetcred.sc_deltas(850, 860, True, bet=b, crowd=7)["stake"]
                    for b in (0, 100, 999, -1)]
    bet_swing = rivals.streetcred.sc_deltas(2, 34, True, bet=999, crowd=7)
    check(abs(bet_swing["player_delta"]) > abs(sc_shot["player_delta"])
          and wager_stakes == sorted(wager_stakes) and len(set(wager_stakes)) == 4,
          f"wager multiplier raises the SC stake (Novice 850 vs 860: friendly/$100/$999/pinks = {wager_stakes}; Noob $999 = {bet_swing['stake']})")
    check([rivals.streetcred.level_name(v) for v in (0, 99, 100, 999, 1000, 1999, 2000, 2999, 3000, 9999, 10000)]
          == ["Noob", "Noob", "Novice", "Novice", "Rookie", "Rookie", "Pro", "Pro", "Champion", "Champion", "Legend"],
          "SC level ladder: Noob <100, Novice <1000, Rookie <2000, Pro <3000, Champion 3000-9999, Legend 10000+")
    lx = fresh_game().login_xml()
    check('<sclevels id="sclevels">' in lx and 'id="Noob" sc="100"' in lx and 'id="Legend" sc="999999999"' in lx
          and '<level id="Pro" sc="3000"' in lx and '<level id="Champion" sc="10000"' in lx
          and '<stage id="Stage 1" sc="4750"/>' in lx and "Rookie' sc='0'" not in lx,
          "login XML carries the corrected sclevels ladder (Pro at 3,000, Champion 3,000-9,999 with Stage 1 at 4,750) instead of the placeholder Rookie node")
    # High-stakes SC gate (pure rule): pink slips or a bet over $999 need 5,000 SC on both sides.
    gate_cases = [
        ((-1, 0, 6000), -18), ((-1, 4999, 6000), -18), ((-1, 5000, 4999), -20), ((-1, 5000, 5000), 0),
        ((999, 0, 0), 0), ((999.0, 4999, 4999), 0), ((1000, 0, 6000), -22), ((1000, 4999, 6000), -22),
        ((1000, 5000, 4999), -24), ((1000, 5000, 5000), 0), ((0, 0, 0), 0), ((50, 10, 20), 0),
    ]
    check(all(rivals.streetcred.stake_gate(b, a, c) == code for (b, a, c), code in gate_cases)
          and rivals.streetcred.HIGH_STAKES_MIN_SC == 5000 and rivals.streetcred.BIG_BET_LIMIT == 999,
          "stake_gate: pink slips -> -18/-20 under 5,000 SC; bets over $999 -> -22/-24 under 5,000 SC; $999 and below always pass")
    check(rivals.streetcred.sc_deltas(2000, 2999, True, bet=0, crowd=0)["k"] == 32.0
          and rivals.streetcred.sc_deltas(3000, 3000, True, bet=0, crowd=0)["k"] == 48.0,
          "Pro K=32 ends at 3,000 SC; Champion K=48 starts at 3,000 SC")

    # Live protocol: RRA carries both pre-race SC values; RW c1/c2 moves SC and the bot's stored SC.
    g = fresh_game()
    g.sc = 2
    set_bot_sc(5004, 34)
    c, sink, logs = make_client(g)
    c.on_command("JRC", ["JRC", "5", "1", "", "0"])
    c.on_command("RRQ", ["RRQ", "2", "5004", "90004", "0", "-1"])
    c.accept_challenge(c.pending); c.close_timers()
    rra = msg(sink, "RRA")
    rx = str(rra["d"]) if rra else ""
    check('sc1="34"' in rx and 'sc2="2"' in rx, f"RRA sc1/sc2 carry opponent/human Street Credit before the race: {rx}")
    c.on_command("RIVRT", ["RIVRT", "0.5", ""])
    c.on_command("RD", ["RD", "12.800", "90.00"])
    rw = msg(sink, "RW")
    rx = str(rw["d"]) if rw else ""
    exp_noob = rivals.streetcred.sc_deltas(2, 34, True, bet=0, crowd=19)
    check(rw is not None and 'wid="1"' in rx and f'c1="{exp_noob["opponent_delta"]}"' in rx and f'c2="{exp_noob["player_delta"]}"' in rx
          and g.sc == exp_noob["player_after"] and bot_sc(5004) == exp_noob["opponent_after"],
          f"human Noob 2 beats Noob 34: RW c1=-2 bot, c2=+2 human (crowd 19); g.sc=4, bot.sc=32: {rx}")
    check(any(f"h_delta {exp_noob['player_delta']}" in line and "2 -> 4" in line for line in logs), f"SC change logged: {logs[-2:]}")
    c.close()

    # Underdog win vs Pro bot pays 23 and updates both ratings; a favorite loss costs 23.
    g2 = fresh_game()
    g2.sc = 850
    set_bot_sc(5004, 2140)
    c2, sink2, _ = make_client(g2)
    c2.on_command("JRC", ["JRC", "5", "1", "", "0"])
    c2.on_command("RRQ", ["RRQ", "2", "5004", "90004", "0", "-1"])
    c2.accept_challenge(c2.pending); c2.close_timers()
    c2.on_command("RIVRT", ["RIVRT", "0.5", ""]); c2.on_command("RD", ["RD", "12.800", "90.00"])
    rw2 = msg(sink2, "RW")
    rx2 = str(rw2["d"]) if rw2 else ""
    # With twenty lobby bots the room crowd is 19 (1 human + 20 bots - 2 racers):
    # Novice 850 upsetting Pro 2140 is +28/-28.
    exp_live_sc = int(rivals.streetcred.sc_deltas(850, 2140, True, bet=0, crowd=19)["player_delta"])
    check(exp_live_sc == 28, f"live-crowd (19) upset stake expected 28: {exp_live_sc}")
    check('c1="-28"' in rx2 and 'c2="28"' in rx2 and g2.sc == 878 and bot_sc(5004) == 2112,
          f"Novice 850 upset over Pro 2140: RW c2=+28/c1=-28, g.sc=878, bot.sc=2112: {rx2}")
    sink2.clear()
    rig_spectators()   # fresh lobby split: NitroNora is an idle spectator again for this rematch
    g2.sc = 2140
    set_bot_sc(5004, 850)
    c2.on_command("RRQ", ["RRQ", "2", "5004", "90004", "0", "-1"])
    check(str((msg(sink2, "RRQ") or {}).get("s")) == "0" and c2.human_result_until == 0.0,
          "street cred rig second challenge accepted during the result hold and clears it")
    c2.accept_challenge(c2.pending); c2.close_timers()
    # 0.5 + 17.0 = 17.5 is slower than NitroNora's 0.775 + 15.752 = 16.527, so the Pro human loses.
    c2.on_command("RIVRT", ["RIVRT", "0.5", ""]); c2.on_command("RD", ["RD", "17.000", "70.00"])
    rw2b = msg(sink2, "RW")
    rx2b = str(rw2b["d"]) if rw2b else ""
    check('c1="28"' in rx2b and 'c2="-28"' in rx2b and g2.sc == 2112 and bot_sc(5004) == 878,
          f"Pro 2140 losing to Novice 850 pays -28/c1=+28: g.sc={g2.sc} bot.sc={bot_sc(5004)} {rx2b}")
    c2.close()

    # Money bet raises the Noob stake: 2 vs 34, $999 win -> +2/-2.
    g3 = fresh_game()
    g3.sc = 2
    set_bot_sc(5004, 34)
    c3, sink3, _ = make_client(g3)
    c3.on_command("JRC", ["JRC", "5", "1", "", "0"])
    w3_before = bot_wallet(5004)
    c3.on_command("RRQ", ["RRQ", "2", "5004", "90004", "999", "-1"])
    c3.accept_challenge(c3.pending); c3.close_timers()
    c3.on_command("RIVRT", ["RIVRT", "0.5", ""]); c3.on_command("RD", ["RD", "12.800", "90.00"])
    rw3 = msg(sink3, "RW")
    rx3 = str(rw3["d"]) if rw3 else ""
    check('c1="-2"' in rx3 and 'c2="2"' in rx3 and g3.sc == 4 and bot_sc(5004) == 32
          and w3_before == 1000 and bot_wallet(5004) == 1,
          f"$999 Noob money race doubles the SC stake to +2/-2 and debits the bot wallet $999: g.sc={g3.sc} bot.sc={bot_sc(5004)} wallet={w3_before}->{bot_wallet(5004)} {rx3}")
    c3.close()
    set_bot_sc(5004, 2140)  # restore the established test SC for later checks
    set_bot_wallet(5004, 1000)  # restore the rigged $1,000 wallet after the $999 loss

    # --------------------------------------------------- money win and loss
    g = fresh_game(money=25000)
    c, sink, _ = make_client(g)
    c.on_command("JRC", ["JRC", "5", "1", "", "0"])
    wallet_before = bot_wallet(5004)
    c.on_command("RRQ", ["RRQ", "2", "5004", "90004", "100", "-1"])
    check(c.pending is not None and abs(c.pending["bet"] - 100) < 1e-9, "money challenge records bet 100")
    c.accept_challenge(c.pending); c.close_timers()
    c.on_command("RIVRT", ["RIVRT", "0.5", ""])
    c.on_command("RD", ["RD", "12.800", "90.00"])
    rw = msg(sink, "RW")
    check(g.money == 25100 and rw is not None and 'wid="1"' in str(rw["d"]) and 'm2="100"' in str(rw["d"])
          and bot_wallet(5004) == wallet_before - 100,
          f"winning $100 heads-up adds $100 on server and in RW m2, and debits the bot wallet: money={g.money} wallet={wallet_before}->{bot_wallet(5004)} {rw and rw['d']}")

    sink.clear()
    rig_spectators()   # fresh lobby split: NitroNora is an idle spectator again for the second race
    c.on_command("RRQ", ["RRQ", "2", "5004", "90004", "50", "-1"])
    c.accept_challenge(c.pending); c.close_timers()
    c.on_command("RIVRT", ["RIVRT", "0.5", ""])
    c.on_command("RD", ["RD", "17.000", "70.00"])
    rw = msg(sink, "RW")
    check(g.money == 25050 and rw is not None and 'wid="5004"' in str(rw["d"]) and 'm2="-50"' in str(rw["d"])
          and bot_wallet(5004) == wallet_before - 50,
          f"losing $50 heads-up deducts $50 on server and in RW m2, and pays the bot: money={g.money} wallet={wallet_before}->{bot_wallet(5004)} {rw and rw['d']}")
    check(getattr(g, "wins", -1) == 1 and getattr(g, "losses", -1) == 1,
          f"a settled human Rivals win + loss leaves the local account profile W/L tracker at 1-1: {getattr(g,'wins',None)}-{getattr(g,'losses',None)}")
    c.close()

    # --------------------------------------------------- bracket / handicap
    g = fresh_game(money=25000)
    c, sink, _ = make_client(g)
    c.on_command("JRC", ["JRC", "5", "1", "", "0"])
    sink.clear()
    c.on_command("RRQ", ["RRQ", "2", "5001", "90001", "50", "15.5"])
    check(c.pending is not None and c.pending["mode"] == "bracket"
          and abs(c.pending["human_dial"] - 15.5) < 1e-9 and abs(c.pending["bot_dial"] - 15.545) < 1e-9,
          f"bracket challenge records 15.500 human dial-in vs TurboTrent 15.545: {c.pending and c.pending['mode']}")
    c.accept_challenge(c.pending); c.close_timers()
    rra = msg(sink, "RRA")
    rx = str(rra["d"]) if rra else ""
    check('b1="15.545"' in rx and 'b2="15.5"' in rx and 'bt="50.0"' in rx,
          f"bracket RRA carries both dial-ins and money bet: {rx}")
    c.on_command("RIVRT", ["RIVRT", "0.2", ""])
    c.on_command("RD", ["RD", "15.500", "85.00"])
    rw = msg(sink, "RW")
    check(g.money == 25050 and rw is not None and 'wid="1"' in str(rw["d"]),
          f"bracket win on corrected total (0.2 vs 1.044) pays $50: money={g.money} {rw and rw['d']}")
    # Losing bracket: dial-in 15.5, RT .810, ET 15.850 -> total 1.160 vs TurboTrent 1.044 (0.883 + 0.161).
    sink.clear()
    rig_spectators()   # fresh lobby split: TurboTrent is an idle spectator again for the second bracket race
    c.on_command("RRQ", ["RRQ", "2", "5001", "90001", "50", "15.5"])
    c.accept_challenge(c.pending); c.close_timers()
    c.on_command("RIVRT", ["RIVRT", "0.810", ""])
    c.on_command("RD", ["RD", "15.850", "80.00"])
    rw = msg(sink, "RW")
    check(g.money == 25000 and rw is not None and 'wid="5001"' in str(rw["d"]),
          f"bracket loss on corrected total (1.160 vs 1.044) deducts $50: money={g.money}")
    c.close()

    # --------------------------------------------------- pink slips win / loss
    # A bot with only its one race car refuses pink slips; buying a second car (cars_owned 2)
    # makes it eligible in this test rig. Losing a pink-slip race uses up one of its cars.
    set_bot_cars(5004, 1)
    g_one = fresh_game(money=25000, two_cars=True)
    c_one, sink_one, _ = make_client(g_one)
    c_one.on_command("JRC", ["JRC", "5", "1", "", "0"])
    c_one.on_command("RRQ", ["RRQ", "2", "5004", "90004", "-1", "-1"])
    check(str((msg(sink_one, "RRQ") or {}).get("s")) == "-4" and c_one.pending is None,
          "pink slips refused when the opponent bot only has its one car -> RRQ -4")
    c_one.close()

    set_bot_cars(5004, 2)
    g = fresh_game(money=25000, two_cars=True)
    g.sc = 5000                  # 5,000 SC needed for pink slips on both sides (Milestone 52)
    set_bot_sc(5004, 5200)
    start_cars = [c.i for c in g.cars]
    c, sink, _ = make_client(g)
    c.on_command("JRC", ["JRC", "5", "1", "", "0"])
    c.on_command("RRQ", ["RRQ", "2", "5004", "90004", "-1", "-1"])
    check(c.pending is not None and c.pending["bet"] == -1 and c.pending["mode"] == "heads_up",
          "pink-slip challenge records bet -1 heads-up when the bot owns two cars and both racers have 5,000+ SC")
    bot_model = int(c.pending["bot"]["model"])
    c.accept_challenge(c.pending); c.close_timers()
    c.on_command("RIVRT", ["RIVRT", "0.5", ""])
    c.on_command("RD", ["RD", "12.800", "90.00"])
    rw = msg(sink, "RW")
    check(len(g.cars) == len(start_cars) + 1 and any(car.model == bot_model for car in g.cars)
          and rw is not None and 'wid="1"' in str(rw["d"]) and 'm2="0"' in str(rw["d"])
          and bot_cars(5004) == 1,
          f"pink-slip win adds a copy of NitroNora's starter car (model {bot_model}) to the garage and leaves the bot with one car: {[(c.i, c.model) for c in g.cars]} bot_cars={bot_cars(5004)}")
    # The bot is down to one car again, so it refuses the next pink-slip challenge even though the human has three.
    sink.clear()
    rig_spectators()   # fresh lobby split: NitroNora is an idle spectator again for this challenge
    c.on_command("RRQ", ["RRQ", "2", "5004", "90004", "-1", "-1"])
    check(str((msg(sink, "RRQ") or {}).get("s")) == "-4" and c.pending is None,
          "bot back at one car refuses pink slips -> RRQ -4")
    # Give it a second car again, then lose the tC (car #2) for pink slips. Human rt .5 + et 17.0 = 17.5 loses to NitroNora 16.527.
    set_bot_cars(5004, 2)
    sink.clear()
    rig_spectators()
    c.on_command("RRQ", ["RRQ", "2", "5004", "90004", "-1", "-1"])
    check(c.pending is not None, "second pink-slip challenge created")
    c.accept_challenge(c.pending); c.close_timers()
    c.on_command("RIVRT", ["RIVRT", "0.5", ""])
    c.on_command("RD", ["RD", "17.000", "70.00"])
    rw = msg(sink, "RW")
    pete_garage = bot_garage(5004)
    check(all(int(car.i) != 2 for car in g.cars) and len(g.cars) >= 1
          and rw is not None and 'wid="5004"' in str(rw["d"]) and bot_cars(5004) == 3,
          f"pink-slip loss removes the raced car #2 from the garage (human keeps the rest) and the bot gains a car: {[(c.i, c.model) for c in g.cars]} bot_cars={bot_cars(5004)}")
    check(len(pete_garage) == 2 and int(pete_garage[0]["model"]) == 13
          and pete_garage[0]["model_name"] == "Scion tC"
          and pete_garage[0]["color"] == "E0E0E0"
          and int(pete_garage[1]["model"]) in (1, 13, 47)
          and len({int(x["car_id"]) for x in pete_garage}) == 2,
          f"the bot that wins a pink-slip race gets the human's actual car (model 13 tC, E0E0E0) as a spare in its garage: {pete_garage}")
    c.close()
    set_bot_cars(5004, 1)
    set_bot_sc(5004, 2140)

    # --------------------------------------------------- 5,000 SC high-stakes gate (Milestone 52)
    # Server owner rule: pink slips or a money bet over $999 need 5,000 SC on BOTH sides,
    # human and simulated player alike. Exactly $999 stays open at any SC.
    set_bot_cars(5004, 2)
    set_bot_sc(5004, 6000)
    set_bot_wallet(5004, 2000)   # the simulated opponent can cover a $1,000 bet in this rig
    g_hi = fresh_game(money=25000, two_cars=True)
    g_hi.sc = 4999
    c_hi, sink_hi, _ = make_client(g_hi)
    c_hi.on_command("JRC", ["JRC", "5", "1", "", "0"])
    c_hi.on_command("RRQ", ["RRQ", "2", "5004", "90004", "-1", "-1"])
    check(str((msg(sink_hi, "RRQ") or {}).get("s")) == "-18" and c_hi.pending is None,
          "pink slips with the human under 5,000 SC -> RRQ -18 (More Street Credit), even with two cars on both sides")
    sink_hi.clear()
    g_hi.sc = 5000
    set_bot_sc(5004, 4999)
    c_hi.on_command("RRQ", ["RRQ", "2", "5004", "90004", "-1", "-1"])
    check(str((msg(sink_hi, "RRQ") or {}).get("s")) == "-20" and c_hi.pending is None,
          "pink slips with a 5,000 SC human but a simulated opponent under 5,000 SC -> RRQ -20 (opponent needs 5,000 SC)")
    sink_hi.clear()
    g_hi.sc = 0
    set_bot_sc(5004, 6000)
    c_hi.on_command("RRQ", ["RRQ", "2", "5004", "90004", "1000", "-1"])
    rrq_hi = msg(sink_hi, "RRQ")
    check(str((rrq_hi or {}).get("s")) == "-22" and c_hi.pending is None,
          f"$1,000 bet with the human under 5,000 SC -> RRQ -22 (More Street Credit: Maximum bet $999): {rrq_hi}")
    sink_hi.clear()
    g_hi.sc = 5000
    set_bot_sc(5004, 4999)
    c_hi.on_command("RRQ", ["RRQ", "2", "5004", "90004", "1000", "-1"])
    rrq_hi = msg(sink_hi, "RRQ")
    check(str((rrq_hi or {}).get("s")) == "-24" and c_hi.pending is None,
          f"$1,000 bet with a 5,000 SC human but a simulated opponent under 5,000 SC -> RRQ -24 (opponent needs 5,000 SC to bet over $999): {rrq_hi}")
    sink_hi.clear()
    set_bot_sc(5004, 5000)
    c_hi.on_command("RRQ", ["RRQ", "2", "5004", "90004", "1000", "-1"])
    rrq_hi = msg(sink_hi, "RRQ")
    check(str((rrq_hi or {}).get("s")) == "0" and c_hi.pending is not None
          and float(c_hi.pending["bet"]) == 1000.0,
          f"$1,000 bet accepted once both the human and the simulated opponent have 5,000 SC: {rrq_hi} pending={bool(c_hi.pending)}")
    c_hi.close()
    set_bot_cars(5004, 1)
    set_bot_sc(5004, 2140)
    set_bot_wallet(5004, 1000)

    # --------------------------------------------------- bot wallet affordability
    g_w = fresh_game(money=5000, two_cars=False)
    set_bot_wallet(5006, 150)   # RevRosa (hustler, in the lobby this cycle) can only back $150 here
    c_w, sink_w, _ = make_client(g_w)
    c_w.on_command("JRC", ["JRC", "5", "1", "", "0"])
    sink_w.clear()
    c_w.on_command("RRQ", ["RRQ", "1", "5006", "90006", "200", "-1"])
    check(str((msg(sink_w, "RRQ") or {}).get("s")) == "-6" and c_w.pending is None,
          "bet above opponent's wallet -> RRQ -6 (human has $5,000, bot only $150)")
    sink_w.clear()
    c_w.on_command("RRQ", ["RRQ", "1", "5006", "90006", "150", "-1"])
    check(str((msg(sink_w, "RRQ") or {}).get("s")) == "0" and c_w.pending is not None
          and abs(c_w.pending["bet"] - 150) < 1e-9,
          "bet equal to opponent's $150 wallet is accepted")
    c_w.close()
    set_bot_wallet(5006, 1000)
    # A Strip regular assigned to a tournament this cycle is not in the lobby and cannot be challenged.
    set_bot_wallet(5008, 1000)
    g_t = fresh_game(money=5000, two_cars=False)
    c_t, sink_t, _ = make_client(g_t)
    c_t.on_command("JRC", ["JRC", "5", "1", "", "0"])
    sink_t.clear()
    c_t.on_command("RRQ", ["RRQ", "1", "5008", "90008", "0", "-1"])
    check(str((msg(sink_t, "RRQ") or {}).get("s")) == "-3" and c_t.pending is None,
          "RRQ to RedlineRhea while she is in a tournament -> -3 not in the lobby")
    c_t.close()

    # --------------------------------------------------- validation + leave/CRC
    g = fresh_game(money=0, two_cars=False)   # brand-new-player balance: $0, only default car #1
    c, sink, _ = make_client(g)
    c.on_command("JRC", ["JRC", "5", "1", "", "0"])
    sink.clear()
    c.on_command("RRQ", ["RRQ", "1", "5004", "90004", "-1", "-1"])
    check(str((msg(sink, "RRQ") or {}).get("s")) == "-4", "pink slips with only one car -> RRQ -4")
    sink.clear()
    c.on_command("RRQ", ["RRQ", "1", "9999", "90004", "0", "-1"])
    check(str((msg(sink, "RRQ") or {}).get("s")) == "-3", "unknown opponent -> RRQ -3")
    sink.clear()
    c.on_command("RRQ", ["RRQ", "1", "5004", "90004", "1", "-1"])
    check(str((msg(sink, "RRQ") or {}).get("s")) == "-6", "zero-balance player cannot back a $1 bet -> RRQ -6")
    sink.clear()
    c.on_command("RRQ", ["RRQ", "99", "5004", "90004", "0", "-1"])
    check(str((msg(sink, "RRQ") or {}).get("s")) == "-10", "car not owned -> RRQ -10")
    sink.clear()
    c.on_command("RRQ", ["RRQ", "1", "5004", "90004", "0", "99"])
    check(str((msg(sink, "RRQ") or {}).get("s")) == "-11", "invalid bracket dial-in -> RRQ -11")
    # Create room + leave
    sink.clear()
    c.on_command("CRC", ["CRC", "5", "20", "Test%20Room", "0", "", "0", "0"])
    crc = msg(sink, "CRC")
    check(crc is not None and str(crc.get("s")) == "1" and 'rn="Test Room"' in str(crc.get("d")),
          f"CRC creates a named room: {crc}")
    created_cid = ET.fromstring(str(crc["d"])).attrib.get("cid") if crc is not None else None
    check(created_cid == "3",
          f"CRC assigns the next room id after seeded Rivals Strip (1) and Team Rivals Strip (2): {crc}")
    sink.clear()
    c.on_command("LRCR2", ["LRCR2", "5", "5"])
    two = msg(sink, "LRCR2")
    check(two is not None and 'rn="Rivals Strip"' in str(two.get("d", ""))
          and 'rn="Test Room"' in str(two.get("d", "")),
          f"created Rivals Strip room appears in type 5 list: {two}")
    sink.clear()
    c.on_command("LRCR2", ["LRCR2", "5", "7"])
    seven = msg(sink, "LRCR2")
    check(seven is not None and len(ET.fromstring(str(seven.get("d", "<rooms></rooms>")))) == 0,
          f"created Rivals Strip room stays out of Spectator Arena type 7: {seven}")
    c.on_command("JRC", ["JRC", "5", str(created_cid), "", "0"])
    check(str(c.room_id) == str(created_cid) and str((msg(sink, "JR") or {}).get("s")) == "1",
          f"human can join created room {created_cid}")
    sink.clear()
    c.on_command("LRC", ["LRC"])
    check(c.room_id is None, "LRC leaves the chat room")
    c.on_command("JRC", ["JRC", "5", "1", "", "0"])
    sink.clear()
    c.on_command("RL", ["RL"])
    check(str((msg(sink, "RL") or {}).get("s")) == "1" and c.pending is None, "RL leaves rivals queue/race")
    c.close()
finally:
    srv.shutdown()
    srv.server_close()

if FAILS:
    print(f"RIVALS FAILED: {len(FAILS)} check(s) failed")
    sys.exit(1)
print("RIVALS OK: Rivals Strip room/users/chat, heads-up + bracket challenges, money + pink-slip settlement and validation pass via the separate player-sim server")
