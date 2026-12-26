"""Offline checks for Milestone 47: live simulated-player tournament runs.

Run:  python tools/test_live_tournaments.py
Needs no game client, running server or live save (temp saves + a fake clock).

Covers the user-confirmed rules:
- a simulated player who chooses a tournament is locked into it for at most the
  six-minute cycle: rounds are played one at a time 72 s apart (round 1 at +1:12,
  round 2 at +2:24, round 3 at +3:36, round 4 at +4:48, the final at +6:00);
- each round keeps the existing seeded bracket model (same result as
  economy.cycle_result for the same roster and cycle);
- each won round pays that round's prize immediately and logs one mock time
  slip; the stacked first-place purse is part of the winning final;
- a lost round pays nothing and stops the run early: no more rounds, slips or
  money for that bot in the rest of the cycle;
- a Strip regular freed by an early exit gets one extra seeded roll of its
  style's Rivals lobby chance; a pass with a wallet that covers its own stake
  puts it in the Rivals Strip lobby and race queue for the rest of the cycle;
  non-Strip bots, failed rolls and wallets under the stake stay out;
- the cycle boundary starts fresh locks for the next plan; save/load keeps
  resolved rounds and paid prizes, re-anchors pending rounds inside the new
  cycle, and an old save without live runs migrates cleanly;
- ledger totals reconcile (money, per-event tournament stats, slips, profit).
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "sim"))

import economy  # noqa: E402
import playersim  # noqa: E402

FAILS: list[str] = []
CHECKS = [0]


def check(cond: bool, msg: str) -> None:
    CHECKS[0] += 1
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def fresh(tmp: Path, name: str, clock: list[float]) -> playersim.PlayerSim:
    sim = playersim.PlayerSim(save_path=tmp / name, now_fn=lambda: clock[0], buy_parts=False)
    with sim.lock:
        sim.bot_race_at = 1e18
    return sim


def planned_champion(run: dict) -> bool:
    return (not run.get("finished") and len(run.get("matches") or []) == int(run.get("rounds") or 5)
            and all(m.get("won") for m in run.get("matches") or []))


tmp = Path(tempfile.mkdtemp(prefix="nitto_live_tournaments_"))
try:
    # ------------------------------------------------------------------ schedule and lock at cycle start
    clock = [3_100_000.0]
    sim = fresh(tmp, "schedule.json", clock)
    t0 = clock[0]
    plan = dict(sim.activities)
    tour = {rid for rid, act in plan.items() if act == "tournament"}
    check(set(sim.tournament_runs) == tour and len(tour) >= 1
          and all(sim.tournament_runs[rid]["round_seconds"] == 72.0
                  and sim.tournament_runs[rid]["rounds"] == 5
                  and sim.tournament_runs[rid]["round_index"] == 1
                  and not sim.tournament_runs[rid]["finished"] for rid in tour),
          f"every tournament-activity bot ({len(tour)}) starts cycle 1 locked in a fresh 5-round run at 72 s spacing; team racers/lobby bots have no run")
    check(all(sim.tournament_runs[rid]["cycle"] == 1 for rid in tour),
          "cycle-1 runs are tagged with cycle 1")
    first = sorted(tour)[0]
    check(sim._run_next_round_at(sim.tournament_runs[first]) == t0 + 72.0,
          "first round is due exactly 72 s after the cycle started")
    pv = sim.player(first)["tournament_run"]
    check(pv["locked_in"] is True and pv["rounds"] == 5 and pv["round"] == 1
          and pv["next_round_at"] == t0 + 72.0 and pv["locked_until"] == t0 + 360.0
          and pv["max_lock_until"] == t0 + 360.0 and pv["matches"] == []
          and pv["finished"] is False and pv["prize_won"] == 0,
          f"player API exposes the fresh lock (due at +72 s, max lock 6 min) and no future results yet: {pv}")
    summ = sim.summary(advance=False)
    check(summ["tournament_round_seconds"] == 72.0
          and set(summ["tournament_running_ids"]) == tour and summ["rivals_released_ids"] == [],
          "health summary exposes the 72 s round spacing, the locked bot ids and no early releases")
    check(all(len(run["prizes"]) == 5 and sum(run["prizes"]) >= 0 for run in sim.tournament_runs.values()),
          "each run carries a 5-round prize schedule")

    # ------------------------------------------------------------------ before the first due time nothing happens
    clock[0] = t0 + 71.5
    sim.tick()
    check(sim.ledger["times_total"] == 0 and sim.ledger["tournaments"] == {}
          and all(not run["finished"] and run["round_index"] == 1 and run["prize_paid"] == 0
                  for run in sim.tournament_runs.values())
          and all(int(sim.by_id[rid]["wallet"]) == 0 for rid in tour),
          "at +71.5 s no tournament round has resolved: no slips, no stats, no prize money")

    # white-box expectations from the pre-tick plan, checked against economy.cycle_result
    roster0 = [dict(r) for r in sim.racers]
    planned_prize = {rid: sum(sim.tournament_runs[rid]["prizes"]) for rid in tour}
    planned_champs = {rid for rid in tour if planned_champion(sim.tournament_runs[rid])}
    planned_rounds_won = {rid: sum(1 for m in sim.tournament_runs[rid]["matches"] if m.get("won")) for rid in tour}
    cycle1_expected = {rid: economy.cycle_result(next(r for r in roster0 if r["id"] == rid),
                                                  roster0, 1, sim.tournaments) for rid in tour}
    check(all(int(cycle1_expected[rid]["prize"]) == planned_prize[rid]
              and int(cycle1_expected[rid]["rounds_won"]) == planned_rounds_won[rid]
              and bool(cycle1_expected[rid]["champion"]) == (rid in planned_champs)
              and len(cycle1_expected[rid]["matches"]) == len(sim.tournament_runs[rid]["matches"])
              for rid in tour),
          "live run prizes, wins, champion flags and bracket length match economy.cycle_result for the same roster and cycle")
    check(len(planned_champs) >= 1 and any(planned_rounds_won[rid] == 0 for rid in tour)
          and any(0 < planned_rounds_won[rid] < 5 for rid in tour),
          f"cycle 1 has variety: {len(planned_champs)} champion(s), early exits and partial runs")

    # ------------------------------------------------------------------ rounds 1-4: 72 s apart, immediate cash + slip per won round
    for k in range(1, 5):
        clock[0] = t0 + 72.0 * k - 0.5
        sim.tick()
        slips_mid = [t for t in sim.ledger["times"] if t["source"] == "tournament" and int(t["cycle"]) == 1]
        check(len(slips_mid) == sum(min(planned_rounds_won[rid], k - 1) for rid in tour),
              f"before round {k} is due (+{72 * k - 0.5:.1f} s) only rounds 1..{k - 1} slips exist ({len(slips_mid)})")
        clock[0] = t0 + 72.0 * k
        sim.tick()
        slips = [t for t in sim.ledger["times"] if t["source"] == "tournament" and int(t["cycle"]) == 1]
        expected_slips = sum(min(planned_rounds_won[rid], k) for rid in tour)
        round_k_winners = {rid for rid in tour if planned_rounds_won[rid] >= k}
        new_slips = [t for t in slips if abs(float(t["at"]) - (t0 + 72.0 * k)) < 1e-6]
        check(len(slips) == expected_slips and len(new_slips) == len(round_k_winners)
              and {int(t["bot_id"]) for t in new_slips} == round_k_winners
              and all(f"round {k}/5 won" in t["note"] and t["note"].startswith(cycle1_expected[int(t["bot_id"])]["name"])
                      for t in new_slips),
              f"round {k} at +{72 * k} s: {len(new_slips)} won rounds -> {len(new_slips)} slips for exactly the round-{k} winners (total {expected_slips}), each timed at its due time")
        bad = []
        for rid in tour:
            run = sim.tournament_runs[rid]
            won_k = min(planned_rounds_won[rid], k)
            exp_prize = sum(run["prizes"][:won_k])
            exp_finished = planned_rounds_won[rid] < k
            if (int(run["rounds_won"]) != won_k or int(run["prize_paid"]) != exp_prize
                    or bool(run["finished"]) != exp_finished
                    or int(sim.by_id[rid]["wallet"]) != exp_prize):
                bad.append((rid, run["rounds_won"], won_k, run["prize_paid"], exp_prize, run["finished"], exp_finished,
                            sim.by_id[rid]["wallet"]))
        check(not bad,
              f"after round {k}: won rounds, immediate prize money and wallets equal bracket progress for every bot (bad={bad[:3]})")
        active_now = [rid for rid in tour if not sim.tournament_runs[rid]["finished"]]
        finished_now = [rid for rid in tour if sim.tournament_runs[rid]["finished"]]
        total_entries = sum(int(ev.get("entries", 0)) for ev in sim.ledger["tournaments"].values())
        paid_finished = {rid: int(sim.tournament_runs[rid]["prize_paid"]) for rid in finished_now
                         if int(sim.tournament_runs[rid]["prize_paid"]) > 0}
        money_cycle = [e for e in sim.ledger["recent"] if e["kind"] == "tournament" and int(e["cycle"]) == 1]
        check(total_entries == len(finished_now)
              and {int(e["bot_id"]): int(e["amount"]) for e in money_cycle} == paid_finished
              and len(money_cycle) == len(paid_finished),
              f"after round {k}: {len(finished_now)} finished brackets match the {total_entries} event-stat entries and {len(money_cycle)} paid money entries (active runs not booked yet)")
        check(set(sim.summary(advance=False)["tournament_running_ids"]) == set(active_now),
              f"after round {k}: running ids match the {len(active_now)} unfinished runs")
        view_bad = []
        for rid in tour:
            p = sim.player(rid)
            pv = p["tournament_run"]
            run = sim.tournament_runs[rid]
            if p["locked_in"] != (not run["finished"]) or pv["locked_in"] != (not run["finished"]):
                view_bad.append((rid, "lock"))
            if len(pv["matches"]) != min(k, len(run["matches"])):
                view_bad.append((rid, "matches", len(pv["matches"]), min(k, len(run["matches"]))))
            if run["finished"] and run["status"] == "eliminated":
                if pv["eliminated_round"] != int(run["eliminated_round"]) or pv["locked_until"] != run["ended_at"]:
                    view_bad.append((rid, "elim", pv.get("eliminated_round"), run.get("eliminated_round")))
        check(not view_bad,
              f"after round {k}: player API lock state and revealed match list match the live runs (bad={view_bad[:4]})")

    # round-1 losers stopped early and never played again
    r1_losers = [rid for rid in tour if planned_rounds_won[rid] == 0]
    bad = []
    for rid in r1_losers:
        run = sim.tournament_runs[rid]
        slips_for = [t for t in sim.ledger["times"] if t["source"] == "tournament" and int(t["bot_id"]) == rid]
        if run["rounds_won"] != 0 or run["prize_paid"] != 0 or int(run["eliminated_round"]) != 1:
            bad.append((rid, "state", run["rounds_won"], run["prize_paid"], run["eliminated_round"]))
        if len(run["matches"]) != 1 or len(slips_for) != 0 or int(sim.by_id[rid]["wallet"]) != 0:
            bad.append((rid, "extra", len(run["matches"]), len(slips_for), sim.by_id[rid]["wallet"]))
        if run.get("release") not in ("not a Strip regular", "extra lobby roll missed", "no time left"):
            bad.append((rid, "release", run.get("release")))
    check(len(r1_losers) >= 1 and not bad,
          f"round-1 losers ({len(r1_losers)}) stopped early: no further rounds, slips or money, unlocked at +72 s (bad={bad[:4]})")

    # ------------------------------------------------------------------ +6:00: the final lands exactly on the 6-minute boundary
    clock[0] = t0 + 359.5
    sim.tick()
    check(len(planned_champs) >= 1
          and all(not sim.tournament_runs[rid]["finished"]
                  and int(sim.tournament_runs[rid]["rounds_won"]) == 4
                  and int(sim.tournament_runs[rid]["prize_paid"]) == sum(sim.tournament_runs[rid]["prizes"][:4])
                  and int(sim.tournament_runs[rid]["round_index"]) == 5
                  and sim.player(rid)["locked_in"] is True and sim.player(rid)["locked_until"] == t0 + 360.0
                  for rid in planned_champs)
          and all(int(ev.get("titles", 0)) == 0 for ev in sim.ledger["tournaments"].values()),
          f"at +359.5 s the {len(planned_champs)} eventual champion(s) are still locked in for round 5 (4 wins paid, no title yet)")
    titles_before = sum(int(ev.get("titles", 0)) for ev in sim.ledger["tournaments"].values())
    clock[0] = t0 + 360.0
    check(sim.tick() is True and sim.economy_cycle == 1, "the cycle boundary lands at +360 s")
    titles_after = sum(int(ev.get("titles", 0)) for ev in sim.ledger["tournaments"].values())
    money_cycle = [e for e in sim.ledger["recent"] if e["kind"] == "tournament" and int(e["cycle"]) == 1]
    money_by_bot = {int(e["bot_id"]): int(e["amount"]) for e in money_cycle}
    stat_entries = sum(int(ev.get("entries", 0)) for ev in sim.ledger["tournaments"].values())
    stat_wins = sum(int(ev.get("round_wins", 0)) for ev in sim.ledger["tournaments"].values())
    stat_titles = sum(int(ev.get("titles", 0)) for ev in sim.ledger["tournaments"].values())
    stat_payout = sum(int(ev.get("payout_total", 0)) for ev in sim.ledger["tournaments"].values())
    slips_cycle1 = [t for t in sim.ledger["times"] if t["source"] == "tournament" and int(t["cycle"]) == 1]
    check(titles_before == 0 and titles_after == len(planned_champs)
          and stat_entries == len(tour) and stat_titles == len(planned_champs)
          and stat_wins == sum(planned_rounds_won.values()) == len(slips_cycle1)
          and stat_payout == sum(planned_prize.values()) == sum(money_by_bot.values())
          and all(money_by_bot.get(rid, 0) == planned_prize[rid] for rid in tour if planned_prize[rid] > 0)
          and all(money_by_bot.get(rid, 0) == 0 for rid in tour if planned_prize[rid] == 0),
          f"cycle 1 settled at +6:00: {stat_entries} brackets, {stat_titles} title(s), {stat_wins} round wins = {len(slips_cycle1)} slips, ${stat_payout} paid across {len(money_by_bot)} money entries matching planned prizes")
    champ_notes = [e for e in money_cycle if int(e["bot_id"]) in planned_champs]
    check(len(champ_notes) == len(planned_champs)
          and all("champion" in e["note"] for e in champ_notes)
          and all(money_by_bot[rid] == planned_prize[rid] for rid in planned_champs),
          f"champion money entries mention the title and carry the stacked first-place purse: {[(e['bot_id'], e['amount']) for e in champ_notes]}")
    # fresh cycle-2 locks start at the boundary for the new plan
    plan2 = dict(sim.activities)
    tour2 = {rid for rid, act in plan2.items() if act == "tournament"}
    check(sim.economy_cycle == 1 and sim.activity_cycle == 2 and set(sim.tournament_runs) == tour2
          and all(sim.tournament_runs[rid]["cycle"] == 2 and sim.tournament_runs[rid]["round_index"] == 1
                  and not sim.tournament_runs[rid]["finished"]
                  and sim._run_next_round_at(sim.tournament_runs[rid]) == t0 + 360.0 + 72.0
                  and sim.tournament_runs[rid]["prize_paid"] == 0 for rid in tour2),
          f"at the +6:00 boundary the cycle-2 plan ({len(tour2)} tournament bots) gets fresh locks due +72 s later")
    snap = sim.dashboard()
    check(all(v["profit"] == v["ledger_profit"] and v["wallet"] >= 0 for v in snap["racers"])
          and snap["totals"]["category_totals"].get("tournament", 0) == stat_payout
          and snap["totals"]["timing_runs_total"] == len(slips_cycle1),
          "after the live-runs cycle every ledger balances against the paid tournament money and per-round slips")
    check(all(int(sim.ledger["bots"][str(rid)]["kinds"].get("tournament", {}).get("total", 0)) == planned_prize[rid]
              for rid in tour),
          "each tournament bot's ledger books exactly its bracket's total prize")

    # ------------------------------------------------------------------ early release: one extra lobby roll, wallet gate, Strip regulars only
    clock_a = [3_300_000.0]
    sim_a = fresh(tmp, "release_join.json", clock_a)
    t_a = clock_a[0]
    strip_bots = sorted(rid for rid in economy.STRIP_REGULAR_IDS if sim_a.activities.get(rid) == "tournament")
    with sim_a.lock:
        for rid in economy.STRIP_REGULAR_IDS:
            sim_a.by_id[rid]["wallet"] = 1000
    check(sim_a.rivals_players() == [], "the release test rig starts cycle 1 with an empty Rivals lobby")
    clock_a[0] = t_a + 72.0
    sim_a.tick()
    r1_loser_strip = [rid for rid in strip_bots
                      if sim_a.tournament_runs[rid]["finished"]
                      and int(sim_a.tournament_runs[rid]["eliminated_round"]) == 1]
    # Released bots also respect the 20-bot lobby cap (cycle 1 has no planned rivals) and
    # the savings-goal rule; round-1 losers resolve in id order.
    exp_eligible = [rid for rid in r1_loser_strip
                    if economy.released_lobby_roll(sim_a.by_id[rid], 1)
                    and economy.can_afford_rivals(sim_a.by_id[rid])
                    and sim_a._savings_goal_locked(sim_a.by_id[rid]) <= int(sim_a.by_id[rid]["wallet"])]
    exp_join = exp_eligible[:economy.LOBBY_BOT_LIMIT]
    exp_full = exp_eligible[economy.LOBBY_BOT_LIMIT:]
    exp_stay = [rid for rid in r1_loser_strip if rid not in exp_join]
    check(len(exp_join) >= 1 and len(exp_stay) >= 1 and len(exp_join) <= economy.LOBBY_BOT_LIMIT,
          f"cycle-1 rig has extra-roll winners and losers among freed bots and caps the lobby at 20: join={len(exp_join)} stay={len(exp_stay)} capped={len(exp_full)}")
    lobby_a = sim_a.rivals_players()
    lobby_ids_a = [int(p["id"]) for p in lobby_a]
    check(set(sim_a.extra_lobby) == set(exp_join) and lobby_ids_a == exp_join
          and all(p["activity"] == "rivals" and p["in_lobby"] is True and p["released_from_tournament"] is True
                  and "tournament_run" in p for p in lobby_a)
          and set(sim_a.summary(advance=False)["rivals_released_ids"]) == set(exp_join)
          and set(sim_a.summary(advance=False)["rivals_lobby_ids"]) == set(exp_join),
          f"freed Strip regulars with a passed roll and enough wallet join the Rivals lobby for the rest of the cycle: lobby={lobby_ids_a} expected={exp_join}")
    for rid in exp_join:
        p = sim_a.player(rid)
        pv = p["tournament_run"]
        run = sim_a.tournament_runs[rid]
        check(p["activity"] == "rivals" and p["planned_activity"] == "tournament"
              and p["in_lobby"] is True and p["released_from_tournament"] is True and p["locked_in"] is False
              and pv["finished"] is True and pv["eliminated_round"] == 1 and pv["released_to_lobby"] is True
              and run["release"] == "joined Rivals lobby"
              and float(run["ended_at"]) == t_a + 72.0 and pv["locked_until"] == run["ended_at"],
              f"released bot {rid}: planned activity stays tournament, effective activity is rivals, unlocked at +72 s, visible in the lobby")
    for rid in exp_stay:
        run = sim_a.tournament_runs[rid]
        want_release = "lobby full" if rid in exp_full else "extra lobby roll missed"
        check(rid not in sim_a.extra_lobby and run["release"] == want_release
              and sim_a.player(rid)["activity"] == "tournament" and sim_a.player(rid)["released_from_tournament"] is False,
              f"freed bot {rid} stays out of the lobby for the rest of the cycle (release={run['release']}, expected {want_release})")
    all_early = [rid for rid in sim_a.tournament_runs
                 if sim_a.tournament_runs[rid]["finished"] and sim_a.tournament_runs[rid].get("release") is not None]
    check(len(all_early) >= 1 and len(sim_a.extra_lobby) <= economy.LOBBY_BOT_LIMIT
          and all(sim_a.tournament_runs[rid]["release"] in ("joined Rivals lobby", "extra lobby roll missed", "lobby full",
                                                            "saving toward a goal", "no time left")
                  for rid in all_early)
          and sum(1 for rid in all_early if sim_a.tournament_runs[rid]["release"] == "joined Rivals lobby")
          == len(sim_a.extra_lobby),
          f"every early exit gets a clear release outcome and the lobby never exceeds the 20-bot cap ({len(all_early)} early exits, {len(sim_a.extra_lobby)} released into the lobby)")

    # released bots are race-eligible and fill the lobby normally here (cycle 1 has no planned rivals)
    preview = sim_a.upcoming_bot_races(len(exp_join))
    q_ids = [int(x) for x in preview.get("queued_ids") or []]
    target = playersim.PlayerSim._rivals_queue_target(len(exp_join))
    check(len(q_ids) == target and set(q_ids) <= set(exp_join)
          and set(preview.get("lobby_ids") or []) == set(exp_join)
          and (len(preview.get("races") or []) >= 1 if target >= 2 else True),
          f"released bots fill the lobby and its race queue like normal Rivals bots ({len(exp_join)} lobby, queued={q_ids}, races={len(preview.get('races') or [])})")
    if target >= 2 and preview.get("races"):
        first_row = preview["races"][0]
        race_pair = [int(first_row["r1"]["id"]), int(first_row["r2"]["id"])]
        with sim_a.lock:
            sim_a.bot_race_at = clock_a[0] - 0.01
        clock_a[0] += 0.02
        before_clone = {rid: (int(sim_a.by_id[rid]["wallet"]), int(sim_a.by_id[rid]["sc"])) for rid in race_pair}
        check(sim_a.tick() is True and sim_a.bot_race_seq == 1, "a due bot-race slot runs with released bots in the queue")
        ev = sim_a.bot_race_event(0).get("event")
        if isinstance(ev, dict):
            check(ev["seq"] == 1 and {int(ev["r1"]["id"]), int(ev["r2"]["id"])} == set(race_pair)
                  and int(ev["cycle"]) == 1,
                  f"released bots actually race in the Rivals Strip for the rest of cycle 1: seq {ev['seq']} {ev['r1']['name']} vs {ev['r2']['name']}")
            stake = int(ev["stake"])
            win1 = int(ev["winner_id"]) == int(ev["r1"]["id"])
            exp_w = ((before_clone[race_pair[0]][0] + stake, before_clone[race_pair[1]][0] - stake) if win1
                     else (before_clone[race_pair[0]][0] - stake, before_clone[race_pair[1]][0] + stake))
            w_after = (int(sim_a.by_id[race_pair[0]]["wallet"]), int(sim_a.by_id[race_pair[1]]["wallet"]))
            check(ev["friendly"] is True or w_after == exp_w,
                  f"settlement of that released-bot race moves only the stake: {before_clone} -> {w_after} stake={stake} friendly={ev['friendly']}")
        else:
            check(False, "released-bot race event was not returned after it ran")
    else:
        check(False, f"released-bot preview produced a race row for the {len(q_ids)} queued bots")

    # wallet gate: default $0 wallets -> even passed extra rolls stay out
    clock_b = [3_400_000.0]
    sim_b = fresh(tmp, "release_wallet.json", clock_b)
    clock_b[0] += 72.0
    sim_b.tick()
    b_strip_losers = [rid for rid in economy.STRIP_REGULAR_IDS
                      if rid in sim_b.tournament_runs and sim_b.tournament_runs[rid]["finished"]
                      and int(sim_b.tournament_runs[rid]["eliminated_round"]) == 1]
    b_pass = [rid for rid in b_strip_losers if economy.released_lobby_roll(sim_b.by_id[rid], 1)]
    check(len(b_pass) >= 1 and sim_b.extra_lobby == {} and sim_b.rivals_players() == []
          and all(sim_b.tournament_runs[rid]["release"] == "extra lobby roll missed" for rid in b_pass),
          f"a passed extra roll still needs a wallet covering the bot's own stake: {len(b_pass)} broke passers stay out of the lobby")
    with sim_b.lock:
        for rid in b_strip_losers:
            sim_b.by_id[rid]["wallet"] = 5000
    check(sim_b.rivals_players() == [] and sim_b.extra_lobby == {},
          "funding after the early exit does not retry the lobby roll; freed bots get exactly one roll")

    # statistical sanity of the seeded extra roll by style + non-Strip never passes
    for style, pct in (("hustler", 75), ("high_roller", 75), ("grinder", 25), ("saver", 25)):
        rid = next(rid for rid in sorted(economy.STRIP_REGULAR_IDS) if sim_b.by_id[rid]["style"] == style)
        racer = sim_b.by_id[rid]
        rate = sum(1 for c in range(1, 2001) if economy.released_lobby_roll(racer, c)) / 2000.0
        check(abs(rate * 100 - pct) <= 2.5,
              f"extra lobby roll keeps the {style} style chance ~{pct}% (observed {rate * 100:.1f}% over 2000 seeded cycles)")
    # Every one of the 100 bots is a Strip regular now; a synthetic non-regular id still never passes.
    non_strip = {"id": 1, "style": "hustler", "wallet": 10 ** 6}
    check(all(rid in economy.STRIP_REGULAR_IDS for rid in range(5001, 5101))
          and all(not economy.released_lobby_roll(non_strip, c) for c in range(1, 60))
          and isinstance(economy.released_lobby_roll(next(iter(sim_b.racers)), 1), bool),
          "all 100 bots are Strip regulars, non-roster ids never pass the extra lobby roll and the roll returns a plain boolean")

    # a loss exactly at +6:00 has no time left for the rest of the cycle -> never joins
    clock_c = [3_500_000.0]
    sim_c = fresh(tmp, "release_boundary.json", clock_c)
    t_c = clock_c[0]
    cand_c = next(rid for rid in sorted(economy.STRIP_REGULAR_IDS)
                  if rid in sim_c.tournament_runs and economy.released_lobby_roll(sim_c.by_id[rid], 1))
    with sim_c.lock:
        sim_c.by_id[cand_c]["wallet"] = 5000
        run_c = sim_c.tournament_runs[cand_c]
        run_c["eliminated_round"] = 5
        sim_c._try_release_to_lobby_locked(run_c, sim_c.by_id[cand_c], t_c + 360.0, [])
    check(cand_c not in sim_c.extra_lobby and run_c.get("release") == "no time left" and sim_c.extra_lobby == {},
          "a loss at +6:00 has no time left and never joins the Rivals lobby")
    clock_c[0] = t_c + 360.0
    sim_c.tick()
    check(sim_c.economy_cycle == 1 and sim_c.extra_lobby == {},
          "extra lobby releases reset at the cycle boundary")

    # ------------------------------------------------------------------ save/load mid-run keeps resolved rounds and paid prizes
    clock_s = [3_600_000.0]
    sim_s = fresh(tmp, "save_mid.json", clock_s)
    t_s = clock_s[0]
    clock_s[0] = t_s + 80.0
    sim_s.tick()
    with sim_s.lock:
        sim_s._save("mid-run test save")
    saved_mid = json.loads((tmp / "save_mid.json").read_text(encoding="utf-8"))
    saved_runs = saved_mid.get("tournament_runs") or {}
    active_mid = [rid for rid, run in sim_s.tournament_runs.items() if not run["finished"]]
    finished_mid = [rid for rid, run in sim_s.tournament_runs.items() if run["finished"]]
    check(saved_runs.get("cycle") == 1 and set(map(int, saved_runs.get("runs", {}))) == set(sim_s.tournament_runs)
          and len(active_mid) >= 1
          and all(saved_runs["runs"][str(rid)]["rounds_won"] == 1 and saved_runs["runs"][str(rid)]["prize_paid"] > 0
                  for rid in active_mid)
          and all(saved_runs["runs"][str(rid)]["finished"] is True for rid in finished_mid),
          f"mid-run save stores the live runs ({len(active_mid)} active, {len(finished_mid)} already finished) with paid round prizes")
    pusher = active_mid[0]
    restarted_clock = [3_800_000.0]
    sim_r = playersim.PlayerSim(save_path=tmp / "save_mid.json", now_fn=lambda: restarted_clock[0], buy_parts=False)
    with sim_r.lock:
        sim_r.bot_race_at = 1e18
    r_t = restarted_clock[0]
    run_r = sim_r.tournament_runs.get(pusher)
    check(sim_r.loaded_from_save and sim_r.economy_cycle == 0 and sim_r.economy_at == r_t
          and run_r is not None and run_r["rounds_won"] == 1 and run_r["prize_paid"] == sim_s.tournament_runs[pusher]["prize_paid"]
          and not run_r["finished"] and run_r["round_index"] == 2
          and sim_r._run_next_round_at(run_r) == r_t + 2 * 72.0
          and int(sim_r.by_id[pusher]["wallet"]) == int(sim_s.by_id[pusher]["wallet"])
          and sim_r.ledger["times_total"] == sim_s.ledger["times_total"]
          and len(sim_r.ledger["times"]) == len(sim_s.ledger["times"]),
          "reload keeps resolved rounds, prize money, wallet and slips; pending round 2 re-anchors at +144 s from the new cycle start")
    slips_before = len([t for t in sim_r.ledger["times"] if t["source"] == "tournament"])
    restarted_clock[0] = r_t + 144.0 - 0.5
    sim_r.tick()
    slips_early = len([t for t in sim_r.ledger["times"] if t["source"] == "tournament"])
    check(slips_early == slips_before and run_r["round_index"] == 2 and not run_r["finished"],
          "on reload the pending round 2 does not resolve before its re-anchored +144 s time")
    restarted_clock[0] = r_t + 144.0
    sim_r.tick()
    check(run_r["round_index"] >= 3 or run_r["finished"],
          "at +144 s after reload the restored round 2 plays (or the bot stops if it lost)")
    # finish the reloaded cycle and compare with the uninterrupted control run
    restarted_clock[0] = r_t + 360.0
    sim_r.tick()
    clock_s[0] = t_s + 360.0
    sim_s.tick()
    ctl_money = {int(e["bot_id"]): int(e["amount"]) for e in sim_s.ledger["recent"]
                 if e["kind"] == "tournament" and int(e["cycle"]) == 1}
    rel_money = {int(e["bot_id"]): int(e["amount"]) for e in sim_r.ledger["recent"]
                 if e["kind"] == "tournament" and int(e["cycle"]) == 1}
    check(set(rel_money) == set(ctl_money) and all(rel_money[rid] == ctl_money[rid] for rid in ctl_money),
          f"the reloaded cycle pays every bracket exactly what the uninterrupted run pays (bots={len(rel_money)}, total=${sum(rel_money.values())})")
    ctl_entries = sum(int(ev.get("entries", 0)) for ev in sim_s.ledger["tournaments"].values())
    rel_entries = sum(int(ev.get("entries", 0)) for ev in sim_r.ledger["tournaments"].values())
    ctl_titles = sum(int(ev.get("titles", 0)) for ev in sim_s.ledger["tournaments"].values())
    rel_titles = sum(int(ev.get("titles", 0)) for ev in sim_r.ledger["tournaments"].values())
    ctl_slips = len([t for t in sim_s.ledger["times"] if t["source"] == "tournament" and int(t["cycle"]) == 1])
    rel_slips = len([t for t in sim_r.ledger["times"] if t["source"] == "tournament" and int(t["cycle"]) == 1])
    check((rel_entries, rel_titles, rel_slips) == (ctl_entries, ctl_titles, ctl_slips)
          and sim_r.ledger["times_total"] == rel_slips,
          f"reload never double-books finished brackets: entries {rel_entries}, titles {rel_titles}, slips {rel_slips} equal the uninterrupted run ({ctl_entries}, {ctl_titles}, {ctl_slips})")
    check(sim_r.economy_cycle == 1 and all(v["profit"] == v["ledger_profit"] for v in sim_r.dashboard()["racers"]),
          "ledger balances after the reloaded live-runs cycle")

    # old save without live runs migrates: fresh locks for the current cycle from load time
    legacy_file = tmp / "legacy.json"
    legacy = copy.deepcopy(saved_mid)
    legacy.pop("tournament_runs", None)
    legacy_file.write_text(json.dumps(legacy), encoding="utf-8")
    lclock = [9_000_000.0]
    sim_l = playersim.PlayerSim(save_path=legacy_file, now_fn=lambda: lclock[0], buy_parts=False)
    plan_l = {rid for rid, act in sim_l.activities.items() if act == "tournament"}
    legacy_cycle = int(legacy["activity"]["cycle"])
    check(sim_l.loaded_from_save and sim_l.tournament_cycle == legacy_cycle and set(sim_l.tournament_runs) == plan_l
          and all(not run["finished"] and run["round_index"] == 1 and run["rounds_won"] == 0
                  and sim_l._run_next_round_at(run) == lclock[0] + 72.0 for run in sim_l.tournament_runs.values())
          and "tournament_runs" in json.loads(legacy_file.read_text(encoding="utf-8")),
          f"an old save without live runs gets fresh locks for its {len(plan_l)} tournament bots from load time and saves the new block")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"test_live_tournaments: {CHECKS[0]} checks, {len(FAILS)} failed")
if FAILS:
    sys.exit(1)
