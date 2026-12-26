"""Offline checks for Milestone 24: simulated car times, town-shop parts buying and build history.

Run:  python nitto1320/tools/test_carparts.py

Uses temporary saves, fake clocks and ephemeral localhost ports only; never
touches work/saves/default or the live stack. Covers the town-shop stock rule,
the mock parts performance model, fit/conflict/FI-system rules, varied bot
shopping, purchase/swap history, time slips and personal bests, persistence and
the live/offline dashboard snapshot.
"""
from __future__ import annotations

import collections
import copy
import json
import random
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))
sys.path.insert(0, str(ROOT / "sim"))

import carparts  # noqa: E402
import economy  # noqa: E402
import ledger  # noqa: E402
import nitrous  # noqa: E402
import playersim  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


CATALOG = carparts.load_catalog(ROOT / "mock" / "parts.json")
CFG = json.loads((ROOT / "sim" / "tournaments.json").read_text(encoding="utf-8"))
BY_RID = {int(r["id"]): r for r in CFG["racers"]}
TOWNS = {100: "Toreno", 200: "Newburge", 300: "Creekside", 400: "Vista Heights", 500: "Diamond Point"}


def fresh_racer(rid: int = 5009, wallet: int = 0, location_id: int = 100) -> dict:
    raw = dict(BY_RID[rid])
    raw.update({
        "stock_weight": float(raw["weight"]), "stock_hp": float(raw["hp"]),
        "stock_rt": float(raw["rt"]), "stock_et_offset": float(raw["et_offset"]),
        "parts_fitted": [], "parts_spare": [], "parts_history": [],
        "wallet": int(wallet), "location_id": int(location_id),
    })
    raw.pop("build_bias", None)
    carparts.apply_stats_to_racer(raw, CATALOG)
    return raw


def fit_parts(racer: dict, part_ids: list[int], cycle: int = 1) -> None:
    racer["parts_fitted"] = [carparts._fit_record(CATALOG["parts"][pid], 100, "Toreno", 1.0, cycle) for pid in part_ids]
    carparts.apply_stats_to_racer(racer, CATALOG)


def find_part(name_fragment: str) -> dict:
    for part in CATALOG["parts"].values():
        if name_fragment.lower() in part["name"].lower():
            return part
    raise AssertionError(f"part {name_fragment!r} not in mock/parts.json")


# ------------------------------------------------------------ catalog + town shops
check(CATALOG["loaded"] is True and len(CATALOG["parts"]) == 109 and len(CATALOG["categories"]) == 56
      and CATALOG["systems"][2] == [87, 86, 61, 62] and CATALOG["systems"][3] == [81, 82],
      f"mock parts catalog loads 109 parts, 56 categories and the client FI system lists: {len(CATALOG['parts'])} parts")
stock = {town: carparts.town_shop_stock_ids(CATALOG, town) for town in TOWNS}
check([len(stock[t]) for t in (100, 200, 300, 400, 500)] == [39, 47, 71, 86, 95]
      and all(stock[a] < stock[b] for a, b in ((100, 200), (200, 300), (300, 400), (400, 500))),
      f"town shop stock grows up the ladder (39/47/71/86/95 parts): {[len(stock[t]) for t in sorted(stock)]}")
check(all(not CATALOG["parts"][pid]["stock"] and CATALOG["parts"][pid]["ptype"] in ("c", "e")
          for ids in stock.values() for pid in ids),
      "town shops never stock factory internals or crate engines (type m); only car/engine parts")
tire_street, tire_sport, tire_slick = find_part("Nitto Street Tire"), find_part("Nitto Sport Tire"), find_part("Nitto Track Slick")
sc_roots, sc_pulley6, sc_twin, sc_pulley9 = (find_part("Nitto Roots Supercharger"), find_part("Nitto 6psi Supercharger Pulley"),
                                              find_part("Nitto Twin-Screw Supercharger"), find_part("Nitto 9psi Supercharger Pulley"))
turbo_j, turbo_intercooler, turbo_manifold, turbo_wg = (find_part("J-Tech Tech-80 42 PSI Turbo"), find_part("Breeze High Flow Intercooler"),
                                                         find_part("Takayami Stainless Turbo Manifold"), find_part("Nitto 12psi Wastegate Actuator"))
ssr_wheel, tirebuyer = find_part("SSR 6-Spoke 18in"), find_part("TireBuyer All-Season Tire")
header_421, header_41 = find_part("Nitto 4-2-1 Header"), find_part("Nitto 4-1 Race Header")
check(tire_street["id"] in stock[100] and tire_sport["id"] not in stock[100] and tire_sport["id"] in stock[200]
      and sc_roots["id"] not in stock[100] and sc_roots["id"] in stock[200] and sc_pulley6["id"] in stock[200]
      and turbo_j["id"] not in stock[200] and turbo_j["id"] in stock[300]
      and sc_twin["id"] not in stock[300] and sc_twin["id"] in stock[400] and sc_pulley9["id"] in stock[400],
      "town stock: Toreno has no sport tire/supercharger/turbo; Newburge stocks the Roots blower; Creekside adds the J-Tech turbo; Vista adds the Twin-Screw")
check(ssr_wheel["id"] not in stock[400] and ssr_wheel["id"] in stock[500]
      and tirebuyer["id"] not in stock[400] and tirebuyer["id"] in stock[500]
      and tire_slick["id"] in stock[400],
      "non-Nitto brands (SSR, TireBuyer) are sold only in their own tier town (Diamond Point); Nitto parts at or below town tier")
toreno_turbo_cats = {CATALOG["parts"][pid]["cat"] for pid in stock[100] if CATALOG["parts"][pid]["cat"] in CATALOG["systems"][2]}
check(toreno_turbo_cats == {86, 61, 62} and 87 not in toreno_turbo_cats
      and turbo_j["id"] not in stock[100] and turbo_j["id"] not in stock[200],
      "Toreno shops stock three turbo ancillary categories but no turbocharger, so no complete turbo kit is available until Creekside")

# ------------------------------------------------------------ lower-ranked town shopping (own town + lower ladder shops)
ladder_tuples = [[t["town_id"] for t in carparts.shopping_towns(t)] for t in (100, 200, 300, 400, 500)]
check(ladder_tuples == [[100], [100, 200], [100, 200, 300], [100, 200, 300, 400], [100, 200, 300, 400, 500]]
      and [t["town_name"] for t in carparts.shopping_towns(400)] == ["Toreno", "Newburge", "Creekside", "Vista Heights"]
      and [t["town_id"] for t in carparts.shopping_towns(9, "", [{"id": 5, "name": "Alpha"}, {"id": 9, "name": "Beta"}, {"id": 12, "name": "Gamma"}])] == [5, 9]
      and [t["town_id"] for t in carparts.shopping_towns(77, "Nowhere")] == [77],
      "shopping towns: a bot may use its own town shop plus every shop lower on the ladder (ladder order, not raw ids); an off-ladder town gets only its own shop")
check(all(carparts.bot_shop_stock_ids(CATALOG, t) == stock[t] for t in TOWNS),
      "with the current mock catalog the reachable part set equals the town's own stock, because every shop's stock is a superset of the lower-ranked shops' stock (the rule is ready for lower-town exclusive parts)")
