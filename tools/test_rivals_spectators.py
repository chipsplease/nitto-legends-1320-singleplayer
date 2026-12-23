"""

Run:  python nitto1320/tools/test_rivals_spectators.py

Offline checks for Milestone 39: Rivals Strip lobby bots split between the
Next Match race queue and idle spectators; a spectator challenged by a human
races and is added to the queue afterwards; human challenges are accepted even
while a lobby bot race is being spectated (the bot-race stream is stopped
instead of rejecting the challenge with -1). Uses temporary saves and fake
clocks only; never touches work/saves/default.
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
import time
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
CHECKS = [0]


def check(cond: bool, msg: str) -> None:
    CHECKS[0] += 1
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def wait_for(predicate, timeout: float = 3.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def msg(sink: list[list[tuple[str, object]]], ac: str, start: int = 0) -> dict | None:
    for fields in reversed(sink[start:]):
        d = {str(k): v for k, v in fields}
        if d.get("ac") == ac:
            return d
    return None


def msgs(sink: list[list[tuple[str, object]]], ac: str, start: int = 0) -> list[dict]:
    return [{str(k): v for k, v in fields} for fields in sink[start:] if dict(fields).get("ac") == ac]


def fresh_rig(sim: playersim.PlayerSim, clock: list[float]) -> None:
    with sim.lock:
        for rid in economy.STRIP_REGULAR_IDS:
            sim.by_id[rid]["wallet"] = 1000
            sim.by_id[int(rid)]["sc"] = 10
        sim.economy_cycle = 3          # cycle 4 rig: 9-bot lobby
        sim.bot_race_at = clock[0] + 3600.0


def fresh_game(adapter) -> server.GameState:
    g = server.GameState()
    g.sim = adapter
    g.money, g.points, g.sc = 25000, 100, 1234
    ok, _ = g.dev_update({"add_car": {"model": 13, "color": "E0E0E0", "select": True}})
    check(ok, "test rig: added second car for the human Rivals challenge")
    return g


tmp = Path(tempfile.mkdtemp(prefix="nitto_spectators_"))
saved_timing = {
    "BOT_RACE_DIRECTOR_POLL_S": rivals.BOT_RACE_DIRECTOR_POLL_S,
    "BOT_RACE_RRA_DELAY_S": rivals.BOT_RACE_RRA_DELAY_S,
    "BOT_RACE_INTRO_WAIT_S": rivals.BOT_RACE_INTRO_WAIT_S,
    "BOT_RACE_PLAYBACK_LEAD_S": rivals.BOT_RACE_PLAYBACK_LEAD_S,
    "BOT_RACE_LIGHTS_DELAY_S": rivals.BOT_RACE_LIGHTS_DELAY_S,
    "BOT_RACE_RESULT_MARGIN_S": rivals.BOT_RACE_RESULT_MARGIN_S,
    "BOT_RACE_RETURN_HOLD_S": rivals.BOT_RACE_RETURN_HOLD_S,
    "BOT_RACE_HOLD_LEASE_S": rivals.BOT_RACE_HOLD_LEASE_S,
    "BOT_RACE_UNSPECTATED_MARGIN_S": rivals.BOT_RACE_UNSPECTATED_MARGIN_S,
    "BOT_RACE_POLL_SECONDS": rivals.BOT_RACE_POLL_SECONDS,
    "BOT_RACE_ROSTER_POLL_SECONDS": rivals.BOT_RACE_ROSTER_POLL_SECONDS,
    "BOT_RACE_QUEUE_POLL_SECONDS": rivals.BOT_RACE_QUEUE_POLL_SECONDS,
}
director = None
try:
    # ------------------------------------------------------------ sim queue split
    clock = [2_000_000.0]
    save_file = tmp / "playersim.json"
    sim = playersim.PlayerSim(save_path=save_file, now_fn=lambda: clock[0], buy_parts=False)
    fresh_rig(sim, clock)
    cycle4_lobby = [5001, 5004, 5006, 5007, 5032, 5033, 5035, 5037, 5039]
    queued0 = cycle4_lobby[:6]
    spectators0 = cycle4_lobby[6:]
    check(playersim.PlayerSim._rivals_queue_target(1) == 0
          and playersim.PlayerSim._rivals_queue_target(2) == 2
          and playersim.PlayerSim._rivals_queue_target(3) == 2
          and playersim.PlayerSim._rivals_queue_target(4) == 2
          and playersim.PlayerSim._rivals_queue_target(9) == 6
          and playersim.PlayerSim._rivals_queue_target(10) == 8,
          "queue target is even and always leaves at least one spectator for 3+ lobby bots")
    lobby = sim.rivals_players()
    check([int(p["id"]) for p in lobby] == cycle4_lobby
          and [int(p["id"]) for p in lobby if p.get("in_queue")] == queued0
          and [int(p["id"]) for p in lobby if p.get("spectating")] == spectators0
          and all(p.get("in_queue") is (not p.get("spectating")) for p in lobby),
          f"9-bot lobby splits into 6 queued racers and 3 idle spectators: {[(p['id'], p['in_queue']) for p in lobby]}")
    summary = sim.summary(advance=False)
    check(summary.get("rivals_queued_ids") == queued0
          and summary.get("rivals_spectator_ids") == spectators0,
          f"health/summary exposes queued and spectator ids: queued={summary.get('rivals_queued_ids')} spectators={summary.get('rivals_spectator_ids')}")

    up0 = sim.upcoming_bot_races(4)
    up0_ids = [int(r["r1"]["id"]) for r in up0.get("races") or []] + [int(r["r2"]["id"]) for r in up0.get("races") or []]
    check(up0.get("lobby_ids") == cycle4_lobby and up0.get("queued_ids") == queued0
          and up0.get("spectator_ids") == spectators0
          and len(up0.get("races") or []) == 3 and set(up0_ids) == set(queued0)
          and not (set(up0_ids) & set(spectators0)),
          f"upcoming queue lists only the 6 queued racers (spectators absent from every row): {up0.get('races')}")

    clock[0] += 10.0
    with sim.lock:
        sim.bot_race_at = clock[0] - 0.1
    sim.tick()
    ev = sim.bot_race_event(0)["event"]
    check(ev is not None and {int(ev["r1"]["id"]), int(ev["r2"]["id"])} <= set(queued0),
          f"the bot race draws only from the queued racers: {ev and (ev['r1']['id'], ev['r2']['id'])}")

    # Challenge a spectator, match finishes via /match with rivals_queue_after=True.
    spectator = next(p for p in sim.rivals_players() if p.get("spectating"))
    sid = int(spectator["id"])
    res = sim.match({
        "opponent_id": sid, "player_rt": 0.5, "player_et": 12.5, "mode": "heads_up",
        "street_cred": True, "player_sc": 10, "bet": 0, "crowd": 7,
        "rivals_queue_after": True,
    })
    queue1 = list(sim.rivals_queue_ids)
    expected_queue1 = queued0[1:] + [sid]
    expected_spectators1 = [x for x in cycle4_lobby if x not in expected_queue1]
    check(res.get("rivals_in_queue") is True and sid in queue1
          and queue1 == expected_queue1
          and 5001 not in queue1 and len(queue1) == 6,
          f"after a human race the challenged spectator joins the queue and the oldest queued bot steps out to spectate: {queue1} (sid={sid})")
    after = {int(p["id"]): p for p in sim.rivals_players()}
    check(after[sid].get("in_queue") is True and after[sid].get("spectating") is False
          and after[5001].get("in_queue") is False and after[5001].get("spectating") is True,
          f"lobby statuses swap: {sid} queued, 5001 spectating")
    up1 = sim.upcoming_bot_races(4)
    up1_ids = [int(r["r1"]["id"]) for r in up1.get("races") or []] + [int(r["r2"]["id"]) for r in up1.get("races") or []]
    check(up1.get("queued_ids") == queue1 and up1.get("spectator_ids") == expected_spectators1
          and sid in up1_ids and set(up1_ids) == set(queue1) and 5001 not in up1_ids,
          f"the refreshed Next Match queue shows the newly queued bot and drops the new spectator: {up1.get('races')}")
    saved = json.loads(save_file.read_text(encoding="utf-8"))
    check(saved.get("rivals_queue") == {"cycle": 4, "queued": queue1},
          f"the queue subset is persisted in the save file: {saved.get('rivals_queue')}")
    # Restore validation: a fresh rig at the same lobby keeps the saved queue.
    clock_r = [clock[0]]
    restored = playersim.PlayerSim(now_fn=lambda: clock_r[0], buy_parts=False)
    fresh_rig(restored, clock_r)
    with restored.lock:
        restored._restore_rivals_queue_locked(saved.get("rivals_queue"))
    rp = {int(p["id"]): p for p in restored.rivals_players()}
    check(restored.rivals_queue_ids == queue1 and rp[sid].get("in_queue") is True
          and rp[5001].get("spectating") is True
          and restored.upcoming_bot_races(4).get("queued_ids") == queue1,
          f"restored queue keeps the promoted bot in the queue: {restored.rivals_queue_ids}")
    # A stale/old-cycle or corrupt queue is rebuilt for the current lobby.
    with sim.lock:
        sim.economy_cycle = 4
        sim._plan_activity_locked()
    sim.rivals_players()
    lobby_next = [int(r["id"]) for r in sim._rivals_lobby_racers_locked()]
    target_next = playersim.PlayerSim._rivals_queue_target(len(lobby_next))
    check(sim.rivals_queue_cycle == 5 and sim.rivals_queue_ids == lobby_next[:target_next]
          and len(sim.rivals_queue_ids) == target_next,
          f"a new cycle rebuilds the queue for the new lobby: cycle={sim.rivals_queue_cycle} queued={sim.rivals_queue_ids} lobby={lobby_next}")

    # ------------------------------------------------------------ mock + director
    rivals.BOT_RACE_DIRECTOR_POLL_S = 0.03
    rivals.BOT_RACE_RRA_DELAY_S = 0.02
    rivals.BOT_RACE_INTRO_WAIT_S = 0.02
    rivals.BOT_RACE_PLAYBACK_LEAD_S = 0.04
    rivals.BOT_RACE_LIGHTS_DELAY_S = 0.02
    rivals.BOT_RACE_RESULT_MARGIN_S = 0.02
    rivals.BOT_RACE_RETURN_HOLD_S = 0.10
    rivals.BOT_RACE_HOLD_LEASE_S = 2.0
    rivals.BOT_RACE_UNSPECTATED_MARGIN_S = 0.02
    rivals.BOT_RACE_POLL_SECONDS = 0.02
    rivals.BOT_RACE_ROSTER_POLL_SECONDS = 0.03
    rivals.BOT_RACE_QUEUE_POLL_SECONDS = 0.05

    clock2 = [3_000_000.0]
    simd = playersim.PlayerSim(save_path=tmp / "playersim_dir.json", now_fn=lambda: clock2[0], buy_parts=False)
    fresh_rig(simd, clock2)
    simd.economy_cycle = 3
    simd.bot_race_at = clock2[0] + 3600.0

    class Adapter:
        def __init__(self, s):
            self.s = s
            self.hold_calls: list[tuple[str, float]] = []

        def players(self):
            return self.s.players()

        def rivals_players(self):
            return self.s.rivals_players()

        def bot_race(self, after=None):
            return self.s.bot_race_event(after)

        def hold_bot_races(self, token, seconds=0.0):
            self.hold_calls.append((str(token), float(seconds)))
            return self.s.hold_bot_races(token, seconds)

        def upcoming_bot_races(self, limit=4):
            return self.s.upcoming_bot_races(limit)

        def match(self, payload):
            return self.s.match(payload)

    adapter = Adapter(simd)
    svc = rivals.RivalsService()
    logs_d: list[str] = []
    director = svc.attach_director(lambda: adapter, lambda *parts: logs_d.append(" ".join(str(p) for p in parts)))
    check(wait_for(lambda: director.last_seq == 0, 1.5) and director.is_running(),
          f"director attached for spectator challenge test: {logs_d[-3:]}")

    g = fresh_game(adapter)
    human_car = str(max(int(c.i) for c in g.cars))
    sink: list[list[tuple[str, object]]] = []
    logs_c: list[str] = []
    c = rivals.RivalsClient(lambda f: sink.append(list(f)),
                            lambda *parts: logs_c.append(" ".join(str(p) for p in parts)),
                            svc, watch_bot_races=True)
    c.bind("MOCK-GUID-SPEC", g)
    c.on_command("JRC", ["JRC", "5", "1", "", "0"])
    c.on_command("GR", ["GR"])
    check(wait_for(lambda: len(c.queue_sent) == 3, 1.0),
          f"GR fills the Next Match queue with 3 queued pairs from the 6 queued bots: {[n['seq'] for n in c.queue_sent]}")

    clock2[0] += 10.0
    with simd.lock:
        simd.bot_race_at = clock2[0] - 0.1
    simd.tick()
    evd = simd.bot_race_event(0)["event"]
    evd["duration_ms"] = 1500
    bot_pair = (int(evd["r1"]["id"]), int(evd["r2"]["id"]))
    check(wait_for(lambda: msg(sink, "R4T") is not None, 2.0),
          f"bot race #1 reaches R4T on the spectating client: {logs_d[-4:]}")

    # Challenge an idle spectator WHILE the bot race is on screen.
    target = next(p for p in simd.rivals_players() if p.get("spectating"))
    tid, tcar = int(target["id"]), int(target["car_id"])
    pre_q = list(simd.rivals_queue_ids)
    sink_cut = len(sink)
    c.on_command("RRQ", ["RRQ", human_car, str(tid), str(tcar), "0", "-1"])
    rrq_reply = msg(sink, "RRQ", sink_cut)
    check(rrq_reply is not None and str(rrq_reply.get("s")) == "0" and c.pending is not None
          and c.pending.get("phase") == "requesting",
          f"spectator challenge during a bot race is accepted immediately (RRQ s=0), not rejected with -1: {rrq_reply} logs={logs_c[-2:]}")
    check(any("interrupting bot race view" in line for line in logs_c)
          and any(f"challenge {target['name']} (spectating)" in line for line in logs_c),
          f"mock logs the spectator challenge and the interrupted bot-race view: {logs_c[-3:]}")
    check(wait_for(lambda: any(m.get("ac") == "RRA" and f'r1id="{tid}"' in str(m.get("d"))
                              for m in [{str(k): v for k, v in f} for f in sink[sink_cut:]]), 2.0),
          f"human RRA for the challenged spectator arrives during/after the interrupted bot view: {logs_c[-4:]}")
    after_cut = [{str(k): v for k, v in f} for f in sink[sink_cut:]]
    bot_after = [m for m in after_cut if m.get("ac") in ("RO", "I", "R4T", "RW")]
    check(not bot_after,
          f"no leftover bot-race messages (RO/I/R4T/RW) are sent after the human challenge claims the client: {[m.get('ac') for m in after_cut]}")
    check(wait_for(lambda: director.summary().get("current") is None and not director.summary().get("spectating"), 1.5),
          f"the director aborts the interrupted bot race promptly: {director.summary()}")
    check(not any(m.get("ac") == "RW" and str(bot_pair[0]) in str(m.get("d")) and str(bot_pair[1]) in str(m.get("d"))
                  for m in after_cut),
          "the interrupted bot race's RW was not sent over the human race")

    # Complete the human race: RO -> RR -> RD; the spectator joins the queue.
    sink_ro = len(sink)
    c.on_command("RO", ["RO"])
    ro_reply = msg(sink, "RO", sink_ro)
    check(ro_reply is not None and int(ro_reply.get("t", 0)) >= 33,
          f"human RO receives the stage countdown: {ro_reply}")
    c.on_command("RR", ["RR", "0", "md5"])
    time.sleep(0.14)
    # The human finish/victory screen must stay up before any lobby bot race is shown.
    saved_return_hold = rivals.BOT_RACE_RETURN_HOLD_S
    rivals.BOT_RACE_RETURN_HOLD_S = 0.4
    sink_rw = len(sink)
    c.on_command("RD", ["RD", "12.500", "90.00"])
    human_rw = msg(sink, "RW", sink_rw)
    check(human_rw is not None and f'wid="1"' in str(human_rw.get("d")),
          f"human RD posts RW with the human as winner: {human_rw}")
    hold_deadline = c.human_result_until
    check(c.pending is None and c._human_race_pending() and hold_deadline - time.monotonic() > 0.2
          and not msgs(sink, "RRA", sink_rw),
          f"after human RD/RW the finish screen holds the room: pending=None but still busy, deadline in {hold_deadline - time.monotonic():.2f} s, no RRA sent over the result")
    check(wait_for(lambda: simd.summary(advance=False)["bot_race_held"] is True, 0.5),
          f"the client watcher keeps the sim bot-race clock held during the human finish screen: {simd.summary(advance=False).get('bot_race_held')}")
    with simd.lock:
        simd.bot_race_at = clock2[0] - 0.1
    held_tick = simd.tick()
    check(held_tick is False and simd.bot_race_seq == 1 and not msgs(sink, "RRA", sink_rw),
          f"a bot race due during the result hold does not settle and no RRA replaces the victory screen: tick={held_tick} seq={simd.bot_race_seq} RRA={len(msgs(sink, 'RRA', sink_rw))}")
    check(wait_for(lambda: not c._human_race_pending(), 1.2) and not msgs(sink, "RRA", sink_rw),
          f"the result hold lasts its full window and still sends no bot RRA during it: remaining={c.human_result_until - time.monotonic():.2f}")
    client_hold = "rivals-" + c._bot_hold_client_id
    check(wait_for(lambda: client_hold not in list(simd.bot_holds.keys()), 1.0),
          f"the client watcher releases its finish-screen lease once the window ends: holds={list(simd.bot_holds.keys())} token={c.bot_hold_token}")
    check(wait_for(lambda: simd.bot_race_seq == 2, 1.0),
          f"the waiting bot race settles only after the result hold releases: seq={simd.bot_race_seq}")
    ev2 = simd.bot_race_event(1).get("event")
    check(ev2 is not None and int(ev2.get("seq", 0)) == 2 and time.monotonic() >= hold_deadline,
          f"the settled event is the next bot race #2 and happened after the finish-screen deadline: {ev2 and ev2.get('seq')}")
    check(wait_for(lambda: len(msgs(sink, "RRA", sink_rw)) >= 1, 1.5),
          f"after the result hold the waiting bot race is announced to the client: {logs_d[-4:]} logs={logs_c[-4:]}")
    after_hold_rras = msgs(sink, "RRA", sink_rw)
    rra2_el = ET.fromstring(str(after_hold_rras[0]["d"])) if after_hold_rras else None
    check(rra2_el is not None and (int(rra2_el.attrib["r1id"]), int(rra2_el.attrib["r2id"]))
          == (int(ev2["r1"]["id"]), int(ev2["r2"]["id"])) and time.monotonic() >= hold_deadline,
          f"the post-hold RRA is the next queued bot race ({ev2['r1']['id']} vs {ev2['r2']['id']}) and goes out only after the deadline: {after_hold_rras[:1]}")
    rivals.BOT_RACE_RETURN_HOLD_S = saved_return_hold
    new_q = list(simd.rivals_queue_ids)
    check(tid in new_q and new_q != pre_q and new_q[0] != tid
          and len(new_q) == len(pre_q) and c.pending is None,
          f"the challenged spectator is added to the race queue after the human race: {pre_q} -> {new_q}")
    check(any("queue after human race" in line and target["name"] in line and "now in the race queue" in line
              for line in logs_c),
          f"mock logs the spectator joining the race queue: {logs_c[-4:]}")
    demoted = [rid for rid in pre_q if rid not in new_q]
    check(len(demoted) == 1 and any(p["id"] == demoted[0] and p.get("spectating")
                                    for p in simd.rivals_players()),
          f"one previously queued bot becomes an idle spectator: demoted={demoted}")
    check(wait_for(lambda: any(tid in (int(n["uid1"]), int(n["uid2"])) for n in c.queue_sent), 2.0)
          and all(demoted[0] not in (int(n["uid1"]), int(n["uid2"])) for n in c.queue_sent),
          f"the client's Next Match queue refreshes to show the newly queued bot and drop the demoted one: {c.queue_sent}")
    check(g.money == 25000 and len(g.cars) >= 2,
          f"the friendly human race left the human wallet/cars untouched (money={g.money})")

    # ------------------------------------------------------------ queued bot also accepts
    g2 = fresh_game(adapter)
    human_car2 = str(max(int(c.i) for c in g2.cars))
    queued_bot = next(p for p in simd.rivals_players() if p.get("in_queue"))
    sink_q: list[list[tuple[str, object]]] = []
    cq = rivals.RivalsClient(lambda f: sink_q.append(list(f)), lambda *parts: None, svc)
    cq.bind("MOCK-GUID-QUEUED", g2)
    cq.on_command("JRC", ["JRC", "5", "1", "", "0"])
    cq.on_command("RRQ", ["RRQ", human_car2, str(queued_bot["id"]), str(queued_bot["car_id"]), "0", "-1"])
    reply_q = msg(sink_q, "RRQ")
    check(reply_q is not None and str(reply_q.get("s")) == "0" and cq.pending is not None,
          f"a queued lobby bot also accepts a human challenge instead of rejecting it: {reply_q}")
    cq.close_timers()
    cq.close()
    c.close()

    # ------------------------------------------------------------ legacy per-client bot display interrupt
    g3 = fresh_game(adapter)
    human_car3 = str(max(int(c.i) for c in g3.cars))
    sink_l: list[list[tuple[str, object]]] = []
    logs_l: list[str] = []
    cl = rivals.RivalsClient(lambda f: sink_l.append(list(f)),
                             lambda *parts: logs_l.append(" ".join(str(p) for p in parts)),
                             rivals.RivalsService(), watch_bot_races=False)
    cl.bind("MOCK-GUID-LEGACY", g3)
    cl.on_command("JRC", ["JRC", "5", "1", "", "0"])
    legacy_ev = copy.deepcopy(evd)
    legacy_ev["seq"] = 99
    legacy_ev["created_at"] = time.time()
    legacy_ev["duration_ms"] = 1500
    cl._start_bot_display(legacy_ev)
    check(wait_for(lambda: msg(sink_l, "R4T") is not None, 1.5),
          f"legacy per-client bot display reaches R4T: {logs_l[-3:]}")
    target_l = next(p for p in simd.rivals_players() if p.get("spectating"))
    cut_l = len(sink_l)
    cl.on_command("RRQ", ["RRQ", human_car3, str(target_l["id"]), str(target_l["car_id"]), "0", "-1"])
    reply_l = msg(sink_l, "RRQ", cut_l)
    check(reply_l is not None and str(reply_l.get("s")) == "0" and cl.pending is not None,
          f"legacy per-client bot display is also interrupted by an accepted human challenge: {reply_l} {logs_l[-3:]}")
    check(wait_for(lambda: not cl.bot_display_active(), 1.0),
          f"legacy bot display thread stops once the human challenge claims the client: {logs_l[-3:]}")
    check(wait_for(lambda: any(m.get("ac") == "RRA" and f'r1id="{target_l["id"]}"' in str(m.get("d"))
                              for m in [{str(k): v for k, v in f} for f in sink_l[cut_l:]]), 2.0),
          f"human RRA arrives after interrupting the legacy bot display: {logs_l[-4:]}")
    legacy_after = [{str(k): v for k, v in f} for f in sink_l[cut_l:]]
    check(not [m for m in legacy_after if m.get("ac") in ("RW", "R4T", "RO", "I")],
          f"legacy bot display sends no further RO/I/R4T/RW after the human challenge: {[m.get('ac') for m in legacy_after]}")
    cl.close_timers()
    cl.close()
    check(wait_for(lambda: svc.room_clients(svc.room(1)) == [], 1.0),
          "challenge test clients leave room 1 cleanly")
finally:
    if director is not None:
        try:
            director.stop()
        except Exception:
            pass
    for name, value in saved_timing.items():
        setattr(rivals, name, value)
    shutil.rmtree(tmp, ignore_errors=True)

if FAILS:
    print(f"RIVALS SPECTATORS FAILED: {len(FAILS)} check(s) failed")
    sys.exit(1)
print(f"RIVALS SPECTATORS OK: {CHECKS[0]} checks - lobby queue/spectator split, spectator challenge adds to queue, and bot-race views yield to human challenges")
