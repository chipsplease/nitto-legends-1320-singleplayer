"""Offline checks for the town shops (Tires & Wheels, License & Registration, Repair Shop).

Run:  python tools/test_shops.py

Asset-free: builds fresh in-memory GameState instances and calls handle_http directly,
so it never touches work/saves/default or the live stack.
"""
from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))

import rivals  # noqa: E402
import server  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def call(g: server.GameState, action: str, **kw: object) -> str:
    params = {k: [str(v)] for k, v in kw.items()}
    return g.handle_http(action, params)


def prop(reply: str, key: str) -> str:
    m = re.search(r'"' + re.escape(key) + r'",\'(.*?)\'(?=,"|\Z)', reply, re.S)
    if not m:
        m = re.search(r'"' + re.escape(key) + r'","(.*?)"(?=,"|\Z)', reply, re.S)
    return m.group(1) if m else ""


def xml_attr(xml: str, attr: str) -> str:
    m = re.search(attr + r'"(-?\d+)"', xml)
    return m.group(1) if m else ""


# ------------------------------------------------------------------ Tires & Wheels shop
g = server.GameState()
r = call(g, "getallwheelstires", acid=1, m=0)
parts_xml, owned_xml = prop(r, "d"), prop(r, "d1")
nodes = re.findall(r"<p ([^>]*)/>", parts_xml)
check(parts_xml.startswith("<parts>") and parts_xml.endswith("</parts>") and len(nodes) == 14,
      f"getallwheelstires returns 14 wheel/tire parts: {len(nodes)}")
check(all('t="c"' in n and ('pi="13"' in n or 'pi="14"' in n) for n in nodes),
      "wheel/tire catalog holds only type c parts in categories 13 (Tires) and 14 (Wheels)")
check(all('bn="' in n and 'mn="' in n and 'l="' in n for n in nodes),
      "every wheel/tire part carries bn (brand), mn (model) and l (shop tier) for ShopMenu2CPR")

by_id = {int(re.search(r'i="(\d+)"', n).group(1)): n for n in nodes}
check(set(by_id) == {1301, 1302, 1303, 1304, 1305, 1401, 1402, 1403, 1404, 1405, 1406, 1407, 1408, 1409},
      f"wheel/tire catalog ids match parts.json: {sorted(by_id)}")
check('bn="Nitto"' in by_id[1401] and 'mn="5-Spoke 16in Alloy"' in by_id[1401],
      "wheel brand/model split: Nitto / 5-Spoke 16in Alloy")
check('bn="Volk Racing"' in by_id[1405] and 'mn="6-Spoke 18in"' in by_id[1405],
      "two-word brand kept together: Volk Racing / 6-Spoke 18in")
check('bn="TireBuyer"' in by_id[1305] and 'mn="All-Season Tire"' in by_id[1305],
      "tire brand/model split: TireBuyer / All-Season Tire")
check('l="500"' in by_id[1406] and 'l="100"' in by_id[1401] and 'l="300"' in by_id[1303],
      "shop tiers kept on wheel/tire parts")
check(owned_xml == "<owned></owned>", f"fresh garage owns no spare wheels/tires: {owned_xml}")


def brands_visible(xml: str, cat: int, location: int) -> list[str]:
    """ShopMenu2CPR getBrand: brands with a part in the category at l <= locationID."""
    out: list[str] = []
    for n in re.findall(r"<p ([^>]*)/>", xml):
        if f'pi="{cat}"' in n and int(re.search(r'l="(\d+)"', n).group(1)) <= location:
            b = re.search(r'bn="([^"]*)"', n).group(1)
            if b not in out:
                out.append(b)
    return out


check(brands_visible(parts_xml, 14, 100) == ["Nitto"], "Toreno Tires shows only the Nitto brand for Wheels")
check(brands_visible(parts_xml, 14, 200) == ["Nitto"], "Newburge Tires still shows Nitto wheels only")
check(brands_visible(parts_xml, 13, 100) == ["Nitto"], "Toreno Tires shows the Nitto tire line")
check(brands_visible(parts_xml, 13, 500) == ["Nitto", "TireBuyer"], "Diamond Point Tires adds TireBuyer tires")
check("SSR" in brands_visible(parts_xml, 14, 500) and "HRE" in brands_visible(parts_xml, 14, 500),
      "Diamond Point Tires lists the premium wheel brands")


def models_visible(xml: str, cat: int, brand: str, location: int) -> list[str]:
    out: list[str] = []
    for n in re.findall(r"<p ([^>]*)/>", xml):
        if f'pi="{cat}"' in n and f'bn="{brand}"' in n and int(re.search(r'l="(\d+)"', n).group(1)) <= location:
            m = re.search(r'mn="([^"]*)"', n).group(1)
            if m not in out:
                out.append(m)
    return out


check(models_visible(parts_xml, 14, "Nitto", 100) == ["5-Spoke 16in Alloy", "Mesh 17in Alloy"],
      "Toreno Tires lists 2 Nitto wheel models")
check("Shadow 18in Alloy" in models_visible(parts_xml, 14, "Nitto", 200),
      "Newburge Tires adds the 18in Nitto wheel")

# The generic parts catalog is untouched and now also carries bn/mn.
all_parts = prop(call(g, "getallparts", acid=1, m=0), "d")
check(all_parts.count("<p ") == 101 and all('bn="' in n for n in re.findall(r"<p ([^>]*)/>", all_parts)),
      "getallparts lists all 101 sellable parts and every part has bn/mn attributes")

# Buy a wheel with cash: installs on the selected car; a later wheel swap leaves the old one as a spare.
g = server.GameState()
before_w = g.vehicle_profile(g.cars[0])["weight"]
r = call(g, "buypart", acid=1, pid=1402, pt="m", pvid="undefined", c="undefined")
purchase = prop(r, "d1")
check('s="2"' in purchase and 'b="24020"' in purchase and 'ai="1"' in purchase, f"cash wheel purchase: {r[:160]}")
check(g.money == 24020, f"wallet after $980 wheel purchase: {g.money}")
check(any(o.part_id == 1402 and o.installed and o.car_id == 1 for o in g.owned_parts),
      "bought wheel is installed on car #1")
check(g.vehicle_profile(g.cars[0])["weight"] < before_w, "lighter wheel lowers the car weight")