# Synthetic catalog: non-Nitto parts sold only at Toreno (lid 100) and only at Newburge (lid 200).
synth_cat = copy.deepcopy(CATALOG)
tor_shop_part = copy.deepcopy(header_421)
tor_shop_part.update({"id": 99001, "name": "Toreno Haus Header", "brand": 22, "lid": 100, "cash": 111})
nb_shop_part = copy.deepcopy(find_part("Nitto Lightweight Battery"))
nb_shop_part.update({"id": 99002, "name": "Newburge Feather Cell", "brand": 22, "lid": 200, "cash": 222})
synth_cat["parts"][tor_shop_part["id"]] = tor_shop_part
synth_cat["parts"][nb_shop_part["id"]] = nb_shop_part
offers_100 = carparts.bot_shop_offers(synth_cat, 100, "Toreno")
offers_200 = carparts.bot_shop_offers(synth_cat, 200, "Newburge")
offers_300 = carparts.bot_shop_offers(synth_cat, 300, "Creekside")
check(tor_shop_part["id"] in carparts.town_shop_stock_ids(synth_cat, 100) and tor_shop_part["id"] not in carparts.town_shop_stock_ids(synth_cat, 200)
      and offers_100[tor_shop_part["id"]] == {"town_id": 100, "town_name": "Toreno"}
      and nb_shop_part["id"] not in offers_100 and nb_shop_part["id"] not in carparts.bot_shop_stock_ids(synth_cat, 100)
      and offers_200[tor_shop_part["id"]] == {"town_id": 100, "town_name": "Toreno"}
      and offers_200[nb_shop_part["id"]] == {"town_id": 200, "town_name": "Newburge"}
      and offers_200[header_421["id"]] == {"town_id": 200, "town_name": "Newburge"}
      and offers_300[tor_shop_part["id"]]["town_id"] == 100 and offers_300[nb_shop_part["id"]]["town_id"] == 200,
      "lower-ranked shopping: a Newburge bot can buy a Toreno-only part at Toreno Parts Shop and its own Newburge parts at Newburge; Nitto parts still use its own town shop; a Toreno bot cannot reach a Newburge-only part")
synth_rng_t = random.Random("synth-cands-toreno")
synth_cands_toreno = carparts.upgrade_candidates(fresh_racer(5010, 100000, 100), synth_cat, 100, synth_rng_t, town_name="Toreno")
synth_rng_n = random.Random("synth-cands-newburge")
synth_cands_new = carparts.upgrade_candidates(fresh_racer(5011, 100000, 200), synth_cat, 200, synth_rng_n, town_name="Newburge")
tor_cand = next((c for c in synth_cands_new if c["part_ids"] == [tor_shop_part["id"]]), None)
nb_cand = next((c for c in synth_cands_new if c["part_ids"] == [nb_shop_part["id"]]), None)
nitto_cand = next((c for c in synth_cands_new if c["part_ids"] == [header_421["id"]]), None)
check(tor_cand is not None and tor_cand["parts"][0]["shop_town_id"] == 100 and tor_cand["parts"][0]["shop_town_name"] == "Toreno"
      and nb_cand is not None and nb_cand["parts"][0]["shop_town_id"] == 200
      and nitto_cand is not None and nitto_cand["parts"][0]["shop_town_id"] == 200
      and any(c["part_ids"] == [tor_shop_part["id"]] and c["parts"][0]["shop_town_id"] == 100 for c in synth_cands_toreno)
      and not any(c["part_ids"] == [nb_shop_part["id"]] for c in synth_cands_toreno),
      "upgrade candidates include lower-town-only parts for a higher-ranked bot and tag each with the actual shop it comes from; Toreno candidates cannot include a Newburge-only part")
if tor_cand is not None:
    lower_r = fresh_racer(5011, 0, 200)
    lower_bought = carparts._apply_candidate(lower_r, tor_cand, synth_cat, 200, "Newburge", 9000.0, 9)
    lower_fit = next(p for p in lower_r["parts_fitted"] if p["part_id"] == tor_shop_part["id"])
    lower_ev = lower_r["parts_history"][-1]
    check(lower_bought[0]["town_id"] == 100 and lower_bought[0]["town_name"] == "Toreno" and lower_bought[0]["shop_name"] == "Toreno Parts Shop"
          and lower_fit["town_id"] == 100 and lower_fit["town_name"] == "Toreno"
          and lower_ev["town_id"] == 100 and lower_ev["town_name"] == "Toreno" and lower_ev["shop_name"] == "Toreno Parts Shop"
          and "at Toreno Parts Shop" in lower_ev["note"] and lower_r["location_id"] == 200,
          "a part bought from a lower-ranked town shop is recorded at that lower shop in fitted parts, history and the purchase event, while the bot keeps its home town")
# buy_parts_for_bot end-to-end with a catalog where the only upgrade is a Toreno-only part.
synth_only = copy.deepcopy(synth_cat)
for part in synth_only["parts"].values():
    part["effects"] = {}
synth_only["parts"][tor_shop_part["id"]]["effects"] = copy.deepcopy(tor_shop_part["effects"])
spender_rid = next(rid for rid in sorted(BY_RID) if carparts.ambition_for(rid) == "spender")
lower_buy = None
for seed in range(30):
    lr = fresh_racer(spender_rid, 500, 200)
    lres = carparts.buy_parts_for_bot(lr, synth_only, 200, "Newburge", 9500.0 + seed, 9, random.Random(f"lower-buy-{seed}"))
    if lres["purchases"]:
        lower_buy = (lr, lres, seed)
        break
check(lower_buy is not None and len(lower_buy[1]["purchases"]) == 1
      and lower_buy[1]["purchases"][0]["part_id"] == tor_shop_part["id"]
      and lower_buy[1]["purchases"][0]["town_id"] == 100 and lower_buy[1]["purchases"][0]["town_name"] == "Toreno"
      and lower_buy[0]["wallet"] == 500 - tor_shop_part["cash"] and lower_buy[0]["location_id"] == 200
      and lower_buy[0]["parts_history"][-1]["town_id"] == 100 and "at Toreno Parts Shop" in lower_buy[0]["parts_history"][-1]["note"],
      f"buy_parts_for_bot lets a Newburge bot buy a Toreno-only part at Toreno Parts Shop, pays its price from its wallet and leaves its home town unchanged: {None if lower_buy is None else [(p['name'], p['town_name'], p['price']) for p in lower_buy[1]['purchases']]}")
# A complete kit whose parts come from two reachable shops (Toreno supercharger + Newburge pulley).
synth_kit = copy.deepcopy(CATALOG)
synth_kit["parts"][sc_roots["id"]].update({"brand": 55, "lid": 100})    # sold only at Toreno
synth_kit["parts"][sc_pulley6["id"]].update({"brand": 55, "lid": 200})  # sold only at Newburge
kit_offers_200 = carparts.bot_shop_offers(synth_kit, 200, "Newburge")
kit_cost_200 = carparts.cheapest_fi_kit_cost(synth_kit, [], 200, town_name="Newburge")
kit_cost_100 = carparts.cheapest_fi_kit_cost(synth_kit, [], 100, town_name="Toreno")
kit_rng = random.Random("synth-kit-cands")
synth_kit_cands = carparts.upgrade_candidates(fresh_racer(spender_rid, 0, 200), synth_kit, 200, kit_rng, town_name="Newburge")
sc_synth = next((c for c in synth_kit_cands if c["kind"] == "kit" and c["system"] == 3), None)
check(kit_cost_200 == 2620 and kit_cost_100 == 0
      and kit_offers_200[sc_roots["id"]] == {"town_id": 100, "town_name": "Toreno"}
      and kit_offers_200[sc_pulley6["id"]] == {"town_id": 200, "town_name": "Newburge"}
      and sc_synth is not None and sc_synth["cost"] == 2620,
      f"kit savers can reach a complete Roots kit made of a Toreno-only supercharger and a Newburge-only pulley from Newburge (${kit_cost_200}), while Toreno alone cannot complete it ({kit_cost_100})")
