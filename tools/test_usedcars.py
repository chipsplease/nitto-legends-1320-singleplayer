"""Offline checks for Used Cars (classifieds) and simulated-player listings (Milestone 48).

Run:  python tools/test_usedcars.py

Asset-free: uses temporary save files and fresh embedded GameState accounts, never the live stack.
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "sim"))
sys.path.insert(0, str(ROOT / "mock"))

import carparts  # noqa: E402
import carshop  # noqa: E402
import garage  # noqa: E402
import playersim  # noqa: E402
import server  # noqa: E402
import usedcars as uc  # noqa: E402

FAILS: list[str] = []
CHECKS = 0


def check(cond: bool, msg: str) -> None:
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def fresh_sim(prefix: str = "nitto_usedcars_"):
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    clock = [1_800_000_000.0]
    sim = playersim.PlayerSim(save_path=tmp / "sim.json", now_fn=lambda: clock[0],
                              buy_parts=False, usedcars_enabled=True)
    isolate_buys(sim, clock[0] + 10 ** 6)
    return sim, clock, tmp


def isolate_buys(sim, when: float) -> None:
    sim.usedcar_next_buy_at = {int(r["id"]): float(when) for r in sim.racers}


def set_main(sim, racer: dict, mid: int, *, weight: float | None = None, hp: float | None = None,
             rt: float | None = None, off: float | None = None) -> None:
    raw = sim.dealer_models.get(mid) or {}
    racer["model"] = int(mid)
    racer["model_name"] = uc.model_name(sim.dealer_models, mid)
    racer["stock_weight"] = float(weight if weight is not None else raw.get("weight", 3000) or 3000)
    racer["stock_hp"] = float(hp if hp is not None else uc.model_power(sim.dealer_models, mid)[0])
    if rt is not None:
        racer["stock_rt"] = float(rt)
    if off is not None:
        racer["stock_et_offset"] = float(off)
    racer["parts_fitted"] = []
    carparts.apply_stats_to_racer(racer, sim.parts_catalog)


def give_spare(sim, racer: dict, mid: int, color: str = "C62828", slot: int | None = None,
               parts: list | None = None) -> dict:
    if slot is None:
        used_slots = {int(g.get("slot", 0) or 0) for g in (racer.get("garage") or []) if isinstance(g, dict)}
        slot = max(used_slots, default=0) + 1
    entry = {"slot": int(slot), "car_id": garage.spare_car_id(int(racer["id"]), int(slot)),
             "model": int(mid), "model_name": uc.model_name(sim.dealer_models, mid), "color": color}
    if parts:
        entry["parts"] = [dict(p) if isinstance(p, dict) else {"part_id": int(p), "ptype": "c"} for p in parts]
    racer.setdefault("garage", []).append(entry)
    racer["cars_owned"] = 1 + len(racer["garage"])
    return entry


def active_for(sim, kind: str, ident) -> list[dict]:
    return [lst for lst in sim.usedcar_listings.values()
            if lst.get("status") == "listed" and lst.get("seller_kind") == kind
            and str(lst.get("seller_id")) == str(ident)]


def account_listing(sim, model: int, price: int, seller_id: str = "1", seller_name: str = "Tester",
                    private: bool = False, password: str = "", trades: bool = True, color: str = "1565C0",
                    parts: list | None = None) -> dict:
    payload = {
        "seller_kind": "account", "seller_id": seller_id, "seller_name": seller_name, "model": model,
        "model_name": uc.model_name(sim.dealer_models, model), "color": color, "price": price,
        "private": private, "password": password, "trades": trades,
        "car_xml": f'<car ci="{model}" c="{color}"><parts/><decals/></car>',
        "engine_type": uc.engine_type_for_model(sim.dealer_models, model),
        "hp": 100, "tq": 90, "source_car_id": 99, "fee_paid": 50,
    }
    if parts is not None:
        payload["parts"] = parts
    res = sim.usedcar_create_account(payload)
    check(bool(res.get("ok")), f"account listing helper creates listing (model {model}): {res}")
    return res.get("listing") or {}


def apply_fitted(sim, racer: dict, part_ids: list[int]) -> None:
    """Set a bot's fitted build (catalog ids) and recompute its stats."""
    racer["parts_fitted"] = [{"part_id": int(pid)} for pid in part_ids]
    racer["parts_spare"] = []
    carparts.apply_stats_to_racer(racer, sim.parts_catalog)


def add_installed_part(g, car, pid: int, ptype: str = "c") -> None:
    """Install one tuned part on an embedded GameState car the way the parts shop does."""
    part = g.parts_by_id[int(pid)]
    if ptype == "e":
        eng = g.engine_for_car(car.i)
        for o in list(g.engine_installed_parts(eng.aeid, include_stock=True)):
            sp = g.parts_by_id.get(o.part_id)
            if sp and int(sp["cat"]) == int(part["cat"]):
                g.owned_parts.remove(o)
        g._new_owned_locked(part, installed=True, engine_id=eng.aeid)
    else:
        g._new_owned_locked(part, installed=True, car_id=car.i)


def reply_prop(reply: str, key: str):
    m = re.search(r'"' + re.escape(key) + r'",(\d+|\'(.*?)\'(?=,"|\Z))', reply, re.S)
    if not m:
        return None
    return int(m.group(1)) if m.group(2) is None else m.group(2)


def prop_xml(reply: str, key: str = "d") -> str:
    return str(reply_prop(reply, key) or "")


def xml_attr(xml: str, name: str) -> str | None:
    m = re.search(r'\b' + re.escape(name) + r'="([^"]*)"', xml or "")
    return m.group(1) if m else None


# ====================================================================== sim: bot listing rules
sim, clock, tmp = fresh_sim()
isolate_buys(sim, clock[0] + 10 ** 6)
r = sim.by_id[5002]
set_main(sim, r, 1)                                    # Acura Integra: quickest car in this garage
give_spare(sim, r, 13, "C62828", 1)                   # Scion tC
give_spare(sim, r, 62, "E0E0E0", 2)                   # VW Beetle (slowest)
r["wallet"] = 3000
best_strength = uc.model_strength(sim.dealer_models, 1)
check(all(uc.model_strength(sim.dealer_models, m) > best_strength for m in (13, 62)),
      "test setup: both spares are slower than the Acura main car")
clock[0] += 1
changed = sim.tick()
listed = active_for(sim, "bot", 5002)
check(changed and len(listed) == 1, f"a bot with an eligible spare lists exactly one car on tick: {len(listed)}")
lst = listed[0]
fee = uc.listing_fee(sim.usedcar_cfg, True)   # bots are members by default (Milestone 53)
cash62 = uc.model_cash_value(sim.dealer_models, 62)
check(lst["model"] in (13, 62) and lst["model"] != 1,
      f"bot lists a spare, never its main/quickest car (listed model {lst['model']})")
check(uc.model_strength(sim.dealer_models, lst["model"]) > best_strength,
      "bot's listed model is strictly weaker than its best car")
check(r["model"] == 1 and r["wallet"] == 3000 - fee, f"bot keeps main car and pays the ${fee} listing fee")
check(r["cars_owned"] == 2 and len(r["garage"]) == 1,
      f"listing removes one spare from the garage and lowers cars_owned to {r['cars_owned']}")
check(lst["status"] == "listed" and lst["engine_type"] == uc.engine_type_for_model(sim.dealer_models, lst["model"]),
      "listing stores active status and the model's engine type filter")
check(abs((lst["expires_at"] - lst["created_at"]) - 6 * 86400.0) < 1e-6,
      "listing lasts exactly six days from creation")
check(lst["price"] % 25 == 0 and 0.45 <= lst["price"] / uc.model_cash_value(sim.dealer_models, lst["model"]) <= 0.75,
      f"bot asking price ${lst['price']} is a 45-75% used price rounded to $25")
check(lst["aci"] == uc.aci_for_listing(lst["id"]) and lst["aci"] > uc.ACI_BASE,
      "listing carries a synthetic account-car id for trade detail views")
check(lst["car_xml"].startswith("<car ") and f'ci="{lst["model"]}"' in lst["car_xml"]
      and uc.LISTING_NO_PARTS_NODE in lst["car_xml"] and "<parts/>" not in lst["car_xml"]
      and "<decals/>" not in lst["car_xml"],
      "bot listing stores a car node with model/colour and a no-installed-parts marker (no garage placeholders)")
led = sim.ledger["bots"]["5002"]["kinds"].get("usedcar_fee") or {}
check(led.get("total") == -fee and led.get("count") == 1, "listing fee is booked once in the bot ledger")
check(sim.usedcar_browse()["total"] == 1 and sim.usedcar_browse()["listings"][0]["id"] == lst["id"],
      "listed bot car appears in Used Cars browse")
check(sim.usedcar_car_xml(lst["aci"]) == lst["car_xml"], "listing snapshot resolves by synthetic aci")
# no spare => no listing
check(len(active_for(sim, "bot", 5001)) == 0, "a bot with no spare cars never lists anything")
# listing fee gate
sim_fee, clock_fee, _ = fresh_sim()
rf = sim_fee.by_id[5003]
set_main(sim_fee, rf, 1)
give_spare(sim_fee, rf, 62)
rf["wallet"] = uc.listing_fee(sim_fee.usedcar_cfg, True) - 1
clock_fee[0] += 1
sim_fee.tick()
check(len(active_for(sim_fee, "bot", 5003)) == 0,
      "a bot that cannot afford the listing fee does not list")
rf["wallet"] = 1000
clock_fee[0] += 1
sim_fee.tick()
check(len(active_for(sim_fee, "bot", 5003)) == 1, "the same bot lists once it can cover the fee")

# ---------------- best-car protection: a spare faster than the main car is not listed
sim2, clock2, _ = fresh_sim()
r2 = sim2.by_id[5005]
set_main(sim2, r2, 62)                    # slow VW Beetle main
give_spare(sim2, r2, 1, "1565C0", 1)      # faster Acura Integra -> this is the bot's best car
check(uc.model_strength(sim2.dealer_models, 1) < uc.model_strength(sim2.dealer_models, 62),
      "test setup: Acura spare is quicker than the Beetle main")
r2["wallet"] = 5000
clock2[0] += 1
sim2.tick()
check(len(active_for(sim2, "bot", 5005)) == 0,
      "bot does not list its fastest car even when that car is a garage spare")
give_spare(sim2, r2, 62, "E0E0E0", 2)      # slower spare now eligible
clock2[0] += 1
sim2.tick()
listed2 = active_for(sim2, "bot", 5005)
check(len(listed2) == 1 and listed2[0]["model"] == 62,
      f"with a slower spare available the bot lists that weaker car: {[(x['id'], x['model']) for x in listed2]}")
check(any(int(g["model"]) == 1 for g in r2["garage"]),
      "the quicker spare (Acura) stays in the bot's garage")
check(r2["model"] == 62 and r2["cars_owned"] == 2 and len(r2["garage"]) == 1,
      f"bot keeps its main car plus the best spare: owned {r2['cars_owned']}, garage {len(r2['garage'])}")
# a tied-for-best spare is not listed when it is the only spare
sim_tie, clock_tie, _ = fresh_sim()
rt = sim_tie.by_id[5006]
set_main(sim_tie, rt, 13)
give_spare(sim_tie, rt, 13)
rt["wallet"] = 5000
clock_tie[0] += 1
sim_tie.tick()
check(len(active_for(sim_tie, "bot", 5006)) == 0,
      "a spare tied with the main car for strongest is never listed")

# ---------------- deterministic price and same seed
sim3, clock3, _ = fresh_sim()
r3 = sim3.by_id[5002]
set_main(sim3, r3, 1)
give_spare(sim3, r3, 13)
give_spare(sim3, r3, 62)
r3["wallet"] = 3000
clock3[0] += 1
sim3.tick()
lst3 = active_for(sim3, "bot", 5002)[0]
check(lst3["model"] == lst["model"] and lst3["price"] == lst["price"],
      f"deterministic asking price for same bot/model/listing id: {lst3['price']} vs {lst['price']}")

# ====================================================================== sim: buying, cancelling, expiry
account_before = 0
lid = lst["id"]
price = int(lst["price"])
seller_before = int(r["wallet"])
res = sim.usedcar_buy(lid, "account", "1", "Tester", "")
check(res.get("ok") and res["listing"]["status"] == "sold", f"account buy succeeds: {res.get('error')}")
sold = sim.usedcar_listings[lid]
sale_fee = uc.sale_fee(sim.usedcar_cfg, price, True)
check(sold["buyer_kind"] == "account" and sold["buyer_id"] == "1" and sold["buyer_name"] == "Tester",
      "sale records the account buyer")
