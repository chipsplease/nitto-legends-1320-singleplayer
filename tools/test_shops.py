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

print(f"test_shops: {len(FAILS)} failure(s)")
sys.exit(1 if FAILS else 0)