if sc_synth is not None:
    kit_r = fresh_racer(spender_rid, 0, 200)
    kit_bought = carparts._apply_candidate(kit_r, sc_synth, synth_kit, 200, "Newburge", 9900.0, 10)
    hist_by = {e["part_id"]: e for e in kit_r["parts_history"]}
    fit_by = {p["part_id"]: p for p in kit_r["parts_fitted"]}
    check(hist_by[sc_roots["id"]]["town_name"] == "Toreno" and hist_by[sc_roots["id"]]["shop_name"] == "Toreno Parts Shop"
          and hist_by[sc_pulley6["id"]]["town_name"] == "Newburge" and hist_by[sc_pulley6["id"]]["shop_name"] == "Newburge Parts Shop"
          and fit_by[sc_roots["id"]]["town_name"] == "Toreno" and fit_by[sc_pulley6["id"]]["town_name"] == "Newburge"
          and sum(p["price"] for p in kit_bought) == 2620 and kit_r["car_system"] == 3,
          "a multi-shop complete kit books each part at the shop it came from in fitted records, history, purchases and the final kit build")

# ------------------------------------------------------------ performance model + fit rules
stock_r = fresh_racer(5001)
raw5001 = BY_RID[5001]
expected_bt = round(((raw5001["weight"] / raw5001["hp"]) ** (1 / 3)) * 5.825, 3)
expected_ts = round(((raw5001["hp"] / raw5001["weight"]) ** (1 / 3)) * 234.0, 2)
check(stock_r["weight"] == raw5001["weight"] and stock_r["hp"] == raw5001["hp"] and stock_r["rt"] == raw5001["rt"]
      and stock_r["bt"] == expected_bt and stock_r["ts"] == expected_ts
      and stock_r["et"] == round(expected_bt + raw5001["et_offset"], 3) and stock_r["car_system_name"] == "NA / headers",
      f"stock build keeps the exact rookie roster formula (bt/et/ts unchanged): {stock_r['bt']}/{stock_r['et']}/{stock_r['ts']}")

header_r = fresh_racer(5001)
fit_parts(header_r, [header_421["id"]])
check(header_r["et"] < stock_r["et"] and header_r["hp"] > stock_r["hp"] and header_r["ts"] > stock_r["ts"]
      and header_r["rt"] == stock_r["rt"] and header_r["weight"] == stock_r["weight"],
      f"fitting a header lowers ET and raises hp/trap speed, driver RT unchanged: ET {stock_r['et']} -> {header_r['et']} hp {stock_r['hp']} -> {header_r['hp']}")
battery = find_part("Nitto Lightweight Battery")
battery_r = fresh_racer(5001)
fit_parts(battery_r, [battery["id"]])
check(battery_r["weight"] == stock_r["weight"] - 18 and battery_r["hp"] == stock_r["hp"]
      and battery_r["et"] < stock_r["et"] and battery_r["ts"] > stock_r["ts"],
      "a lightweight battery removes exactly 18 lb and lowers ET / raises trap speed without adding power")
tire_r = fresh_racer(5001)
fit_parts(tire_r, [tire_street["id"]])
check(tire_r["bt"] == stock_r["bt"] and tire_r["ts"] == stock_r["ts"] and tire_r["et"] < stock_r["et"]
      and tire_r["et_offset"] < stock_r["et_offset"],
      "tire grip cuts launch ET offset and ET while leaving bracket/power numbers alone")

# Candidate shapes per town for a rich stock car.
def candidate_costs(r: dict, town: int) -> tuple[float, list[dict]]:
    rng = random.Random(f"cand-{r['id']}-{town}")
    cands = carparts.upgrade_candidates(r, CATALOG, town, rng)
    return rng.random(), cands

_, cands_toreno = candidate_costs(fresh_racer(5009, 100000), 100)
_, cands_newburge = candidate_costs(fresh_racer(5009, 100000), 200)
_, cands_creek = candidate_costs(fresh_racer(5009, 100000), 300)
check(cands_toreno and all(set(c["part_ids"]) <= stock[100] for c in cands_toreno)
      and all(c["kind"] == "part" for c in cands_toreno)
      and any(c["part_ids"] == [header_421["id"]] for c in cands_toreno)
      and not any(c["kind"] == "kit" for c in cands_toreno),
      f"Toreno candidates are single parts sold in Toreno, with no complete FI kit ({len(cands_toreno)} candidates)")
new_kits = [c for c in cands_newburge if c["kind"] == "kit"]
check(len(new_kits) == 1 and new_kits[0]["system"] == 3 and set(new_kits[0]["part_ids"]) == {sc_roots["id"], sc_pulley6["id"]}
      and new_kits[0]["cost"] == sc_roots["cash"] + sc_pulley6["cash"],
      f"Newburge offers the complete Roots supercharger kit (${new_kits[0]['cost'] if new_kits else '?'})")
creek_kits = {c["system"]: c for c in cands_creek if c["kind"] == "kit" and not c.get("is_nitrous")}
creek_nitro_kits = [c for c in cands_creek if c["kind"] == "nitrous" and c.get("is_nitrous")]
check(set(creek_kits) == {2, 3} and len(creek_kits[2]["part_ids"]) == 4 and creek_kits[2]["cost"] == 5860
      and set(creek_kits[2]["part_ids"]) == {turbo_j["id"], turbo_intercooler["id"], turbo_manifold["id"], turbo_wg["id"]},
      f"Creekside offers complete turbo (4 parts, ${creek_kits.get(2, {}).get('cost')}) and supercharger kits")
check(len(creek_nitro_kits) == 6
      and all(set(c["part_ids"]) in ({11201, 10301}, {11201, 10304}, {11202, 10301}, {11202, 10304}, {11203, 10301}, {11203, 10304})
              for c in creek_nitro_kits)
      and all(c["cost"] == sum(CATALOG["parts"][pid]["cash"] for pid in c["part_ids"]) for c in creek_nitro_kits)
      and all(not any(CATALOG["parts"][pid]["id"] == 10303 for pid in c["part_ids"]) for c in cands_creek),
      "Creekside offers 6 complete nitrous kits (3 carbon bottles x 2 150-shot jets) and none of the Diamond-only 250 shot")
check(not any(CATALOG["parts"][pid]["ptype"] == "m" for cs in (cands_toreno, cands_newburge, cands_creek) for c in cs for pid in c["part_ids"])
      and all(any(float(v) != 0.0 for v in CATALOG["parts"][pid]["effects"].values()) for c in cands_toreno for pid in c["part_ids"]),
      "bots never get crate engines or zero-effect cosmetic parts as upgrade candidates")

# Same-slot swap + conflict swap on the actual candidate application path.
swap_r = fresh_racer(5009, 0, 300)
fit_parts(swap_r, [header_421["id"]])
_, swap_cands = candidate_costs(swap_r, 300)
up_header = next((c for c in swap_cands if c["kind"] == "part" and c["part_ids"] == [header_41["id"]]), None)
check(up_header is not None and header_421["cat"] in up_header["remove_cats"] and up_header["et_gain"] > 0,
      "a better header in the same slot is a candidate that removes the old header")
