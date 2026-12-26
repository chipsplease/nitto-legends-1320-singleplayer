"""Offline checks for three single-bot activities and friendly Rivals Strip races.

Run:  python tools/test_activity_friendly.py

Covers the Milestone 37 rules without game assets:
- every simulated racer has exactly one activity per 6-minute cycle: tournament,
  Rivals Strip lobby, or team_race for a whole team picked for that cycle's
  automatic Team Rivals match;
- both teams are whole all-bot teams, one seeded match is drawn per cycle, team
  racers are not in the Rivals lobby or tournament payouts, and team rival races
  still use the planned whole teams when a new bot team is founded at the boundary;
- room 1 lists only Rivals-activity bots; team racers and tournament bots stay out;
- the cycle plan (including the team pairing) survives save/load, ignores mid-cycle
  wallet changes, and migrates older saves that only had rivals/tournament;
- style-based friendly Rivals races: grinder/saver 50%, hustler/high roller 10%
  (higher of the two styles per pairing), no cash stake needed, no wallet move,
  Street Credit and W-L still update, queue preview matches the settled event.
Uses temp saves and a fake clock only; never touches the live save or game assets.
"""
from __future__ import annotations

import copy
import json
import random
import re
import shutil
import sys
import tempfile
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import economy  # noqa: E402
import playersim  # noqa: E402
import rivals as rivals_mod  # noqa: E402
import streetcred  # noqa: E402
import teams  # noqa: E402

FAILS: list[str] = []
CHECKS = [0]


def check(cond: bool, msg: str) -> None:
    CHECKS[0] += 1
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def funded_sim(tmp: Path, name: str, now: float, target_cycle: int = 5) -> playersim.PlayerSim:
    """Fresh sim with Strip regulars funded and the plan drawn for target_cycle (1-based)."""
    clock = [now]
    sim = playersim.PlayerSim(save_path=tmp / name, now_fn=lambda: clock[0], buy_parts=False)
    with sim.lock:
        for rid in economy.STRIP_REGULAR_IDS:
            sim.by_id[rid]["wallet"] = 1000
        sim.economy_cycle = int(target_cycle) - 1
        sim._plan_activity_locked()
    return sim


