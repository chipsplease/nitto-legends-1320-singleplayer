"""Offline checks for home locations, parking capacity, dealership gating and impound."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))

import server  # noqa: E402


def main() -> None:
    g = server.GameState()

    def call(action: str, **kw: object) -> str:
        params = {k: [str(v)] for k, v in kw.items()}
        return g.handle_http(action, params)

    xml = g.login_xml()
    assert 'lid="100"' in xml
    assert 'lid="100" ln="Toreno"' in xml and 'ln="Diamond Point"' in xml
    assert '<impound id="impound" p="100" pd="25"/>' in xml

    r = call("getlocations")
    assert "<locations>" in r and 'ln="Newburge"' in r

    # One-level-up cash move.
    r = call("movelocation", lid=200, pt="m")
    assert r == '"s",2,"m",24500', r

    # Skipping a level is rejected.
    r = call("movelocation", lid=400, pt="m")
    assert r == '"s",-4', r

    # Cash purchase of a car only sold at Diamond Point (McLaren MP4-12C, id 90)
    # is rejected while living in Newburge (and even from Toreno).
    r = call("buycar", cid=90, pt="m", c="F9A825")
    assert r == '"s",-6', r
    # Points purchases work from any neighborhood (if affordable).
    r = call("buycar", cid=90, pt="p", c="F9A825")
    assert r == '"s",-4', r  # 1200 points > 100

    # Newburge has 3 spaces: 1 existing + 2 purchases, then full.
    # Cash: Volkswagen GTI (id 64) costs $16,000.
    r = call("buycar", cid=64, pt="m", c="1565C0")
    assert r.startswith('"s",2,"b",8500') and 'ci="64"' in r and 'n="Volkswagen GTI"' in r and 'cc="1565C0"' in r, r
    assert g.cars[-1].model == 64 and g.cars[-1].name == "Volkswagen GTI" and g.cars[-1].color == "1565C0"
    # Points: Honda Civic Si (id 37) costs 36 points.
    r = call("buycar", cid=37, pt="p", c="F9A825")
    assert r.startswith('"s",1,"b",64') and 'ci="37"' in r and 'n="Honda Civic Si"' in r, r
    # Garage is full (3 / 3).
    r = call("buycar", cid=13, pt="m", c="E0E0E0")
    assert r == '"s",-5', r

    # Invalid cid and bad payment type.
    assert call("buycar", cid=9999, pt="m") == '"s",0'
    assert call("buycar", cid=13, pt="x") == '"s",-2'

    # Move up with points.
    r = call("movelocation", lid=300, pt="p")
    assert r == '"s",1,"m",34', r

    # Move down to Toreno (1 space) with 3 cars: 2 impounded.
    r = call("movelocation", lid=100, pt="m")
    assert r == '"s",2,"m",8500', r
    assert len(g.cars) == 1 and len(g.impounded) == 2

    r = call("getallimcars")
    assert "<impounded>" in r and 'ii="1"' in r and 'tf="100"' in r, r
    assert 'n="Volkswagen GTI"' in r and 'ci="64"' in r, r

    cid = next(iter(g.impounded))
    r = call("getoutofimpound", acid=cid)
    assert r == '"s",-3', r

    r = call("movelocation", lid=200, pt="p")
    assert r == '"s",1,"m",33', r
    r = call("getoutofimpound", acid=cid)
    assert r == '"s",1,"b",8400', r
    assert len(g.cars) == 2 and len(g.impounded) == 1

    g.money = 0
    r = call("movelocation", lid=300, pt="m")
    assert r == '"s",-3', r
    g.points = 0
    r = call("movelocation", lid=300, pt="p")
    assert r == '"s",-5', r

    for action in ("getremarks", "getuser", "getblackcardprogress"):
        assert '"s",1' in call(action)

    print("ALL OK")


if __name__ == "__main__":
    main()