r = call(g, "buypart", acid=1, pid=1401, pt="m", pvid="undefined", c="undefined")
check(g.money == 23370 and any(o.part_id == 1401 and o.installed for o in g.owned_parts),
      "second wheel purchase installs the 16in wheel")
check(any(o.part_id == 1402 and not o.installed for o in g.owned_parts),
      "replaced wheel 1402 moves to spare parts")
owned_xml = prop(call(g, "getallwheelstires", acid=1, m=0), "d1")
check('i="1402"' in owned_xml and 'i="1401"' not in owned_xml,
      f"d1 lists only the uninstalled wheel 1402: {owned_xml}")

# Buy a tire with points: tire category starts empty, so it installs cleanly and adds grip.
g.points = 50
before_grip = g.vehicle_profile(g.cars[0])["grip"]
before_stick = g.vehicle_profile(g.cars[0])["stick"]
r = call(g, "buypart", acid=1, pid=1301, pt="p", pvid="undefined", c="undefined")
check(g.points == 45 and 's="1"' in prop(r, "d1"), f"tire bought with 5 points: {g.points}")
check(any(o.part_id == 1301 and o.installed and o.car_id == 1 for o in g.owned_parts), "tire 1301 installed on car #1")
check(g.vehicle_profile(g.cars[0])["grip"] > before_grip and g.vehicle_profile(g.cars[0])["stick"] > before_stick,
      "installed tire raises grip and launch stick")

# Premium wheel at Toreno: cash refused (not qualified), points work from any neighborhood.
r = call(g, "buypart", acid=1, pid=1404, pt="m")
check('s="-5"' in prop(r, "d1") and 's="0"' in prop(r, "d"), f"premium wheel cash refused in Toreno: {r[:140]}")
check(g.money == 23370 and not any(o.part_id == 1404 for o in g.owned_parts), "refused cash purchase changes nothing")
r = call(g, "buypart", acid=1, pid=1404, pt="p")
check(g.points == 19 and any(o.part_id == 1404 and o.installed for o in g.owned_parts),
      f"premium wheel buyable with points from Toreno: {g.points}")

# Generic parts cannot be bought through a wrong endpoint type guard (t is always 'c' for wheels/tires).
check(call(g, "getallwheelstires", acid=999, m=0).startswith('"d",\'<parts>'),
      "getallwheelstires does not depend on a valid acid")

# ------------------------------------------------------------------ License & Registration
import random as _random


def plate_nodes(xml: str) -> dict[int, dict[str, str]]:
    out: dict[int, dict[str, str]] = {}
    for tag in re.findall(r"<plate ([^>]*)/>", xml):
        attrs = dict(re.findall(r'(\w+)="([^"]*)"', tag))
        out[int(attrs["i"])] = attrs
    return out


# The login XML carries the full plate catalogue and fresh cars come with a stock plate.
gp = server.GameState()
gp._plate_rng = _random.Random(1234)
login = gp.login_xml()
m = re.search(r'<getlicenseplates id="getlicenseplates">(.*?)</getlicenseplates>', login, re.S)
check(bool(m), "login XML carries the getlicenseplates idMap dataset")
nodes_plates = plate_nodes(m.group(1) if m else "")
check(sorted(nodes_plates) == list(range(1, 13)), f"12 plate styles 1-12 (stock plates.swf): {sorted(nodes_plates)}")
check({k: nodes_plates[k]["c"] for k in (1, 5, 8, 11, 12)} == {1: "usa", 5: "japan", 8: "euro", 11: "usa", 12: "usa"},
      "plate regions: town plates USA, 5-7 Japan, 8-10 Europe")
check(all({"i", "c", "d", "m", "p", "ms", "ml", "mc", "vm", "vp"} <= set(v) for v in nodes_plates.values()),
      "every plate node has the attributes DefineSprite_3836 reads")
check([nodes_plates[k]["d"] for k in sorted(nodes_plates)] ==
      ["Toreno", "Newburge", "Creekside", "Vista Heights", "Yokohama", "Tama", "Himeji", "Germany",
       "France", "Netherlands", "Diamond Point", "1320 Legends"], "plate style names follow the plate artwork")

r = call(gp, "getlicenseplates")
check(plate_nodes(prop(r, "d")) == nodes_plates, "getlicenseplates HTTP action returns the same catalogue")


def plates_at(xml: str, location: int) -> list[int]:
    """ShopMenu.getPart for licenses: only entries whose l (ml) equals the shop locationID."""
    return sorted(i for i, a in plate_nodes(xml).items() if int(a["ml"]) == location)


check(plates_at(prop(r, "d"), 100) == [1, 5], "Toreno License shop lists Toreno + Yokohama plates")
check(plates_at(prop(r, "d"), 200) == [2, 6, 8], "Newburge License shop lists Newburge, Tama, Germany")
check(plates_at(prop(r, "d"), 300) == [3, 7, 9], "Creekside License shop lists Creekside, Himeji, France")
check(plates_at(prop(r, "d"), 400) == [4, 10], "Vista Heights License shop lists Vista Heights + Netherlands")
check(plates_at(prop(r, "d"), 500) == [11, 12], "Diamond Point License shop lists Diamond Point + 1320 Legends")

# Fresh car: stock plate from its cheapest dealership town; garage XML carries pi and pn.
car_xml = gp.car_xml(gp.cars[0])
plate_id = int(re.search(r' pi="(\d+)"', car_xml).group(1))
plate_num = re.search(r' pn="([^"]*)"', car_xml).group(1)
check(plate_id in gp.plate_styles and plate_id == gp.default_plate_style_for_model(gp.cars[0].model),
      f"new car gets its town's stock plate style: {plate_id}")
check(re.fullmatch(r"\d{2}[A-Z]{3}\d{2}", plate_num) is not None, f"stock USA plate pattern 01ABC23: {plate_num}")
check(all(c.extra.get("plate_num") for c in gp.cars), "every garage car stores its plate number")
gn = server.GameState()
gn._plate_rng = _random.Random(7)
for sid, style in gn.plate_styles.items():
    seen = set()
    for _ in range(30):
        num = gn.generate_plate_number(sid)
        pat = {"usa": r"\d{2}[A-Z]{3}\d{2}", "japan": r"\d{2}_[A-Z]{2}_\d{2}",
               "euro8": r"\d{2}_[A-Z]{2}_[A-Z]\d{2}", "euro9": r"\d{2}_[A-Z]{3}_\d{2}",
               "euro10": r"\d{2}[A-Z]_[A-Z]{2}_\d{2}"}[style["fmt"]]
        check(re.fullmatch(pat, num) is not None and num not in seen, f"generated plate {num} fits {style['fmt']}")
        seen.add(num)
