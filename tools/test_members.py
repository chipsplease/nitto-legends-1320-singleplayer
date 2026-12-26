"""Milestone 53: all simulated players are club members by default.

Run:  python tools/test_members.py

Checks:
- roster generator and base config: every simulated racer is member=True;
- PlayerSim load/save: old saves without the flag migrate to member=True, the
  flag round-trips, an explicit member=False is kept as an override;
- /players, /rivals/players and the dashboard snapshot carry member=True;
- member Used Cars rates for bots (listing $25, sale 3%, trade $50) and the
  non-member rates for an explicit member=False bot ($50, 5%, $100);
- mock Rivals: member role -> green chat (c=6, #008000) and room user-list
  ms=1; Team Rivals match racers are members; Viewer getuser row mb=1 for
  members (sims and member accounts) and mb=0 for a non-member account.
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for sub in ("sim", "mock"):
    if str(ROOT / sub) not in sys.path:
        sys.path.insert(0, str(ROOT / sub))

import carparts  # noqa: E402
import garage  # noqa: E402
import playersim  # noqa: E402
import rivals  # noqa: E402
import roster  # noqa: E402
import server  # noqa: E402
import usedcars as uc  # noqa: E402
import viewer  # noqa: E402

CHECKS = 0
FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def fresh_sim(prefix: str = "nitto_members_", usedcars_enabled: bool = False):
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    clock = [1_800_000_000.0]
    sim = playersim.PlayerSim(save_path=tmp / "sim.json", now_fn=lambda: clock[0],
                              buy_parts=False, usedcars_enabled=usedcars_enabled)
    return sim, clock, tmp


def set_main(sim, racer: dict, mid: int) -> None:
    raw = sim.dealer_models.get(mid) or {}
    racer["model"] = int(mid)
    racer["model_name"] = uc.model_name(sim.dealer_models, mid)
    racer["stock_weight"] = float(raw.get("weight", 3000) or 3000)
    racer["stock_hp"] = float(uc.model_power(sim.dealer_models, mid)[0])
    racer["parts_fitted"] = []
    carparts.apply_stats_to_racer(racer, sim.parts_catalog)


def give_spare(sim, racer: dict, mid: int, color: str = "C62828", slot: int | None = None) -> dict:
    if slot is None:
        used_slots = {int(g.get("slot", 0) or 0) for g in (racer.get("garage") or []) if isinstance(g, dict)}
        slot = max(used_slots, default=0) + 1
    entry = {"slot": int(slot), "car_id": garage.spare_car_id(int(racer["id"]), int(slot)),
             "model": int(mid), "model_name": uc.model_name(sim.dealer_models, mid), "color": color}
    racer.setdefault("garage", []).append(entry)
    racer["cars_owned"] = 1 + len(racer["garage"])
    return entry


def active_for(sim, kind: str, ident) -> list[dict]:
    return [lst for lst in sim.usedcar_listings.values()
            if lst.get("status") == "listed" and lst.get("seller_kind") == kind
            and str(lst.get("seller_id")) == str(ident)]


def account_listing(sim, model: int, price: int, seller_id: str = "1", seller_name: str = "Tester",
                    trades: bool = True, color: str = "1565C0") -> dict:
    payload = {
        "seller_kind": "account", "seller_id": seller_id, "seller_name": seller_name, "model": model,
        "model_name": uc.model_name(sim.dealer_models, model), "color": color, "price": price,
        "private": False, "password": "", "trades": trades,
        "car_xml": f'<car ci="{model}" c="{color}"><parts/><decals/></car>',
        "engine_type": uc.engine_type_for_model(sim.dealer_models, model),
        "hp": 100, "tq": 90, "source_car_id": 99, "fee_paid": 50,
    }
    res = sim.usedcar_create_account(payload)
    check(bool(res.get("ok")), f"account listing helper creates listing (model {model}): {res}")
    return res.get("listing") or {}


# ====================================================================== roster + base config
gen = roster.generate_rookies(roster.DEFAULT_SEED)
check(len(gen["racers"]) == 100 and all(r.get("member") is True for r in gen["racers"]),
      f"roster generator marks all 100 simulated racers member=True: {sum(1 for r in gen['racers'] if r.get('member') is True)}/100")
check(roster.MEMBER_BY_DEFAULT is True, "roster module default is member=True")

tmp_roster = Path(tempfile.mkdtemp(prefix="nitto_members_roster_"))
try:
    cfg_tmp = tmp_roster / "tournaments.json"
    shutil.copyfile(ROOT / "sim" / "tournaments.json", cfg_tmp)
    written = roster.write_roster(cfg_tmp, seed=roster.DEFAULT_SEED)
    cfg_after = json.loads(cfg_tmp.read_text(encoding="utf-8"))
    check(len(cfg_after["racers"]) == 100 and all(r.get("member") is True for r in cfg_after["racers"])
          and cfg_after["rookie_roster"].get("member") is True
          and sum(1 for r in cfg_after["racers"] if r.get("tournament", True)) == 31,
          "write_roster stores member=True on every racer and in the rookie_roster note, keeping the 31-seat ladder")
finally:
    shutil.rmtree(tmp_roster, ignore_errors=True)

base_cfg = json.loads((ROOT / "sim" / "tournaments.json").read_text(encoding="utf-8"))
check(len(base_cfg["racers"]) == 100 and all(r.get("member") is True for r in base_cfg["racers"]),
      "sim/tournaments.json base config marks all 100 racers member=True")

# ====================================================================== PlayerSim load / save / migration
sim, clock, tmp = fresh_sim()
try:
    check(len(sim.racers) == 100 and all(r.get("member") is True for r in sim.racers),
          "base config loads all 100 racers as members")
    stripped = copy.deepcopy(base_cfg)
    for r in stripped["racers"]:
        r.pop("member", None)
    sim.load_config(stripped)
    check(all(r.get("member") is True for r in sim.racers),
          "a config without member keys loads all 100 racers as members by default")
    check(all(p.get("member") is True for p in sim.players()),
          "/players rows carry member=True for every simulated player")
    exported = sim.export_state()
    check(all(r.get("member") is True for r in exported["config"]["racers"]),
          "saved config stores member=True on every racer")
    dash = sim.dashboard()
    check(len(dash.get("racers") or []) == 100 and all(r.get("member") is True for r in dash["racers"]),
          "dashboard snapshot racer rows carry member=True (Viewer directory source)")

    # Old save without the flag: strip member from the saved config and reload.
    old_state = copy.deepcopy(exported)
    for r in old_state["config"]["racers"]:
        r.pop("member", None)
    old_path = tmp / "old_sim.json"
    old_path.write_text(json.dumps(old_state), encoding="utf-8")
    sim_old = playersim.PlayerSim(save_path=old_path, now_fn=lambda: clock[0],
                                  buy_parts=False, usedcars_enabled=False)
    check(all(r.get("member") is True for r in sim_old.racers),
          "an old save without member flags migrates every racer to member=True")
    sim_old._save("members migration check")
    saved_again = json.loads(old_path.read_text(encoding="utf-8"))
    check(all(r.get("member") is True for r in saved_again["config"]["racers"]),
          "the migrated save writes member=True back to disk")

    # Explicit override: a racer marked member=False stays a non-member.
    override_cfg = copy.deepcopy(exported["config"])
    for r in override_cfg["racers"]:
        if int(r["id"]) == 5002:
            r["member"] = False
    sim.load_config(override_cfg)
    check(sim.by_id[5002].get("member") is False
          and sum(1 for r in sim.racers if r.get("member") is True) == 99,
          "explicit member=False is kept for that racer while the other 99 stay members")
    check(sim.player(5002).get("member") is False and sim.player(5001).get("member") is True,
          "/players reports the explicit non-member override and the member default")
    check(sim._racer_is_member({}) is True and sim._racer_is_member(None) is False
          and sim._racer_is_member({"member": False}) is False,
          "_racer_is_member defaults missing flags to True and honours an explicit False")
    # Rivals lobby rows (when any are planned) carry the same flag.
    sim.load_config(exported["config"])
    for r in sim.racers:
        r["wallet"] = 5000
    lobby = sim.rivals_players()
    check(isinstance(lobby, list) and all(p.get("member") is True for p in lobby),
          f"/rivals/players lobby rows carry member=True: {len(lobby)} lobby bots")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ====================================================================== Used Cars member rates for bots
sim_u, clock_u, tmp_u = fresh_sim("nitto_members_uc_", usedcars_enabled=True)
try:
    cfg_u = sim_u.usedcar_cfg
    check(uc.listing_fee(cfg_u, True) == 25 and uc.listing_fee(cfg_u, False) == 50
          and uc.trade_fee(cfg_u, True) == 50 and uc.trade_fee(cfg_u, False) == 100
          and uc.sale_fee(cfg_u, 3000, True) == 90 and uc.sale_fee(cfg_u, 3000, False) == 150,
          f"world.json usedcar fees: member $25 listing / 3% sale / $50 trade vs $50 / 5% / $100: {cfg_u}")
    sim_u.usedcar_next_buy_at = {int(r["id"]): clock_u[0] + 10 ** 6 for r in sim_u.racers}

    # Member bot (default): lists at $25, sells at 3%.
    r = sim_u.by_id[5002]
    set_main(sim_u, r, 1)
    give_spare(sim_u, r, 13, "C62828", 1)
    give_spare(sim_u, r, 62, "E0E0E0", 2)
    r["wallet"] = 3000
    clock_u[0] += 1
    sim_u.tick()
    listed = active_for(sim_u, "bot", 5002)
    check(len(listed) == 1 and listed[0]["fee_paid"] == 25 and int(r["wallet"]) == 2975,
          f"member bot pays the $25 member listing fee: fee_paid={listed[0]['fee_paid'] if listed else None} wallet={r['wallet']}")
    lid = listed[0]["id"]
    price = int(listed[0]["price"])
    res = sim_u.usedcar_buy(lid, "account", "1", "Tester", "")
    sold = sim_u.usedcar_listings[lid]
    member_sale = uc.sale_fee(cfg_u, price, True)
    check(res.get("ok") and member_sale == round(price * 0.03) and sold["sale_fee"] == member_sale
          and sold["proceeds"] == price - member_sale
          and int(r["wallet"]) == 2975 + price - member_sale,
          f"member bot seller pays the 3% member commission: price {price}, fee {sold['sale_fee']}, wallet {r['wallet']}")

    # Explicit non-member bot: lists at $50, sells at 5%.
    sim_n, clock_n, tmp_n = fresh_sim("nitto_members_uc_nm_", usedcars_enabled=True)
    try:
        sim_n.usedcar_next_buy_at = {int(x["id"]): clock_n[0] + 10 ** 6 for x in sim_n.racers}
        rn = sim_n.by_id[5002]
        rn["member"] = False
        set_main(sim_n, rn, 1)
        give_spare(sim_n, rn, 13, "C62828", 1)
        give_spare(sim_n, rn, 62, "E0E0E0", 2)
        rn["wallet"] = 3000
        clock_n[0] += 1
        sim_n.tick()
        listed_n = active_for(sim_n, "bot", 5002)
        check(len(listed_n) == 1 and listed_n[0]["fee_paid"] == 50 and int(rn["wallet"]) == 2950,
              f"explicit non-member bot pays the $50 standard listing fee: fee_paid={listed_n[0]['fee_paid'] if listed_n else None} wallet={rn['wallet']}")
        lid_n = listed_n[0]["id"]
        price_n = int(listed_n[0]["price"])
        res_n = sim_n.usedcar_buy(lid_n, "account", "1", "Tester", "")
        sold_n = sim_n.usedcar_listings[lid_n]
        std_sale = uc.sale_fee(sim_n.usedcar_cfg, price_n, False)
        check(res_n.get("ok") and std_sale == round(price_n * 0.05) and sold_n["sale_fee"] == std_sale
              and int(rn["wallet"]) == 2950 + price_n - std_sale,
              f"explicit non-member bot seller pays the 5% standard commission: price {price_n}, fee {sold_n['sale_fee']}, wallet {rn['wallet']}")
    finally:
        shutil.rmtree(tmp_n, ignore_errors=True)

    # Trade fee: member bot pays $50, explicit non-member bot pays $100.
    for member_flag, want_fee in ((True, 50), (False, 100)):
        sim_t, clock_t, tmp_t = fresh_sim("nitto_members_uc_trade_", usedcars_enabled=True)
        try:
            sim_t.usedcar_next_buy_at = {int(x["id"]): clock_t[0] + 10 ** 6 for x in sim_t.racers}
            rt = sim_t.by_id[5002]
            rt["member"] = member_flag
            set_main(sim_t, rt, 1)
            give_spare(sim_t, rt, 13)
            rt["wallet"] = 3000
            clock_t[0] += 1
            sim_t.tick()
            target = active_for(sim_t, "bot", 5002)[0]
            offer = account_listing(sim_t, 47, 3000, trades=True)
            tr = sim_t.usedcar_trade_request(offer["id"], target["id"], "1", "Tester", "")
            clock_t[0] += 2
            sim_t.tick()
            trade = list(sim_t.usedcar_trades.values())[0]
            listing_fee = uc.listing_fee(sim_t.usedcar_cfg, member_flag)
            check(tr.get("ok") and trade["status"] == "traded" and trade.get("fee") == want_fee
                  and int(rt["wallet"]) == 3000 - listing_fee - want_fee,
                  f"member={member_flag} bot trade fee is ${want_fee}: status={trade['status']} fee={trade.get('fee')} wallet={rt['wallet']}")
        finally:
            shutil.rmtree(tmp_t, ignore_errors=True)
finally:
    shutil.rmtree(tmp_u, ignore_errors=True)

# ====================================================================== mock Rivals: member role, colours, user list
check(rivals.player_chat_role({"member": True}) == "member"
      and rivals.player_chat_role({"member": False}) == "player"
      and rivals.player_chat_role({}) == "player"
      and rivals.player_chat_role({"member": True, "role": "admin"}) == "admin"
      and rivals.player_chat_role({"member": True, "role": "player"}) == "player",
      "player_chat_role: member=True -> member; explicit role/admin flags still win")
check(rivals.MEMBER_STATUS_BY_ROLE == {"player": 0, "member": 1, "admin": 2}
      and rivals.CHAT_CLASS_BY_ROLE["member"] == 6 and rivals.CHAT_TEXT_COLOR["member"] == "#008000",
      "member role maps to user-list status 1 and green chat class 6 (#008000)")

sim_m, clock_m, tmp_m = fresh_sim()
try:
    real_bot = sim_m.players()[0]
    check(rivals.player_chat_role(real_bot) == "member",
          f"a real simulated player record from /players resolves to the member role: {real_bot.get('name')} member={real_bot.get('member')}")
    svc = rivals.RivalsService()
    sink: list[list[tuple[str, object]]] = []
    cq = rivals.RivalsClient(lambda fields: sink.append(list(fields)), lambda *a: None, svc)
    cq.send_gc(real_bot["name"], "member bot line", role=rivals.player_chat_role(real_bot))
    gc = {str(k): v for k, v in sink[-1]}
    check(str(gc.get("ac")) == "GC" and str(gc.get("c")) == "6"
          and '<font color="#008000">' in str(gc.get("u")) and str(gc.get("m")) == "member bot line</font>",
          f"bot chat line is sent as member green (c=6, #008000): {gc}")
    attrs = cq._sim_user_attrs(real_bot)
    check(attrs["ms"] == 1 and attrs["un"] == real_bot["name"],
          f"room user-list attrs give a simulated player ms=1 (member): {attrs}")
    cq.close()

    # Team Rivals match racers are simulated players and carry member=True.
    parts = rivals.TeamRivalsDirector.race_participants({"matches": [
        {"a": {"id": 5003, "name": "ClutchCody", "team_id": 4, "car_id": 90003},
         "b": {"id": 5011, "name": "SleeperSeth", "team_id": 9, "car_id": 90011}}]})
    check(len(parts) == 2 and all(p.get("member") is True and rivals.player_chat_role(p) == "member" for p in parts),
          f"Team Rivals match racers are members: {[(p['id'], p.get('member'), rivals.player_chat_role(p)) for p in parts]}")
finally:
    shutil.rmtree(tmp_m, ignore_errors=True)

# ====================================================================== Viewer / getuser membership row
entries = viewer.build_directory(
    [{"id": 5001, "name": "TurboTrent", "sc": 10, "location_id": 100},
     {"id": 5002, "name": "BlazinBella", "sc": 20, "location_id": 100, "member": False}],
    [{"id": "1", "name": "Tester", "sc": 5},
     {"id": "2", "name": "MemberTester", "sc": 6, "member": True}])
by_id = {e["id"]: e for e in entries}
check(by_id["5001"]["member"] is True and by_id["5002"]["member"] is False
      and by_id["1"]["member"] is False and by_id["2"]["member"] is True,
      f"Viewer directory: sims default to member, explicit flags and human accounts keep their own: {[(e['id'], e['member']) for e in entries]}")
mb = {e["id"]: ET.fromstring(viewer.user_xml(e)).find("row").attrib.get("mb") for e in entries}
check(mb == {"5001": "1", "5002": "0", "1": "0", "2": "1"},
      f"Viewer user row mb is 1 for members and 0 for non-members: {mb}")

g = server.GameState(sim=server.EmbeddedPlayerSim())
g.member = False
ents = g._viewer_entries([g])
sim_ents = [e for e in ents if e.get("kind") == "sim"]
human_ent = next(e for e in ents if e.get("kind") == "human")
check(len(sim_ents) == 100 and all(e.get("member") is True for e in sim_ents) and human_ent.get("member") is False,
      f"server Viewer directory: all 100 simulated players are members, non-member Tester is not: sims={len(sim_ents)} human={human_ent.get('member')}")


def grab_d(reply: str) -> str:
    """Pull the single-quoted d field out of a mock property-list reply."""
    marker = '"d",'
    i = reply.find(marker)
    if i < 0:
        return ""
    j = i + len(marker)
    if j >= len(reply) or reply[j] != "'":
        return ""
    end = reply.find("'", j + 1)
    return reply[j + 1:end] if end > j else ""


def getuser_row(gs, tid: str) -> dict:
    reply = gs.handle_http("getuser", {"tid": [tid]}, accounts=[gs])
    xml = grab_d(reply)
    row = ET.fromstring(xml).find("row") if xml else None
    return dict(row.attrib) if row is not None else {}


row_sim = getuser_row(g, "5035")
row_human = getuser_row(g, "1")
g.member = True
row_member = getuser_row(g, "1")
check(row_sim.get("mb") == "1" and row_sim.get("u") == "PitLanePia",
      f"getuser for a simulated player reports mb=1 (member): {row_sim}")
check(row_human.get("mb") == "0" and row_member.get("mb") == "1",
      f"getuser for the local account follows its own member flag (False -> mb=0, True -> mb=1): {row_human.get('mb')} -> {row_member.get('mb')}")

print(f"test_members: {CHECKS} checks, {len(FAILS)} FAILED")
if FAILS:
    sys.exit(1)