if up_header:
    bought = carparts._apply_candidate(swap_r, up_header, CATALOG, 300, "Creekside", 2000.0, 5)
    check([p["part_id"] for p in swap_r["parts_fitted"]] == [header_41["id"]]
          and [p["part_id"] for p in swap_r["parts_spare"]] == [header_421["id"]]
          and swap_r["parts_spare"][0]["replaced_by"] == [header_41["name"]]
          and swap_r["parts_history"][-1]["old_parts"][0]["part_id"] == header_421["id"]
          and bought[0]["action"] == "replaced" and bought[0]["swapped_out"] == [header_421["name"]],
          "swapping headers moves the old one to spares and records old -> new in history and the purchase event")

springs, coilovers = find_part("Nitto Lowering Springs"), find_part("Nitto Track Coilovers")
conflict_r = fresh_racer(5009, 0, 300)
fit_parts(conflict_r, [springs["id"]])
_, conflict_cands = candidate_costs(conflict_r, 300)
coil_cand = next((c for c in conflict_cands if c["kind"] == "part" and c["part_ids"] == [coilovers["id"]]), None)
check(coil_cand is not None and springs["cat"] in coil_cand["remove_cats"]
      and any(p["part_id"] == coilovers["id"] for p in coil_cand["new_fitted"]),
      "coilovers (conflicts with lowering springs) replace the conflicting springs in the fitted build")
if coil_cand:
    carparts._apply_candidate(conflict_r, coil_cand, CATALOG, 300, "Creekside", 2001.0, 5)
    check([p["part_id"] for p in conflict_r["parts_fitted"]] == [coilovers["id"]]
          and [p["part_id"] for p in conflict_r["parts_spare"]] == [springs["id"]]
          and conflict_r["parts_spare"][0]["reason"].startswith("Upgraded"),
          "conflicting springs go to spare parts when coilovers are fitted")

# Complete FI kit install, then switching systems sends the old kit's parts to spares.
turbo_r = fresh_racer(5009, 0, 300)
_, turbo_cands = candidate_costs(turbo_r, 300)
turbo_cand = next(c for c in turbo_cands if c["kind"] == "kit" and c["system"] == 2)
bought_kit = carparts._apply_candidate(turbo_r, turbo_cand, CATALOG, 300, "Creekside", 2010.0, 6)
stock_5009 = fresh_racer(5009)
check(turbo_r["car_system"] == 2 and turbo_r["car_system_name"] == "Turbo"
      and len(turbo_r["parts_fitted"]) == 4 and all(p["kit"] and p["town_name"] == "Creekside" for p in turbo_r["parts_fitted"])
      and len(bought_kit) == 4 and sum(p["price"] for p in bought_kit) == turbo_cand["cost"]
      and turbo_r["hp"] > stock_5009["hp"] * 1.4 and turbo_r["et"] < stock_5009["et"] - 1.0,
      f"complete turbo kit fits four parts, books four purchases and makes the car much faster: hp {stock_5009['hp']}->{turbo_r['hp']}, ET {stock_5009['et']}->{turbo_r['et']}")
_, switch_cands = candidate_costs(turbo_r, 400)
beast_turbo = find_part("Blowfish Beast 40 PSI Turbo")
check(not any(c["kind"] == "kit" and c["system"] == 3 for c in switch_cands),
      "a slower supercharger kit is not offered as an upgrade over the fitted turbo")
beast_cand = next((c for c in switch_cands if c["kind"] == "part" and c["part_ids"] == [beast_turbo["id"]]), None)
check(beast_cand is not None and 87 in beast_cand["remove_cats"] and beast_cand["system"] == 2,
      "a stronger turbocharger at Vista Heights is offered as a single FI slot swap that removes the old turbo")
if beast_cand:
    old_turbo = next(p for p in turbo_r["parts_fitted"] if p["cat"] == 87)
    carparts._apply_candidate(turbo_r, beast_cand, CATALOG, 400, "Vista Heights", 2020.0, 7)
    check(turbo_r["car_system"] == 2 and turbo_r["car_system_name"] == "Turbo"
          and next(p["part_id"] for p in turbo_r["parts_fitted"] if p["cat"] == 87) == beast_turbo["id"]
          and len(turbo_r["parts_fitted"]) == 4
          and len(turbo_r["parts_spare"]) == 1 and turbo_r["parts_spare"][0]["part_id"] == old_turbo["part_id"]
          and turbo_r["parts_spare"][0]["replaced_by"] == [beast_turbo["name"]]
          and any(p["old_parts"] and p["old_parts"][0]["part_id"] == old_turbo["part_id"] for p in turbo_r["parts_history"]),
          "upgrading the turbocharger swaps out the old one into spares and records old -> new in history")

# ------------------------------------------------------------ bot shopping is varied and town-limited
def buy_until_first(rid: int, town: int, wallet: int, cycle: int = 3) -> tuple[dict, dict, str]:
    for seed in range(40):
        r = fresh_racer(rid, wallet, town)
        rng = random.Random(f"shop-probe-{seed}")
        res = carparts.buy_parts_for_bot(r, CATALOG, town, TOWNS[town], 3000.0 + seed, cycle, rng)
        if res["purchases"]:
            return r, res, f"seed-{seed}"
    return fresh_racer(rid, wallet, town), {"purchases": [], "spent": 0, "reserve": 0}, "none"


shop_r, shop_res, shop_seed = buy_until_first(5009, 100, 1000)
shop_ids = [p["part_id"] for p in shop_res["purchases"]]
check(bool(shop_res["purchases"]) and all(pid in stock[100] for pid in shop_ids)
      and shop_r["wallet"] == 1000 - shop_res["spent"]
      and sum(p["price"] for p in shop_res["purchases"]) == shop_res["spent"] > 0
      and all(p["town_name"] == "Toreno" and p["shop_name"] == "Toreno Parts Shop" for p in shop_r["parts_history"])
      and len(shop_r["parts_history"]) == len(shop_res["purchases"])
      and all(p["part_id"] in shop_ids for p in shop_r["parts_fitted"])
      and (shop_r["et"] < stock_r["et"] or shop_r["hp"] > stock_r["hp"]),
      f"a Toreno bot buys Toreno-stocked parts only, pays from its wallet and records the purchases ({shop_seed}): {[(p['name'], p['price']) for p in shop_res['purchases']]}")

# Toreno-only bot with lots of cash over many cycles still never sees above-tier stock.
toreno_r = fresh_racer(5010, 100000, 100)
toreno_bought: list[int] = []
for cyc in range(1, 16):
    toreno_r["wallet"] = 100000
    res = carparts.buy_parts_for_bot(toreno_r, CATALOG, 100, "Toreno", 4000.0 + cyc, cyc,
                                     random.Random(f"toreno-{cyc}"))
    toreno_bought.extend(p["part_id"] for p in res["purchases"])
check(toreno_bought and all(pid in stock[100] for pid in toreno_bought)
      and all(CATALOG["parts"][pid]["lid"] == 100 for pid in toreno_bought)
      and not any(p["cat"] in {81, 82, 87, 86} for p in toreno_r["parts_fitted"]),
      f"even a rich Toreno bot never buys above-Toreno parts: {len(toreno_bought)} purchases, all lid 100")

# A Newburge bot unlocks lid-200 goods (sport tire, blower kit) once it lives there.
new_r = fresh_racer(5011, 100000, 200)
new_bought: list[int] = []
for cyc in range(1, 16):
    new_r["wallet"] = 100000
    res = carparts.buy_parts_for_bot(new_r, CATALOG, 200, "Newburge", 5000.0 + cyc, cyc,
                                     random.Random(f"newburge-{cyc}"))
    new_bought.extend(p["part_id"] for p in res["purchases"])
check(new_bought and all(pid in stock[200] for pid in new_bought)
      and any(CATALOG["parts"][pid]["lid"] == 200 for pid in new_bought)
      and not any(pid in stock[300] - stock[200] for pid in new_bought),
      f"a Newburge bot can buy Newburge's lid-200 parts but nothing from Creekside: {len(new_bought)} purchases")