check(sale_fee == round(price * 0.03) and sold["proceeds"] == price - sale_fee,
      f"member bot seller pays the 3% member commission (mock placeholder): price {price}, fee {sale_fee}, net {sold['proceeds']}")
check(int(r["wallet"]) == seller_before + price - sale_fee, "bot seller wallet rises by price minus commission")
sale_led = sim.ledger["bots"]["5002"]["kinds"].get("usedcar_sale") or {}
check(sale_led.get("total") == price - sale_fee, "bot seller ledger books the net sale proceeds")
check(r["cars_owned"] == 2 and len(r["garage"]) == 1, "sold spare does not come back to the seller's garage")
check(not sim.usedcar_buy(lid, "account", "1", "Tester", "").get("ok"),
      "a sold listing cannot be bought twice")
check(not sim.usedcar_buy(lid, "account", "5002", "BlazinBella", "").get("ok"),
      "buyer who is the seller is rejected")
check(not sim.usedcar_cancel(lid, "bot", "5002").get("ok"), "a sold listing cannot be cancelled")
check(len(active_for(sim, "bot", 5002)) == 0 and sim.usedcar_browse()["total"] == 0,
      "sold listing leaves the active browse list")
hist_b = sim.usedcar_history("bot", "5002")
check(hist_b and hist_b[0]["id"] == lid and hist_b[0]["status"] == "sold", "seller history keeps the sold listing")

# cancel active listing and expiry
simc, clockc, _ = fresh_sim()
rc = simc.by_id[5007]
set_main(simc, rc, 1)
give_spare(simc, rc, 62)
rc["wallet"] = 3000
clockc[0] += 1
simc.tick()
lc = active_for(simc, "bot", 5007)[0]
clockc[0] += 5  # cross the reload grace if any
rc["wallet"] = 2950  # after the listing fee
cres = simc.usedcar_cancel(lc["id"], "bot", "5007")
check(cres.get("ok") and cres["listing"]["status"] == "retracted", "bot can retract its active listing")
check(len(rc["garage"]) == 1 and rc["cars_owned"] == 2 and rc["garage"][0]["model"] == 62,
      "retracted bot listing returns the spare to the garage")
check(int(rc["wallet"]) == 2950, "listing fee is not refunded on retraction")
check(not simc.usedcar_cancel(lc["id"], "bot", "5008").get("ok"),
      "another racer cannot cancel someone else's listing")
# allow relist after cooldown
simc.usedcar_next_list_at[5007] = clockc[0]
clockc[0] += 1
simc.tick()
listed_c = active_for(simc, "bot", 5007)
check(len(listed_c) == 1 and listed_c[0]["id"] != lc["id"], "a retracted spare can be listed again later")
lc2 = listed_c[0]
lc2["expires_at"] = clockc[0] + 10.0
clockc[0] += 11.0
browse_c = simc.usedcar_browse()
check(browse_c["total"] == 0, "expired listing is removed from browse")
check(not simc.usedcar_buy(lc2["id"], "account", "1", "Tester", "").get("ok"),
      "expired listing cannot be bought")
check(lc2["status"] == "expired" and len(rc["garage"]) == 1 and rc["cars_owned"] == 2,
      "expiry returns the spare to the bot garage and keeps owned count at main + spare")
check(len(simc.usedcar_history("bot", "5007")) == 2, "seller history keeps both retracted/expired listings")

# ====================================================================== sim: private listings, filters, pagination
simp, clockp, _ = fresh_sim()
p1 = account_listing(simp, 47, 4000, private=True, password="secret1")
check(bool(simp.usedcar_listings[p1["id"]].get("pw_hash"))
      and simp.usedcar_listings[p1["id"]]["pw_hash"] != "secret1"
      and "pw_hash" not in (simp.usedcar_get(p1["id"]) or {}),
      "private listing stores a password hash but the public view hides it")
check(not simp.usedcar_buy(p1["id"], "account", "2", "Buyer", "").get("ok"),
      "private listing rejects an empty password")
check(not simp.usedcar_buy(p1["id"], "account", "2", "Buyer", "wrongpw").get("ok"),
      "private listing rejects a wrong password")
okp = simp.usedcar_buy(p1["id"], "account", "2", "Buyer", "secret1")
check(okp.get("ok") and okp["listing"]["status"] == "sold"
      and okp["listing"]["payout_due"] and not okp["listing"]["payout_settled"],
      "private listing sells with the right password and queues account payout")
settled = simp.usedcar_settle([p1["id"]])
check(settled.get("settled") == [p1["id"]], "account payout settle marks the listing once")
recp = simp.usedcar_history("account", "1")[0]
check(recp["payout_settled"] and not recp["payout_due"], "settled flag persists on the listing record")
check(simp.usedcar_settle([p1["id"]]).get("settled") == [], "settle is idempotent")

simp2, clockp2, _ = fresh_sim()
# 16 active account listings across two models and engine types
models = [47, 11, 47, 11, 47, 11, 47, 11, 47, 11, 47, 11, 47, 11, 47, 11]
for i, mid in enumerate(models):
    account_listing(simp2, mid, 1000 + i * 100)
pg1 = simp2.usedcar_browse(0, 0, 1)
pg2 = simp2.usedcar_browse(0, 0, 2)
check(pg1["total"] == 16 and len(pg1["listings"]) == 15 and pg2["pages"] == 2 and len(pg2["listings"]) == 1,
      f"browse paginates 16 listings as 15 + 1: page1 {len(pg1['listings'])}, page2 {len(pg2['listings'])}")
check([x["id"] for x in pg1["listings"]][0] > [x["id"] for x in pg1["listings"]][-1],
      "browse shows newest listings first")
f47 = simp2.usedcar_browse(47, 0, 1)
f11 = simp2.usedcar_browse(11, 0, 1)
check(f47["total"] == 8 and all(x["model"] == 47 for x in f47["listings"]),
      f"browse filters by car model: {f47['total']}")
check(f11["total"] == 8 and all(x["engine_type"] == uc.engine_type_for_model(simp2.dealer_models, 11) for x in f11["listings"]),
      "browse filters by engine type")
fmiss = simp2.usedcar_browse(62, 0, 1)
check(fmiss["total"] == 0 and fmiss["pages"] == 1 and fmiss["listings"] == [],
      "browse filter with no matches is empty with one page")
fe = simp2.usedcar_browse(0, 2, 1)
check(fe["total"] == 8 and all(x["engine_type"] == 2 for x in fe["listings"]),
      "browse engine filter 2 (turbocharged) returns only turbo models")

# ====================================================================== sim: bot buyers
simb, clockb, _ = fresh_sim()
seller_b = simb.by_id[5002]
buyer_b = simb.by_id[5005]
set_main(simb, seller_b, 1)
give_spare(simb, seller_b, 13)          # Scion tC for sale
seller_b["wallet"] = 3000
set_main(simb, buyer_b, 62, weight=1800.0, hp=30.0, rt=0.8, off=0.6)
check(float(buyer_b["et"]) > 16.0, f"buyer starts with a slow Beetle (mock ET {buyer_b['et']})")
buyer_b["garage"] = []
buyer_b["cars_owned"] = 1
buyer_b["wallet"] = 8000
clockb[0] += 1
simb.tick()
bl = active_for(simb, "bot", 5002)[0]
bprice = int(bl["price"])
check(buyer_b["model"] == 62 and buyer_b["wallet"] == 8000, "buyer has not bought yet before its due check")
simb.usedcar_next_buy_at[5005] = clockb[0]
clockb[0] += 1
simb.tick()
check(bl["status"] == "sold" and bl["buyer_kind"] == "bot" and str(bl["buyer_id"]) == "5005",
      f"bot buyer with a due check buys an affordable quicker listing: {bl['status']}")
check(buyer_b["model"] == 13 and buyer_b["model_name"] == "Scion tC",
      "bot buyer's new main car is the used listing")
check(buyer_b["wallet"] == 8000 - bprice, "bot buyer pays the listing price in full")
check(any(int(g["model"]) == 62 for g in buyer_b["garage"]) and buyer_b["cars_owned"] == 2,
      "bot buyer keeps its old main car as a garage spare")
check((simb.ledger["bots"]["5005"]["kinds"].get("usedcar_purchase") or {}).get("total") == -bprice,
      "bot buyer ledger books the used-car purchase as a cost")
check(int(seller_b["wallet"]) == 3000 - uc.listing_fee(simb.usedcar_cfg, True) + bprice
      - uc.sale_fee(simb.usedcar_cfg, bprice, True), "member bot seller is paid net proceeds (member rates) in its wallet")
# after the purchase, the new main is the best car; any later listing must keep it and at least one car
check(uc.model_strength(simb.dealer_models, 13) < uc.model_strength(simb.dealer_models, 62),
      "test setup: new used main car is quicker than the archived old main")
simb.usedcar_next_list_at[5005] = clockb[0]
clockb[0] += 1
simb.tick()
b_listings = active_for(simb, "bot", 5005)
check(len(b_listings) == 1 and int(b_listings[0]["model"]) == 62,
      "upgraded bot later lists only its slower old main as a spare")
check(buyer_b["model"] == 13 and buyer_b["cars_owned"] >= 1 and len(buyer_b["garage"]) >= 0,
      "bot never sells its best car or its last car: new main stays in the garage")
check(buyer_b["cars_owned"] == 1 + len(buyer_b["garage"]) and buyer_b["cars_owned"] >= 1,
      f"owned count stays consistent and at least one car remains: {buyer_b['cars_owned']}")

# bot buyer with insufficient funds does not buy
simb2, clockb2, _ = fresh_sim()
sb2 = simb2.by_id[5002]
bb2 = simb2.by_id[5005]
set_main(simb2, sb2, 1)
give_spare(simb2, sb2, 13)
sb2["wallet"] = 3000
set_main(simb2, bb2, 62, weight=1800.0, hp=30.0, rt=0.8, off=0.6)
bb2["garage"] = []
bb2["cars_owned"] = 1
clockb2[0] += 1
simb2.tick()
bl2 = active_for(simb2, "bot", 5002)[0]
bb2["wallet"] = int(bl2["price"]) + carshop.reserve_for(bb2) - 1
simb2.usedcar_next_buy_at[5005] = clockb2[0]
clockb2[0] += 1
simb2.tick()
check(bl2["status"] == "listed" and bb2["model"] == 62,
      "bot buyer below price + racing reserve does not buy")
# buyer that is already quicker does not buy a slower listing
simb3, clockb3, _ = fresh_sim()
sb3 = simb3.by_id[5002]
bb3 = simb3.by_id[5005]
set_main(simb3, sb3, 62)
give_spare(simb3, sb3, 62)
sb3["wallet"] = 3000
set_main(simb3, bb3, 1)
bb3["garage"] = []
bb3["cars_owned"] = 1
bb3["wallet"] = 20000
clockb3[0] += 1
simb3.tick()
bl3 = [x for x in active_for(simb3, "bot", 5002)]
# seller main 62 + spare 62: the spare ties the main for strongest, so no listing is made!
check(len(bl3) == 0, "seller with only a tied-best spare does not list; setup substitute below")
# use seller main 1 (Acura) and spare 62 (slow), buyer already has model 13 (quicker than 62)
sb3["garage"] = []
sb3["cars_owned"] = 1
set_main(simb3, sb3, 1)
give_spare(simb3, sb3, 62)
sb3["wallet"] = 3000
simb3.usedcar_next_list_at[5002] = clockb3[0]
clockb3[0] += 1
simb3.tick()
bl3 = active_for(simb3, "bot", 5002)
check(len(bl3) == 1 and bl3[0]["model"] == 62, "seller lists its slower spare for the non-upgrade test")
simb3.usedcar_next_buy_at[5005] = clockb3[0]
clockb3[0] += 1
simb3.tick()
check(bl3[0]["status"] == "listed" and bb3["model"] == 1,
      "bot that already runs a quicker car does not buy a slower used car")

