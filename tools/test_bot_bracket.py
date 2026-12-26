"""Offline checks for Milestone 49: bracket dial-in races between simulated players.

Run:  python tools/test_bot_bracket.py

Uses temporary saves and a fake clock only; never touches work/saves/default or
game assets. Covers, for bot-vs-bot Rivals Strip races:
- the seeded mode coin (about half of bot races are bracket dial-in races);
- the user-confirmed bracket rules: lowest rt + et - dial-in wins, a red light
  loses, a breakout (et quicker than the dial-in) loses, both out go to the bot
  closer to its dial-in, dead-even ties go to the lower reaction time and then
  to a seeded pick that does not disturb the RNG when no tie-break is needed;
- each bot dials its own bt and sprays nitrous exactly like a heads-up pass, so
  spraying can push a bot under its dial-in;
- the same friendly/cash stake roll, wallet settlement and Street Credit rule;
- shared W-L and overall streak, plus a separate bracket win streak that only a
  bracket win extends and any loss resets (best value kept);
- the room-view trace handicap: the quicker-dial lane waits out the dial-in gap,
  so the slower-dial car launches first and the visible finish order matches
  the scored result;
- the upcoming-races preview (mode, dial-ins, stake) matching the settled race;
- save/load and old-save migration of the new ledger fields;
- the Top King of the Hill Streaks leaderboard XML: Bracket group filled from
  the best bracket win streak, Head to Head still from the overall best streak;
- the in-game host: bracket RRA carries both dial-ins, R4T stays td=0, the
  result line and race record report bracket / breakout details.
"""
from __future__ import annotations

import json
import random
import shutil
import sys
import tempfile
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import economy  # noqa: E402
import leaderboard  # noqa: E402
import ledger  # noqa: E402
import playersim  # noqa: E402
import rivals  # noqa: E402
import streetcred  # noqa: E402

FAILS: list[str] = []
CHECKS = [0]


def check(cond: bool, msg: str) -> None:
    CHECKS[0] += 1
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def perf(rt: float, et: float) -> dict:
    return {"rt": float(rt), "et": float(et), "ts": 100.0,
            "total": round(float(rt) + float(et), 6), "nitrous_used": 0.0}