check("123" in gn.issued_plates.get(1, set()) or len(gn.issued_plates.get(1, set())) >= 30,
      "generated numbers are registered as issued per style")

# Buying a plate style: cash, fresh number, old number released, garage XML updated.
gl = server.GameState()
gl._plate_rng = _random.Random(99)
first_sid, first_num = gl.car_plate(gl.cars[0])
check(first_sid == 1, f"Acura Integra starter starts on the Toreno plate: {first_sid}")
money0, points0 = gl.money, gl.points
r = call(gl, "buyplate", acid=1, pid=5, pt="m")
new_num = re.search(r'"i",\'?([A-Z0-9_]+)', r).group(1)
check(f'"s",2,"b",{money0 - int(nodes_plates[5]["m"])}' in r, f"buyplate cash reply s/b: {r}")
check(re.fullmatch(r"\d{2}_[A-Z]{2}_\d{2}", new_num) is not None, f"new Japanese stock number: {new_num}")
car_xml = gl.car_xml(gl.cars[0])
check(' pi="5"' in car_xml and f' pn="{new_num}"' in car_xml, "garage car XML shows the new style and number")
check(first_num.upper() not in gl.issued_plates.get(1, set()), "old plate number is released after the swap")
check(new_num in gl.issued_plates[5], "new stock number is registered as issued")
check(call(gl, "buyplate", acid=1, pid=2, pt="m") == '"s",-1', "Newburge plate cash refused to a Toreno resident")
check(gl.money == money0 - 300, "refused plate purchase charges nothing")
r = call(gl, "buyplate", acid=1, pid=2, pt="p")
check(f'"s",1,"b",{points0 - int(nodes_plates[2]["p"])}' in r and ' pi="2"' in gl.car_xml(gl.cars[0]),
      f"Newburge plate buyable with points from Toreno: {r}")

# Member-only + insufficient funds + unknown style + impounded car guards.
gl.member = False
gl.plate_styles[12]["ms"] = 1
gl.lid = 500
gl.money = 99999
check(call(gl, "buyplate", acid=1, pid=12, pt="m") == '"s",-6', "member-only plate refused to a non-member")
gl.member = True
check(call(gl, "buyplate", acid=1, pid=12, pt="m").startswith('"s",2,"b",'), "member can buy the member-only plate")
gl.money = 0
gl.points = 0
check(call(gl, "buyplate", acid=1, pid=1, pt="m") == '"s",-3' and call(gl, "buyplate", acid=1, pid=1, pt="p") == '"s",-3',
      "insufficient cash/points refused with -3")
check(call(gl, "buyplate", acid=1, pid=99, pt="m") == '"s",0', "unknown plate style rejected")
gl.cars[0].extra["td"] = 1
check(call(gl, "buyplate", acid=1, pid=1, pt="m") == '"s",-9', "test-drive car cannot take a paid plate")
gl.cars[0].extra["td"] = 0

# Custom number (vanity): price from the current style, unique per style, layout checks.
gv = server.GameState()
gv._plate_rng = _random.Random(5)
gv.lid = 100
gv.money, gv.points = 5000, 100
call(gv, "buyplate", acid=1, pid=5, pt="m")      # move onto the Yokohama style (vm 500, vp 5)
gv.money, gv.points = 5000, 100
r = call(gv, "buyvanity", acid=1, pn="t7_kt_42", pt="m")
check(r == '"s",2,"b",4500' and gv.car_plate(gv.cars[0])[1] == "T7_KT_42",
      f"custom Japanese number bought for $500 and normalised upper-case: {r}")
check(call(gv, "buyvanity", acid=1, pn="T7_KT_42", pt="m") == '"s",-1', "same custom number cannot be bought twice")
check(call(gv, "buyvanity", acid=1, pn="T7-KT-42", pt="m") == '"s",-1',
      "dashes count as separators, so T7-KT-42 is the same already-issued number")
check(call(gv, "buyvanity", acid=1, pn="1234567", pt="m") == '"s",-2',
      "single chunk over the Japanese layout total is rejected with -2")
check(call(gv, "buyvanity", acid=1, pn="1234_KT", pt="m") == '"s",-1',
      "wrong chunk count with room left is rejected as not available (-1, never a points-success 1)")
check(call(gv, "buyvanity", acid=1, pn="1234_KT_42", pt="m") == '"s",-2',
      "over-long chunk rejected with -2 (Too Many Characters)")
check(gv.money == 4500 and gv.car_plate(gv.cars[0])[1] == "T7_KT_42", "rejected custom numbers charge nothing")
r = call(gv, "buyvanity", acid=1, pn="T7_K_42", pt="m")
check(r == '"s",2,"b",4000' and gv.car_plate(gv.cars[0])[1] == "T7_K_42",
      f"shorter chunks within the layout limits are allowed: {r}")
r = call(gv, "buyvanity", acid=1, pn="07-AB-99", pt="p")
check(r == '"s",1,"b",95' and gv.car_plate(gv.cars[0])[1] == "07_AB_99",
      f"points pay the style's vp price and dashes become underscores: {r}")
gv.points = 1
check(call(gv, "buyvanity", acid=1, pn="08_XY_99", pt="p") == '"s",-3', "insufficient points refused with -3")
check(gv.car_plate(gv.cars[0])[1] == "07_AB_99", "refused points purchase leaves the plate unchanged")

# A second car on the same style cannot take an issued custom number (unique per style).
gv.money, gv.points = 5000, 100
gv.lid = 500
ok, _ = gv.dev_update({"add_cars": [{"model": 90, "select": True}]})
check(bool(ok) and len(gv.cars) == 2, "second car added")
check(gv.car_plate(gv.cars[1])[0] == 11 and gv.car_plate(gv.cars[1])[1] != gv.car_plate(gv.cars[0])[1],
      "Diamond Point car gets the Diamond Point plate with its own number")