# ====================================================================== sim: trade offers
simt, clockt, _ = fresh_sim()
rt_bot = simt.by_id[5002]
set_main(simt, rt_bot, 1)
give_spare(simt, rt_bot, 13)
rt_bot["wallet"] = 3000
clockt[0] += 1
simt.tick()
target = active_for(simt, "bot", 5002)[0]
offer = account_listing(simt, 47, 3000, trades=True)
tr = simt.usedcar_trade_request(offer["id"], target["id"], "1", "Tester", "")
check(tr.get("ok") and tr["trade"]["status"] == "pending", "account can offer a trade on a bot listing")
check(simt.usedcar_trade_find(offer["id"], target["id"]) is not None, "pending trade can be found by listing pair")
dupe = simt.usedcar_trade_request(offer["id"], target["id"], "1", "Tester", "")
check(not dupe.get("ok") and "already" in dupe.get("error", "").lower(), "duplicate pending trade is rejected")
t_before_bot = int(rt_bot["wallet"])
clockt[0] += 2
simt.tick()
trade = list(simt.usedcar_trades.values())[0]
check(trade["status"] == "traded" and trade["delivered_target"] and not trade["delivered_offerer"],
      f"bot accepts an offer of a better car, receives it now and waits for server delivery on the other side: {trade['status']}")
check(int(rt_bot["wallet"]) == t_before_bot - uc.trade_fee(simt.usedcar_cfg, True),
      "member bot accepting a trade pays the flat member secure-trade fee")
check((simt.ledger["bots"]["5002"]["kinds"].get("usedcar_fee") or {}).get("total")
      == -(uc.listing_fee(simt.usedcar_cfg, True) + uc.trade_fee(simt.usedcar_cfg, True)),
      "member trade fee is booked with the member listing fee in the bot ledger")
check(any(int(g["model"]) == 47 for g in rt_bot["garage"]) and rt_bot["model"] == 1,
      "bot receives the offered car as a spare and keeps its main car")
check(simt.usedcar_listings[offer["id"]]["status"] == "traded"
      and simt.usedcar_listings[target["id"]]["status"] == "traded",
      "both traded listings close as Traded")
check(simt.usedcar_trade_outgoing("1")[0]["status"] == "traded", "outgoing trade history shows traded")
ack = simt.usedcar_trade_ack(trade["id"], "offerer")
check(ack.get("ok") and ack["trade"]["delivered_offerer"], "trade delivery ack records the offerer side")
check(simt.usedcar_browse()["total"] == 0, "traded listings leave active browse")

# declined offer (bot would get a slower car)
simd, clockd, _ = fresh_sim()
rd = simd.by_id[5002]
set_main(simd, rd, 1)
give_spare(simd, rd, 13)
rd["wallet"] = 3000
clockd[0] += 1
simd.tick()
td_target = active_for(simd, "bot", 5002)[0]
td_offer = account_listing(simd, 62, 1000, trades=True)
res_td = simd.usedcar_trade_request(td_offer["id"], td_target["id"], "1", "Tester", "")
clockd[0] += 2
simd.tick()
trd = [t for t in simd.usedcar_trades.values() if t["id"] == res_td["trade"]["id"]][0]
check(trd["status"] == "declined" and td_target["status"] == "listed" and td_offer["status"] == "listed",
      "bot declines an offer for a slower car and both listings remain active")
check(int(rd["wallet"]) == 3000 - uc.listing_fee(simd.usedcar_cfg, True),
      "declined trade charges the bot no trade fee")
check(td_target["trades"] and td_offer["trades"], "trade-enabled flags survive a declined offer")

# trade fee gate
simtf, clocktf, _ = fresh_sim()
rtf = simtf.by_id[5002]
set_main(simtf, rtf, 1)
give_spare(simtf, rtf, 13)
rtf["wallet"] = uc.listing_fee(simtf.usedcar_cfg, True) + uc.trade_fee(simtf.usedcar_cfg, True) - 1
clocktf[0] += 1
simtf.tick()
tf_target = active_for(simtf, "bot", 5002)[0]
tf_offer = account_listing(simtf, 47, 3000, trades=True)
simtf.usedcar_trade_request(tf_offer["id"], tf_target["id"], "1", "Tester", "")
clocktf[0] += 2
simtf.tick()
check(simtf.usedcar_trades[next(iter(simtf.usedcar_trades))]["status"] == "declined"
      and tf_target["status"] == "listed",
      "bot that cannot afford the trade fee declines even a quicker offered car")

# pending trade expires when target listing is withdrawn
simx, clockx, _ = fresh_sim()
rx = simx.by_id[5002]
set_main(simx, rx, 1)
give_spare(simx, rx, 13)
rx["wallet"] = 3000
clockx[0] += 1
simx.tick()
x_target = active_for(simx, "bot", 5002)[0]
x_offer = account_listing(simx, 47, 3000, trades=True)
trx = simx.usedcar_trade_request(x_offer["id"], x_target["id"], "1", "Tester", "")
simx.usedcar_cancel(x_target["id"], "bot", "5002")
clockx[0] += 2
simx.tick()
tr_x = [t for t in simx.usedcar_trades.values() if t["id"] == trx["trade"]["id"]][0]
check(tr_x["status"] == "expired" and x_target["status"] == "retracted"
      and len(rx["garage"]) == 1, "withdrawing a listing expires pending offers and returns the spare")
check(x_offer["status"] == "listed" and x_offer["id"] in [x["id"] for x in simx.usedcar_browse()["listings"]],
      "the offerer's listing stays active after the other listing is withdrawn")

# ====================================================================== sim: save/load and reload grace
siml, clockl, tmpl = fresh_sim()
rl = siml.by_id[5002]
set_main(siml, rl, 1)
give_spare(siml, rl, 13)
give_spare(siml, rl, 62)
rl["wallet"] = 3000
clockl[0] += 1
siml.tick()
ll = active_for(siml, "bot", 5002)[0]
tl = account_listing(siml, 47, 3000, trades=True)
tr_l = siml.usedcar_trade_request(tl["id"], ll["id"], "1", "Tester", "")
check(tr_l.get("ok"), f"pending trade for reload check is created: {tr_l}")
# decline by tick because target offer is quicker? offered 47 (15.28) vs target maybe 13 (15.54) or 62 -> bot accepts; don't tick yet
reload_at = clockl[0] + 1
clockl[0] = reload_at
siml2 = playersim.PlayerSim(save_path=tmpl / "sim.json", now_fn=lambda: clockl[0], buy_parts=False)
check(len(siml2.usedcar_listings) == len(siml.usedcar_listings) and len(siml2.usedcar_trades) == 1,
      "save/load restores listings and trade offers")
ll2 = siml2.usedcar_listings[ll["id"]]
check(ll2["status"] == "listed" and ll2["price"] == ll["price"] and ll2["car_xml"] == ll["car_xml"]
      and ll2["aci"] == ll["aci"] and abs(ll2["expires_at"] - ll["expires_at"]) < 1e-6,
      "listing fields survive save/load")
check(len(siml2.by_id[5002]["garage"]) == 1 and int(siml2.by_id[5002]["wallet"]) == int(rl["wallet"]),
      f"reload keeps the listed spare out of the garage and the fee already paid "
      f"(garage {len(siml2.by_id[5002]['garage'])}, wallet {siml2.by_id[5002]['wallet']} vs {rl['wallet']})")
tr2 = list(siml2.usedcar_trades.values())[0]
check(tr2["status"] == "pending" and tr2["offer_listing_id"] == tl["id"]
      and tr2["target_listing_id"] == ll["id"], "pending trade survives save/load")
# reload grace: immediate tick does not create another listing / change state
wallet_before = int(siml2.by_id[5002]["wallet"])
garage_before = len(siml2.by_id[5002]["garage"])
siml2.usedcar_next_buy_at = {int(r["id"]): clockl[0] + 10 ** 6 for r in siml2.racers}
# make trade target bot decline? it would accept on first tick; to test grace only reload a fresh sim without trade
siml3, clockl3, tmpl3 = fresh_sim()
r3l = siml3.by_id[5002]
set_main(siml3, r3l, 1)
give_spare(siml3, r3l, 13)
give_spare(siml3, r3l, 62)
r3l["wallet"] = 3000
siml3._save("reload grace test setup")      # spares exist, but no listing was made before this save
tick_at = clockl3[0] + 1
clockl3[0] = tick_at
siml4 = playersim.PlayerSim(save_path=tmpl3 / "sim.json", now_fn=lambda: clockl3[0], buy_parts=False)
siml4.usedcar_next_buy_at = {int(r["id"]): clockl3[0] + 10 ** 6 for r in siml4.racers}
wallet4 = int(siml4.by_id[5002]["wallet"])
garage4 = len(siml4.by_id[5002]["garage"])
siml4.tick()
check(int(siml4.by_id[5002]["wallet"]) == wallet4 and len(siml4.by_id[5002]["garage"]) == garage4
      and len(active_for(siml4, "bot", 5002)) == 0,
      "reloaded save does not immediately list a spare during the 5 s grace")
clockl3[0] += uc.USEDCAR_RELOAD_GRACE_SECONDS + 0.5
siml4.tick()
listed4 = active_for(siml4, "bot", 5002)
check(len(listed4) == 1 and int(siml4.by_id[5002]["wallet"]) == wallet4 - uc.listing_fee(siml4.usedcar_cfg, True),
      f"after the reload grace the bot lists an eligible spare: {[(x['id'], x['model']) for x in listed4]}")
check(len(siml4.by_id[5002]["garage"]) == 1 and siml4.by_id[5002]["cars_owned"] == 2,
      "listing after reload removes only the one listed spare and keeps main plus the best spare")
# legacy save without usedcars block loads cleanly
legacy = json.loads((tmpl3 / "sim.json").read_text(encoding="utf-8"))
legacy.pop("usedcars", None)
legacy_path = tmpl3 / "legacy.json"
legacy_path.write_text(json.dumps(legacy), encoding="utf-8")
sim_leg = playersim.PlayerSim(save_path=legacy_path, now_fn=lambda: clockl3[0], buy_parts=False)
check(sim_leg.usedcar_listings == {} and sim_leg.usedcar_next_id == 1 and sim_leg.usedcar_trades == {},
      "legacy save without usedcars block migrates to an empty market")

# ====================================================================== server: GameState + embedded sim
def make_embedded_game():
    esim = server.EmbeddedPlayerSim()
    isim = esim._sim
    clock = [float(isim.economy_at)]
    isim._now = lambda: clock[0]
    g = server.GameState(sim=esim)
    g.lid = 300          # Creekside: 7 parking spaces
    g.money = 20000
    isim.usedcar_next_buy_at = {int(r["id"]): clock[0] + 10 ** 6 for r in isim.racers}
    return g, isim, clock, esim


def call(g, action, accounts=None, **kw):
    params = {k: [str(v)] for k, v in kw.items()}
    return g.handle_http(action, params, accounts=accounts)


def seed_bot_listing(isim, clock, rid: int = 5002, main_model: int = 1, spare_model: int = 13,
                     wallet: int = 4000, color: str = "C62828") -> dict:
    r = isim.by_id[rid]
    set_main(isim, r, main_model)
    r["garage"] = []
    give_spare(isim, r, spare_model, color, 1)
    r["wallet"] = int(wallet)
    isim.usedcar_next_buy_at[rid] = clock[0] + 10 ** 6
    before = {int(x["id"]) for x in isim.usedcar_listings.values()}
    clock[0] += 1.0
    isim.tick()
    made = [x for x in isim.usedcar_listings.values()
            if x["seller_kind"] == "bot" and str(x["seller_id"]) == str(rid) and x["status"] == "listed"
            and int(x["id"]) not in before]
    check(len(made) == 1, f"seed bot {rid} listing created: {len(made)}")
    return made[0]


g, isim, clock, esim = make_embedded_game()
login_xml = g.login_xml()
check("<usedcar " in login_xml, "login XML carries a usedcar node")
mcfg = re.search(r'<usedcar ([^>]*)/>', login_xml)
check(mcfg is not None and all(a in mcfg.group(1) for a in ('p="50"', 'mp="25"', 'c="0.0500"', 'mc="0.0300"',
                                                             't="100"', 'mt="50"')),
      f"usedcar login config has listing/sale/trade fees for non-members and members: {mcfg.group(1) if mcfg else None}")
blist = seed_bot_listing(isim, clock, 5002, 1, 13)
blid = int(blist["id"])
bprice = int(blist["price"])
rep = call(g, "listclassified", cid=0, et=0, p=1)
dx = prop_xml(rep)
root = ET.fromstring(dx)
check(root.tag == "listings" and root.attrib.get("p") == "1" and len(root) == 1,
      f"listclassified returns one listing on page 1: {dx[:160]}")