tmp = Path(tempfile.mkdtemp(prefix="nitto_activity_"))
try:
    # ------------------------------------------------------------ three activities, one per bot
    sim = funded_sim(tmp, "plan.json", 2_500_000_000.0, 5)
    plan = dict(sim.activities)
    tr = copy.deepcopy(sim.team_race)
    all_ids = {int(r["id"]) for r in sim.racers}
    team_ids = set(int(x) for x in tr["racer_ids"])
    team_pair = [int(x) for x in tr["team_ids"]]
    block = sim.ledger["teams"]
    eligible = []
    team_bot_ids: dict[int, set[int]] = {}
    for t in teams.iter_teams(block):
        members = list((t.get("members") or {}).values())
        if members and all(m.get("kind") == "bot" for m in members):
            bots = {int(m["i"]) for m in members if m.get("kind") == "bot"}
            if len(bots) >= 2:
                eligible.append(int(t["id"]))
                team_bot_ids[int(t["id"])] = bots
    lobby_ids = {int(p["id"]) for p in sim.rivals_players()}
    rivals_ids = {rid for rid, act in plan.items() if act == "rivals"}
    tour_ids = {rid for rid, act in plan.items() if act == "tournament"}
    check(set(plan) == all_ids and len(plan) == 100
          and set(plan.values()) <= {"tournament", "rivals", "team_race"}
          and set(plan.values()) == {"tournament", "rivals", "team_race"}
          and len(rivals_ids) == economy.LOBBY_BOT_LIMIT == 20
          and team_ids.isdisjoint(rivals_ids) and team_ids.isdisjoint(tour_ids)
          and rivals_ids.isdisjoint(tour_ids)
          and team_ids | rivals_ids | tour_ids == all_ids,
          f"cycle 5 plan gives all 100 racers exactly one activity each: {len(tour_ids)} tournament, {len(rivals_ids)} rivals (20-bot cap), {len(team_ids)} team_race, with no overlap")
    check(len(team_pair) == 2 and len(set(team_pair)) == 2 and set(team_pair) <= set(eligible)
          and tr.get("signed_up") is True and tr.get("mode") in ("heads_up", "bracket")
          and tr.get("cycle") == 5 and tr.get("seed") == "auto-5",
          f"team race pairing is two distinct eligible all-bot teams for cycle 5 with a seeded mode: {tr}")
    check({rid for rid, act in plan.items() if act == "team_race"} == team_ids
          and team_ids == team_bot_ids.get(team_pair[0], set()) | team_bot_ids.get(team_pair[1], set()),
          f"every bot on both whole teams ({team_pair}) gets team_race and nobody else does: {sorted(team_ids)}")
    check(lobby_ids == rivals_ids and not (lobby_ids & team_ids) and not (lobby_ids & tour_ids)
          and sim.summary()["rivals_lobby_ids"] == sorted(lobby_ids)
          and sim.summary()["team_race_ids"] == sorted(team_ids)
          and not any(p.get("in_lobby") for p in sim.players() if p["id"] in team_ids or p["id"] in tour_ids),
          f"/rivals/players and the lobby ids hold only the rivals-activity bots; team racers and tournament bots are absent: lobby={sorted(lobby_ids)}")
    check(teams.auto_rivals_pair(block, sim.racers, 5) == tr
          and teams.auto_rivals_pair(block, sim.racers, 5) == tr,
          "whole-team pairing is deterministic for the cycle and team registry")

    # Run the real cycle-5 boundary: team race uses the planned teams even though
    # the cycle's bot-founded team is created at the same boundary.
    with sim.lock:
        sim.bot_race_at = 1e18
        cycle_plan_team = set(team_ids)
        cycle_plan_pair = list(team_pair)
        cycle_plan_rivals = set(rivals_ids)
        cycle_plan_tour = set(tour_ids)
    sim._now = lambda: 2_500_000_000.0 + 360.0
    check(sim.tick() is True and sim.economy_cycle == 5, "cycle-5 boundary settles")
    tp = sim.team_play()
    races5 = [r for r in tp["rivals"] if int(r.get("cycle", 0)) == 5]
    check(len(races5) == 1 and {int(races5[0]["team1"]["id"]), int(races5[0]["team2"]["id"])} == set(cycle_plan_pair)
          and 2 <= len(races5[0]["matches"]) <= 4,
          f"automatic Team Rivals race for cycle 5 uses the two planned whole teams {cycle_plan_pair}: {races5[0]['summary'] if races5 else None}")
    match_ids = {int(m[side]["id"]) for m in races5[0]["matches"] for side in ("a", "b")}
    check(match_ids <= cycle_plan_team and all(int(m["a"]["team_id"]) == int(races5[0]["team1"]["id"])
                                               and int(m["b"]["team_id"]) == int(races5[0]["team2"]["id"])
                                               for m in races5[0]["matches"]),
          f"matches field racers from the two whole teams only: {sorted(match_ids)} within {sorted(cycle_plan_team)}")
    tpay = {int(e["bot_id"]) for e in sim.ledger["recent"] if e["kind"] == "tournament" and int(e["cycle"]) == 5}
    wins_by_bot = {}
    for e in sim.ledger["recent"]:
        if e["kind"] == "tournament" and int(e["cycle"]) == 5:
            m = re.search(r": (\d+) round win\(s\)", str(e.get("note") or ""))
            if m:
                wins_by_bot[int(e["bot_id"])] = int(m.group(1))
    slips5 = [t for t in sim.ledger["times"] if int(t["cycle"]) == 5]
    slips_by_bot = {}
    for t in slips5:
        slips_by_bot[int(t["bot_id"])] = slips_by_bot.get(int(t["bot_id"]), 0) + 1
    tslips = set(slips_by_bot)
    check(bool(tpay) and len(wins_by_bot) == len(tpay) and tpay <= cycle_plan_tour
          and tslips <= cycle_plan_tour
          and not (tpay & (cycle_plan_team | cycle_plan_rivals))
          and not (tslips & (cycle_plan_team | cycle_plan_rivals))
          and all(wins_by_bot[rid] >= 1 for rid in tpay)
          and slips_by_bot == {rid: w for rid, w in wins_by_bot.items() if w > 0}
          and all(t["source"] == "tournament" for t in slips5),
          f"cycle-5 tournament cash and one time slip per won round go only to tournament-activity bots ({len(tpay)} paid brackets, {sum(slips_by_bot.values())} slips over {len(tslips)} bots), matching round wins; team racers and lobby bots get none")
    # The new plan for cycle 6 again has one activity per bot and a new whole-team pair.
    plan6 = dict(sim.activities)
    tr6 = copy.deepcopy(sim.team_race)
    check(set(plan6) == all_ids and set(plan6.values()) <= {"tournament", "rivals", "team_race"}
          and isinstance(tr6, dict) and set(int(x) for x in tr6["racer_ids"])
          == {rid for rid, act in plan6.items() if act == "team_race"},
          "cycle-6 plan made after the boundary is again one of three activities per bot with its own whole-team pairing")

    # ------------------------------------------------------------ mid-cycle fixed plan + save/load + old-save migration
    sim_f = funded_sim(tmp, "fixed.json", 2_500_100_000.0, 5)
    with sim_f.lock:
        sim_f.bot_race_at = 1e18
    plan_f = dict(sim_f.activities)
    tr_f = copy.deepcopy(sim_f.team_race)
    lobby_f = [int(p["id"]) for p in sim_f.rivals_players()]
    check(len(lobby_f) >= 2,
          f"friendly rig: cycle 5 has a lobby of at least two rivals-activity bots: {lobby_f}")
    with sim_f.lock:
        for rid in lobby_f:             # mid-cycle wallets drop to $0; plan must stay fixed
            sim_f.by_id[rid]["wallet"] = 0
            sim_f.by_id[rid]["sc"] = 10
        sim_f._save("friendly rig")
    check(sim_f.activities == plan_f and [int(p["id"]) for p in sim_f.rivals_players()] == lobby_f,
          "mid-cycle wallet changes do not alter the cycle plan: broke lobby bots keep rivals activity for the cycle")
    reloaded = playersim.PlayerSim(save_path=tmp / "fixed.json", now_fn=lambda: 2_500_100_005.0, buy_parts=False)
    check(reloaded.loaded_from_save and reloaded.activity_cycle == 5
          and reloaded.activities == plan_f and reloaded.team_race == tr_f
          and [int(p["id"]) for p in reloaded.rivals_players()] == lobby_f,
          "save/load restores the same cycle-5 single-activity plan and whole-team pairing")

    # Old save with only rivals/tournament activity values and no team_race plan is replanned.
    old_file = tmp / "oldsave.json"
    old_data = reloaded.export_state()
    old_act = old_data["activity"]
    old_act["bots"] = {rid: ("rivals" if act == "rivals" else "tournament")
                       for rid, act in old_act["bots"].items()}
    old_act.pop("team_race", None)
    old_file.write_text(json.dumps(old_data), encoding="utf-8")
    migrated = playersim.PlayerSim(save_path=old_file, now_fn=lambda: 2_500_100_010.0, buy_parts=False)
    mig_tr = migrated.team_race or {}
    check(migrated.loaded_from_save and set(migrated.activities) == all_ids
          and set(migrated.activities.values()) <= {"tournament", "rivals", "team_race"}
          and isinstance(mig_tr, dict) and len(mig_tr.get("team_ids") or []) == 2
          and {rid for rid, act in migrated.activities.items() if act == "team_race"}
          == set(int(x) for x in mig_tr.get("racer_ids") or []),
          "an older save with only rivals/tournament values is replanned with a whole-team pairing and one valid activity per bot")

    # ------------------------------------------------------------ friendly Rivals Strip races (style-based, SC only)
    check(economy.RIVALS_FRIENDLY_CHANCE_PCT == {"grinder": 50, "saver": 50,
                                                  "hustler": 10, "high_roller": 10}
          and economy.friendly_chance("grinder") == 0.5 and economy.friendly_chance("saver") == 0.5
          and economy.friendly_chance("hustler") == 0.1 and economy.friendly_chance("high_roller") == 0.1
          and economy.pair_friendly_chance("grinder", "hustler") == 0.5
          and economy.pair_friendly_chance("saver", "high_roller") == 0.5
          and economy.pair_friendly_chance("hustler", "high_roller") == 0.1,
          "friendly preference is style-based: grinder/saver 50%, hustler/high roller 10%, pairing uses the higher chance")
    trials = 4000
    grinder_rate = sum(1 for i in range(trials)
                       if economy.race_friendly("grinder", "hustler", random.Random(f"g-{i}"))) / trials
    hustler_rate = sum(1 for i in range(trials)
                       if economy.race_friendly("hustler", "hustler", random.Random(f"h-{i}"))) / trials
    saver_rate = sum(1 for i in range(trials)
                     if economy.race_friendly("saver", "high_roller", random.Random(f"s-{i}"))) / trials
    roller_rate = sum(1 for i in range(trials)
                      if economy.race_friendly("high_roller", "hustler", random.Random(f"r-{i}"))) / trials
    check(0.46 <= grinder_rate <= 0.54 and 0.46 <= saver_rate <= 0.54
          and 0.06 <= hustler_rate <= 0.14 and 0.06 <= roller_rate <= 0.14,
          f"friendly rolls match style rates over {trials} seeded trials: grinder={grinder_rate:.3f} saver={saver_rate:.3f} hustler={hustler_rate:.3f} high_roller={roller_rate:.3f}")

    # Lobby bots are at $0 after their plan is fixed: only a booked friendly race can
    # run. The pending bookings have fixed plans, so a booked cash race is skipped at
    # its slot (no event, no wallet move) and the bookings roll anew until a friendly
    # race is the next booked one.
    with sim_f.lock:
        for rid in lobby_f:
            sim_f.by_id[rid]["wallet"] = 0
            if int(sim_f.by_id[rid]["sc"]) <= 0:
                sim_f.by_id[rid]["sc"] = 10
        sim_f.bot_race_seq = 0
        sim_f.bot_races.clear()
        sim_f.bot_race_at = 1e18
    first = None
    skipped_cash = 0
    for _ in range(40):
        preview = sim_f.upcoming_bot_races(1)
        row = (preview.get("races") or [None])[0]
        if not row or preview.get("lobby_ids") != lobby_f:
            break
        if row.get("friendly"):
            check(int(row["stake"]) == 0 and int(row["seq"]) == int(sim_f.bot_race_seq) + 1,
                  f"queue preview at $0 shows the friendly booking as the next race (stake $0, no wallet check): {row}")
            first = row
            break
        skip_seq = int(row["seq"])
        while sim_f.bot_race_seq < skip_seq:
            with sim_f.lock:
                sim_f.bot_race_at = 2_500_100_000.0
            sim_f.tick(now=2_500_100_000.0)
        check(sim_f.bot_race_event(skip_seq - 1).get("event") is None
              and all(int(sim_f.by_id[rid]["wallet"]) == 0 for rid in lobby_f),
              f"booked cash race #{skip_seq} at $0 is skipped with no event and no wallet change: {row}")
        skipped_cash += 1
    check(first is not None and skipped_cash <= 40,
          f"queue preview at $0 reaches a friendly booked race (after {skipped_cash} skipped cash booking(s)): {first}")
    target_seq = int(first["seq"]) if first else 1
    fresh_sc = {rid: int(sim_f.by_id[rid]["sc"]) for rid in lobby_f}
    while sim_f.bot_race_seq < target_seq:
        with sim_f.lock:
            sim_f.bot_race_at = 2_500_100_000.0
        sim_f.tick(now=2_500_100_000.0)
    ev = sim_f.bot_race_event(target_seq - 1).get("event")
    event = copy.deepcopy(ev) if isinstance(ev, dict) else None
    check(event is not None and int(event["seq"]) == target_seq and event["friendly"] is True
          and int(event["bet"]) == 0 and int(event["stake"]) == 0
          and int(event["r1"]["id"]) == int(first["r1"]["id"])
          and int(event["r2"]["id"]) == int(first["r2"]["id"])
          and all(ary["wallet_before"] == 0 and ary["wallet_delta"] == 0 and ary["wallet_after"] == 0
                  for ary in (event["r1"], event["r2"])),
          f"first friendly slot runs with no wallet and matches the queue preview (seq {target_seq}, stake $0): {event and (event['r1']['name'], event['r2']['name'], event['r1']['wallet_delta'], event['r2']['wallet_delta'])}")
    if event is not None:
        r1, r2 = event["r1"], event["r2"]
        win1 = int(event["winner_id"]) == int(r1["id"])
        exp_sc = streetcred.sc_deltas(int(r1["sc_before"]), int(r2["sc_before"]), win1,
                                      bet=0, crowd=len(lobby_f) - 2)
        check(int(r1["sc_delta"]) == int(exp_sc["player_delta"])
              and int(r2["sc_delta"]) == int(exp_sc["opponent_delta"])
              and int(r1["sc_before"]) == fresh_sc[int(r1["id"])]
              and int(r1["sc_after"]) + int(r2["sc_after"]) >= int(r1["sc_before"]) + int(r2["sc_before"])
              and (int(r1["sc_delta"]) != 0 or int(r2["sc_delta"]) != 0),
              f"friendly race still uses the stock zero-wager Street Credit rule (SC x1, crowd {len(lobby_f) - 2}) and moves SC: {r1['name']} {r1['sc_delta']:+d}, {r2['name']} {r2['sc_delta']:+d}")
        check(not any(int(sim_f.by_id[rid]["wallet"]) != 0 for rid in lobby_f),
              "no lobby bot wallet moved during skipped cash slots and the friendly race")
        led_races = [r for r in sim_f.ledger["races"] if int(r["seq"]) <= target_seq]
        check(len(led_races) >= 1 and led_races[-1]["seq"] == target_seq
              and led_races[-1]["friendly"] is True and int(led_races[-1]["stake"]) == 0
              and sum(int(b.get("wins", 0)) for b in sim_f.ledger["bots"].values()) == len(led_races)
              and sum(int(b.get("losses", 0)) for b in sim_f.ledger["bots"].values()) == len(led_races),
              f"friendly race is booked as one bot W-L result and a zero-stake ledger race; skipped cash slots book nothing ({len(led_races)} race(s), ledger total {sim_f.ledger['races_total']})")
        line = rivals_mod.RivalsRaceDirector.result_line(event)
        check(("in a friendly race" in line or "in a friendly bracket race" in line) and "$" not in line
              and event.get("winner_id") == led_races[-1]["winner_id"],
              f"room result line says friendly with no dollar stake: {line}")
        slips = [t for t in sim_f.ledger["times"] if int(t.get("race_seq") or 0) == target_seq]
        check(len(slips) == 2 and {int(t["bot_id"]) for t in slips} == {int(r1["id"]), int(r2["id"])},
              "friendly race records time slips for both cars")
    # Cash races still work when the same lobby is funded again. Advance the clock
    # past the friendly race's playback window (its two racers become free and are
    # rebooked), then walk the booked next races until a cash one is the next booking:
    # every previewed booking must carry the style stake (or $0 when friendly), and a
    # booked cash race must move exactly one style stake when its slot comes.
    clock_f = [2_500_100_050.0]
    sim_f._now = lambda: clock_f[0]
    with sim_f.lock:
        for rid in lobby_f:
            sim_f.by_id[rid]["wallet"] = 1000
        sim_f.bot_race_at = 1e18
    cash_row = None
    cash_events = 0
    for _ in range(12):
        cash_prev = sim_f.upcoming_bot_races(6)
        row = (cash_prev.get("races") or [None])[0]
        if not row:
            break
        ids_row = (int(row["r1"]["id"]), int(row["r2"]["id"]))
        want = 0 if row["friendly"] else economy.pair_stake(
            sim_f.by_id[ids_row[0]]["style"], sim_f.by_id[ids_row[1]]["style"])
        check(set(ids_row) <= set(lobby_f) and int(row["stake"]) == int(want)
              and int(row["seq"]) == int(sim_f.bot_race_seq) + 1
              and all(int(x["id"]) not in set(cash_prev.get("racing_ids") or [])
                      for x in (row["r1"], row["r2"])),
              f"funded lobby previews booked races with the style stake and no racing bot in a pending row: {row and (row['seq'], row['r1']['name'], row['r2']['name'], row['friendly'], row['stake'])}")
        seq_run = int(row["seq"])
        clock_f[0] += 10.0
        with sim_f.lock:
            sim_f.bot_race_at = clock_f[0] - 0.1
        sim_f.tick()
        cev = sim_f.bot_race_event(seq_run - 1).get("event")
        if not row["friendly"]:
            cash_row = row
            if isinstance(cev, dict):
                cash_events += 1
                ids = [int(cev["r1"]["id"]), int(cev["r2"]["id"])]
                stake = int(cev["stake"])
                win1 = int(cev["winner_id"]) == ids[0]
                check(ids == list(ids_row) and stake == int(row["stake"]) and cev["friendly"] is False
                      and int(cev["bet"]) == stake
                      and int(cev["r1"]["wallet_delta"]) == (stake if win1 else -stake)
                      and int(cev["r2"]["wallet_delta"]) == (-stake if win1 else stake)
                      and cev["r1"]["wallet_after"] == cev["r1"]["wallet_before"] + cev["r1"]["wallet_delta"]
                      and cev["r2"]["wallet_after"] == cev["r2"]["wallet_before"] + cev["r2"]["wallet_delta"],
                      f"booked cash race still moves exactly one style stake from loser to winner with friendly=false: seq {seq_run} ${stake} {ids}")
            break
        clock_f[0] += 40.0
        with sim_f.lock:
            sim_f.bot_race_at = 1e18
    check(cash_row is not None and cash_events == 1,
          f"funded lobby still previews and runs a booked cash race with the style stake: {cash_row and (cash_row['seq'], cash_row['r1']['name'], cash_row['r2']['name'], cash_row['stake'])}")

    # ------------------------------------------------------------ room 1 lists only Rivals-activity bots
    sim_r = funded_sim(tmp, "room.json", 2_500_200_000.0, 5)
    with sim_r.lock:
        sim_r.bot_race_at = 1e18
    lobby_r = {int(p["id"]) for p in sim_r.rivals_players()}
    team_r = {int(x) for x in (sim_r.team_race or {}).get("racer_ids") or []}
    tour_r = {rid for rid, act in sim_r.activities.items() if act == "tournament"}
    svc = rivals_mod.RivalsService()
    sink_r: list[list[tuple[str, object]]] = []
    rc = rivals_mod.RivalsClient(lambda fields: sink_r.append(fields), lambda *a, **k: None, svc)
    rc.state = SimpleNamespace(sim=sim_r, aid="1", username="Tester", team_id=13, role="", admin=False, member=False)
    rc.room_id = 1
    svc.add_client(svc.rooms[1], rc)
    users = ET.fromstring(rc.users_xml(svc.rooms[1]))
    uids = [u.attrib["i"] for u in users]
    check(uids[0] == "1" and set(int(x) for x in uids[1:]) == lobby_r and len(uids) == 1 + len(lobby_r)
          and not any(int(x) in team_r or int(x) in tour_r for x in uids[1:]),
          f"Rivals Strip room 1 LRCU lists Tester plus only the {len(lobby_r)} Rivals-activity bots; team racers and tournament bots are absent")
    sink_r.clear()
    rc.on_lrcr2(["LRCR2", "5", "5"])
    lr = [dict((str(k), v) for k, v in fields) for fields in sink_r if dict(fields).get("ac") == "LRCR2"]
    node = ET.fromstring(str(lr[-1]["d"])) if lr else ET.Element("empty")
    check(len(node) == 1 and node[0].attrib.get("rc") == str(1 + len(lobby_r)),
          f"LRCR2 area 5 counts only room 1 humans + Rivals-activity bots: rc={node[0].attrib.get('rc') if len(node) else None}")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"test_activity_friendly: {CHECKS[0]} checks, {len(FAILS)} failed")
if FAILS:
    sys.exit(1)