gv.money, gv.points = 5000, 100
r = call(gv, "buyvanity", acid=1, pn="08_AB_99", pt="m")
check(r == f'"s",2,"b",{5000 - int(nodes_plates[5]["vm"])}', f"valid second custom number bought: {r}")
gv.money, gv.points = 5000, 100
r = call(gv, "buyplate", acid=gv.cars[1].i, pid=1, pt="m")
check(' pi="1"' in gv.car_xml(gv.cars[1]), "second car can buy the Toreno style")
gv.lid = 200
# (cash block) - now buy a custom USA number on car 2 with fresh funds.
gv.money = 5000
r = call(gv, "buyvanity", acid=gv.cars[1].i, pn="Tester1", pt="m")
check(r == f'"s",2,"b",{5000 - int(nodes_plates[1]["vm"])}'.replace(" ", "") or '"s",2' in r,
      f"USA custom plate number accepted up to 7 characters: {r}")
check(call(gv, "buyvanity", acid=gv.cars[1].i, pn="TOOLONG99", pt="m") == '"s",-2',
      "USA custom number over 7 characters rejected with -2")
gv.money = 5000
check(call(gv, "buyvanity", acid=gv.cars[1].i, pn="BAD!CHAR", pt="m") == '"s",-1', "bad characters rejected as not available")
check(call(gv, "buyvanity", acid=999, pn="ABC123", pt="m") == '"s",-6', "vanity purchase for unknown car rejected -6")

# Save/restore keeps plates and issued numbers; an older save without plates gets a stock plate backfilled.
saved = server._account_to_dict(gv)
check(saved.get("issued_plates") and "TESTER1" in saved["issued_plates"].get("1", []),
      "issued plates are saved with the account")
g2 = server.GameState()
server._restore_account(g2, saved)
check(g2.car_plate(g2.cars[0])[1] == gv.car_plate(gv.cars[0])[1] and g2.car_plate(g2.cars[1])[1] == "TESTER1",
      "restored account keeps both plate styles and numbers")
old = server._account_to_dict(server.GameState())
old.pop("issued_plates", None)
for c in old["cars"]:
    c.get("extra", {}).pop("plate_id", None)
    c.get("extra", {}).pop("plate_num", None)
g3 = server.GameState()
g3._plate_rng = _random.Random(11)
server._restore_account(g3, old)
check("plate_id" not in g3.cars[0].extra, "restore keeps an old save's car dict untouched for an exact round-trip")
_pid, _pnum = g3.car_plate(g3.cars[0])
check(_pid in g3.plate_styles and re.fullmatch(r"\d{2}[A-Z]{3}\d{2}", _pnum) is not None and ' pi="' in g3.car_xml(g3.cars[0]),
      "old save without plate fields gets a stock plate lazily on first display")


# ------------------------------------------------------------------ Repair Shop and wear
gw = server.GameState()
gw._plate_rng = _random.Random(31)
zero_xml = gw.engine_xml(gw.cars[0])
check(all(f'{a}="0.00"' in zero_xml for a in ("aj", "ak", "al", "am", "an", "ap", "av", "ax")),
      "fresh engine XML carries zero wear in aj..an, ap, av, ax")
check(call(gw, "getrepairparts", acid=1) == '"s",1,"d",\'<repair p="4" v="16"></repair>\'',
      "no wear -> empty Repair Shop item list with root p=cylinders, v=valves")
check(call(gw, "getrepairparts", acid=999) == '"s",0', "getrepairparts for an unknown/impounded car replies s=0")

base_delta = gw.race_wear_delta(gw.cars[0])
check(base_delta == {"piston": 0.6, "rod": 0.4, "valve": 0.35, "gasket": 0.45, "block": 0.3,
                     "oil": 1.6, "oil_filter": 1.2, "coolant": 1.0},
      f"stock naturally aspirated car wears the documented base amounts per race: {base_delta}")

ok_w, _ = gw.dev_update({"wear": {"piston": 22.0, "rod": 6.5, "valve": 4.0, "gasket": 3.2, "block": 1.8,
                                  "oil": 6.4, "oil_filter": 2.8, "coolant": 4.0}, "money": 1000, "points": 50})
check(bool(ok_w), "dev_update wear patch accepted")
wx = gw.engine_xml(gw.cars[0])
check('aj="22.00"' in wx and 'ak="6.50"' in wx and 'ap="6.40"' in wx and 'av="2.80"' in wx and 'ax="4.00"' in wx,
      "stored wear is sent to the stock RaceEngine in the engine XML damage attributes")
r = call(gw, "getrepairparts", acid=1)
it = {}
for _m in re.finditer(r'<r ([^>]*)/>', prop(r, "d")):
    _a = dict(re.findall(r'(\w+)="([^"]*)"', _m.group(1)))
    it[int(_a["i"])] = _a
check(set(it) == {1, 2, 3, 4, 5, 6, 7, 8}, f"all damaged engine parts and fluids listed: {sorted(it)}")
check(it[1]["ci"] == "44" and it[2]["ci"] == "135" and it[3]["ci"] == "45" and it[4]["ci"] == "136" and it[5]["ci"] == "39",
      "engine items use the stock ci codes: piston 44, rod 135, valve 45, gasket 136, block 39")
check(it[6]["ci"] == "165" and it[7]["ci"] == "168" and it[8]["ci"] == "169",
      "fluid items use the stock ci codes: oil 165, oil filter 168, coolant 169")
check((it[1]["p"], it[1]["pp"]) == ("132", "6") and (it[6]["p"], it[6]["pp"]) == ("8", "1") and (it[4]["p"], it[4]["pp"]) == ("12", "1"),
      f"repair prices scale with damage (ceil(base*damage/100), points=ceil(cash/25)): {it[1]} {it[6]}")

# Repair a selection with cash: only the selected items are fixed and charged.
money0, points0 = gw.money, gw.points
r = call(gw, "repairparts", acid=1, aepids="1,6,8", pt="m")
check(r == '"s",2', f"cash repair replies s=2: {r}")
check(gw.money == money0 - (132 + 8 + 4) and gw.points == points0, f"cash repair charges 132+8+4: {gw.money}")
wear_now = gw.car_wear_values(gw.cars[0])
check(wear_now["piston"] == 0.0 and wear_now["oil"] == 0.0 and wear_now["coolant"] == 0.0
      and wear_now["rod"] == 6.5 and wear_now["oil_filter"] == 2.8, "only the selected items are reset to zero")