# Reserve rule invariant: whenever a Strip regular keeps its stake, parts leave at least that stake.
# Savings ambitions: a kit saver banks until it can afford the town's complete FI kit,
# and a home saver banks below the next home fee instead of dribbling cash into parts.
kit_rid = next(rid for rid in sorted(BY_RID) if carparts.ambition_for(rid) == "kit")
kit_r = fresh_racer(kit_rid, 0, 200)
kit_r["wallet"] = 0
kit_early: list[int] = []
kit_buy = None
for cyc in range(1, 30):
    kit_r["wallet"] = int(kit_r["wallet"]) + 300
    before = int(kit_r["wallet"])
    res = carparts.buy_parts_for_bot(kit_r, CATALOG, 200, "Newburge", 7000.0 + cyc, cyc,
                                     random.Random(f"kit-saver-{cyc}"), next_home_fee=15000)
    if res["purchases"]:
        if res["goal"] and kit_buy is None and before < 2620:
            kit_early.extend(p["part_id"] for p in res["purchases"])
        if any(p.get("kit") for p in res["purchases"]) and kit_buy is None:
            kit_buy = (before, list(res["purchases"]))
            break
check(kit_buy is not None and not kit_early and kit_buy[0] >= 2620
      and {p["part_id"] for p in kit_buy[1]} == {sc_roots["id"], sc_pulley6["id"]}
      and kit_r["car_system"] == 3 and kit_r["car_system_name"] == "Supercharger"
      and kit_r["wallet"] == kit_buy[0] - 2620,
      f"a Newburge kit saver banks below $2,620, then buys the complete Roots supercharger kit when it can afford it: {kit_buy[0] if kit_buy else None}")
home_rid = next(rid for rid in sorted(BY_RID) if carparts.ambition_for(rid) == "home")
home_r = fresh_racer(home_rid, 14999, 200)
home_res = carparts.buy_parts_for_bot(home_r, CATALOG, 200, "Newburge", 7100.0, 8,
                                       random.Random("home-saver-check"), next_home_fee=15000)
check(home_res["purchases"] == [] and home_res["reserve"] == 15000 and home_r["wallet"] == 14999
      and home_res.get("goal") == 15000 and home_r["parts_fitted"] == [],
      "a home saver $1 short of the $15,000 Creekside fee keeps its cash for the home instead of buying parts")

reserve_seen = 0
for seed in range(30):
    r = fresh_racer(5001, 300, 100)
    # Force a cycle where 5001 rolls rivals so the reserve path is exercised.
    cyc = next(c for c in range(1, 30) if economy.activity_for(r, c) == "rivals"
               and economy.activity_for(r, c + 1) == "rivals") + 1
    res = carparts.buy_parts_for_bot(r, CATALOG, 100, "Toreno", 6000.0 + seed, cyc, random.Random(f"reserve-{seed}"))
    stake = economy.style_stake(str(r["style"]))
    if res["reserve"] >= stake:
        reserve_seen += 1
        check(r["wallet"] >= stake, f"reserve probe seed {seed}: wallet {r['wallet']} fell below own stake ${stake}")
check(reserve_seen >= 1, f"the Rivals-stake reserve path was exercised at least once ({reserve_seen} seeds kept the stake)")

