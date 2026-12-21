"""Offline checks for the Drivetrain Custom Gear Box (getgearinfo / buygears).

Run:  python nitto1320/tools/test_gears.py
Uses the real mock/server.py; no game client needed.
"""
from __future__ import annotations

import io
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))

import server  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def http(g: server.GameState, action: str, **params: object) -> str:
    return g.handle_http(action, {k: [str(v)] for k, v in params.items()})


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


def err(g: server.GameState, **kw: object) -> str:
    """buygears reply for an expected validation failure -> 's' value as string."""
    vals = dict(g1="3.5", g2="2.0", g3="1.3", g4="1.0", g5="0.8", g6="0", fg="4.2")
    vals.update(kw)
    r = http(g, "buygears", acid=car2.i, pt="m", **vals)
    return prop(r, "s")


# ---------------------------------------------------------------------------
# parts.json / login XML: the shop item and price
# ---------------------------------------------------------------------------
parts = json.loads((ROOT / "mock" / "parts.json").read_text(encoding="utf-8"))
check("gears" in parts and parts["gears"]["cash"] == 125 and parts["gears"]["points"] == 23,
      "parts.json gears price is the $125 / 23 point Custom Gear Box price from the old screenshot")
cat22 = next((c for c in parts["categories"] if int(c["id"]) == 22), None)
check(cat22 is not None and int(cat22["group"]) == 903 and cat22["name"] == "Custom Gear Box",
      "category 22 Custom Gear Box sits under Drivetrain (group 903)")

g = server.GameState()
check(len(g.part_cats) == 54 and 22 in g.part_cats_by_id, "54 part categories including special category 22")
cats_xml = g.part_categories_xml()
check('<cat i="22" pi="903" n="Custom Gear Box"' in cats_xml, "getallcats XML lists Custom Gear Box under Drivetrain")
lx = g.login_xml()
m = lx.find('<gears id="gears"')
check(m >= 0 and lx[m:m + 70].startswith('<gears id="gears" p="125" pp="23">'),
      f"login XML <gears id='gears'> element itself carries p=125 pp=23 (showGearRatio reads firstChild.attributes.p/pp): {lx[m:m + 100]}")
# getallcats replies with a bare d property (no s) consumed by ShopMenu2.
allcats = http(g, "getallcats")
check("Custom Gear Box" in allcats and "s" not in allcats[:6], "getallcats reply carries the Drivetrain Custom Gear Box node")

# ---------------------------------------------------------------------------
# getgearinfo: stock values for the dealer stock set
# ---------------------------------------------------------------------------
tc = g.make_car(13, "111111", select=True)      # model 13 Scion tC, stock 3.538/2.045/1.333/0.972/0.775/0/4.235
car2 = tc
r = http(g, "getgearinfo", acid=tc.i)
check(prop(r, "s") == "1", "getgearinfo replies s=1 for an owned car")
x = ET.fromstring(prop(r, "d"))
node = x[0]
check(x.tag == "gears" and node.tag == "gear", "getgearinfo XML is <gears><gear .../></gears>")
check([float(node.attrib[f"g{i}"]) for i in range(1, 7)] == [3.538, 2.045, 1.333, 0.972, 0.775, 0.0]
      and float(node.attrib["fg"]) == 4.235,
      f"stock Scion tC gear editor is prefilled with stock ratios: {node.attrib}")
check('f="3.538"' in g.engine_xml(tc) and 'l="4.235"' in g.engine_xml(tc), "stock tC engine XML has stock ratios before purchase")

# Unknown / not-owned car -> getGearInfoCB shows Data Not Available.
check(http(g, "getgearinfo", acid=999) == '"s",0', "getgearinfo unknown car replies s=0")
other = g.make_car(1, "C62828")                 # model 1 Acura Integra GSR: 5-speed stock 3.23/1.9/1.269/0.966/0.714, FD 4.4
r2 = ET.fromstring(prop(http(g, "getgearinfo", acid=other.i), "d"))[0]
check([float(r2.attrib[f"g{i}"]) for i in range(1, 6)] == [3.23, 1.9, 1.269, 0.966, 0.714]
      and float(r2.attrib["g6"]) == 0.0 and float(r2.attrib["fg"]) == 4.4,
      "second car's editor shows its own stock gears")