r = call(gw, "getrepairparts", acid=1)
left = {int(m.group(1)) for m in re.finditer(r'<r i="(\d+)"', prop(r, "d"))}
check(left == {2, 3, 4, 5, 7}, f"repaired items disappear from the list: {sorted(left)}")

# Points payment + error codes.
pts_before = gw.points
r = call(gw, "repairparts", acid=1, aepids="2", pt="p")
check(r == '"s",1' and gw.points == pts_before - 3 and gw.car_wear_values(gw.cars[0])["rod"] == 0.0,
      f"points repair charges the points price and replies s=1: {r} points {gw.points}")
check(call(gw, "repairparts", acid=1, aepids="3", pt="m") == '"s",2', "valve repair cash accepted")
gw.money = 0
r = call(gw, "repairparts", acid=1, aepids="4", pt="m")
check(r == '"s",-1' and gw.car_wear_values(gw.cars[0])["gasket"] == 3.2, "not enough cash -> -1, nothing repaired")
gw.points = 0
r = call(gw, "repairparts", acid=1, aepids="4", pt="p")
check(r == '"s",-2' and gw.car_wear_values(gw.cars[0])["gasket"] == 3.2, "not enough points -> -2, nothing repaired")
check(call(gw, "repairparts", acid=1, aepids="3", pt="m") in ('"s",0', '"s",-1'),
      "an item that is already healthy is rejected")
check(call(gw, "repairparts", acid=1, aepids="", pt="m") == '"s",0', "empty selection -> 0")
check(call(gw, "repairparts", acid=1, aepids="99", pt="m") == '"s",0', "unknown repair item -> 0")
check(call(gw, "repairparts", acid=1, aepids="4,4", pt="m") == '"s",0', "duplicate repair ids -> 0")
check(call(gw, "repairparts", acid=1, aepids="4", pt="x") == '"s",0', "bad payment type -> 0")
check(call(gw, "repairparts", acid=999, aepids="4", pt="m") == '"s",-5', "repair for an unknown car -> -5 not yours")
gw.cars[0].extra["td"] = 1
check(call(gw, "repairparts", acid=1, aepids="4", pt="m") == '"s",-4', "test-drive (locked) car -> -4")
gw.cars[0].extra["td"] = 0
tmp_car = gw.cars[0]
gw.cars.remove(tmp_car)
gw.impounded[tmp_car.i] = (tmp_car, 0.0)
check(call(gw, "repairparts", acid=tmp_car.i, aepids="4", pt="m") == '"s",-3', "impounded car -> -3")
gw.impounded.clear()
gw.cars.append(tmp_car)

# Race wear: mock increment from stress plus any larger client RaceEngine telemetry.
gr = server.GameState()
gr._plate_rng = _random.Random(17)
added = gr.apply_race_wear(gr.cars[0], gr.reported_wear({"pd": 1.75, "vd": 0.1, "od": 0.4, "fd": 2.2, "cd": 0}))
wn = gr.car_wear_values(gr.cars[0])
check(wn["piston"] == 1.75 and wn["rod"] == 0.4 and wn["valve"] == 0.35 and wn["gasket"] == 0.45
      and wn["block"] == 0.3, f"client-reported piston wear 1.75 replaces the smaller mock 0.6; others keep the mock value: {wn}")
check(wn["oil"] == 1.6 and wn["oil_filter"] == 2.2 and wn["coolant"] == 1.0,
      "reported oil filter wear 2.2 wins over mock 1.2; smaller reported oil/coolant values keep the mock increment")
check(added["piston"] == 1.75 and added["oil_filter"] == 2.2, f"apply_race_wear returns the added amounts: {added}")

# Stress scaling: a boosted, high-torque build wears parts faster than stock.
gb = server.GameState()
gb._plate_rng = _random.Random(18)
gb.lid = 500
gb.money = 200000
gb.points = 1000
gb.dev_update({"add_cars": [{"model": 90, "select": True}]})
gb.money = 500000
gb.points = 50000
# Install the strongest turbo system and engine parts for a stressed profile.
for pid in (8702, 8602, 6102, 6202, 4402, 11802, 3402, 11901, 13301, 3601, 2702):
    gb.handle_http("buypart" if pid in (8702, 8602, 6102, 6202, 2702) else "ebep", {"acid": ["2"], "pid": [str(pid)], "pt": ["p"], "pvid": [""], "c": [""]})
    if pid not in (8702, 8602, 6102, 6202, 2702):
        gb.handle_http("installpart", {"acpid": [str(gb.owned_parts[-1].ai)], "pid": [str(pid)], "acid": ["2"]})
# Install the turbo system through the garage wizard (uses the owned parts).
airs = [str(o.ai) for o in gb.owned_parts if o.part_id in (8702, 8602, 6102, 6202) and not o.installed]
gb.handle_http("systemswap", {"acid": ["2"], "etid": ["2"], "aepids": [",".join(airs)]})
stress_car = gb.find_car(2)
delta = gb.race_wear_delta(stress_car)
check(delta["piston"] > base_delta["piston"] and delta["oil"] > base_delta["oil"],
      f"boosted/tuned car wears faster than stock: {delta['piston']} vs {base_delta['piston']}")
# Wear caps at 100 and is persisted with the account.
gb.dev_update({"wear": {"piston": 99.5}, "car": 2})
gb.apply_race_wear(stress_car, {"pd": 10.0})
check(gb.car_wear_values(stress_car)["piston"] == 100.0, "wear is capped at 100%")
saved_wear = server._account_to_dict(gb)
g2w = server.GameState()
server._restore_account(g2w, saved_wear)
check(g2w.car_wear_values(g2w.find_car(2))["piston"] == 100.0, "wear survives save/restore")

# A completed tournament round (ctst) applies the race's wear to the entered car.
gt = server.GameState()
gt._plate_rng = _random.Random(77)
gt.ct_key = "333"
check(call(gt, "ctjt", ctid=1) == '"s",1', "tournament entry joined")
r = call(gt, "ctct", k="333", bt="12.5", acid=1)
check(r.startswith('"s",1'), f"ctct accepted an entry run: {r[:60]}")
call(gt, "ctrt", caid=5001)
r = call(gt, "ctst", et="12.55", rt="0.4", ts="101.2", pd="1.50", vd="0.25", rd="0.20", hd="0.10", bd="0.05",
         od="0.7", fd="0.3", cd="0.2")