item = root[0]
check(item.attrib.get("i") == str(blid) and int(item.attrib["p"]) == bprice
      and item.attrib.get("ci") == "13" and item.attrib.get("u") == isim.by_id[5002]["name"]
      and item.attrib.get("t") == "1" and item.attrib.get("pv") == "0",
      f"list item carries id, price, model, seller, trade flag: {item.attrib}")
rep = call(g, "listclassified", cid=62, et=0, p=1)
check(len(ET.fromstring(prop_xml(rep))) == 0, "server browse model filter excludes non-matching listing")
rep = call(g, "listclassified", cid=13, et=1, p=1)
check(len(ET.fromstring(prop_xml(rep))) == 1, "server browse model + engine filter finds the listing")
rep = call(g, "listclassified", cid=13, et=2, p=1)
check(len(ET.fromstring(prop_xml(rep))) == 0, "server browse engine filter excludes natural-engine car from turbo filter")
rep = call(g, "getclassifieddetail", cid=blid)
check(reply_prop(rep, "s") == 1, "getclassifieddetail succeeds for an active listing")
droot = ET.fromstring(prop_xml(rep))
check(droot.tag == "listing" and droot.attrib.get("i") == str(blid) and droot.attrib.get("ci") == "13"
      and droot.attrib.get("s") == "1" and droot.attrib.get("p") == str(bprice),
      f"detail root has listing attrs: {droot.attrib}")
check(len(droot) >= 2 and droot[0].tag == "car" and droot[0].attrib.get("ci") == "13"
      and droot[0].attrib.get("c") == "C62828" and droot[0].attrib.get("pn")
      and droot[1].tag == "damage", "detail carries car node (model, colour, plate) and damage node")
check(len(list(droot[0])) == 1 and droot[0][0].tag == "none" and droot[0][0].attrib.get("n") == "No installed parts",
      "stock bot listing car node carries only the no-installed-parts popup marker")
# two racers cars resolves synthetic listing aci
rep2 = call(g, "gettworacerscars", r1acid=blist["aci"], r2acid=0)
two = ET.fromstring(prop_xml(rep2))
check(two.tag == "n2" and len(two) == 2 and two[0].attrib.get("ci") == "13"
      and two[0].attrib.get("c") == "C62828", "gettworacerscars resolves listing aci snapshot for trade detail")
# invalid detail
repi = call(g, "getclassifieddetail", cid=99999)
check(reply_prop(repi, "s") == 0 and "invalid" in prop_xml(repi).lower(), "unknown listing detail returns s=0 error XML")

# ---------------- account buying a bot listing
money_before = g.money
rep = call(g, "buyfromclassified", cid=blid, p="")
check(reply_prop(rep, "s") == 1 and xml_attr(prop_xml(rep), "ub") == str(money_before - bprice),
      f"buyfromclassified succeeds and reports new balance: {rep[:160]}")
check(g.money == money_before - bprice and len(g.cars) == 2, "buyer pays the price and receives the car")
new_car = g.cars[-1]
check(new_car.model == 13 and new_car.name == "Scion tC" and new_car.color == "C62828",
      "used car enters buyer garage with the listing's model, name and colour")
check(g.engine_for_car(new_car.i) is not None and g.car_plate(new_car)[1],
      "used car gets a stock engine and plate")
check(isim.usedcar_listings[blid]["status"] == "sold"
      and isim.usedcar_listings[blid]["buyer_kind"] == "account"
      and str(isim.usedcar_listings[blid]["buyer_id"]) == "1",
      "simulator marks the bot listing sold to the account")
check(int(isim.by_id[5002]["wallet"]) == 4000 - uc.listing_fee(isim.usedcar_cfg, True)
      + bprice - uc.sale_fee(isim.usedcar_cfg, bprice, True), "member bot seller is paid net price (member rates) into its wallet")
garage_xml = prop_xml(call(g, "getallcars"))
check(garage_xml.count("<car ") == 2 and 'ci="13"' in garage_xml and 'lk="0"' in garage_xml,
      "getallcars lists both owned cars and none are locked")
rep_again = call(g, "buyfromclassified", cid=blid, p="")
check(reply_prop(rep_again, "s") == 0 and g.money == money_before - bprice and len(g.cars) == 2,
      "buying a sold listing is rejected with no money/car change")
rep_bad = call(g, "buyfromclassified", cid=999999, p="")
check(reply_prop(rep_bad, "s") == 0, "buying an unknown listing returns s=0 error")

# ---------------- account listing its car: lock, fee, history, detail, cancel, guards
g2, isim2, clock2s, esim2 = make_embedded_game()
# Tester has one car: listing it (the only car) must be rejected to avoid a soft lock
rep = call(g2, "putcaronclassified", acid=g2.cars[0].i, p=1000, pw="", t=0)
check(reply_prop(rep, "s") == 0 and "at least one car" in prop_xml(rep).lower()
      and g2.money == 20000 and not g2.cars[0].extra.get("classified_locked"),
      "account cannot list its only car (no carless soft lock) and is not charged")
g2._add_stock_used_car_locked(47, "Nissan Sentra SE-R", "1565C0")
car2 = g2.cars[-1]
rep = call(g2, "putcaronclassified", acid=car2.i, p=3500, pw="", t=1)
check(reply_prop(rep, "s") == 1 and g2.money == 20000 - uc.listing_fee(g2.usedcar_cfg, False),
      f"putcaronclassified succeeds and charges the listing fee: {rep[:200]}")
mylid = int(re.search(r'i="(\d+)"', prop_xml(rep)).group(1))
check(car2.extra.get("classified_locked") and int(car2.extra.get("classified_id")) == mylid,
      "listed account car is marked locked with its listing id")
gx = prop_xml(call(g2, "getallcars"))
mcar = [c for c in ET.fromstring(gx) if c.attrib.get("i") == str(car2.i)][0]
check(mcar.attrib.get("lk") == "1", "getallcars shows the listed car with lk=1 for the original client")
scr = call(g2, "sellcar", acid=car2.i)
check(reply_prop(scr, "s") != 1 and len(g2.cars) == 2, "a listed car cannot also be sold for cash")
rep = call(g2, "putcaronclassified", acid=car2.i, p=3500, pw="", t=1)
check(reply_prop(rep, "s") == 0 and "already" in prop_xml(rep).lower(), "the same car cannot be listed twice")
rep = call(g2, "putcaronclassified", acid=g2.cars[0].i, p=0, pw="", t=0)
check(reply_prop(rep, "s") == 0 and "valid price" in prop_xml(rep).lower(), "zero price is rejected")
rep = call(g2, "putcaronclassified", acid=g2.cars[0].i, p=500, pw="abc", t=0)
check(reply_prop(rep, "s") == 0 and "5 characters" in prop_xml(rep),
      f"short private-listing password is rejected: {prop_xml(rep)}")
hist = ET.fromstring(prop_xml(call(g2, "classifiedhistory")))
mine = [x for x in hist if x.attrib.get("i") == str(mylid)]
check(len(mine) == 1 and mine[0].attrib.get("s") == "1" and mine[0].attrib.get("ci") == "47"
      and mine[0].attrib.get("t") == "1" and mine[0].attrib.get("pv") == "0" and mine[0].attrib.get("ex"),
      f"classifiedhistory shows my active listing with status/expiry/model: {mine[0].attrib if mine else None}")
detail = ET.fromstring(prop_xml(call(g2, "getclassifieddetail", cid=mylid)))
check(detail.attrib.get("i") == str(mylid) and detail.attrib.get("u") == "Tester"
      and detail[0].attrib.get("ci") == "47" and detail[0].attrib.get("pn") == g2.car_plate(car2)[1],
      "account listing detail shows seller, car model and saved plate")
# browse includes account listing
b2 = ET.fromstring(prop_xml(call(g2, "listclassified", cid=0, et=0, p=1)))
check(any(x.attrib.get("i") == str(mylid) and x.attrib.get("u") == "Tester" for x in b2),
      "account listing appears in Used Cars browse")
# cancel unlocks
rep = call(g2, "cancelclassified", cid=mylid)
check(reply_prop(rep, "s") == 1 and prop_xml(rep).find(f'i="{car2.i}"') >= 0,
      "cancelclassified succeeds and returns the unlocked car id")
check(not car2.extra.get("classified_locked") and not car2.extra.get("classified_id")
      and len(g2.cars) == 2, "cancelled listing unlocks the car and keeps it in the garage")
check(isim2.usedcar_listings[mylid]["status"] == "retracted", "simulator marks cancelled listing retracted")

# ---------------- private listing + wrong/right password + garage full / insufficient funds
g3, isim3, clock3s, esim3 = make_embedded_game()
g3._add_stock_used_car_locked(13, "Scion tC", "C62828")
car3 = g3.cars[-1]
rep = call(g3, "putcaronclassified", acid=car3.i, p=2500, pw="open123", t=0)
check(reply_prop(rep, "s") == 1, "private listing can be created with a 7-character password")
priv_id = int(re.search(r'i="(\d+)"', prop_xml(rep)).group(1))
check(isim3.usedcar_listings[priv_id]["private"] and isim3.usedcar_listings[priv_id]["pw_hash"] != "open123",
      "simulator stores only the password hash, not the plaintext")
rep = call(g3, "buyfromclassified", cid=priv_id, p="")
check(reply_prop(rep, "s") == 0 and len(g3.cars) == 2, "buying my own private listing is rejected")
# second account with enough money buys it with the right password
buyer = server.GameState(sim=esim3)
buyer.aid = "2"
buyer.username = "RacerTwo"
buyer.lid = 300
buyer.money = 5000
accounts3 = [g3, buyer]
rep = call(buyer, "buyfromclassified", accounts=accounts3, cid=priv_id, p="wrongpw")
check(reply_prop(rep, "s") == 0 and buyer.money == 5000, "wrong password for private listing is rejected")
rep = call(buyer, "buyfromclassified", accounts=accounts3, cid=priv_id, p="open123")
check(reply_prop(rep, "s") == 1 and buyer.money == 5000 - 2500,
      f"right password buys private listing and charges the buyer: {rep[:160]}")
check(any(c.model == 13 and c.name == "Scion tC" for c in buyer.cars) and len(buyer.cars) == 2,
      "buyer receives the private listed car")
check(not any(c.i == car3.i for c in g3.cars) and len(g3.cars) == 1,
      "seller's listed car is removed from its garage when sold")
check(g3.money == 20000 - uc.listing_fee(g3.usedcar_cfg, False) + 2500 - uc.sale_fee(g3.usedcar_cfg, 2500, False),
      f"seller is credited net sale proceeds during sync: money {g3.money}")
check(isim3.usedcar_listings[priv_id].get("payout_settled") and priv_id in g3.usedcar_credited,
      "account seller payout is marked settled exactly once")
# buying with insufficient funds
g4, isim4, clock4s, esim4 = make_embedded_game()
g4._add_stock_used_car_locked(47, "Nissan Sentra SE-R", "1565C0")
bl4 = seed_bot_listing(isim4, clock4s, 5002, 1, 13, wallet=4000)
p4id, p4price = int(bl4["id"]), int(bl4["price"])
g4.money = p4price - 1
rep = call(g4, "buyfromclassified", cid=p4id, p="")
check(reply_prop(rep, "s") == 0 and g4.money == p4price - 1 and len(g4.cars) == 2
      and isim4.usedcar_listings[p4id]["status"] == "listed", "buyer without enough money cannot buy")
g4.money = p4price + 100
g4.lid = 100             # Toreno: one parking space, already filled
rep = call(g4, "buyfromclassified", cid=p4id, p="")
check(reply_prop(rep, "s") == 0 and "garage is full" in prop_xml(rep).lower()
      and g4.money == p4price + 100 and len(g4.cars) == 2 and isim4.usedcar_listings[p4id]["status"] == "listed",
      "buyer with a full garage cannot buy and is not charged")
g4.lid = 300
rep = call(g4, "buyfromclassified", cid=p4id, p="")
check(reply_prop(rep, "s") == 1 and len(g4.cars) == 3, "same buyer succeeds after moving to a bigger garage")

