"""Offline checks for the Milestone 25 simulated in-game world (mock town life).

Run:  python nitto1320/tools/test_world.py

Uses temporary save files, a fake clock and ephemeral localhost ports only; never
touches work/saves/default or the live stack. Covers: mock data honesty (no jobs
or wages), fresh world shape, in-game routines/places, phase-dependent map pins,
story feed, rivalries/friendships/moods, Race Night and season scoring from real
ledger rows, economy neutrality (world adds no money and changes no wallet),
persistence, old-save migration, corrupted-world repair, offline snapshots, HTTP
endpoints and World page DOM/JS checks.
"""
from __future__ import annotations

import collections
import copy
import json
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "sim"))

import carparts  # noqa: E402
import economy  # noqa: E402
import ledger  # noqa: E402
import playersim  # noqa: E402
import world  # noqa: E402
import worldsim  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def http_get(url: str):
    try:
        with urllib.request.urlopen(url, timeout=6) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read().decode("utf-8")


def http_json(url: str):
    code, _ctype, text = http_get(url)
    try:
        return code, json.loads(text)
    except Exception:
        return code, {"raw": text[:200]}


def keys_deep(obj):
    out = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.add(str(k).lower())
            out |= keys_deep(v)
    elif isinstance(obj, list):
        for v in obj:
            out |= keys_deep(v)
    return out


def complete_cycles(sim, clk, start0: float, n: int) -> None:
    """Advance the fake clock to just after the end of cycle n and tick once."""
    target = start0 + n * economy.ECONOMY_CYCLE_SECONDS + 1.0
    if clk[0] < target:
        clk[0] = target
        sim.tick()


def settle_races(sim, clk, attempts: int = 10, step: float = 2.0) -> int:
    """Make the next few bot-race slots due and tick; returns settled race rows added."""
    before = int((sim.ledger or {}).get("races_total", 0) or 0)
    for _ in range(attempts):
        with sim.lock:
            sim.bot_race_at = clk[0] + 0.5
        clk[0] += step
        sim.tick()
    return int(sim.ledger.get("races_total", 0) or 0) - before


def expected_race_points(rows, lo: int, hi: int):
    pts = collections.Counter(); wins = collections.Counter(); losses = collections.Counter()
    for rc in rows:
        cyc = int(rc.get("cycle", 0) or 0)
        if lo <= cyc <= hi:
            wid, lid = int(rc["winner_id"]), int(rc["loser_id"])
            pts[wid] += 3; pts[lid] += 1
            wins[wid] += 1; losses[lid] += 1
    return pts, wins, losses


def eco_view(sim):
    racers = []
    for r in sorted(sim.racers, key=lambda x: int(x["id"])):
        racers.append({
            "id": int(r["id"]), "wallet": int(r["wallet"]), "location_id": int(r["location_id"]),
            "cars_owned": int(r["cars_owned"]), "hp": float(r["hp"]), "et": float(r["et"]),
            "rt": float(r["rt"]), "ts": float(r["ts"]), "sc": int(r["sc"]),
            "parts": [int(p["part_id"]) for p in (r.get("parts_fitted") or [])],
        })
    snap = sim.dashboard()
    fin = {v["id"]: {k: v[k] for k in ("wallet", "income", "spending", "profit", "ledger_profit")} for v in snap["racers"]}
    return {
        "racers": racers, "fin": fin,
        "totals": {k: snap["totals"][k] for k in ("wallet_total", "opening_total", "profit_total", "ledger_profit_total",
                                                  "income_total", "spending_total", "category_totals", "parts_bought",
                                                  "parts_spent_total", "homes_bought", "cars_bought", "timing_runs_total")},
        "ledger": {k: int(sim.ledger.get(k, 0) or 0) for k in ("event_seq", "races_total", "timing_seq", "times_total")},
        "cycle": int(sim.economy_cycle), "race_seq": int(sim.bot_race_seq),
        "activity": {int(k): v for k, v in sim.activities.items()},
    }


def scorecards_match(snap: dict) -> list[str]:
    """Per-resident breakdown profit equals the ledger sum (wallets never unbooked)."""
    return [r["name"] for r in snap.get("racers", []) if r["profit"] != r["ledger_profit"]]