check('"s",1' in r, f"ctst round scored: {r[:80]}")
tw = gt.car_wear_values(gt.cars[0])
check(tw["piston"] == 1.5 and tw["valve"] == 0.35 and tw["rod"] == 0.4 and tw["gasket"] == 0.45 and tw["block"] == 0.3,
      f"ctst uses the larger of client-reported and mock wear for engine parts: {tw}")
check(tw["oil"] == 1.6 and tw["oil_filter"] == 1.2 and tw["coolant"] == 1.0,
      "ctst applies at least the mock fluid wear for the run")
check(call(gt, "getrepairparts", acid=1).startswith('"s",1,"d",\'<repair p="4" v="16"><r '),
      "the damaged car now has Repair Shop items")

# Client telemetry key mapping helper.
rep = server.GameState.reported_wear({"pd": 2.0, "vd": 1.0, "rd": 0.5, "hd": 0.25, "bd": 0.1, "od": 3.0, "fd": 2.0, "cd": 1.5})
check(rep == {"piston": 2.0, "valve": 1.0, "rod": 0.5, "gasket": 0.25, "block": 0.1, "oil": 3.0, "oil_filter": 2.0, "coolant": 1.5},
      f"RD/ctst telemetry mapping: {rep}")

# ---------------------------------------------------- Simulated player plates
gsp = server.GameState()
fmt_re = {"usa": r"\d{2}[A-Z]{3}\d{2}", "japan": r"\d{2}_[A-Z]{2}_\d{2}",
          "euro8": r"\d{2}_[A-Z]{2}_[A-Z]\d{2}", "euro9": r"\d{2}_[A-Z]{3}_\d{2}",
          "euro10": r"\d{2}[A-Z]_[A-Z]{2}_\d{2}"}
racers39 = [gsp.sim.player(rid) for rid in range(5001, 5040)]
check(all(r is not None and int(r.get("plate_id", 0)) in gsp.plate_styles for r in racers39),
      "all 39 simulated racers carry a plate style id from the catalogue")
check(all(re.fullmatch(fmt_re[gsp.plate_styles[int(r["plate_id"])]["fmt"]], str(r.get("plate_num", ""))) is not None
          for r in racers39),
      "every simulated racer's plate number fits its style's stock layout")
check(len({(int(r["plate_id"]), str(r["plate_num"])) for r in racers39}) == 39,
      "the 39 simulated racers have 39 different plates")
check(all(int(r["plate_id"]) == server.LOCATION_PLATE_STYLE.get(int(r.get("location_id", 0)), 1) for r in racers39),
      "a simulated racer's stock plate style is its home town's style")

# gettworacerscars is what the race / spectator view loads for r1cid, r2cid.
r = call(gsp, "gettworacerscars", r1acid="90004", r2acid="90002")
x = ET.fromstring(prop(r, "d"))
nora = gsp.sim.player_by_car(90004)
bella = gsp.sim.player_by_car(90002)
check(len(x) == 2 and x[0].attrib["pi"] == str(nora["plate_id"]) and x[0].attrib["pn"] == nora["plate_num"]
      and x[1].attrib["pi"] == str(bella["plate_id"]) and x[1].attrib["pn"] == bella["plate_num"],
      f"gettworacerscars gives both simulated racers' cars their plates: {[(c.attrib.get('pi'), c.attrib.get('pn')) for c in x]}")

r = call(gsp, "gettworacerscars", r1acid="90004", r2acid="1")
x = ET.fromstring(prop(r, "d"))
human_pid, human_num = gsp.car_plate(gsp.cars[0])
check(x[0].attrib["pn"] == nora["plate_num"] and x[1].attrib["pi"] == str(human_pid)
      and x[1].attrib["pn"] == human_num,
      "gettworacerscars keeps the simulated racer's plate and the human car's own plate")

r = call(gsp, "getracerscars", acids="90004,90002")
x = ET.fromstring(prop(r, "d"))
check([(c.attrib["i"], c.attrib["pn"]) for c in x] == [("90004", nora["plate_num"]), ("90002", bella["plate_num"])],
      "getracerscars returns plate attributes for simulated racers too")
r = call(gsp, "getallotherusercars", tid="5004")
check(f'pi="{nora["plate_id"]}" pn="{nora["plate_num"]}"' in prop(r, "d"),
      "another user's garage view shows the simulated racer's plate")

# A racer dict without plate fields (older sim cache / ad-hoc test fixture) falls back deterministically.
legacy = {"id": 5004, "car_id": 90004, "model": 13, "model_name": "Scion tC", "color": "C62828", "location_id": 100}
legacy_xml = gsp.ct_car_xml(legacy)
legacy_x = ET.fromstring(legacy_xml)
check(legacy_x.attrib["i"] == "90004" and legacy_x.attrib["pi"] == str(nora["plate_id"])
      and legacy_x.attrib["pn"] == nora["plate_num"] and legacy_xml.count(' pn="') == 1,
      f"ct_car_xml falls back to the deterministic mock plate when a racer has no stored plate: {legacy_x.attrib.get('pi')} {legacy_x.attrib.get('pn')}")
moved = dict(legacy, plate_id=nora["plate_id"], plate_num=nora["plate_num"], location_id=500)
check(gsp.ct_car_xml(moved).count(f'pi="{nora["plate_id"]}" pn="{nora["plate_num"]}"') == 1,
      "a stored racer plate stays on the car even after the bot moves to another town")

# ---------------------------------------------------- Nitrous: catalog, human racing and Repair Shop refill
gnit = server.GameState()
check(gnit.parts_by_id[11201]["cash"] == 315 and gnit.parts_by_id[11201]["lid"] == 300
      and gnit.parts_by_id[11201]["points"] == 3 and gnit.parts_by_id[11201]["effects"]["nitrous_tank"] == 10.0
      and gnit.parts_by_id[10303]["cash"] == 967 and gnit.parts_by_id[10303]["lid"] == 500
      and gnit.parts_by_id[10303].get("mo") == 1 and gnit.parts_by_id[10303]["effects"]["nitrous_shot"] == 250.0,
      "nitrous catalog carries the sourced prices/towns (Formuline 10lb $315 Creekside; Gasman 250 Shot $967 Diamond members-only)")