# A 4-speed model only needs its four real ratios (5th/6th stay 0).
four = next((m for m in g.models if sum(1 for v in g.gear_spec(m)["ratios"] if v > 0) == 4), None)
if four:
    fc = g.make_car(int(four["id"]), "111111")
    fs = g.gear_spec(four)["ratios"]
    r4 = http(g, "buygears", acid=fc.i, pt="p", g1=f"{fs[0]:.3f}", g2=f"{fs[1]:.3f}", g3=f"{fs[2]:.3f}",
              g4=f"{fs[3]:.3f}", g5="0", g6="0", fg=f"{g.gear_spec(four)['final']:.3f}")
    check(prop(r4, "s") == "1", f"4-speed car accepts four ratios with 5th/6th left at zero (got {r4})")
    check(http(g, "buygears", acid=fc.i, pt="p", g1=f"{fs[0]:.3f}", g2=f"{fs[1]:.3f}", g3=f"{fs[2]:.3f}",
               g4=f"{fs[3]:.3f}", g5="0.8", g6="0", fg=f"{g.gear_spec(four)['final']:.3f}") == '"s",-1',
          "4-speed car rejects a nonzero 5th gear with -1")

# A 6-speed car shows all six ratios and must supply all six (6th = 0 -> -3).
six = next((m for m in g.models if sum(1 for v in g.gear_spec(m)["ratios"] if v > 0) == 6), None)
if six:
    sc = g.make_car(int(six["id"]), "111111")
    sn = ET.fromstring(prop(http(g, "getgearinfo", acid=sc.i), "d"))[0]
    check(sum(1 for i in range(1, 7) if float(sn.attrib[f"g{i}"]) > 0) == 6, "6-speed car shows six nonzero ratios")
    check(http(g, "buygears", acid=sc.i, pt="m", g1="3.5", g2="2.0", g3="1.3", g4="1.05", g5="0.85",
               g6="0", fg="3.9") == '"s",-3', "6-speed car with 6th = 0 -> -3")
    r6 = http(g, "buygears", acid=sc.i, pt="m", g1="3.5", g2="2.0", g3="1.3", g4="1.05", g5="0.85",
              g6="0.65", fg="3.9")
    check(prop(r6, "s") == "2", f"6-speed car accepts six descending ratios (got {r6})")

# ---------------------------------------------------------------------------
# buygears validation (codes from buyGearsCB in frame_12/DoAction.as)
# ---------------------------------------------------------------------------
good = dict(g1="3.538", g2="2.045", g3="1.333", g4="0.972", g5="0.775", g6="0", fg="4.235")
money0, points0 = g.money, g.points
check(err(g, g1="abc") == "-3", "non-numeric value -> -3 Incomplete Gear Ratios")
check(err(g, g1="2.6", g2="0", g3="1.3", g4="1", g5="0.8", g6="0", fg="4.2") == "-3",
      "zero in an existing gear -> -3 Incomplete Gear Ratios")
check(err(g, fg="0") == "-3", "zero final drive -> -3 Incomplete Gear Ratios")
check(err(g, g1="-3.5") == "-2", "negative gear -> -2 Invalid Gear Value")
check(err(g, fg="-4") == "-2", "negative final drive -> -2 Invalid Gear Value")
check(err(g, g1="10.5") == "-7", "gear above 10 -> -7 Invalid Gear Value")
check(err(g, g6="0.5") == "-1", "setting 6th gear on a 5-speed -> -1 Gears not Available")
check(err(g, g1="2.4", g2="1.9", g3="1.3", g4="1.0", g5="0.8") == "-11", "1st <= 2.50 -> -11")
check(err(g, g1="3.5", g2="1.5", g3="1.3", g4="1.0", g5="0.8") == "-12", "2nd <= 1.60 -> -12")
check(err(g, g1="3.5", g2="2.0", g3="1.1", g4="1.0", g5="0.8") == "-13", "3rd <= 1.20 -> -13")
check(err(g, g1="3.5", g2="2.0", g3="1.3", g4="1.0", g5="0.8", fg="2.4") == "-14", "final drive <= 2.50 -> -14")
check(err(g, g1="3.5", g2="3.6", g3="1.3", g4="1.0", g5="0.8") == "-4", "2nd >= 1st -> -4 Wrong Gear Order")
check(err(g, g1="3.5", g2="2.0", g3="1.3", g4="1.0", g5="1.0") == "-4", "equal adjacent gears -> -4 Wrong Gear Order")
check(g.money == money0 and g.points == points0 and "custom_gears" not in tc.extra,
      "rejected gear purchases never charge money/points or change the car")

# Impounded car -> -8 (car is removed from the garage list while impounded).
imp = g.make_car(47, "111111")
g.impounded[imp.i] = (imp, 0.0)
g.cars.remove(imp)
r = http(g, "buygears", acid=imp.i, pt="m", **good)
check(r == '"s",-8', f"impounded car -> -8 (got {r})")
r = http(g, "buygears", acid=99999, pt="m", **good)
check(r == '"s",-10', f"unknown car -> -10 (got {r})")
g.impounded.clear()