# ---------------- bot buys a human listing; server sync credits seller and removes the car
g5, isim5, clock5s, esim5 = make_embedded_game()
set_main(isim5, isim5.by_id[5005], 62, weight=1800.0, hp=30.0, rt=0.8, off=0.6)
b5 = isim5.by_id[5005]
b5["garage"] = []
b5["cars_owned"] = 1
b5["wallet"] = 8000
isim5.usedcar_next_buy_at[5005] = clock5s[0] + 10 ** 6
g5._add_stock_used_car_locked(3, "Ford Mustang GT", "F9A825")
human_car = g5.cars[-1]
rep = call(g5, "putcaronclassified", acid=human_car.i, p=3000, pw="", t=0)
check(reply_prop(rep, "s") == 1, "account lists a quicker car for a bot to buy")
hlid = int(re.search(r'i="(\d+)"', prop_xml(rep)).group(1))
money5 = g5.money
isim5.usedcar_next_buy_at[5005] = clock5s[0] + 1.0
clock5s[0] += 1.0
isim5.tick()
hrec = isim5.usedcar_listings[hlid]
check(hrec["status"] == "sold" and hrec["buyer_kind"] == "bot" and str(hrec["buyer_id"]) == "5005"
      and hrec["payout_due"] and not hrec["payout_settled"],
      f"bot buyer purchases human listing through the market: {hrec['status']} buyer {hrec['buyer_name']}")
check(b5["model"] == 3 and any(int(g["model"]) == 62 for g in b5["garage"]),
      "bot buyer installs the human car as its main and archives its old car")
# no server request yet -> human hasn't been credited until sync
check(g5.money == money5, "human wallet waits for server sync after a bot purchase")
rep = call(g5, "gettotalnewmail")
check(reply_prop(rep, "im") == 0 and g5.money == money5 + 3000 - uc.sale_fee(g5.usedcar_cfg, 3000, False),
      f"server sync credits human seller net proceeds: money {g5.money} expected {money5 + 3000 - uc.sale_fee(g5.usedcar_cfg, 3000, False)}")
check(not any(c.i == human_car.i for c in g5.cars) and len(g5.cars) == 1,
      "sold human car leaves the seller garage on sync")
check(hrec.get("payout_settled") and hlid in g5.usedcar_credited,
      "human sale payout is marked settled so it cannot be credited twice")
rep = call(g5, "login")
check(g5.money == money5 + 3000 - uc.sale_fee(g5.usedcar_cfg, 3000, False),
      "a second login does not double-credit the human seller")
# cancelled/sold account listing remains locked for bot? cancel no, it's sold; bot seller case covered

# ---------------- account listing expiry unlocks on sync
g6, isim6, clock6s, esim6 = make_embedded_game()
g6._add_stock_used_car_locked(47, "Nissan Sentra SE-R", "1565C0")
c6 = g6.cars[-1]
rep = call(g6, "putcaronclassified", acid=c6.i, p=2000, pw="", t=0)
lid6 = int(re.search(r'i="(\d+)"', prop_xml(rep)).group(1))
isim6.usedcar_listings[lid6]["expires_at"] = clock6s[0] + 5.0
clock6s[0] += 10.0
rep = call(g6, "getallcars")
gx6 = ET.fromstring(prop_xml(rep))
c6node = [c for c in gx6 if c.attrib.get("i") == str(c6.i)][0]
check(c6node.attrib.get("lk") == "0" and not c6.extra.get("classified_locked")
      and isim6.usedcar_listings[lid6]["status"] == "expired",
      "expired account listing is unlocked in the garage on sync")
check(len(g6.cars) == 2, "expired listing leaves the car in the owner's garage")

# ====================================================================== server: trades
gt, isimt, clockt_s, esimt = make_embedded_game()
# bot listing as trade target: main Acura 1, spare tC 13 (slower)
btarget = seed_bot_listing(isimt, clockt_s, 5002, 1, 13, wallet=4000)
bt_id, bt_model, bt_price = int(btarget["id"]), int(btarget["model"]), int(btarget["price"])
gt._add_stock_used_car_locked(47, "Nissan Sentra SE-R", "1565C0")
offer_car = gt.cars[-1]
rep = call(gt, "putcaronclassified", acid=offer_car.i, p=3000, pw="", t=1)
my_offer_id = int(re.search(r'i="(\d+)"', prop_xml(rep)).group(1))
rep = call(gt, "requesttrade", cid1=my_offer_id, cid2=bt_id, p="")
check(reply_prop(rep, "s") == 1, f"requesttrade sends a trade offer: {prop_xml(rep)}")
xout = ET.fromstring(prop_xml(call(gt, "getoutgoingtradehistory")))
check(len(xout) == 1 and xout[0].attrib.get("s") == "1", "outgoing history shows the offer as Pending (code 1)")
xo = xout[0]
check(xo[0].tag == "m" and xo[0].attrib.get("i") == str(my_offer_id) and xo[1].tag == "o"
      and xo[1].attrib.get("i") == str(bt_id) and xo[0].attrib.get("aci") == str(uc.aci_for_listing(my_offer_id))
      and xo[1].attrib.get("aci") == str(uc.aci_for_listing(bt_id)),
      "outgoing trade node child 0 is my offer, child 1 is the wanted listing, each with synthetic aci")
rep2 = call(gt, "gettworacerscars", r1acid=xo[0].attrib["aci"], r2acid=xo[1].attrib["aci"])
two2 = ET.fromstring(prop_xml(rep2))
check(len(two2) == 2 and two2[0].attrib.get("ci") == "47" and two2[1].attrib.get("ci") == "13",
      "gettworacerscars renders both cars of a trade offer from listing snapshots")
tick_before = clockt_s[0]
clockt_s[0] += 2.0
isimt.tick()
rep = call(gt, "getoutgoingtradehistory")
xout2 = ET.fromstring(prop_xml(rep))
check(xout2[0].attrib.get("s") == "5", f"outgoing trade shows Traded (code 5) after bot accepts: {xout2[0].attrib}")
check(int(isimt.by_id[5002]["wallet"]) == 4000 - uc.listing_fee(isimt.usedcar_cfg, True)
      - uc.trade_fee(isimt.usedcar_cfg, True), "member bot trade responder paid the member trade fee from its wallet")
check(any(int(g["model"]) == 47 for g in isimt.by_id[5002]["garage"]),
      "bot received my offered car as a spare")
# sync delivered the bot car to my garage and removed my offered car
check(len(gt.cars) == 2 and any(c.model == 13 and c.name == "Scion tC" for c in gt.cars)
      and not any(c.model == 47 and c.name == "Nissan Sentra SE-R" for c in gt.cars),
      f"server trade sync swapped my listed car for the bot's car: {[(c.i, c.model, c.name) for c in gt.cars]}")
check(not any(c.extra.get("classified_locked") for c in gt.cars), "neither car from a completed trade remains locked")
check(len(isimt.usedcar_trades) == 1
      and isimt.usedcar_trades[next(iter(isimt.usedcar_trades))]["delivered_offerer"],
      "trade delivery ack recorded offerer side after sync")
rep = call(gt, "getpendingtrades", cid=my_offer_id)
check(len(ET.fromstring(prop_xml(rep))) == 0, "no pending offers on my old listing after trade")

# human-human trade: pending XML, decline, accept with swap and fee
gh1, isimh, clockh, esimh = make_embedded_game()
gh2 = server.GameState(sim=esimh)
gh2.aid, gh2.username, gh2.lid, gh2.money = "2", "RacerTwo", 300, 20000
set_clock = lambda: None
clockh[0] = clockh[0]  # shared clock
accounts_h = [gh1, gh2]
gh1._add_stock_used_car_locked(47, "Nissan Sentra SE-R", "1565C0")
gh2._add_stock_used_car_locked(13, "Scion tC", "C62828")
r1 = call(gh1, "putcaronclassified", accounts=accounts_h, acid=gh1.cars[-1].i, p=3000, pw="", t=1)
l1 = int(re.search(r'i="(\d+)"', prop_xml(r1)).group(1))
r2 = call(gh2, "putcaronclassified", accounts=accounts_h, acid=gh2.cars[-1].i, p=2500, pw="", t=1)
l2 = int(re.search(r'i="(\d+)"', prop_xml(r2)).group(1))
rep = call(gh1, "requesttrade", accounts=accounts_h, cid1=l1, cid2=l2, p="")
check(reply_prop(rep, "s") == 1, "human-to-human trade offer is sent")
pend = ET.fromstring(prop_xml(call(gh2, "getpendingtrades", accounts=accounts_h, cid=l2)))
check(len(pend) == 1 and pend[0].attrib.get("s") == "Pending", "incoming trade list shows Pending")
check(pend[0][0].attrib.get("i") == str(l2) and pend[0][1].attrib.get("i") == str(l1),
      "incoming node child 0 is my listing (target), child 1 is the other racer's offer")
# decline first offer
rep = call(gh2, "respondtrade", accounts=accounts_h, cid1=l1, cid2=l2, a=0)
check(reply_prop(rep, "s") == 1 and 'a="0"' in prop_xml(rep), "declining a trade offer succeeds")
xdecl = ET.fromstring(prop_xml(call(gh1, "getoutgoingtradehistory", accounts=accounts_h)))
check(xdecl[0].attrib.get("s") == "3", "declined outgoing trade shows code 3")
check(gh2.money == 20000 - uc.listing_fee(gh2.usedcar_cfg, False) and len(gh2.cars) == 2,
      "declining charges no fee and swaps no cars")
# send again and accept
rep = call(gh1, "requesttrade", accounts=accounts_h, cid1=l1, cid2=l2, p="")
check(reply_prop(rep, "s") == 1, "second human-to-human offer after decline is allowed")
g1_car_before = [c.model for c in gh1.cars]
g2_car_before = [c.model for c in gh2.cars]
rep = call(gh2, "respondtrade", accounts=accounts_h, cid1=l1, cid2=l2, a=1)
g2_expected = 20000 - uc.listing_fee(gh2.usedcar_cfg, False) - uc.trade_fee(gh2.usedcar_cfg, False)
g1_expected = 20000 - uc.listing_fee(gh1.usedcar_cfg, False)
check(reply_prop(rep, "s") == 1 and 'a="1"' in prop_xml(rep) and xml_attr(prop_xml(rep), "ub") == str(g2_expected),
      f"accepting a trade succeeds and charges the responder the trade fee: {rep[:200]}")
check(gh2.money == g2_expected and gh1.money == g1_expected,
      f"only the accepting responder pays the secure trade fee: g1 {gh1.money} g2 {gh2.money}")
check(sorted(c.model for c in gh1.cars) == sorted([1, 13]) and sorted(c.model for c in gh2.cars) == sorted([1, 47]),
      f"cars swap garages: g1 {[(c.model,c.name) for c in gh1.cars]} g2 {[(c.model,c.name) for c in gh2.cars]}")
check(not any(c.extra.get("classified_locked") for c in gh1.cars + gh2.cars),
      "both swapped cars are unlocked in their new garages")
xacc = ET.fromstring(prop_xml(call(gh1, "getoutgoingtradehistory", accounts=accounts_h)))
check(xacc[0].attrib.get("s") == "5", "accepted outgoing trade shows Traded (code 5)")
h1 = ET.fromstring(prop_xml(call(gh1, "classifiedhistory", accounts=accounts_h)))
h2 = ET.fromstring(prop_xml(call(gh2, "classifiedhistory", accounts=accounts_h)))
check(h1[0].attrib.get("s") == "4" and h2[0].attrib.get("s") == "4",
      "both traded listings show listing status Traded (code 4) in seller histories")
# cancelling a pending outgoing trade
gh1._add_stock_used_car_locked(47, "Nissan Sentra SE-R", "C62828")
gh2._add_stock_used_car_locked(13, "Scion tC", "1565C0")
r1b = int(re.search(r'i="(\d+)"', prop_xml(call(gh1, "putcaronclassified", accounts=accounts_h, acid=gh1.cars[-1].i, p=3100, pw="", t=1))).group(1))
r2b = int(re.search(r'i="(\d+)"', prop_xml(call(gh2, "putcaronclassified", accounts=accounts_h, acid=gh2.cars[-1].i, p=2600, pw="", t=1))).group(1))
rep = call(gh1, "requesttrade", accounts=accounts_h, cid1=r1b, cid2=r2b, p="")
xpend = ET.fromstring(prop_xml(call(gh1, "getoutgoingtradehistory", accounts=accounts_h)))
check(xpend[0].attrib.get("s") == "1", "new outgoing offer is pending before cancel")
rep = call(gh1, "canceltrade", accounts=accounts_h, cid1=r1b, cid2=r2b)
check(reply_prop(rep, "s") == 1, "offerer can withdraw a pending trade offer")
xret = ET.fromstring(prop_xml(call(gh1, "getoutgoingtradehistory", accounts=accounts_h)))
check(xret[0].attrib.get("s") == "7", "withdrawn outgoing trade shows Retracted (code 7)")
check(len(ET.fromstring(prop_xml(call(gh2, "getpendingtrades", accounts=accounts_h, cid=r2b)))) == 0,
      "withdrawn offer disappears from the other racer's pending list")
