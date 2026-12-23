"""Offline checks for the town shops (Tires & Wheels, License & Registration, Repair Shop).

Run:  python tools/test_shops.py

Asset-free: builds fresh in-memory GameState instances and calls handle_http directly,
so it never touches work/saves/default or the live stack.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))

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
check(all_parts.count("<p ") == 88 and all('bn="' in n for n in re.findall(r"<p ([^>]*)/>", all_parts)),
      "getallparts still lists all 88 sellable parts and every part has bn/mn attributes")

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

print(f"test_shops: {len(FAILS)} failure(s)")
sys.exit(1 if FAILS else 0)