tmp = Path(tempfile.mkdtemp(prefix="nitto_bracket_"))
try:
    # ------------------------------------------------------------ pure bracket rules
    v = economy.judge_bracket(perf(0.60, 13.00), perf(0.70, 12.60), 12.50, 12.00, random.Random(1))
    check(v["win1"] is True and v["total1"] == 1.10 and v["total2"] == 1.30
          and not v["breakout1"] and not v["breakout2"] and v["tie_break"] is None
          and v["winner_reason"] == "dial-in total" and v["loser_reason"] == "slower dial-in total",
          f"lowest rt + et - dial-in wins: {v}")

    v = economy.judge_bracket(perf(0.50, 11.90), perf(0.70, 13.50), 12.00, 12.80, random.Random(2))
    check(v["win1"] is False and v["breakout1"] is True and v["breakout2"] is False
          and v["total1"] < v["total2"] and v["winner_reason"] == "opponent breakout"
          and v["loser_reason"] == "breakout" and v["tie_break"] is None,
          f"a bot quicker than its dial-in breaks out and loses even with the lower total: {v}")

    # Both under their dial-in by .10 (bot 1) and .05 (bot 2): bot 2 is closer to its dial
    # and wins, although bot 1 has the lower corrected total (.40 vs .90).
    v = economy.judge_bracket(perf(0.50, 11.90), perf(0.95, 12.55), 12.00, 12.60, random.Random(3))
    check(v["win1"] is False and v["breakout1"] is True and v["breakout2"] is True
          and v["total1"] < v["total2"] and v["tie_break"] == "closer_to_dial"
          and v["winner_reason"] == "both broke out; closer to dial-in" and v["loser_reason"] == "breakout",
          f"if both break out the bot closer to its dial-in wins (even with the worse corrected total): {v}")

    tie_a = economy.judge_bracket(perf(0.60, 11.90), perf(0.60, 12.90), 12.00, 13.00, random.Random(7))
    tie_b = economy.judge_bracket(perf(0.60, 11.90), perf(0.60, 12.90), 12.00, 13.00, random.Random(7))
    picks = {economy.judge_bracket(perf(0.60, 11.90), perf(0.60, 12.90), 12.00, 13.00,
                                   random.Random(seed))["win1"] for seed in range(30)}
    check(tie_a == tie_b and tie_a["tie_break"] == "seeded" and picks == {True, False}
          and tie_a["winner_reason"] == "seeded pick after both broke out",
          f"both broke out by the same margin is a seeded pick, deterministic per race rng: {tie_a} picks={picks}")

    v = economy.judge_bracket(perf(-0.02, 13.50), perf(0.90, 16.00), 12.50, 15.00, random.Random(4))
    check(v["win1"] is False and v["foul1"] is True and v["loser_reason"] == "red light"
          and v["winner_reason"] == "opponent red light",
          f"a red light loses: {v}")
    both_foul = {economy.judge_bracket(perf(-0.01, 13.5), perf(-0.02, 13.0), 12.0, 12.0,
                                       random.Random(seed))["win1"] for seed in range(20)}
    vf = economy.judge_bracket(perf(-0.01, 13.5), perf(-0.02, 13.0), 12.0, 12.0, random.Random(5))
    check(vf["tie_break"] == "seeded" and vf["loser_reason"] == "red light" and both_foul == {True, False},
          f"both red-lit is a seeded pick: {vf} picks={both_foul}")

    v = economy.judge_bracket(perf(0.60, 13.40), perf(0.65, 12.35), 13.00, 12.00, random.Random(6))
    check(v["win1"] is True and abs(v["total1"] - v["total2"]) < 1e-9 and v["tie_break"] == "reaction_time"
          and v["winner_reason"] == "dial-in total tie; lower reaction time",
          f"a dead-even corrected total goes to the lower reaction time: {v}")
    v = economy.judge_bracket(perf(0.60, 13.40), perf(0.60, 12.40), 13.00, 12.00, random.Random(6))
    even_picks = {economy.judge_bracket(perf(0.60, 13.40), perf(0.60, 12.40), 13.00, 12.00,
                                        random.Random(seed))["win1"] for seed in range(30)}
    check(v["tie_break"] == "seeded" and even_picks == {True, False}
          and v["winner_reason"] == "dead heat; seeded pick",
          f"level reaction times too is a seeded pick: {v} picks={even_picks}")

    r_a = random.Random("rng-order")
    economy.judge_bracket(perf(0.60, 13.00), perf(0.70, 12.60), 12.50, 12.00, r_a)
    after_a = r_a.random()
    r_b = random.Random("rng-order")
    after_b = r_b.random()
    check(after_a == after_b, "a normal bracket decision does not draw from the race rng (preview and settlement stay aligned)")

    # ------------------------------------------------------------ dial-in handicap and traces
    check(economy.bracket_launch_delays(12.0, 13.0) == (1.0, 0.0)
          and economy.bracket_launch_delays(13.0, 12.0) == (0.0, 1.0)
          and economy.bracket_launch_delays(12.5, 12.5) == (0.0, 0.0),
          "the quicker-dial lane waits out exactly the dial-in gap; equal dials launch together")

    p_quick_dial = perf(0.60, 13.00)   # dial 12.0 -> corrected 1.60
    p_slow_dial = perf(0.60, 13.80)    # dial 13.0 -> corrected 1.40 (wins despite the slower raw ET)
    d1, d2 = economy.bracket_launch_delays(12.0, 13.0)
    tr = economy.race_traces(p_quick_dial, p_slow_dial, d1, d2)
    lead = economy.BOT_RACE_LIGHT_LEAD_SECONDS
    check(d1 == 1.0 and d2 == 0.0
          and abs(tr["duration_ms"] / 1000.0 - (lead + 1.0 + 0.6 + 13.0)) < 0.002
          and abs(tr["r1"][11] - economy.BOT_RACE_STAGED_DISTANCE) < 1e-6 and tr["r2"][11] > economy.BOT_RACE_STAGED_DISTANCE
          and abs(tr["r1"][15] - economy.BOT_RACE_STAGED_DISTANCE) < 1e-6 and tr["r1"][16] > economy.BOT_RACE_STAGED_DISTANCE,
          f"quicker-dial car stays staged while the slower-dial car launches first, playback covers the handicap: delay {d1}/{d2} duration {tr['duration_ms']} r1[11]={tr['r1'][11]} r2[11]={tr['r2'][11]} r1[15..16]={tr['r1'][15:17]}")
    cross1 = next((k for k, dist in enumerate(tr["r1"]) if dist >= economy.BOT_RACE_FINISH_FEET), None)
    cross2 = next((k for k, dist in enumerate(tr["r2"]) if dist >= economy.BOT_RACE_FINISH_FEET), None)
    hv = economy.judge_bracket(p_quick_dial, p_slow_dial, 12.0, 13.0, random.Random("trace"))
    check(cross1 is not None and cross2 is not None and cross2 < cross1 and hv["win1"] is False,
          f"the slower-dial car visibly crosses first and wins on corrected total: crossings {cross1} vs {cross2}, verdict {hv}")
    base = economy.race_traces(p_quick_dial, p_slow_dial)
    check(abs(base["duration_ms"] / 1000.0 - (lead + 0.6 + 13.8)) < 0.002
          and abs(base["r1"][10] - economy.BOT_RACE_STAGED_DISTANCE) < 1e-6 and base["r1"][11] > economy.BOT_RACE_STAGED_DISTANCE
          and base["r2"][11] > economy.BOT_RACE_STAGED_DISTANCE,
          "heads-up traces still launch both lanes together with no handicap")

    # ------------------------------------------------------------ sim: 60 real bot races
    clock = [3_000_000.0]
    save_file = tmp / "playersim.json"
    sim = playersim.PlayerSim(save_path=save_file, now_fn=lambda: clock[0], buy_parts=False)
    with sim.lock:
        for rid in economy.STRIP_REGULAR_IDS:
            sim.by_id[rid]["wallet"] = 100000
            # Rig a full nitrous kit on every Strip regular so spraying (and breakouts) really happen.
            sim.by_id[rid]["nitrous_shot"] = 150.0
            sim.by_id[rid]["nitrous_tank"] = 100.0
            sim.by_id[rid]["nitrous_remaining"] = 100.0
        sim.economy_cycle = 3
        sim.economy_at = clock[0] + 10_000_000.0   # keep the cycle-4 lobby fixed across the long fake clock run
        sim.bot_race_at = 1e18
    sim._plan_activity_locked()                   # fixed 20-bot cycle-4 plan from the funded wallets
    cycle4_lobby = [int(p["id"]) for p in sim.rivals_players()]
    target4 = sim._rivals_queue_target(len(cycle4_lobby))
    queued_lobby = cycle4_lobby[:target4]
    spectators4 = cycle4_lobby[target4:]
    check(len(cycle4_lobby) == economy.LOBBY_BOT_LIMIT == 20 and target4 == 14
          and len(queued_lobby) == 14 and len(spectators4) == 6
          and sim.summary()["rivals_lobby_ids"] == cycle4_lobby
          and sim.summary()["bot_race_bracket_chance"] == 0.5
          and sim.summary()["rivals_queued_ids"] == queued_lobby
          and sim.summary()["rivals_spectator_ids"] == spectators4,
          f"cycle-4 rig has the 20-bot lobby (14 queued, 6 spectators) and /health reports the 50% bracket chance: {sim.summary().get('rivals_lobby_ids')}")

    model = {rid: {"wins": 0, "losses": 0, "streak": 0, "best_win_streak": 0,
                   "bracket_streak": 0, "best_bracket_win_streak": 0} for rid in cycle4_lobby}
    mode_counts = {"heads_up": 0, "bracket": 0}
    preview_ok = 0
    bracket_events = []
    heads_up_events = []
    breakout_seen = False
    both_breakout_seen = False
    sprayed_bracket = 0
    seed = 0
    races = 60
    for _ in range(races):
        # Milestone 49 queue rule: the previous race's pair has finished (clock advanced
        # past its playback window), so all 14 queued bots are free and booked into
        # exactly 7 pending races (the preview shows the first 4: 8 bots, one row each).
        prev = sim.upcoming_bot_races(4)
        booked_ids = [int(x["r1"]["id"]) for x in prev.get("races") or []] + [int(x["r2"]["id"]) for x in prev.get("races") or []]
        check(prev.get("racing_ids") == [] and len(prev.get("races") or []) == 4
              and len(set(booked_ids)) == 8 and set(booked_ids) <= set(queued_lobby)
              and all(x.get("mode") in ("heads_up", "bracket") for x in prev["races"])
              and [int(x["seq"]) for x in prev["races"]] == [int(sim.bot_race_seq) + 1 + k for k in range(4)],
              f"each queued bot is in exactly one pending Next Match race (7 bookings exist, the preview shows 4 rows, one mode each, no bot in two races): {[(x['seq'], x['mode'], x['r1']['id'], x['r2']['id']) for x in prev.get('races') or []]}")
        row = (prev.get("races") or [None])[0]
        with sim.lock:
            for rid in cycle4_lobby:
                sim.by_id[rid]["nitrous_remaining"] = 100.0
            pre_bt = {rid: round(float(sim.by_id[rid]["bt"]), 3) for rid in cycle4_lobby}
            pre_sc = {rid: int(sim.by_id[rid]["sc"]) for rid in cycle4_lobby}
            pre_wallet = {rid: int(sim.by_id[rid]["wallet"]) for rid in cycle4_lobby}
            sim.bot_race_at = clock[0] - 0.01
        seq_before = int(sim.bot_race_seq)
        ran = sim.tick()
        seed += 1
        ev = sim.bot_race_event(seq_before).get("event")
        check(ran is True and isinstance(ev, dict) and int(ev["seq"]) == seq_before + 1
              and [int(ev["r1"]["id"]), int(ev["r2"]["id"])] and len({int(ev["r1"]["id"]), int(ev["r2"]["id"])}) == 2
              and {int(ev["r1"]["id"]), int(ev["r2"]["id"])} <= set(queued_lobby),
              f"rig race {seq_before + 1} settled between two cycle-4 queued bots: {ev and ev.get('seq')}")
        if not isinstance(ev, dict):
            continue
        r1, r2 = ev["r1"], ev["r2"]
        id1, id2 = int(r1["id"]), int(r2["id"])
        wid = int(ev["winner_id"])
        win1 = wid == id1
        mode = str(ev.get("mode"))
        mode_counts[mode] = mode_counts.get(mode, 0) + 1
        # While this race is on track its two racers are marked racing and left out of
        # every pending row; the other 12 queued bots hold 6 disjoint bookings (the
        # preview shows 4 rows = 8 bots) and the 6 spectators never appear.
        mid = sim.upcoming_bot_races(4)
        mid_ids = [int(x["r1"]["id"]) for x in mid.get("races") or []] + [int(x["r2"]["id"]) for x in mid.get("races") or []]
        mid_states = {int(p["id"]): (bool(p.get("in_queue")), bool(p.get("racing")), bool(p.get("spectating")))
                      for p in sim.rivals_players()}
        check(sorted(mid.get("racing_ids") or []) == sorted((id1, id2))
              and len(mid.get("races") or []) == 4 and len(set(mid_ids)) == 8
              and set(mid_ids) <= set(queued_lobby) - {id1, id2}
              and all(mid_states[rid] == (True, True, False) for rid in (id1, id2))
              and all(mid_states[rid] == (True, False, False) for rid in queued_lobby if rid not in (id1, id2))
              and all(mid_states[rid] == (False, False, True) for rid in spectators4),
              f"race #{ev['seq']}: its two racers are racing and absent from all pending rows; the other 12 queued bots hold 6 bookings; spectators stay out: racing={mid.get('racing_ids')} pending={mid_ids} states={ {rid: mid_states[rid] for rid in (id1, id2)} }")
        stake = int(ev["stake"])
        friendly = bool(ev["friendly"])
        want_stake = max(economy.style_stake(sim.by_id[id1]["style"]), economy.style_stake(sim.by_id[id2]["style"]))
        # Preview for this very slot must match the settled race.
        if isinstance(row, dict):
            match = (int(row["seq"]) == int(ev["seq"]) and row.get("mode") == mode
                     and int(row["r1"]["id"]) == id1 and int(row["r2"]["id"]) == id2
                     and int(row["stake"]) == stake and bool(row["friendly"]) is friendly
                     and (mode != "bracket" or (abs(float(row["r1"]["dial_in"]) - float(r1["dial_in"])) < 1e-9
                                                and abs(float(row["r2"]["dial_in"]) - float(r2["dial_in"])) < 1e-9)))
            check(match, f"preview row matches settled race #{ev['seq']}: row={row} event={(mode, stake, friendly, r1.get('dial_in'), r2.get('dial_in'))}")
            if match:
                preview_ok += 1
        # Stakes, wallets, SC: identical rules in both modes.
        exp_sc = streetcred.sc_deltas(pre_sc[id1], pre_sc[id2], win1, bet=stake, crowd=len(cycle4_lobby) - 2)
        wallet_ok = (friendly and stake == 0 and int(ev["bet"]) == 0 and int(r1["wallet_delta"]) == 0
                     and int(r2["wallet_delta"]) == 0 and int(sim.by_id[id1]["wallet"]) == pre_wallet[id1]
                     and int(sim.by_id[id2]["wallet"]) == pre_wallet[id2]) or \
                    (not friendly and stake == want_stake and int(ev["bet"]) == stake
                     and int(r1["wallet_delta"]) == (stake if win1 else -stake)
                     and int(r2["wallet_delta"]) == (-stake if win1 else stake)
                     and int(sim.by_id[id1]["wallet"]) == pre_wallet[id1] + int(r1["wallet_delta"])
                     and int(sim.by_id[id2]["wallet"]) == pre_wallet[id2] + int(r2["wallet_delta"]))
        check(wallet_ok, f"race #{ev['seq']} ({mode}) stake/wallet rules match heads-up: friendly={friendly} stake={stake} want={want_stake} deltas={r1['wallet_delta']}/{r2['wallet_delta']}")
        check(int(r1["sc_delta"]) == int(exp_sc["player_delta"]) and int(r2["sc_delta"]) == int(exp_sc["opponent_delta"])
              and int(sim.by_id[id1]["sc"]) == int(exp_sc["player_after"]) and int(sim.by_id[id2]["sc"]) == int(exp_sc["opponent_after"]),
              f"race #{ev['seq']} ({mode}) Street Credit uses the same symmetric rule: {exp_sc}")
        check(int(ev["win_side"]) == (1 if win1 else 2),
              f"race #{ev['seq']} win_side matches winner_id: {ev['win_side']} vs {wid}")
        # Nitrous: both bots have a full rigged kit and spray in either mode.
        for side, rr in ((r1, id1), (r2, id2)):
            used = float(side.get("nitrous_used", 0.0) or 0.0)
            left = float(side.get("nitrous_left", 0.0) or 0.0)
            check(used > 0.0 and abs((100.0 - used) - left) < 0.02
                  and abs(float(sim.by_id[rr].get("nitrous_remaining", 0.0)) - left) < 0.02,
                  f"race #{ev['seq']} ({mode}) {side['name']} sprays its kit and burns fuel like a heads-up pass: used={used} left={left}")
            if mode == "bracket" and used > 0.0:
                sprayed_bracket += 1
        lead = economy.BOT_RACE_LIGHT_LEAD_SECONDS
        trace = ev.get("trace") or {}
        t1, t2 = trace.get("r1") or [], trace.get("r2") or []
        if mode == "bracket":
            bracket_events.append(ev)
            dial1, dial2 = float(r1["dial_in"]), float(r2["dial_in"])
            check(abs(dial1 - pre_bt[id1]) < 1e-9 and abs(dial2 - pre_bt[id2]) < 1e-9
                  and dial1 > 0 and dial2 > 0
                  and abs(float(r1["corrected_total"]) - round(float(r1["rt"]) + float(r1["et"]) - dial1, 6)) < 1e-9
                  and abs(float(r2["corrected_total"]) - round(float(r2["rt"]) + float(r2["et"]) - dial2, 6)) < 1e-9,
                  f"race #{ev['seq']} dial-ins are each bot's own bt ({pre_bt[id1]}/{pre_bt[id2]}) and corrected totals are rt+et-dial-in: event dials {dial1}/{dial2}")
            # Re-judge the settled numbers with a fresh rng seed to check rule consistency
            # (tie-breaks may use the seeded pick, so only assert the invariants here).
            b1, b2 = bool(r1["breakout"]), bool(r2["breakout"])
            tot1, tot2 = float(r1["corrected_total"]), float(r2["corrected_total"])
            rt1, rt2 = float(r1["rt"]), float(r2["rt"])
            exact_dead_heat = abs(tot1 - tot2) < 1e-9 and abs(rt1 - rt2) < 1e-9
            if not b1 and not b2:
                if abs(tot1 - tot2) > 1e-9:
                    rule = (tot1 < tot2) == win1
                elif abs(rt1 - rt2) > 1e-9:
                    rule = (rt1 < rt2) == win1
                else:
                    rule = True
            elif b1 and b2:
                gap1, gap2 = abs(dial1 - float(r1["et"])), abs(dial2 - float(r2["et"]))
                rule = True if abs(gap1 - gap2) < 1e-9 else ((gap1 < gap2) == win1)
            else:
                rule = (b1 and not win1) or (b2 and win1)
            check(rule, f"race #{ev['seq']} bracket winner follows the confirmed rules: win1={win1} totals {tot1}/{tot2} rt {rt1}/{rt2} breakout {b1}/{b2} reason {ev.get('winner_reason')}/{ev.get('loser_reason')}")
            check((r1["outcome"] == "win") != (r2["outcome"] == "win")
                  and r1["outcome"] == ("win" if win1 else r1["outcome"])
                  and r2["outcome"] == ("win" if not win1 else r2["outcome"])
                  and bool(ev.get("winner_reason")) and bool(ev.get("loser_reason")),
                  f"race #{ev['seq']} records winner/loser outcome and reasons: {r1['outcome']}/{r2['outcome']} {ev.get('winner_reason')} / {ev.get('loser_reason')}")
            loser = r2 if win1 else r1
            check((loser["outcome"] == "breakout") == bool(loser["breakout"]) if "breakout" in str(ev.get("loser_reason")) else loser["outcome"] != "breakout",
                  f"race #{ev['seq']} loser outcome matches breakout flag: {loser['outcome']} breakout={loser['breakout']} reason={ev.get('loser_reason')}")
            if b1 or b2:
                breakout_seen = True
            if b1 and b2:
                both_breakout_seen = True
            dl1, dl2 = economy.bracket_launch_delays(dial1, dial2)
            exp_dur = max(lead + dl1 + float(r1["rt"]) + float(r1["et"]), lead + dl2 + float(r2["rt"]) + float(r2["et"]))
            check(abs(ev["duration_ms"] / 1000.0 - exp_dur) < 0.002
                  and len(t1) == len(t2) and max(t1) >= 1320.0 and max(t2) >= 1320.0
                  and abs(t1[0] - economy.BOT_RACE_STAGED_DISTANCE) < 1e-6 and abs(t2[0] - economy.BOT_RACE_STAGED_DISTANCE) < 1e-6
                  and all(b >= a for a, b in zip(t1, t1[1:])) and all(b >= a for a, b in zip(t2, t2[1:])),
                  f"race #{ev['seq']} bracket traces are staged, monotonic and timed for the handicap delays {dl1}/{dl2}: duration {ev['duration_ms']} expected {exp_dur:.3f}")
            # Visible finish order: the slower dial leaves first, so crossing order equals
            # corrected-total order (b1 - b2 sign). In a clean race that is also the winner;
            # when both break out the win light goes to the bot closer to its dial-in even
            # if it crossed second, as in real bracket racing.
            c1 = next((k for k, d in enumerate(t1) if d >= economy.BOT_RACE_FINISH_FEET), None)
            c2 = next((k for k, d in enumerate(t2) if d >= economy.BOT_RACE_FINISH_FEET), None)
            if c1 is not None and c2 is not None:
                if tot1 < tot2 - 1e-9:
                    cross_ok = c1 <= c2 + 1
                elif tot2 < tot1 - 1e-9:
                    cross_ok = c2 <= c1 + 1
                else:
                    cross_ok = abs(c1 - c2) <= 1
                check(cross_ok, f"race #{ev['seq']} bracket traces cross in corrected-total order: crossings {c1}/{c2}, totals {tot1}/{tot2}")
        else:
            heads_up_events.append(ev)
            check(r1.get("dial_in") is None and r2.get("dial_in") is None
                  and not r1.get("breakout") and not r2.get("breakout")
                  and r1["outcome"] == ("win" if win1 else "loss") and r2["outcome"] == ("win" if not win1 else "loss")
                  and float(r1["total"]) == round(float(r1["rt"]) + float(r1["et"]), 6)
                  and float(r2["total"]) == round(float(r2["rt"]) + float(r2["et"]), 6),
                  f"race #{ev['seq']} heads-up keeps raw rt+et scoring and no dial-ins: {r1['rt']}+{r1['et']} vs {r2['rt']}+{r2['et']}")
            win_rule = (float(r1["total"]) <= float(r2["total"])) == win1
            check(win_rule, f"race #{ev['seq']} heads-up winner is the lower rt+et: {float(r1['total'])} vs {float(r2['total'])} win1={win1}")
            exp_dur = max(lead + float(r1["rt"]) + float(r1["et"]), lead + float(r2["rt"]) + float(r2["et"]))
            check(abs(ev["duration_ms"] / 1000.0 - exp_dur) < 0.002
                  and len(t1) == len(t2) and max(t1) >= 1320.0 and max(t2) >= 1320.0,
                  f"race #{ev['seq']} heads-up traces launch together with no handicap: {ev['duration_ms']} vs {exp_dur:.3f}")
        # Ledger W-L, overall streak and the separate bracket streak.
        w, l = (id1, id2) if win1 else (id2, id1)
        mw, ml = model[w], model[l]
        mw["wins"] += 1
        mw["streak"] = mw["streak"] + 1 if mw["streak"] > 0 else 1
        mw["best_win_streak"] = max(mw["best_win_streak"], mw["streak"])
        if mode == "bracket":
            mw["bracket_streak"] += 1
            mw["best_bracket_win_streak"] = max(mw["best_bracket_win_streak"], mw["bracket_streak"])
        ml["losses"] += 1
        ml["streak"] = ml["streak"] - 1 if ml["streak"] < 0 else -1
        ml["bracket_streak"] = 0
        both_ok = True
        for rid in (w, l):
            b = sim.ledger["bots"][str(rid)]
            for key, val in model[rid].items():
                if int(b.get(key, 0)) != int(val):
                    both_ok = False
        check(both_ok, f"race #{ev['seq']} ({mode}) ledger W-L/overall streak/bracket streak match the model: {[(rid, sim.ledger['bots'][str(rid)]['bracket_streak'], model[rid]['bracket_streak']) for rid in (w, l)]}")
        led_race = sim.ledger["races"][-1]
        check(led_race.get("mode") == mode and int(led_race["seq"]) == int(ev["seq"])
              and bool(led_race["friendly"]) is friendly and int(led_race["stake"]) == stake,
              f"race #{ev['seq']} ledger race row carries mode={mode}, stake and friendly: {led_race.get('mode')}")
        # Let the race's playback window pass (the next preview then sees the pair
        # finished, free and rebooked into fresh pending races).
        clock[0] += 26.0

    check(mode_counts["heads_up"] > 0 and mode_counts["bracket"] > 0
          and 0.33 <= mode_counts["bracket"] / float(races) <= 0.67,
          f"about half of {races} seeded bot races are bracket dial-ins: {mode_counts}")
    check(breakout_seen and both_breakout_seen and sprayed_bracket >= 10,
          f"sprayed bracket races really break out (both-out cases included): breakouts={breakout_seen} both={both_breakout_seen} sprayed bracket passes={sprayed_bracket}")
    check(preview_ok == races, f"every previewed slot matched the race the sim actually ran: {preview_ok}/{races}")
    check(any(int(sim.ledger["bots"][str(rid)].get("best_bracket_win_streak", 0)) > 0 for rid in cycle4_lobby),
          "at least one bot built a bracket win streak over the rigged races")

    # Dashboard racer views expose the new fields and the leaderboard Bracket group.
    dash = sim.dashboard()
    view_by_id = {int(v["id"]): v for v in dash["racers"]}
    check(all(int(view_by_id[rid].get("bracket_streak", -1)) == int(sim.ledger["bots"][str(rid)]["bracket_streak"])
              and int(view_by_id[rid].get("best_bracket_win_streak", -1)) == int(sim.ledger["bots"][str(rid)]["best_bracket_win_streak"])
              for rid in cycle4_lobby),
          "dashboard racer rows expose bracket_streak and best_bracket_win_streak from the ledger")
    boards = leaderboard.build_boards(dash["racers"], [{"id": "1", "name": "Tester", "sc": 0, "money": 0, "car_models": [], "lid": 100}], {}, 4500)
    want_b = sorted(((-int(sim.ledger["bots"][str(int(v["id"]))].get("best_bracket_win_streak", 0)), str(v["name"]).lower(), int(v["id"]))
                     for v in dash["racers"] if int(sim.ledger["bots"][str(int(v["id"]))].get("best_bracket_win_streak", 0)) > 0))
    got_b = [(-int(e["best_bracket_streak"]), str(e["name"]).lower(), int(e["id"])) for e in boards.get("ks_b") or []]
    check(len(want_b) > 0 and got_b == want_b and all(e["kind"] == "sim" for e in boards["ks_b"])
          and boards["ks_b"][0]["tf"] == "1" and sum(1 for e in boards["ks_b"] if e["tf"] == "1") == 1
          and all(e["kind"] == "sim" for e in boards["ks_h"]),
          f"leaderboard Bracket group is filled from best bracket win streaks (bots only, sorted, top marked): got={got_b[:4]} want={want_b[:4]}")
    ks_root = ET.fromstring(leaderboard.content_xml(boards, "ks", "All", 0, 0, 0))
    groups = list(ks_root)
    check([g.attrib.get("t") for g in groups] == ["b", "h"]
          and [(int(r.attrib["i"]), int(r.attrib["s"])) for r in groups[0]] == [(int(e["id"]), int(e["best_bracket_streak"])) for e in boards["ks_b"]]
          and [(int(r.attrib["i"]), int(r.attrib["s"])) for r in groups[1]] == [(int(e["id"]), int(e["best_streak"])) for e in boards["ks_h"]]
          and [r.attrib.get("tf") for r in groups[0]] == [e["tf"] for e in boards["ks_b"]]
          and all(int(r.attrib["i"]) != 1 for r in groups[0]),
          f"ks XML: bracket group first with best bracket streaks, head-to-head second with overall streaks, human excluded: {leaderboard.content_xml(boards, 'ks', 'All', 0, 0, 0)[:300]}")

    # Save / reload keeps the new fields; an old save without them migrates to zero.
    clock[0] += 5.0
    loaded = playersim.PlayerSim(save_path=save_file, now_fn=lambda: clock[0], buy_parts=False)
    check(loaded.loaded_from_save
          and all(int(loaded.ledger["bots"][str(rid)].get("bracket_streak", -1)) == int(model[rid]["bracket_streak"])
                  and int(loaded.ledger["bots"][str(rid)].get("best_bracket_win_streak", -1)) == int(model[rid]["best_bracket_win_streak"])
                  for rid in cycle4_lobby),
          "save/load preserves bracket_streak and best_bracket_win_streak")
    raw = json.loads(save_file.read_text(encoding="utf-8"))
    for b in raw["ledger"]["bots"].values():
        b.pop("bracket_streak", None)
        b.pop("best_bracket_win_streak", None)
    old_file = tmp / "old_save.json"
    old_file.write_text(json.dumps(raw), encoding="utf-8")
    old = playersim.PlayerSim(save_path=old_file, now_fn=lambda: clock[0], buy_parts=False)
    check(old.loaded_from_save
          and all(int(b.get("bracket_streak", -1)) == 0 and int(b.get("best_bracket_win_streak", -1)) == 0
                  for b in old.ledger["bots"].values())
          and int(old.ledger["bots"]["5001"].get("wins", 0)) + int(old.ledger["bots"]["5001"].get("losses", 0)) > 0,
          "an older save without bracket streak fields loads with them at zero and keeps its W-L")
    repaired = ledger._repair_bot({"wins": 4, "losses": 2, "streak": 2, "best_win_streak": 3, "worst_loss_streak": -2})
    check(repaired["wins"] == 4 and repaired["best_win_streak"] == 3
          and repaired["bracket_streak"] == 0 and repaired["best_bracket_win_streak"] == 0,
          f"ledger._repair_bot defaults the bracket streak fields for old records: {repaired['bracket_streak']}/{repaired['best_bracket_win_streak']}")

    # ------------------------------ queue rule: a race on track locks its pair until finished
    with sim.lock:
        sim.bot_race_at = clock[0] - 0.01
    seq_hold = int(sim.bot_race_seq)
    sim.tick()
    ev_hold = sim.bot_race_event(seq_hold).get("event")
    pair_hold = [int(ev_hold["r1"]["id"]), int(ev_hold["r2"]["id"])] if ev_hold else []
    with sim.lock:
        sim.bot_race_at = 1e18
    check(ev_hold is not None and len(set(pair_hold)) == 2,
          f"rig: one more booked race #{seq_hold + 1} settles: {ev_hold and ev_hold.get('seq')}")
    # A viewer hold (spectated race still on screen or in its result hold) keeps the pair
    # racing past its playback window: no pending row and no human challenge for them.
    sim.hold_bot_races("test-viewer", 120.0)
    clock[0] += 40.0
    up_hold = sim.upcoming_bot_races(4)
    hold_ids = [int(x["r1"]["id"]) for x in up_hold.get("races") or []] + [int(x["r2"]["id"]) for x in up_hold.get("races") or []]
    hold_players = {int(p["id"]): p for p in sim.rivals_players()}
    check(sorted(up_hold.get("racing_ids") or []) == sorted(pair_hold)
          and not (set(hold_ids) & set(pair_hold)) and len(up_hold.get("races") or []) == 4
          and len(set(hold_ids)) == 8 and set(hold_ids) <= set(queued_lobby) - set(pair_hold)
          and all(hold_players[rid].get("racing") is True and hold_players[rid].get("spectating") is False
                  and hold_players[rid].get("in_queue") is True for rid in pair_hold),
          f"while a viewer hold keeps race #{seq_hold + 1} on screen its racers stay racing: out of the pending rows and marked racing on /rivals/players (so the mock declines challenges), the other 12 queued bots hold 6 bookings: racing={up_hold.get('racing_ids')} rows={[(x['mode'], x['r1']['id'], x['r2']['id']) for x in up_hold.get('races') or []]}")
    sim.hold_bot_races("test-viewer", 0.0)
    clock[0] += 1.0
    up_free = sim.upcoming_bot_races(4)
    free_ids = [int(x["r1"]["id"]) for x in up_free.get("races") or []] + [int(x["r2"]["id"]) for x in up_free.get("races") or []]
    free_players = {int(p["id"]): p for p in sim.rivals_players()}
    check(up_free.get("racing_ids") == [] and len(up_free.get("races") or []) == 4
          and len(set(free_ids)) == 8 and set(free_ids) <= set(queued_lobby)
          and all(free_players[rid].get("racing") is False and free_players[rid].get("in_queue") is True
                  for rid in queued_lobby),
          f"once the race finishes its pair is released and rebooked (7 bookings for 14 queued bots; the preview shows 4 rows, racing cleared): racing={up_free.get('racing_ids')} rows={[(x['mode'], x['r1']['id'], x['r2']['id']) for x in up_free.get('races') or []]}")
    check(all(free_players[rid].get("in_queue") is False and free_players[rid].get("spectating") is True
              and free_players[rid].get("racing") is False for rid in spectators4),
          "idle spectators are never booked into pending rows and stay the only bots a human can challenge")
    again = sim.upcoming_bot_races(4)
    check([(x["seq"], x["mode"], x["friendly"], x["stake"], x["r1"]["id"], x["r2"]["id"]) for x in again["races"]]
          == [(x["seq"], x["mode"], x["friendly"], x["stake"], x["r1"]["id"], x["r2"]["id"]) for x in up_free["races"]],
          "pending bookings keep their pairs, modes and stakes between reads until the free set changes")

    # ------------------------------------------------------------ separate bracket streak rules
    led = ledger.new([{"id": 1, "wallet": 0}, {"id": 2, "wallet": 0}, {"id": 3, "wallet": 0}], 10.0)
    A, B, C = {"id": 1, "name": "A"}, {"id": 2, "name": "B"}, {"id": 3, "name": "C"}
    ledger.record_bot_race(led, 1, 10.0, 1, A, B, 0, mode="bracket")     # A bracket win -> bs 1
    ledger.record_bot_race(led, 2, 11.0, 1, A, C, 0, mode="heads_up")    # A heads-up win: bs stays 1
    ledger.record_bot_race(led, 3, 12.0, 1, A, B, 50, mode="bracket")    # A bracket win -> bs 2 (best 2)
    ledger.record_bot_race(led, 4, 13.0, 1, C, A, 0, mode="heads_up")    # A heads-up loss resets bs to 0 (best 2)
    ledger.record_bot_race(led, 5, 14.0, 1, C, B, 0, mode="bracket")     # C bracket win -> 1
    ledger.record_bot_race(led, 6, 15.0, 1, C, B, 0, mode="bracket")     # C bracket win -> 2 (best 2)
    ledger.record_bot_race(led, 7, 16.0, 1, A, C, 0, mode="bracket")     # A bracket win -> 1; C loss resets to 0
    ledger.record_bot_race(led, 8, 17.0, 1, A, B, 40, mode="heads_up")   # A heads-up cash win: bs stays 1, overall streak 2
    ba, bb, bc = led["bots"]["1"], led["bots"]["2"], led["bots"]["3"]
    check(ba["wins"] == 5 and ba["losses"] == 1 and ba["streak"] == 2 and ba["best_win_streak"] == 3
          and ba["bracket_streak"] == 1 and ba["best_bracket_win_streak"] == 2,
          f"A: shared W-L and overall streak count both modes; bracket streak only grows on bracket wins and any loss resets it: { {k: ba[k] for k in ('wins','losses','streak','best_win_streak','bracket_streak','best_bracket_win_streak')} }")
    check(bc["wins"] == 3 and bc["losses"] == 2 and bc["bracket_streak"] == 0 and bc["best_bracket_win_streak"] == 2
          and bb["wins"] == 0 and bb["losses"] == 5 and bb["bracket_streak"] == 0 and bb["best_bracket_win_streak"] == 0,
          f"C: two bracket wins built best 2, then a bracket loss reset it; B never won: C={ {k: bc[k] for k in ('wins','losses','bracket_streak','best_bracket_win_streak')} } B={ {k: bb[k] for k in ('wins','losses','bracket_streak')} }")
    modes = [r.get("mode") for r in led["races"]]
    check(modes == ["bracket", "heads_up", "bracket", "heads_up", "bracket", "bracket", "bracket", "heads_up"]
          and led["races"][2]["mode"] == "bracket" and led["races"][2]["winner_name"] == "A",
          f"ledger race history stores the mode on each row: {modes}")
    notes = [e["note"] for e in led["recent"] if e["bot_id"] == 1 and e["kind"] in ("race_win", "race_loss")]
    check("Beat B at Rivals Strip (bracket) (race #3)" in notes
          and "Beat B at Rivals Strip (race #8)" in notes
          and "Lost to C at Rivals Strip (race #4)" not in notes,  # friendly $0 loss stays out of the money feed
          f"bracket money entries are noted as bracket races and heads-up ones are not: {notes[:6]}")

    # ------------------------------------------------------------ room display (bracket host)
    p1 = perf(0.700, 13.500)   # dial 13.0 -> corrected 1.200, slower dial leaves first
    p2 = perf(0.650, 12.400)   # dial 12.0 -> corrected 1.050, quicker dial starts 1.0 s later and still wins
    dl1, dl2 = economy.bracket_launch_delays(13.0, 12.0)
    verdict = economy.judge_bracket(p1, p2, 13.0, 12.0, random.Random(99))
    trace = economy.race_traces(p1, p2, dl1, dl2)
    r1_side = {"id": 5001, "name": "TurboTrent", "car_id": 90001, "model_name": "Scion tC",
               "rt": p1["rt"], "et": p1["et"], "ts": 100.0, "sc_before": 10, "sc_delta": -2, "wallet_delta": -25,
               "dial_in": 13.0, "breakout": verdict["breakout1"], "corrected_total": verdict["total1"], "outcome": "slower dial-in total"}
    r2_side = {"id": 5002, "name": "BlazinBella", "car_id": 90002, "model_name": "Acura Integra GSR",
               "rt": p2["rt"], "et": p2["et"], "ts": 101.0, "sc_before": 8, "sc_delta": 2, "wallet_delta": 25,
               "dial_in": 12.0, "breakout": verdict["breakout2"], "corrected_total": verdict["total2"], "outcome": "win"}
    bevent = {"seq": 4242, "created_at": 1.0, "mode": "bracket", "bet": 25, "stake": 25, "friendly": False, "cycle": 4,
              "winner_id": 5002, "loser_id": 5001, "winner_reason": verdict["winner_reason"],
              "loser_reason": verdict["loser_reason"], "duration_ms": trace["duration_ms"],
              "r1": r1_side, "r2": r2_side, "trace": {"r1": trace["r1"], "r2": trace["r2"]}}
    check(verdict["win1"] is False and dl1 == 0.0 and dl2 == 1.0 and trace["r2"][8] == economy.BOT_RACE_STAGED_DISTANCE,
          f"rig: TurboTrent (dial 13.000) leaves first, BlazinBella (dial 12.000) waits 1 s then wins: {verdict}")

    rra = ET.fromstring(rivals.RivalsRaceDirector._rra_xml(r1_side, r2_side, 25, "bracket"))
    rra_h = ET.fromstring(rivals.RivalsRaceDirector._rra_xml(r1_side, r2_side, 25, "heads_up"))
    check(rra.attrib["b1"] == "13" and rra.attrib["b2"] == "12" and rra.attrib["bt"] == "25"
          and rra.attrib["r1id"] == "5001" and rra.attrib["r2id"] == "5002" and rra.attrib["sc1"] == "10" and rra.attrib["sc2"] == "8"
          and rra_h.attrib["b1"] == "-1" and rra_h.attrib["b2"] == "-1",
          f"bracket RRA carries each bot's dial-in (heads-up stays -1/-1): {rra.attrib} vs {rra_h.attrib}")
    line = rivals.RivalsRaceDirector.result_line(bevent)
    check(line.startswith("Race #4242: BlazinBella beat TurboTrent in a $25 bracket race")
          and "dial 13.000 vs 12.000" in line and "1.050 s" not in line and "0.150 s" in line
          and "RT 0.700 vs 0.650, ET 13.500 vs 12.400" in line,
          f"bracket result line reports the bracket race, both dial-ins and the corrected margin: {line}")
    line_f = rivals.RivalsRaceDirector.result_line({**bevent, "bet": 0, "stake": 0, "friendly": True})
    check("in a friendly bracket race" in line_f and "$" not in line_f,
          f"friendly bracket result line has no dollar amount: {line_f}")
    bo_event = {**bevent, "r1": {**r1_side, "breakout": False}, "r2": {**r2_side, "breakout": True, "outcome": "breakout"},
                "winner_id": 5001, "loser_id": 5002, "winner_reason": "opponent breakout", "loser_reason": "breakout"}
    line_bo = rivals.RivalsRaceDirector.result_line(bo_event)
    check("BlazinBella broke out" in line_bo and "opponent breakout" in line_bo and "bracket race" in line_bo,
          f"result line calls out a breakout loser and the winning reason: {line_bo}")
    side = rivals.RivalsRaceDirector._side(r2_side)
    check(side["dial_in"] == 12.0 and side["breakout"] is False and side["outcome"] == "win"
          and "dial_in" not in rivals.RivalsRaceDirector._side({"id": 1, "name": "X"}),
          f"host race record side carries dial-in/breakout/outcome only for bracket sides: {side}")

    # Host a bracket race through the director with one watching client (compressed timings).
    timing_names = ("BOT_RACE_RRA_DELAY_S", "BOT_RACE_INTRO_WAIT_S", "BOT_RACE_PLAYBACK_LEAD_S",
                    "BOT_RACE_LIGHTS_DELAY_S", "BOT_RACE_RESULT_MARGIN_S", "BOT_RACE_RETURN_HOLD_S")
    saved_timing = {name: getattr(rivals, name) for name in timing_names}
    try:
        rivals.BOT_RACE_RRA_DELAY_S = 0.01
        rivals.BOT_RACE_INTRO_WAIT_S = 0.01
        rivals.BOT_RACE_PLAYBACK_LEAD_S = 0.03
        rivals.BOT_RACE_LIGHTS_DELAY_S = 0.01
        rivals.BOT_RACE_RESULT_MARGIN_S = 0.01
        rivals.BOT_RACE_RETURN_HOLD_S = 0.01
        svc = rivals.RivalsService()
        logs: list[str] = []
        director = rivals.RivalsRaceDirector(svc, lambda: None, lambda *parts: logs.append(" ".join(str(p) for p in parts)))
        sink: list[list[tuple[str, object]]] = []
        client = rivals.RivalsClient(lambda fields: sink.append(list(fields)), lambda *a, **k: None, svc, watch_bot_races=True)
        client.state = SimpleNamespace(aid="1", username="Tester")
        client.room_id = 1
        client.room_ready = True
        svc.add_client(svc.rooms[1], client)
        rec = director.host_race(bevent, stop=threading.Event(), force_spectated=True)
        acs = [dict(f).get("ac") for f in sink]
        rra_s = next((dict(f) for f in sink if dict(f).get("ac") == "RRA"), {})
        rra_el = ET.fromstring(str(rra_s.get("d"))) if rra_s.get("d") else None
        rw_s = next((dict(f) for f in sink if dict(f).get("ac") == "RW"), {})
        rw_el = ET.fromstring(str(rw_s.get("d"))) if rw_s.get("d") else None
        i_msgs = [dict(f) for f in sink if dict(f).get("ac") == "I"]
        r4t = next((dict(f) for f in sink if dict(f).get("ac") == "R4T"), None)
        check(acs.count("RRA") == 1 and acs.count("RO") == 1 and acs.count("I") == 2 and acs.count("R4T") == 1
              and acs.count("RW") == 1 and "R3" not in acs
              and acs.index("RRA") < acs.index("RO") < acs.index("R4T") < acs.index("RW"),
              f"bracket bot race is hosted with the stock spectator RRA -> RO -> I x2 -> R4T -> RW sequence and no R3 gauge timer: {acs}")
        check(r4t is not None and str(r4t.get("td")) == "0" and "guid" not in r4t,
              f"bracket host keeps the spectator-safe R4T td=0 lights (no progress gauge): {r4t}")
        check(rra_el is not None and rra_el.attrib["b1"] == "13" and rra_el.attrib["b2"] == "12"
              and rra_el.attrib["bt"] == "25" and rra_el.attrib["r1id"] == "5001" and rra_el.attrib["r2id"] == "5002",
              f"hosted bracket RRA tells the client both dial-ins: {rra_el.attrib if rra_el is not None else None}")
        r1i = next((d for d in i_msgs if 'r="1"' in str(d.get("d"))), None)
        r2i = next((d for d in i_msgs if 'r="2"' in str(d.get("d"))), None)
        play_trace = rivals.bot_race_playback_traces(bevent)
        check(r1i is not None and r2i is not None
              and r2i["d"] == '<i r="2" t="0" d="%s"/>' % ",".join(rivals._short_num(v, 2) for v in play_trace[2])
              and r2i["d"].split('d="')[1].split(",")[0] == "0"
              and r2i["d"].split('d="')[1].split(",")[15] == "0"
              and play_trace[2][15] < play_trace[2][16] and play_trace[1][11] == 0.0 and play_trace[1][12] > 0.0,
              f"hosted bracket playback trace starts staged at 0 and keeps the delayed lane still while the first car leaves: {r2i and r2i['d'][:80]}")
        rr_b = next((dict(f) for f in sink if dict(f).get("ac") == "RR"), None)
        rt_b = [dict(f) for f in sink if dict(f).get("ac") == "HTRT"]
        fin_b = [dict(f) for f in sink if dict(f).get("ac") == "RDONE"]
        check(rr_b is not None and str(rr_b.get("s")) == "1"
              and sorted((int(m.get("r")), str(m.get("rt"))) for m in rt_b) == [(1, "0.700"), (2, "0.650")]
              and len(fin_b) == 2
              and sorted((ET.fromstring(str(m.get("d"))).attrib["i"], ET.fromstring(str(m.get("d"))).attrib["et"],
                          ET.fromstring(str(m.get("d"))).attrib["ts"]) for m in fin_b)
              == [("5001", "13.500", "100.00"), ("5002", "12.400", "101.00")]
              and acs.index("R4T") < acs.index("RR") < min(i for i, a in enumerate(acs) if a == "HTRT")
              < min(i for i, a in enumerate(acs) if a == "RDONE")
              and max(i for i, a in enumerate(acs) if a == "RDONE") < acs.index("RW"),
              f"hosted bracket race also sends green cheer/boo hide, both launch RTs and both line ET/trap speeds before RW: {acs}")
        check(rw_el is not None and rw_el.attrib["wid"] == "5002" and rw_el.attrib["rt1"] == "0.700"
              and rw_el.attrib["et1"] == "13.500" and rw_el.attrib["m1"] == "-25" and rw_el.attrib["m2"] == "25"
              and rw_el.attrib["c1"] == "-2" and rw_el.attrib["c2"] == "2",
              f"hosted bracket RW carries winner, real times and both SC/wallet deltas: {rw_el.attrib if rw_el is not None else None}")
        check(rec["mode"] == "bracket" and rec["status"] == "finished" and rec["spectated"] is True
              and rec["r1"].get("dial_in") == 13.0 and rec["r2"].get("dial_in") == 12.0
              and rec["r1"].get("corrected_total") == verdict["total1"] and rec["r2"].get("outcome") == "win",
              f"hosted bracket race record stores mode, dial-ins, corrected totals and outcome: {rec['mode']} {rec['r1'].get('dial_in')}/{rec['r2'].get('dial_in')}")
        rlog = svc.race_log_snapshot()
        rlines = svc.room_results_snapshot()
        check(len(rlog) == 1 and rlog[0]["mode"] == "bracket" and len(rlines) == 1 and "bracket race" in rlines[0]
              and "dial 13.000 vs 12.000" in rlines[0],
              f"bracket race lands in the game race log and room result backlog: {rlines}")
        check(any("bracket dials 13.000/12.000 $25" in l for l in logs),
              f"director logs the bracket dial-ins for the hosted race: {[l for l in logs if 'RRA' in l][:2]}")
        client.close()
    finally:
        for name, val in saved_timing.items():
            setattr(rivals, name, val)

finally:
    shutil.rmtree(tmp, ignore_errors=True)

if FAILS:
    print(f"test_bot_bracket: {CHECKS[0]} checks, {len(FAILS)} failed")
    for f in FAILS[:12]:
        print(" -", f)
    sys.exit(1)
print(f"BOT BRACKET OK: {CHECKS[0]} checks passed (dial-in rules, nitrous breakouts, stakes/SC, shared W-L + separate bracket streak, staggered traces, preview, save migration, KOTH Bracket leaderboard, bracket host display)")