# private target listing password check via requesttrade
gh2._add_stock_used_car_locked(13, "Scion tC", "111111")
r2p = int(re.search(r'i="(\d+)"', prop_xml(call(gh2, "putcaronclassified", accounts=accounts_h, acid=gh2.cars[-1].i, p=2700, pw="trade45", t=1))).group(1))
rep_bad = call(gh1, "requesttrade", accounts=accounts_h, cid1=r1b, cid2=r2p, p="nope")
check(reply_prop(rep_bad, "s") == 0 and "password" in prop_xml(rep_bad).lower(),
      "trade offer on a private listing requires its password")
rep_ok = call(gh1, "requesttrade", accounts=accounts_h, cid1=r1b, cid2=r2p, p="trade45")
check(reply_prop(rep_ok, "s") == 1, "trade offer on a private listing works with the right password")
rep_self = call(gh1, "requesttrade", accounts=accounts_h, cid1=r1b, cid2=r1b, p="")
check(reply_prop(rep_self, "s") == 0, "trading a listing for itself is rejected")

# account save round-trip for used-car sync sets
snap = server._account_to_dict(gh2)
gh2s = server.GameState(sim=esimh)
server._restore_account(gh2s, snap)
check(gh2s.usedcar_credited == gh2.usedcar_credited and gh2s.usedcar_trades_done == gh2.usedcar_trades_done
      and [c.model for c in gh2s.cars] == [c.model for c in gh2.cars],
      "account save round-trips used-car credited/trade sets and cars")

# ====================================================================== sim: installed parts travel with the car and count in its price
TURBO_IDS = (8701, 8601, 6101, 6201)          # complete J-Tech turbo kit, catalog cash $4,810 -> $2,405 trade-in
TURBO_PARTS = [{"part_id": pid, "ptype": "c"} for pid in TURBO_IDS]
CHEAP_TUNED_PARTS = [{"part_id": 5901, "ptype": "c"}, {"part_id": 3701, "ptype": "e"}]  # header $900 + intake manifold $1,100 -> $1,000
PARTS_CAR_XML = (
    '<car i="7" sel="0" ci="13" et="2" c="C62828">'
    '<p ai="1" i="5901" ci="59" n="Nitto 4-2-1 Header" in="1" cc="0" pdi="0" di="0" pt="c" ps="0" sl="10000"/>'
    '<p ai="2" i="3701" ci="37" n="Enjin Pro-S Intake Manifold" in="1" cc="0" pdi="0" di="0" pt="e" ps="0" sl="10000"/>'
    '<decals/></car>'
)
sim_p, clock_p, _ = fresh_sim()
catp = sim_p.parts_catalog
stock_internal_pid = next(p["id"] for p in catp["parts"].values() if p.get("stock") and p.get("ptype") == "e")
norm_p = uc.normalize_listing_parts(
    CHEAP_TUNED_PARTS + TURBO_PARTS + [{"part_id": 999999, "ptype": "c"}, {"part_id": stock_internal_pid, "ptype": "e"}],
    catp)
check({p["part_id"] for p in norm_p} == {5901, 3701, 8701, 8601, 6101, 6201},
      f"normalize_listing_parts keeps tuned parts, drops unknown ids and stock internals: {[p['part_id'] for p in norm_p]}")
check(uc.parts_trade_value(CHEAP_TUNED_PARTS, catp) == 1000 and uc.parts_trade_value(TURBO_PARTS, catp) == 2405,
      "parts trade-in value follows the game's 50% parts rule (header+manifold $1,000, turbo kit $2,405)")
check(uc.parts_system(TURBO_PARTS, catp) == 2 and uc.engine_type_for_parts(sim_p.dealer_models, 13, TURBO_PARTS, catp) == 2
      and uc.engine_type_for_parts(sim_p.dealer_models, 13, CHEAP_TUNED_PARTS, catp) == 1,
      "installed turbo parts classify the listing as turbocharged; NA parts keep the model's engine type")
parsed_p = uc.parts_from_car_xml(PARTS_CAR_XML)
from_xml_p = uc.normalize_listing_parts(None, catp, car_xml=PARTS_CAR_XML)
check([(p["part_id"], p["ptype"]) for p in parsed_p] == [(5901, "c"), (3701, "e")]
      and [p["part_id"] for p in from_xml_p] == [5901, 3701] and uc.parts_trade_value(from_xml_p, catp) == 1000,
      "installed parts can be recovered from a saved <car> snapshot (car part + engine internal)")
check([p["part_id"] for p in uc.normalize_listing_parts([{"part_id": 9601, "ptype": "c"}, {"part_id": 9602, "ptype": "c"}], catp)] == [9602]
      and norm_p == uc.normalize_listing_parts(norm_p, catp),
      "normalize_listing_parts is idempotent and keeps one part per category")

# bot lists a spare carrying installed parts: the listing shows them, the price includes them
r_p = sim_p.by_id[5002]
set_main(sim_p, r_p, 1)
give_spare(sim_p, r_p, 13, "C62828", 1, parts=CHEAP_TUNED_PARTS)
r_p["wallet"] = 3000
clock_p[0] += 1
sim_p.tick()
lp = active_for(sim_p, "bot", 5002)
check(len(lp) == 1, f"bot lists a spare that carries installed parts: {len(lp)}")
lst_p = lp[0] if lp else {}
base_price_p = uc.bot_listing_price(r_p, 13, sim_p.dealer_models, lst_p.get("id", 0), 0)
check([p["part_id"] for p in lst_p.get("parts", [])] == [5901, 3701] and uc.parts_trade_value(lst_p.get("parts"), catp) == 1000,
      f"bot listing stores the spare's installed parts: {[p.get('part_id') for p in lst_p.get('parts', [])]}")
check(lst_p.get("price") == uc.bot_listing_price(r_p, 13, sim_p.dealer_models, lst_p.get("id", 0), 1000)
      and int(lst_p.get("price", 0)) - int(base_price_p) == 1000 and int(lst_p.get("price", 0)) % 25 == 0,
      f"asking price includes the parts value (+$1,000 over the same stock spare): {lst_p.get('price')} vs {base_price_p}")
check(str(lst_p.get("car_xml", "")).count("<p ") == 2 and 'i="5901"' in str(lst_p.get("car_xml"))
      and 'i="3701"' in str(lst_p.get("car_xml")) and 'pt="e"' in str(lst_p.get("car_xml"))
      and "<parts/>" not in str(lst_p.get("car_xml")) and "<decals/>" not in str(lst_p.get("car_xml"))
      and [c.attrib.get("n") for c in ET.fromstring(lst_p["car_xml"])] == ["Nitto 4-2-1 Header", "Enjin Pro-S Intake Manifold"],
      "bot listing car snapshot has only the installed part nodes (what the client's Installed Parts popup prints)")
check(lst_p.get("engine_type") == 1 and len((lst_p.get("source") or {}).get("parts") or []) == 2,
      "listing keeps the parts in its source record and NA header/intake keeps engine type 1")

# turbo kit spare: engine type filter/et attr follow forced induction, price includes the kit
sim_t, clock_t, _ = fresh_sim()
rt_p = sim_t.by_id[5002]
set_main(sim_t, rt_p, 90)
rt_p["wallet"] = 3000
give_spare(sim_t, rt_p, 13, "C62828", 1, parts=TURBO_PARTS)
clock_t[0] += 1
sim_t.tick()
lt_p = active_for(sim_t, "bot", 5002)
check(len(lt_p) == 1 and lt_p[0]["engine_type"] == 2 and 'et="2"' in lt_p[0]["car_xml"]
      and lt_p[0]["car_xml"].count("<p ") == 4,
      "a spare with a complete turbo kit lists as turbocharged with all four parts in its car snapshot")
vt_p = uc.parts_trade_value(lt_p[0]["parts"], sim_t.parts_catalog) if lt_p else 0
check(vt_p == 2405 and lt_p[0]["price"] == uc.bot_listing_price(rt_p, 13, sim_t.dealer_models, lt_p[0]["id"], 2405)
      and lt_p[0]["price"] % 25 == 0,
      f"turbo kit adds its $2,405 trade-in value to the asking price: {lt_p[0]['price'] if lt_p else None}")

# best-car protection counts upgrades: a tuned spare quicker than the main car is never listed
sim_g, clock_g, _ = fresh_sim()
rg_p = sim_g.by_id[5003]
set_main(sim_g, rg_p, 3)                      # Ford Mustang GT: 14.527 stock ET
give_spare(sim_g, rg_p, 13, "C62828", 1, parts=TURBO_PARTS)   # Scion tC turbo: 13.845 ET, quicker than the main
rg_p["wallet"] = 3000
clock_g[0] += 1
sim_g.tick()
check(len(active_for(sim_g, "bot", 5003)) == 0,
      "a spare whose installed upgrades make it quicker than the main car is not listed")
rg_p["garage"][0].pop("parts", None)
sim_g.usedcar_next_list_at[5003] = clock_g[0]
clock_g[0] += 1
sim_g.tick()
check(len(active_for(sim_g, "bot", 5003)) == 1,
      "the same spare without upgrades is slower than the main car and lists normally")

# retract and relist: the spare keeps its parts and an un-sold tuned car never loses them
sim_r, clock_r, _ = fresh_sim()
rr_p = sim_r.by_id[5004]
set_main(sim_r, rr_p, 1)
give_spare(sim_r, rr_p, 13, "C62828", 1, parts=CHEAP_TUNED_PARTS)
rr_p["wallet"] = 3000
clock_r[0] += 1
sim_r.tick()
lr_p = active_for(sim_r, "bot", 5004)[0]
cr_p = sim_r.usedcar_cancel(lr_p["id"], "bot", "5004")
back_p = rr_p["garage"][0] if rr_p.get("garage") else {}
check(cr_p.get("ok") and [p["part_id"] for p in back_p.get("parts", [])] == [5901, 3701],
      "retracted listing returns the spare to the garage with its installed parts")
sim_r.usedcar_next_list_at[5004] = clock_r[0]
clock_r[0] += 1
sim_r.tick()
lr2_p = active_for(sim_r, "bot", 5004)
check(len(lr2_p) == 1 and [p["part_id"] for p in lr2_p[0]["parts"]] == [5901, 3701]
      and lr2_p[0]["price"] == uc.bot_listing_price(rr_p, 13, sim_r.dealer_models, lr2_p[0]["id"], 1000),
      "the relisted spare still carries its parts and a parts-inclusive price")
lr2_p[0]["expires_at"] = clock_r[0] + 5.0
clock_r[0] += 10.0
sim_r.tick()
exp_back = rr_p["garage"][0] if rr_p.get("garage") else {}
check(sim_r.usedcar_listings[lr2_p[0]["id"]]["status"] == "expired"
      and [p["part_id"] for p in exp_back.get("parts", [])] == [5901, 3701],
      "an expired listing also returns the spare with its parts")

# bot buyer: parts lift what the bot will pay, and over-market listings are refused
sim_v, clock_v, _ = fresh_sim()
buyer_v = sim_v.by_id[5005]
set_main(sim_v, buyer_v, 62)
buyer_v["garage"] = []
buyer_v["cars_owned"] = 1
buyer_v["wallet"] = 30000
stock_cap_v = uc.bot_max_used_price(sim_v.dealer_models, 13, 0)
tuned_cap_v = uc.bot_max_used_price(sim_v.dealer_models, 13, 1000)
check(stock_cap_v == int(round(uc.model_cash_value(sim_v.dealer_models, 13) * 0.75)) and tuned_cap_v == stock_cap_v + 1000,
      f"bot price cap = 75% of model cash + parts value ({stock_cap_v} -> {tuned_cap_v})")
