"""Offline checks for the mock parts / tuning / forced induction / dyno / engine swap / paint / sales layer.

Run:  python nitto1320/tools/test_tuning.py
Needs no game client and no running server (uses the real mock/server.py).
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "mock"))

import server  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def make_game() -> server.GameState:
    g = server.GameState()
    g.lid = 500
    g.money = 1000000
    g.points = 5000
    return g


def http(g: server.GameState, action: str, **params) -> str:
    """Call GameState.handle_http with parse_qs-style params and return the plain reply."""
    q = {"action": [action]} | {k: [str(v)] for k, v in params.items()}
    return g.handle_http(action, q)


def fields(reply: str) -> dict[str, str]:
    """Pull 'key','quoted value' pairs out of a propList reply (single-quoted XML values)."""
    out = {}
    for m in re.finditer(r'"([a-z0-9]+)",(\'[^\']*\'|"[^"]*"|-?\d+(?:\.\d+)?|\[[^\]]*\])', reply):
        out[m.group(1)] = m.group(2)[1:-1] if m.group(2)[0] in "'\"" else m.group(2)
    return out


def tuned(g: server.GameState) -> list[server.OwnedPart]:
    """Owned parts that are not factory stock internals."""
    return [o for o in g.owned_parts if not g.parts_by_id.get(o.part_id, {}).get("stock")]


def by_pid(g: server.GameState, pid: int) -> server.OwnedPart:
    return next(o for o in g.owned_parts if o.part_id == pid)


def stock_owned(g: server.GameState) -> list[server.OwnedPart]:
    return [o for o in g.owned_parts if g.parts_by_id.get(o.part_id, {}).get("stock")]


def xml_attr(xml: str, key: str) -> str | None:
    m = re.search(rf'{key}="([^"]*)"', xml)
    return m.group(1) if m else None


def ids_of(owned: list[server.OwnedPart]) -> list[int]:
    return [o.ai for o in owned]


# ---------------------------------------------------------------------------
# Catalog and XML shapes
# ---------------------------------------------------------------------------

g = make_game()
check(len(g.groups) == 7, f"expected 7 part groups, got {len(g.groups)}")
check(len(g.part_cats) == 54, f"expected 54 part categories (53 catalog categories + Custom Gear Box special shop item), got {len(g.part_cats)}")
check(len(g.parts_catalog) == 96, f"expected 96 catalog parts, got {len(g.parts_catalog)}")
check(sum(1 for p in g.parts_catalog if p["ptype"] == "c") == 71, "71 car parts")
check(sum(1 for p in g.parts_catalog if p["ptype"] == "e") == 19, "19 engine-internal parts (11 tuned + 8 stock)")
check(sum(1 for p in g.parts_catalog if p["ptype"] == "m") == 6, "6 crate-engine products")
check(sum(1 for p in g.parts_catalog if p["stock"]) == 8, "8 factory stock internals")
check(g.internals_cats == [37, 118, 33, 34, 119, 44, 133, 36], f"engine-internal categories: {g.internals_cats}")
check(g.systems == {1: [59], 2: [87, 86, 61, 62], 3: [81, 82]}, f"system categories: {g.systems}")
check(g.dyno_price == 250, "dyno price")
check(g.pricing["swap_engine_fee"] == 100, "engine swap fee from the client dialog")

# Every client cache icon referenced by the catalog must exist.
cache = ROOT / "devclient" / "cache"
if cache.exists():
    for c in g.part_cats:
        # 13 (tires), 61, 62 and 82 have no category icon in the 1.003 cache.
        if c["id"] in (13, 61, 62, 82):
            continue
        p = cache / "partCategories" / f"{c['id']}.swf"
        check(p.exists(), f"missing cache icon for category {c['id']}")
    for part in g.parts_catalog:
        if part["di"]:
            p = cache / "parts" / f"{part['cat']}_{part['di']}.swf"
            check(p.exists(), f"missing part image cache/parts/{part['cat']}_{part['di']}.swf for part {part['id']}")
        b = cache / "brands" / f"{part['brand']}.swf"
        check(b.exists(), f"missing brand logo cache/brands/{part['brand']}.swf for part {part['id']}")
        if part["ptype"] == "m":
            # PartThumbnail builds "cache/parts/" + pt + pid + ".swf" -> m2..m7.swf
            check((cache / "parts" / f"m{part['id']}.swf").exists(), f"missing crate-engine image cache/parts/m{part['id']}.swf")

cats = g.part_categories_xml()
check(cats.startswith("<partCats>") and cats.endswith("</partCats>"), "getallcats root shape")
check("><" in cats and "> <" not in cats, "getallcats XML must be compact (no whitespace between tags)")
check(cats.count('<cat i="901" pi="0" n="Engine" c="1" s="0" cl="FFB300" p="0" pp="0"><r/><k/></cat>') == 1, "engine group node shape")
check('<cat i="59" pi="901" n="Headers" c="0" s="0" p="0" pp="0"><r></r><k></k></cat>' in cats, "Headers leaf shape")
check('<cat i="82" pi="902" n="Supercharger Pulleys" c="0" s="0" p="0" pp="0"><r><c i="81"/></r><k></k></cat>' in cats, "pulley requirement node")
check('<cat i="124" pi="904" n="Coilovers" c="0" s="0" p="0" pp="0"><r></r><k><c i="114"/></k></cat>' in cats, "coilover conflict node")
check('<cat i="87" pi="902" n="Turbochargers" c="0" s="0" p="0" pp="0"><r></r><k></k></cat>' in cats, "turbo system category node")
check('<cat i="132" pi="901" n="Crate Engines" c="0" s="0" p="0" pp="0"><r></r><k></k></cat>' in cats, "crate engine category node")
for c in g.part_cats:
    node = re.search(rf'<cat i="{c["id"]}"[^>]*>(.*?)</cat>', cats).group(1)
    check(node.startswith("<r>") and "</r><k>" in node, f"category {c['id']} req/conflict container shape")

parts = g.parts_catalog_xml()
check(parts.startswith("<parts>") and parts.endswith("</parts>"), "getallparts d root shape")
check(len(re.findall(r"<p ", parts)) == 88, f"catalog XML lists 88 sellable parts (82 replaced/old + 6 crate): {len(re.findall(r'<p ', parts))}")
check(all(f'i="{p["id"]}"' not in parts for p in g.parts_catalog if p["stock"]), "stock internals are never listed for sale")
ids = [p["id"] for p in g.parts_catalog]
check(len(ids) == len(set(ids)), "part ids unique")
for old in (4901, 4902, 5401, 4101, 8801):
    check(old not in g.parts_by_id, f"old bolt-on forced-induction part {old} removed")
p5901 = re.search(r'<p i="5901"[^>]*/>', parts).group(0)
for attr, val in {"pi": "59", "t": "c", "p": "900", "pp": "9", "l": "100", "b": "66"}.items():
    check(f'{attr}="{val}"' in p5901, f"part 5901 attr {attr}={val}: {p5901}")
p3402 = re.search(r'<p i="3402"[^>]*/>', parts).group(0)
check('t="e"' in p3402 and 'pi="34"' in p3402, f"camshafts 3402 is an engine part: {p3402}")
p8702 = re.search(r'<p i="8702"[^>]*/>', parts).group(0)
check('t="c"' in p8702 and 'pi="87"' in p8702, f"GT35 turbo is a system car part: {p8702}")
p5 = re.search(r'<p i="5"[^>]*/>', parts).group(0)
check('t="m"' in p5 and 'pi="132"' in p5 and 'p="6500"' in p5 and 'pp="65"' in p5 and 'n="3.8L V6 Twin-Turbo Crate Engine"' in p5, f"crate engine 5 XML: {p5}")
eng_parts = g.parts_catalog_xml(only_type="e")
check(eng_parts.count("<p ") == 11 and p3402 in eng_parts and p8702 not in eng_parts, "engine-only catalog filter")
crate_parts = g.parts_catalog_xml(only_type="m")
check(crate_parts.count("<p ") == 6 and p5 in crate_parts and p5901 not in crate_parts, "crate-engine-only catalog filter")
check(g.parts_by_id[1402]["di"] == 2 and g.parts_by_id[1402]["ps"] == 17, "wheel 1402 di/ps")
check(any(p["cat"] == 13 and p["di"] for p in g.parts_catalog), "tires have cache image ids")
check(g.parts_by_id[8702]["effects"]["turbo_flow"] == 38 and g.parts_by_id[8702]["effects"]["max_psi"] == 40, "Blowfish Beast turbo physics effects")
check(g.parts_by_id[6202]["effects"]["default_psi"] == 12 and g.parts_by_id[6202]["effects"].get("max_psi", 0) == 0, "wastegate physics effects (default boost only)")
check(g.parts_by_id[4402]["effects"]["compression"] == 1.25 and g.parts_by_id[4401]["effects"]["compression"] == -0.2, "piston compression effects")

# ---------------------------------------------------------------------------
# HTTP catalog endpoints
# ---------------------------------------------------------------------------

reply = http(g, "getallcats")
check(reply.startswith('"d",\'<partCats>'), "getallcats reply carries d XML")
reply = http(g, "getallparts", acid="1", m="0")
check('"d",\'<parts>' in reply and '"d1",\'<owned></owned>\'' in reply, "getallparts reply d + d1")
reply = http(g, "getdescription", id="5901", pt="c")
check(reply == '"s",1,"d",\'<n2>Nitto 4-2-1 Header. Mock tuning part. Effects while installed: +3.0% torque.</n2>\'', "getdescription reply")
reply = http(g, "getdescription", id="8702", pt="c")
check(reply.startswith('"s",1,"d",\'<n2>Turbo system part (Turbochargers slot). Mock physics: up to 40 psi and 38 airflow') and reply.endswith('</n2>\''), f"getdescription GT35: {reply[:140]}")
reply = http(g, "getdescription", id="999999", pt="c")
check(reply == '"s",0', "getdescription unknown -> s=0")
reply = http(g, "getcarpartsbin", acid="1")
check(reply == '"d",\'<partsBin><p ai="1" i="0" pi="132" t="m" pt="m" n="1.8L I4 (Compact)" p="0" di="0" pdi="0" ps="0" cc="0" in="1"/></partsBin>\'', f"car parts bin only lists the fitted engine node: {reply}")
check(reply == http(g, "getcarpartsbin", acid="1"), "car parts bin deterministic")
reply = http(g, "getpartsbin")
check(reply == '"d",\'<partsBin></partsBin>\'', "empty spare parts bin reply")

# Paint data lives in the login idMap (client reads iniXML.idMap.getpaintcats / getpaints).
login = g.login_xml()
check("<getpaintcats id=\"getpaintcats\"><pc i=\"-2\" l=\"100\"" in login, "login carries getpaintcats rows")
check("<getpaints id=\"getpaints\"><paint l=\"100\" c=\"FF1744\"/>" in login, "login carries getpaints swatches")
check(login.count("<paint l=") == 5 * len(g.paint_cfg["palette"]), "paints listed for all 5 locations")
# The dyno price lives on the indexed <dyno id="dyno"> node itself (dynoXML.firstChild.attributes.p).
check('<dyno id="dyno" i="0" n="Dyno Pull" p="250" t="0" m="0"/>' in login, "login carries dyno price node")
pc = g.paint_categories_xml()
check(pc.startswith("<paintCats>") and '<pc i="-2" l="500" p="1500" pp="15">Full car paint job</pc>' in pc, "paint category -2")
check('<pc i="-1" l="100" p="700" pp="7">Main Body</pc>' in pc and '<pc i="65" l="100" p="200" pp="2">Spoiler</pc>' in pc, "paint category -1 / panel")

# ---------------------------------------------------------------------------
# Engines: one mock engine per garage car + factory stock internals + physics inputs
# ---------------------------------------------------------------------------

g = make_game()
check(len(g.engines) == 1 and g.cars[0].ae == 1, "starter car has engine #1")
e = g.engines[0]
check(e.et == 1 and e.ei == 2 and e.name == "1.8L I4 (Compact)" and e.boost == -1, f"starter engine: {e}")
st1 = g.engine_installed_parts(e.aeid, include_stock=True)
check(len(st1) == 8 and sorted(g.parts_by_id[o.part_id]["cat"] for o in st1) == sorted(g.internals_cats), "starter engine owns 8 factory internals")
check(all(o.installed and o.engine_id == e.aeid and 900001 <= o.ai < 900100 for o in st1), "factory internals use the 900xxx ai range")
check(g.engine_installed_parts(e.aeid) == [], "factory internals are hidden from installed tuned parts")
check('pt="e"' not in g.car_xml(g.cars[0]), "factory internals are not written into the car XML")
reply = http(g, "egue")
check(reply == '"s",1,"d",\'<engines><e i="1" ei="2" n="1.8L I4 (Compact)"/></engines>\'', f"egue reply: {reply}")
car = g.cars[0]
prof0 = g.vehicle_profile(car)
check(prof0["weight"] == 2600 and prof0["peak_tq"] == 140.0 and prof0["peak_rpm"] == 2600 and prof0["redline"] == 6500, f"starter fixture base profile: {prof0}")
check(prof0["hpi"] == 0 and prof0["torque_scale"] == 1.0 and prof0["z_limit"] == 14.5 and prof0["fuel_limit"] == 14.5, "Compact stock physics inputs")
check(prof0["turbo_flow"] == 14.5 and prof0["max_boost"] == 0 and prof0["boost_type"] == "N" and prof0["boost_setting"] == 0, "stock Compact is NA")
check(prof0["compression"] == 0 and prof0["airhpi"] == 0 and prof0["chip"] == 0, "stock Compact has zero compression/airhpi/chip")
check(prof0["durability"] == {"piston": 120.0, "rod": 140.0, "valve": 110.0, "gasket": 130.0, "block": 160.0}, f"stock durabilities: {prof0['durability']}")
d0 = g.simulate_dyno(car)
check(len(d0["rows"]) == 51 and d0["rows"][0]["rpm"] == 1700 and d0["rows"][-1]["rpm"] == 6700, f"stock dyno sweep to rev limiter 6700: {d0['rows'][0]['rpm']}..{d0['rows'][-1]['rpm']}")
check(d0["peak_tq"]["tq"] == 141.4 and d0["peak_tq"]["rpm"] == 2600, f"stock starter-fixture dyno torque (+1% ECUtune): {d0['peak_tq']}")
check(d0["peak_hp"]["hp"] == 90.56 and d0["peak_hp"]["rpm"] == 4200, f"stock starter-fixture dyno hp: {d0['peak_hp']}")
check(all(r["ecu_tune"] == 0.01 and r["boost_power"] == 0 and r["system_power"] == 0 and r["compression_delta"] == 0 for r in d0["rows"]), "stock NA dyno rows only carry the +1% ECU tune")
check(all(r["flow_maxed"] == 1 for r in d0["rows"]), "stock NA never flags the flow limit")
tq0 = g.torque_values(car)
check(len(tq0) == 101 and max(tq0) == 140.0 and tq0[26] == 140.0 and tq0[65] == 24.0, "torque_values is the 101-point calibrated starter STOCK curve")
ex = g.engine_xml(car)
for k, v in {"r": "2600", "v": "0.0000", "a": "6500", "n": "6500", "o": "6700", "p": "1.050", "c": "0", "d": "N", "e": "0", "u": "0", "x": "14.50", "y": "14.50", "z": "14.50", "w": "0.0000", "ac": "0.000", "ad": "0", "aa": "4", "ab": "16", "ae": "120", "af": "140", "ag": "110", "ah": "130", "ai": "160", "ar": "0", "sl": "6200", "es": "1"}.items():
    check(f'{k}="{v}"' in ex, f"stock engine XML {k}={v}: {ex}")
r = http(g, "buycar", cid="13", pt="m", c="C62828")  # Scion tC (model 13, cash 6500)
check(r.startswith('"s",2'), f"buycar for engine test: {r[:60]}")
check(len(g.engines) == 2 and g.cars[1].ae == 2 and len(g.engine_installed_parts(2, include_stock=True)) == 8, "bought car gets engine #2 with its own 8 stock internals")
check(g.engines[1].ei == 2 and "2.4L I4" in g.engines[1].name and g.engines[1].et == 1, f"Scion engine: {g.engines[1]}")
check('ae="2" et="1"' in g.car_xml(g.cars[1]), "car XML carries ae/et")
reply = http(g, "egue")
check('<e i="2" ei="2" n="2.4L I4 (Scion tC)"/>' in reply, f"egue lists both engines: {reply}")
ok, st = g.dev_update({"money": 1000})
check(ok and len(st["parts"]) == 16 and sum(1 for p in st["parts"] if p["stock"]) == 16, "snapshot carries both engines' stock internals")

# ---------------------------------------------------------------------------
# Engine-internal parts (t="e"): ebep purchase, egep catalog, installenginepart
# ---------------------------------------------------------------------------

g = make_game()
car = g.cars[0]  # 1.8L I4 Compact, 2600 lb, redline 6500, airflow 14.5
r = http(g, "egep", aeid="1", m="0")
fs = fields(r)
check(fs.get("d", "").count("<p ") == 11 and "<p i=\"3402\" pi=\"34\" t=\"e\"" in fs.get("d", ""), "egep returns the engine-internal catalog only (11 tuned parts)")
check(fs.get("d1") == "<owned></owned>", "egep owned list starts empty")
check('i="3400"' not in fs.get("d", ""), "stock internals are not for sale in egep")
r = http(g, "egep", aeid="99", m="0")
check('"d",\'<parts></parts>\',"d1",\'<owned></owned>\'' in r, "egep unknown engine -> empty")
# ebep: engine-shopping purchase, no auto-install
r = http(g, "ebep", epid="3402", pt="m")
check(r == '"d1",\'<n2 s="2" b="996400"/>\'', f"ebep camshafts cash: {r}")
check(g.money == 996400 and len(tuned(g)) == 1, "ebep adds one tuned part")
o3402 = tuned(g)[0]
check(o3402.ptype == "e" and not o3402.installed and o3402.engine_id is None and o3402.ai == 1, "tuned engine part starts as spare with ai=1")
r = http(g, "ebep", epid="3402", pt="p")
check(r == '"d1",\'<n2 s="0"></n2>\'', "ebep duplicate refused")
r = http(g, "ebep", epid="8702", pt="m")
check(r == '"d1",\'<n2 s="0"></n2>\'', "ebep refuses car parts")
r = http(g, "ebep", epid="3400", pt="m")
check(r == '"d1",\'<n2 s="0"></n2>\'' and g.money == 996400, "ebep refuses factory stock parts")
r = http(g, "ebep", epid="5", pt="m")
check(r == '"d1",\'<n2 s="0"></n2>\'' and g.money == 996400, "ebep refuses crate engines")
r = http(g, "ebep", epid="4401", pt="p")
check(r == '"d1",\'<n2 s="1" b="4990"/>\'', f"ebep forged pistons with points: {r}")
check(g.points == 4990 and tuned(g)[1].ptype == "e" and tuned(g)[1].ai == 2, "points charged for engine part")
r = http(g, "ebep", epid="3401", pt="m")  # lid 300, home 500 -> ok, 2100
check(r == '"d1",\'<n2 s="2" b="994300"/>\'', f"ebep stage 1 cams: {r}")
r = http(g, "ebep", epid="4402", pt="m")  # lid 400
check(r == '"d1",\'<n2 s="2" b="992550"/>\'', f"ebep high-comp pistons: {r}")
g.lid = 100
r = http(g, "ebep", epid="3601", pt="m")  # lid 400 above home 100 -> cash refused
check(r == '"d1",\'<n2 s="-5"></n2>\'' and g.money == 992550, "ebep cash above home tier -> s=-5, no charge")
r = http(g, "ebep", epid="3601", pt="p")  # points work anywhere
check(r == '"d1",\'<n2 s="1" b="4964"/>\'', f"ebep crankshaft with points: {r}")
g.points = 1
r = http(g, "ebep", epid="3301", pt="p")
check(r == '"d1",\'<n2 s="-3"></n2>\'' and g.points == 1, "ebep insufficient points -> s=-3")
g.points = 5000
g.money = 10
r = http(g, "ebep", epid="3301", pt="m")
check(r == '"d1",\'<n2 s="-3"></n2>\'' and g.money == 10, "ebep insufficient funds -> s=-3")
g.money = 1000000
g.lid = 500
r = http(g, "ebep", epid="3301", pt="x")
check(r == '"d1",\'<n2 s="-2"></n2>\'', "ebep bad payment -> s=-2")

# egep d1 now lists owned tuned engine parts (i + t="e"), never stock internals
fs = fields(http(g, "egep", aeid="1", m="0"))
for pid in (3402, 4401, 3401, 4402, 3601):
    check(f'<p i="{pid}" t="e"/>' in fs.get("d1", ""), f"egep owned list contains {pid}")
check(fs.get("d1", "").count("<p ") == 5 and "3400" not in fs.get("d1", ""), "egep owned list excludes car parts and stock internals")

# installenginepart / uninstallenginepart
owned3402 = by_pid(g, 3402)
owned4401 = by_pid(g, 4401)
p0 = g.vehicle_profile(car)
r = http(g, "installenginepart", aepid=str(owned3402.ai), epid="3402", acid=str(car.i), aeid=str(g.engines[0].aeid))
check(r == '"d",\'<n2 s="1"></n2>\'' and owned3402.installed and owned3402.engine_id == 1 and owned3402.car_id is None, f"installenginepart: {r}")
check('pt="e"' in g.car_xml(car) and f'ai="{owned3402.ai}" i="3402" ci="34"' in g.car_xml(car), "engine part node in car XML with pt=e")
check(not any(o.part_id == 3400 for o in g.owned_parts), "installing tuned cams discards the factory stock cams")
check(len(g.engine_installed_parts(1, include_stock=True)) == 8, "engine still has exactly 8 internals after the swap")
p1 = g.vehicle_profile(car)
check(p1["hpi"] == 0.075 and p1["redline"] == p0["redline"] + 400 and p1["z_limit"] == p0["z_limit"] + 2, f"cams change hpi, redline and airflow limit: {p1['hpi']} {p1['redline']} {p1['z_limit']}")
check(p1["torque_scale"] == 1.075, f"torque_scale is 1 + hpi: {p1['torque_scale']}")
ex = g.engine_xml(car)
check('n="6900"' in ex and 'o="7100"' in ex and 'sl="6600"' in ex and 'v="0.0750"' in ex and 'z="16.50"' in ex, f"engine XML follows engine parts: {ex[:260]}")
d1 = g.simulate_dyno(car)
# hpi .075, z 16.5 > fuel 14.5 -> lean by 2.0 -> ECUtune = 2*2.5 = +5%, damage risk 16.5*2*0.07
check(abs(d1["rows"][0]["ecu_tune"] - 0.05) < 1e-9 and abs(d1["rows"][0]["air_fuel"] - (-2.0)) < 1e-9, f"airflow beyond the stock fuel limit runs lean in the client math: {d1['rows'][0]}")
check(abs(d1["rows"][0]["damage_risk"] - (16.5 * 2.0 * 0.07)) < 1e-6, f"lean mix raises the client damage risk: {d1['rows'][0]['damage_risk']}")
check(d1["peak_hp"]["hp"] > d0["peak_hp"]["hp"], "cams raise the predicted dyno hp")
r = http(g, "installenginepart", aepid=str(owned3402.ai), epid="3402", acid=str(car.i), aeid="1")
check(r == '"d",\'<n2 s="0"></n2>\'', "re-installing an engine part -> s=0")
r = http(g, "installenginepart", aepid="999", epid="3402", acid=str(car.i), aeid="1")
check(r == '"d",\'<n2 s="-1"></n2>\'', "unknown account part -> s=-1")
g.dev_update({"add_parts": [{"id": 5901}]})
r = http(g, "installenginepart", aepid=str(by_pid(g, 5901).ai), epid="5901", acid=str(car.i), aeid="1")  # car part via engine path
check(r == '"d",\'<n2 s="-1"></n2>\'', f"installenginepart refuses car parts: {r}")
bin_xml = http(g, "getcarpartsbin", acid=str(car.i))
check(f'<p ai="{owned3402.ai}" i="3402" pi="34" t="e" pt="e" n="Blowfish FI Elite Series Camshafts"' in bin_xml and 'in="1"' in bin_xml, "engine part in car parts bin")
check(f'<p ai="{owned4401.ai}" i="4401" pi="44" t="e" pt="e" n="Kobi 8:1 Racing Pistons"' in bin_xml and 'in="0"' in bin_xml, "spare engine part listed in car parts bin")
check('<p ai="1" i="0" pi="132" t="m" pt="m" n="1.8L I4 (Compact)" p="0" di="0" pdi="0" ps="0" cc="0" in="1"/>' in bin_xml, "car parts bin includes the fitted engine node")
spare_xml = http(g, "getpartsbin")
check('i="4401"' in spare_xml and 'i="3402"' not in spare_xml and 't="m"' not in spare_xml, "spare parts bin lists only uninstalled tuned parts")
# uninstall via the engine id (client sends the car's ae attribute as aeid)
r = http(g, "uninstallenginepart", aepids=str(owned3402.ai), epids="3402", aeid=str(g.engines[0].aeid))
check(r == '"d",\'<n2 s="1"></n2>\'' and not owned3402.installed and owned3402.engine_id is None, "uninstallenginepart")
check(any(o.part_id == 3400 and o.installed and o.engine_id == 1 for o in g.owned_parts), "uninstalling tuned cams refits factory stock cams")
stock_cam = next(o for o in g.owned_parts if o.part_id == 3400)
r = http(g, "uninstallenginepart", aepids=str(stock_cam.ai), epids="3400", aeid="1")
check(r.startswith('"d",\'<n2 s="-1"><r>Factory parts cannot be uninstalled.') and stock_cam.installed, f"factory stock internals cannot be uninstalled: {r}")
r = http(g, "uninstallenginepart", aepids=str(owned3402.ai), epids="3402", aeid="1")
check(r == '"d",\'<n2 s="0"></n2>\'', "already uninstalled -> s=0")
r = http(g, "uninstallenginepart", aepids="999", epids="3402", aeid="1")
check(r == '"d",\'<n2 s="0"></n2>\'', "unknown part -> s=0")
r = http(g, "uninstallenginepart", aepids=str(owned3402.ai), epids="3402", aeid="99")
check(r == '"d",\'<n2 s="-5"></n2>\'', "unknown engine -> s=-5")
check(g.vehicle_profile(car)["hpi"] == 0 and 'z="14.50"' in g.engine_xml(car), "uninstalling cams restores the engine XML values")
# install on impounded / unknown car & engine
g.impounded[77] = (server.Car(i=77, model=13, name="Scion tC", color="FFFFFF"), time.time())
g.engines.append(server.Engine(aeid=77, car_id=77, name="imp engine"))
g.engines_by_id[77] = g.engines[-1]
r = http(g, "installenginepart", aepid=str(owned3402.ai), epid="3402", acid="77", aeid="77")
check(r == '"d",\'<n2 s="-4"></n2>\'', "installenginepart impounded car -> s=-4")
r = http(g, "installenginepart", aepid=str(owned3402.ai), epid="3402", acid="999", aeid="1")
check(r == '"d",\'<n2 s="-6"></n2>\'', "installenginepart unknown car -> s=-6")
r = http(g, "uninstallenginepart", aepids=str(owned3402.ai), epids="3402", aeid="77")
check(r == '"d",\'<n2 s="-2"></n2>\'', "uninstallenginepart impounded engine car -> s=-2")

# Buying engine parts in the normal car showroom (buyenginepart with d + d1) auto-installs on the car's engine.
g = make_game()
car = g.cars[0]
r = http(g, "buyenginepart", acid=str(car.i), pid="3701", pt="m")
fs = fields(r)
check(fs["d1"] == '<n2 s="2" b="998900" ai="1"/>' and fs["d"] == '<n2 s="1"></n2>', f"buyenginepart reply: {r}")
owned3701 = by_pid(g, 3701)
check(owned3701.ptype == "e" and owned3701.installed and owned3701.engine_id == 1, "showroom engine part auto-installs on the engine")
check(g.vehicle_profile(car)["hpi"] == 0.03 and g.vehicle_profile(car)["z_limit"] == 17.5, "intake manifold raises hpi and the overall airflow limit")
check('v="0.0300"' in g.engine_xml(car) and 'z="17.50"' in g.engine_xml(car), "engine XML carries intake manifold physics")
check(not any(o.part_id == 3700 for o in g.owned_parts), "stock intake manifold discarded")
r = http(g, "buyenginepart", acid=str(car.i), pid="5901", pt="m")  # car part via engine path -> refused
check('"d1",\'<n2 s="0"></n2>\'' in r and g.money == 998900, "buyenginepart refuses car parts")
r = http(g, "buyenginepart", acid=str(car.i), pid="3701", pt="m")  # already owned
check('"d1",\'<n2 s="0"></n2>\'' in r and g.money == 998900, "buyenginepart refuses duplicate")

# ---------------------------------------------------------------------------
# Buying parts (cash, points, availability, errors)
# ---------------------------------------------------------------------------

g = make_game()
car = g.cars[0]
r = http(g, "buypart", acid=str(car.i), pid="5901", pt="m", pvid="0", c="0")
fs = fields(r)
check(fs["d"] == '<n2 s="1"></n2>' and fs["d1"] == '<n2 s="2" b="999100" ai="1"/>', f"buy 5901 reply: {r}")
check(g.money == 999100 and len(tuned(g)) == 1 and tuned(g)[0].installed and tuned(g)[0].ai == 1, "5901 bought, paid, installed")
check('<p ai="1" i="5901" ci="59" n="Nitto 4-2-1 Header" in="1" cc="0" pdi="0" di="0" pt="c" ps="0" sl="10000"/>' in g.car_xml(car), "installed part node in car XML")
bin_xml = http(g, "getcarpartsbin", acid=str(car.i))
check('<p ai="1" i="5901" pi="59" t="c" pt="c" n="Nitto 4-2-1 Header" p="450" di="0" pdi="0" ps="0" cc="0" in="1"/>' in bin_xml, "car parts bin node shape")
check('t="e"' not in http(g, "getpartsbin") and 't="m"' not in http(g, "getpartsbin"), "installed parts and fitted engines are not spare parts")
r = http(g, "buypart", acid=str(car.i), pid="5901", pt="m")
check('"d1",\'<n2 s="0"></n2>\'' in r and g.money == 999100, "duplicate purchase refused, no charge")

# Points purchase.
r = http(g, "buypart", acid=str(car.i), pid="2701", pt="p")
fs = fields(r)
check(fs["d1"] == '<n2 s="1" b="4991" ai="2"/>' and g.points == 4991, f"points purchase of 2701: {r}")
check(g.money == 999100, "points purchase does not touch money")

# Unknown part, wrong type, bad payment, insufficient funds, insufficient points, location gating.
r = http(g, "buypart", acid=str(car.i), pid="999999", pt="m")
check('"d1",\'<n2 s="0"></n2>\'' in r, "unknown part -> s=0 purchase")
r = http(g, "buypart", acid=str(car.i), pid="3402", pt="m")  # engine part via car path
check('"d1",\'<n2 s="0"></n2>\'' in r and g.money == 999100, "car path refuses engine parts")
r = http(g, "buypart", acid=str(car.i), pid="3400", pt="m")  # factory stock part
check('"d1",\'<n2 s="0"></n2>\'' in r and g.money == 999100, "car path refuses factory stock parts")
r = http(g, "buypart", acid=str(car.i), pid="5", pt="m")  # crate engine via buypart
check('"d1",\'<n2 s="0"></n2>\'' in r and g.money == 999100, "buypart refuses crate engines")
r = http(g, "buypart", acid=str(car.i), pid="9601", pt="x")
check('"d1",\'<n2 s="-2"></n2>\'' in r, "bad payment -> s=-2")
g.money = 10
r = http(g, "buypart", acid=str(car.i), pid="9601", pt="m")
check('"d1",\'<n2 s="-3"></n2>\'' in r and g.money == 10 and len(tuned(g)) == 2, "insufficient funds -> s=-3, nothing added")
g.money = 1000000
g.lid = 200
r = http(g, "buypart", acid=str(car.i), pid="9702", pt="m")  # lid 300
check('"d1",\'<n2 s="-5"></n2>\'' in r, "cash purchase above home tier -> s=-5")
r = http(g, "buypart", acid=str(car.i), pid="9702", pt="p")
check('"d1",\'<n2 s="1" b="4982" ai="3"/>\'' in r and g.points == 4982, "same part can be bought with points from lower home")
g.lid = 500
r = http(g, "buypart", acid=str(car.i), pid="1404", pt="m")  # branded 500-only wheel
check('"d1",\'<n2 s="2" b="997400" ai="4"/>\'' in r, f"branded wheel cash purchase at 500: {r}")
r = http(g, "buypart", acid="999", pid="9601", pt="m")
check('"d1",\'<n2 s="-8"></n2>\'' in r, "unknown car -> s=-8")
g.impounded[55] = (server.Car(i=55, model=13, name="Scion tC", color="FFFFFF"), time.time())
r = http(g, "buypart", acid="55", pid="9601", pt="m")
check('"d1",\'<n2 s="-6"></n2>\'' in r, "impounded car -> s=-6")
check(g.money == 997400, "failed purchases never charge")

# ---------------------------------------------------------------------------
# Requirements / conflicts on normal parts + one-part-per-slot
# ---------------------------------------------------------------------------

g = make_game()
car = g.cars[0]
# Springs (114) install normally; Coilovers (124) conflict with springs -> purchase succeeds, install refused (-1).
r = http(g, "buypart", acid=str(car.i), pid="11401", pt="m")
check('"d",\'<n2 s="1"></n2>\'' in r, "springs install")
r = http(g, "buypart", acid=str(car.i), pid="12401", pt="m")
fs = fields(r)
check(fs["d"] == '<n2 s="-1"><r>Nitto Lowering Springs</r></n2>' and fs["d1"].startswith('<n2 s="2"'), f"coilover conflict on buy: {r}")
coil = by_pid(g, 12401)
check(not coil.installed, "conflicting coilovers stay spare")
r = http(g, "installpart", acpid=str(coil.ai), pid="12401", acid=str(car.i))
check(r == '"d",\'<n2 s="-1"><r>Nitto Lowering Springs</r></n2>\'', "garage install still blocked by conflict")
spring = by_pid(g, 11401)
r = http(g, "uninstallpart", acpids=str(spring.ai), pids="11401", acid=str(car.i))
check(r == '"d",\'<n2 s="1"></n2>\'' and not spring.installed, "springs uninstalled")
r = http(g, "installpart", acpid=str(coil.ai), pid="12401", acid=str(car.i))
check(r == '"d",\'<n2 s="1"></n2>\'' and coil.installed, "coilovers install once springs are gone")
r = http(g, "uninstallpart", acpids=str(coil.ai), pids="12401", acid=str(car.i))
check(r.startswith('"d",\'<n2 s="1">'), "coilovers uninstall")

# One part per category: installing a second header moves the first to spare parts.
g3 = make_game()
c3 = g3.cars[0]
http(g3, "buypart", acid=str(c3.i), pid="5901", pt="m")
r = http(g3, "buypart", acid=str(c3.i), pid="5902", pt="m")
check('"d",\'<n2 s="1"></n2>\'' in r, "second header installs")
h1 = by_pid(g3, 5901)
h2 = by_pid(g3, 5902)
check(not h1.installed and h2.installed, "old header swapped into spare parts")
check(g3.car_xml(c3).count('ci="59"') == 1, "only one header in car XML")

# The req list path in try_install: pulley (82) requires category 81 (supercharger). Force et=3 with no blower.
g4 = make_game()
c4 = g4.cars[0]
g4.dev_update({"add_parts": [{"id": 8201}]})
pulley = tuned(g4)[0]
g4.engines[0].et = 3
res = g4.try_install_locked(pulley, c4)
check(res == '<n2 s="-2"><r>Requires: Superchargers</r></n2>', f"pulley requires supercharger: {res}")
check(not pulley.installed, "pulley not installed without supercharger")
g4.engines[0].et = 1

# ---------------------------------------------------------------------------
# Forced-induction system wizard
# ---------------------------------------------------------------------------

g = make_game()
car = g.cars[0]  # 1.8L I4 Compact, et=1
stock_dyno = g.simulate_dyno(car)
# Buying system parts in the showroom: paid, but auto-install refused (-2) so they land in spare parts.
r = http(g, "buypart", acid=str(car.i), pid="8702", pt="m")
fs = fields(r)
check(fs["d"].startswith('<n2 s="-2"><r>Part of a Turbo system') and fs["d1"] == '<n2 s="2" b="994800" ai="1"/>', f"turbo part buy: {r}")
t8702 = tuned(g)[0]
check(not t8702.installed and t8702.ptype == "c" and g.money == 994800, "turbo charger bought into spare parts")
check(g.vehicle_profile(car)["et"] == 1 and g.vehicle_profile(car)["torque_scale"] == 1.0, "no system effect on the car yet")
# Direct installpart is refused for system parts while the car is NA.
r = http(g, "installpart", acpid=str(t8702.ai), pid="8702", acid=str(car.i))
check(r.startswith('"d",\'<n2 s="-2"><r>Requires a complete Turbo system'), f"direct turbo install while NA: {r}")

# getsystemparts for a system with only some parts owned: one category per required slot, children are owned options.
g.dev_update({"add_parts": [{"id": 8602}, {"id": 6102}]})
gs = http(g, "getsystemparts", acid=str(car.i), etid="2")
fs = fields(gs)
xml = fs.get("d", "")
check(gs.startswith('"s",1') and xml.startswith("<n2>") and xml.endswith("</n2>"), "getsystemparts reply shape")
check('<c i="87" n="Turbochargers"><s ai="1" i="8702" pi="87" n="Blowfish Beast 40 PSI Turbo">38 max airflow, +40 psi max boost</s></c>' in xml, f"turbo category with owned option: {xml[:240]}")
check('<c i="86" n="Intercoolers"><s ai="2" i="8602" pi="86" n="Breeze High Flow Intercooler">+6.0% system power</s></c>' in xml, "intercooler category with owned option")
check('<c i="61" n="Turbo Manifolds"><s ai="3" i="6102" pi="61" n="Takayami Stainless Turbo Manifold">+2 airflow limit, +3.0% system power</s></c>' in xml, f"manifold category with owned option: {xml[:400]}")
check('<c i="62" n="Wastegates"></c>' in xml, "wastegate category without owned options is empty")
check(xml.count("<s ") == 3 and xml.count("<c ") == 4, "3 options across 4 categories")
check(gs.count("\\") == 0, "no stray escapes in getsystemparts XML")
# Unknown params -> s=0 ("Engine not Found" alert in the client).
check(http(g, "getsystemparts", acid="999", etid="2") == '"s",0', "getsystemparts unknown car -> s=0")
check(http(g, "getsystemparts", acid=str(car.i), etid="9") == '"s",0', "getsystemparts bad etid -> s=0")

# Incomplete swaps are rejected with -1 and change nothing.
for bad in ("1,2,3", "1,2,3,999", "1,1,2,3", "1,2,3,4"):
    r = http(g, "systemswap", acid=str(car.i), etid="2", aepids=bad)
    check(r == '"s",-1', f"incomplete systemswap {bad} -> s=-1: {r}")
check(g.engines[0].et == 1 and not any(o.installed for o in tuned(g)), "failed systemswap changes nothing")

# Buy the last part and install the full turbo system.
http(g, "buypart", acid=str(car.i), pid="6202", pt="m")
g.dev_update({"add_parts": [{"id": 5901, "install": True}]})  # a header is on the NA car and must be removed by the turbo swap
check(by_pid(g, 5901).installed and by_pid(g, 5901).car_id == car.i, "header installed before turbo swap")
inter = by_pid(g, 8602)
man = by_pid(g, 6102)
waste = by_pid(g, 6202)
check((t8702.ai, inter.ai, man.ai, waste.ai) == (1, 2, 3, 4), "account part ids 1..4 for the turbo parts")
r = http(g, "systemswap", acid=str(car.i), etid="2", aepids="1,2,3,4")
fs = fields(r)
check(fs.get("s") == "1" and '"s",1,"d",\'<garage><car ' in r, f"systemswap turbo reply: {r[:90]}")
car_xml = g.car_xml(car)
check(g.engines[0].et == 2 and 'et="2"' in car_xml, "engine switched to et=2")
for own in (t8702, inter, man, waste):
    check(own.installed and own.car_id == car.i, f"turbo part {own.part_id} installed")
hdr = by_pid(g, 5901)
check(not hdr.installed, "header moved to spare parts when the turbo system went in")
prof = g.vehicle_profile(car)
check(prof["torque_scale"] == 1.0 and prof["hpi"] == 0.0, "FI hardware does not add placeholder torque_pct any more")
check(prof["et"] == 2 and prof["boost_type"] == "T" and prof["turbo_flow"] == 38.0, f"turbo physics inputs: {prof}")
check(prof["max_boost"] == 40 and prof["boost_setting"] == 12 and prof["default_boost"] == 12, "Blowfish Beast 40 PSI turbo -> 40 max, 12 default from the 12psi wastegate")
check(prof["z_limit"] == 16.5 and prof["fuel_limit"] == 14.5 and prof["airhpi"] == 0.11 and prof["compression"] == 0, f"turbo flow limits/system power: z={prof['z_limit']} y={prof['fuel_limit']} w={prof['airhpi']}")
ex = g.engine_xml(car)
for k, v in {"e": "12", "u": "40", "d": "T", "x": "38.00", "z": "16.50", "y": "14.50", "w": "0.1100"}.items():
    check(f'{k}="{v}"' in ex, f"turbo engine XML {k}={v}: {ex[:300]}")
# Individual uninstall of a system part is blocked (use the wizard).
r = http(g, "uninstallpart", acpids=str(t8702.ai), pids="8702", acid=str(car.i))
check(r.startswith('"d",\'<n2 s="-1"><r>Uninstall the complete Turbo system'), f"individual turbo uninstall blocked: {r}")

# Client-math dyno: boost moves the curve; airflow limit flags and damage risk follow.
def dyno_peaks(game, boost=None, chip=None):
    e = game.engine_for_car(car.i)
    if boost is not None:
        e.boost = boost
    if chip is not None:
        e.chip = chip
    d = game.simulate_dyno(car)
    return d["peak_hp"]["hp"], d["peak_tq"]["tq"], d

hp_na = stock_dyno["peak_hp"]["hp"]
hp_b0, tq_b0, d_b0 = dyno_peaks(g, boost=0)
hp_b12, tq_b12, d_b12 = dyno_peaks(g, boost=12)
hp_b24, tq_b24, d_b24 = dyno_peaks(g, boost=24)
check(hp_b0 == 93.02 and tq_b0 > stock_dyno["peak_tq"]["tq"], f"turbo kit at 0 psi still adds its hardware system power: {hp_na} -> {hp_b0}")
check(hp_b0 < hp_b12 < hp_b24 and tq_b0 < tq_b12 < tq_b24, f"more boost = more predicted power: {hp_b0:.2f} < {hp_b12:.2f} < {hp_b24:.2f}")
row3800 = next(r for r in d_b24["rows"] if r["rpm"] == 3800)
# 24 psi: tfs 22 capped by overallAirFlowLimit 16.5 -> airLimit 16.5, airLoss (22-16.5)/2=2.75, used 13.75
# hpBoost = 0.075*24 = 1.8 -> boostPower 1.8*13.75/100 = 0.2475; systemPower 0.11-0.0275 = 0.0825
# fuel: min(16.5+0, 14.5) = 14.5 -> lean by 2.0 -> ECUtune 2*2.5 = +5%, damage risk 16.5*2*0.07 = 2.31
check(abs(row3800["boost_psi"] - 24) < 1e-6 and abs(row3800["boost_power"] - 0.2403) < 1e-9, f"boost power at full boost: {row3800}")
check(abs(row3800["system_power"] - 0.0785) < 1e-9, f"system power loses half the capped airflow: {row3800['system_power']}")
check(row3800["airflow_limit"] == 16.5 and row3800["flow_maxed"] == 0, "flow limit flagged at 24 psi because turboFlow 22 > overallAirFlowLimit 16.5")
check(row3800["air_fuel"] == -2.0 and row3800["ecu_tune"] == 0.05 and abs(row3800["damage_risk"] - 2.31) < 1e-9, f"capped airflow runs lean of the stock fuel limit: {row3800}")
row12 = next(r for r in d_b12["rows"] if r["rpm"] == 3800)
check(row12["flow_maxed"] == 1 and row12["air_fuel"] == 0.0 and row12["ecu_tune"] == 0.01 and abs(row12["damage_risk"] - 0.114) < 1e-9, f"12 psi (tfs 11.4 < 16.5): {row12}")
check(row3800["damage_risk"] > row12["damage_risk"], "more airflow = higher client damage risk")
check(d_b24["peak_hp"]["hp"] == 122.72 and d_b12["peak_hp"]["hp"] == 105.27, f"predicted starter-fixture turbo hp: {hp_b12} / {hp_b24}")
# A/F trim: lean adds ECUtune power and damage risk; rich is clamped by the stock fuel limit here (still lean of 16.5).
hp_lean, _, d_lean = dyno_peaks(g, boost=24, chip=-5)
row_lean = next(r for r in d_lean["rows"] if r["rpm"] == 3800)
check(abs(row_lean["air_fuel"] - (-5.0)) < 1e-9 and abs(row_lean["ecu_tune"] - 0.10) < 1e-9, f"lean trim +10% ECUtune: {row_lean}")
check(abs(row_lean["damage_risk"] - 16.5 * 5 * 0.07) < 1e-6, f"lean damage risk: {row_lean['damage_risk']}")
check(hp_lean > hp_b24 + 3, f"lean trim raises dyno hp: {hp_b24:.2f} -> {hp_lean:.2f}")
hp_rich, _, d_rich = dyno_peaks(g, boost=24, chip=5)
row_rich = next(r for r in d_rich["rows"] if r["rpm"] == 3800)
check(row_rich["air_fuel"] == -2.0 and row_rich["ecu_tune"] == 0.05 and hp_rich == hp_b24, f"rich trim is capped by the stock fuel limit 14.5: {row_rich}")

# systemswap to the same et with other owned parts swaps parts within the system.
g.dev_update({"add_parts": [{"id": 8701}]})
new_turbo = by_pid(g, 8701)
r = http(g, "systemswap", acid=str(car.i), etid="2", aepids=f"{new_turbo.ai},{inter.ai},{man.ai},{waste.ai}")
check('"s",1' in r and new_turbo.installed and not t8702.installed, "swapping in a different turbo within the system")
g.engines[0].boost = 12  # the dyno_peaks() helper left 24 saved; a T28 is clamped to its hardware anyway
prof = g.vehicle_profile(car)
check(prof["turbo_flow"] == 30.0 and prof["max_boost"] == 42 and prof["z_limit"] == 16.5 and prof["boost_setting"] == 12, f"J-Tech 42 PSI turbo physics: {prof['turbo_flow']} {prof['max_boost']} {prof['z_limit']} {prof['boost_setting']}")
ex = g.engine_xml(car)
check('u="42"' in ex and 'x="30.00"' in ex and 'e="12"' in ex, "engine XML follows the swapped J-Tech turbo")
check(g.simulate_dyno(car)["peak_hp"]["hp"] < hp_b12, f"smaller T28 at 12 psi flows less than the GT35 at 12 psi: {g.simulate_dyno(car)['peak_hp']['hp']} vs {hp_b12}")

# Uninstall the turbo system: needs headers; swap menu lists only owned header options.
gs = http(g, "getsystemparts", acid=str(car.i), etid="1")
fs = fields(gs)
check(gs.startswith('"s",1') and '"s",1,"d",\'<n2><c i="59" n="Headers">' in gs and f'<s ai="{hdr.ai}" i="5901" pi="59" n="Nitto 4-2-1 Header">+3.0% torque</s>' in fs["d"], f"NA swap menu: {gs}")
r = http(g, "systemswap", acid=str(car.i), etid="1", aepids="")
check(r == '"s",-1', "NA swap without a header -> s=-1")
r = http(g, "systemswap", acid=str(car.i), etid="1", aepids=str(hdr.ai))
check('"s",1' in r and g.engines[0].et == 1, "systemswap back to NA")
check(hdr.installed and all(not o.installed for o in (new_turbo, inter, man, waste)), "header installed, turbo parts returned to spare")
check(g.vehicle_profile(car)["hpi"] == 0.03 and g.vehicle_profile(car)["torque_scale"] == 1.03, "header adds +3% hpi after returning to NA")
ex = g.engine_xml(car)
check('et="1"' in g.car_xml(car) and 'e="0"' in ex and 'u="0"' in ex and 'd="N"' in ex and 'x="14.50"' in ex, f"NA engine XML values: {ex[:220]}")
check(g.engines[0].boost == -1, "returning to NA clears the saved boost setting")

# Supercharger path: needs a supercharger + pulley; no turbo parts.
g = make_game()
car = g.cars[0]
stock_dyno = g.simulate_dyno(car)
for pid in (8102, 8202, 8702, 5901):
    http(g, "buypart", acid=str(car.i), pid=str(pid), pt="m")
s8102 = by_pid(g, 8102)
s8202 = by_pid(g, 8202)
t8702 = by_pid(g, 8702)
hdr = by_pid(g, 5901)
gs = http(g, "getsystemparts", acid=str(car.i), etid="3")
check('<c i="81" n="Superchargers"><s ai="' in gs and '<c i="82" n="Supercharger Pulleys"><s ai="' in gs, f"supercharger swap menu: {gs[:160]}")
# Missing pulley -> rejected.
r = http(g, "systemswap", acid=str(car.i), etid="3", aepids=str(s8102.ai))
check(r == '"s",-1', "supercharger without pulley -> s=-1")
# Swap with both; turbo part never installed here.
r = http(g, "systemswap", acid=str(car.i), etid="3", aepids=f"{s8102.ai},{s8202.ai}")
check('"s",1' in r and g.engines[0].et == 3 and s8102.installed and s8202.installed and not t8702.installed, "supercharger system installs")
prof = g.vehicle_profile(car)
check(prof["boost_type"] == "S" and prof["max_boost"] == 9 and prof["boost_setting"] == 9 and prof["turbo_flow"] == 20.0, f"supercharger physics: {prof['boost_type']} {prof['max_boost']} {prof['boost_setting']} {prof['turbo_flow']}")
check(prof["airhpi"] == 0.05 and prof["z_limit"] == 14.5 and prof["hpi"] == 0.0 and prof["torque_scale"] == 1.0, "supercharger system power and flow inputs")
ex = g.engine_xml(car)
for k, v in {"d": "S", "u": "9", "e": "9", "x": "20.00", "w": "0.0500", "z": "14.50"}.items():
    check(f'{k}="{v}"' in ex, f"supercharged engine XML {k}={v}: {ex[:260]}")
check('et="3"' in g.car_xml(car), "car XML et=3")
d_super = g.simulate_dyno(car)
row_s = next(r for r in d_super["rows"] if r["rpm"] == 3800)
# Non-"T" boost: lag 0, range = 9; with rpm >= pb the full 9 psi arrives; hpBoost = 9*0.075 = 0.675
# tfs = 20 > z 14.5 -> airLimit 14.5, airLoss (20-14.5)/2 = 2.75, boostUsed 11.75 -> boostPower 0.0793; systemPower 0.0225
check(abs(row_s["boost_psi"] - 9) < 1e-6 and row_s["boost_power"] == round(0.675 * (14.5 - (20 - 14.5) / 2) / 100, 4), f"supercharger boost power: {row_s}")
check(row_s["airflow_limit"] == 14.5 and row_s["system_power"] == 0.0225 and row_s["flow_maxed"] == 0, f"supercharger caps on the overall airflow limit: {row_s}")
check(d_super["peak_hp"]["hp"] > stock_dyno["peak_hp"]["hp"] + 8, f"supercharger adds predicted power: {stock_dyno['peak_hp']['hp']:.2f} -> {d_super['peak_hp']['hp']:.2f}")
# Switching from supercharger to turbo removes the supercharger parts and installs the turbo system.
r = http(g, "systemswap", acid=str(car.i), etid="2", aepids=str(t8702.ai))
check(r == '"s",-1', "turbo needs all 4 parts")
g.dev_update({"add_parts": [{"id": 8601}, {"id": 6101}, {"id": 6201}]})
ais = [t8702.ai] + [o.ai for o in tuned(g) if o.part_id in (8601, 6101, 6201)]
r = http(g, "systemswap", acid=str(car.i), etid="2", aepids=",".join(map(str, ais)))
check('"s",1' in r and g.engines[0].et == 2 and not s8102.installed and not s8202.installed and t8702.installed, f"supercharger -> turbo swap: {r[:80]}")
prof = g.vehicle_profile(car)
check(prof["max_boost"] == 40 and prof["boost_setting"] == 7 and prof["turbo_flow"] == 38.0 and prof["airhpi"] == 0.055 and prof["z_limit"] == 15.5, f"GT35+cast manifold+7psi wastegate physics: max {prof['max_boost']} default {prof['boost_setting']} flow {prof['turbo_flow']} w {prof['airhpi']} z {prof['z_limit']}")
# Unknown/impounded car codes.
g.impounded[88] = (server.Car(i=88, model=13, name="Scion tC", color="FFFFFF"), time.time())
check(http(g, "systemswap", acid="88", etid="2", aepids="1") == '"s",-10', "systemswap impounded car -> s=-10")
check(http(g, "systemswap", acid="999", etid="2", aepids="1") == '"s",-12', "systemswap unknown car -> s=-12")
check(http(g, "systemswap", acid=str(car.i), etid="9", aepids="1") == '"s",-1', "systemswap bad etid -> s=-1")

# ---------------------------------------------------------------------------
# Dyno garage
# ---------------------------------------------------------------------------

g = make_game()
car = g.cars[0]
# No boost controller / tuner / gauges installed -> controllers report "No Controller".
check(http(g, "changeboost", acid=str(car.i), bs="6") == '"s",1', "no boost controller -> s=1")
check(http(g, "changeairfuel", acid=str(car.i), af="2") == '"s",1', "no engine management -> s=1")
check(http(g, "changeshiftlightrpm", acid=str(car.i), slr="6000") == '"s",0', "no gauges -> s=0")
# Buy a dyno session.
before = g.money
r = http(g, "buydyno", acid=str(car.i))
fs = fields(r)
check(fs["s"] == "1" and fs["b"] == str(before - 250) and g.money == before - 250 and g.dyno_pulls == 1, f"buydyno reply: {r[:90]}")
check(fs["d"].startswith('<n2 r="') and '"t",[' in r, "buydyno returns engine XML and torque list")
check(len(fs["d"]) > 50 and 'f="3.23"' in fs["d"] and 'k="0"' in fs["d"] and 'l="4.4"' in fs["d"] and 's="1.0208"' in fs["d"] and 'x="14.50"' in fs["d"] and 'aa="4"' in fs["d"], f"buydyno engine XML content (Integra stock gears): {fs['d'][:160]}")
tq_list = json.loads(fs["t"])
check(len(tq_list) == 101 and max(tq_list) == 140.0, "buydyno torque list is the 101-point calibrated stock curve")
# Errors.
g.money = 100
r = http(g, "buydyno", acid=str(car.i))
check(r == '"s",-2' and g.money == 100 and g.dyno_pulls == 1, "buydyno insufficient funds -> s=-2, no charge")
g.money = 100000
check(http(g, "buydyno", acid="999") == '"s",0', "buydyno unknown car -> s=0")
g.impounded[66] = (server.Car(i=66, model=13, name="Scion tC", color="FFFFFF"), time.time())
check(http(g, "buydyno", acid="66") == '"s",-3', "buydyno impounded car -> s=-3")
g.member = True
before = g.money
r = http(g, "buydyno", acid=str(car.i))
check(fields(r)["s"] == "1" and g.money == before, "members get a free dyno session")
g.member = False

# Controllers need the right installed part (23 boost controller, 26 tuner, 15 gauges) and a valid car.
g = make_game()
car = g.cars[0]
for pid in (2301, 2601, 1501, 8702, 8602, 6101, 6201, 8102, 8202):
    http(g, "buypart", acid=str(car.i), pid=str(pid), pt="m")
# Boost controller only works when a turbo/super system is active on the engine.
check(http(g, "changeboost", acid=str(car.i), bs="6") == '"s",1', "boost controller on NA engine -> no controller")
check(http(g, "changeboost", acid=str(car.i), bs="99") == '"s",1', "boost controller on NA engine ignores value")
ok, st = g.dev_update({"systems": [{"et": 2, "parts": [8702, 8602, 6101, 6201]}]})
check(ok and g.engines[0].et == 2 and g.vehicle_profile(car)["max_boost"] == 40, f"Blowfish turbo + 7psi wastegate -> max 40 psi: {g.vehicle_profile(car)['max_boost']}")
check(http(g, "changeboost", acid=str(car.i), bs="8") == '"s",2' and g.engines[0].boost == 8, "boost controller saves bs=8")
check(http(g, "changeboost", acid=str(car.i), bs="0") == '"s",2' and g.engines[0].boost == 0 and 'e="0"' in g.engine_xml(car), "boost 0 is accepted and reaches the engine XML")
check(http(g, "changeboost", acid=str(car.i), bs="40") == '"s",2' and g.engines[0].boost == 40 and 'e="40"' in g.engine_xml(car), "boost up to maxPsi (40) accepted")
check(http(g, "changeboost", acid=str(car.i), bs="41") == '"s",-1' and g.engines[0].boost == 40, "boost above maxPsi -> s=-1, kept old value")
check(http(g, "changeboost", acid=str(car.i), bs="-1") == '"s",-1', "negative boost -> s=-1")
check(http(g, "changeboost", acid=str(car.i), bs="x") == '"s",-1', "non-numeric boost -> s=-1")
# Switch to the supercharger (8102 + 8202 are spare): 9 psi max from the 9psi pulley.
s8102, s8202 = by_pid(g, 8102), by_pid(g, 8202)
r = http(g, "systemswap", acid=str(car.i), etid="3", aepids=f"{s8102.ai},{s8202.ai}")
check('"s",1' in r and g.engines[0].et == 3 and g.engines[0].boost == -1 and g.vehicle_profile(car)["max_boost"] == 9, "supercharger swap resets boost to the 9 psi default")
check(http(g, "changeboost", acid=str(car.i), bs="9") == '"s",2' and g.engines[0].boost == 9, "supercharged max boost 9 accepted")
check(http(g, "changeboost", acid=str(car.i), bs="10") == '"s",-1', "supercharged boost above 9 -> s=-1")
# Back to the turbo (its 4 parts are spare again).
r = http(g, "systemswap", acid=str(car.i), etid="2", aepids=f"{by_pid(g, 8702).ai},{by_pid(g, 8602).ai},{by_pid(g, 6101).ai},{by_pid(g, 6201).ai}")
check('"s",1' in r and g.engines[0].et == 2, "back to turbo for the remaining checks")
g.engines[0].boost = 8
ex = g.engine_xml(car)
check('e="8"' in ex and 'u="40"' in ex, f"engine XML carries boost setting: {ex[:170]}")
# Air/fuel trim (-5..5).
check(http(g, "changeairfuel", acid=str(car.i), af="3") == '"s",2' and g.engines[0].chip == 3, "AF trim saves +3")
check(http(g, "changeairfuel", acid=str(car.i), af="-5") == '"s",2' and g.engines[0].chip == -5, "AF trim saves -5")
check(http(g, "changeairfuel", acid=str(car.i), af="6") == '"s",-1' and g.engines[0].chip == -5, "AF trim above 5 -> s=-1")
check(http(g, "changeairfuel", acid=str(car.i), af="-6") == '"s",-1', "AF trim below -5 -> s=-1")
check('ad="-5"' in g.engine_xml(car), "engine XML carries AF chip setting")
# Shift-light gauge RPM.
check(http(g, "changeshiftlightrpm", acid=str(car.i), slr="6000") == '"s",1,"r",6000', "shift light saves 6000")
check(g.engine_xml(car).find('sl="6000"') >= 0 and g.vehicle_profile(car)["shift_rpm"] == 6000, "engine XML carries shift light RPM")
check(http(g, "changeshiftlightrpm", acid=str(car.i), slr="499") == '"s",-1', "shift light below 500 -> s=-1")
check(http(g, "changeshiftlightrpm", acid=str(car.i), slr="99999") == '"s",-1' and g.engines[0].shift_rpm == 6000, "shift light too high -> s=-1")
# Wrong cars.
check(http(g, "changeboost", acid="999", bs="6") == '"s",-4', "changeboost unknown car -> s=-4")
check(http(g, "changeairfuel", acid="999", af="1") == '"s",-4', "changeairfuel unknown car -> s=-4")
check(http(g, "changeshiftlightrpm", acid="999", slr="5000") == '"s",-4', "changeshiftlightrpm unknown car -> s=-4")
g.impounded[66] = (server.Car(i=66, model=13, name="Scion tC", color="FFFFFF"), time.time())
check(http(g, "changeboost", acid="66", bs="6") == '"s",-2', "changeboost impounded car -> s=-2")
check(http(g, "changeairfuel", acid="66", af="1") == '"s",-2', "changeairfuel impounded car -> s=-2")
# Snapshot carries engines + tuning.
ok, st = g.dev_update({"money": 10})
check(ok and st["engines"][0]["boost"] == 8 and st["engines"][0]["chip"] == -5 and st["engines"][0]["shift_rpm"] == 6000 and st["engines"][0]["et"] == 2, "snapshot engines tuning values")

# ---------------------------------------------------------------------------
# Engine physics: the client RaceEngine math mirrored by simulate_dyno()
# ---------------------------------------------------------------------------

# Lean on an NA car: chip -5 on a stock engine without bigger injectors -> airflow > fuel flow -> +10% ECUtune, high risk.
g = make_game()
car = g.cars[0]
http(g, "buypart", acid=str(car.i), pid="2601", pt="m")  # handheld tuner unlocks the A/F controller
na0 = g.simulate_dyno(car)
http(g, "changeairfuel", acid=str(car.i), af="-5")
na_lean = g.simulate_dyno(car)
check(na0["peak_tq"]["tq"] == 146.29 and abs(na0["rows"][0]["ecu_tune"] - 0.01) < 1e-9 and na0["rows"][0]["air_fuel"] == 0.0, f"NA ideal mixture (+3.5% tuner hpi, +1% ECUtune): {na0['peak_tq']}")
check(abs(na_lean["rows"][0]["ecu_tune"] - 0.10) < 1e-9 and abs(na_lean["rows"][0]["air_fuel"] + 5.0) < 1e-9, f"NA lean mix: +10% ECUtune: {na_lean['rows'][0]}")
check(na_lean["peak_tq"]["tq"] == 158.9, f"lean adds 10% instead of 1%: {na_lean['peak_tq']['tq']}")
check(abs(na_lean["rows"][0]["damage_risk"] - 14.5 * 5 * 0.07) < 1e-6, "NA lean mix raises damage risk")
http(g, "changeairfuel", acid=str(car.i), af="5")
na_rich = g.simulate_dyno(car)
check(abs(na_rich["rows"][0]["air_fuel"]) < 1e-9 and na_rich["peak_tq"]["tq"] == na0["peak_tq"]["tq"], "rich trim is clamped by the stock fuel limit without bigger injectors")
# Bigger injectors raise fuelFlowLimit -> rich trim now actually reaches the engine, lowering power and risk.
http(g, "buyenginepart", acid=str(car.i), pid="11802", pt="m")  # 750cc injectors: fuel_flow_add 6, hpi .03
p_inj = g.vehicle_profile(car)
check(p_inj["fuel_limit"] == 26.5 and p_inj["hpi"] == 0.065, f"injectors raise the fuel flow limit: {p_inj['fuel_limit']} {p_inj['hpi']}")
na_rich2 = g.simulate_dyno(car)
row = na_rich2["rows"][0]
check(abs(row["air_fuel"] - 5.0) < 1e-9 and abs(row["ecu_tune"] - 0.002) < 1e-9, f"with injectors rich trim reaches +5: {row}")
check(abs(row["damage_risk"] - 14.5 / 5 / 100) < 1e-9, "rich mix lowers damage risk")
check(na_rich2["peak_tq"]["tq"] == 149.38 and abs(na_rich2["peak_tq"]["tq"] - 140.0 * (1 + 0.065 + 0.002)) < 0.011, f"rich mix makes less than ideal: {na_rich2['peak_tq']['tq']} (ideal {round(140.0 * 1.075, 2)})")
# High-compression pistons: positive compression adds power NA but turns into a penalty under boost (client formula).
g2 = make_game()
car2 = g2.cars[0]
http(g2, "buyenginepart", acid=str(car2.i), pid="4402", pt="m")  # high-comp pistons: compression +1.25
d_hc = g2.simulate_dyno(car2)
check(g2.vehicle_profile(car2)["compression"] == 1.25, "high-comp pistons set compression 1.25")
check(abs(d_hc["rows"][0]["compression_delta"] - 0.025) < 1e-9, f"NA high-comp adds 2.5%: {d_hc['rows'][0]['compression_delta']}")
g3 = make_game()
car3 = g3.cars[0]
# Same high-comp pistons on a turbo car at 12 psi: compression delta = (1.25*2 - 12)/100 = -0.095
for pid in (8702, 8602, 6102, 6202):
    http(g3, "buypart", acid=str(car3.i), pid=str(pid), pt="m")
http(g3, "buyenginepart", acid=str(car3.i), pid="4402", pt="m")
ais = ",".join(str(by_pid(g3, pid).ai) for pid in (8702, 8602, 6102, 6202))
http(g3, "systemswap", acid=str(car3.i), etid="2", aepids=ais)
g3.engines[0].boost = 12
d_hc_boost = g3.simulate_dyno(car3)
r3800 = next(r for r in d_hc_boost["rows"] if r["rpm"] == 3800)
check(abs(r3800["compression_delta"] - (-0.095)) < 1e-9, f"high-comp at 12 psi: {r3800['compression_delta']}")
# Same build with boost-friendly forged pistons (compression -0.2) keeps its power: no boost penalty.
g4 = make_game()
car4 = g4.cars[0]
for pid in (8702, 8602, 6102, 6202):
    http(g4, "buypart", acid=str(car4.i), pid=str(pid), pt="m")
http(g4, "buyenginepart", acid=str(car4.i), pid="4401", pt="m")
ais = ",".join(str(by_pid(g4, pid).ai) for pid in (8702, 8602, 6102, 6202))
http(g4, "systemswap", acid=str(car4.i), etid="2", aepids=ais)
g4.engines[0].boost = 12
row_f = next(r for r in g4.simulate_dyno(car4)["rows"] if r["rpm"] == 3800)
check(abs(row_f["compression_delta"]) < 1e-9, f"forged low-comp pistons have no boost penalty: {row_f['compression_delta']}")
check(d_hc_boost["peak_hp"]["hp"] == 96.76 and g4.simulate_dyno(car4)["peak_hp"]["hp"] == 105.27, f"at 12 psi low-comp pistons (105.27 hp) beat high-comp pistons (96.76 hp) in the client math: {d_hc_boost['peak_hp']}")
# Durability attributes follow the parts.
p4 = g4.vehicle_profile(car4)
check(p4["durability"] == {"piston": 145.0, "rod": 140.0, "valve": 110.0, "gasket": 130.0, "block": 160.0}, f"forged pistons add 25 piston durability: {p4['durability']}")
check('ae="145"' in g4.engine_xml(car4) and 'ah="130"' in g4.engine_xml(car4), "durability reaches the engine XML")

# tuned_gtr.json scenario (Stage-3 GT-R with the 4401 forged pistons).
sc_path = ROOT / "work" / "scenarios" / "tuned_gtr.json"
if sc_path.exists():
    g5 = server.GameState()
    ok, res = g5.dev_update(json.loads(sc_path.read_text(encoding="utf-8")))
    check(ok, f"tuned_gtr.json applies: {res if not ok else ''}")
    if ok:
        car5 = next(c for c in g5.cars if c.sel)
        p5 = g5.vehicle_profile(car5)
        check(g5.engines[0].et == 2, "tuned_gtr has the turbo system active")
        check(sum(1 for o in tuned(g5) if o.installed) == 25, f"tuned_gtr installed tuned parts: {sum(1 for o in tuned(g5) if o.installed)}")
        check(len(g5.engine_installed_parts(g5.engines[0].aeid, include_stock=True)) == 8, "tuned_gtr engine still has 8 internals")
        for k, v in {"weight": 3705.0, "redline": 8650, "hpi": 0.349, "torque_scale": 1.349, "grip": 1.325, "z_limit": 27.5, "fuel_limit": 32.5, "turbo_flow": 38.0, "max_boost": 40, "boost_setting": 12, "default_boost": 12, "airhpi": 0.11, "compression": -0.2, "peak_tq": 462.0, "disp": 4.2, "peak_rpm": 3800, "stock_redline": 7000, "cyl": 6, "forced": "twin-turbo"}.items():
            check(p5[k] == v, f"tuned_gtr profile {k}: {p5[k]} != {v}")
        check(p5["gears"] == [4.056, 2.301, 1.595, 1.248, 1.001, 0.796] and p5["final"] == 3.7 and p5["tire_radius"] == 1.1875 and "original-posted" in p5["gears_source"] and "81812" in p5["gears_source"], f"tuned_gtr gears: {p5['gears']} {p5['final']} {p5['gears_source']}")
        d5 = g5.simulate_dyno(car5)
        check(d5["peak_hp"]["hp"] == 882.04 and d5["peak_hp"]["rpm"] == 8600, f"tuned_gtr predicted dyno hp at default 12 psi: {d5['peak_hp']}")
        check(d5["peak_tq"]["tq"] == 655.41 and d5["peak_tq"]["rpm"] == 3800, f"tuned_gtr predicted dyno torque: {d5['peak_tq']}")
        e5 = g5.engine_for_car(car5.i)
        series = []
        for bs in (0, 6, 12, 18, 24):
            e5.boost = bs
            series.append(g5.simulate_dyno(car5)["peak_hp"]["hp"])
        check(series == [827.35, 831.02, 882.04, 980.89, 1127.6], f"tuned_gtr boost sweep 0/6/12/18/24: {series}")
        e5.boost = 24
        row = next(r for r in g5.simulate_dyno(car5)["rows"] if r["rpm"] == 3800)
        check(row["tq"] == 837.88 and abs(row["boost_power"] - 0.3681) < 1e-9 and abs(row["system_power"] - 0.0865) < 1e-9 and row["ecu_tune"] == 0.01 and row["compression_delta"] == 0 and row["air_fuel"] == 0.0 and row["flow_maxed"] == 1, f"tuned_gtr 24 psi row 3800: {row}")
        af_series = {}
        for chip in (-5, -2, 0, 3, 5):
            e5.chip = chip
            af_series[chip] = g5.simulate_dyno(car5)["peak_hp"]["hp"]
        check(af_series == {-5: 1183.55, -2: 1152.47, 0: 1127.6, 3: 1123.45, 5: 1122.62}, f"tuned_gtr A/F sweep at 24 psi: {af_series}")
        e5.chip = -5
        row = next(r for r in g5.simulate_dyno(car5)["rows"] if r["rpm"] == 3800)
        check(abs(row["air_fuel"] + 5.0) < 1e-9 and row["ecu_tune"] == 0.1 and abs(row["damage_risk"] - 7.98) < 1e-9, f"tuned_gtr lean row: {row}")
        check('e="24"' in g5.engine_xml(car5) and 'ad="-5"' in g5.engine_xml(car5), "tuned_gtr engine XML carries the saved boost and chip")
        e5.boost = 40
        e5.chip = 0
        d40 = g5.simulate_dyno(car5)
        row = next(r for r in d40["rows"] if r["rpm"] == 3800)
        check(d40["peak_hp"]["hp"] == 1295.71 and row["tq"] == 962.8 and abs(row["boost_power"] - 0.6675) < 1e-9 and abs(row["system_power"] - 0.0575) < 1e-9 and row["flow_maxed"] == 0 and abs(row["damage_risk"] - 0.275) < 1e-9, f"tuned_gtr 40 psi row 3800: {row}")
        check('e="40"' in g5.engine_xml(car5) and 'u="40"' in g5.engine_xml(car5), "engine XML at max 40 psi")
        e5.boost = 24
        e5.chip = -5
    # Other shipped scenarios still apply cleanly.
    for name in ("fi_turbo.json", "dyno_ready.json", "tuning.json", "diamond.json"):
        p = ROOT / "work" / "scenarios" / name
        if p.exists():
            gx = server.GameState()
            ok, res = gx.dev_update(json.loads(p.read_text(encoding="utf-8")))
            check(ok, f"scenario {name} applies: {res if not ok else ''}")

# ---------------------------------------------------------------------------
# Milestone 9: stock gear ratios recovered from the original forum via the Wayback Machine
# (nittolegends.com/community thread 81812 "All You Need - Stock Ratios", snapshot 2012-07-04)
# ---------------------------------------------------------------------------
gwb = make_game()
wb_models = [mid for mid, m in gwb.models_by_id.items() if m["gears"]["source"].startswith("original-posted: nittolegends.com forum thread 81812")]
check(len(wb_models) == 32, f"32 dealer models carry Wayback thread 81812 stock ratios: {sorted(wb_models)}")
check(sum(1 for m in gwb.models_by_id.values() if m["gears"]["source"].startswith("original-posted")) == 32
      and sum(1 for m in gwb.models_by_id.values() if m["gears"]["source"].startswith("real-world")) == 89
      and sum(1 for m in gwb.models_by_id.values() if m["gears"]["source"].startswith("placeholder")) == 30,
      "gear sources: 32 original-posted / 89 real-world reference / 30 placeholder")
expected_wb = {
    4: ("INFINITI G35 COUPE", [3.794, 2.324, 1.624, 1.271, 1.0, 0.794], 3.538),
    5: ("FORD GT", [2.61, 1.71, 1.23, 0.94, 0.77, 0.63], 3.36),
    6: ("RSX TYPE-S (K20A2)", [3.27, 2.13, 1.57, 1.21, 0.97, 0.78], 4.76),
    7: ("CORVETTE Z06", [2.66, 1.78, 1.3, 1.0, 0.74, 0.67], 3.42),
    8: ("INTEGRA TYPE-R", [3.23, 2.105, 1.458, 1.034, 0.787, 0.0], 4.785),
    9: ("HONDA S2000", [3.133, 2.045, 1.481, 1.161, 0.942, 0.763], 4.1),
    10: ("DODGE VIPER", [2.66, 1.78, 1.3, 1.0, 0.74, 0.5], 3.07),
    14: ("TOYOTA SUPRA", [3.724, 2.246, 1.541, 1.205, 1.0, 0.818], 3.266),
    15: ("SRT4", [3.65, 2.05, 1.37, 0.95, 0.76, 0.0], 3.53),
    18: ("CAMARO SS", [2.56, 1.91, 1.48, 1.0, 0.0, 0.0], 3.73),
    19: ("BERGENHOLTZ MAZDA 6", [4.255, 2.755, 1.865, 1.255, 0.945, 0.0], 3.65),
    22: ("Scion XB", [3.54, 1.9, 1.31, 0.96, 0.81, 0.0], 4.31),
    23: ("MAZDASPEED3", [3.538, 2.238, 1.535, 1.171, 1.085, 0.853], 3.35),
    28: ("ACURA NSX", [3.07, 1.96, 1.43, 1.13, 0.91, 0.72], 4.06),
    29: ("NSX RACE EDITION", [3.07, 1.96, 1.43, 1.13, 0.91, 0.72], 4.06),
    31: ("Honda Civic Si", [3.25, 1.9, 1.25, 0.909, 0.75, 0.0], 4.25),
    35: ("Nissan 300ZX", [3.214, 1.925, 1.302, 1.0, 0.752, 0.0], 3.692),
    43: ("GTO", [2.56, 1.91, 1.48, 1.0, 0.0, 0.0], 3.23),
    44: ("Prelude VTEC", [3.31, 1.95, 1.36, 1.07, 0.87, 0.0], 4.27),
    45: ("Ford SVT Cobra", [3.35, 1.99, 1.33, 1.0, 0.68, 0.0], 3.08),
    55: ("Nissan 350Z", [3.784, 2.324, 1.624, 1.271, 1.0, 0.794], 3.538),
    100: ("CORVETTE", [2.97, 2.07, 1.43, 1.0, 0.71, 0.57], 3.42),
    40: ("Nissan GT-R", [4.056, 2.301, 1.595, 1.248, 1.001, 0.796], 3.7),
    125: ("Nissan R34 GT-R", [2.5, 2.15, 1.685, 1.312, 1.0, 0.793], 2.5),
}
for mid, (label, ratios, final) in expected_wb.items():
    gs = gwb.gear_spec(gwb.models_by_id[mid])
    check(gs["ratios"] == ratios and gs["final"] == final and "81812" in gs["source"] and gwb.models_by_id[mid]["gears"]["thread_label"] == label, f"Wayback stock gears model {mid}")
# variants and unmatched cars deliberately stay on their reference/placeholder labels
for mid in (17, 26, 37, 48, 50, 57, 76, 86, 109):
    check(not gwb.models_by_id[mid]["gears"]["source"].startswith("original-posted"), f"model {mid} not overwritten by a base-car entry")
# engine XML uses the thread values: the 1969 Camaro SS (18) takes the 4-speed 'CAMARO SS' entry (4 nonzero gears + j/k="0");
# the classic GTO (43) takes the 4-speed 'GTO' entry; the G35 sends its thread numbers.
# (The 2010 Camaro SS 48 and 2005 GTO 50 now carry their own 6-speed real-world reference sets.)
r = http(gwb, "buycar", cid="18", pt="m", c="C62828")
check(r.startswith('"s",2'), f"buycar 1969 Camaro SS: {r[:60]}")
ex18 = gwb.engine_xml(gwb.cars[-1])
check('f="2.56"' in ex18 and 'g="1.91"' in ex18 and 'h="1.48"' in ex18 and 'i="1"' in ex18 and 'j="0"' in ex18 and 'k="0"' in ex18 and 'l="3.73"' in ex18, f"Camaro SS 1969 engine XML uses thread 81812 ratios: {ex18[:200]}")
r = http(gwb, "buycar", cid="43", pt="m", c="C62828")
check(r.startswith('"s",2'), f"buycar classic GTO: {r[:60]}")
ex43 = gwb.engine_xml(gwb.cars[-1])
check('f="2.56"' in ex43 and 'j="0"' in ex43 and 'k="0"' in ex43 and 'l="3.23"' in ex43, f"classic GTO engine XML uses thread 81812 ratios: {ex43[:200]}")
r = http(gwb, "buycar", cid="40", pt="p", c="E0E0E0")
check(r == '"s",-1', f"non-member cannot buy the members-only GT-R 40: {r[:40]}")
r = http(gwb, "buycar", cid="4", pt="m", c="C62828")
ex4 = gwb.engine_xml(gwb.cars[-1])
check('f="3.794"' in ex4 and 'g="2.324"' in ex4 and 'h="1.624"' in ex4 and 'i="1.271"' in ex4 and 'j="1"' in ex4 and 'k="0.794"' in ex4 and 'l="3.538"' in ex4, f"G35 engine XML gears: {ex4}")

# ---------------------------------------------------------------------------
# Whole engines: crate showroom products (buyengine), spare engines, swapengine, esst/esfi, selling
# ---------------------------------------------------------------------------

g = make_game()
car = g.cars[0]
r = http(g, "buyengine", acid=str(car.i), eid="5", pt="m")
fs = fields(r)
check(r == '"d",\'<n2 s="1"></n2>\',"d1",\'<n2 s="2" b="993500" ai="2"/>\'', f"buyengine reply: {r}")
check(g.money == 993500, "crate engine cash charged")
eng1, eng2 = g.engines_by_id[1], g.engines_by_id[2]
check(eng1.car_id is None and eng2.car_id == car.i and car.ae == 2, "new crate engine auto-installs, old engine becomes a spare")
check(eng2.catalog_id == 5 and eng2.name == "3.8L V6 Twin-Turbo Crate Engine" and eng2.spec["peak_tq"] == 418.0 and eng2.spec["redline"] == 7000 and eng2.spec["cyl"] == 6, f"crate engine spec: {eng2.spec}")
check(eng2.et == 1 and len(g.engine_installed_parts(2, include_stock=True)) == 8 and len(g.engine_installed_parts(1, include_stock=True)) == 8, "both engines keep a full set of factory internals")
prof = g.vehicle_profile(car)
check(prof["peak_tq"] == 418.0 and prof["peak_rpm"] == 3800 and prof["redline"] == 7000 and prof["cyl"] == 6 and prof["forced"] == "twin-turbo", f"swapped engine changes the torque curve inputs: {prof['peak_tq']} {prof['peak_rpm']} {prof['redline']} {prof['cyl']}")
check(prof["weight"] == 2600.0 and prof["z_limit"] == 19.5 and prof["grip"] == 1.05, "car weight/grip stay from the body; airflow comes from the new engine's 3.8L")
check(prof["engine_name"] == "3.8L V6 Twin-Turbo Crate Engine", "profile engine name follows the crate engine")
check(g.simulate_dyno(car)["peak_hp"]["hp"] > 200, f"crate V6 dyno prediction: {g.simulate_dyno(car)['peak_hp']}")
check('ae="2" et="1"' in g.car_xml(car) and 'x="19.50"' in g.engine_xml(car) and 'aa="6"' in g.engine_xml(car), "car/engine XML reflect the crate engine")
bin_spare = http(g, "getpartsbin")
check(bin_spare == '"d",\'<partsBin><p ai="1" i="0" pi="132" t="m" pt="m" n="1.8L I4 (Compact)" p="0" di="0" pdi="0" ps="0" cc="0" in="0"/></partsBin>\'', f"spare factory engine listed in Spare Parts: {bin_spare}")
bin_car = http(g, "getcarpartsbin", acid=str(car.i))
check('<p ai="2" i="5" pi="132" t="m" pt="m" n="3.8L V6 Twin-Turbo Crate Engine" p="3250" di="0" pdi="0" ps="0" cc="0" in="1"/>' in bin_car, f"installed crate engine node in Car Parts: {bin_car}")
check('<p ai="1" i="0" pi="132" t="m" pt="m" n="1.8L I4 (Compact)" p="0" di="0" pdi="0" ps="0" cc="0" in="0"/>' in bin_car, "spare engine node also listed in Car Parts for swapping")
egue_reply = http(g, "egue")
check('<e i="2" ei="5" n="3.8L V6 Twin-Turbo Crate Engine"/>' in egue_reply and '<e i="1"' not in egue_reply, f"egue lists engines fitted to garage cars only (spare engines are in the parts bin): {egue_reply}")

# buyengine errors
check(http(g, "buyengine", acid=str(car.i), eid="5901", pt="m") == '"d",\'<n2 s="0"></n2>\',"d1",\'<n2 s="0"></n2>\'', "buyengine refuses car parts")
check(http(g, "buyengine", acid=str(car.i), eid="999", pt="m").startswith('"d",\'<n2 s="0"></n2>\',"d1",\'<n2 s="0"></n2>'), "buyengine unknown product")
check('"d1",\'<n2 s="-2"></n2>\'' in http(g, "buyengine", acid=str(car.i), eid="5", pt="x"), "buyengine bad payment -> -2")
money0, pts0 = g.money, g.points
r = http(g, "buyengine", acid="999", eid="5", pt="m")
check('"d1",\'<n2 s="-8"></n2>\'' in r and g.money == money0, "buyengine unknown car -> d1 s=-8, no charge")
g.impounded[55] = (server.Car(i=55, model=13, name="Scion tC", color="FFFFFF"), time.time())
r = http(g, "buyengine", acid="55", eid="5", pt="m")
check('"d1",\'<n2 s="-6"></n2>\'' in r and g.money == money0, "buyengine impounded car -> d1 s=-6")
g.lid = 100
r = http(g, "buyengine", acid=str(car.i), eid="6", pt="m")  # lid 500 above home 100 -> cash refused
check('"d1",\'<n2 s="-5"></n2>\'' in r and g.money == money0, "buyengine cash above home tier -> -5")
r = http(g, "buyengine", acid=str(car.i), eid="6", pt="p")  # 80 points, works anywhere
check('"d1",\'<n2 s="1" b="4920" ai="3"/>\'' in r and g.points == 4920, f"buyengine with points: {r}")
check(g.engines_by_id[3].catalog_id == 6 and g.engines_by_id[3].spec["cyl"] == 8 and g.engines_by_id[3].spec["peak_tq"] == 483.6, "6.2L V8 crate engine installed from the second purchase")
check(g.engines_by_id[2].car_id is None, "the previous crate engine became a spare")
g.lid = 500
g.money = 100
r = http(g, "buyengine", acid=str(car.i), eid="5", pt="m")
check('"d1",\'<n2 s="-3"></n2>\'' in r and g.money == 100, "buyengine insufficient funds -> -3, no charge")
g.money = 1000000

# sellengine: only spare crate engines with their fitted tuned internals
r = http(g, "sellengine", aeid="3")  # installed in car 1
check(r == '"s",0', f"installed engine cannot be traded: {r}")
r = http(g, "sellengine", aeid="1")  # spare factory engine has no catalog price
check(r == '"s",0', f"factory spare engine is not tradable: {r}")
stock_before = len(stock_owned(g))
r = http(g, "sellengine", aeid="2")  # spare crate 5: trade-in 3250 + its 8 stock internals (worth 0)
check(r == f'"s",1,"b",{1000000 + 3250}', f"sellengine spare crate: {r}")
check(2 not in g.engines_by_id and stock_before - len(stock_owned(g)) == 8, "sold engine's internals are removed with it")
r = http(g, "sellengine", aeid="999")
check(r == '"s",-1', "sellengine unknown -> -1")
# spare engine price and Sell All
g.dev_update({"add_engine": 7})  # spare V10 crate engine: trade-in 11000 * 0.5 = 5500
g.dev_update({"add_parts": [{"id": 4402}]})
o4402 = by_pid(g, 4402)
fit_eng = g.engine_for_car(car.i)
r = http(g, "installenginepart", aepid=str(o4402.ai), epid="4402", acid=str(car.i), aeid=str(fit_eng.aeid))
check('<n2 s="1">' in r and o4402.installed and o4402.engine_id == fit_eng.aeid, f"install tuned pistons on the fitted engine for the sale check: {r}")
check(g.spare_parts_total() == 5500, f"spare total includes the spare crate engine: {g.spare_parts_total()}")
money_before = g.money
r = http(g, "sellallspare")
check(r == f'"s",1,"b",{money_before + 5500}', f"sellallspare sells the spare crate engine: {r}")
check(g.engines_by_id.get(4) is None and all(e.car_id is not None or e.catalog_id is None for e in g.engines), "sellallspare removes tradable spare engines, keeps the fitted engine + factory spare")
check(o4402.installed and o4402 in g.owned_parts, "installed tuned parts survive sellallspare")

# engine swap wizard (esst / esfi)
g = make_game()
car = g.cars[0]
g.dev_update({"add_engine": 5, "add_parts": [{"id": 3402}, {"id": 4401}]})
spare = next(e for e in g.engines if e.car_id is None)
old = g.engine_for_car(car.i)
check(spare.aeid == 2 and spare.catalog_id == 5 and old.aeid == 1, "rig: factory engine in car, crate V6 spare")
o3402, o4401 = by_pid(g, 3402), by_pid(g, 4401)
r = http(g, "esst", aeid=str(spare.aeid))
fs = fields(r)
xml = fs.get("d", "")
check(r.startswith('"s",1') and xml.startswith("<n2><c i=\"37\" n=\"Intake Manifolds\">") and xml.endswith("</n2>"), f"esst reply shape: {r[:120]}")
check(xml.count("<c ") == 8, f"esst has one slot per engine-internal category: {xml.count('<c ')}")
check(xml.count("<s ") == 10, f"esst lists 8 stock defaults + 2 spare tuned parts: {xml.count('<s ')}")
spare_stock = {g.parts_by_id[o.part_id]["cat"]: o for o in g.engine_installed_parts(spare.aeid, include_stock=True)}
check(f'<c i="34" n="Camshafts"><s ai="{spare_stock[34].ai}" i="3400" pi="34" n="Stock Camshafts">Factory stock part</s><s ai="{o3402.ai}" i="3402" pi="34" n="Blowfish FI Elite Series Camshafts">+7.5% torque, +400 RPM redline, +2 airflow limit</s></c>' in xml, f"camshaft slot: default stock first, tuned option second: {xml[xml.find('<c i=\"34\"'):xml.find('<c i=\"34\"')+330]}")
check(f'<c i="44" n="Pistons"><s ai="{spare_stock[44].ai}" i="4400" pi="44" n="Stock Pistons">Factory stock part</s><s ai="{o4401.ai}" i="4401" pi="44" n="Kobi 8:1 Racing Pistons">-6 lb weight, -0.20 compression level, +25 piston durability</s></c>' in xml, f"piston slot: {xml[xml.find('<c i=\"44\"'):xml.find('<c i=\"44\"')+330]}")
check(xml.count("<s ") == 10 and all(f'ai="{o.ai}"' in xml for o in spare_stock.values()), "each slot always has at least the engine's own stock part + the 2 spare tuned parts")
check(http(g, "esst", aeid="1") == '"s",0', "esst on an installed engine -> s=0")
check(http(g, "esst", aeid="999") == '"s",0', "esst unknown engine -> s=0")
check(http(g, "esst", aeid="x") == '"s",0', "esst bad aeid -> s=0")

# A tuned part fitted to the engine currently in the car is also offered for the swap.
r = http(g, "installenginepart", aepid=str(o4401.ai), epid="4401", acid=str(car.i), aeid="1")
check('<n2 s="1">' in r and o4401.installed and o4401.engine_id == 1, f"rig: forged pistons fitted to the old engine: {r}")
xml2 = fields(http(g, "esst", aeid=str(spare.aeid)))["d"]
c44 = xml2[xml2.find('<c i="44"'):xml2.find('</c>', xml2.find('<c i="44"'))]
check(c44.count("<s ") == 2 and f'<s ai="{o4401.ai}" i="4401" pi="44" n="Kobi 8:1 Racing Pistons">' in c44, f"old-engine tuned part offered for the swapped engine: {c44}")
check(c44.find(f'ai="{spare_stock[44].ai}"') < c44.find(f'ai="{o4401.ai}"'), "spare engine's own part stays the default")

# esfi error codes
all_stock = [o.ai for o in g.engine_installed_parts(spare.aeid, include_stock=True)]
stock_by_cat = {g.parts_by_id[o.part_id]["cat"]: o for o in g.engine_installed_parts(spare.aeid, include_stock=True)}
choice_tuned = [o4401.ai if g.parts_by_id[o.part_id]["cat"] == 44 else o.ai for o in g.engine_installed_parts(spare.aeid, include_stock=True)]
other = server.Car(i=2, model=13, name="Scion tC", color="FFFFFF")
g.cars.append(other)
other_engine = g.new_engine_for_car(other)
g.dev_update({"add_parts": [{"id": 3301}]})
o3301 = by_pid(g, 3301)
r = http(g, "installenginepart", aepid=str(o3301.ai), epid="3301", acid="2", aeid=str(other_engine.aeid))
check('<n2 s="1">' in r, f"rig: tuned cam gears fitted to another car's engine: {r}")
check(http(g, "esfi", acid=str(car.i), aeid=str(spare.aeid), aepids="") == '"s",-4,"d",\'<r>Missing parts for the engine swap.</r>\'', "esfi without parts -> -4 Missing Parts")
bad = ",".join(str(x) for x in choice_tuned[:-1])  # one category missing
check(http(g, "esfi", acid=str(car.i), aeid=str(spare.aeid), aepids=bad) == '"s",-4,"d",\'<r>Missing parts for the engine swap.</r>\'', "esfi missing one slot -> -4")
bad = ",".join(str(x) for x in [o3301.ai] + [o.ai for o in g.engine_installed_parts(spare.aeid, include_stock=True) if g.parts_by_id[o.part_id]["cat"] != 33])
check(http(g, "esfi", acid=str(car.i), aeid=str(spare.aeid), aepids=bad) == '"s",-3,"d",\'<r>Those parts cannot be used on this engine.</r>\'', "esfi part fitted to a third car's engine -> -3 Parts Incompatibility")
check(http(g, "esfi", acid=str(car.i), aeid=str(spare.aeid), aepids="999") == '"s",-3,"d",\'<r>Those parts cannot be used on this engine.</r>\'', "esfi unknown account part -> -3")
check(http(g, "esfi", acid="999", aeid=str(spare.aeid), aepids="1") == '"s",-1', "esfi unknown car -> -1")
g.impounded[66] = (server.Car(i=66, model=13, name="Scion tC", color="FFFFFF"), time.time())
check(http(g, "esfi", acid="66", aeid=str(spare.aeid), aepids="1") == '"s",-7', "esfi impounded car -> -7")
r = http(g, "esfi", acid=str(car.i), aeid="1", aepids="1")
check(r.startswith('"s",-2') and '<r>Engine not found.</r>' in r, f"esfi engine already fitted -> -2: {r}")
r = http(g, "esfi", acid=str(car.i), aeid="999", aepids="1")
check(r.startswith('"s",-2') and '<r>Engine not found.</r>' in r, f"esfi unknown engine -> -2: {r}")
check(g.engine_for_car(car.i).aeid == 1 and spare.car_id is None, "failed esfi attempts change nothing")

# esfi success: carry the forged pistons from the old engine, keep the spare engine's stock parts elsewhere.
r = http(g, "esfi", acid=str(car.i), aeid=str(spare.aeid), aepids=",".join(map(str, choice_tuned)))
check(r == f'"s",1,"d",\'<n2 ae="{spare.aeid}" et="1"/>\'', f"esfi reply: {r}")
check(spare.car_id == car.i and car.ae == spare.aeid and old.car_id is None, "esfi swaps the engines")
check(o4401.installed and o4401.engine_id == spare.aeid and o4401.car_id is None, "chosen tuned pistons moved to the new engine")
check(not any(o.part_id == 4400 and o.engine_id == spare.aeid for o in g.owned_parts), "new engine's stock pistons discarded")
check(any(o.part_id == 4400 and o.engine_id == old.aeid for o in g.owned_parts), "old engine gets factory stock pistons back (kept complete as a spare engine)")
check(len(g.engine_installed_parts(spare.aeid, include_stock=True)) == 8 and len(g.engine_installed_parts(old.aeid, include_stock=True)) == 8, "both engines stay complete")
check(len(g.engine_installed_parts(other_engine.aeid, include_stock=True)) == 8 and o3301.installed and o3301.engine_id == other_engine.aeid, "third engine untouched")
prof = g.vehicle_profile(car)
check(prof["peak_tq"] == 418.0 and prof["compression"] == -0.2 and prof["durability"]["piston"] == 145.0, f"new engine physics carry the moved pistons: {prof['compression']} {prof['durability']}")
car_xml = g.car_xml(car)
check(f'ae="{spare.aeid}"' in car_xml and 'i="4401"' in car_xml and 'i="4400"' not in car_xml, "car XML shows the new engine and the moved tuned pistons")
spare_xml = http(g, "getpartsbin")
check(f'<p ai="{old.aeid}" i="0" pi="132" t="m" pt="m" n="1.8L I4 (Compact)" p="0"' in spare_xml and 'i="4401"' not in spare_xml, f"old engine is the spare engine now: {spare_xml[:260]}")
# swapping back through the wizard reuses the old engine with its stock internals
r = http(g, "esst", aeid=str(old.aeid))
xml3 = fields(r)["d"]
check(r.startswith('"s",1') and xml3.count("<s ") >= 9, "old engine can be swapped back; its stock internals are offered")
# direct swapengine: swap the old engine back (charge the $100 fee from the client's confirm dialog)
money0 = g.money
r = http(g, "swapengine", acid=str(car.i), aeid=str(old.aeid), pt="m")
check(r == f'"s",1,"b",{money0 - 100}' and g.money == money0 - 100, f"swapengine charges $100 and returns money: {r}")
check(old.car_id == car.i and car.ae == old.aeid and spare.car_id is None and g.engine_for_car(car.i) is old, "swapengine fits the spare engine and keeps its internals")
check(any(o.part_id == 4401 and o.installed and o.engine_id == spare.aeid for o in g.owned_parts), "the forged pistons stay on the crate engine that carried them")
r = http(g, "swapengine", acid=str(car.i), aeid=str(old.aeid), pt="m")
check(r.startswith('"s",-1'), f"swapengine for the already fitted engine -> -1 Engine not Found: {r}")
r = http(g, "swapengine", acid=str(car.i), aeid=str(spare.aeid), pt="m")
check(r == f'"s",1,"b",{money0 - 200}', f"direct swap back to the crate engine: {r}")
check(spare.car_id == car.i and old.car_id is None and car.ae == spare.aeid, "rig restored: crate engine fitted, old engine spare")
check(any(o.part_id == 4401 and o.installed and o.engine_id == spare.aeid for o in g.owned_parts), "forged pistons are back on the crate engine")
check(http(g, "swapengine", acid=str(car.i), aeid="999", pt="m").startswith('"s",-1'), "swapengine unknown spare engine -> -1")
check(http(g, "swapengine", acid=str(car.i), aeid=str(spare.aeid), pt="m").startswith('"s",-1'), "swapengine installed engine -> -1")
check(http(g, "swapengine", acid="999", aeid=str(old.aeid), pt="m") == '"s",-6', "swapengine unknown car -> -6")
g.impounded[44] = (server.Car(i=44, model=13, name="Scion tC", color="FFFFFF"), time.time())
check(http(g, "swapengine", acid="44", aeid=str(old.aeid), pt="m") == '"s",-4', "swapengine impounded car -> -4")
g.money = 50
r = http(g, "swapengine", acid=str(car.i), aeid=str(old.aeid), pt="m")
check(r.startswith('"s",-2') and g.money == 50 and g.engine_for_car(car.i).aeid == spare.aeid, "swapengine without the $100 fee -> -2, nothing swapped")
g.money = 50000

# sellenginepart: uninstalled tuned engine parts only
g = make_game()
g.dev_update({"add_parts": [{"id": 3402}, {"id": 4401}]})
s3402, s4401 = by_pid(g, 3402), by_pid(g, 4401)
r = http(g, "sellenginepart", aepid=str(s3402.ai))
check(r == f'"s",1,"b",{1000000 + 1800}', f"sellenginepart spare cams: {r}")
check(s3402 not in g.owned_parts, "sold engine part removed")
r = http(g, "sellenginepart", aepid=str(s3402.ai))
check(r == '"s",-1', "sellenginepart already sold -> -1")
r = http(g, "installenginepart", aepid=str(s4401.ai), epid="4401", acid="1", aeid="1")
check('<n2 s="1">' in r and s4401.installed, f"install forged pistons for the sell test: {r}")
r = http(g, "sellenginepart", aepid=str(s4401.ai))
check(r == '"s",0' and s4401.installed, f"sellenginepart refuses installed parts: {r}")
stock_part = next(o for o in stock_owned(g) if o.installed)
check(http(g, "sellenginepart", aepid=str(stock_part.ai)) == '"s",0', "sellenginepart refuses factory stock parts")
check(http(g, "sellcarpart", acpid=str(s4401.ai)) == '"s",0', "sellcarpart also refuses installed engine parts")
check(http(g, "sellcarpart", acpid=str(stock_part.ai)) == '"s",-1', "sellcarpart refuses stock internals")
check(http(g, "sellenginepart", aepid="999") == '"s",-1', "sellenginepart unknown -> -1")

# ---------------------------------------------------------------------------
# Spare parts trade-in
# ---------------------------------------------------------------------------

g = make_game()
car = g.cars[0]
http(g, "buypart", acid=str(car.i), pid="9601", pt="m")  # 150 -> installed
http(g, "buypart", acid=str(car.i), pid="9602", pt="m")  # 280 -> installed (same slot: 9601 goes spare)
spare = by_pid(g, 9601)
check(not spare.installed and g.money == 1000000 - 150 - 280, "setup for trade-in")
r = http(g, "getspareprice")
check(r == '"s",1,"p",75', f"spare price = half of 150: {r}")
r = http(g, "sellcarpart", acpid=str(spare.ai))
check(r == f'"s",1,"b",{1000000 - 430 + 75}', f"single trade-in: {r}")
check(len(tuned(g)) == 1, "traded part removed")
inst = tuned(g)[0]
r = http(g, "sellcarpart", acpid=str(inst.ai))
check(r == '"s",0', f"installed part trade-in refused: {r}")
r = http(g, "sellcarpart", acpid="999")
check(r == '"s",-1', "unknown part trade-in -> s=-1")
g.owned_parts.append(server.OwnedPart(ai=50, part_id=9601, color="0"))
g.next_part_ai = 51
before = g.money
r = http(g, "sellallspare")
check(r == f'"s",1,"b",{before + 75}', f"sellallspare: {r}")
check([o.part_id for o in tuned(g)] == [9602] and tuned(g)[0].installed, "sellallspare keeps installed parts")

# ---------------------------------------------------------------------------
# Paint shop
# ---------------------------------------------------------------------------

g = make_game()
car = g.cars[0]
car.model = 13
http(g, "buypart", acid=str(car.i), pid="7101", pt="m")
http(g, "buypart", acid=str(car.i), pid="5901", pt="m")
hood = by_pid(g, 7101)
header = by_pid(g, 5901)
r = http(g, "buypaint", acid=str(car.i), p="-2~FF1744", pt="m")
check(r == f'"s",2,"b",{1000000 - 650 - 900 - 1500}', f"full paint cash reply: {r}")
check(car.color == "FF1744" and hood.color == "FF1744" and header.color == "0", "full paint applies to car + paintable part only")
check('c="FF1744" c2="FF1744" cc="FF1744"' in g.car_xml(car), "car XML colour attributes updated")
check('ai="1" i="7101" ci="71" n="Nitto Vented Hood" in="1" cc="FF1744"' in g.car_xml(car), "hood node carries painted colour")
check('ai="2" i="5901" ci="59" n="Nitto 4-2-1 Header" in="1" cc="0"' in g.car_xml(car), "header node keeps default colour")
r = http(g, "buypaint", acid=str(car.i), p="-1~1E88E5", pt="p")
check(r == f'"s",1,"b",{5000 - 7}', f"main paint points reply: {r}")
check(car.color == "1E88E5" and hood.color == "FF1744", "main body paint leaves panels alone")
r = http(g, "buypaint", acid=str(car.i), p="71~00BFA5", pt="m")
check(r == f'"s",2,"b",{1000000 - 650 - 900 - 1500 - 200}', f"panel paint cash reply: {r}")
check(hood.color == "00BFA5" and car.color == "1E88E5", "panel paint changes only that part")
r = http(g, "buypaint", acid=str(car.i), p="71~FFD600,-1~212121", pt="p")
check(r == f'"s",1,"b",{5000 - 7 - 2 - 7}', f"two-job points paint reply: {r}")
check(hood.color == "FFD600" and car.color == "212121", "two jobs applied")
r = http(g, "buypaint", acid=str(car.i), p="-2~123456", pt="m")
check(r == '"s",-1', "unavailable colour -> s=-1")
r = http(g, "buypaint", acid=str(car.i), p="55~FF1744", pt="m")
check(r == '"s",-1', "uninstalled panel category -> s=-1")
r = http(g, "buypaint", acid=str(car.i), p="-2~FF1744,broken", pt="m")
check(r == '"s",-1', "malformed job -> s=-1")
r = http(g, "buypaint", acid=str(car.i), p="", pt="m")
check(r == '"s",-1', "empty job -> s=-1")
money_before = g.money
g.money = 10
r = http(g, "buypaint", acid=str(car.i), p="-2~FF1744", pt="m")
check(r == '"s",-2' and g.money == 10, "insufficient funds -> s=-2, no change")
g.money = money_before
g.points = 1
r = http(g, "buypaint", acid=str(car.i), p="-1~FF1744", pt="p")
check(r == '"s",-2' and g.points == 1, "insufficient points -> s=-2, no change")
r = http(g, "buypaint", acid="999", p="-2~FF1744", pt="m")
check(r == '"s",-5', "unknown car -> s=-5")

# ---------------------------------------------------------------------------
# Selling a car
# ---------------------------------------------------------------------------

g = make_game()
g.money = 1000
c1 = g.cars[0]
c1.model = 13
c1.name = "Scion tC"
r = http(g, "sellcar", acid=str(c1.i))
check(r == '"s",-1' and len(g.cars) == 1, "only car cannot be sold: s=-1")
r = http(g, "getcarprice", acid=str(c1.i))
check(r == '"s",1,"p",3900', f"stock Scion price 6500*0.6: {r}")
g.cars.append(server.Car(i=2, model=74, name="Honda CRX Si", color="FFFFFF"))
http(g, "updatedefaultcar", acid=str(c1.i))
# fixture: one installed header, one spare part, one tuned engine part fitted to engine #1.
g.owned_parts = [server.OwnedPart(ai=1, part_id=5901, installed=True, car_id=1),
                 server.OwnedPart(ai=2, part_id=9601),
                 server.OwnedPart(ai=3, part_id=3402, ptype="e", installed=True, engine_id=1)]
g.next_part_ai = 4
r = http(g, "getcarprice", acid=str(c1.i))
# price = 3900 car + 450 header trade-in + 1800 camshafts trade-in (engine parts go with the car too)
check(r == '"s",1,"p",6150', f"price includes installed parts trade-in: {r}")
r = http(g, "sellcar", acid=str(c1.i))
check(r == '"s",1,"b",7150', f"sellcar: {r}")
check([c.i for c in g.cars] == [2] and g.cars[0].sel == 1, "car removed and remaining car selected")
check([o.part_id for o in g.owned_parts] == [9601], "installed parts (car + engine) go with car, spare parts stay")
check(len(g.engines) == 0 and g.engines_by_id == {}, "sold car's engine is removed")
r = http(g, "sellcar", acid="999")
check(r == '"s",-2', "unknown car -> s=-2")
r = http(g, "getcarprice", acid="999")
check(r == '"s",-1', "price of unknown car -> -1")
r = http(g, "getonecar", acid="2")
check(r.startswith('"s",1,"d",\'<garage><car i="2"'), f"getonecar reply: {r[:60]}")

# ---------------------------------------------------------------------------
# Engine model + practice XML (stock vs tuned)
# ---------------------------------------------------------------------------

g = make_game()
ok, st = g.dev_update({"clear_cars": True, "add_cars": [{"model": 13, "select": True}]})
car = g.cars[0]
scion_eng = g.engine_for_car(car.i)
check(ok and car.model == 13 and scion_eng.name == "2.4L I4 (Scion tC)" and scion_eng.aeid == 1, f"rig: Scion tC engine: {scion_eng}")
stock = g.vehicle_profile(car)
check(stock["weight"] == 3060 and stock["peak_rpm"] == 2400 and stock["stock_redline"] == 6500 and stock["redline"] == 6500, f"stock profile: {stock}")
check(stock["grip"] == 1.05 and stock["cyl"] == 4 and stock["hpi"] == 0 and stock["torque_scale"] == 1.0, "stock grip/cyl/hpi")
check(abs(stock["peak_tq"] - 176.0) < 1e-6 and stock["z_limit"] == 16.0, "stock peak torque 176.0 (dealer stock_torque override) and airflow 10 + 2.5*2.4")
check(stock["et"] == 1 and stock["max_boost"] == 0 and stock["boost_type"] == "N", "stock engine is NA")
tq_stock = g.torque_values(car)
check(len(tq_stock) == 101 and max(tq_stock) == 176.0 and tq_stock[65] == 20.0, "stock torque curve max/top-end matches the calibrated tC override")
d_stock = g.simulate_dyno(car)
check(d_stock["peak_tq"]["tq"] == 177.76 and d_stock["peak_tq"]["rpm"] == 2400, f"Scion stock dyno torque: {d_stock['peak_tq']}")
check(d_stock["peak_hp"]["hp"] == 108.76 and d_stock["peak_hp"]["rpm"] == 4000, f"Scion stock dyno hp: {d_stock['peak_hp']}")
ex = g.engine_xml(car)
for a, v in {"r": "3060", "a": "6500", "n": "6500", "o": "6700", "p": "1.050", "sl": "6200", "aa": "4", "ab": "16", "ar": "0", "e": "0", "u": "0", "x": "16.00", "y": "16.00", "z": "16.00", "w": "0.0000", "ae": "120", "af": "140", "ag": "110", "ah": "130", "ai": "160"}.items():
    check(f'{a}="{v}"' in ex, f"engine XML stock {a}={v}")
pr = http(g, "practice", acid=str(car.i))
check(pr.startswith('"s",1,"d",\'<n2 r="3060"'), "practice reply uses the selected car profile")
check(re.search(r'"t",\[[0-9.,]+\]', pr) is not None, "practice reply t is a raw Lingo list")

# Bolt-ons: +3% header + 2.2% exhaust = +5.2% hpi (the stock torque array stays untouched).
http(g, "buypart", acid=str(car.i), pid="5901", pt="m")
http(g, "buypart", acid=str(car.i), pid="5501", pt="m")
tuned_prof = g.vehicle_profile(car)
check(abs(tuned_prof["hpi"] - 0.052) < 1e-9 and abs(tuned_prof["torque_scale"] - 1.052) < 1e-9, f"hpi adds parts: {tuned_prof['hpi']}")
check(max(g.torque_values(car)) == 176.0, "torque array stays the stock curve; parts act through modifiers")
check('v="0.0520"' in g.engine_xml(car), "engine XML v carries hpi")
# Those bolt-ons add hpi only (no airflow), so the mixture stays ideal: ECUtune +1%.
d_bolt = g.simulate_dyno(car)
check(d_bolt["rows"][0]["ecu_tune"] == 0.01 and d_bolt["rows"][0]["air_fuel"] == 0.0, f"bolt-ons keep the ideal mixture: {d_bolt['rows'][0]}")
check(d_bolt["peak_tq"]["tq"] == 186.91, f"bolt-on predicted torque 176.0 * 1.062: {d_bolt['peak_tq']}")

# Weight reduction, grip, redline, flow and durability parts.
for pid, path in ((3101, "buypart"), (7101, "buypart"), (1301, "buypart"), (2701, "buypart"),
                  (3401, "buyenginepart"), (11401, "buypart"), (1402, "buypart"), (4401, "buyenginepart")):
    r = http(g, path, acid=str(car.i), pid=str(pid), pt="m")
    check('"d",\'<n2 s="1"></n2>\'' in r, f"part {pid} auto-installed: {r[:80]}")
full = g.vehicle_profile(car)
# weight: 3060 - 18 (battery) - 12 (hood) - 12 (wheel 1402) - 6 (forged pistons) = 3012
check(abs(full["weight"] - (3060 - 18 - 12 - 12 - 6)) < 1e-6, f"weight after parts: {full['weight']}")
check(abs(full["grip"] - (1.05 + 0.02 + 0.015 + 0.012)) < 1e-6, f"grip after parts: {full['grip']}")
check(full["stick"] > 0 and 'ar="1"' in g.engine_xml(car), "tyres enable the tireStick flag")
check(full["redline"] == 6500 + 200 + 150 and full["rev_limit"] == 7050, f"redline + cams + chip: {full['redline']}")
check('n="6850"' in g.engine_xml(car) and 'o="7050"' in g.engine_xml(car) and 'sl="6550"' in g.engine_xml(car), "engine XML redline fields follow the parts")
# hpi: .03 header + .022 exhaust + .006 spark plugs? no: 3101 battery, 7101 hood, 1301 tyres, 11401 springs, 1402 wheels have none.
# 2701 chip .03 + 3401 cams .045 + 4401 forged pistons (compression only) = .127
check(abs(full["hpi"] - (0.052 + 0.03 + 0.045)) < 1e-9 and abs(full["torque_scale"] - 1.127) < 1e-9, f"hpi full: {full['hpi']}")
check(full["z_limit"] == 16.0 + 1 and full["compression"] == -0.2 and full["durability"]["piston"] == 145.0 and full["durability"]["valve"] == 110.0, f"flow/compression/durability after parts: {full['z_limit']} {full['compression']} {full['durability']}")
check('z="17.00"' in g.engine_xml(car) and 'ac="-0.200"' in g.engine_xml(car) and 'ae="145"' in g.engine_xml(car) and 'v="0.1270"' in g.engine_xml(car), "engine XML physics after the full build")
d_full = g.simulate_dyno(car)
check(d_full["peak_hp"]["hp"] > d_stock["peak_hp"]["hp"] * 1.15, f"full build dyno prediction: {d_stock['peak_hp']['hp']:.2f} -> {d_full['peak_hp']['hp']:.2f}")
check(sum(1 for o in g.engine_installed_parts(scion_eng.aeid) if o.installed) == 2, "two tuned engine-internal parts installed (cams + pistons)")
check(len(g.engine_installed_parts(scion_eng.aeid, include_stock=True)) == 8, "engine still owns 8 internals in total")
# Curb weight floor.
g2 = make_game()
g2.parts_by_id[9601]["effects"]["weight_lb"] = -999999
g2.owned_parts = [server.OwnedPart(ai=1, part_id=9601, installed=True, car_id=1)]
check(g2.vehicle_profile(g2.cars[0])["weight"] == 1200, "weight floor 1200 lb")

# Forced-induction engine strings from dealer.json parse into distinct profiles.
g3 = make_game()
profiles = {}
for idx, m in enumerate(g3.models):
    # unique ids that are not in the garage, so vehicle_profile() reads the model's own mock engine spec
    c = server.Car(i=1000 + idx, model=m["id"], name=m["name"], color="FFFFFF")
    p = g3.vehicle_profile(c)
    profiles[m["name"]] = (p["cyl"], p["forced"], round(p["peak_tq"], 1), p["stock_redline"], p["weight"])
check(profiles["Scion tC"] == (4, "na", 176.0, 6500, 3060.0), f"Scion tC profile: {profiles['Scion tC']}")
check(any("turbo" in v[1] for v in profiles.values()), "turbo models parsed")
check(any(v[1] == "supercharged" for v in profiles.values()), "at least one supercharged model parsed")
check(any(v[1] == "twin-turbo" for v in profiles.values()), "at least one twin-turbo model parsed")
check(all(1200 < v[4] <= 5500 for v in profiles.values()), "all model weights parsed")
gt = profiles["Nissan GT-R"]
check(gt == (6, "twin-turbo", 418.0, 7000, 3800.0), f"Nissan GT-R profile: {gt}")

# ---------------------------------------------------------------------------
# Dev state patches + reload + admin snapshot
# ---------------------------------------------------------------------------

g = make_game()
ok, st = g.dev_update({"money": 1000000, "points": 5000, "lid": 500, "add_part": [{"id": 5901, "install": True}, {"id": 5501}]})
tuned_st = [p for p in st["parts"] if not p["stock"]]
check(ok and len(tuned_st) == 2 and tuned_st[0]["installed"] and tuned_st[0]["car"] == 1 and not tuned_st[1]["installed"], "dev_update add_part")
check(st["parts_catalog"]["parts"] == len(g.parts_catalog) and st["next_part_ai"] == 3 and len(st["parts"]) == 10, "snapshot parts catalog summary + stock internals")
ok, st = g.dev_update({"paint": {"color": "ff1744"}})
check(ok and g.cars[0].color == "FF1744", "dev_update paint")
ok, st = g.dev_update({"add_part": {"id": 999999}})
check(not ok, "dev_update unknown part rejected")
ok, st = g.dev_update({"add_part": {"id": 5}})
check(not ok and len(tuned(g)) == 2, "dev_update rejects crate engines in add_parts (use add_engine)")
ok, st = g.dev_update({"add_engine": 5})
check(ok and len(g.engines) == 2 and g.engines[1].car_id is None and g.engines[1].catalog_id == 5, "dev_update add_engine creates a spare crate engine")
ok, st = g.dev_update({"add_engine": 5901})
check(not ok and len(g.engines) == 2, "dev_update add_engine rejects non-crate ids")
ok, st = g.dev_update({"add_part": {"id": 8702, "install": True}})
check(not ok and len(tuned(g)) == 2, "dev_update rejects installing a system part directly")
ok, st = g.dev_update({"add_part": [{"id": 8702}, {"id": 8602}, {"id": 6102}, {"id": 6202}]})
check(ok and len(tuned(g)) == 6 and st["engines"][0]["et"] == 1, "dev_update adds system parts as spares")
ok, st = g.dev_update({"systems": [{"et": 2, "parts": [8702, 8602, 6102, 6202]}]})
hdr_state = next(p for p in st["parts"] if p["id"] == 5901 and not p["stock"])
check(ok and st["engines"][0]["et"] == 2 and sum(1 for p in st["parts"] if p["installed"] and not p["stock"]) == 4 and not hdr_state["installed"], "dev_update systems installs the turbo system and removes the header")
check(st["profile"]["boost_setting"] == 12 and st["profile"]["max_boost"] == 40 and st["dyno"]["peak_hp"]["hp"] > 100, "snapshot carries physics profile + dyno prediction")
ok, st = g.dev_update({"add_parts": [{"id": 5901}, {"id": 4401, "install": True}]})
check(ok and any(p["id"] == 4401 and p["installed"] and p["engine"] == 1 for p in st["parts"]), "dev_update installs an engine part on the car's engine")
ok, st = g.dev_update({"systems": [{"et": 1, "parts": [5901]}]})
check(ok and st["engines"][0]["et"] == 1 and sum(1 for p in st["parts"] if p["installed"] and not p["stock"]) == 2, "dev_update systems returns to NA headers")
ok, st = g.dev_update({"clear_parts": True, "add_parts": [{"id": 2701, "install": True}]})
tuned_st = [p for p in st["parts"] if not p["stock"]]
check(ok and [p["id"] for p in tuned_st] == [2701] and tuned_st[0]["installed"] and sum(1 for p in st["parts"] if p["stock"]) == 16, "dev_update clear_parts keeps factory internals, then adds the new part")
ok, st = g.reload_config()
check(ok and st["parts_catalog"]["parts"] == len(g.parts_catalog), "reload_config reloads parts/paints")
ok, st = g.dev_update({"clear_cars": True, "add_car": {"model": 13}})
check(ok and len(g.cars) == 1 and len(g.engines) == 1 and g.cars[0].ae == g.engines[0].aeid and len(g.engine_installed_parts(g.engines[0].aeid, include_stock=True)) == 8, "clear_cars + add_car rebuilds engines with stock internals")

print("TUNING OK" if not FAILS else f"TUNING FAILED ({len(FAILS)})")
sys.exit(0 if not FAILS else 1)