# Insufficient funds -> -5 cash / -6 points, no car change.
poor = server.GameState()
ptc = poor.make_car(13, "111111", select=True)
poor.money, poor.points = 124, 22
r = http(poor, "buygears", acid=ptc.i, pt="m", **good)
check(r == '"s",-5' and poor.money == 124, f"124 cash < 125 -> -5, balance unchanged (got {r})")
r = http(poor, "buygears", acid=ptc.i, pt="p", **good)
check(r == '"s",-6' and poor.points == 22, f"22 points < 23 -> -6, balance unchanged (got {r})")
check("custom_gears" not in ptc.extra, "failed payment leaves stock gears")

# ---------------------------------------------------------------------------
# Successful cash purchase -> s=2, b=money; gear editor and engine XML update
# ---------------------------------------------------------------------------
r = http(g, "buygears", acid=tc.i, pt="m", **good)
check(prop(r, "s") == "2" and prop(r, "b") == str(money0 - 125), f"cash purchase replies s=2, b=new money (got {r})")
check(g.money == money0 - 125 and g.points == points0, "cash purchase deducts $125, points untouched")
saved_xml = prop(http(g, "getgearinfo", acid=tc.i), "d")
check('<gear g1="3.538" g2="2.045" g3="1.333" g4="0.972" g5="0.775" g6="0.000" fg="4.235"/>' in saved_xml,
      "getgearinfo returns the saved gear set")
# Buy a different real set for the tC: the bracket-style single-gear-friendly values are rejected by
# 2nd > 1.60? No: use a valid set and check engine XML + profile reflect it immediately.
newset = dict(g1="3.000", g2="1.900", g3="1.300", g4="1.000", g5="0.800", g6="0", fg="3.900")
if g.money >= 125:
    r = http(g, "buygears", acid=tc.i, pt="m", **newset)
    check(prop(r, "s") == "2", "a second custom gear purchase is allowed (non-reversible overwrite)")
ex = ET.fromstring(g.engine_xml(tc)).attrib
check(ex["f"] == "3" and ex["g"] == "1.9" and ex["h"] == "1.3" and ex["i"] == "1" and ex["j"] == "0.8"
      and ex["k"] == "0" and ex["l"] == "3.9", f"engine XML immediately uses the custom ratios: { {k: ex[k] for k in 'fghijkl'} }")
prof = g.vehicle_profile(tc)
check(prof["gears"] == [3.0, 1.9, 1.3, 1.0, 0.8, 0.0] and prof["final"] == 3.9
      and "custom" in prof["gears_source"].lower(), "vehicle_profile reports the custom set and its source")
check("custom" in g.snapshot()["profile"]["gears_source"].lower(), "dev snapshot profile shows the custom gear source")
snap_car = next(c for c in g.snapshot()["cars"] if c["i"] == tc.i)
check(snap_car["custom_gears"]["final"] == 3.9, "dev snapshot cars expose saved custom gears")
# Practice sends the same engine XML for the custom-geared car.
pr = ET.fromstring(prop(http(g, "practice", acid=tc.i), "d")).attrib
check(pr["f"] == "3" and pr["l"] == "3.9", "practice reply uses the custom gear ratios/final drive")
# Other cars stay stock.
check('f="3.23"' in g.engine_xml(other) and 'l="4.4"' in g.engine_xml(other), "other cars keep their stock gears")

# Points purchase -> s=1, b=new points (and cash untouched).
g2 = server.GameState()
c3 = g2.make_car(13, "111111", select=True)
m0, p0 = g2.money, g2.points
r = http(g2, "buygears", acid=c3.i, pt="p", **good)
check(prop(r, "s") == "1" and prop(r, "b") == str(p0 - 23), f"points purchase replies s=1, b=new points (got {r})")
check(g2.points == p0 - 23 and g2.money == m0, "points purchase deducts 23 points, cash untouched")
check(c3.extra["custom_gears"].get("paid_points") == 23 and "paid_cash" not in c3.extra["custom_gears"],
      "points-purchased gear records its payment")

# ---------------------------------------------------------------------------
# Reload keeps the car's custom set; a new GameState starts stock.
# ---------------------------------------------------------------------------
ok, res = g.reload_config()
check(ok and g.find_car(tc.i) is not None and g.vehicle_profile(tc)["final"] == 3.9,
      "reload_config keeps the saved custom gears on the car")
fresh = server.GameState()
c4 = fresh.make_car(13, "111111", select=True)
check(fresh.vehicle_profile(c4)["final"] == 4.235 and "custom_gears" not in c4.extra,
      "new game state/car still starts with stock gears")
# Parser sanity: gear_info_xml round trips through XML.
gi = ET.fromstring(fresh.gear_info_xml(c4))[0].attrib
check(gi["g1"] == "3.538" and gi["fg"] == "4.235" and gi["g6"] == "0.000", "gear info XML formats three decimals")

if FAILS:
    print(f"GEARS: {len(FAILS)} failure(s)")
    raise SystemExit(1)
print("GEARS OK: Custom Gear Box in Drivetrain, stock ratios prefilled, $125 / 23 pt buygears validation and custom gears in engine XML")