price_ok_v = stock_cap_v + 300
check(price_ok_v <= tuned_cap_v, "test setup: asking price sits between the stock cap and the tuned cap")
lst_v = account_listing(sim_v, 13, tuned_cap_v + 500, parts=CHEAP_TUNED_PARTS)
rec_v = sim_v.usedcar_listings[lst_v["id"]]
sim_v.usedcar_next_buy_at[5005] = clock_v[0] + 1.0
clock_v[0] += 1.0
sim_v.tick()
check(rec_v["status"] == "listed" and buyer_v["model"] == 62,
      "bot refuses a tuned used car priced above its parts-inclusive market value")
rec_v["price"] = price_ok_v
sim_v.usedcar_next_buy_at[5005] = clock_v[0] + 1.0
clock_v[0] += 1.0
sim_v.tick()
check(rec_v["status"] == "sold" and str(rec_v["buyer_id"]) == "5005" and buyer_v["wallet"] == 30000 - price_ok_v,
      "bot pays a price above the stock cap once the car's installed parts raise its value")
check(buyer_v["model"] == 13 and {p["part_id"] for p in buyer_v["parts_fitted"]} == {5901, 3701},
      "bot buyer installs the seller's parts on its new main car")
expected_et_v = uc.model_et(sim_v.dealer_models, 13, CHEAP_TUNED_PARTS, catp,
                            stock_rt=buyer_v["stock_rt"], stock_et_offset=buyer_v["stock_et_offset"])
check(abs(float(buyer_v["et"]) - expected_et_v) < 0.001,
      f"bot ET is recomputed with the transferred parts: {buyer_v['et']} vs {expected_et_v}")
check(any(int(g["model"]) == 62 and not g.get("parts") for g in buyer_v["garage"]),
      "old main car is archived as a stock spare")

# bot buyer with an existing build: incoming parts replace conflicts/duplicates correctly
sim_m, clock_m, _ = fresh_sim()
buyer_m = sim_m.by_id[5006]
set_main(sim_m, buyer_m, 62)
apply_fitted(sim_m, buyer_m, [8101, 8201, 9602])    # Roots supercharger + pulley + cone filter
buyer_m["garage"] = []
buyer_m["cars_owned"] = 1
buyer_m["wallet"] = 30000
lst_m = account_listing(sim_m, 13, 3000, parts=TURBO_PARTS + [{"part_id": 9602, "ptype": "c"}])
rec_m = sim_m.usedcar_listings[lst_m["id"]]
sim_m.usedcar_next_buy_at[5006] = clock_m[0] + 1.0
clock_m[0] += 1.0
sim_m.tick()
fitted_m = {p["part_id"] for p in buyer_m["parts_fitted"]}
spares_m = [p["part_id"] for p in buyer_m["parts_spare"]]
check(rec_m["status"] == "sold" and {8701, 8601, 6101, 6201, 9602} <= fitted_m,
      "bot buyer takes the whole turbo kit and the cone filter from the bought car")
check(8101 not in fitted_m and 8201 not in fitted_m and sorted(spares_m) == [8101, 8201],
      f"bot's conflicting supercharger kit moves to spare parts, duplicate filter is not doubled: {spares_m}")
check(buyer_m["car_system"] == 2 and buyer_m["parts_spare"][0]["reason"] == "Replaced by parts that came with a used car",
      "bot switches to the turbo system and records why its parts were swapped out")
expected_et_m = uc.model_et(sim_m.dealer_models, 13, TURBO_PARTS + [{"part_id": 9602}], catp,
                            stock_rt=buyer_m["stock_rt"], stock_et_offset=buyer_m["stock_et_offset"])
check(abs(float(buyer_m["et"]) - expected_et_m) < 0.001,
      f"merged bot build stats match the catalog maths: {buyer_m['et']} vs {expected_et_m}")

# bots trade by what each listed car runs with its parts: stock Scion declined, turbo Scion accepted
sim_x, clock_x, _ = fresh_sim()
bot_x = sim_x.by_id[5002]
set_main(sim_x, bot_x, 3)                            # Mustang main, Acura spare (target, 14.802 ET stock)
give_spare(sim_x, bot_x, 1, "1565C0", 1)
bot_x["wallet"] = 5000
clock_x[0] += 1.0
sim_x.tick()
target_x = active_for(sim_x, "bot", 5002)[0]
check(target_x["model"] == 1 and target_x["parts"] == [], "test setup: bot lists a stock Acura Integra spare")
offer_slow = account_listing(sim_x, 13, 3200, trades=True)
req_slow = sim_x.usedcar_trade_request(offer_slow["id"], target_x["id"], "1", "Tester", "")
clock_x[0] += 1.0
sim_x.tick()
check(sim_x.usedcar_trades[req_slow["trade"]["id"]]["status"] == "declined",
      "bot declines a stock slower car in trade even when its model price is higher")
sim_x.usedcar_next_list_at[5002] = clock_x[0] + 10 ** 6
offer_fast = account_listing(sim_x, 13, 3200, trades=True, parts=TURBO_PARTS)
req_fast = sim_x.usedcar_trade_request(offer_fast["id"], target_x["id"], "1", "Tester", "")
clock_x[0] += 1.0
sim_x.tick()
tr_fast = sim_x.usedcar_trades[req_fast["trade"]["id"]]
spare_x = next((g for g in bot_x["garage"] if int(g["model"]) == 13), None)
check(tr_fast["status"] == "traded",
      "bot accepts the same model once it carries a turbo kit that makes it quicker than its listed car")
check(spare_x is not None and sorted(p["part_id"] for p in spare_x.get("parts", [])) == [6101, 6201, 8601, 8701],
      "the traded-in car stays a spare with its installed parts")
check(len(tr_fast["offer_snapshot"]["parts"]) == 4 and tr_fast["target_snapshot"]["parts"] == []
      and len(sim_x.usedcar_listings[offer_fast["id"]]["parts"]) == 4,
      "trade snapshots carry each listing's parts for delivery to the receiving side")

# ====================================================================== server: parts transfer end-to-end
# account lists a tuned car, a bot buys it: the bot receives the parts, the seller keeps the money not the parts
gp, isimp, clockp, esimp = make_embedded_game()
gp._add_stock_used_car_locked(47, "Nissan Sentra SE-R", "1565C0")
tuned_car = gp.cars[-1]
add_installed_part(gp, tuned_car, 5901, "c")
add_installed_part(gp, tuned_car, 3701, "e")
rep = call(gp, "putcaronclassified", acid=tuned_car.i, p=4200, pw="", t=1)
lidp = int(re.search(r'i="(\d+)"', prop_xml(rep)).group(1))
hl_p = isimp.usedcar_listings[lidp]
check(reply_prop(rep, "s") == 1 and sorted(p["part_id"] for p in hl_p["parts"]) == [3701, 5901]
      and uc.parts_trade_value(hl_p["parts"], isimp.parts_catalog) == 1000,
      f"account listing records the car's installed parts and their value: {[p['part_id'] for p in hl_p['parts']]}")
check(hl_p["engine_type"] == 1 and hl_p["car_xml"].count("<p ") == 2 and 'pt="e"' in hl_p["car_xml"],
      "account listing snapshot shows the installed car part and engine internal")
bp = isimp.by_id[5005]
set_main(isimp, bp, 62, weight=1800.0, hp=30.0, rt=0.8, off=0.6)
bp["garage"] = []
bp["cars_owned"] = 1
bp["wallet"] = 20000
before_et_p = float(bp["et"])
isimp.usedcar_next_buy_at[5005] = clockp[0] + 1.0
clockp[0] += 1.0
isimp.tick()
check(hl_p["status"] == "sold" and str(hl_p["buyer_id"]) == "5005", "bot buyer purchases the tuned account listing")
check(bp["model"] == 47 and {p["part_id"] for p in bp["parts_fitted"]} == {5901, 3701} and float(bp["et"]) < before_et_p,
      "bot buyer gets the seller's header and intake manifold and runs quicker with them")
expected_et_p = uc.model_et(isimp.dealer_models, 47, hl_p["parts"], isimp.parts_catalog,
                            stock_rt=bp["stock_rt"], stock_et_offset=bp["stock_et_offset"])
check(abs(float(bp["et"]) - expected_et_p) < 0.002,
      f"bot buyer ET matches the transferred parts on its new car: {bp['et']} vs {expected_et_p}")
money_p = gp.money
call(gp, "getallcars")
check(not any(c.i == tuned_car.i for c in gp.cars) and gp.money == money_p + 4200 - uc.sale_fee(gp.usedcar_cfg, 4200, False),
      "seller sync removes the sold car and credits the net sale price once")
check(not any(o.part_id in (5901, 3701) for o in gp.owned_parts),
      "sold account car takes its installed parts off the seller's account (they are on the buyer's bot now)")

# bot lists a tuned spare, the player buys it and receives the installed parts on the new car
gb, isimb, clockb, esimb = make_embedded_game()
bbot = isimb.by_id[5002]
set_main(isimb, bbot, 90)
bbot["garage"] = []
give_spare(isimb, bbot, 13, "C62828", 1, parts=TURBO_PARTS)
bbot["wallet"] = 5000
clockb[0] += 1.0
isimb.tick()
lstb = next(x for x in isimb.usedcar_listings.values()
            if x["status"] == "listed" and x["seller_kind"] == "bot" and str(x["seller_id"]) == "5002")
check(lstb["engine_type"] == 2 and lstb["price"] == uc.bot_listing_price(bbot, 13, isimb.dealer_models, lstb["id"], 2405),
      "bot's turbocharged spare lists as turbo with the kit value in its price")
detail_b = ET.fromstring(prop_xml(call(gb, "getclassifieddetail", cid=lstb["id"])))
check(detail_b[0].attrib.get("et") == "2" and len(detail_b[0].findall("p")) == 4
      and "J-Tech" in prop_xml(call(gb, "getclassifieddetail", cid=lstb["id"])),
      "listing detail shows the turbo kit's four installed parts on the car")
money_b = gb.money
rep_b = call(gb, "buyfromclassified", cid=lstb["id"], p="")
check(reply_prop(rep_b, "s") == 1 and gb.money == money_b - int(lstb["price"]),
      "player pays the parts-inclusive asking price")
car_b = gb.cars[-1]
eng_b = gb.engine_for_car(car_b.i)
got_b = sorted(o.part_id for o in gb.installed_parts(car_b.i))
check(car_b.model == 13 and got_b == [6101, 6201, 8601, 8701] and eng_b is not None and eng_b.et == 2,
      f"player's new car carries the bot's four installed parts and a turbo engine: {got_b}")
gx_b = ET.fromstring(prop_xml(call(gb, "getallcars")))
node_b = [c for c in gx_b if c.attrib.get("i") == str(car_b.i)][0]
check(len(node_b.findall("p")) == 4 and node_b.attrib.get("et") == "2",
      "garage XML for the bought car shows its four installed parts (lk=0)")
check(all(o.installed and o.car_id == car_b.i for o in gb.installed_parts(car_b.i) if o.ptype == "c")
      and any(o.ptype == "e" and o.engine_id == eng_b.aeid and o.part_id == 3701 for o in gb.owned_parts) is False,
      "installed car parts are real owned parts bound to the new car (the turbo kit is all car parts)")
prof_b = gb.vehicle_profile(car_b)
check(str(prof_b.get("boost_type") or prof_b.get("forced") or "") in ("T", "S", "turbo"),
      f"engine profile of the bought car reflects the installed turbo kit: {prof_b.get('boost_type')}")

# trade: account's tuned car -> bot spare keeps its parts; bot's tuned spare -> account receives its parts
gtb, isimtb, clocktb, esimtb = make_embedded_game()
btb = isimtb.by_id[5002]
set_main(isimtb, btb, 3)
btb["garage"] = []
give_spare(isimtb, btb, 1, "1565C0", 1)
btb["wallet"] = 5000
clocktb[0] += 1.0
isimtb.tick()
tgt_tb = next(x for x in isimtb.usedcar_listings.values()
              if x["status"] == "listed" and str(x["seller_id"]) == "5002")
gtb._add_stock_used_car_locked(13, "Scion tC", "C62828")
hcar = gtb.cars[-1]
gtb.engine_for_car(hcar.i).et = 2
for pid in TURBO_IDS:
    add_installed_part(gtb, hcar, pid, "c")
