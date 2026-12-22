"""Offline checks for the standalone simulated-player server + HTTP mock integration.

Run:  python nitto1320/tools/test_playersim.py
Starts sim/playersim.py on an ephemeral localhost port, exercises its JSON API, then
constructs mock/server.py GameState with the real HttpPlayerSimClient so tournament
actions are proven to go through the separate service. No game client needed.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import economy  # noqa: E402
import playersim  # noqa: E402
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


def call(g: server.GameState, action: str, **params: object) -> str:
    return g.handle_http(action, {"action": [action]} | {k: [str(v)] for k, v in params.items()})


srv = playersim.create_server("127.0.0.1", 0)
port = srv.server_address[1]
thread = threading.Thread(target=srv.serve_forever, name="test-player-sim", daemon=True)
thread.start()
base = f"http://127.0.0.1:{port}"
sim_engine = srv.sim


def http_json(method: str, path: str, payload: dict | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


try:
    # ------------------------------------------------------------------ API
    code, health = http_json("GET", "/health")
    check(code == 200 and health.get("ok") and health.get("service") == "nitto-player-sim"
          and health.get("racers") == 39 and health.get("players") == 39
          and health.get("tournament_racers") == 31 and health.get("enabled") == [1, 2, 3]
          and health.get("economy_cycle_seconds") == 360 and health.get("economy_cycle") == 0,
          f"health summary (39 simulated racers, 31 on the tournament ladder): {code} {health}")

    code, data = http_json("GET", "/players")
    players = data.get("players") or []
    check(code == 200 and len(players) == 39 and players[0]["name"] == "TurboTrent",
          f"/players returns 39 simulated players: {len(players)}")
    check(all("pp" in p and len(p["pp"].split(",")) > 300 for p in players),
          "each simulated player carries its 30 Hz pp trace")
    dealer_models = {int(m["id"]): m for m in json.loads((ROOT / "mock" / "dealer.json").read_text(encoding="utf-8"))["models"]}
    starter_ids = [int(i) for i in json.loads((ROOT / "mock" / "newplayer.json").read_text(encoding="utf-8"))["starter_models"]]
    by_seed_id = {p["id"]: p for p in players}
    check(starter_ids == [13, 1, 47] and by_seed_id[5001]["style"] == "hustler" and by_seed_id[5001]["wallet"] == 0
          and by_seed_id[5002]["style"] == "grinder" and by_seed_id[5002]["wallet"] == 0
          and by_seed_id[5003]["style"] == "saver" and by_seed_id[5003]["wallet"] == 0
          and by_seed_id[5004]["style"] == "high_roller" and by_seed_id[5004]["wallet"] == 0
          and all(p.get("style_label") and p.get("strategy") and isinstance(p.get("wallet"), int)
                  and p.get("wallet") == 0 and p.get("sc") == 0 and p.get("cars_owned") == 1
                  and p.get("model") in starter_ids and p.get("location_id", 100) == 100
                  and float(p.get("weight")) == float(dealer_models[p["model"]]["weight"])
                  and p.get("color") in [str(x).upper() for x in dealer_models[p["model"]]["swatches"]]
                  for p in players)
          and len({p["style"] for p in players}) == 4 and len({p["model"] for p in players}) >= 2,
          "every rookie racer starts with $0, 0 SC, Toreno and one random starter car (model/colour from the fresh-account showroom): "
          f"{[(p['name'], p['style'], p['wallet'], p.get('model_name'), p.get('color')) for p in players[:4]]}")
    new_bots = by_seed_id
    expected_new = {
        5032: ("RevvinRhett", "hustler", "Acura Integra GSR"),
        5033: ("BurnoutBrody", "high_roller", "Scion tC"),
        5034: ("SixSpeedSyd", "grinder", "Scion tC"),
        5035: ("PitLanePia", "hustler", "Acura Integra GSR"),
        5036: ("DriftDella", "saver", "Acura Integra GSR"),
        5037: ("RedeyeRico", "high_roller", "Nissan Sentra SE-R"),
        5038: ("LugnutLena", "grinder", "Nissan Sentra SE-R"),
        5039: ("FlagDropFinn", "saver", "Acura Integra GSR"),
    }
    check(all(rid in new_bots and new_bots[rid]["name"] == vals[0] and new_bots[rid]["style"] == vals[1]
              and new_bots[rid]["wallet"] == 0 and new_bots[rid]["sc"] == 0
              and new_bots[rid]["model_name"] == vals[2] and new_bots[rid]["car_id"] == 90000 + rid - 5000
              and new_bots[rid].get("tournament") is False and new_bots[rid].get("cars_owned") == 1
              for rid, vals in expected_new.items())
          and all(by_seed_id[rid].get("tournament") is True for rid in range(5001, 5032))
          and len({new_bots[rid]["style"] for rid in expected_new}) == 4,
          f"the 8 new Strip regulars 5032-5039 are extra lobby/economy bots (tournament=false) with $0, 0 SC, styles and starter cars: {[(rid, new_bots[rid]['name'], new_bots[rid]['style'], new_bots[rid]['wallet']) for rid in expected_new]}")
    code, data = http_json("GET", "/players?car_id=90037")
    check(code == 200 and (data.get("player") or {}).get("name") == "RedeyeRico",
          "/players?car_id=90037 finds rookie bot RedeyeRico")

    code, data = http_json("GET", "/players/5004")
    nora = data.get("player") or {}
    check(code == 200 and nora.get("name") == "NitroNora" and nora.get("bt") == 15.545
          and nora.get("rt") == 0.775 and nora.get("et") == 15.752 and len(nora.get("pp", "").split(",")) == 482,
          f"/players/5004 NitroNora stats + corrected 482-tick trace: {nora.get('name')} {len(nora.get('pp','').split(','))}")

    code, data = http_json("GET", "/players?car_id=90004")
    check(code == 200 and (data.get("player") or {}).get("id") == 5004,
          "/players?car_id=90004 finds NitroNora by virtual car id")
    code, bad = http_json("GET", "/players/999999")
    check(code == 404 and bad.get("ok") is False, "/players/unknown -> 404")
    code, bad = http_json("GET", "/players/not-a-number")
    check(code == 400 and bad.get("ok") is False, "/players/bad-id -> 400")

    # Cycle 4 lobby roster once the Strip regulars are funded (test rig: $1,000 each, so
    # the style-weighted roll decides). Rookies start at $0, so the real opening lobby is
    # empty and cycle 1 is all tournaments (see test_rookies.py / test_bot_races.py).
    with sim_engine.lock:
        for rid in economy.STRIP_REGULAR_IDS:
            sim_engine.by_id[rid]["wallet"] = 1000
    sim_engine.economy_cycle = 3
    sim_engine.bot_race_at = time.time() + 36000.0
    code, data = http_json("GET", "/rivals/players")
    rivals = data.get("players") or []
    cycle4_lobby = [5001, 5004, 5006, 5007, 5032, 5033, 5035, 5037, 5039]
    expected_wallets = {5001: 1000, 5004: 1000, 5006: 1000, 5007: 1000,
                        5032: 1000, 5033: 1000, 5035: 1000, 5037: 1000, 5039: 1000}
    check(code == 200 and [p["id"] for p in rivals] == cycle4_lobby
          and rivals[0]["name"] == "TurboTrent" and rivals[0].get("sc") == 0
          and sum(1 for p in rivals if p.get("in_queue") is True) == 6
          and sum(1 for p in rivals if p.get("spectating") is True) == 3
          and [p["id"] for p in rivals if p.get("in_queue")] == cycle4_lobby[:6]
          and [p["id"] for p in rivals if p.get("spectating")] == cycle4_lobby[6:]
          and all(p.get("wallet") == expected_wallets[p["id"]] and p.get("lobby") == "Rivals Strip"
                  and p.get("activity") == "rivals" and p.get("in_lobby") is True
                  and p.get("sc") == 0 for p in rivals),
          f"/rivals/players lists the 9 cycle-4 lobby bots split into 6 queued racers and 3 idle spectators with $0 SC and the rigged wallets: {[(p['name'], p.get('in_queue'), p.get('sc'), p.get('wallet')) for p in rivals]}")
    code, data = http_json("GET", "/players/5034")
    check(code == 200 and (data.get("player") or {}).get("name") == "SixSpeedSyd"
          and (data.get("player") or {}).get("activity") == "tournament"
          and (data.get("player") or {}).get("in_lobby") is False,
          f"/players/5034 SixSpeedSyd is a Strip regular in a tournament this cycle, not in the lobby: {data.get('player', {}).get('activity')}")
    code, data = http_json("GET", "/players/5008")
    check(code == 200 and (data.get("player") or {}).get("activity") == "tournament"
          and (data.get("player") or {}).get("in_lobby") is False,
          f"/players/5008 RedlineRhea is in a tournament this cycle, not in the lobby: {data.get('player', {}).get('activity')}")
    code, hdata = http_json("GET", "/health")
    check(code == 200 and hdata.get("rivals_lobby_ids") == cycle4_lobby
          and hdata.get("bot_race_gap_seconds") == [30, 60] and hdata.get("bot_race_seq") == 0
          and hdata.get("current_cycle") == 4,
          f"/health reports current cycle, lobby roster and bot-race settings: {hdata}")
    code, up = http_json("GET", "/rivals/upcoming?limit=4")
    up_races = up.get("races") or []
    up_pairs = [(r["r1"]["id"], r["r2"]["id"]) for r in up_races]
    up_ids = [rid for pair_ids in up_pairs for rid in pair_ids]
    check(code == 200 and up.get("ok") is True and up.get("seq") == 0 and up.get("cycle") == 4
          and up.get("lobby_ids") == cycle4_lobby and len(up_races) == 3
          and up.get("queued_ids") == cycle4_lobby[:6]
          and up.get("spectator_ids") == cycle4_lobby[6:]
          and len(set(up_pairs)) == 3 and len(set(up_ids)) == 6
          and set(up_ids) == set(up.get("queued_ids") or [])
          and all(r["seq"] > 0 for r in up_races)
          and all(r["r1"]["id"] in up["queued_ids"] and r["r2"]["id"] in up["queued_ids"]
                  and r["r1"]["id"] != r["r2"]["id"] and r["stake"] >= 15
                  and r["r1"].get("car_id", 0) >= 90001 for r in up_races),
          f"/rivals/upcoming previews 3 disjoint bot races from the 6 queued lobby bots, with 3 spectators excluded: {up_pairs}")
    code, bad = http_json("GET", "/rivals/upcoming?limit=0")
    check(code == 400 and bad.get("ok") is False, "/rivals/upcoming?limit=0 -> 400")
    code, bad = http_json("GET", "/rivals/upcoming?limit=oops")
    check(code == 400 and bad.get("ok") is False, "/rivals/upcoming?limit=oops -> 400")

    code, data = http_json("GET", "/tournaments")
    check(code == 200 and sorted((data.get("tournaments") or {}).keys()) == ["1", "2", "3"],
          "/tournaments lists the three events")
    code, data = http_json("GET", "/tournaments/1")
    check(code == 200 and data["tournament"]["enabled"] is True and data["tournament"]["round_prize"] == 100
          and data["tournament"]["first_prize"] == 100 and data["tournament"]["rounds"] == 5,
          "/tournaments/1 Amateur enabled at $100 per round win (5 rounds, $500 champion total)")
    code, data = http_json("GET", "/tournaments/2")
    check(code == 200 and data["tournament"]["enabled"] is True and data["tournament"]["round_prize"] == 80
          and data["tournament"]["first_prize"] == 800 and data["tournament"]["stack_first_prize"] is True,
          "/tournaments/2 Sport enabled at $80 per win, $800 first purse stacked on the final")
    code, data = http_json("GET", "/tournaments/3")
    check(code == 200 and data["tournament"]["enabled"] is True and data["tournament"]["round_prize"] == 150
          and data["tournament"]["first_prize"] == 2000 and data["tournament"]["stack_first_prize"] is True,
          "/tournaments/3 Pro enabled at $150 per win, $2,000 first purse stacked on the final")
    code, bad = http_json("GET", "/tournaments/99")
    check(code == 404, "/tournaments/99 -> 404")

    # Match scoring: bracket (NitroNora scored total 0.775 + 0.207 = 0.982), heads-up, pinks, red light, breakout.
    code, res = http_json("POST", "/match", {
        "opponent_id": 5004, "player_bt": 16.0, "player_rt": 0.99, "player_et": 16.5,
    })
    check(code == 200 and res.get("win") is False and res.get("reason") == "slower dial-in total"
          and res.get("player_total") == 1.49 and res.get("opponent_total") == 0.982,
          f"bracket loss vs NitroNora: {res}")
    code, res = http_json("POST", "/match", {
        "opponent_id": 5004, "mode": "heads_up", "player_rt": 0.5, "player_et": 15.0,
    })
    check(code == 200 and res.get("win") is True and res.get("mode") == "heads_up", f"heads-up win: {res}")
    code, res = http_json("POST", "/match", {
        "opponent_id": 5004, "mode": "heads_up", "player_rt": 0.5, "player_et": 16.1,
    })
    check(code == 200 and res.get("win") is False, f"heads-up loss: {res}")
    code, res = http_json("POST", "/match", {
        "opponent_id": 5004, "mode": "pink_slips", "player_rt": -1.0, "player_et": 10.0,
    })
    check(code == 200 and res.get("win") is False and res.get("reason") == "foul/red light",
          f"pinks red light loses: {res}")
    code, res = http_json("POST", "/match", {
        "opponent_id": 5004, "player_bt": 16.0, "player_rt": 0.5, "player_et": 15.9,
    })
    check(code == 200 and res.get("win") is False and res.get("reason") == "breakout",
          f"bracket breakout loses: {res}")
    code, res = http_json("POST", "/match", {"opponent_id": 99999, "mode": "heads_up", "player_rt": 0.5, "player_et": 13.0})
    check(code == 404 and res.get("ok") is False, "match unknown opponent -> 404")
    code, res = http_json("POST", "/match", {"opponent_id": 5004, "player_rt": 0.5, "player_et": -2})
    check(code == 400 and res.get("ok") is False, "match bad telemetry -> 400")

    # Street Credit is scored only when requested (Rivals races), with the same symmetric
    # Elo rule for both racers; the simulated racer's stored SC is updated too. Rig this
    # bot to an established 2,140 SC (rookies start at 0) to check the Novice-vs-Pro math.
    with sim_engine.lock:
        sim_engine.by_id[5004]["sc"] = 2140
    code, before = http_json("GET", "/players/5004")
    opp_sc_before = before["player"]["sc"]
    code, res = http_json("POST", "/match", {
        "opponent_id": 5004, "mode": "heads_up", "player_rt": 0.5, "player_et": 12.8,
        "street_cred": True, "player_sc": 850, "bet": 0, "crowd": 7,
    })
    check(code == 200 and res.get("win") is True and res.get("opponent_sc_before") == opp_sc_before
          and res.get("player_sc_delta") == 23 and res.get("opponent_sc_delta") == -23
          and res.get("opponent_sc_after") == opp_sc_before - 23 and res.get("sc_stake") == 23
          and res.get("player_level") == "Novice" and res.get("opponent_level") == "Pro",
          f"/match street_cred scores an Elo-style SC transfer (Novice 850 beats Pro 2140 -> +23/-23): {res}")
    code, after = http_json("GET", "/players/5004")
    check(code == 200 and after["player"]["sc"] == opp_sc_before - 23,
          f"POST /match persists the simulated racer's new SC in the sim server: {after['player']['sc']}")
    code, res = http_json("POST", "/match", {
        "opponent_id": 5004, "mode": "heads_up", "player_rt": 0.5, "player_et": 12.8,
    })
    code, after2 = http_json("GET", "/players/5004")
    check(code == 200 and "player_sc_delta" not in res and after2["player"]["sc"] == after["player"]["sc"],
          "tournament-style /match without street_cred leaves simulated racer SC untouched")

    # A Rivals money wager settles against the simulated racer's wallet too: human win pays
    # the human from NitroNora's wallet, human loss pays NitroNora, and both persist.
    code, before_w = http_json("GET", "/players/5004")
    wallet0 = before_w["player"]["wallet"]
    code, res = http_json("POST", "/match", {
        "opponent_id": 5004, "mode": "heads_up", "player_rt": 0.5, "player_et": 12.8,
        "street_cred": True, "player_sc": 2140, "bet": 999, "crowd": 7,
    })
    check(code == 200 and res.get("win") is True and res.get("opponent_wallet_before") == wallet0
          and res.get("opponent_wallet_delta") == -999 and res.get("opponent_wallet_after") == wallet0 - 999,
          f"human money win takes the $999 stake from the bot's wallet: {res.get('opponent_wallet_before')} -> {res.get('opponent_wallet_after')}")
    code, mid_w = http_json("GET", "/players/5004")
    code, res = http_json("POST", "/match", {
        "opponent_id": 5004, "mode": "heads_up", "player_rt": 0.5, "player_et": 17.0,
        "street_cred": True, "player_sc": 2140, "bet": 50, "crowd": 7,
    })
    check(code == 200 and res.get("win") is False and res.get("opponent_wallet_delta") == 50
          and res.get("opponent_wallet_after") == mid_w["player"]["wallet"] + 50,
          f"human money loss pays the $50 stake into the bot's wallet: {res.get('opponent_wallet_before')} -> {res.get('opponent_wallet_after')}")
    code, end_w = http_json("GET", "/players/5004")
    check(code == 200 and end_w["player"]["wallet"] == wallet0 - 999 + 50,
          f"bot wallet changes persist in the player-sim server: {end_w['player']['wallet']}")
    # A free/pink-slip match (bet 0 or -1) leaves wallets alone.
    code, res = http_json("POST", "/match", {
        "opponent_id": 5004, "mode": "heads_up", "player_rt": 0.5, "player_et": 12.8,
        "street_cred": True, "player_sc": 2140, "bet": 0, "crowd": 7,
    })
    check(code == 200 and "opponent_wallet_delta" not in res, "friendly Rivals match leaves bot wallet untouched")

    # ---------------------------------------------------- game mock over HTTP
    g = server.GameState(sim=server.HttpPlayerSimClient(base, timeout=2.0))
    check(g.sim.service_label == base and g.ct_sim_error is None
          and len(g.ct_racers) == 31 and sorted(g.ct_tournaments) == [1, 2, 3],
          f"GameState caches roster/tournaments from the HTTP sim server: {g.ct_sim_error}")
    ok_sc, _ = g.dev_update({"sc": 5500})
    lx = g.login_xml()
    check(ok_sc and g.sc == 5500 and 'sc="5500"' in lx
          and '<sclevels id="sclevels">' in lx and 'id="Noob" sc="100"' in lx
          and 'id="Legend" sc="999999999"' in lx and 'id="Stage 1" sc="6250"' in lx,
          "dev_update sc reaches the login row (Pink Slips button at 5000+) and login XML has the SC level ladder")

    r = call(g, "ctgr")
    check(prop(r, "s") == "1" and r.count("<c ") == 31 and 'u="TurboTrent"' in r and 'hp="161"' in r,
          f"ctgr over HTTP sim returns 31 rookie racer nodes: {r[:100]}")
    check(prop(call(g, "ctjt", ctid=2), "s") == "1", "ctjt over HTTP sim: Sport enabled -> s=1")
    check(prop(call(g, "ctjt", ctid=3), "s") == "1", "ctjt over HTTP sim: Pro enabled -> s=1")
    check(prop(call(g, "ctjt", ctid=1), "s") == "1", "ctjt over HTTP sim: Amateur -> s=1")
    g.ct_key = "482"
    r = call(g, "ctct", k="482", acid="1", bt="13.0")
    check(prop(r, "s") == "1" and r.startswith('"s",1,"d",\'<n2 r="2600"'), "ctct accepts qualifying entry using HTTP sim")
    r = call(g, "ctrt", caid=5001)
    check(prop(r, "s") == "1" and prop(r, "b") == "-2.545" and 'cid="5001"' in r and 'bt="15.545"' in r
          and 'pp="' in r and len(re.search(r'pp="([^"]*)"', r).group(1).split(",")) > 300,
          f"ctrt over HTTP sim returns opponent XML + trace: {r[:160]}")
    # TurboTrent total = 0.883 + 15.706 - 15.545 = 1.044; player 0.2 + 13.0 - 13.0 = 0.2 -> win $100.
    r = call(g, "ctst", rt="0.200", et="13.000", ts="80.00")
    check(prop(r, "s") == "1" and '<result w="1" b="100"/>' in r and g.money == 25100
          and g.ct_run["rounds_won"] == 1 and g.ct_run["opponent"] is None,
          f"ctst win over HTTP sim pays $100: {r} money={g.money}")

    # Reload pulls the sim's fresh roster; reload_config on the game server also calls POST /reload.
    g.ct_run = {"ctid": 1}
    ok, res = g.reload_config()
    check(ok and len(g.ct_racers) == 31 and g.ct_run is None, "reload_config refreshes roster from HTTP sim and resets run")

    # Sim server down: game still constructs and tournament actions degrade to s=0 (no crash).
    dead = server.GameState(sim=server.HttpPlayerSimClient("http://127.0.0.1:1", timeout=0.2))
    check(len(dead.ct_racers) == 0 and dead.ct_sim_error, "GameState tolerates an unreachable sim server")
    check(call(dead, "ctgr") == '"s",0', "ctgr with sim unreachable -> s=0")
    check(call(dead, "ctjt", ctid=1) == '"s",0', "ctjt with sim unreachable -> s=0")
finally:
    srv.shutdown()
    srv.server_close()

if FAILS:
    print(f"PLAYER SIM FAILED: {len(FAILS)} check(s) failed")
    sys.exit(1)
print("PLAYER SIM OK: separate simulated-player HTTP server serves roster/players/tournaments/scoring; mock GameState delegates over HTTP")