check(gnit.part_cats_by_id[112]["name"] == "Nitrous Bottles" and gnit.part_cats_by_id[103]["name"] == "Jets & Nitrous Core"
      and gnit.part_cats_by_id[112]["group"] == 902 and gnit.part_cats_by_id[103]["group"] == 902
      and len([p for p in gnit.parts_catalog if p["cat"] in (112, 103)]) == 13,
      "13 nitrous parts live in the two Forced Induction categories (8 bottles + 5 jets/foggers)")
nx = gnit.parts_catalog_xml()
check('i="11201"' in nx and 'pi="112"' in nx and 't="c"' in nx and 'pi="103"' in nx,
      "getallparts lists nitrous bottles and jets as normal car parts")
check('mo="1"' in re.search(r'<p i="10303"[^>]*/>', nx).group(0)
      and 'mo="0"' in re.search(r'<p i="11201"[^>]*/>', nx).group(0),
      "getallparts sends mo=1 for the members-only 250 Shot Fogger")

# Tier gating and members-only purchase checks.
gtier = server.GameState()
_gtier_money = gtier.money
r = call(gtier, "buypart", acid=1, pid=11201, pt="m", pvid="", c="")
check('s="-5"' in prop(r, "d1") and 's="0"' in prop(r, "d") and gtier.money == _gtier_money,
      f"a Toreno player cannot cash-buy the Creekside nitrous bottle: {r[:140]}")
gm = server.GameState()
gm.lid = 500
gm.money = 2000
r = call(gm, "buypart", acid=1, pid=10303, pt="m", pvid="", c="")
check('s="-1"' in prop(r, "d1") and 's="0"' in prop(r, "d") and gm.money == 2000, f"non-member gets s=-1 for the members-only fogger: {r[:140]}")
gm.member = True
r = call(gm, "buypart", acid=1, pid=10303, pt="m", pvid="", c="")
check('s="2"' in prop(r, "d1") and 'b="1033"' in prop(r, "d1") and gm.money == 1033,
      f"member can buy the $967 Gasman 250 Shot Fogger: {r[:160]}")

# Buying a nitrous kit at Creekside (cash): bottle + fogger both auto-install.
gnit.lid = 300
gnit.money = 5000
gnit.points = 100
r1 = call(gnit, "buypart", acid=1, pid=11201, pt="m", pvid="", c="")
r2 = call(gnit, "buypart", acid=1, pid=10301, pt="m", pvid="", c="")
check('s="2"' in prop(r1, "d1") and 'b="4685"' in prop(r1, "d1") and 's="1"' in prop(r1, "d"),
      f"Formuline 10lb bottle bought for $315 and installed: {r1[:160]}")
check('s="2"' in prop(r2, "d1") and 'b="4205"' in prop(r2, "d1") and 's="1"' in prop(r2, "d"),
      f"Gasman 150 Shot Fogger bought for $480 and installed: {r2[:160]}")
ncar = gnit.cars[0]
nst = gnit.car_nitrous_state(ncar)
check(nst["installed"] and nst["shot"] == 150.0 and nst["tank"] == 10.0 and nst["remaining"] == 10.0
      and nst["title"] == "Formuline Single 10lb Carbon Fiber Bottle",
      f"installed bottle + fogger form a complete system with a full tank: {nst}")
enx = gnit.engine_xml(ncar)
check(' q="150"' in enx and ' m="10.00"' in enx and ' t="10"' in enx,
      "engine XML carries q=150 shot, m=10.00 remaining, t=10 tank")
r_eng = call(gnit, "getonecarengine", acid=1)
check(' q="150"' in prop(r_eng, "d") and ' m="10.00"' in prop(r_eng, "d") and ' t="10"' in prop(r_eng, "d"),
      "getonecarengine reply for Rivals and practice carries q/m/t nitrous attributes")

# A bottle alone (no jet/fogger) is inert: q=m=t=0, no nitrous gauge data and no refill item.
gbottle = server.GameState()
gbottle.lid = 300
gbottle.money = 5000
call(gbottle, "buypart", acid=1, pid=11201, pt="m", pvid="", c="")
eb = gbottle.engine_xml(gbottle.cars[0])
check(' q="0"' in eb and ' m="0"' in eb and ' t="0"' in eb
      and not gbottle.car_nitrous_state(gbottle.cars[0])["installed"]
      and 'ci="102"' not in gbottle.repair_xml(gbottle.cars[0]),
      "a bottle without a jet/fogger is inert in engine XML and has no Repair Shop refill item")

# Repair Shop shows the installed nitrous tank even at full; refill is priced per missing lb (mock $4/lb).
rx = gnit.repair_xml(ncar)
full_item = re.search(r'<r i="9"[^>]*/>', rx)
check(full_item is not None and 'ci="102"' in full_item.group(0) and 'd="100.00"' in full_item.group(0)
      and 'p="0"' in full_item.group(0) and 'pp="0"' in full_item.group(0)
      and 'n="Formuline Single 10lb Carbon Fiber Bottle"' in full_item.group(0),
      f"Repair Shop lists installed nitrous with ci=102, d=100% and a zero top-off price: {rx}")

# Stress + consumption:
ncar.extra.setdefault("wear", {})["piston"] = 0.0
base_delta = gnit.race_wear_delta(ncar, 0.0)
nitro_delta = gnit.race_wear_delta(ncar, 7.5)
check(nitro_delta["piston"] > base_delta["piston"] and nitro_delta["oil"] > base_delta["oil"],
      f"nitrous use raises the mock wear multiplier: {nitro_delta['piston']} vs {base_delta['piston']}")

# A scored tournament round reports nr (nitrous remaining) and is charged nitrous wear.
gnit.ct_key = "333"
check(call(gnit, "ctjt", ctid=1) == '"s",1', "nitrous tournament entry joined")
check(call(gnit, "ctct", k="333", bt="12.5", acid=1).startswith('"s",1'), "nitrous tournament entry run accepted")
call(gnit, "ctrt", caid=5001)
r = call(gnit, "ctst", et="12.55", rt="0.4", ts="101.2", pd="0", vd="0", rd="0", hd="0", bd="0", od="0", fd="0", cd="0", nr="2.5")
check(r.startswith('"s",1') and ncar.extra.get("nitrous") == 2.5 and ncar.extra.get("nitrous_bottle") == 11201,
      f"ctst stores the RaceEngine's reported nitrous remaining (2.5 lb): {r[:80]} {ncar.extra.get('nitrous')}")