rep_lh = call(gtb, "putcaronclassified", acid=hcar.i, p=3200, pw="", t=1)
lid_h = int(re.search(r'i="(\d+)"', prop_xml(rep_lh)).group(1))
rep_th = call(gtb, "requesttrade", cid1=lid_h, cid2=tgt_tb["id"], p="")
check(reply_prop(rep_th, "s") == 1, "player offers a tuned Scion in trade for the bot's Acura listing")
clocktb[0] += 1.0
isimtb.tick()
traded_h = next(iter(isimtb.usedcar_trades.values()))
spare_h = next((g for g in btb["garage"] if int(g["model"]) == 13), None)
check(traded_h["status"] == "traded" and spare_h is not None
      and sorted(p["part_id"] for p in spare_h.get("parts", [])) == [6101, 6201, 8601, 8701],
      "bot accepts the tuned car and keeps its turbo kit on the spare")
call(gtb, "getallcars")
check(any(c.model == 1 for c in gtb.cars) and not any(c.i == hcar.i for c in gtb.cars)
      and not any(o.part_id in TURBO_IDS for o in gtb.owned_parts),
      "player's traded-away tuned car and its parts leave the player's garage on sync; the bot's Acura arrives")

gte, isimte, clockte, esimte = make_embedded_game()
bte = isimte.by_id[5002]
set_main(isimte, bte, 90)
bte["garage"] = []
give_spare(isimte, bte, 13, "C62828", 1, parts=TURBO_PARTS)
bte["wallet"] = 5000
clockte[0] += 1.0
isimte.tick()
tgt_te = next(x for x in isimte.usedcar_listings.values()
              if x["status"] == "listed" and str(x["seller_id"]) == "5002")
gte._add_stock_used_car_locked(47, "Nissan Sentra SE-R", "1565C0")
oc = gte.cars[-1]
gte.engine_for_car(oc.i).et = 2
for pid in TURBO_IDS:
    add_installed_part(gte, oc, pid, "c")
rep_le = call(gte, "putcaronclassified", acid=oc.i, p=3000, pw="", t=1)
lid_o = int(re.search(r'i="(\d+)"', prop_xml(rep_le)).group(1))
rep_te = call(gte, "requesttrade", cid1=lid_o, cid2=tgt_te["id"], p="")
check(reply_prop(rep_te, "s") == 1, "player offers a tuned Sentra in trade for the bot's tuned Scion listing")
clockte[0] += 1.0
isimte.tick()
traded_e = next(iter(isimte.usedcar_trades.values()))
check(traded_e["status"] == "traded", "bot accepts the quicker tuned car for its own tuned listing")
call(gte, "getallcars")
got_car = next((c for c in gte.cars if c.model == 13), None)
got_parts = sorted(o.part_id for o in gte.installed_parts(got_car.i)) if got_car is not None else []
check(got_car is not None and got_parts == [6101, 6201, 8601, 8701]
      and gte.engine_for_car(got_car.i).et == 2 and not any(c.i == oc.i for c in gte.cars),
      f"player receives the bot's traded Scion with its turbo kit installed: {got_parts}")

# account-to-account sale still moves the actual car with its car part and engine internal
ga, isima, clocka, esima = make_embedded_game()
ga2 = server.GameState(sim=esima)
ga2.aid, ga2.username, ga2.lid, ga2.money = "2", "RacerTwo", 300, 20000
accs_a = [ga, ga2]
ga._add_stock_used_car_locked(47, "Nissan Sentra SE-R", "1565C0")
ac = ga.cars[-1]
add_installed_part(ga, ac, 5901, "c")
add_installed_part(ga, ac, 3701, "e")
rep_la = call(ga, "putcaronclassified", accounts=accs_a, acid=ac.i, p=3000, pw="", t=1)
lid_a = int(re.search(r'i="(\d+)"', prop_xml(rep_la)).group(1))
rep_ba = call(ga2, "buyfromclassified", accounts=accs_a, cid=lid_a, p="")
bought_a = next((c for c in ga2.cars if c.model == 47), None)
check(reply_prop(rep_ba, "s") == 1 and bought_a is not None
      and sorted(o.part_id for o in ga2.installed_parts(bought_a.i)) == [3701, 5901]
      and not any(o.part_id in (5901, 3701) for o in ga.owned_parts),
      "account-to-account sale hands the actual car, its header and its intake manifold to the buyer")

# dealer trade-in price already values every installed part (car part + engine internal)
gprice, isimprice, clockprice, esimprice = make_embedded_game()
gprice._add_stock_used_car_locked(47, "Nissan Sentra SE-R", "1565C0")
pc = gprice.cars[-1]
base_price = gprice.car_sell_price(pc)
add_installed_part(gprice, pc, 5901, "c")
add_installed_part(gprice, pc, 3701, "e")
rep_price = call(gprice, "getcarprice", acid=pc.i)
expected_price = base_price + gprice.trade_in_value(gprice.parts_by_id[5901]) \
    + gprice.trade_in_value(gprice.parts_by_id[3701])
check(reply_prop(rep_price, "s") == 1 and reply_prop(rep_price, "p") == expected_price,
      f"dealer price includes the trade-in value of installed car and engine parts: {reply_prop(rep_price, 'p')} vs {expected_price}")

# old listings saved before the parts list existed recover the parts from their <car> snapshot
old_sim_p = playersim.PlayerSim(save_path=Path(tempfile.mkdtemp(prefix="nitto_uc_parts_")) / "sim.json",
                                 now_fn=lambda: 1_800_000_000.0, buy_parts=False, usedcars_enabled=True)
old_sim_p._restore_usedcars_locked({"listings": {"1": {
    "id": 1, "seller_kind": "account", "seller_id": "1", "seller_name": "Old Seller", "model": 13,
    "model_name": "Scion tC", "color": "C62828", "price": 3000, "status": "listed",
    "created_at": 1_800_000_000.0, "expires_at": 1_800_500_000.0,
    "car_xml": PARTS_CAR_XML, "engine_type": 1, "hp": 100, "tq": 90,
}}, "next_id": 2}, 1_800_000_000.0)
lp_old = old_sim_p.usedcar_listings.get(1) or {}
check([(p["part_id"], p["ptype"]) for p in lp_old.get("parts", [])] == [(5901, "c"), (3701, "e")]
      and uc.parts_trade_value(lp_old.get("parts"), old_sim_p.parts_catalog) == 1000,
      "old listing without a parts list recovers its parts from the saved car snapshot")
check("<decals/>" not in str(lp_old.get("car_xml")) and str(lp_old.get("car_xml")).count("<p ") == 2
      and "<parts/>" not in str(lp_old.get("car_xml")),
      "old tuned listing snapshot is cleaned of the garage <decals/> placeholder on load")
check(uc.clean_listing_car_xml('<car i="2" ci="13"><parts/><decals/></car>')
      == '<car i="2" ci="13"><none n="No installed parts"/></car>'
      and uc.clean_listing_car_xml(uc.LISTING_NO_PARTS_NODE.join(["<car>", "</car>"]))
      == "<car>" + uc.LISTING_NO_PARTS_NODE + "</car>",
      "old stock listing placeholders become the no-installed-parts marker exactly once")

# ====================================================================== listing snapshots feed the stock client's "Installed Parts" popup
def popup_part_names(detail_xml: str) -> list[str]:
    """Mirror UCListingDetail.showPartsList: n of EVERY child of the listing's <car> node."""
    root = ET.fromstring(detail_xml)
    car_node = root[0]
    return [str(child.attrib.get("n")) for child in list(car_node)]


gpop, isim_pop, clock_pop, esim_pop = make_embedded_game()
pop_bot = isim_pop.by_id[5002]
set_main(isim_pop, pop_bot, 90)
pop_bot["garage"] = []
give_spare(isim_pop, pop_bot, 13, "C62828", 1)
pop_bot["wallet"] = 5000
clock_pop[0] += 1.0
isim_pop.tick()
stock_pop = next(x for x in isim_pop.usedcar_listings.values()
                 if x["status"] == "listed" and x["seller_kind"] == "bot" and str(x["seller_id"]) == "5002")
detail_pop = prop_xml(call(gpop, "getclassifieddetail", cid=stock_pop["id"]))
names_pop = popup_part_names(detail_pop)
check(names_pop == ["No installed parts"] and all(n and n != "undefined" and n != "None" for n in names_pop),
      f"stock bot listing's Installed Parts popup lists no undefined entries: {names_pop}")
stock_car_node = ET.fromstring(detail_pop)[0]
check([c.tag for c in list(stock_car_node)] == ["none"]
      and "<parts/>" not in stock_pop["car_xml"] and "<decals/>" not in stock_pop["car_xml"],
      "stock listing snapshot has no garage <parts/>/<decals/> children")

pop_bot2 = isim_pop.by_id[5003]
set_main(isim_pop, pop_bot2, 90)
pop_bot2["garage"] = []
give_spare(isim_pop, pop_bot2, 13, "1565C0", 1, parts=TURBO_PARTS)
pop_bot2["wallet"] = 5000
clock_pop[0] += 1.0
isim_pop.tick()
tuned_pop = next(x for x in isim_pop.usedcar_listings.values()
                 if x["status"] == "listed" and x["seller_kind"] == "bot" and str(x["seller_id"]) == "5003")
detail_pop2 = prop_xml(call(gpop, "getclassifieddetail", cid=tuned_pop["id"]))
names_pop2 = popup_part_names(detail_pop2)
tuned_car_node = ET.fromstring(detail_pop2)[0]
check(sorted(names_pop2) == sorted(["J-Tech Replacement Turbo Manifold", "Nitto 7psi Wastegate Actuator",
                                    "Blowfish Series Intercooler", "J-Tech Tech-80 42 PSI Turbo"])
      and all(c.tag == "p" and c.attrib.get("in") == "1" for c in list(tuned_car_node)),
      f"tuned bot listing's Installed Parts popup lists exactly its four part names: {names_pop2}")
check(all(n and n != "undefined" for n in names_pop2) and "<decals/>" not in tuned_pop["car_xml"],
      "tuned bot listing snapshot has only <p> children and no placeholder names")
two_pop = ET.fromstring(prop_xml(call(gpop, "gettworacerscars", r1acid=tuned_pop["aci"], r2acid=stock_pop["aci"])))
check([c.tag for c in list(two_pop[0])] == ["p"] * 4 and [c.tag for c in list(two_pop[1])] == ["none"],
      "trade-detail car snapshots use the same clean part-only listing XML")

gpop2, isim_pop2, clock_pop2, esim_pop2 = make_embedded_game()
gpop2._add_stock_used_car_locked(47, "Nissan Sentra SE-R", "1565C0")
pop_car = gpop2.cars[-1]
add_installed_part(gpop2, pop_car, 5901, "c")
add_installed_part(gpop2, pop_car, 3701, "e")
rep_pop = call(gpop2, "putcaronclassified", acid=pop_car.i, p=3500, pw="", t=1)
pop_lid = int(re.search(r'i="(\d+)"', prop_xml(rep_pop)).group(1))
acc_pop = isim_pop2.usedcar_listings[pop_lid]
detail_pop3 = prop_xml(call(gpop2, "getclassifieddetail", cid=pop_lid))
names_pop3 = popup_part_names(detail_pop3)
check(sorted(names_pop3) == ["Enjin Pro-S Intake Manifold", "Nitto 4-2-1 Header"]
      and all(n and n != "undefined" for n in names_pop3)
      and "<decals/>" not in acc_pop["car_xml"] and "<parts/>" not in acc_pop["car_xml"],
      f"tuned account listing's Installed Parts popup lists its header and intake manifold: {names_pop3}")
gpop2._add_stock_used_car_locked(13, "Scion tC", "C62828")
stock_acc = gpop2.cars[-1]
rep_pop2 = call(gpop2, "putcaronclassified", acid=stock_acc.i, p=3000, pw="", t=1)
pop_lid2 = int(re.search(r'i="(\d+)"', prop_xml(rep_pop2)).group(1))
names_pop4 = popup_part_names(prop_xml(call(gpop2, "getclassifieddetail", cid=pop_lid2)))
check(names_pop4 == ["No installed parts"] and "<parts/>" not in isim_pop2.usedcar_listings[pop_lid2]["car_xml"]
      and "<decals/>" not in isim_pop2.usedcar_listings[pop_lid2]["car_xml"],
      f"stock account listing's Installed Parts popup shows the no-parts marker, not undefined: {names_pop4}")

if FAILS:
    print(f"test_usedcars: {CHECKS} checks, {len(FAILS)} FAILED")
    sys.exit(1)
print(f"test_usedcars: {CHECKS} checks, 0 failed")
