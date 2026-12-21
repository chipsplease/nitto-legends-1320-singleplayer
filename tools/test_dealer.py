"""Offline checks for the dealership catalog (mock/dealer.json) and its XML replies.

Run: python nitto1320/tools/test_dealer.py
Optional: pass --cache <path to the client's cache/car folder> to also confirm
that every catalog model has its logo (unless documented missing), body packages and front wheels.

Covers the original showroom layout (Milestone 11-12): OE Cars -> manufacturer leaves,
Premium Cars, Trophy Cars, the 151-model catalog after the hill-climb additions, the
members-only / Game Cash N/A fields and purchase gating.
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))

import server  # noqa: E402

LOCS = (100, 200, 300, 400, 500)
SCREENSHOT_BRANDS = ["Acura", "Infiniti", "Mitsubishi", "Ford", "Chevrolet", "Honda", "Dodge",
                     "Scion", "Toyota", "Mazda", "Nissan", "Pontiac", "Volkswagen"]
LATER_BRANDS = ["Buick", "McLaren", "Subaru", "Hyundai", "Plymouth"]   # 18 OE makes fit the old menu panel
PREMIUM_IDS = [17, 19, 26, 29, 30, 42, 86, 94, 104, 116, 117, 118, 119, 120, 121, 123, 126, 129, 133, 134, 135,
               136, 138, 140, 146, 147, 148, 150, 153, 155, 156, 158, 159, 160, 161, 162, 163]
TROPHY_IDS = [20, 70, 71, 98, 111, 112]
NO_LOGO_IDS = {78, 140, 148, 163}          # repo Nev-l/nitto-legends-cache has no logo file for these


def main() -> None:
    cache = None
    if "--cache" in sys.argv:
        cache = Path(sys.argv[sys.argv.index("--cache") + 1])

    g = server.GameState()
    cats = g.categories
    models = g.models
    assert len(models) == 151, f"expected 151 catalog models, got {len(models)}"
    assert len(cats) == 21, f"expected 21 categories (3 roots + 18 makes), got {len(cats)}"
    cat_by_id = {int(c["id"]): c for c in cats}
    assert len(cat_by_id) == len(cats), "duplicate category id"
    by_id = {int(m["id"]): m for m in models}
    assert len(by_id) == len(models), "duplicate model id"

    # --- Category tree: original screen roots, OE Cars -> manufacturers ------------
    roots = [c for c in cats if int(c.get("parent", 0)) == 0]
    assert [c["name"] for c in roots] == ["OE Cars", "Premium Cars", "Trophy Cars"], roots
    assert [int(c["id"]) for c in roots] == [1, 2, 3]
    oe, premium, trophy = roots
    assert oe["leaf"] is False and premium["leaf"] is True and trophy["leaf"] is True
    brand_leaves = [c for c in cats if int(c.get("parent", 0)) == 1 and int(c["id"]) != 1]
    assert all(c["leaf"] is True for c in brand_leaves)
    assert [c["name"] for c in brand_leaves] == SCREENSHOT_BRANDS + LATER_BRANDS, [c["name"] for c in brand_leaves]
    assert len(brand_leaves) == 18
    leaf_ids = {int(c["id"]) for c in cats if c["leaf"] is True}

    # Class membership and the new manufacturers.
    assert sorted(int(m["id"]) for m in models if m["dealer_class"] == "Premium") == PREMIUM_IDS
    assert sorted(int(m["id"]) for m in models if m["dealer_class"] == "Trophy") == TROPHY_IDS
    leaf_by_name = {c["name"]: int(c["id"]) for c in brand_leaves}
    for mid, make in ((128, "Hyundai"), (137, "Hyundai"), (79, "Plymouth"), (80, "Plymouth")):
        assert by_id[mid]["make"] == make and int(by_id[mid]["cat"]) == leaf_by_name[make] and by_id[mid]["dealer_class"] == "OE"
    # single-car exotic makes stay points-only in Premium Cars so the OE list fits 18 rows
    for mid, make in ((118, "Saleen"), (140, "BMW"), (163, "Ferrari")):
        m = by_id[mid]
        assert m["make"] == make and m["dealer_class"] == "Premium" and int(m["cat"]) == 2 and int(m["cash"]) == -1 and m.get("class_basis")

    # Every model sits in a leaf; brand matches an OE manufacturer leaf.
    for m in models:
        mid = int(m["id"])
        assert int(m["cat"]) in leaf_ids, (mid, "not in a leaf category", m["cat"])
        assert m["dealer_class"] in ("OE", "Premium", "Trophy")
        assert isinstance(m["eo"], str) and m["eo"] in ("Front", "Mid", "Rear")
        assert int(m["mo"]) in (0, 1)
        if m["dealer_class"] == "OE":
            brand = next(c for c in brand_leaves if int(c["id"]) == int(m["cat"]))
            assert brand["name"] == m["make"], (mid, "make/category mismatch", brand["name"], m["make"])
            assert int(m["points"]) > 0, (mid, "OE points price")
            if int(m["mo"]) == 1:
                assert int(m["cash"]) == -1, (mid, "members-only cars show Game Cash N/A")
            else:
                assert int(m["cash"]) > 0, (mid, "OE cash price")
        else:
            assert int(m["cat"]) == (2 if m["dealer_class"] == "Premium" else 3), (mid, "class/cat mismatch")
            assert int(m["cash"]) == -1 and int(m["points"]) > 0, (mid, "special cars are points only")
            assert m.get("class_basis"), (mid, "special class needs a class_basis")
        assert 14 <= int(m["wheel"]) <= 20, (mid, "wheel size")
        assert len(m["swatches"]) >= 1
        for s in m["swatches"]:
            assert len(s) == 6 and all(ch in "0123456789ABCDEF" for ch in s), (mid, s)
        for loc in m["locs"]:
            assert int(loc) in LOCS, (mid, loc)
        assert "'" not in m["name"], (mid, "apostrophe would break the mock's single-quoted XML attributes")
        assert m["gears"]["ratios"] and len(m["gears"]["ratios"]) == 6 and m["gears"]["final"] > 0
        if cache is not None:
            if mid not in NO_LOGO_IDS:
                assert (cache / f"logo_{mid}.swf").exists(), (mid, "logo missing")
            assert (cache / "packages" / f"{mid}f" / "body.swf").exists(), (mid, "front package missing")
            assert (cache / "packages" / f"{mid}b" / "body.swf").exists(), (mid, "back package missing")
            assert (cache / "wheel" / f"wheelFF_{mid}.swf").exists(), (mid, "front wheel missing")
            assert (cache / "wheel" / f"wheelFR_{mid}.swf").exists(), (mid, "rear wheel missing")

    # Every leaf (including Trophy Cars now) is stocked; each dealership offers several models.
    used = {int(m["cat"]) for m in models}
    assert used == leaf_ids, ("unused leaves", leaf_ids - used)
    # The old client's ShopMenu has no scrolling: a leaf may list at most 18 rows at one dealership.
    from collections import Counter
    per_leaf_loc = Counter((int(m["cat"]), int(loc)) for m in models for loc in m["locs"])
    assert max(per_leaf_loc.values()) <= 18, [(k, v) for k, v in per_leaf_loc.items() if v > 18]
    for loc in LOCS:
        n = sum(1 for m in models if loc in [int(v) for v in m["locs"]])
        assert n >= 20, (loc, "only", n, "models")

    # Confirmed screenshot facts: Diamond Point Dealership, OE Cars > Nissan > GT-R.
    # id 40 is the only R35-bodied GT-R in the caches (its art is the TireBuyer Showdown livery), so it carries the
    # old screenshot's 'Nissan GT-R' catalogue entry; id 125 turned out to be an R34 Skyline and is listed as such.
    nissan = next(c for c in brand_leaves if c["name"] == "Nissan")
    gtr = by_id[40]
    assert gtr["name"] == "Nissan GT-R" and int(gtr["cat"]) == int(nissan["id"]) and gtr["make"] == "Nissan"
    assert gtr["dealer_class"] == "OE" and "Showdown livery" in gtr["basis"]
    assert (int(gtr["mo"]), int(gtr["cash"]), int(gtr["points"])) == (1, -1, 2000)
    assert gtr["locs"] == [500] and int(gtr["year"]) == 2009
    assert (gtr["eo"], gtr["drive"], int(gtr["seats"]), gtr["body"]) == ("Front", "AWD", 4, "Coupe")
    assert (gtr["et"], gtr["tt"], int(gtr["sw"]), float(gtr["st"])) == ("VR38DETT", "6 speed dual clutch", 3836, 3.5)
    assert sum(1 for m in models if int(m["mo"]) == 1) == 1, "only the R35 GT-R entry is marked members-only"
    r34 = by_id[125]
    assert r34["name"] == "Nissan Skyline GT-R R34" and r34["dealer_class"] == "OE" and int(r34["cat"]) == int(nissan["id"])
    assert (int(r34["mo"]), int(r34["cash"]), int(r34["points"])) == (0, 62000, 115) and r34["locs"] == [300, 400, 500]
    assert "et" not in r34 and r34["gears"]["thread_label"] == "Nissan R34 GT-R"
    # Premium Cars: NSX Race Edition 29 (screenshot) and Bergenholtz Mazda 6 19 (old Vista Heights screenshot).
    nsx_re = by_id[29]
    assert nsx_re["name"] == "Acura NSX Race Edition" and int(nsx_re["cat"]) == 2 and int(nsx_re["cash"]) == -1
    bmz = by_id[19]
    assert (bmz["name"], int(bmz["cat"]), bmz["dealer_class"], int(bmz["cash"]), int(bmz["points"])) == (
        "Bergenholtz Mazda 6", 2, "Premium", -1, 2500)
    assert bmz["locs"] == [400] and int(bmz["year"]) == 2003 and bmz["swatches"] == ["FFFFFF"]
    assert (bmz["eo"], bmz["drive"], int(bmz["seats"]), bmz["body"], bmz["et"], bmz["tt"], int(bmz["sw"]), float(bmz["st"])) == (
        "Front", "FWD", 4, "Sedan", "MZR", "5 speed manual", 2345, 1.3)
    # No-logo cars are documented (78 locally, 140/148/163 from the GitHub cache); names use no apostrophes.
    assert {int(m["id"]) for m in models if m.get("logo_missing")} == NO_LOGO_IDS

    # --- getcarcategories XML -----------------------------------------------------
    r = g.handle_http("getcarcategories", {})
    assert r.startswith('"s",1,"d",\'<dealerCategories>'), r[:80]
    cat_xml = r.split('"d",\'', 1)[1].rsplit("'", 1)[0]
    root = ET.fromstring(cat_xml)
    parsed = root.findall("cat")
    assert len(parsed) == len(cats)
    for node, c in zip(parsed, cats):
        parent = int(c.get("parent", 0))
        assert node.attrib["i"] == str(int(c["id"]))
        assert node.attrib["pi"] == str(parent)
        assert node.attrib["n"] == c["name"]
        assert node.attrib["c"] == ("0" if c["leaf"] else "1")
        assert node.attrib["cl"] == c["color"]

    # --- viewshowroom XML: one <car> per (model, dealership) -----------------------
    r = g.handle_http("viewshowroom", {})
    assert r.startswith('"s",1,"d",\'<dealerCars>'), r[:80]
    cars_xml = r.split('"d",\'', 1)[1].rsplit("'", 1)[0]
    root = ET.fromstring(cars_xml)
    nodes = root.findall("car")
    expected = sum(len(m["locs"]) for m in models)
    assert len(nodes) == expected, (len(nodes), expected)
    seen = {}
    for node in nodes:
        a = node.attrib
        for key in ("i", "pi", "l", "n", "p", "pp", "g", "y", "mo", "eo", "dt", "np", "ct", "et", "tt",
                    "sw", "st", "cbl", "cb", "po", "poc", "rh", "ws", "wid", "ts", "led"):
            assert key in a, (a.get("i"), "missing", key)
        mid = int(a["i"])
        m = by_id[mid]
        assert a["n"] == m["name"] and a["pi"] == str(m["cat"]) and a["l"] in [str(v) for v in m["locs"]]
        assert a["p"] == str(m["cash"]) and a["pp"] == str(m["points"])
        assert a["mo"] == str(m.get("mo", 0))
        assert a["eo"] == m["eo"]
        assert a["dt"] == m["drive"] and a["np"] == str(m["seats"]) and a["ct"] == m["body"]
        assert a["et"] == m.get("et", m.get("disp")) and a["tt"] == m.get("tt", m.get("trans"))
        assert a["sw"] == str(m.get("sw", m.get("weight"))) and float(a["st"]) == float(m.get("st", m.get("zero60")))
        assert a["cbl"] == "0" and a["po"] == "0"
        assert a["wid"] == a["i"]
        sw = [c.attrib["cd"] for c in node.findall("swatch")]
        assert sw == m["swatches"], (mid, sw)
        seen[(int(a["l"]), int(a["pi"]), mid)] = True
    for loc in LOCS:
        per_loc = [m for m in models if loc in [int(v) for v in m["locs"]]]
        assert len(per_loc) >= 20
        for m in per_loc:
            assert (loc, int(m["cat"]), int(m["id"])) in seen
    # GT-R node at Diamond Point carries the old screenshot fields.
    gtr_nodes = [n for n in nodes if n.attrib["i"] == "40"]
    assert len(gtr_nodes) == 1 and gtr_nodes[0].attrib["l"] == "500"
    ga = gtr_nodes[0].attrib
    assert (ga["p"], ga["pp"], ga["mo"]) == ("-1", "2000", "1")
    assert (ga["eo"], ga["dt"], ga["np"], ga["ct"], ga["et"], ga["tt"], ga["sw"], ga["st"]) == (
        "Front", "AWD", "4", "Coupe", "VR38DETT", "6 speed dual clutch", "3836", "3.50")
    # Bergenholtz Mazda 6 node: Vista Heights, Premium leaf, white swatch, screenshot specs.
    bz_nodes = [n for n in nodes if n.attrib["i"] == "19"]
    assert len(bz_nodes) == 1 and bz_nodes[0].attrib["pi"] == "2" and bz_nodes[0].attrib["l"] == "400"
    ba = bz_nodes[0].attrib
    assert (ba["p"], ba["pp"], ba["eo"], ba["dt"], ba["np"], ba["ct"], ba["et"], ba["tt"], ba["sw"], ba["st"]) == (
        "-1", "2500", "Front", "FWD", "4", "Sedan", "MZR", "5 speed manual", "2345", "1.30")
    # NSX Race Edition appears only under Premium Cars (pi=2) at Vista Heights.
    nsx_nodes = [n for n in nodes if n.attrib["i"] == "29"]
    assert len(nsx_nodes) == 1 and nsx_nodes[0].attrib["pi"] == "2" and nsx_nodes[0].attrib["l"] == "400"
    assert nsx_nodes[0].attrib["p"] == "-1" and int(nsx_nodes[0].attrib["pp"]) > 0

    # --- buycar: cash, points, members-only and N/A gating ------------------------
    g2 = server.GameState()
    assert g2.handle_http("movelocation", {"lid": ["200"], "pt": ["m"]}) == '"s",2,"m",24500'
    r = g2.handle_http("buycar", {"cid": ["13"], "pt": ["m"], "c": ["c62828"]})
    assert r.startswith('"s",2,"b",18000'), r[:60]
    assert 'ci="13"' in r and 'n="Scion tC"' in r and 'cc="C62828"' in r and 'c="C62828"' in r, r
    car = g2.cars[-1]
    assert (car.model, car.name, car.color) == (13, "Scion tC", "C62828")
    r = g2.handle_http("buycar", {"cid": ["13"], "pt": ["m"], "c": ["nope"]})
    assert 'cc="CFFFFF"' in r, r
    assert g2.handle_http("buycar", {"cid": ["9999"], "pt": ["m"]}) == '"s",0'
    assert g2.handle_http("buycar", {"cid": ["13"], "pt": ["z"]}) == '"s",-2'
    # A newly added local hidden car can be bought with cash (Scion xB, id 22, at Newburge, $12,500).
    g2.lid = 300        # Creekside has 7 spaces; the two earlier purchases filled Newburge's 3
    g2.money = 50000
    r = g2.handle_http("buycar", {"cid": ["22"], "pt": ["m"], "c": ["1565C0"]})
    assert r.startswith('"s",2,"b",37500'), r[:60]
    assert 'ci="22"' in r and 'n="Scion xB"' in r, r

    # Members-only GT-R (40): non-members are refused with -1 before any balance check.
    gm = server.GameState()
    gm.money, gm.points, gm.lid = 0, 0, 500
    gm.member = False
    assert 'mb="0"' in gm.login_xml()
    assert gm.handle_http("buycar", {"cid": ["40"], "pt": ["p"], "c": ["E0E0E0"]}) == '"s",-1'
    assert gm.handle_http("buycar", {"cid": ["40"], "pt": ["m"], "c": ["E0E0E0"]}) == '"s",-1'
    gm.member = True
    gm.money, gm.points = 1_000_000, 5000
    assert 'mb="1"' in gm.login_xml()
    assert gm.handle_http("buycar", {"cid": ["40"], "pt": ["m"], "c": ["E0E0E0"]}) == '"s",0'
    n_before = len(gm.cars)
    r = gm.handle_http("buycar", {"cid": ["40"], "pt": ["p"], "c": ["E0E0E0"]})
    assert r.startswith('"s",1,"b",3000'), r[:80]
    assert len(gm.cars) == n_before + 1 and gm.cars[-1].model == 40
    # Premium Cars (and Trophy Cars) are points-only for everyone.
    gp = server.GameState()
    gp.money, gp.points, gp.lid = 1_000_000, 5000, 400
    gp.member = False
    assert gp.handle_http("buycar", {"cid": ["29"], "pt": ["m"], "c": ["E0E0E0"]}) == '"s",0'
    r = gp.handle_http("buycar", {"cid": ["29"], "pt": ["p"], "c": ["E0E0E0"]})
    assert r.startswith(f'"s",1,"b",{5000 - int(by_id[29]["points"])}'), r[:80]
    assert gp.cars[-1].model == 29
    assert gp.handle_http("buycar", {"cid": ["19"], "pt": ["m"], "c": ["FFFFFF"]}) == '"s",0'
    gp.points = 5000
    r = gp.handle_http("buycar", {"cid": ["19"], "pt": ["p"], "c": ["FFFFFF"]})
    assert r.startswith('"s",1,"b",2500'), r[:80]
    assert gp.cars[-1].model == 19
    assert server.GameState().member is False

    print(f"DEALER OK: {len(models)} models (OE {sum(1 for m in models if m['dealer_class'] == 'OE')}, "
          f"Premium {len(PREMIUM_IDS)}, Trophy {len(TROPHY_IDS)}), {len(cats)} categories ({len(brand_leaves)} makes + 2 leaves + OE root), "
          f"{len(nodes)} showroom entries; members-only/N-A gating verified")


if __name__ == "__main__":
    main()