# A fresh sim's first boundary: varied purchases, ledger balanced, time slips, plan.
tmp = Path(tempfile.mkdtemp(prefix="nitto_carparts_"))
try:
    clock = [1_800_000_000.0]
    save_file = tmp / "playersim_parts.json"
    sim = playersim.PlayerSim(save_path=save_file, now_fn=lambda: clock[0])
    with sim.lock:
        sim.bot_race_at = clock[0] + 1_000_000.0
    plan1 = dict(sim.activities)
    roster1_before = [dict(r) for r in sim.racers]
    tour1_ids = {rid for rid, act in plan1.items() if act == "tournament"}
    wins1 = {rid: int(economy.cycle_result(next(r for r in roster1_before if r["id"] == rid),
                                           roster1_before, 1, sim.tournaments)["rounds_won"])
             for rid in tour1_ids}
    expected_slips1 = sum(wins1.values())
    clock[0] += 360.0
    check(sim.tick() is True and sim.economy_cycle == 1, "parts rig: first boundary settles")
    snap = sim.dashboard()
    totals = snap["totals"]
    buyers = [v for v in snap["racers"] if v["parts_count"] > 0]
    part_names = collections.Counter(p["name"] for v in snap["racers"] for p in v["parts_fitted"])
    check(len(buyers) >= 3 and len(part_names) >= 2 and totals["parts_bought"] >= len(buyers)
          and totals["parts_spent_total"] == -totals["category_totals"].get("part_purchase", 0)
          and totals["parts_spent_total"] > 0 and totals["bots_with_parts"] == len(buyers)
          and all(v["profit"] == v["ledger_profit"] and v["wallet"] >= 0 for v in snap["racers"])
          and totals["profit_total"] == totals["ledger_profit_total"]
          and totals["category_totals"].get("part_purchase") == -sum(v["parts_spent"] for v in snap["racers"]),
          f"first boundary: {len(buyers)} bots bought {totals['parts_bought']} parts for ${totals['parts_spent_total']} across {len(part_names)} different parts; ledger balances")
    check(len(part_names) >= 2 and all(
        all(int(e["part_id"]) in stock[int(v["location_id"])] and int(e["town_id"]) == int(v["location_id"])
            for e in v["parts_history"]) for v in snap["racers"]),
        f"first boundary purchases all came from each bot's own town shop and are varied: {dict(part_names)}")
    check(totals["timing_runs_total"] == expected_slips1 and snap["timing"]["times_total"] == expected_slips1
          and len(snap["recent_times"]) == min(70, expected_slips1) and len(snap["recent_part_history"]) == totals["parts_bought"]
          and all(v["timing"]["runs"] == wins1.get(v["id"], 0) for v in snap["racers"])
          and all(v["car"]["hp"] >= v["car"]["stock_hp"] and v["car"]["et"] <= round(v["car"]["bt"] + v["car"]["et_offset"] + 1e-6, 3)
                  for v in snap["racers"]),
          f"first boundary snapshot carries one tournament time slip per won round ({expected_slips1} slips over {len(tour1_ids)} brackets, none for the {len(roster1_before) - len(tour1_ids)} team racers), the parts purchase feed and per-bot car build stats")
    # Save/load round-trip keeps fitted parts, history, stock base and timing.
    clock[0] += 2.0
    reloaded = playersim.PlayerSim(save_path=save_file, now_fn=lambda: clock[0])
    snap_r = reloaded.dashboard()
    rb = {v["id"]: v for v in snap_r["racers"]}
    check(reloaded.loaded_from_save and all(rb[rid]["parts_fitted"] == v["parts_fitted"]
                                            and rb[rid]["parts_spare"] == v["parts_spare"]
                                            and rb[rid]["parts_history"] == v["parts_history"]
                                            and rb[rid]["timing"]["best_et"] == v["timing"]["best_et"]
                                            and rb[rid]["car"]["hp"] == v["car"]["hp"]
                                            and rb[rid]["car"]["weight"] == v["car"]["weight"]
                                            for rid, v in ((int(x["id"]), x) for x in snap["racers"]))
          and snap_r["timing"]["times_total"] == snap["timing"]["times_total"]
          and snap_r["totals"]["parts_bought"] == snap["totals"]["parts_bought"]
          and snap_r["totals"]["wallet_total"] == snap["totals"]["wallet_total"]
          and snap_r["totals"]["category_totals"] == snap["totals"]["category_totals"],
          "save/load restores fitted parts, spare swaps, purchase history, effective car stats and timing records")
    # Offline snapshot from the same save shows the same parts and times.
    offline = ledger.snapshot_from_save(json.loads(json.dumps(reloaded.export_state())),
                                        ledger.load_locations(ROOT / "mock" / "world.json"),
                                        generated_at=clock[0] + 1.0)
    ob = {v["id"]: v for v in offline["racers"]}
    check(offline["source"] == "save" and offline["totals"]["parts_bought"] == snap["totals"]["parts_bought"]
          and offline["totals"]["parts_spent_total"] == snap["totals"]["parts_spent_total"]
          and offline["totals"]["timing_runs_total"] == snap["totals"]["timing_runs_total"]
          and offline["totals"]["fastest_et"] == snap["totals"]["fastest_et"]
          and len(offline["recent_times"]) == len(snap["recent_times"])
          and all(ob[rid]["parts_fitted"] == v["parts_fitted"] and ob[rid]["parts_history"] == v["parts_history"]
                  and ob[rid]["timing"]["best_ts"] == v["timing"]["best_ts"] for rid, v in ((int(x["id"]), x) for x in snap["racers"])),
          "offline dashboard snapshot from the save shows the same parts, history, car stats and time records as live")

    # ------------------------------------------------------------ time slips + Rivals races + personal bests
    unit_led = ledger.new([fresh_racer(5001), fresh_racer(5004)], 1000.0)
    r1 = fresh_racer(5001)
    r1["id"] = 5001
    t1 = ledger.record_time(unit_led, r1, {"rt": 0.700, "et": 15.000, "ts": 90.0}, 1000.0, 1, "tournament", note="run 1")
    t2 = ledger.record_time(unit_led, r1, {"rt": 0.650, "et": 15.100, "ts": 91.5}, 1001.0, 2, "rivals", race_seq=7, note="run 2")
    bot1 = ledger.bot_financials(unit_led, r1)["timing"]
    check(t1["seq"] == 1 and t2["seq"] == 2 and t1["total"] == 15.7 and t2["total"] == 15.75
          and bot1["best_et"] == 15.0 and bot1["best_et_seq"] == 1 and bot1["best_rt"] == 0.65
          and bot1["best_rt_seq"] == 2 and bot1["best_ts"] == 91.5 and bot1["best_ts_seq"] == 2
          and bot1["best_total"] == 15.7 and bot1["last_et"] == 15.1 and bot1["last_source"] == "rivals"
          and bot1["runs"] == 2 and unit_led["times_total"] == 2 and len(unit_led["times"]) == 2,
          f"record_time keeps best ET/total from the quicker pass, updates best RT/trap and latest values: {bot1}")
    # Race booking carries both cars' times; direct old-style call falls back to current build times.
    r2 = fresh_racer(5004)
    r2["id"] = 5004
    race = ledger.record_bot_race(unit_led, 7, 1002.0, 2, r1, r2, 50, sc_stake=1,
                                  winner_perf={"rt": 0.66, "et": 14.9, "ts": 95.0},
                                  loser_perf={"rt": 0.70, "et": 15.2, "ts": 92.0})
    check(race["winner_rt"] == 0.66 and race["winner_et"] == 14.9 and race["winner_ts"] == 95.0
          and race["winner_total"] == 15.56 and race["loser_et"] == 15.2 and race["loser_total"] == 15.9,
          f"race history rows include both cars' RT/ET/trap/total: {race}")
    race_old = ledger.record_bot_race(unit_led, 8, 1003.0, 2, r1, r2, 25, sc_stake=1)
    check(race_old.get("winner_et") == round(float(r1["et"]), 3) and race_old.get("loser_rt") == round(float(r2["rt"]), 3),
          "direct race booking without perf still stores each car's current build time")
    # Time history cap: total and personal bests keep counting while only 400 entries are kept.
    for i in range(ledger.MAX_TIME_HISTORY + 25):
        ledger.record_time(unit_led, r1, {"rt": 0.8, "et": 16.0 + i * 0.001, "ts": 80.0}, 2000.0 + i, 3, "tournament")
    check(len(unit_led["times"]) == ledger.MAX_TIME_HISTORY and unit_led["timing_seq"] == 2 + ledger.MAX_TIME_HISTORY + 25
          and unit_led["times_total"] == 2 + ledger.MAX_TIME_HISTORY + 25
          and ledger.bot_financials(unit_led, r1)["timing"]["runs"] == 2 + ledger.MAX_TIME_HISTORY + 25
          and ledger.bot_financials(unit_led, r1)["timing"]["best_et"] == 15.0,
          "time-slip feed is capped at 400 while run counts, sequence and personal bests stay complete")
    repaired, changed = ledger.ensure_racers(copy.deepcopy(unit_led), [r1, r2], 5000.0)
    check(repaired["times_total"] >= ledger.MAX_TIME_HISTORY and repaired.get("timing_seq") >= ledger.MAX_TIME_HISTORY,
          "ledger repair keeps timing counters in step with the saved time-slip feed")
    # A skipped slot advances bot_race_seq without settling a race; a saved ledger with
    # one settled race at seq 50 must keep races_total = 1 after repair (not 50).
    skip_led = ledger.new([r1, r2], 1000.0)
    skip_led["races"].append({"seq": 50, "at": 1001.0, "cycle": 1, "winner_id": 5001, "winner_name": "a",
                              "loser_id": 5004, "loser_name": "b", "stake": 25, "sc_stake": 1})
    skip_led["races_total"] = 1
    skip_led["bots"]["5001"]["wins"] = 1
    skip_rep, _ = ledger.ensure_racers(skip_led, [r1, r2], 1002.0)
    skip_led["races_total"] = 50   # simulate an old save inflated to the highest race seq
    skip_rep2, _ = ledger.ensure_racers(skip_led, [r1, r2], 1002.0)
    check(skip_rep["races_total"] == 1 and skip_rep2["races_total"] == 1,
          "ledger repair counts settled races from W-L wins, not the highest race sequence number (skipped slots do not inflate the total)")

    # Live sim bot race: both cars get Rivals time slips and the race row carries the times.
    clock_r = [1_800_100_000.0]
    race_file = tmp / "playersim_race.json"
    sim_race = playersim.PlayerSim(save_path=race_file, now_fn=lambda: clock_r[0])
    with sim_race.lock:
        for rid in economy.STRIP_REGULAR_IDS:
            sim_race.by_id[rid]["wallet"] = 1000
            sim_race.ledger["baseline"][str(rid)] = 1000
        sim_race.economy_cycle = 3
        sim_race.bot_race_at = clock_r[0] + 1.0
    clock_r[0] += 1.1
    check(sim_race.tick() is True and sim_race.bot_race_seq == 1, "Rivals rig: bot race #1 settles")
    ev = sim_race.bot_race_event(0)["event"]
    snap_race = sim_race.dashboard()
    rr = snap_race["recent_races"][0]
    expected_winner_et = ev["r1"]["et"] if ev["win_side"] == 1 else ev["r2"]["et"] if ev else None
    expected_loser_et = ev["r2"]["et"] if ev["win_side"] == 1 else ev["r1"]["et"] if ev else None
    check(ev is not None and rr["seq"] == 1 and rr["winner_et"] == expected_winner_et and rr["loser_et"] == expected_loser_et
          and rr.get("loser_et") is not None and rr.get("winner_rt") is not None and rr.get("winner_ts") is not None
          and snap_race["timing"]["times_total"] == 2 and len(snap_race["recent_times"]) == 2
          and all(t["source"] == "rivals" and t["race_seq"] == 1 for t in snap_race["recent_times"]),
          f"Rivals race records a time slip for both cars and copies RT/ET/trap/total into the race result: {rr}")
    rv = {v["id"]: v for v in snap_race["racers"]}
    for rid in (int(rr["winner_id"]), int(rr["loser_id"])):
        check(rv[rid]["timing"]["runs"] == 1 and rv[rid]["timing"]["best_et"] is not None
              and rv[rid]["timing"]["last_source"] == "rivals",
              f"Rivals bot {rid} has one recorded pass and personal bests after race #1")
    clock_r[0] += 2.0
    reload_race = playersim.PlayerSim(save_path=race_file, now_fn=lambda: clock_r[0])
    snap_race_r = reload_race.dashboard()
    check(snap_race_r["timing"]["times_total"] == 2
          and snap_race_r["recent_races"][0].get("winner_et") == rr.get("winner_et")
          and all({v["id"]: v for v in snap_race_r["racers"]}[rid]["timing"]["best_et"]
                  == rv[rid]["timing"]["best_et"] for rid in (int(rr["winner_id"]), int(rr["loser_id"]))),
          "Rivals race times and personal bests survive a save/load restart")

    # ------------------------------------------------------------ old save without Milestone 24 fields
    old_file = tmp / "playersim_old.json"
    old_state = playersim.PlayerSim(now_fn=lambda: 1_700_000_000.0).export_state()
    for r in old_state["config"]["racers"]:
        for key in ("stock_weight", "stock_hp", "stock_rt", "stock_et_offset", "car_system", "car_system_name",
                    "build_bias", "parts_fitted", "parts_spare", "parts_history", "nitrous_remaining"):
            r.pop(key, None)
    old_state["ledger"].pop("times", None)
    old_state["ledger"].pop("timing_seq", None)
    old_state["ledger"].pop("times_total", None)
    old_file.write_text(json.dumps(old_state), encoding="utf-8")
    old_clock = [1_900_000_000.0]
    old_sim = playersim.PlayerSim(save_path=old_file, now_fn=lambda: old_clock[0])
    old_snap = old_sim.dashboard()
    old_by = {v["id"]: v for v in old_snap["racers"]}
    check(old_sim.loaded_from_save and old_snap["totals"]["parts_bought"] == 0
          and old_snap["totals"]["timing_runs_total"] == 0 and old_snap["recent_times"] == []
          and old_snap["timing"]["times_total"] == 0
          and all(v["parts_fitted"] == [] and v["parts_spare"] == [] and v["timing"]["runs"] == 0
                  and v["car"]["system_name"] == "NA / headers" and v["build_bias"] in carparts.BIAS_INFO
                  for v in old_snap["racers"])
          and old_by[5001]["car"]["hp"] == float(BY_RID[5001]["hp"])
          and old_by[5001]["car"]["et"] == round(expected_bt + BY_RID[5001]["et_offset"], 3),
          "an old save without parts or timing fields loads with stock cars, zero purchases, no time slips and derived build biases")
    saved_old = json.loads(old_file.read_text(encoding="utf-8"))
    check(all("stock_weight" in r and "parts_fitted" in r and "build_bias" in r for r in saved_old["config"]["racers"])
          and "times" in saved_old["ledger"],
          "the loaded old save is rewritten in the new format with stock bases, parts fields and a timing block")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ------------------------------------------------------------ Nitrous for simulated players