w_now = gnit.car_wear_values(ncar)
exp_delta = gnit.race_wear_delta(ncar, 7.5)
check(w_now["piston"] > base_delta["piston"] and abs(w_now["piston"] - round(exp_delta["piston"], 2)) < 0.011,
      f"ctst adds nitrous-scaled wear for the 7.5 lb sprayed: piston {w_now['piston']} vs mock {exp_delta['piston']}")

rx = gnit.repair_xml(ncar)
part_item = re.search(r'<r i="9"[^>]*/>', rx)
check(part_item is not None and 'd="25.00"' in part_item.group(0) and 'p="30"' in part_item.group(0)
      and 'pp="2"' in part_item.group(0),
      f"at 25% remaining the refill item shows d=25, $30 / 2 points for the 7.5 lb missing: {rx}")

# Repair just nitrous with cash: only nitrous is charged, wear stays untouched.
gnit.dev_update({"wear": {k: 0.0 for k in server.WEAR_KEYS}, "car": 1})
money0 = gnit.money
r = call(gnit, "repairparts", acid=1, aepids="9", pt="m")
check(r == '"s",2' and gnit.money == money0 - 30 and ncar.extra.get("nitrous") == 10.0,
      f"cash nitrous refill charges $30 and fills the tank: {r} money {money0} -> {gnit.money}")
check('d="100.00"' in re.search(r'<r i="9"[^>]*/>', gnit.repair_xml(ncar)).group(0)
      and 'p="0"' in re.search(r'<r i="9"[^>]*/>', gnit.repair_xml(ncar)).group(0),
      "refilled tank shows 100% and $0 in the Repair Shop")

# Repair nitrous with points, and combine with a worn part in one cash purchase.
ncar.extra["nitrous"] = 5.5     # 4.5 lb missing -> ceil(18) = $18 -> 1 point
pts0 = gnit.points
r = call(gnit, "repairparts", acid=1, aepids="9", pt="p")
check(r == '"s",1' and gnit.points == pts0 - 1 and ncar.extra.get("nitrous") == 10.0,
      f"points nitrous refill charges 1 point for 4.5 lb: {r} points {pts0} -> {gnit.points}")
ncar.extra["nitrous"] = 2.5     # 7.5 lb missing -> $30
ncar.extra.setdefault("wear", {})["gasket"] = 10.0   # base $350 * 10% = $35
money0 = gnit.money
r = call(gnit, "repairparts", acid=1, aepids="4,9", pt="m")
check(r == '"s",2' and gnit.money == money0 - 65 and ncar.extra.get("nitrous") == 10.0
      and gnit.car_wear_values(ncar)["gasket"] == 0.0,
      f"cash repair charges gasket $35 + nitrous $30 = $65 and resets both: {r} money {money0} -> {gnit.money}")

# Refill helpers: reported remaining never increases stored fuel, missing report/non-installed car is a no-op.
check(gnit.apply_reported_nitrous(ncar, 12.0) == 0.0 and ncar.extra["nitrous"] == 10.0,
      "reported remaining above the stored amount does not add fuel")
ncar.extra["nitrous"] = 6.0
check(gnit.apply_reported_nitrous(ncar, 2.0) == 4.0 and ncar.extra["nitrous"] == 2.0,
      "apply_reported_nitrous lowers stored fuel and returns the used lb")
check(gnit.apply_reported_nitrous(ncar, "") == 0.0 and gnit.apply_reported_nitrous(gnit.cars[0], "bogus") == 0.0,
      "missing or bad nitrous reports leave the tank unchanged")
gno = server.GameState()
check(gno.car_nitrous_state(gno.cars[0])["installed"] is False and gno.apply_reported_nitrous(gno.cars[0], 0.0) == 0.0,
      "a car without nitrous ignores nitrous reports")

# Dev patch: set stored nitrous directly for screen tests.
gnit.dev_update({"nitrous": 4.0, "car": 1})
check(ncar.extra.get("nitrous") == 4.0 and gnit.car_nitrous_state(ncar)["pct"] == 40.0,
      "dev_update nitrous patch sets stored fuel (clamped to tank)")
gno.dev_update({"nitrous": 5.0, "car": 1})
check(gno.cars[0].extra.get("nitrous") is None, "dev_update nitrous patch does nothing on a car without a nitrous system")
# Human Rivals race path: RD field 11 (nR) saves remaining nitrous and adds wear for the fuel sprayed.
gnit.dev_update({"wear": {k: 0.0 for k in server.WEAR_KEYS}, "car": 1})
ncar.extra["nitrous"] = 6.0
rb_n = gnit.sim.player(5001)
sink_n: list[list[tuple[str, object]]] = []
rc_n = rivals.RivalsClient(lambda flds: sink_n.append(list(flds)), lambda *a: None, rivals.RivalsService())
rc_n.bind(gnit.guid, gnit)
race_n = {"guid": "n2o-rd", "phase": "racing", "finished": False, "mode": "heads_up", "bet": 0.0,
          "human_car": ncar.i, "human_uid": gnit.aid, "human_uid_i": 1, "human_dial": -1.0, "bot_dial": -1.0,
          "bot": dict(rb_n), "human_rt": 0.6, "human_et": None, "human_ts": None, "bot_done": False}
rc_n.pending = race_n
rc_n.on_rd(["RD", "12.900", "104.20", "0", "0", "0", "0", "0", "0", "0", "0", "2.50", "0.0",
            "md5", "0", "0", "0", "0", "0", "30", "p", "w", "c"])
rw_n = next((dict(f) for f in sink_n if dict(f).get("ac") == "RW"), {})
check(race_n.get("human_nitrous") == 2.5 and ncar.extra.get("nitrous") == 2.5
      and gnit.car_wear_values(ncar)["piston"] > base_delta["piston"]
      and rw_n.get("d", "").startswith("<result "),
      f"Rivals RD with nitrous 2.5 lb left stores it, applies extra wear and still sends RW: {ncar.extra.get('nitrous')} wear {gnit.car_wear_values(ncar)['piston']}")
rc_n.close_timers()

print(f"test_shops: {len(FAILS)} failure(s)")
sys.exit(1 if FAILS else 0)
