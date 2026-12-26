"""Offline checks for bot-vs-bot Rivals races and the 6-minute activity rotation.

Run:  python nitto1320/tools/test_bot_races.py

Uses temporary save files and a fake clock only; never touches work/saves/default.
Covers style-weighted lobby/tournament rotation, lobby-only bot races, symmetric
Street Credit + wallet settlement, skip rules, save/load, the HTTP event endpoint,
and the compressed live spectator message sequence (RRA/RO/I/RW).
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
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
import streetcred  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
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


def prop(text: str, name: str) -> str:
    import re
    m = re.search(r'"' + re.escape(name) + r'",(?:\'([^\']*)\'|"((?:[^"\\]|\\.)*)"|(-?[0-9.]+))', text)
    if not m:
        raise AssertionError(f"property {name} not in {text[:160]!r}")
    if m.group(1) is not None:
        return m.group(1)
    if m.group(3) is not None:
        return m.group(3)
    return m.group(2)


def msg(sink: list[list[tuple[str, object]]], ac: str) -> dict | None:
    for fields in reversed(sink):
        d = {str(k): v for k, v in fields}
        if d.get("ac") == ac:
            return d
    return None


def msgs(sink: list[list[tuple[str, object]]], ac: str) -> list[dict]:
    return [{str(k): v for k, v in fields} for fields in sink if dict(fields).get("ac") == ac]


tmp = Path(tempfile.mkdtemp(prefix="nitto_botraces_"))
try:
    # ------------------------------------------------- activity rotation
    base_cfg = json.loads((ROOT / "sim" / "tournaments.json").read_text(encoding="utf-8"))
    # Pure style roll on a funded rig ($1,000 each): rookies start at $0, which gates them
    # into tournaments (checked in PlayerSim below and in test_rookies.py).
    roster = [{"id": int(r["id"]), "style": economy.style_for_racer(int(r["id"]), i), "wallet": 1000}
              for i, r in enumerate(base_cfg["racers"])]
    check(all(economy.activity_for(r, 5) == economy.activity_for(r, 5) for r in roster),
          "activity roll is deterministic per (racer, cycle)")
    strip = [r for r in roster if int(r["id"]) in economy.STRIP_REGULAR_IDS]
    tournament_only = [r for r in roster if int(r["id"]) not in economy.STRIP_REGULAR_IDS]
    check(len(roster) == 100 and len(strip) == 100 and not tournament_only
          and {r["id"] for r in strip} == set(range(5001, 5101)),
          f"100 racers: every bot is a Strip regular eligible for the Rivals lobby: {len(strip)} lobby-eligible")
    counts = {r["id"]: 0 for r in strip}
    rounds = 600
    for cycle in range(1, rounds + 1):
        for r in strip:
            act = economy.activity_for(r, cycle)
            if act == "rivals":
                counts[r["id"]] += 1
            elif act != "tournament":
                check(False, f"unknown activity {act}")
    pcts = {rid: counts[rid] / rounds for rid in counts}
    check(all(0.62 <= pcts[r["id"]] <= 0.88 for r in strip if r["style"] in ("hustler", "high_roller")),
          f"hustlers/high rollers (original + new Strip regulars) are in the Rivals lobby about 75% of cycles: {pcts}")
    check(all(0.12 <= pcts[r["id"]] <= 0.38 for r in strip if r["style"] in ("grinder", "saver")),
          f"grinders/savers (original + new Strip regulars) sometimes join head-to-head (about 25% of cycles): {pcts}")
    check(all(any(economy.activity_for(r, c) == "rivals" for c in range(1, 80))
              for r in strip if r["style"] in ("grinder", "saver")),
          "each Strip grinder/saver (including new 5034/5036/5038/5039) joins the Rivals lobby in some cycle")
    rich_plan = economy.plan_activities([dict(r, wallet=1000) for r in roster], 5)
    rich_lobby = [rid for rid, act in rich_plan.items() if act == "rivals"]
    rich_mix = {st: sum(1 for rid in rich_lobby if next(r for r in roster if r["id"] == rid)["style"] == st)
                for st in economy.STYLE_ORDER}
    check(len(rich_lobby) == economy.LOBBY_BOT_LIMIT == 20 and sorted(rich_mix.values()) == [5, 5, 5, 5]
          and len(rich_plan) == 100 and sum(1 for a in rich_plan.values() if a == "tournament") == 80,
          f"a fully funded cycle is capped at the 20-bot Rivals lobby (5 per style) and sends the other 80 bots to tournaments: {rich_mix}")
    check(any(economy.activity_for(r, c) == "tournament" for r in strip
              for c in range(1, 30) if r["style"] in ("hustler", "high_roller")),
          "hustlers/high rollers sometimes drop into a tournament")

    # --------------------------------------- PlayerSim bot race settlement
    clock = [2_000_000.0]
    save_file = tmp / "playersim.json"
    sim = playersim.PlayerSim(save_path=save_file, now_fn=lambda: clock[0])
    check(30.0 <= sim.bot_race_at - clock[0] <= 60.0,
          f"fresh sim schedules first bot race 30-60 s from now: {sim.bot_race_at - clock[0]}")
    # Rookie opening state: $0 wallets, so the Rivals lobby is empty; the cycle's two
    # whole teams are on team_race and every other rookie is in a tournament.
    team1_ids = set(int(x) for x in (sim.team_race or {}).get("racer_ids") or [])
    check(len(team1_ids) >= 4 and sim.rivals_players() == [] and sim.summary()["rivals_lobby_ids"] == []
          and all(p["wallet"] == 0
                  and p["activity"] == ("team_race" if p["id"] in team1_ids else "tournament")
                  and p["in_lobby"] is False for p in sim.players())
          and len(sim.team_race["team_ids"]) == 2,
          "fresh rookies: nobody is in the Rivals lobby; the two whole teams are on team_race and the other rookies start in tournaments")
    # Test rig from here: fund the Strip regulars ($1,000 each) and pin cycle 4 so the
    # style-weighted roll gives the 9-bot lobby the race checks below rely on.
    with sim.lock:
        for rid in economy.STRIP_REGULAR_IDS:
            sim.by_id[rid]["wallet"] = 1000
        sim.economy_cycle = 3     # current cycle 4 rig
    sim._plan_activity_locked()   # fixed 20-bot cycle-4 plan from the funded wallets
    lobby = sim.rivals_players()
    cycle4_lobby = [int(p["id"]) for p in lobby]
    q_target4 = sim._rivals_queue_target(len(cycle4_lobby))
    queued4 = cycle4_lobby[:q_target4]
    spectators4 = cycle4_lobby[q_target4:]
    lobby4_styles = {st: sum(1 for rid in cycle4_lobby if sim.by_id[rid]["style"] == st) for st in economy.STYLE_ORDER}
    check(len(cycle4_lobby) == economy.LOBBY_BOT_LIMIT == 20
          and min(lobby4_styles.values()) >= 3 and max(lobby4_styles.values()) <= 7
          and q_target4 == 14 and len(queued4) == 14 and len(spectators4) == 6
          and all(p["activity"] == "rivals" and p["in_lobby"] for p in lobby),
          f"/rivals/players lists the 20 cycle-4 head-to-head bots (all four styles present: {lobby4_styles}; 14 queued, 6 spectators): {cycle4_lobby}")
    outsider4 = next(rid for rid in sorted(economy.STRIP_REGULAR_IDS) if rid not in cycle4_lobby)
    check(sim.summary()["rivals_lobby_ids"] == cycle4_lobby
          and sim.player(outsider4)["activity"] == "tournament" and sim.player(outsider4)["in_lobby"] is False
          and sim.player(cycle4_lobby[0])["activity"] == "rivals",
          f"the 80 non-lobby bots (for example {outsider4}) are absent from the lobby and marked activity=tournament on /players, while lobby bots are rivals")
    check(sim.bot_race_event(None) == {"ok": True, "seq": 0, "event": None, "events": []},
          "bot-race event endpoint baseline returns no event and an empty events list")
    snap_before = {int(r["id"]): (int(r["wallet"]), int(r["sc"]), int(r.get("cars_owned", 1)))
                   for r in sim.racers}
    preview = sim.upcoming_bot_races(3)
    snap_after = {int(r["id"]): (int(r["wallet"]), int(r["sc"]), int(r.get("cars_owned", 1)))
                  for r in sim.racers}
    ppairs = [(int(r["r1"]["car_id"]), int(r["r2"]["car_id"])) for r in preview["races"]]
    pids = [int(r["r1"]["id"]) for r in preview["races"]] + [int(r["r2"]["id"]) for r in preview["races"]]

    def _planned_stake(row: dict) -> int:
        if row.get("friendly"):
            return 0
        return max(economy.style_stake(sim.by_id[int(row["r1"]["id"])]["style"]),
                   economy.style_stake(sim.by_id[int(row["r2"]["id"])]["style"]))

    check(preview.get("ok") is True and preview.get("seq") == 0
          and preview.get("lobby_ids") == cycle4_lobby
          and preview.get("queued_ids") == queued4
          and preview.get("racing_ids") == []
          and preview.get("spectator_ids") == spectators4
          and len(preview["races"]) == 3 and len(set(ppairs)) == 3
          and set(pids) <= set(preview["queued_ids"]) and len(set(pids)) == 6
          and [int(r["seq"]) for r in preview["races"]] == [1, 2, 3]
          and all(r.get("mode") in ("heads_up", "bracket") and int(r["stake"]) == _planned_stake(r)
                  and (r["mode"] == "heads_up") == (r["r1"]["dial_in"] is None and r["r2"]["dial_in"] is None)
                  for r in preview["races"])
          and snap_before == snap_after,
          f"upcoming preview lists the 3 booked pending races from the 6 queued lobby bots (3 others spectate, one race per racer, fixed modes and stakes), without mutating wallets/SC: {preview}")

    due = clock[0] + 30.0
    with sim.lock:
        sim.bot_race_at = due
    check(sim.tick() is False, "no bot race before the scheduled time")
    before = {int(r["id"]): dict(r) for r in sim.racers}
    clock[0] = due
    check(sim.tick() is True, "bot race runs when the scheduled time arrives")
    ev_resp = sim.bot_race_event(0)
    event = ev_resp.get("event")
    check(event is not None and event["seq"] == 1 and ev_resp["seq"] == 1 and sim.bot_race_seq == 1,
          f"bot race #1 recorded and offered by sequence: {ev_resp.get('seq')} {event and event.get('seq')}")
    if event:
        ids = [int(event["r1"]["id"]), int(event["r2"]["id"])]
        check(len(set(ids)) == 2 and set(ids) <= set(queued4),
              f"pair is two distinct queued lobby bots from cycle 4: {ids}")
        planned1 = (preview.get("races") or [None])[0]
        check(planned1 is not None and ids == [int(planned1["r1"]["id"]), int(planned1["r2"]["id"])]
              and event["seq"] == planned1["seq"] and event["mode"] == planned1["mode"]
              and bool(event["friendly"]) == bool(planned1["friendly"])
              and int(event["stake"]) == int(planned1["stake"]),
              f"the first booked pending race is the race that settles: preview={planned1 and (planned1['seq'], planned1['mode'], planned1['friendly'], planned1['stake'])} event={(event['seq'], event['mode'], event['friendly'], event['stake'])}")
        friendly = bool(event["friendly"])
        want_stake = 0 if friendly else max(economy.style_stake(str(before[rid]["style"])) for rid in ids)
        check(int(event["bet"]) == int(event["stake"]) == want_stake
              and event["mode"] in ("heads_up", "bracket")
              and event["lobby"] == "Rivals Strip" and event["cycle"] == 4,
              f"booked stake = higher style tier (${want_stake}) or $0 when friendly={friendly}, mode {event['mode']}: {event['bet']}")
        if event["mode"] == "heads_up":
            win1 = float(event["r1"]["total"]) <= float(event["r2"]["total"])
            rule_ok = (float(event["r1"]["total"]) == round(float(event["r1"]["rt"]) + float(event["r1"]["et"]), 6)
                       and float(event["r2"]["total"]) == round(float(event["r2"]["rt"]) + float(event["r2"]["et"]), 6))
            rule_txt = "lower heads-up rt+et"
        else:
            win1 = int(event["winner_id"]) == ids[0]
            rule_ok = ((event["r1"].get("outcome") == "win") == win1
                       and (event["r2"].get("outcome") == "win") != win1)
            rule_txt = "bracket rules"
        expected_wid = ids[0] if win1 else ids[1]
        check(event["win_side"] == (1 if win1 else 2) and event["winner_id"] == expected_wid and rule_ok,
              f"winner follows the {rule_txt}: {event['r1']['rt']}+{event['r1']['et']} vs {event['r2']['rt']}+{event['r2']['et']} mode={event['mode']}")
        w1b, w2b = int(before[ids[0]]["wallet"]), int(before[ids[1]]["wallet"])
        if friendly:
            w1a, w2a = w1b, w2b
        else:
            w1a, w2a = (w1b + want_stake, w2b - want_stake) if win1 else (w1b - want_stake, w2b + want_stake)
        check(sim.by_id[ids[0]]["wallet"] == w1a and sim.by_id[ids[1]]["wallet"] == w2a
              and event["r1"]["wallet_delta"] == w1a - w1b and event["r2"]["wallet_delta"] == w2a - w2b,
              f"stake moves from loser to winner exactly once (or nothing when friendly={friendly}): wallets {w1b}->{w1a} vs {w2b}->{w2a}")
        other_changed = [rid for rid in before if rid not in ids
                         and (int(sim.by_id[rid]["wallet"]) != int(before[rid]["wallet"])
                              or int(sim.by_id[rid]["sc"]) != int(before[rid]["sc"]))]
        check(not other_changed,
              f"only the two racing bots can change wallet/SC: changed={other_changed}")
        sc1b, sc2b = int(before[ids[0]]["sc"]), int(before[ids[1]]["sc"])
        exp_sc = streetcred.sc_deltas(sc1b, sc2b, win1, bet=want_stake, crowd=len(lobby) - 2)
        check(int(event["r1"]["sc_delta"]) == int(exp_sc["player_delta"])
              and int(event["r2"]["sc_delta"]) == int(exp_sc["opponent_delta"])
              and int(event["r1"]["sc_after"]) == int(exp_sc["player_after"])
              and int(event["r2"]["sc_after"]) == int(exp_sc["opponent_after"])
              and sim.by_id[ids[0]]["sc"] == int(exp_sc["player_after"])
              and sim.by_id[ids[1]]["sc"] == int(exp_sc["opponent_after"]),
              f"Street Credit uses the same symmetric rule and crowd {len(lobby) - 2}: {exp_sc}")
        summ1 = sim.summary()
        check(ids[0] in summ1["rivals_lobby_ids"] and ids[1] in summ1["rivals_lobby_ids"]
              and sorted(summ1.get("rivals_racing_ids") or []) == sorted(ids),
              f"both racing bots remain listed in the lobby as racing for this cycle: racing={summ1.get('rivals_racing_ids')}")
        pending_after = sim.upcoming_bot_races(4)
        p_ids = ([int(x["r1"]["id"]) for x in pending_after["races"]]
                 + [int(x["r2"]["id"]) for x in pending_after["races"]])
        check(sorted(pending_after.get("racing_ids") or []) == sorted(ids)
              and len(pending_after.get("races") or []) == 4
              and set(p_ids) <= set(queued4) - set(ids)
              and len(set(p_ids)) == len(p_ids) == 8
              and set(pending_after.get("queued_ids") or []) == set(queued4),
              f"while race #1 is on track its two racers are marked racing and left out of every pending Next Match row; the other 12 queued bots hold 6 bookings (the preview shows 4 races, 8 bots): racing={pending_after.get('racing_ids')} pending={p_ids}")
        tr = event.get("trace") or {}
        r1t, r2t = tr.get("r1") or [], tr.get("r2") or []
        if event["mode"] == "bracket":
            h1 = max(0.0, float(event["r2"]["dial_in"]) - float(event["r1"]["dial_in"]))
            h2 = max(0.0, float(event["r1"]["dial_in"]) - float(event["r2"]["dial_in"]))
        else:
            h1 = h2 = 0.0
        finish1 = economy.BOT_RACE_LIGHT_LEAD_SECONDS + h1 + float(event["r1"]["rt"]) + float(event["r1"]["et"])
        finish2 = economy.BOT_RACE_LIGHT_LEAD_SECONDS + h2 + float(event["r2"]["rt"]) + float(event["r2"]["et"])
        check(event["sample_ms"] == economy.BOT_RACE_SAMPLE_MS
              and abs(event["duration_ms"] / 1000.0 - max(finish1, finish2)) < 0.002
              and len(r1t) == len(r2t) >= 70,
              f"event carries 200 ms spectator traces for both lanes ({len(r1t)} samples, {event['duration_ms']} ms)")
        check(all(b >= a for a, b in zip(r1t, r1t[1:])) and all(b >= a for a, b in zip(r2t, r2t[1:]))
              and max(r1t) >= 1320.0 and max(r2t) >= 1320.0
              and abs(r1t[0] - economy.BOT_RACE_STAGED_DISTANCE) < 1e-6,
              "spectator traces start staged and rise past 1320 ft for both bots")
    check(30.0 <= sim.bot_race_at - clock[0] <= 60.0,
          f"next bot race is scheduled 30-60 s after this one: {sim.bot_race_at - clock[0]}")
    my = sim.bot_race_event(1)
    check(my["seq"] == 1 and my["event"] is None, "after=current sequence returns no repeat event")
    saved = json.loads(save_file.read_text(encoding="utf-8"))
    if event:
        saved_racer = {int(r["id"]): r for r in saved["config"]["racers"]}
        pair = [int(event["r1"]["id"]), int(event["r2"]["id"])]
        check(saved.get("bot_race_seq") == 1
              and all(saved_racer[rid]["wallet"] == sim.by_id[rid]["wallet"]
                      and saved_racer[rid]["sc"] == sim.by_id[rid]["sc"] for rid in pair),
              "bot_race_seq, wallets and SC auto-save after the bot race")

    # Restart auto-load preserves the race counter/wallets/SC and freezes the race clock.
    later = clock[0] + 3600.0
    sim_loaded = playersim.PlayerSim(save_path=save_file, now_fn=lambda: later)
    check(sim_loaded.loaded_from_save and sim_loaded.bot_race_seq == 1
          and 30.0 <= sim_loaded.bot_race_at - later <= 60.0,
          "save reload keeps bot_race_seq and schedules the next live race 30-60 s after startup")
    if event:
        first_preview = preview["races"][0]
        check(int(event["r1"]["id"]) == int(first_preview["r1"]["id"])
              and int(event["r2"]["id"]) == int(first_preview["r2"]["id"])
              and int(event["r1"]["car_id"]) == int(first_preview["r1"]["car_id"])
              and int(event["r2"]["car_id"]) == int(first_preview["r2"]["car_id"])
              and int(event["stake"]) == int(first_preview["stake"])
              and int(event["seq"]) == int(first_preview["seq"]),
              f"upcoming preview's first race matches the race the sim actually ran: {first_preview['seq']} vs {event['seq']}")
        pair = [int(event["r1"]["id"]), int(event["r2"]["id"])]
        check(all(int(sim_loaded.by_id[rid]["wallet"]) == int(sim.by_id[rid]["wallet"])
                  and int(sim_loaded.by_id[rid]["sc"]) == int(sim.by_id[rid]["sc"]) for rid in pair),
              "loaded sim preserves post-race bot wallets and Street Credit")
    check(sim_loaded.tick() is False,
          "offline time does not accrue a bot race after restart")

    # Skip slot when neither side can cover the stake: zero all lobby wallets and
    # rig the first pending booking as a cash race (a friendly booking runs at $0).
    with sim.lock:
        for rid in cycle4_lobby:
            sim.by_id[rid]["wallet"] = 0
        sim.bot_race_at = clock[0] + 1.0
        booked_now = list(sim.rivals_booked)
        check(len(booked_now) >= 1 and sim.rivals_racing,
              f"race #1's two racers are still marked racing and the other free queued bots hold pending bookings: booked={booked_now}")
        if booked_now:
            sim.rivals_booked[0] = {**booked_now[0], "friendly": False, "stake": 100}
    clock[0] += 1.1
    check(sim.tick() is True and sim.bot_race_seq == 2, "due slot increments the race sequence even when skipped")
    skipped = sim.bot_race_event(1)
    check(skipped["seq"] == 2 and skipped["event"] is None
          and all(sim.by_id[rid]["wallet"] == 0 for rid in cycle4_lobby),
          "booked cash race is skipped (no event, no wallet change) when neither side can cover the stake")

    # Fewer than two lobby bots: no race can run (temporarily restrict the Strip set
    # to one bot; a full 16-bot roster always has at least two lobby bots in practice).
    with sim.lock:
        sim.by_id[5006]["wallet"] = 1000   # RevRosa needs to cover the $50 hustler stake
        sim.economy_cycle = 11    # cycle 12: 5006 RevRosa is on Rivals activity
        sim.bot_race_at = clock[0] + 1.0
    saved_strip_ids = economy.STRIP_REGULAR_IDS
    try:
        economy.STRIP_REGULAR_IDS = frozenset({5006})
        check([p["id"] for p in sim.rivals_players()] == [5006],
              f"single-bot lobby rig: {[p['id'] for p in sim.rivals_players()]}")
        clock[0] += 1.1
        check(sim.tick() is True and sim.bot_race_seq == 3 and sim.bot_race_event(2)["event"] is None,
              "slot with fewer than two lobby bots is skipped")
    finally:
        economy.STRIP_REGULAR_IDS = saved_strip_ids

    # --------------------------- cycle boundary: rookies earn in tournaments, then the lobby opens
    clock2 = [3_000_000.0]
    # Parts buying is isolated here (buy_parts=False) so this block checks only payouts,
    # cars, homes and the next-cycle plan; Milestone 24 parts/times have their own suite.
    sim_c = playersim.PlayerSim(save_path=tmp / "playersim_cycle.json", now_fn=lambda: clock2[0], buy_parts=False)
    # Opening cycle: all 39 rookies are at $0, the Rivals lobby is empty, the two whole
    # teams picked for the automatic Team Rivals race are on team_race and the other
    # 29 bots are in Amateur tournaments (pure style roll would have put some in the lobby).
    team1_c = set(int(x) for x in (sim_c.team_race or {}).get("racer_ids") or [])
    tour1_c = {rid for rid in range(5001, 5101) if rid not in team1_c}
    opening = {int(r["id"]): dict(r) for r in sim_c.players()}
    c1_lobby = set(sim_c.rivals_lobby_ids(1))
    raw_roll_c1 = {rid for rid, r in opening.items() if economy.activity_for(r, 1) == "rivals"}
    check(c1_lobby == set() and len(raw_roll_c1) >= 1 and len(team1_c) >= 4
          and all(r["activity"] == ("team_race" if rid in team1_c else "tournament") for rid, r in opening.items())
          and all(r["wallet"] == 0 for r in opening.values())
          and sim_c.summary()["rivals_lobby_ids"] == [] and sim_c.rivals_players() == [],
          f"cycle 1 opening: empty Rivals lobby, {len(team1_c)} team racers on team_race and {len(tour1_c)} rookies in tournaments to earn money (the pure style roll would have put {len(raw_roll_c1)} Strip regular(s) in the lobby)")
    # A bot-race slot that comes due in the opening cycle is skipped at $0: the sequence counts
    # it, but no race, wallet movement or W-L is booked.
    with sim_c.lock:
        sim_c.bot_race_at = clock2[0] - 0.05
    clock2[0] += 0.05
    check(sim_c.tick() is True and sim_c.bot_race_seq == 1 and sim_c.bot_race_event(0)["event"] is None
          and sim_c.ledger["races_total"] == 0 and all(r["wallet"] == 0 for r in sim_c.racers),
          "a due bot-race slot in the all-tournament opening cycle is skipped: no race, no wallet move, no W-L")
    with sim_c.lock:
        sim_c.bot_race_at = clock2[0] + 1_000_000.0   # isolate the cycle boundary from bot races
    w_before = {int(r["id"]): int(r["wallet"]) for r in sim_c.racers}
    base_before = {int(r["id"]): dict(r) for r in sim_c.racers}
    roster_before = list(base_before.values())
    cycle1_res = {rid: economy.cycle_result(base_before[rid], roster_before, 1, sim_c.tournaments)
                  for rid in w_before}

    def after_cycle(wallet: int, owned: int, loc: int, delta: int) -> tuple[int, int, int]:
        """Mock boundary order for these low-payout bots: clamp payout at $0, then Newburge ($500)."""
        w = max(0, wallet + delta)
        if owned == 1 and w >= 4500:
            w -= 4500
            owned = 2
        if loc == 100 and w >= 500:
            w -= 500
            loc = 200
        return w, owned, loc

    clock2[0] += 359.95        # exactly 360 s after sim_c started
    check(sim_c.tick() is True and sim_c.economy_cycle == 1, "first 6-minute cycle completes")
    r1_races = {int(r["id"]): dict(r) for r in sim_c.racers}
    delta1 = {rid: (int(cycle1_res[rid]["prize"]) if rid in tour1_c else 0) for rid in w_before}
    expected1 = {rid: after_cycle(w_before[rid], int(base_before[rid]["cars_owned"]),
                                  int(base_before[rid]["location_id"]), delta1[rid]) for rid in w_before}
    cyc_mismatch = [(rid, int(r1_races[rid]["wallet"]), int(r1_races[rid]["cars_owned"]),
                     int(r1_races[rid]["location_id"]), expected1[rid])
                    for rid in w_before
                    if (int(r1_races[rid]["wallet"]), int(r1_races[rid]["cars_owned"]),
                        int(r1_races[rid]["location_id"])) != expected1[rid]]
    check(not cyc_mismatch,
          f"cycle 1: the {len(tour1_c)} tournament rookies get their simulated bracket payout, team racers stay at $0, then bots with $500+ buy Newburge: {cyc_mismatch[:5]}")
    movers1 = sorted(rid for rid in expected1 if expected1[rid][2] == 200)
    check(len(movers1) >= 1 and all(delta1[rid] >= 500 for rid in movers1)
          and all(int(r1_races[rid]["location_id"]) == 200 for rid in movers1),
          f"rookies who earned $500+ in their first tournament buy Newburge for $500: {[(rid, r1_races[rid]['name'], delta1[rid], r1_races[rid]['wallet']) for rid in movers1]}")
    # A rookie earns a sub-$500 bracket payout (round wins), books it as tournament income
    # and stays in Toreno; the ledger balances for every bot.
    snap_c1 = sim_c.dashboard()
    low_earner = next(rid for rid in sorted(tour1_c) if 0 < delta1[rid] < 500 and r1_races[rid]["location_id"] == 100)
    v5003 = next(v for v in snap_c1["racers"] if v["id"] == low_earner)
    check(0 < delta1[low_earner] < 500 and v5003["wallet"] == delta1[low_earner]
          and v5003["breakdown"].get("tournament", {}).get("total") == delta1[low_earner]
          and v5003["breakdown"].get("tournament", {}).get("count") == 1
          and "location_purchase" not in v5003["breakdown"] and v5003["location_id"] == 100
          and v5003["profit"] == delta1[low_earner] == v5003["ledger_profit"],
          f"rookie {low_earner} earns its first money in a simulated {cycle1_res[low_earner]['name']} bracket ({cycle1_res[low_earner]['rounds_won']} wins, ${delta1[low_earner]}), books it as income and stays in Toreno: wallet={v5003['wallet']} breakdown={v5003['breakdown']}")
    zero_payout = [rid for rid in w_before if delta1[rid] <= 0]
    check(all(r1_races[rid]["wallet"] == 0 and "tournament" not in next(v for v in snap_c1["racers"] if v["id"] == rid)["breakdown"]
              for rid in zero_payout)
          and all(v["profit"] == v["ledger_profit"] for v in snap_c1["racers"])
          and snap_c1["totals"]["homes_bought"] == len(movers1)
          and snap_c1["totals"]["wallet_total"] == sum(v["wallet"] for v in snap_c1["racers"])
          and snap_c1["totals"]["category_totals"].get("location_purchase", 0) == -500 * len(movers1),
          f"cycle 1 ledger: {len(zero_payout)} bots with a zero-prize bracket stay at $0 with nothing booked, {len(movers1)} Newburge moves (-$500 each) are booked, all 100 profit figures balance (earned ${snap_c1['totals']['income_total']})")
    # The cycle-2 plan is decided after the boundary from the new wallets: funded Strip
    # regulars whose cycle-2 roll is rivals enter the lobby; everyone else stays in a tournament.
    after1 = {int(r["id"]): dict(r) for r in sim_c.racers}
    team2_c = set(int(x) for x in (sim_c.team_race or {}).get("racer_ids") or [])
    expected_plan_c2 = economy.plan_activities(list(after1.values()), 2, team_racer_ids=sorted(team2_c),
                                               savings_fn=sim_c._savings_goal_locked)
    expected_c2 = {rid for rid, act in expected_plan_c2.items() if act == "rivals"}
    c2_lobby = set(sim_c.rivals_lobby_ids())
    check(len(expected_c2) >= 1 and len(c2_lobby) <= economy.LOBBY_BOT_LIMIT and len(team2_c) >= 4
          and c2_lobby == expected_c2 and expected_plan_c2 == sim_c.activities
          and c2_lobby.isdisjoint(team2_c) and c2_lobby <= set(economy.STRIP_REGULAR_IDS)
          and sim_c.activity_cycle == 2
          and all(((sim_c.activities[rid] == "rivals") == (rid in c2_lobby))
                  and ((sim_c.activities[rid] == "team_race") == (rid in team2_c))
                  for rid in after1),
          f"after the boundary the saved cycle-2 plan opens the lobby for {len(c2_lobby)} funded Strip regular(s), puts {len(team2_c)} on team_race and keeps the rest in tournaments: lobby={sorted(c2_lobby)} team={sorted(team2_c)}")
    check([p["id"] for p in sim_c.rivals_players()] == [rid for rid in after1 if rid in c2_lobby],
          "after the cycle boundary /rivals/players shows the new cycle-2 head-to-head roster")
    plan_c2 = dict(sim_c.activities)
    w2_before = {rid: int(after1[rid]["wallet"]) for rid in after1}
    roster_after1 = list(after1.values())
    cycle2_res = {rid: (economy.cycle_result(after1[rid], roster_after1, 2, sim_c.tournaments)
                        if plan_c2[rid] == "tournament" else None) for rid in after1}
    clock2[0] += 360.0
    check(sim_c.tick() is True and sim_c.economy_cycle == 2, "second 6-minute cycle completes")
    r2_races = {int(r["id"]): dict(r) for r in sim_c.racers}
    delta2 = {rid: (int(cycle2_res[rid]["prize"]) if cycle2_res[rid] else 0) for rid in after1}
    expected2 = {rid: after_cycle(w2_before[rid], int(after1[rid]["cars_owned"]),
                                  int(after1[rid]["location_id"]), delta2[rid]) for rid in after1}
    mismatch2 = [(rid, int(r2_races[rid]["wallet"]), int(r2_races[rid]["cars_owned"]),
                  int(r2_races[rid]["location_id"]), expected2[rid])
                 for rid in after1
                 if (int(r2_races[rid]["wallet"]), int(r2_races[rid]["cars_owned"]),
                     int(r2_races[rid]["location_id"])) != expected2[rid]]
    check(not mismatch2 and len(c2_lobby) >= 1,
          f"cycle 2: Rivals-activity bots get no tournament payout, tournament-activity bots do (floored at $0), then purchases settle: {mismatch2[:5]}")
    saved_c = json.loads((tmp / "playersim_cycle.json").read_text(encoding="utf-8"))
    check(saved_c.get("economy_cycle") == 2 and saved_c.get("bot_race_seq") == 1
          and saved_c.get("activity", {}).get("cycle") == 3
          and saved_c["activity"].get("bots") == {str(rid): act for rid, act in sorted(sim_c.activities.items())},
          "cycle counter, race sequence and the next-cycle activity plan all auto-save")

    # --------------------------- bot-race hold leases (display pacing)
    # The display of one race is longer than the 30-60 s gap between races, so a viewing
    # client leases a hold on the sim's bot-race clock while it shows the race.
    clockh = [3_000_000.0]
    simh = playersim.PlayerSim(save_path=tmp / "playersim_hold.json", now_fn=lambda: clockh[0])
    with simh.lock:
        for rid in economy.STRIP_REGULAR_IDS:     # test rig: funded Strip regulars
            simh.by_id[rid]["wallet"] = 1000
        simh.economy_cycle = 3     # current cycle 4 rig
        simh.bot_race_at = clockh[0] + 0.5
    simh._plan_activity_locked()
    preview_before = simh.upcoming_bot_races(4)
    check(preview_before["seq"] == 0 and preview_before["races"][0]["seq"] == 1
          and preview_before["races"][0]["r1"]["id"] != preview_before["races"][0]["r2"]["id"],
          f"hold rig: Next Match previews race #1 first: {[(r['seq'], r['r1']['name'], r['r2']['name']) for r in preview_before['races']]}")
    clockh[0] += 1.0               # race #1 is now due
    held = simh.hold_bot_races("viewer-a", 20.0)
    check(held.get("ok") is True and held.get("held") is True and held.get("bot_race_seq") == 0
          and held.get("token") == "viewer-a",
          f"hold_bot_races leases a hold and reports it: {held}")
    wallets_before = {rid: int(simh.by_id[rid]["wallet"]) for rid in cycle4_lobby}
    due_at = simh.bot_race_at
    check(simh.tick() is False and simh.bot_race_seq == 0 and simh.bot_race_event(0)["event"] is None
          and simh.bot_race_at == due_at
          and all(int(simh.by_id[rid]["wallet"]) == wallets_before[rid] for rid in cycle4_lobby),
          "a held sim does not settle a due bot race: sequence, wallets and schedule stay put")
    simh.players()                 # any tick caller (players, upcoming, match...) is held
    simh.upcoming_bot_races(4)
    check(simh.bot_race_seq == 0 and simh.tick() is False,
          "players/upcoming polling while held never settles the race either")
    check(simh.summary()["bot_race_held"] is True and simh.summary()["bot_race_seq"] == 0
          and simh.summary()["next_bot_race_in"] == 0,
          f"health shows bot_race_held with the due race waiting: {simh.summary()['bot_race_held']} next={simh.summary()['next_bot_race_in']}")
    clockh[0] += 10.0
    check(simh.tick() is False and simh.bot_race_seq == 0, "the hold stays in force until released or expired")
    prev_held = simh.upcoming_bot_races(4)
    check([(r["seq"], r["r1"]["id"], r["r2"]["id"]) for r in prev_held["races"]]
          == [(r["seq"], r["r1"]["id"], r["r2"]["id"]) for r in preview_before["races"]] and prev_held["seq"] == 0,
          "Next Match keeps previewing the same waiting race #1 (same pair, same stake) while held")
    # Two viewers: releasing one lease keeps the hold while the other is still live.
    simh.hold_bot_races("viewer-b", 20.0)
    rel_a = simh.hold_bot_races("viewer-a", 0.0)
    check(rel_a.get("held") is True and simh.tick() is False and simh.bot_race_seq == 0,
          f"releasing one of two leases keeps the sim held: {rel_a}")
    rel_b = simh.hold_bot_races("viewer-b", 0.0)
    check(rel_b.get("held") is False and simh.summary(advance=False)["bot_race_held"] is False,
          f"releasing the last lease clears bot_race_held: {rel_b}")
    clockh[0] += 1.0
    release_at = clockh[0]
    ran = simh.tick()
    ev1_resp = simh.bot_race_event(0)
    ev1 = ev1_resp["event"]
    check(ran is True and simh.bot_race_seq == 1 and ev1 is not None and ev1["seq"] == 1
          and ev1["created_at"] == release_at
          and 30.0 <= simh.bot_race_at - release_at <= 60.0
          and (ev1["r1"]["id"], ev1["r2"]["id"]) == (preview_before["races"][0]["r1"]["id"], preview_before["races"][0]["r2"]["id"])
          and ev1["bet"] == preview_before["races"][0]["stake"],
          "after the last release the overdue race #1 settles at once: same pair and stake as previewed, stamped now, next gap 30-60 s")
    # A viewer that crashes mid-display never releases: the lease must expire by itself.
    with simh.lock:
        simh.bot_race_at = clockh[0] + 1.0
    clockh[0] += 2.0
    simh.hold_bot_races("crashed-viewer", 20.0)
    check(simh.tick() is False and simh.bot_race_seq == 1 and simh.summary()["bot_race_held"] is True,
          "an unreleased hold keeps the next due race unsettled")
    clockh[0] += 20.5
    expired_ran = simh.tick()
    check(expired_ran is True and simh.bot_race_seq == 2 and simh.summary()["bot_race_held"] is False,
          "an abandoned hold expires on its own after its 20 s lease, then the due race settles")
    bad_holds: list[tuple[str, float]] = []
    for tok, secs in (("", 5.0), ("x" * 81, 5.0), ("ok", -1.0), ("ok", 301.0), ("ok", float("nan"))):
        try:
            simh.hold_bot_races(tok, secs)
            bad_holds.append((tok[:4], secs))
        except ValueError:
            pass
    check(not bad_holds, f"hold input validation rejects blank/oversized tokens and negative/over-300/NaN seconds: {bad_holds}")
    check(simh.reload().get("ok") is True and simh.summary()["bot_race_held"] is False and simh.bot_race_seq == 0,
          "reload clears holds and bot races")

    # --------------------------------- HTTP /rivals/bot-race endpoint
    srv = playersim.create_server("127.0.0.1", 0)
    srv.sim.save_path = tmp / "playersim_http.json"
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, name="test-botrace-sim", daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    def get_json(path: str):
        try:
            with urllib.request.urlopen(base + path, timeout=3) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    try:
        with srv.sim.lock:                         # test rig: funded Strip regulars
            for rid in economy.STRIP_REGULAR_IDS:
                srv.sim.by_id[rid]["wallet"] = 1000
        srv.sim.economy_cycle = 3
        srv.sim.bot_race_at = time.time() + 3600.0
        srv.sim._plan_activity_locked()
        code, data = get_json("/rivals/bot-race")
        check(code == 200 and data.get("seq") == 0 and data.get("event") is None,
              f"GET /rivals/bot-race without after is a baseline: {data}")
        with srv.sim.lock:
            srv.sim.bot_race_at = time.time() - 0.05
        code, data = get_json("/rivals/bot-race?after=0")
        check(code == 200 and data.get("seq") == 1 and isinstance(data.get("event"), dict)
              and data["event"].get("seq") == 1 and "trace" in data["event"],
              f"GET /rivals/bot-race?after=0 runs/returns bot race #1: {data.get('seq')} {list((data.get('event') or {}).keys())[:8]}")
        code, data = get_json("/rivals/bot-race?after=1")
        check(code == 200 and data.get("seq") == 1 and data.get("event") is None,
              "GET /rivals/bot-race?after=1 returns no repeat")
        code, data = get_json("/rivals/bot-race?after=bogus")
        check(code == 400, f"bad after parameter -> 400: {code}")
        code, data = get_json("/rivals/bot-race?after=-1")
        check(code == 400, f"negative after parameter -> 400: {code}")
        code, data = get_json("/rivals/upcoming?limit=4")
        up_pairs = [(r["r1"]["id"], r["r2"]["id"]) for r in data.get("races", [])]
        up_ids = [rid for pair_ids in up_pairs for rid in pair_ids]
        ev1_http = get_json("/rivals/bot-race?after=0")[1].get("event") or {}
        racing1 = sorted(int(ev1_http[k]["id"]) for k in ("r1", "r2") if k in ev1_http)
        check(code == 200 and data.get("ok") is True and data.get("lobby_ids") == cycle4_lobby
              and data.get("queued_ids") == queued4
              and data.get("spectator_ids") == spectators4
              and sorted(data.get("racing_ids") or []) == racing1 and len(racing1) == 2
              and len(up_pairs) == 4 and len(set(up_ids)) == 8
              and set(up_ids) <= set(data.get("queued_ids") or []) - set(racing1)
              and not (set(up_ids) & set(spectators4))
              and all(r["seq"] > data["seq"] for r in data["races"]),
              f"GET /rivals/upcoming?limit=4 shows 4 booked pending races (8 of the 12 free queued bots) while race #1's pair is still racing (left out, spectators left out): {up_pairs} racing={racing1}")
        code, data = get_json("/rivals/upcoming?limit=0")
        check(code == 400, f"bad upcoming limit -> 400: {code}")
        code, data = get_json("/rivals/upcoming?limit=abc")
        check(code == 400, f"non-numeric upcoming limit -> 400: {code}")
        code, h = get_json("/health")
        check(code == 200 and h.get("racers") == 100 and h.get("tournament_racers") == 31
              and h.get("bot_race_seq") == 1 and 29 <= h.get("next_bot_race_in", -1) <= 61
              and h.get("rivals_lobby_ids") == cycle4_lobby and h.get("bot_race_held") is False,
              f"health reports 100 simulated racers (31 tournament), bot_race_seq, next race timer, lobby roster and no hold: {h}")

        def post_json(path: str, payload):
            body = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(base + path, data=body, method="POST",
                                         headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=3) as r:
                    return r.status, json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))

        # A viewing client leases a hold over HTTP; the due race waits, then settles on release.
        with srv.sim.lock:
            srv.sim.bot_race_at = time.time() - 0.05
        code, data = post_json("/rivals/hold", {"token": "mock-test", "seconds": 30})
        check(code == 200 and data.get("ok") is True and data.get("held") is True
              and data.get("token") == "mock-test" and data.get("bot_race_seq") == 1,
              f"POST /rivals/hold leases a bot-race hold: {code} {data}")
        code, h = get_json("/health")
        check(code == 200 and h.get("bot_race_held") is True and h.get("bot_race_seq") == 1
              and h.get("next_bot_race_in") == 0,
              f"health reports the hold and the waiting due race: held={h.get('bot_race_held')} seq={h.get('bot_race_seq')} next={h.get('next_bot_race_in')}")
        code, data = get_json("/rivals/bot-race?after=1")
        check(code == 200 and data.get("seq") == 1 and data.get("event") is None,
              f"polling the held sim does not settle the due race: seq={data.get('seq')} event={data.get('event')}")
        code, data = post_json("/rivals/hold", {"token": "mock-test", "seconds": 30})
        check(code == 200 and data.get("held") is True, "renewing the same hold token keeps it held")
        code, data = post_json("/rivals/hold", {"token": "mock-test", "seconds": 0})
        check(code == 200 and data.get("ok") is True and data.get("held") is False,
              f"POST /rivals/hold with seconds=0 releases the lease: {data}")
        code, data = get_json("/rivals/bot-race?after=1")
        check(code == 200 and data.get("seq") == 2 and (data.get("event") or {}).get("seq") == 2
              and (data.get("event") or {}).get("created_at", 0) >= time.time() - 3.0,
              f"releasing the hold lets the overdue race #2 settle fresh (not stale) on the next poll: seq={data.get('seq')} created={(data.get('event') or {}).get('created_at')}")
        code, data = get_json("/rivals/bot-race?after=2")
        check(code == 200 and data.get("seq") == 2 and data.get("event") is None,
              "the race shown after the release is delivered exactly once")
        for bad_payload, why in (({"token": 5, "seconds": 5}, "non-string token"),
                                 ({"token": "x", "seconds": "soon"}, "non-numeric seconds"),
                                 ({"token": "", "seconds": 5}, "blank token"),
                                 ({"token": "x", "seconds": -1}, "negative seconds"),
                                 ({"token": "x", "seconds": 301}, "seconds over 300"),
                                 (["token", "x"], "non-object body")):
            code, data = post_json("/rivals/hold", bad_payload)
            check(code == 400 and data.get("ok") is False, f"POST /rivals/hold bad input ({why}) -> 400: {code} {data}")
        code, h = get_json("/health")
        check(code == 200 and h.get("bot_race_held") is False and h.get("bot_race_seq") == 2
              and 29 <= h.get("next_bot_race_in", -1) <= 61,
              f"after release health shows no hold and the next race 30-60 s out: held={h.get('bot_race_held')} seq={h.get('bot_race_seq')} next={h.get('next_bot_race_in')}")

        # One-off bot wallet grant: every bot gets the same amount, auto-saved, nothing else moves.
        wallets_before_grant = {int(r["id"]): int(r["wallet"]) for r in srv.sim.racers}
        sc_before_grant = {int(r["id"]): int(r["sc"]) for r in srv.sim.racers}
        code, data = post_json("/players/grant", {"amount": 1000})
        check(code == 200 and data.get("ok") is True and data.get("amount") == 1000 and data.get("racers") == 100
              and data.get("granted") == 100_000 and data.get("saved") is True
              and data.get("wallet_total") == sum(wallets_before_grant.values()) + 100_000
              and all(int(srv.sim.by_id[rid]["wallet"]) == w + 1000 for rid, w in wallets_before_grant.items())
              and all(int(srv.sim.by_id[rid]["sc"]) == sc_before_grant[rid] for rid in sc_before_grant)
              and srv.sim.bot_race_seq == data.get("bot_race_seq") == 2
              and len(data.get("wallets") or {}) == 100 and data["wallets"]["5006"] == wallets_before_grant[5006] + 1000,
              f"POST /players/grant adds $1,000 to every one of the 100 bot wallets, keeps SC and race sequence, and saves: granted={data.get('granted')} saved={data.get('saved')} seq={data.get('bot_race_seq')}")
        saved_grant = json.loads((tmp / "playersim_http.json").read_text(encoding="utf-8"))
        check(saved_grant.get("bot_race_seq") == 2
              and all(int(r["wallet"]) == wallets_before_grant[int(r["id"])] + 1000 for r in saved_grant["config"]["racers"]),
              "the wallet grant is persisted in the save file (all 100 wallets +$1,000 at the same race sequence)")
        reloaded_grant = playersim.PlayerSim(save_path=tmp / "playersim_http.json")
        check(reloaded_grant.loaded_from_save and reloaded_grant.bot_race_seq == 2
              and all(int(r["wallet"]) == wallets_before_grant[rid] + 1000 for rid, r in ((int(x["id"]), x) for x in reloaded_grant.racers)),
              "reloading the save keeps the granted wallets and the race sequence")
        for bad_payload, why in (({"amount": 0}, "zero"), ({"amount": -5}, "negative"), ({"amount": "lots"}, "text"),
                                 ({"amount": True}, "boolean"), ({"amount": 0.5}, "fraction"),
                                 ({"amount": 1_000_001}, "over the cap"), ({}, "missing amount")):
            code, data = post_json("/players/grant", bad_payload)
            check(code == 400 and data.get("ok") is False, f"POST /players/grant rejects {why}: {code} {data}")
        check(all(int(srv.sim.by_id[rid]["wallet"]) == wallets_before_grant[rid] + 1000 for rid in wallets_before_grant),
              "rejected grant requests never change any wallet")
    finally:
        srv.shutdown()
        srv.server_close()

    # ------------------------------- live spectator message sequence
    # Reuse a real bot-race event and compress all delivery delays for an offline test.
    src = None
    clock3 = [4_000_000.0]
    sim3 = playersim.PlayerSim(save_path=tmp / "playersim_live.json", now_fn=lambda: clock3[0])
    with sim3.lock:
        for rid in economy.STRIP_REGULAR_IDS:     # test rig: funded Strip regulars
            sim3.by_id[rid]["wallet"] = 1000
        sim3.economy_cycle = 3
        sim3.bot_race_at = clock3[0] + 0.5
    sim3._plan_activity_locked()
    clock3[0] += 1.0
    sim3.tick()
    src = sim3.bot_race_event(0)["event"]
    check(src is not None, "test rig produced a bot race event for live-display checks")

    timing_names = ("BOT_RACE_POLL_SECONDS", "BOT_RACE_ROSTER_POLL_SECONDS", "BOT_RACE_QUEUE_POLL_SECONDS",
                    "BOT_RACE_RRA_DELAY_S", "BOT_RACE_INTRO_WAIT_S", "BOT_RACE_PLAYBACK_LEAD_S",
                    "BOT_RACE_LIGHTS_DELAY_S", "BOT_RACE_RESULT_MARGIN_S", "BOT_RACE_RETURN_HOLD_S",
                    "BOT_RACE_FRESH_SECONDS", "BOT_RACE_HOLD_LEASE_S", "BOT_RACE_HOLD_RENEW_S")
    saved_timing = {name: getattr(rivals, name) for name in timing_names}
    try:
        rivals.BOT_RACE_POLL_SECONDS = 0.03
        rivals.BOT_RACE_ROSTER_POLL_SECONDS = 0.05
        rivals.BOT_RACE_QUEUE_POLL_SECONDS = 0.05
        rivals.BOT_RACE_RRA_DELAY_S = 0.02
        rivals.BOT_RACE_INTRO_WAIT_S = 0.02
        rivals.BOT_RACE_PLAYBACK_LEAD_S = 0.04
        rivals.BOT_RACE_LIGHTS_DELAY_S = 0.02
        rivals.BOT_RACE_RESULT_MARGIN_S = 0.02
        rivals.BOT_RACE_RETURN_HOLD_S = 0.02
        rivals.BOT_RACE_FRESH_SECONDS = 5.0

        live_event = copy.deepcopy(src)
        live_event["seq"] = 11
        live_event["created_at"] = time.time()
        live_event["duration_ms"] = 40   # compressed playback for the offline test
        r1, r2 = live_event["r1"], live_event["r2"]

        class FakeSim:
            def __init__(self, event: dict | None) -> None:
                self.seq = 10
                self.event = event
                self.handed = False
                self.calls: list[int | None] = []
                self.players = [
                    {"id": 5001, "name": "TurboTrent", "activity": "rivals"},
                    {"id": 5002, "name": "BlazinBella", "activity": "rivals"},
                    {"id": 5003, "name": "ClutchCody", "activity": "rivals"},
                    {"id": 5004, "name": "NitroNora", "activity": "rivals"},
                    {"id": 5005, "name": "DriftDuke", "activity": "rivals"},
                    {"id": 5006, "name": "RevRosa", "activity": "rivals"},
                    {"id": 5007, "name": "BurnoutBeau", "activity": "rivals"},
                    {"id": 5008, "name": "RedlineRhea", "activity": "rivals"},
                ]
                self.upcoming: list[dict] = []

            def rivals_players(self):
                return [dict(p) for p in self.players]

            def bot_race(self, after=None):
                self.calls.append(after)
                if after is None:
                    return {"ok": True, "seq": self.seq, "event": None}
                if not self.handed and self.event is not None:
                    self.handed = True
                    return {"ok": True, "seq": self.seq + 1, "event": self.event}
                return {"ok": True, "seq": self.seq + 1, "event": None}

            def upcoming_bot_races(self, limit=4):
                return {"ok": True, "seq": self.seq, "races": [dict(r) for r in self.upcoming[:int(limit)]]}

        g = server.GameState()
        fake = FakeSim(live_event)
        g.sim = fake
        g.money, g.points, g.sc = 25000, 100, 1234
        g_before = (g.money, g.points, g.sc, len(g.cars))
        sink: list[list[tuple[str, object]]] = []
        logs: list[str] = []
        c = rivals.RivalsClient(lambda fields: sink.append(list(fields)),
                                lambda *parts: logs.append(" ".join(str(p) for p in parts)),
                                rivals.RivalsService(), watch_bot_races=True)
        c.bind("MOCK-GUID-0001", g)
        c.on_command("JRC", ["JRC", "5", "1", "", "0"])
        check(wait_for(lambda: msg(sink, "RW") is not None, 6.0),
              f"watcher displays a fresh bot race and reaches RW: {logs[-4:]}")
        rra = msg(sink, "RRA")
        if rra is not None:
            ra = ET.fromstring(str(rra["d"])).attrib
            check(ra.get("r1id") == str(r1["id"]) and ra.get("r2id") == str(r2["id"])
                  and ra.get("r1cid") == str(r1["car_id"]) and ra.get("r2cid") == str(r2["car_id"])
                  and ra.get("b1") == (f"{float(r1['dial_in']):.3f}" if live_event.get("mode") == "bracket" else "-1")
                  and ra.get("b2") == (f"{float(r2['dial_in']):.3f}" if live_event.get("mode") == "bracket" else "-1")
                  and ra.get("bt") == str(live_event["bet"])
                  and ra.get("sc1") == str(r1["sc_before"]) and ra.get("sc2") == str(r2["sc_before"]),
                  f"bot race RRA has both bot ids/cars, heads-up dial-ins, stake and pre-race SC: {ra}")
        else:
            check(False, "bot race emitted no RRA")
        ro = msg(sink, "RO")
        check(ro is not None and int(ro.get("t", 0)) >= 33, f"bot race emits RO with an intro time: {ro}")
        is_ = msgs(sink, "I")
        check(len(is_) == 2, f"bot race sends two spectator position batches (one per lane): {len(is_)}")
        r4t = msg(sink, "R4T")
        ac_order = [dict(f).get("ac") for f in sink]
        check(r4t is not None and str(r4t.get("td")) == "0" and "guid" not in r4t
              and msg(sink, "R3") is None
              and ac_order.index("RRA") < ac_order.index("RO") < ac_order.index("R4T") < ac_order.index("RW")
              and max(i for i, a in enumerate(ac_order) if a == "I") < ac_order.index("R4T"),
              f"bot race starts the two-lane spectator tree-light timer (R4T td=0) after the I traces and before RW, without the R3 player timer that raises the progress gauge: {r4t}")
        want_playback = rivals.bot_race_playback_traces(live_event)
        for m in is_:
            node = ET.fromstring(str(m["d"]))
            lane = int(node.attrib.get("r", 0))
            arr = [float(v) for v in node.attrib.get("d", "").split(",") if v]
            want = want_playback[lane]
            check(node.attrib.get("t") == "0" and len(arr) == len(want)
                  and all(abs(a - b) < 0.011 for a, b in zip(arr, want))
                  and arr[0] == 0.0 and arr[-1] > 1320.0,
                  f"bot race I lane {lane} carries the zero-based spectator playback trace with t=0 ({len(arr)} samples, each sample +1.8 ft)")
        rr_m = msgs(sink, "RR")
        rt_m = msgs(sink, "HTRT")
        fin_m = msgs(sink, "RDONE")
        check(len(rr_m) == 1 and str(rr_m[0].get("s")) == "1"
              and ac_order.index("R4T") < ac_order.index("RR") < ac_order.index("RW"),
              f"bot race sends RR s=1 after lights green to hide the spectator cheer/boo buttons: {rr_m}")
        check(len(rt_m) == 2 and sorted((int(m.get("r")), str(m.get("rt"))) for m in rt_m)
              == [(1, f"{float(r1['rt']):.3f}"), (2, f"{float(r2['rt']):.3f}")]
              and ac_order.index("RR") < min(i for i, a in enumerate(ac_order) if a == "HTRT"),
              f"bot race sends each lane's RT at its launch: {rt_m}")
        fin_nodes = {int(ET.fromstring(str(m["d"])).attrib["i"]): ET.fromstring(str(m["d"])).attrib for m in fin_m}
        check(len(fin_m) == 2 and set(fin_nodes) == {int(r1["id"]), int(r2["id"])}
              and fin_nodes[int(r1["id"])]["et"] == f"{float(r1['et']):.3f}"
              and fin_nodes[int(r1["id"])]["ts"] == f"{float(r1['ts']):.2f}"
              and fin_nodes[int(r2["id"])]["et"] == f"{float(r2['et']):.3f}"
              and fin_nodes[int(r2["id"])]["ts"] == f"{float(r2['ts']):.2f}"
              and max(i for i, a in enumerate(ac_order) if a == "HTRT")
              < max(i for i, a in enumerate(ac_order) if a == "RDONE") < ac_order.index("RW"),
              f"bot race sends each lane's ET + trap speed at the line, before RW: {fin_m}")
        rw = msg(sink, "RW")
        if rw is not None:
            ra = ET.fromstring(str(rw["d"])).attrib
            check(ra.get("wid") == str(live_event["winner_id"])
                  and ra.get("r1id") == str(r1["id"]) and ra.get("r2id") == str(r2["id"])
                  and ra.get("rt1") == f"{float(r1['rt']):.3f}" and ra.get("rt2") == f"{float(r2['rt']):.3f}"
                  and ra.get("et1") == f"{float(r1['et']):.3f}" and ra.get("et2") == f"{float(r2['et']):.3f}"
                  and ra.get("c1") == str(int(r1["sc_delta"])) and ra.get("c2") == str(int(r2["sc_delta"]))
                  and ra.get("m1") == str(int(r1["wallet_delta"])) and ra.get("m2") == str(int(r2["wallet_delta"]))
                  and ra.get("h1") == "0" and ra.get("h2") == "0",
                  f"bot race RW carries winner, telemetry, SC and wallet deltas: {ra}")
        check((g.money, g.points, g.sc, len(g.cars)) == g_before,
              "spectating a bot race never changes the human account state")

        # -------- upcoming-races queue, individuals-only users, chat role colours
        def mk_race(seq: int, a: tuple[int, int], b: tuple[int, int]) -> dict:
            return {"seq": seq, "stake": 50,
                    "r1": {"id": a[0], "name": "Racer%d" % a[0], "car_id": a[1]},
                    "r2": {"id": b[0], "name": "Racer%d" % b[0], "car_id": b[1]}}

        pair = lambda rid: (rid, 90000 + rid - 5000)  # noqa: E731
        fakeq = FakeSim(None)
        fakeq.upcoming = [mk_race(21, pair(5001), pair(5002)),
                          mk_race(22, pair(5003), pair(5004)),
                          mk_race(23, pair(5005), pair(5006))]
        sinkq: list[list[tuple[str, object]]] = []
        logq: list[str] = []
        cq = rivals.RivalsClient(lambda fields: sinkq.append(list(fields)),
                                 lambda *parts: logq.append(" ".join(str(p) for p in parts)),
                                 rivals.RivalsService())
        cq.bind("MOCK-GUID-0001", g)
        g.sim = fakeq
        cq.on_command("GR", ["GR"])
        cq.close_timers()
        acsq = [dict(f).get("ac") for f in sinkq]
        check(acsq[:2] == ["LRCU", "LR"] and acsq[2:] == ["RN"] * 3,
              f"GR sends individuals, then RN for each of the 3 upcoming races: {acsq}")
        ux = ET.fromstring(str(next(dict(f) for f in sinkq if dict(f).get("ac") == "LRCU")["d"]))
        check(all(u.attrib.get("ti") == "0" for u in list(ux)) and len(ux) == 9,
              f"Rivals Strip lobby bots have no team (all ti=0, under Individuals): {[u.attrib.get('un') for u in list(ux)]}")
        qnodes = [ET.fromstring(str(dict(f)["d"]))[0] for f in sinkq if dict(f).get("ac") == "RN"]
        qkeys = [(int(n.attrib["id"]), int(n.attrib["i"]), int(n.attrib["icid"]),
                  int(n.attrib["ci"]), int(n.attrib["cicid"])) for n in qnodes]
        check(qkeys == [(21, 5001, 90001, 5002, 90002), (22, 5003, 90003, 5004, 90004),
                        (23, 5005, 90005, 5006, 90006)]
              and [n["key"] for n in cq.queue_sent] == ["90001_90002", "90003_90004", "90005_90006"],
              f"RN queue items carry both bot ids/cars in upcoming order: {qkeys}")
        # Tail append without removals: use the two free bots (5007, 5008) -> RN only.
        sinkq.clear()
        fakeq.upcoming.append(mk_race(24, pair(5007), pair(5008)))
        cq._refresh_upcoming_queue()
        add = ET.fromstring(str(dict(sinkq[0])["d"]))[0] if sinkq else None
        check([dict(f).get("ac") for f in sinkq] == ["RN"] and add is not None and add.attrib.get("id") == "24"
              and [n["seq"] for n in cq.queue_sent] == [21, 22, 23, 24],
              f"a new tail race (free bots 5007/5008) is appended with a single RN: {[dict(f).get('ac') for f in sinkq]}")
        # Remove just the head race -> one RLFT, no re-add and no rebuild.
        sinkq.clear()
        fakeq.upcoming = fakeq.upcoming[1:]
        cq._refresh_upcoming_queue()
        rem = ET.fromstring(str(dict(sinkq[0])["d"])) if sinkq else None
        check([dict(f).get("ac") for f in sinkq] == ["RLFT"] and rem is not None
              and rem.attrib.get("icid") == "90001" and rem.attrib.get("cicid") == "90002"
              and [n["seq"] for n in cq.queue_sent] == [22, 23, 24],
              f"dropping the head race sends one RLFT and keeps the rest in order: {[dict(f).get('ac') for f in sinkq]}")
        # The freed pair can join the tail as a later race (seq 25) with one RN.
        sinkq.clear()
        fakeq.upcoming.append(mk_race(25, pair(5001), pair(5002)))
        cq._refresh_upcoming_queue()
        add = ET.fromstring(str(dict(sinkq[0])["d"]))[0] if sinkq else None
        check([dict(f).get("ac") for f in sinkq] == ["RN"] and add is not None and add.attrib.get("id") == "25"
              and [n["seq"] for n in cq.queue_sent] == [22, 23, 24, 25],
              f"the freed racers queue again at the tail (seq 25) with one RN: {[dict(f).get('ac') for f in sinkq]}")
        # Pending human challenge/race freezes queue updates until it finishes.
        sinkq.clear()
        cq.pending = {"phase": "ro", "finished": False}
        fakeq.upcoming = fakeq.upcoming[1:]
        cq._refresh_upcoming_queue()
        check(sinkq == [] and [n["seq"] for n in cq.queue_sent] == [22, 23, 24, 25],
              "queue updates pause while a human challenge/race is pending")
        cq.pending = None
        cq._refresh_upcoming_queue()
        check([dict(f).get("ac") for f in sinkq] == ["RLFT"]
              and [n["seq"] for n in cq.queue_sent] == [23, 24, 25],
              "queue catches up after the pending human race clears")
        # Mid-queue insertion: [23, 26, 25] replaces [23, 24, 25]; 26 uses freed 5003/5004.
        sinkq.clear()
        fakeq.upcoming = [mk_race(23, pair(5005), pair(5006)), mk_race(26, pair(5003), pair(5004)),
                          mk_race(25, pair(5001), pair(5002))]
        cq._refresh_upcoming_queue()
        acs3 = [dict(f).get("ac") for f in sinkq]
        added_ids = [int(ET.fromstring(str(dict(f)["d"]))[0].attrib["id"])
                     for f in sinkq if dict(f).get("ac") == "RN"]
        check(acs3 == ["RLFT"] * 3 + ["RN"] * 3 and added_ids == [23, 26, 25]
              and [n["seq"] for n in cq.queue_sent] == [23, 26, 25],
              f"mid-queue insertion rebuilds the queue in the new order: {acs3} ids={added_ids}")
        # Defensive check: a later candidate reusing a racer already in a row is dropped.
        sinkq.clear()
        fakeq.upcoming = [mk_race(27, pair(5007), pair(5008)), mk_race(28, pair(5008), pair(5001))]
        cq._refresh_upcoming_queue()
        acs4 = [dict(f).get("ac") for f in sinkq]
        rn_ids4 = [int(ET.fromstring(str(dict(f)["d"]))[0].attrib["id"])
                   for f in sinkq if dict(f).get("ac") == "RN"]
        check(acs4 == ["RLFT"] * 3 + ["RN"] and rn_ids4 == [27] and [n["seq"] for n in cq.queue_sent] == [27],
              f"a candidate reusing a racer from an earlier queued row is not shown: {acs4} RN ids={rn_ids4}")
        # Same pair queued again with a new sequence after its RRA removed the row:
        # re-announce as RLFT(old seq) + RN(new seq) instead of treating the key as shown.
        sinkq.clear()
        fakeq.upcoming = [mk_race(30, pair(5001), pair(5004))]
        cq._refresh_upcoming_queue()
        sinkq.clear()
        fakeq.upcoming = [mk_race(31, pair(5001), pair(5004))]
        cq._refresh_upcoming_queue()
        acs_same = [dict(f).get("ac") for f in sinkq]
        re_added = [int(ET.fromstring(str(dict(f)["d"]))[0].attrib["id"])
                    for f in sinkq if dict(f).get("ac") == "RN"]
        check(acs_same == ["RLFT", "RN"] and re_added == [31]
              and [n["seq"] for n in cq.queue_sent] == [31],
              f"a repeated pair with a new race seq is re-announced after its removed row: {acs_same} ids={re_added}")
        # Role colours: players black (.e5), members green (.e6), admins red (.e7).
        sinkq.clear()
        cq.send_gc("TurboTrent", "player line")
        cq.send_gc("ClubMember", "member line", role="member")
        cq.send_gc("Rivals Strip", "admin line", role="admin")
        gcmsgs = [{str(k): v for k, v in f} for f in sinkq if dict(f).get("ac") == "GC"]
        check([str(m["c"]) for m in gcmsgs] == ["5", "6", "7"]
              and [f'<b><font color="{col}">{name}</font></b><font color="{col}">' in str(m["u"])
                   for name, col, m in zip(("TurboTrent", "ClubMember", "Rivals Strip"),
                                           ("#000000", "#008000", "#C00000"), gcmsgs)]
              == [True, True, True]
              and [str(m["m"]) for m in gcmsgs] == ["player line</font>", "member line</font>", "admin line</font>"],
              f"chat role colours: player black (#000000, c=5), member green (#008000, c=6), admin red (#C00000, c=7): {[(m['c'], m['u']) for m in gcmsgs]}")
        css = (ROOT / "mock" / "gameStyles.css").read_text(encoding="utf-8")
        check(".e5 { color: #000000; }" in css and ".e6 { color: #008000; }" in css
              and ".e7 { color: #C00000; }" in css and ".eb { font-weight: bold; }" in css,
              "mock gameStyles.css defines black player, green member and red admin chat text")
        fakeq.players[1]["role"] = "member"
        fakeq.players[2]["admin"] = True
        ux2 = {u.attrib["i"]: u.attrib for u in ET.fromstring(cq.users_xml(cq.service.room(1)))}
        check(ux2["5002"]["ms"] == "1" and ux2["5003"]["ms"] == "2" and ux2["5001"]["ms"] == "0"
              and all(u.get("ti") == "0" for u in ux2.values()),
              f"user-list roles map to member status 1 / admin 2 (players 0), still individuals: {[(k, v['ms'], v['ti']) for k, v in ux2.items()]}")
        g.member = True
        check(rivals.state_chat_role(g) == "member", "human account membership maps to the member chat colour")
        g.member = False
        cq.close()

        # Wrong/stale/busy events are skipped without taking over the client.
        c.close()
        sink2: list[list[tuple[str, object]]] = []
        logs2: list[str] = []
        c2 = rivals.RivalsClient(lambda fields: sink2.append(list(fields)),
                                 lambda *parts: logs2.append(" ".join(str(p) for p in parts)),
                                 rivals.RivalsService())
        c2.bind("MOCK-GUID-0001", g)
        c2.on_command("JRC", ["JRC", "5", "1", "", "0"])
        stale = copy.deepcopy(live_event)
        stale["seq"] = 12
        stale["created_at"] = time.time() - 60.0
        c2._maybe_show_bot_race(stale)
        check(msg(sink2, "RRA") is None and any("stale" in line for line in logs2),
              "stale bot race event is skipped and logged")
        c2.pending = {"phase": "ro", "finished": False}
        outcome = c2._maybe_show_bot_race(live_event)
        check(outcome == "deferred" and msg(sink2, "RRA") is None
              and any("deferred until the human challenge/race finishes" in line for line in logs2)
              and c2.bot_deferred_event is not None and int(c2.bot_deferred_event.get("seq", 0)) == live_event["seq"],
              f"a bot race settled just before a human challenge/race is deferred instead of dropped: {outcome} {logs2[-2:]}")
        c2.pending = None
        late = copy.deepcopy(live_event)
        late["created_at"] = time.time() - 60.0   # waited through a long human race
        outcome = c2._maybe_show_bot_race(late)
        check(outcome == "shown" and wait_for(lambda: msg(sink2, "RRA") is not None, 2.0)
              and c2.bot_deferred_event is None
              and any("showing deferred race after the human race" in line for line in logs2),
              f"the deferred race is shown right after the human race ends, even though it is older than the freshness window: {outcome} {logs2[-2:]}")
        c2.close()

        # -------- display hold end to end: a race made due during the display waits
        # for the winner screen instead of settling unseen; every settled race is shown.
        rivals.BOT_RACE_POLL_SECONDS = 0.02
        rivals.BOT_RACE_ROSTER_POLL_SECONDS = 0.05
        rivals.BOT_RACE_QUEUE_POLL_SECONDS = 0.05
        rivals.BOT_RACE_RRA_DELAY_S = 0.02
        rivals.BOT_RACE_INTRO_WAIT_S = 0.02
        rivals.BOT_RACE_PLAYBACK_LEAD_S = 0.04
        rivals.BOT_RACE_LIGHTS_DELAY_S = 0.02
        rivals.BOT_RACE_RESULT_MARGIN_S = 0.02
        rivals.BOT_RACE_RETURN_HOLD_S = 0.35   # slow winner screen so the next race comes due "mid-display"
        rivals.BOT_RACE_FRESH_SECONDS = 5.0
        rivals.BOT_RACE_HOLD_LEASE_S = 5.0
        rivals.BOT_RACE_HOLD_RENEW_S = 0.05

        simh2 = playersim.PlayerSim(save_path=tmp / "playersim_watch_hold.json")  # real clock
        with simh2.lock:
            for rid in economy.STRIP_REGULAR_IDS:     # test rig: funded Strip regulars
                simh2.by_id[rid]["wallet"] = 1000
            simh2.economy_cycle = 3     # current cycle 4 rig
            simh2.bot_race_at = time.time() + 3600.0   # no race before the watcher baseline
        simh2._plan_activity_locked()

        class LiveSimAdapter:
            """RivalsClient-facing names over a real PlayerSim (as the mock's HTTP client is)."""

            def __init__(self, sim: playersim.PlayerSim) -> None:
                self.sim = sim
                self.hold_calls: list[tuple[str, float]] = []

            def rivals_players(self):
                return self.sim.rivals_players()

            def bot_race(self, after=None):
                resp = self.sim.bot_race_event(after)
                ev = resp.get("event") if isinstance(resp, dict) else None
                if isinstance(ev, dict):
                    # Compressed playback for the offline test; the sim's event is untouched.
                    resp = dict(resp)
                    shown = dict(ev)
                    shown["duration_ms"] = 60
                    resp["event"] = shown
                return resp

            def hold_bot_races(self, token, seconds=0.0):
                self.hold_calls.append((str(token), float(seconds)))
                return self.sim.hold_bot_races(token, seconds)

            def upcoming_bot_races(self, limit=4):
                return self.sim.upcoming_bot_races(limit)

        adapter = LiveSimAdapter(simh2)
        g.sim = adapter
        sinkh: list[list[tuple[str, object]]] = []
        logsh: list[str] = []
        ch = rivals.RivalsClient(lambda fields: sinkh.append(list(fields)),
                                 lambda *parts: logsh.append(" ".join(str(p) for p in parts)),
                                 rivals.RivalsService(), watch_bot_races=True)
        ch.bind("MOCK-GUID-0001", g)
        ch.on_command("JRC", ["JRC", "5", "1", "", "0"])
        check(wait_for(lambda: ch.bot_last_seq is not None, 2.0) and simh2.bot_race_seq == 0,
              f"joining Rivals starts the watcher baseline without settling a race: last_seq={ch.bot_last_seq} seq={simh2.bot_race_seq}")
        with simh2.lock:
            simh2.bot_race_at = time.time() - 0.05    # race #1 is due
        check(wait_for(lambda: msg(sinkh, "RRA") is not None, 3.0),
              f"the watcher displays due race #1: {logsh[-4:]}")
        first_rra = dict(msg(sinkh, "RRA") or {})
        check(wait_for(lambda: simh2.summary()["bot_race_held"] is True, 2.0),
              f"displaying race #1 leases a bot-race hold on the sim: held={simh2.summary()['bot_race_held']} calls={adapter.hold_calls[-3:]} logs={logsh[-3:]}")
        check(any("bot-race hold -> on" in line for line in logsh),
              f"mock logs the hold turning on: {logsh[-3:]}")
        # The next race comes due while race #1 is still on screen. Every tick caller must
        # leave it waiting: sequence unchanged, no new wallets, no event.
        with simh2.lock:
            simh2.bot_race_at = time.time() - 0.05
        first_ids = (int(ET.fromstring(str(first_rra["d"])).attrib["r1id"]),
                     int(ET.fromstring(str(first_rra["d"])).attrib["r2id"]))
        wallets_mid = {rid: int(simh2.by_id[rid]["wallet"]) for rid in cycle4_lobby}
        sc_mid = {rid: int(simh2.by_id[rid]["sc"]) for rid in cycle4_lobby}
        held_probe = [simh2.tick(), simh2.summary()["bot_race_seq"], simh2.upcoming_bot_races(4)["seq"]]
        check(held_probe == [False, 1, 1],
              f"a race due during the display stays unsettled while the hold is live: {held_probe}")
        check(simh2.summary()["bot_race_held"] is True and simh2.bot_race_seq == 1
              and len(simh2.bot_races) == 1
              and {rid: int(simh2.by_id[rid]["wallet"]) for rid in cycle4_lobby} == wallets_mid
              and {rid: int(simh2.by_id[rid]["sc"]) for rid in cycle4_lobby} == sc_mid,
              "no hidden race settled during display: wallets, SC and the event list are unchanged")
        # The watcher is still displaying (winner hold); let it finish and release.
        check(wait_for(lambda: len(msgs(sinkh, "RRA")) >= 2, 4.0),
              f"the race that came due mid-display is shown by itself right after the release: RRAs={len(msgs(sinkh, 'RRA'))} logs={logsh[-6:]}")
        second_rra = ET.fromstring(str(dict(msgs(sinkh, "RRA")[1])["d"])).attrib
        evs = list(simh2.bot_races)
        check(len(evs) == 2 and [int(e["seq"]) for e in evs] == [1, 2] and simh2.bot_race_seq == 2
              and first_ids == (int(evs[0]["r1"]["id"]), int(evs[0]["r2"]["id"]))
              and (int(second_rra["r1id"]), int(second_rra["r2id"])) == (int(evs[1]["r1"]["id"]), int(evs[1]["r2"]["id"]))
              and abs(float(evs[1]["created_at"]) - time.time()) < 3.0,
              f"both settled races (#1, #2) were displayed in order and race #2 is fresh, not a stale leftover: ids={first_ids} second=({second_rra['r1id']},{second_rra['r2id']}) seqs={[int(e['seq']) for e in evs]}")
        check(not any("skipped (stale" in line for line in logsh)
              and sum("bot race #1 -> RRA" in line for line in logsh) == 1
              and sum("bot race #2 -> RRA" in line for line in logsh) == 1,
              f"neither race was skipped as stale and each RRA went out once: stale={[l for l in logsh if 'stale' in l]} rra={[l for l in logsh if ' -> RRA ' in l]}")
        check(wait_for(lambda: any("bot-race hold -> off" in line for line in logsh), 2.0)
              and simh2.summary()["bot_race_held"] is False,
              f"the hold is released once the display ends: {logsh[-3:]}")
        check(g.money == 25000 and g.points == 100 and g.sc == 1234 and (g.money, g.points, g.sc, len(g.cars)) == g_before,
              "holding and spectating bot races never changes the human account")
        # Leaving the room releases the hold immediately.
        ch.close()
        check(wait_for(lambda: simh2.summary()["bot_race_held"] is False, 2.0),
              f"closing the client releases its bot-race hold: {simh2.summary()['bot_race_held']}")
    finally:
        for name, value in saved_timing.items():
            setattr(rivals, name, value)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ======================= Milestone 32: always-on in-game Rivals race director
tmp2 = Path(tempfile.mkdtemp(prefix="nitto_director_"))
timing_d = ("BOT_RACE_DIRECTOR_POLL_S", "BOT_RACE_RRA_DELAY_S", "BOT_RACE_INTRO_WAIT_S",
            "BOT_RACE_PLAYBACK_LEAD_S", "BOT_RACE_LIGHTS_DELAY_S", "BOT_RACE_RESULT_MARGIN_S",
            "BOT_RACE_RETURN_HOLD_S", "BOT_RACE_HOLD_LEASE_S", "BOT_RACE_HOLD_RENEW_S",
            "BOT_RACE_UNSPECTATED_MARGIN_S")
saved_timing2 = {name: getattr(rivals, name) for name in timing_d}
director_d = None
try:
    rivals.BOT_RACE_DIRECTOR_POLL_S = 0.03
    rivals.BOT_RACE_RRA_DELAY_S = 0.02
    rivals.BOT_RACE_INTRO_WAIT_S = 0.02
    rivals.BOT_RACE_PLAYBACK_LEAD_S = 0.04
    rivals.BOT_RACE_LIGHTS_DELAY_S = 0.02
    rivals.BOT_RACE_RESULT_MARGIN_S = 0.02
    rivals.BOT_RACE_RETURN_HOLD_S = 0.02
    rivals.BOT_RACE_HOLD_LEASE_S = 2.0
    rivals.BOT_RACE_UNSPECTATED_MARGIN_S = 0.02

    clock_d = [5_000_000.0]
    simd = playersim.PlayerSim(save_path=tmp2 / "playersim_dir.json", now_fn=lambda: clock_d[0])
    with simd.lock:
        for rid in economy.STRIP_REGULAR_IDS:
            simd.by_id[rid]["wallet"] = 1000
        simd.economy_cycle = 3      # cycle 4 rig
        simd.bot_race_at = clock_d[0] + 0.5
    simd._plan_activity_locked()

    class AdapterD:
        def __init__(self, s):
            self.s = s
            self.hold_calls: list[tuple[str, float]] = []

        def players(self):
            return self.s.players()

        def rivals_players(self):
            return self.s.rivals_players()

        def bot_race(self, after=None):
            resp = self.s.bot_race_event(after)
            # Keep the first two unspectated test races short even if the director
            # polls before the test has a chance to mutate the event dict.
            if isinstance(resp, dict):
                out = dict(resp)
                ev = out.get("event")
                if isinstance(ev, dict) and int(ev.get("seq", 0) or 0) <= 2:
                    ev = dict(ev)
                    ev["duration_ms"] = 30
                    out["event"] = ev
                evs = out.get("events")
                if isinstance(evs, list):
                    out["events"] = [
                        dict({**item, "duration_ms": 30})
                        if isinstance(item, dict) and int(item.get("seq", 0) or 0) <= 2
                        else item for item in evs
                    ]
                return out
            return resp

        def hold_bot_races(self, token, seconds=0.0):
            self.hold_calls.append((str(token), float(seconds)))
            return self.s.hold_bot_races(token, seconds)

        def upcoming_bot_races(self, limit=4):
            return self.s.upcoming_bot_races(limit)

    adapter_d = AdapterD(simd)
    logs_d: list[str] = []
    svc = rivals.RivalsService()
    director_d = svc.attach_director(lambda: adapter_d, lambda *parts: logs_d.append(" ".join(str(p) for p in parts)))
    check(wait_for(lambda: director_d.last_seq == 0, 2.0) and director_d.is_running()
          and svc.room_clients(svc.room(1)) == [],
          f"director attaches and runs with zero clients/spectators in Rivals Strip: seq={director_d.last_seq} logs={logs_d[-2:]}")

    # Two real bot races settle while nobody is in Rivals Strip.
    for _ in range(2):
        clock_d[0] += 10.0
        simd.bot_race_at = clock_d[0] - 0.1
        simd.tick()
    events_d = simd.bot_race_event(0)["events"]
    check(len(events_d) == 2 and [int(e["seq"]) for e in events_d] == [1, 2],
          f"rig settled two bot races with no client attached: {[int(e['seq']) for e in events_d]}")
    for ev in events_d:
        ev["duration_ms"] = 30        # compressed in-game race duration for the offline test
    check(wait_for(lambda: len(svc.race_log_snapshot()) >= 2, 6.0),
          f"director hosts both races in-game even with no spectator: log={len(svc.race_log_snapshot())} logs={logs_d[-6:]}")
    log_d = svc.race_log_snapshot()
    check(len(log_d) == 2 and [int(r["seq"]) for r in log_d] == [1, 2]
          and all(r["status"] == "finished" and r["room"] == "Rivals Strip" and r["room_id"] == 1
                  and r["spectated"] is False and r["viewers"] == 0 and r["finished_at"] >= r["started_at"]
                  and r["actual_duration_s"] is not None and r["r1"]["name"] and r["r2"]["name"]
                  and int(r["winner_id"]) in (int(r["r1"]["id"]), int(r["r2"]["id"]))
                  for r in log_d),
          f"unspectated races still run as finished in-game Rivals Strip sessions in the game race log: {log_d}")
    results_d = svc.room_results_snapshot()
    check(len(results_d) == 2 and all(line.startswith("Race #") and " beat " in line
                                       and (" for $" in line or "in a $" in line or "bracket race" in line or "friendly race" in line)
                                       for line in results_d)
          and "Race #1:" in results_d[0] and "Race #2:" in results_d[1],
          f"finished races are kept as in-game room result lines: {results_d}")
    check(not any(tok == rivals.BOT_RACE_DIRECTOR_HOLD_TOKEN and sec > 0 for tok, sec in adapter_d.hold_calls)
          and simd.summary()["bot_race_held"] is False
          and not any(" -> RRA " in line for line in logs_d),
          f"unspectated races need no sim hold lease and send no spectator messages: holds={adapter_d.hold_calls}")
    check(any("unspectated start" in line for line in logs_d) and any("unspectated finish" in line for line in logs_d),
          f"director logs the unspectated in-game race start and finish: {logs_d[-4:]}")
    summ = director_d.summary()
    check(summ["hosted"] >= 2 and summ["queued"] == 0 and summ["current"] is None
          and summ["race_log_entries"] == 2 and len(summ["room_results"]) == 2,
          f"director summary reports hosted races, empty queue and the game race log: {summ}")

    # A client entering later sees those in-game results in the Rivals Strip chat.
    g_d = server.GameState()
    g_d.sim = adapter_d
    g_d.money, g_d.points, g_d.sc = 25000, 100, 1234
    gd_before = (g_d.money, g_d.points, g_d.sc, len(g_d.cars))
    sink_b: list[list[tuple[str, object]]] = []
    logs_b: list[str] = []
    cb = rivals.RivalsClient(lambda fields: sink_b.append(list(fields)),
                             lambda *parts: logs_b.append(" ".join(str(p) for p in parts)), svc, watch_bot_races=True)
    cb.bind("MOCK-GUID-BACKLOG", g_d)
    cb.on_command("JRC", ["JRC", "5", "1", "", "0"])
    cb.on_command("GR", ["GR"])
    check(wait_for(lambda: sum(1 for m in msgs(sink_b, "GC")
                               if "Race #" in str(m.get("m", "")) or "Race #" in str(m.get("u", ""))) >= 2, 1.5),
          f"joining Rivals Strip shows the recent in-game race results that happened while away: {logs_b[-3:]}")
    chat_backlog = [m for m in msgs(sink_b, "GC") if "Race #" in str(m.get("m", "")) or "Race #" in str(m.get("u", ""))]
    check(len(chat_backlog) >= 2 and all(str(m.get("c", "")) == "7" for m in chat_backlog[:2])
          and any("Race #1:" in str(m.get("m", "")) or "Race #1:" in str(m.get("u", "")) for m in chat_backlog)
          and any("Race #2:" in str(m.get("m", "")) or "Race #2:" in str(m.get("u", "")) for m in chat_backlog),
          f"backlog result lines are admin-coloured room chat messages: {chat_backlog[:2]}")
    check(msgs(sink_b, "RRA") == [] and (g_d.money, g_d.points, g_d.sc, len(g_d.cars)) == gd_before,
          "joining to read past results sends no fake replay and leaves the human account untouched")
    cb.close()
    check(wait_for(lambda: svc.room_clients(svc.room(1)) == [], 1.0), "test backlog client leaves room 1 cleanly")

    # Now a spectator sits in room 1: the same director hosts the next race with the
    # stock RRA -> RO -> I x2 -> R4T -> RW sequence, takes/releases its hold and records it.
    sink_s: list[list[tuple[str, object]]] = []
    logs_s: list[str] = []
    cs = rivals.RivalsClient(lambda fields: sink_s.append(list(fields)),
                             lambda *parts: logs_s.append(" ".join(str(p) for p in parts)), svc, watch_bot_races=True)
    cs.bind("MOCK-GUID-SPEC", g_d)
    cs.on_command("JRC", ["JRC", "5", "1", "", "0"])
    cs.on_command("GR", ["GR"])
    clock_d[0] += 10.0
    simd.bot_race_at = clock_d[0] - 0.1
    simd.tick()
    ev3 = (simd.bot_race_event(2).get("events") or [None])[0]
    check(ev3 is not None and int(ev3["seq"]) == 3, "spectated rig settled bot race #3")
    ev3["duration_ms"] = 40
    check(wait_for(lambda: cs.bot_race_busy(), 1.5) or msg(sink_s, "RRA") is not None,
          f"director marks the room busy while it spectates race #3: {logs_s[-3:]}")
    check(wait_for(lambda: msg(sink_s, "RW") is not None and len(svc.race_log_snapshot()) >= 3, 6.0),
          f"director broadcasts race #3 to the spectator and records it: {logs_s[-6:]}")
    check(len(msgs(sink_s, "RRA")) == 1 and msg(sink_s, "RO") is not None and len(msgs(sink_s, "I")) == 2
          and msg(sink_s, "R4T") is not None and str(msg(sink_s, "R4T").get("td")) == "0"
          and msg(sink_s, "R3") is None and msg(sink_s, "RW") is not None,
          f"spectated race uses the spectator RRA/RO/I x2/R4T/RW sequence exactly once (no R3 gauge-raising player timer): {logs_s[-6:]}")
    order_s = [dict(f).get("ac") for f in sink_s]
    check(order_s.index("RRA") < order_s.index("RO") < order_s.index("R4T") < order_s.index("RW"),
          f"spectated race messages arrive in stock order: {order_s}")
    rec3 = svc.race_log_snapshot()[-1]
    check(int(rec3["seq"]) == 3 and rec3["spectated"] is True and rec3["viewers"] == 1 and rec3["status"] == "finished",
          f"spectated race #3 recorded with one viewer in the same game race log: {rec3}")
    check(any(tok == rivals.BOT_RACE_DIRECTOR_HOLD_TOKEN and sec > 0 for tok, sec in adapter_d.hold_calls)
          and ("rivals-director" == adapter_d.hold_calls[-1][0] and adapter_d.hold_calls[-1][1] == 0.0)
          and wait_for(lambda: simd.summary()["bot_race_held"] is False, 2.0),
          f"director leases and releases its own sim hold for the spectated race: calls={adapter_d.hold_calls[-4:]} held={simd.summary()['bot_race_held']}")
    check(any("host race #3 -> RW" in line for line in logs_d) and sum("bot race #3 -> RRA" in line for line in logs_s) == 0
          and (g_d.money, g_d.points, g_d.sc, len(g_d.cars)) == gd_before,
          f"race #3 was hosted once by the always-on director, not by the client watcher; human account untouched: {logs_d[-4:]}")
    cs.close()

    # --- Milestone 33: joining room 1 while a race is live shows the current race ---
    saved_return_hold = rivals.BOT_RACE_RETURN_HOLD_S
    rivals.BOT_RACE_RETURN_HOLD_S = 0.5
    late_clients: list = []
    try:
        clock_d[0] += 10.0
        simd.bot_race_at = clock_d[0] - 0.1
        simd.tick()
        ev4 = (simd.bot_race_event(3).get("events") or [None])[0]
        check(ev4 is not None and int(ev4["seq"]) == 4, "mid-race rig settled bot race #4")
        ev4["duration_ms"] = 400
        check(wait_for(lambda: (director_d.summary().get("current") or {}).get("seq") == 4, 1.5),
              f"director started race #4 without any viewer: {director_d.summary()}")

        # Two clients enter Rivals Strip room 1 while race #4 is still running.
        sink_j: list[list[tuple[str, object]]] = []
        logs_j: list[str] = []
        cj = rivals.RivalsClient(lambda fields: sink_j.append(list(fields)),
                                 lambda *parts: logs_j.append(" ".join(str(p) for p in parts)), svc, watch_bot_races=True)
        late_clients.append(cj)
        cj.bind("MOCK-GUID-JOIN1", g_d)
        cj.on_command("JRC", ["JRC", "5", "1", "", "0"])
        cj.on_command("GR", ["GR"])
        check(wait_for(lambda: msg(sink_j, "RRA") is not None, 1.5),
              f"joining room 1 mid-race sends the current race's RRA to the newcomer: {logs_j[-3:]} logs={logs_d[-4:]}")
        rra_j = msg(sink_j, "RRA")
        rra_j_el = ET.fromstring(str(rra_j["d"])) if rra_j else None
        check(rra_j_el is not None and int(rra_j_el.attrib["r1id"]) == int(ev4["r1"]["id"])
              and int(rra_j_el.attrib["r2id"]) == int(ev4["r2"]["id"]),
              f"the newcomer is attached to race #4, the race that was running, not a later one: {logs_d[-4:]}")

        sink_j2: list[list[tuple[str, object]]] = []
        logs_j2: list[str] = []
        cj2 = rivals.RivalsClient(lambda fields: sink_j2.append(list(fields)),
                                  lambda *parts: logs_j2.append(" ".join(str(p) for p in parts)), svc, watch_bot_races=True)
        late_clients.append(cj2)
        cj2.bind("MOCK-GUID-JOIN2", g_d)
        cj2.on_command("JRC", ["JRC", "5", "1", "", "0"])
        cj2.on_command("GR", ["GR"])
        check(wait_for(lambda: msg(sink_j2, "RRA") is not None, 1.5),
              f"a second mid-race newcomer also gets the current race #4: {logs_j2[-3:]}")
        rra_j2 = msg(sink_j2, "RRA")
        rra_j2_el = ET.fromstring(str(rra_j2["d"])) if rra_j2 else None
        check(rra_j2_el is not None and int(rra_j2_el.attrib["r1id"]) == int(ev4["r1"]["id"])
              and int(rra_j2_el.attrib["r2id"]) == int(ev4["r2"]["id"]),
              f"second newcomer is attached to the same race #4: {logs_d[-4:]}")

        live_now = director_d.summary()
        check(live_now["spectating"] is True and live_now["mid_race_joiners"] >= 2
              and (live_now.get("current") or {}).get("spectated") is True
              and (live_now.get("current") or {}).get("joined_mid_race") is True,
              f"the running race now counts as an in-game spectated race with mid-race viewers: {live_now}")
        check(any("#4 mid-race join:" in line for line in logs_d),
              f"mid-race join is logged as showing the current race: {logs_d[-6:]}")

        # Wait for both catch-up viewers to get the full stock race sequence and result.
        check(wait_for(lambda: msg(sink_j, "RW") is not None and msg(sink_j2, "RW") is not None, 6.0),
              f"both mid-race viewers receive the race result for the current race #4: logs1={logs_j[-4:]} logs2={logs_j2[-4:]}")
        t_j_rw = time.time()
        for label, sink in (("first", sink_j), ("second", sink_j2)):
            order = [dict(f).get("ac") for f in sink]
            check(order.count("RRA") == 1 and order.count("RO") == 1 and order.count("I") == 2
                  and order.count("R4T") == 1 and order.count("R3") == 0 and order.count("RW") == 1,
                  f"{label} mid-race viewer gets exactly one spectator RRA/RO/I x2/R4T/RW sequence (no R3 gauge-raising player timer): {order}")
            check(order.index("RRA") < order.index("RO") < order.index("R4T") < order.index("RW"),
                  f"{label} mid-race viewer sequence arrives in stock order: {order}")
            r4tj = msg(sink, "R4T")
            check(r4tj is not None and str(r4tj.get("td")) == "0" and "guid" not in r4tj,
                  f"{label} mid-race viewer gets the spectator-only tree lights (R4T td=0, no guid): {r4tj}")
            rwj = msg(sink, "RW")
            rwj_el = ET.fromstring(str(rwj["d"])) if rwj else None
            check(rwj_el is not None and int(rwj_el.attrib["wid"]) == int(ev4["winner_id"]),
                  f"{label} mid-race viewer gets race #4's result data: {rwj}")
        check(sum("bot race #4 -> RRA" in line for line in logs_j + logs_j2) == 0
              and any("#4 mid-race join:" in line for line in logs_d),
              f"the director hosts race #4 for the newcomers, not the clients' own watchers: {logs_j[-2:]}")

        # A client entering after the result (RW) went out waits for the next race.
        sink_j3: list[list[tuple[str, object]]] = []
        cj3 = rivals.RivalsClient(lambda fields: sink_j3.append(list(fields)), lambda *parts: None,
                                  svc, watch_bot_races=True)
        late_clients.append(cj3)
        cj3.bind("MOCK-GUID-JOIN3", g_d)
        cj3.on_command("JRC", ["JRC", "5", "1", "", "0"])
        cj3.on_command("GR", ["GR"])
        time.sleep(0.2)
        rra3 = msg(sink_j3, "RRA")
        check(rra3 is None and msg(sink_j3, "R4T") is None and msg(sink_j3, "R3") is None,
              f"a client entering after the result was shown is not given a replay of the finished race: {[dict(f).get('ac') for f in sink_j3]}")

        check(wait_for(lambda: len(svc.race_log_snapshot()) >= 4, 6.0),
              f"race #4 is recorded after its mid-race viewers finish watching: log={len(svc.race_log_snapshot())} logs={logs_d[-5:]}")
        rec4 = svc.race_log_snapshot()[3]
        check(int(rec4["seq"]) == 4 and rec4["status"] == "finished" and rec4["spectated"] is True
              and rec4["viewers"] == 2 and rec4["joined_mid_race"] is True
              and int(rec4["winner_id"]) == int(ev4["winner_id"])
              and rec4["finished_at"] >= t_j_rw - 0.02 and rec4["actual_duration_s"] >= 0.9,
              f"race #4 recorded as one in-game race with two mid-race viewers, finished only after they watched it: {rec4}")
        check(any(line.startswith("Race #4:") and rec4["winner_name"] in line and rec4["loser_name"] in line
                  for line in svc.room_results_snapshot()),
              f"race #4's result line is in the Rivals Strip room results backlog: {svc.room_results_snapshot()}")
        check(any("unspectated window ended" in line and "#4" in line for line in logs_d)
              and any("joiner" in line and "RRA" in line and "#4" in line for line in logs_d)
              and any("joiner" in line and "RW" in line and "#4" in line for line in logs_d)
              and any("joiner" in line and "catch-up display done" in line for line in logs_d),
              f"mock log records the live race, each mid-race join and the catch-up playback: {logs_d[-8:]}")
        check(any(tok == rivals.BOT_RACE_DIRECTOR_HOLD_TOKEN and sec > 0 for tok, sec in adapter_d.hold_calls)
              and wait_for(lambda: simd.summary()["bot_race_held"] is False, 2.0)
              and director_d.summary()["queued"] == 0 and director_d.summary()["current"] is None
              and director_d.summary()["spectating"] is False,
              f"the sim clock is held while a mid-race viewer watches the current race and released afterwards: {director_d.summary()} held={simd.summary()['bot_race_held']}")
        check((g_d.money, g_d.points, g_d.sc, len(g_d.cars)) == gd_before,
              "viewers joining mid-race leave the human account untouched")
    finally:
        for c in late_clients:
            try:
                c.close()
            except Exception:
                pass
        rivals.BOT_RACE_RETURN_HOLD_S = saved_return_hold
        check(wait_for(lambda: svc.room_clients(svc.room(1)) == [], 1.0),
              "mid-race test viewers leave room 1 cleanly")

    director_d.stop()
    check(not director_d.is_running() and svc.room_clients(svc.room(1)) == [],
          "stopping the director leaves the room clean")
finally:
    for name, value in saved_timing2.items():
        setattr(rivals, name, value)
    if director_d is not None:
        try:
            director_d.stop()
        except Exception:
            pass
    shutil.rmtree(tmp2, ignore_errors=True)

if FAILS:
    print(f"BOT RACES FAILED: {len(FAILS)} check(s) failed")
    sys.exit(1)
print("BOT RACES OK: style-weighted lobby/tournament rotation, 30-60 s bot races, symmetric SC + wallets, skip rules, persistence, HTTP events, live spectator message sequence and always-on in-game Rivals race director")