BOTTLE10, JET150 = 11201, 10301
_, n2o_creek = candidate_costs(fresh_racer(5009, 100000), 300)
n2o_kits = [c for c in n2o_creek if c.get("is_nitrous")]
check(len(n2o_kits) == 6 and all(c["kind"] == "nitrous" and c["system"] == 1 for c in n2o_kits)
      and all(any(CATALOG["parts"][pid]["cat"] == 112 for pid in c["part_ids"])
              and any(CATALOG["parts"][pid]["cat"] == 103 for pid in c["part_ids"]) for c in n2o_kits)
      and all(c["et_gain"] > 1.5 and c["hp_gain"] > 60 and not c["remove_cats"] for c in n2o_kits),
      f"bots see 6 complete nitrous kits at Creekside, each bottle + jets/fogger scoring a big ET/HP gain: {[(c['cost'], c['et_gain']) for c in n2o_kits[:3]]}")
kit10_150 = next(c for c in n2o_kits if set(c["part_ids"]) == {BOTTLE10, JET150})
n2o_r = fresh_racer(5003, 100000, 300)
base_eff = carparts.effective_stats(carparts.compute_car_stats(
    n2o_r["stock_weight"], n2o_r["stock_hp"], n2o_r["stock_rt"], n2o_r["stock_et_offset"], [], CATALOG))
n2o_bought = carparts._apply_candidate(n2o_r, kit10_150, CATALOG, 300, "Creekside", 9000.0, 9)
check(sorted(p["part_id"] for p in n2o_r["parts_fitted"]) == sorted([BOTTLE10, JET150])
      and n2o_r["nitrous_tank"] == 10.0 and n2o_r["nitrous_shot"] == 150.0 and n2o_r["nitrous_remaining"] == 10.0
      and n2o_r["parts_history"][-1]["kit"] is True
      and all(p["kit_label"].startswith("Nitrous kit:") for p in n2o_bought)
      and carparts.effective_stats(carparts.compute_car_stats(
          n2o_r["stock_weight"], n2o_r["stock_hp"], n2o_r["stock_rt"], n2o_r["stock_et_offset"],
          carparts.normalize_fitted(n2o_r["parts_fitted"], CATALOG), CATALOG))["et"] < base_eff["et"],
      "installing a nitrous kit fits both components, fills the bottle and counts as a big effective upgrade")

# Natural bot shopping path: a rich Creekside spender chooses the turbo kit + nitrous kit itself.
shop_r = fresh_racer(5003, 100000, 300)
shop_rng = random.Random("n2o-buy-1")
shop_res = carparts.buy_parts_for_bot(shop_r, CATALOG, 300, "Creekside", 9000.0, 9, shop_rng, max_parts=2)
shop_cats = [p["cat"] for p in shop_res["purchases"]]
check(112 in shop_cats and 103 in shop_cats and shop_r["nitrous_tank"] > 0 and shop_r["nitrous_shot"] > 0
      and shop_r["nitrous_remaining"] == shop_r["nitrous_tank"]
      and shop_res["spent"] == sum(p["price"] for p in shop_res["purchases"])
      and shop_r["wallet"] == 100000 - shop_res["spent"]
      and any("Nitrous kit" in p["kit_label"] for p in shop_res["purchases"]),
      f"a bot with cash at Creekside buys a nitrous kit through the normal town-shop loop: {[(p['name'], p['price']) for p in shop_res['purchases']]}")
# Other towns do not offer nitrous kits to bots: no Toreno/Newburge candidates.
_, n2o_toreno = candidate_costs(fresh_racer(5009, 100000), 100)
_, n2o_newburge = candidate_costs(fresh_racer(5009, 100000), 200)
check(not any(c.get("is_nitrous") for c in n2o_toreno + n2o_newburge),
      "Toreno and Newburge bots have no nitrous candidates (nitrous starts at Creekside in the mock catalog)")