tmp = Path(tempfile.mkdtemp(prefix="nitto_world_"))
try:
    # ------------------------------------------------------------ mock data: in-game only
    townlife = worldsim.load_townlife()
    check(sorted(townlife["towns"].keys()) == ["100", "200", "300", "400", "500"]
          and [townlife["towns"][k]["map"]["x"] for k in ("100", "200", "300", "400", "500")] == sorted(townlife["towns"][k]["map"]["x"] for k in ("100", "200", "300", "400", "500")),
          "townlife.json covers the five game-guide neighborhoods with a west-to-east map layout")
    check(all(townlife["towns"][k].get("garage", {}).get("name") and townlife["towns"][k].get("dealership", {}).get("name")
              and townlife["towns"][k].get("hangout", {}).get("name") and townlife["towns"][k].get("strip", {}).get("name")
              and townlife["towns"][k].get("tagline") and townlife["towns"][k].get("accent")
              for k in townlife["towns"]), "every town has mock garage, dealership, hangout, strip, tagline and accent labels")
    content_keys = keys_deep({k: v for k, v in townlife.items() if not k.startswith("_")})
    check(not (content_keys & {"job", "jobs", "workplace", "workplaces", "wage", "wages", "employer", "payroll", "salary"}),
          f"townlife.json has no jobs/workplaces/wages content (in-game world only): forbidden={sorted(content_keys & {'job', 'jobs', 'workplace', 'workplaces', 'wage', 'wages', 'employer', 'payroll', 'salary'})}")
    tl_notes = " ".join(townlife.get("_notes", "").lower().split())
    check("no outside jobs or wages" in tl_notes and "not recovered original game data" in tl_notes,
          "townlife.json notes say no outside jobs or wages and label the content as invented mock placeholders")
    crews_tl = townlife["crews"]
    check(len(crews_tl) == 6 and len({c["id"] for c in crews_tl}) == 6 and len({c["name"] for c in crews_tl}) == 6
          and all(c.get("motto") and c.get("color") and c.get("home_town_id") in (100, 200, 300, 400, 500) for c in crews_tl)
          and all(any(o["id"] == c["rival_id"] and o["rival_id"] == c["id"] for o in crews_tl) for c in crews_tl),
          "six mock crews with unique names, mottos, colours and symmetric rival pairs")
    check(townlife["weekdays"] == ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
          and townlife["race_night_weekday"] == 6 and townlife["season_weeks"] == 4
          and townlife["scoring"]["race_win"] == 3 and townlife["scoring"]["race_loss"] == 1
          and [p["id"] for p in townlife["phases"]] == ["morning", "afternoon", "night"],
          "world calendar: 7-day week, Sunday Race Night, 4-week seasons, morning/afternoon/night phases, 3/1 mock scoring")
    check("job_wage" not in ledger.ALL_KINDS and "job_wage" not in ledger.KIND_META and "wage" not in ledger.INCOME_KINDS,
          "no job_wage ledger kind exists: the world never mints wages or extra income")
    ws_src = (ROOT / "sim" / "worldsim.py").read_text(encoding="utf-8")
    check('"job_wage"' not in ws_src and "_make_job" not in ws_src and "Payday" not in ws_src,
          "worldsim source contains no wage-paying code paths")
    check(all(isinstance(n, str) and "mock" in n.lower() for n in worldsim.NOTES)
          and any("no outside jobs and no wages" in n.lower() for n in worldsim.NOTES)
          and any("in-game places" in n.lower() for n in worldsim.NOTES),
          "world notes label everything mock and explicitly say there are no outside jobs or wages")

    # ------------------------------------------------------------ fresh world shape
    start0 = 1_800_000_000.0
    clock = [start0]
    sim = playersim.PlayerSim(save_path=tmp / "fresh.json", now_fn=lambda: clock[0])
    check(sim.world_life and isinstance(sim.world, dict) and sim.summary(advance=False)["world_life_enabled"] is True,
          "PlayerSim starts with the simulated world enabled by default")
    check(len(sim.world["bots"]) == 39 and len(sim.racers) == 39, "fresh world has one record for each of the 39 residents")
    # Milestone 31: world residents belong to the six real in-game bot teams (not
    # the old location-based mock crews).
    crew_counts = collections.Counter(b["crew_id"] for b in sim.world["bots"].values())
    team_ids = {str(t["id"]) for t in sim.team_views()}
    check(len(crew_counts) == 6 and set(crew_counts) == team_ids and sum(crew_counts.values()) == 39,
          f"all six real in-game teams are used across the 39 residents: {dict(crew_counts)} teams={sorted(team_ids)}")
    world_crew_names = {c["id"]: c["name"] for c in sim._world_townlife_locked()["crews"]}
    check(set(world_crew_names.values()) == {t["name"] for t in sim.team_views()}
          and not ({"night_shift", "backfire_club", "rustbelt_rebels", "creekside_current", "vista_vultures", "diamond_edge"} & set(world_crew_names)),
          f"world crews are the Team HQ teams, not the old town crews: {world_crew_names}")
    world_bot_keys = keys_deep(sim.world["bots"])
    check(not (world_bot_keys & {"job", "shift", "wage", "wages", "employer", "workplace", "workplace_id"}),
          f"world bot records carry no job or wage fields: forbidden={sorted(world_bot_keys & {'job', 'shift', 'wage', 'wages', 'employer', 'workplace', 'workplace_id'})}")
    routines_ok = all(set(b["routine"]) == {"morning", "afternoon"} and b["routine"]["morning"] in worldsim.ROUTINE_KINDS
                      and b["routine"]["afternoon"] in worldsim.ROUTINE_KINDS and b["routine"]["morning"] != b["routine"]["afternoon"]
                      for b in sim.world["bots"].values())
    check(routines_ok and all(0 <= b["mood"]["score"] <= 100 for b in sim.world["bots"].values()),
          "every resident has a stable in-game routine (different morning and afternoon places) and a 0-100 mood")
    friends_ok = True
    for key, b in sim.world["bots"].items():
        if not b["friends"]:
            friends_ok = False
        for fk, val in b["friends"].items():
            other = sim.world["bots"].get(fk, {}).get("friends", {})
            if other.get(key) != val or not (1 <= val <= 100):
                friends_ok = False
    check(friends_ok, "friendship links are mutual, equally strong and every resident has at least one friend")
    fresh_snap = sim.world_snapshot()
    ck = fresh_snap["clock"]
    check(fresh_snap["source"] == "live" and fresh_snap["sim_online"] is True and fresh_snap["offline_reason"] is None,
          "live world snapshot is marked live")
    check(ck["day"] == 1 and ck["weekday"] == "Monday" and ck["week"] == 1 and ck["season"] == 1 and ck["week_in_season"] == 1
          and ck["phase"]["id"] == "morning" and ck["time_label"] == "06:00" and ck["next_race_night"]["days_away"] == 6
          and ck["next_race_night"]["tonight"] is False and ck["next_race_night"]["weekday"] == "Sunday",
          f"world clock starts on Day 1, Monday, week 1 of season 1, morning phase, with Race Night 6 days away: { {k: ck.get(k) for k in ('day', 'weekday', 'week', 'season', 'week_in_season')} }")
    check([t["name"] for t in fresh_snap["towns"]] == ["Toreno", "Newburge", "Creekside", "Vista Heights", "Diamond Point"],
          "world towns use the five game-guide neighborhood names")
    kinds = collections.Counter(v["kind"] for v in fresh_snap["venues"])
    check(len(fresh_snap["venues"]) == 30 and all(kinds[k] == 5 for k in ("home", "garage", "dealer", "shop", "hangout", "strip")),
          f"each town has six in-game venues (home, garage, dealer, parts shop, hangout, strip): {dict(kinds)}")
    check(all(t.get("garage") and t.get("dealership") and t.get("shop_name") and t.get("strip") and t.get("hangout") for t in fresh_snap["towns"]),
          "town cards expose garage, dealership, parts shop, strip and hangout names")
    residents = fresh_snap["residents"]
    check(len(residents) == 39 and all("job" not in r and "routine" in r and "mood" in r and "friends" in r and "crew" in r for r in residents),
          "world snapshot residents carry routine, mood, friends, crew and no job field")
    pins_in_bounds = all(0 < r["place"]["x"] < 1200 and 0 < r["place"]["y"] < 700 for r in residents)
    morning_ok = all(r["place"]["kind"] == r["routine"]["morning"]["kind"]
                     and (r["place"]["kind"] == "home" or r["place"]["name"] == r["routine"]["morning"]["label"])
                     for r in residents)
    check(pins_in_bounds and morning_ok, "in the morning phase every pin sits at that resident's morning routine place inside the map")
    morning_kinds = collections.Counter(r["place"]["kind"] for r in residents)
    check(len(morning_kinds) >= 5, f"morning routines spread residents across town places, not one spot: {dict(morning_kinds)}")
    team_views_by_id = {str(t["id"]): t for t in sim.team_views()}
    crews_snap = fresh_snap["crews"]
    leaders_ok = True
    for c in crews_snap:
        leader = next(m for m in team_views_by_id[c["id"]]["members"] if m["tr"] == 1)
        if not c["leader_id"] or leader["i"] != str(c["leader_id"]) or c["leader_name"] != leader["n"]:
            leaders_ok = False
    check(len(crews_snap) == 6 and all(c["members"] and c["motto"] and c["leader_id"] and c["leader_name"] for c in crews_snap) and leaders_ok,
          "team board lists the six real teams with their Team HQ leaders, members and mottos")
    registry_ok = True
    role_to_tr = {"Leader": 1, "Co-Leader": 2, "Dealer": 3, "Member": 4}
    for c in crews_snap:
        tv = team_views_by_id[c["id"]]
        tr_counts = collections.Counter(m["tr"] for m in tv["members"])
        if (c.get("sc") != tv["sc"] or c.get("funds") != tv["funds"] or c.get("wins") != tv["wins"]
                or c.get("losses") != tv["losses"] or c.get("member_count") != len(tv["members"])
                or c.get("leaders") != tr_counts.get(1, 0) or c.get("co_leaders") != tr_counts.get(2, 0)
                or c.get("dealers") != tr_counts.get(3, 0) or c.get("regulars") != tr_counts.get(4, 0)
                or not c.get("created_at") or abs(c["created_at"] - tv["created_at"]) > 1e-6):
            registry_ok = False
        roles_by_id = {str(m["i"]): m["tr"] for m in tv["members"]}
        if any(roles_by_id.get(str(m["id"])) != role_to_tr.get(m.get("role")) for m in c["members"]):
            registry_ok = False
    check(registry_ok, "World team cards carry live Team HQ street credit, funds, W-L, founding date, role counts and member roles")
    check(any("Team HQ registry" in n and "mock" in n.lower() for n in fresh_snap["notes"]),
          "World notes say only in-game Team HQ teams appear and label them as mock")
    check(fresh_snap["feed"] and fresh_snap["feed"][0]["kind"] == "world" and "mock" in " ".join(fresh_snap["notes"]).lower(),
          "fresh town feed opens with a world story and the payload carries the mock-data notes")
    check("payroll" not in fresh_snap["totals"] and "jobs" not in fresh_snap["totals"]
          and fresh_snap["totals"]["friend_links"] > 0 and 0 <= fresh_snap["totals"]["avg_mood"] <= 100,
          "world totals carry no payroll/jobs figures, just residents, friendships, moods and places")
    saved_fresh = json.loads((tmp / "fresh.json").read_text(encoding="utf-8"))
    check("world" in saved_fresh and len(saved_fresh["world"]["bots"]) == 39
          and all(int(r["wallet"]) == 0 for r in saved_fresh["config"]["racers"])
          and all(v == 0 for v in saved_fresh["ledger"]["baseline"].values())
          and saved_fresh["ledger"]["event_seq"] == 0,
          "fresh save stores the world block with zero wallets, zero ledger events and unchanged racers")

    # Night phase inside the same day: every bot is at a strip (Rivals Strip for rivals-activity bots).
    clock[0] = start0 + 290.0
    night_snap = sim.world_snapshot()
    check(night_snap["clock"]["phase"]["id"] == "night" and sim.economy_cycle == 0,
          "late in the same day the snapshot shows the night phase without completing a cycle")
    check(all(r["place"]["kind"] == "strip" for r in night_snap["residents"])
          and all(r["place"]["venue_id"] == "%d:strip" % r["town_id"] for r in night_snap["residents"]),
          "at night every resident is at their town strip for tonight's activity")
    check(all(r["place"]["venue_id"] == "100:strip" and r["in_lobby"] is False for r in night_snap["residents"]),
          "all $0 rookies are tournament-bound at Toreno's Rivals Strip on night one (no lobby without a stake)")

    # ------------------------------------------------------------ economy neutrality (world adds no money)
    orig_gap = economy.race_gap_seconds
    economy.race_gap_seconds = lambda rng=None: 45.0
    try:
        clk_a = [1_820_000_000.0]; clk_b = [1_820_000_000.0]
        sim_a = playersim.PlayerSim(now_fn=lambda: clk_a[0])
        sim_b = playersim.PlayerSim(now_fn=lambda: clk_b[0], world_life=False)
        for _ in range(9):
            clk_a[0] += 361.0; clk_b[0] += 361.0
            sim_a.tick(); sim_b.tick()
            for _step in range(3):
                clk_a[0] += 46.0; clk_b[0] += 46.0
                sim_a.tick(); sim_b.tick()
        view_a, view_b = eco_view(sim_a), eco_view(sim_b)
        check(sim_b.world is None and "world" not in sim_b.export_state() and sim_a.world is not None,
              "world_life=False runs without a world block; world_life=True stores one")
        check(view_a == view_b,
              "world on vs off gives identical wallets, homes, cars, parts, ledger, W-L, races, timing and cycle plan (the world never touches money)")
        check(any(r["parts"] for r in view_a["racers"]) and view_a["totals"]["homes_bought"] > 0 and view_a["race_seq"] > 0,
              f"neutrality run actually exercised the economy (parts, homes, races): parts_bought={view_a['totals']['parts_bought']} homes={view_a['totals']['homes_bought']} race_seq={view_a['race_seq']}")
        check(all(v == 0 for k, v in view_a["totals"]["category_totals"].items() if k in ("job_wage", "wages", "salary")),
              "no wage-like category appears in the ledger after nine cycles")
    finally:
        economy.race_gap_seconds = orig_gap

    # ------------------------------------------------------------ day 2 boundary: parts stories / fresh-parts errands
    clock = [start0 + 361.0]
    check(sim.tick() is True and sim.economy_cycle == 1, "cycle 1 completes at the 6-minute boundary")
    snap2 = sim.world_snapshot()
    dash2 = sim.dashboard()
    t2 = dash2["totals"]
    check(not scorecards_match(dash2) and t2["wallet_total"] - t2["opening_total"] == t2["profit_total"] == t2["ledger_profit_total"]
          and "job_wage" not in t2["category_totals"],
          "day 2: every resident's profit equals the ledger sum and no wage category exists")
    buyers = [int(rid) for rid, b in sim.world["bots"].items() if isinstance(b.get("fresh_parts"), dict) and b["fresh_parts"]["cycle"] == 2]
    feed_world = sim.world["feed"]
    parts_stories = [ev for ev in feed_world if ev["kind"] == "parts"]
    home_stories = [ev for ev in feed_world if ev["kind"] == "home"]
    check(len(parts_stories) == len(buyers) and len(parts_stories) > 0,
          f"cycle 1 parts purchases produced one town-feed story per buying resident: buyers={len(buyers)} stories={len(parts_stories)}")
    check(len(home_stories) == t2["homes_bought"],
          f"home move-ups each wrote a story: moves={t2['homes_bought']} stories={len(home_stories)}")
    check(bool(buyers) and all(any("Parts Shop" in ev["text"] for ev in parts_stories) for _ in buyers),
          "parts stories name the town Parts Shop and are built from real purchases")
    if buyers:
        check(all("Collecting new parts" in r["place"]["status"] and r["place"]["kind"] == "shop"
                  for r in snap2["residents"] if r["id"] in buyers),
              "on the morning after buying parts, those residents are at their town Parts Shop collecting new parts")
        clock[0] = start0 + 361.0 + 140.0
        snap2b = sim.world_snapshot()
        check(snap2b["clock"]["phase"]["id"] == "afternoon"
              and all(r["place"]["kind"] == "garage" and r["place"]["status"].startswith("Installing ")
                      for r in snap2b["residents"] if r["id"] in buyers),
              "in the afternoon those buyers are at their town garage installing the new parts")
        non_buyers = [r for r in snap2b["residents"] if r["id"] not in buyers]
        check(all(r["place"]["kind"] == r["routine"]["afternoon"]["kind"] for r in non_buyers),
              "residents without fresh parts follow their afternoon routine (garage, dealer, shop, hangout, home or strip)")

    # ------------------------------------------------------------ Rivals races: stories, rivalries, moods, friendships
    clock[0] = start0 + 361.0 + 140.0
    settled = settle_races(sim, clock, attempts=12, step=2.0)
    snap3 = sim.world_snapshot()
    races_rows = list(sim.ledger["races"])
    pts, wins, losses = expected_race_points(races_rows, 1, 7)
    week_view = {v["id"]: v for v in snap3["standings"]["week_points"]}
    check(settled > 0 and all(week_view[rid]["points"] == (pts.get(rid, 0) or 0) for rid in week_view)
          and all(week_view[rid]["wins"] == wins.get(rid, 0) and week_view[rid]["losses"] == losses.get(rid, 0) for rid in week_view),
          f"week points equal 3 per Rivals win + 1 per Rivals loss from the ledger rows: settled={settled} points={sum(pts.values())}")
    rivs_world = sim.world["rivalries"]
    check(len(rivs_world) > 0 and sum(int(v["races"]) for v in rivs_world.values()) == len(races_rows)
          and all(int(v["a_wins"]) + int(v["b_wins"]) == int(v["races"]) for v in rivs_world.values()),
          f"world head-to-head meetings equal settled ledger races and wins add up: rivalries={len(rivs_world)} races={len(races_rows)}")
    race_feed = [ev for ev in sim.world["feed"] if ev["kind"] == "race"]
    check(len(race_feed) == len(races_rows), f"every settled Rivals race wrote exactly one story: races={len(races_rows)} stories={len(race_feed)}")
    last_race = races_rows[-1]
    last_story = [ev for ev in race_feed if ev.get("race_seq") == int(last_race["seq"])]
    margin_txt = ""
    if last_race.get("winner_total") is not None and last_race.get("loser_total") is not None:
        margin_txt = "%.3f s" % abs(float(last_race["winner_total"]) - float(last_race["loser_total"]))
    story_ok = bool(last_story) and last_race["winner_name"] in last_story[0]["text"] and last_race["loser_name"] in last_story[0]["text"] \
        and ("$%d" % int(last_race["stake"])) in last_story[0]["text"] and (not margin_txt or margin_txt in last_story[0]["text"])
    check(story_ok, f"latest race story names the real winner, loser, stake and margin: {last_story[0]['text'] if last_story else 'missing'}")
    winner_bot = sim.world["bots"][str(int(last_race["winner_id"]))]
    loser_bot = sim.world["bots"][str(int(last_race["loser_id"]))]
    check(("Beat " + last_race["loser_name"]) in winner_bot["mood"]["events"][-1]["text"],
          "Rivals winner feels it: latest mood event says who they beat")
    check("Lost to " + last_race["winner_name"] in loser_bot["mood"]["events"][-1]["text"],
          "Rivals loser feels it: latest mood event says who beat them")
    # Rival snapshots match a real pair record for each resident that has one.
    pairs = {frozenset((int(v["a_id"]), int(v["b_id"]))): v for v in sim.world["rivalries"].values()}
    rival_ok = True
    for r in snap3["residents"]:
        if r["rival"]:
            rec = pairs.get(frozenset((int(r["id"]), int(r["rival"]["id"]))))
            if rec is None or int(r["rival"]["races"]) != int(rec["races"]) or int(r["rival"]["my_wins"]) + int(r["rival"]["their_wins"]) != int(rec["races"]):
                rival_ok = False
    check(rival_ok and any(r["rival"] for r in snap3["residents"]) and snap3["rivalries"],
          "resident rival cards and the Rivals board come straight from real head-to-head records")
    friend_ok = True
    for key, b in sim.world["bots"].items():
        for fk, val in b["friends"].items():
            if sim.world["bots"][fk]["friends"].get(key) != val:
                friend_ok = False
    check(friend_ok, "friendships stay mutual after races and mood ripples")
    race_nights_before = len(snap3["race_nights"])
    check(race_nights_before == 0 and snap3["clock"]["week"] == 1 and snap3["clock"]["week_in_season"] == 1,
          "no Race Night is crowned mid-week")

    # ------------------------------------------------------------ Race Night (end of cycle 7)
    complete_cycles(sim, clock, start0, 7)
    snap_end = sim.world_snapshot()
    night = snap_end["race_nights"][0] if snap_end["race_nights"] else None
    check(snap_end["clock"]["week"] == 2 and snap_end["clock"]["week_in_season"] == 2 and snap_end["clock"]["weekday"] == "Monday"
          and len(snap_end["race_nights"]) == 1 and night is not None and night["week"] == 1 and night["season"] == 1,
          "finishing Sunday (cycle 7) crowns Week 1 Race Night and rolls the clock to Monday of week 2")
    races_all = list(sim.ledger["races"])
    times_all = list(sim.ledger["times"])
    ek_p, ek_w, ek_l = expected_race_points(races_all, 1, 7)
    week_times = [t for t in times_all if 1 <= int(t.get("cycle", 0) or 0) <= 7]
    week_best_et = {}
    for t in week_times:
        bid = int(t["bot_id"])
        week_best_et[bid] = min(float(t["et"]), week_best_et.get(bid, 1e9))
    order = sorted((int(r["id"]) for r in sim.racers),
                   key=lambda i: (-ek_p.get(i, 0), -ek_w.get(i, 0), week_best_et.get(i, 1e9), i))
    exp_driver = order[0]
    exp_quick_et = min(float(t["et"]) for t in week_times)
    exp_quick_bot = min((t for t in week_times if float(t["et"]) == exp_quick_et), key=lambda t: int(t["bot_id"]))
    crew_of = {int(k): str(v["crew_id"]) for k, v in sim.world["bots"].items()}
    crew_pts = collections.Counter()
    for i in order:
        crew_pts[crew_of[i]] += ek_p.get(i, 0)
    crew_names = {c["id"]: c["name"] for c in sim._world_townlife_locked()["crews"]}
    exp_crew = sorted(crew_pts.items(), key=lambda kv: (-kv[1], -(sum(ek_w.get(i, 0) for i in order if crew_of[i] == kv[0])), kv[0]))[0]
    night_ok = (night is not None and night["driver"]["id"] == exp_driver and night["driver"]["points"] == ek_p.get(exp_driver, 0)
                and night["driver"]["wins"] == ek_w.get(exp_driver, 0) and night["crew_cup"]["id"] == exp_crew[0]
                and night["crew_cup"]["points"] == exp_crew[1] and night["quickest"]["bot_id"] == int(exp_quick_bot["bot_id"])
                and abs(float(night["quickest"]["value"]) - exp_quick_et) < 1e-9
                and night["quickest_rt"]["value"] == min(float(t["rt"]) for t in week_times)
                and night["best_trap"]["value"] == max(float(t["ts"]) for t in week_times))
    check(night_ok, f"Race Night honours match real ledger rows: driver={night.get('driver', {}).get('name') if night else None} pts={night.get('driver', {}).get('points') if night else None}, crew={night.get('crew_cup', {}).get('id') if night else None}, quickest={night.get('quickest', {}).get('value') if night else None}")
    if night:
        champs_ok = True
        for tc in night["town_champions"]:
            cand = [i for i in order if int((sim.by_id[i]).get("location_id", 100)) == int(tc["town_id"])]
            if cand and tc["bot_id"] != cand[0]:
                champs_ok = False
        check(champs_ok and len(night["town_champions"]) == 5 and all(t["town_name"] for t in night["town_champions"]),
              "town champions are the top weekly resident of each of the five neighborhoods at week end")
        check(night["crew_cup"]["name"] == crew_names[exp_crew[0]] and night["top5"][0]["name"] == sim.by_id[exp_driver]["name"],
              "Race Night archive names the real crew cup and top five")
    sp = sim.world.get("season_points") or {}
    check(all(int(sp.get(str(i), 0)) == ek_p.get(i, 0) for i in order),
          "closing week 1 moved every Race Night point into the season totals")
    wk_rows = [rc for rc in races_all if int(rc.get("cycle", 0) or 0) == 8]
    p8, w8, l8 = expected_race_points(wk_rows, 8, 8)
    season_view = {v["id"]: v for v in snap_end["standings"]["season_points"]}
    check(all(season_view[i]["points"] == ek_p.get(i, 0) + p8.get(i, 0) for i in season_view),
          "week 2 snapshot season table carries closed week 1 points plus any cycle 8 race points")
    week_now = {v["id"]: v for v in snap_end["standings"]["week_points"]}
    check(all(week_now[i]["points"] == p8.get(i, 0) for i in week_now), "week 2 points equal cycle 8 ledger rows only (week buckets reset)")
    rn_feed = [ev for ev in sim.world["feed"] if ev["kind"] == "race_night"]
    rn_texts = " ".join(ev["text"] for ev in rn_feed)
    check(len(rn_feed) >= 4 and "Driver of the Week" in rn_texts and "Team Cup" in rn_texts and "town champions" in rn_texts.lower()
          and "speed honours" in rn_texts.lower() and str(night["driver"]["name"]) in rn_texts,
          "Race Night posted driver, Team Cup, town champion and speed-honour stories to the town feed") if night else check(False, "Race Night story check skipped: no archive")
    check(snap_end["standings"]["latest_night"] is not None and snap_end["standings"]["latest_night"]["week"] == 1,
          "standings payload carries the latest Race Night archive")

    # ------------------------------------------------------------ season end (after week 4 / cycle 28)
    complete_cycles(sim, clock, start0, 28)
    snap_s = sim.world_snapshot()
    check(snap_s["clock"]["season"] == 2 and snap_s["clock"]["week_in_season"] == 1 and snap_s["clock"]["day"] == 29
          and len(snap_s["seasons"]) == 1 and len(snap_s["race_nights"]) == 4,
          "after 28 days Season 2 starts on Day 29 with four Race Nights archived and one completed season")
    season_arc = snap_s["seasons"][0] if snap_s["seasons"] else {}
    all_rows = list(sim.ledger["races"])
    sp_all, sw_all, _sl_all = expected_race_points(all_rows, 1, 28)
    season_order = sorted((int(r["id"]) for r in sim.racers), key=lambda i: (-sp_all.get(i, 0), -sw_all.get(i, 0), i))
    ch = season_arc.get("champion") or {}
    check(ch.get("id") == season_order[0] and ch.get("points") == sp_all.get(season_order[0], 0) and ch.get("wins") == sw_all.get(season_order[0], 0),
          f"Season 1 champion matches the best real points total across all 28 days: {ch.get('name')} ({ch.get('points')} pts)")
    p29, _w29, _l29 = expected_race_points(all_rows, 29, 35)
    check(sim.world.get("season_points") == {}
          and all(v["points"] == p29.get(v["id"], 0) for v in snap_s["standings"]["season_points"]),
          "season totals reset when Season 2 starts; the new season table shows only Season 2 points (any cycle 29 race)")
    season_feed = [ev for ev in sim.world["feed"] if ev["kind"] == "season"]
    check(len(season_feed) >= 2 and "Season 1 is in the books" in " ".join(ev["text"] for ev in season_feed)
          and str(ch.get("name")) in " ".join(ev["text"] for ev in season_feed),
          "season end posted champion and team-champion stories to the feed")
    check(len(snap_s["feed"]) <= 100 and len(sim.world["feed"]) <= worldsim.FEED_LIMIT and all(isinstance(ev, dict) for ev in sim.world["feed"]),
          "town feed keeps newest-first stories within its capped archive")
    snaps_ok = snap_s["standings"] and snap_s["standings"]["week_points"] and len(snap_s["standings"]["week_points"]) == 39
    check(bool(snaps_ok) and all(snap_s["standings"]["week_points"][i]["rank"] == i + 1 for i in range(39)),
          "standings rank all 39 residents consecutively")
    feed_seq_top = snap_s["feed"][0]["seq"]
    feed_len_before = len(sim.world["feed"])
    check(feed_seq_top == sim.world["feed"][-1]["seq"], "snapshot feed is newest first")

    # ------------------------------------------------------------ persistence and reload
    clock[0] += 5.0
    sim_before_reload = sim.world_snapshot()
    saved_raw = json.loads((tmp / "fresh.json").read_text(encoding="utf-8"))
    check("world" in saved_raw and saved_raw["world"].get("seen_race_seq") == max((int(r["seq"]) for r in sim.ledger["races"]), default=0)
          and saved_raw["world"].get("seen_time_seq") == int(sim.ledger.get("timing_seq", 0) or 0),
          "save stores world ingest counters in step with the ledger so a reload never re-reads old stories or points")
    clock_r = [clock[0]]
    sim2 = playersim.PlayerSim(save_path=tmp / "fresh.json", now_fn=lambda: clock_r[0])
    snap_r = sim2.world_snapshot()
    same_standings = (snap_r["standings"]["week_points"] == sim_before_reload["standings"]["week_points"]
                      and snap_r["standings"]["season_points"] == sim_before_reload["standings"]["season_points"])
    same_feed = ([e["seq"] for e in snap_r["feed"][:10]] == [e["seq"] for e in sim_before_reload["feed"][:10]])
    same_rn = (snap_r["race_nights"] == sim_before_reload["race_nights"] and snap_r["seasons"] == sim_before_reload["seasons"])
    a_res = {r["id"]: (r["crew_id"], r["mood"]["score"], r["routine"], r["friends"], r["rival"]) for r in snap_r["residents"]}
    b_res = {r["id"]: (r["crew_id"], r["mood"]["score"], r["routine"], r["friends"], r["rival"]) for r in sim_before_reload["residents"]}
    check(sim2.loaded_from_save and same_standings and same_feed and same_rn and a_res == b_res
          and snap_r["clock"]["cycle"] == sim_before_reload["clock"]["cycle"],
          "reload restores the identical world: clock, residents, crews, routines, moods, friendships, rivals, feed, standings, archives")
    feed_after_reload = len(sim2.world["feed"])
    clock_r[0] += 1.0
    sim2.tick()
    check(len(sim2.world["feed"]) == feed_after_reload and sim2.world.get("season_points") == {},
          "a tick right after reload adds no duplicate stories and no duplicate Race Night points")

    # Offline snapshot from the saved file matches the saved world (not live).
    off = worldsim.snapshot_from_save(saved_raw, sim2.locations, townlife)
    check(off["source"] == "save" and off["sim_online"] is False and off["clock"]["phase"]["id"] == "night"
          and len(off["residents"]) == 39 and off["clock"]["cycle"] == sim_before_reload["clock"]["cycle"]
          and len(off["race_nights"]) == 4 and len(off["seasons"]) == 1
          and [v["points"] for v in off["standings"]["week_points"]] == [v["points"] for v in sim_before_reload["standings"]["week_points"]],
          "offline world snapshot reads the save, shows the last saved day in night phase and preserves standings/archives")
    check(off.get("offline_reason") == "Simulator offline", "snapshot_from_save uses the caller's offline reason")

    # ------------------------------------------------------------ old-save migration (Milestone 24 save without "world")
    c_old = [1_830_000_000.0]
    old_start = c_old[0]
    old_path = tmp / "old_m24.json"
    old_sim = playersim.PlayerSim(save_path=old_path, now_fn=lambda: c_old[0], world_life=False)
    complete_cycles(old_sim, c_old, old_start, 1)
    settle_races(old_sim, c_old, attempts=10, step=2.0)
    complete_cycles(old_sim, c_old, old_start, 3)
    raw_before = json.loads(old_path.read_text(encoding="utf-8"))
    check("world" not in raw_before, "old-save rig save really has no world block")
    before_eco = eco_view(old_sim)
    before_scores = {v["id"]: (v["wallet"], v["profit"], v["ledger_profit"], v["location_id"], v["parts_count"]) for v in old_sim.dashboard()["racers"]}
    c_old[0] += 3.0
    mig = playersim.PlayerSim(save_path=old_path, now_fn=lambda: c_old[0])
    raw_after = json.loads(old_path.read_text(encoding="utf-8"))
    after_eco = eco_view(mig)
    after_scores = {v["id"]: (v["wallet"], v["profit"], v["ledger_profit"], v["location_id"], v["parts_count"]) for v in mig.dashboard()["racers"]}
    check(mig.loaded_from_save and isinstance(mig.world, dict) and "world" in raw_after and len(mig.world["bots"]) == 39,
          "loading a Milestone 24 save creates the world block and rewrites the save with 39 residents")
    check(before_scores == after_scores and before_eco["totals"] == after_eco["totals"] and before_eco["ledger"] == after_eco["ledger"]
          and before_eco["cycle"] == after_eco["cycle"] and before_eco["activity"] == after_eco["activity"],
          "old-save migration changes no wallet, profit, home, part, ledger counter, cycle or activity plan")
    mig_snap = mig.world_snapshot()
    cur_cycle = int(mig.economy_cycle) + 1
    wk_start = worldsim.week_start_cycle(cur_cycle)
    p_mig, w_mig, l_mig = expected_race_points(mig.ledger["races"], wk_start, worldsim.week_bounds(worldsim.week_global_for_cycle(cur_cycle))[1])
    mig_week = {v["id"]: v for v in mig_snap["standings"]["week_points"]}
    check(len(mig_snap["residents"]) == 39 and all(mig_week[i]["points"] == p_mig.get(i, 0) for i in mig_week)
          and mig_snap["totals"]["friend_links"] > 0 and len(mig_snap["feed"]) > 0
          and sum(int(v["races"]) for v in mig.world["rivalries"].values()) == len(mig.ledger["races"]),
          f"migrated world backfills kept history for the current week and old rivalries without inventing points: week_start={wk_start}, races={len(mig.ledger['races'])}")
    mig_row_at = {int(rc["seq"]): float(rc["at"]) for rc in mig.ledger["races"] if rc.get("at") is not None}
    mig_race_feed = [ev for ev in mig.world["feed"] if ev.get("kind") == "race" and ev.get("race_seq") in mig_row_at]
    check(len(mig_race_feed) > 0 and all(abs(float(ev["at"]) - mig_row_at[int(ev["race_seq"])]) < 0.001 for ev in mig_race_feed),
          "migrated race stories carry each race's own settled time from the ledger, not the migration minute")

    # ------------------------------------------------------------ corrupted-world repair / new racer / idempotence
    corrupt = copy.deepcopy(mig.world)
    del corrupt["bots"]["5001"]
    corrupt["bots"]["5002"]["crew_id"] = "not_a_crew"
    corrupt["bots"]["5002"]["routine"] = {"morning": "strip", "afternoon": "strip"}
    corrupt["bots"]["5002"]["mood"] = "broken"
    corrupt["bots"]["5002"]["job"] = {"title": "Old field"}
    corrupt["bots"]["5002"]["shift"] = "early"
    corrupt["feed"].append("junk entry")
    corrupt["rivalries"]["bad:pair"] = {"races": 2}
    repaired, changed = worldsim.normalize(corrupt, mig.racers, mig.ledger, cur_cycle, c_old[0], townlife, mig.locations)
    ok_rep = (changed is True and "5001" in repaired["bots"] and repaired["bots"]["5002"]["crew_id"] in {c["id"] for c in townlife["crews"]}
              and repaired["bots"]["5002"]["routine"]["morning"] != repaired["bots"]["5002"]["routine"]["afternoon"]
              and isinstance(repaired["bots"]["5002"]["mood"], dict) and "job" not in repaired["bots"]["5002"] and "shift" not in repaired["bots"]["5002"]
              and "bad:pair" not in repaired["rivalries"] and all(isinstance(e, dict) for e in repaired["feed"])
              and repaired["bots"]["5001"]["friends"])
    check(ok_rep, "normalize repairs a missing resident, invalid crew/routine, broken mood, legacy job fields, junk feed rows and bad rivalries")
    repaired2, changed2 = worldsim.normalize(copy.deepcopy(repaired), mig.racers, mig.ledger, cur_cycle, c_old[0], townlife, mig.locations)
    check(changed2 is False, "normalize is idempotent on a clean world (no needless rewrite on every load)")

    # ------------------------------------------------------------ lower-ranked town shopping in the live tick + world view
    cfg_l = json.loads((ROOT / "sim" / "tournaments.json").read_text(encoding="utf-8"))
    by_rid_l = {int(r["id"]): r for r in cfg_l["racers"]}
    synth_l = copy.deepcopy(carparts.load_catalog(ROOT / "mock" / "parts.json"))
    base_header_l = next(p for p in synth_l["parts"].values() if "4-2-1 Header" in p["name"])
    header_effects_l = copy.deepcopy(base_header_l["effects"])
    for part_l in synth_l["parts"].values():
        part_l["effects"] = {}
    excl_l = copy.deepcopy(base_header_l)
    excl_l.update({"id": 99001, "name": "Toreno-Only Header", "lid": 100, "brand": 55, "cash": 111,
                   "effects": header_effects_l})
    synth_l["parts"][99001] = excl_l
    good_rid_l = next(rid for rid in sorted(by_rid_l)
                      if carparts.ambition_for(rid) == "spender"
                      and random.Random(f"nitto-parts-{rid}-2").random() >= carparts.WINDOW_SHOP_CHANCE)
    ls_clock = [1_850_000_000.0]
    lower_sim = playersim.PlayerSim(save_path=tmp / "lower_shop.json", now_fn=lambda: ls_clock[0])
    lower_sim.parts_catalog = synth_l
    with lower_sim.lock:
        lr = lower_sim.by_id[good_rid_l]
        lr["location_id"] = 200                      # rig: the bot lives in Newburge
        lr["wallet"] = int(lr["wallet"]) + 2000
        ledger.record(lower_sim.ledger, good_rid_l, "wallet_grant", 2000, ls_clock[0], cycle=1, note="Test rig grant")
        lower_sim.bot_race_at = ls_clock[0] + 1_000_000.0
    ls_clock[0] += economy.ECONOMY_CYCLE_SECONDS
    lower_sim.tick()
    lr = lower_sim.by_id[good_rid_l]
    ls_hist = [e for e in lr["parts_history"] if int(e.get("part_id", 0)) == 99001]
    ls_fit = [p for p in lr["parts_fitted"] if int(p.get("part_id", 0)) == 99001]
    ls_ledger_ev = [ev for ev in lower_sim.ledger["recent"] if ev.get("kind") == "part_purchase"
                    and ev.get("bot_id") == good_rid_l and "Toreno-Only Header" in ev.get("note", "")]
    check(int(lr["location_id"]) == 200 and len(ls_fit) == 1 and ls_fit[0]["town_id"] == 100 and ls_fit[0]["town_name"] == "Toreno"
          and len(ls_hist) == 1 and ls_hist[0]["town_id"] == 100 and ls_hist[0]["town_name"] == "Toreno"
          and ls_hist[0]["shop_name"] == "Toreno Parts Shop" and "at Toreno Parts Shop" in ls_hist[0]["note"]
          and len(ls_ledger_ev) == 1 and ls_ledger_ev[0]["amount"] == -111,
          "a Newburge bot buys a Toreno-only part at Toreno Parts Shop; fitted record, history and the ledger note all name Toreno and its home stays Newburge")
    ls_snap = lower_sim.world_snapshot()
    ls_res = next(r for r in ls_snap["residents"] if r["id"] == good_rid_l)
    check(ls_res["place"]["kind"] == "shop" and ls_res["place"]["name"] == "Toreno Parts Shop"
          and ls_res["place"]["town_id"] == 100 and ls_res["place"]["town_name"] == "Toreno"
          and "Collecting new parts: Toreno-Only Header" in ls_res["place"]["status"]
          and any(ev["kind"] == "parts" and "stopped by Toreno Parts Shop and fitted Toreno-Only Header ($111)" in ev["text"] for ev in ls_snap["feed"]),
          f"the simulated world shows the Newburge buyer collecting the part at the Toreno shop and writes the Toreno story: {ls_res['place']}")
    # Two shops in one morning parts run: per-shop errand groups, story and a parts-run pin at the first shop.
    other_rid_l = next(rid for rid in sorted(by_rid_l) if rid != good_rid_l)
    lower_sim.by_id[other_rid_l]["location_id"] = 300   # rig: Creekside resident shopping at Toreno and Newburge
    with lower_sim.lock:
        worldsim.on_boundary(
            lower_sim.world, lower_sim.racers, lower_sim.ledger, lower_sim.locations, [],
            cycle_now=int(lower_sim.economy_cycle) + 1, now=ls_clock[0], townlife=lower_sim.townlife,
            part_purchases=[
                {"bot_id": other_rid_l, "part_id": 99001, "name": "Toreno-Only Header", "price": 111,
                 "town_id": 100, "town_name": "Toreno", "kit": False, "kit_label": "", "swapped_out": []},
                {"bot_id": other_rid_l, "part_id": 9701, "name": "Short Ram Intake", "price": 450,
                 "town_id": 200, "town_name": "Newburge", "kit": False, "kit_label": "", "swapped_out": ["Old Filter"]},
            ])
    ls_snap2 = lower_sim.world_snapshot()
    ls_res2 = next(r for r in ls_snap2["residents"] if r["id"] == other_rid_l)
    ls_fp2 = lower_sim.world["bots"][str(other_rid_l)]["fresh_parts"]
    check([(s["town_id"], s["town_name"], s["names"]) for s in ls_fp2["shops"]]
          == [(100, "Toreno", ["Toreno-Only Header"]), (200, "Newburge", ["Short Ram Intake"])]
          and ls_res2["place"]["kind"] == "shop" and ls_res2["place"]["name"] == "Toreno Parts Shop" and ls_res2["place"]["town_id"] == 100
          and ls_res2["place"]["status"].startswith("Parts run to Toreno Parts Shop and Newburge Parts Shop: Toreno-Only Header, Short Ram Intake")
          and any(ev["kind"] == "parts" and "went parts shopping" in ev["text"] and "Toreno Parts Shop" in ev["text"]
                  and "Newburge Parts Shop" in ev["text"] and "swapped out: Old Filter" in ev["text"] for ev in ls_snap2["feed"]),
          f"a bot buying from two town shops gets a two-shop story, per-shop errand record and a parts-run pin at the first shop: {ls_res2['place']}")
    # Old saves keep fresh_parts {cycle, names} without shops: the errand falls back to the home town shop.
    old_fp = lower_sim.world["bots"][str(other_rid_l)]
    old_fp["fresh_parts"] = {"cycle": int(lower_sim.economy_cycle) + 1, "names": ["Short Ram Intake"]}
    ls_snap3 = lower_sim.world_snapshot()
    ls_res3 = next(r for r in ls_snap3["residents"] if r["id"] == other_rid_l)
    check(ls_res3["place"]["kind"] == "shop" and ls_res3["place"]["name"] == "Creekside Parts Shop"
          and ls_res3["place"]["status"] == "Collecting new parts: Short Ram Intake",
          "legacy fresh_parts records without shop groups still show the buyer at their home town Parts Shop")

    # ------------------------------------------------------------ HTTP: sim /world, world page server, offline fallback, JS check
    sim_page = (ROOT / "sim" / "world.html").read_text(encoding="utf-8")
    dash_page = (ROOT / "sim" / "dashboard.html").read_text(encoding="utf-8")
    check("Nitto City" in sim_page and "Simulated World" in sim_page and "The city after dark" in sim_page
          and 'id="mapStage"' in sim_page and 'id="pinLayer"' in sim_page and 'id="feedList"' in sim_page
          and 'id="residentDetail"' in sim_page and 'id="raceNightCard"' in sim_page and 'id="crewBoard"' in sim_page
          and 'id="townStrip"' in sim_page and 'id="rivalryList"' in sim_page and 'id="seasonList"' in sim_page
          and "Race Night" in sim_page and "Resident spotlight" in sim_page and "Town feed" in sim_page
          and 'src="http' not in sim_page and 'href="http' not in sim_page and "<link" not in sim_page,
          "World page is self-contained HTML with map, feed, spotlight, Race Night, crews, towns, rivalries and seasons markers and no external loads")
    check("Teams in game" in sim_page and "The same six teams as Team HQ" not in sim_page
          and 'id="teamCount"' in sim_page and "crew-stats" in sim_page and "var crews = data.crews || []" in sim_page,
          "World page Teams in game card is dynamic, reads the live in-game teams list and has no hard-coded six-team text")
    check('id="worldLink"' in dash_page and ":8771" in dash_page and 'id="worldLink"' in dash_page
          and 'href="http' not in dash_page.split("<script>", 1)[0].split("</head>", 1)[1] if "</head>" in dash_page else True,
          "stats dashboard keeps its own page and points to the World page on port 8771")
    devrun_src = (ROOT / "tools" / "devrun.py").read_text(encoding="utf-8")
    check("WORLD_PORT = 8771" in devrun_src and "def start_world_server" in devrun_src and 'sub.add_parser("world"' in devrun_src
          and "_start_world_quietly(WORLD_PORT, sim_port)" in devrun_src and "WORLD_PID" in devrun_src,
          "devrun starts/stops the World page on 8771 and offers a world subcommand")
    node = shutil.which("node")
    if node:
        for pname, page_html in (("world", sim_page), ("dashboard", dash_page)):
            if "<script>" in page_html and "</script>" in page_html:
                js = page_html.split("<script>", 1)[1].rsplit("</script>", 1)[0]
                js_path = tmp / (pname + "_page.js")
                js_path.write_text(js, encoding="utf-8")
                proc = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True, timeout=20)
                check(proc.returncode == 0, f"{pname} page JavaScript passes node --check: {proc.stderr[-300:]}")

    h_clock = [1_840_000_000.0]
    h_start = h_clock[0]
    h_save = tmp / "http_playersim.json"
    sim_http = playersim.PlayerSim(save_path=h_save, now_fn=lambda: h_clock[0])
    srv = playersim.create_server("127.0.0.1", 0, sim=sim_http)
    sim_port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, name="test-world-sim", daemon=True).start()
    base = f"http://127.0.0.1:{sim_port}"
    w_srv = None
    w_srv2 = None
    complete_cycles(sim_http, h_clock, h_start, 2)
    settle_races(sim_http, h_clock, attempts=8, step=2.0)
    # Put the clock in the evening of the current day so live pins are at the strips and the offline fallback is comparable.
    with sim_http.lock:
        sim_http.economy_at = h_clock[0] - 250.0
        sim_http.bot_race_at = h_clock[0] + 500.0
    h_clock[0] += 1.0
    sim_http._save("http rig ready")
    try:
        code, direct = http_json(base + "/world")
        check(code == 200 and direct.get("ok") is True and direct.get("source") == "live" and direct.get("sim_online") is True
              and len(direct.get("residents") or []) == 39 and len(direct.get("towns") or []) == 5
              and len(direct.get("venues") or []) == 30 and direct["clock"]["phase"]["id"] == "night"
              and direct.get("feed") and direct.get("standings") and len(direct["crews"]) == 6,
              f"GET /world on the simulator returns the live world payload (residents, map, feed, standings): phase={direct.get('clock', {}).get('phase', {}).get('id')}")
        code, dd = http_json(base + "/dashboard")
        check(code == 200 and dd.get("ok") is True and len(dd.get("racers") or []) == 39 and "world" not in dd
              and all(v["profit"] == v["ledger_profit"] for v in dd["racers"]) and "job_wage" not in dd["totals"]["category_totals"],
              "the existing /dashboard payload is unchanged in shape, balanced, and has no wage category")
        w_srv = world.create_server("127.0.0.1", 0, sim_url=base, save_path=h_save, timeout=0.8)
        w_base = f"http://127.0.0.1:{w_srv.server_address[1]}"
        threading.Thread(target=w_srv.serve_forever, name="test-world-page", daemon=True).start()
        code, ctype, html = http_get(w_base + "/")
        check(code == 200 and "text/html" in ctype and "Nitto City" in html and "Simulated World" in html
              and "The city after dark" in html and "Race Night" in html and "Resident spotlight" in html
              and "Town feed" in html and "Season archives" in html and "mock" in html.lower()
              and 'src="http' not in html and 'href="http' not in html and "<link" not in html,
              f"World page is self-contained HTML served at / with all main sections: status={code} bytes={len(html)}")
        code, wh = http_json(w_base + "/health")
        check(code == 200 and wh.get("ok") is True and wh.get("service") == "nitto-world" and wh.get("port") == w_srv.server_address[1],
              f"world health endpoint reports the nitto-world service: {wh}")
        code, live = http_json(w_base + "/data")
        live_ok = (code == 200 and live.get("source") == "live" and live.get("sim_online") is True and live.get("offline_reason") is None
                   and len(live.get("residents") or []) == 39 and live["clock"]["phase"]["id"] == "night"
                   and all("job" not in r for r in live["residents"])
                   and live["feed"] and live["feed"][0]["seq"] == direct["feed"][0]["seq"]
                   and [v["points"] for v in live["standings"]["week_points"]] == [v["points"] for v in direct["standings"]["week_points"]]
                   and live["totals"]["places_now"].get("strip") == 39)
        check(live_ok, f"world /data forwards the live simulator world snapshot (same feed/standings as /world): source={live.get('source')} phase={live.get('clock', {}).get('phase', {}).get('id')}")
        code404, _ct, _txt = http_get(w_base + "/nope")
        check(code404 == 404, f"unknown world route -> 404: {code404}")
        saved_live_at = json.loads(h_save.read_text(encoding="utf-8"))
    finally:
        srv.shutdown()
        srv.server_close()
    try:
        # Simulator is stopped now: same world server must serve the last saved world as OFFLINE.
        code, d2 = http_json(w_base + "/data")
        off_ok = (code == 200 and d2.get("source") == "save" and d2.get("sim_online") is False
                  and d2.get("offline_reason") == "Simulator not reachable" and len(d2.get("residents") or []) == 39
                  and d2["clock"]["phase"]["id"] == "night" and d2.get("saved_at") == saved_live_at["saved_at"]
                  and len(d2.get("race_nights") or []) == len(live.get("race_nights") or [])
                  and [v["points"] for v in d2["standings"]["week_points"]] == [v["points"] for v in live["standings"]["week_points"]]
                  and d2["feed"] and d2["feed"][0]["seq"] == live["feed"][0]["seq"]
                  and d2.get("notes") == live.get("notes"))
        check(off_ok, f"after the simulator stops, the world page serves the last saved world as OFFLINE: source={d2.get('source')} online={d2.get('sim_online')} reason={d2.get('offline_reason')}")
        code, ctype, html2 = http_get(w_base + "/")
        check(code == 200 and "Nitto City" in html2, "world page still loads while the simulator is off")
        code, d2b = http_json(w_base + "/data?again=1")
        check(code == 200 and d2b.get("source") == "save" and len(d2b.get("residents") or []) == 39, "offline world fallback is stable across repeated polls")
        off_direct = world.offline_world_snapshot(h_save, ROOT / "mock" / "world.json", ROOT / "mock" / "townlife.json", now=h_clock[0] + 5.0)
        check(off_direct["source"] == "save" and off_direct["sim_online"] is False and len(off_direct["residents"]) == 39
              and off_direct["clock"]["phase"]["id"] == "night" and off_direct["offline_reason"] == "Simulator offline",
              "offline world snapshot helper reads the same saved world directly")
        # Missing save: valid empty world page data, page still loads.
        w_srv2 = world.create_server("127.0.0.1", 0, sim_url="http://127.0.0.1:9", save_path=tmp / "missing.json", timeout=0.3)
        w2_base = f"http://127.0.0.1:{w_srv2.server_address[1]}"
        threading.Thread(target=w_srv2.serve_forever, name="test-world-empty", daemon=True).start()
        code, empty = http_json(w2_base + "/data")
        check(code == 200 and empty.get("ok") is True and empty.get("source") == "save" and empty.get("residents") == []
              and empty.get("clock") is None and "No simulation save found" in str(empty.get("message") or empty.get("offline_reason")),
              f"no save file and no simulator: valid empty offline world snapshot: {empty.get('message')}")
        code, ctype, html3 = http_get(w2_base + "/")
        check(code == 200 and "Nitto City" in html3, "world page loads even with no save file")
    finally:
        for s in (w_srv, w_srv2):
            if s is not None:
                s.shutdown()
                s.server_close()
finally:
    shutil.rmtree(tmp, ignore_errors=True)

if FAILS:
    print(f"\nWORLD FAILED: {len(FAILS)} problem(s)")
    sys.exit(1)
print("world: all checks passed")