# Race use: one heads-up pass burns the bottle and improves ET/TS; an empty bottle does nothing.
perf_off = economy.race_performance(shop_r, random.Random(7), use_nitrous=False)
perf_on = economy.race_performance(shop_r, random.Random(7), use_nitrous=True)
check(perf_off["nitrous_active"] is False and perf_on["nitrous_active"] is True
      and perf_on["et"] < perf_off["et"] - 0.5 and perf_on["ts"] > perf_off["ts"] + 3.0
      and perf_on["nitrous_used"] > 0.0 and perf_off["nitrous_used"] == 0.0,
      f"a bot nitrous pass improves ET and trap speed and reports fuel use: {perf_off['et']}->{perf_on['et']} used {perf_on['nitrous_used']} lb")
shop_r["nitrous_remaining"] = 0.0
perf_empty = economy.race_performance(shop_r, random.Random(7), use_nitrous=True)
check(perf_empty["nitrous_active"] is False and perf_empty["nitrous_used"] == 0.0
      and perf_empty["et"] == perf_off["et"] and perf_empty["ts"] == perf_off["ts"],
      "an empty nitrous bottle gives no bot ET/TS bonus")
shop_r["nitrous_remaining"] = 4.0
adj_half = economy.nitrous_adjusted(shop_r, shop_r["et"], shop_r["ts"])
check(adj_half["active"] and adj_half["used"] == 4.0 and 0.0 < shop_r["et"] - adj_half["et"] < 1.4,
      f"a partly filled bottle covers only its remaining 4 lb and gives a smaller ET gain ({(shop_r['et'] - adj_half['et']):.3f} s)")

tmp2 = Path(tempfile.mkdtemp(prefix="nitto_n2o_bot_"))
try:
    clock_n = [3_000_000.0]
    sim_n = playersim.PlayerSim(save_path=tmp2 / "playersim.json", now_fn=lambda: clock_n[0], buy_parts=False)
    with sim_n.lock:
        for rid in (5001, 5004):
            r = sim_n.by_id[rid]
            fit_parts(r, [BOTTLE10, JET150], cycle=1)
            r["location_id"] = 300
            r["wallet"] = 1000
        # Park the two bots in a 2-bot Rivals lobby queue for the current cycle.
        cyc_n = sim_n.economy_cycle + 1
        sim_n.activity_cycle = cyc_n
        sim_n.activities = {rid: ("rivals" if rid in (5001, 5004) else "tournament") for rid in sim_n.by_id}
        sim_n.rivals_queue_cycle = cyc_n
        sim_n.rivals_queue_ids = [5001, 5004]
        sim_n.bot_race_at = clock_n[0] + 3600.0
        ev = sim_n._run_bot_race_locked(clock_n[0], 1)
        r1, r2 = sim_n.by_id[5001], sim_n.by_id[5004]
        check(ev is not None and ev["r1"]["nitrous_used"] > 0 and ev["r2"]["nitrous_used"] > 0
              and ev["r1"]["nitrous_left"] == 0.0 and ev["r2"]["nitrous_left"] == 0.0
              and r1["nitrous_remaining"] == 0.0 and r2["nitrous_remaining"] == 0.0,
              f"an actual simulated Rivals race burns both bots' nitrous bottles: {ev['r1']['nitrous_used']} / {ev['r2']['nitrous_used']} lb")
        # Milestone 49 queue rule: while both 2-bot lobby racers are still on track no
        # new race can start; once that race has finished (clock past its playback
        # window) they are free and booked again, and run the next race with empty bottles.
        ev_early = sim_n._run_bot_race_locked(clock_n[0] + 1.0, 2)
        check(ev_early is None and sorted(sim_n.rivals_racing) == [5001, 5004],
              "no new bot race can start while the previous race's two bots are still on track")
        clock_n[0] += 30.0
        ev2 = sim_n._run_bot_race_locked(clock_n[0], 2)
        check(ev2 is not None and ev2["r1"]["nitrous_used"] == 0.0 and ev2["r2"]["nitrous_used"] == 0.0,
              "the next race is run without nitrous while the bottles are empty")

        # Human Rivals heads-up race: the bot uses nitrous and burns fuel; bracket mode leaves it alone.
        fit_parts(r1, [BOTTLE10, JET150], cycle=2)
        r1["nitrous_remaining"] = 10.0
        base_et = float(r1["et"])
        res_hu = sim_n.match({"opponent_id": 5001, "mode": "heads_up", "player_rt": 0.5, "player_et": 15.0})
        check(res_hu.get("opponent_et", 99.0) < base_et - 1.0 and res_hu.get("opponent_nitrous_used", 0.0) > 0.0
              and res_hu.get("opponent_nitrous_left", 99.0) < 10.0 and r1["nitrous_remaining"] < 10.0,
              f"a bot sprays nitrous in a heads-up race vs a human and uses fuel: ET {base_et} -> {res_hu.get('opponent_et')}, left {r1['nitrous_remaining']}")
        left_before = float(r1["nitrous_remaining"])
        et_before = float(r1["et"])
        res_br = sim_n.match({"opponent_id": 5001, "mode": "bracket", "player_rt": 0.5, "player_et": 12.5,
                              "player_bt": 12.5, "street_cred": False})
        check(res_br.get("opponent_et") == et_before and res_br.get("opponent_nitrous_used") is None
              and r1["nitrous_remaining"] == left_before,
              "a bracket race does not spray nitrous or burn bot fuel")

        # Cycle boundary: the empty bottles are refilled at the Repair Shop for $40 each (10 lb x $4).
        sim_n._save("before refill test")
        saved_before = {r["id"]: int(r["wallet"]) for r in sim_n.racers}
        clock_n[0] += 361.0
        sim_n.tick(clock_n[0])
        r1, r2 = sim_n.by_id[5001], sim_n.by_id[5004]
        refill_notes = [ev for ev in sim_n.ledger["recent"]
                        if "Refilled nitrous at the Repair Shop" in str(ev.get("note", ""))
                        and int(ev.get("bot_id", 0)) in (5001, 5004)]
        check(r1["nitrous_remaining"] == 10.0 and r2["nitrous_remaining"] == 10.0
              and len(refill_notes) == 2 and all(int(ev["amount"]) == -40 for ev in refill_notes)
              and r1["wallet"] < saved_before[5001] and r2["wallet"] < saved_before[5004],
              f"bots refill empty 10 lb nitrous bottles at the boundary for $40 each: wallet {saved_before[5001]}->{r1['wallet']} / {saved_before[5004]}->{r2['wallet']}")

        # Persistence: nitrous fuel and kit parts survive a save/load restart.
        r1["nitrous_remaining"] = 4.5
        sim_n._save("n2o persistence test")
        clock_n[0] += 10.0
        sim_n2 = playersim.PlayerSim(save_path=tmp2 / "playersim.json", now_fn=lambda: clock_n[0], buy_parts=False)
        loaded1 = sim_n2.by_id[5001]
        check(sim_n2.loaded_from_save and loaded1["nitrous_tank"] == 10.0 and loaded1["nitrous_shot"] == 150.0
              and loaded1["nitrous_remaining"] == 4.5
              and sorted(p["part_id"] for p in loaded1["parts_fitted"]) == sorted([BOTTLE10, JET150]),
              f"a reloaded bot keeps its nitrous kit and 4.5 lb remaining fuel: {loaded1['nitrous_remaining']}")
finally:
    shutil.rmtree(tmp2, ignore_errors=True)

if FAILS:
    print(f"\nCAR PARTS FAILED: {len(FAILS)} problem(s)")
    sys.exit(1)
print("CAR PARTS OK: town-shop stock rule, mock parts performance, fit/conflict/FI swaps, varied bot buying, purchase/swap history, time slips and persistence verified")
