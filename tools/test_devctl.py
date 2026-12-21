"""Offline checks for the dev state controls (GameState snapshots / patches / reload)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mock"))

import server  # noqa: E402


def main() -> None:
    g = server.GameState()
    snap = g.snapshot()
    assert snap["lid"] == 100 and snap["money"] == 25000 and snap["points"] == 100
    assert len(snap["cars"]) == 1 and snap["cars"][0]["name"] == "Compact" and snap["cars"][0]["sel"] == 1
    assert snap["parking_spaces"] == 1 and snap["catalog"]["models"] == 151
    assert [l["name"] for l in snap["locations"]][0] == "Toreno"

    ok, res = g.dev_update({"money": 1000000, "points": 5000, "lid": 500, "member": True})
    assert ok and (res["lid"], res["money"], res["points"], res["member"]) == (500, 1000000, 5000, True)
    assert res["home"] == "Diamond Point" and res["parking_spaces"] == 200

    # Clear then add: clear happens before additions.
    ok, res = g.dev_update({"clear_cars": True, "add_cars": [
        {"model": 90, "select": True}, {"model": 75, "color": "1565c0"}, {"model": 90, "color": "bogus"},
    ]})
    assert ok and len(res["cars"]) == 3, res["cars"]
    assert [c["name"] for c in res["cars"]] == ["McLaren MP4-12C", "Dodge Charger R/T (1969)", "McLaren MP4-12C"]
    assert [c["color"] for c in res["cars"]] == ["F9A825", "1565C0", "CFFFFF"]
    assert [c["sel"] for c in res["cars"]] == [1, 0, 0] and res["cars"][0]["i"] == 2

    third_id = res["cars"][2]["i"]
    ok, res = g.dev_update({"select": third_id})
    assert ok and [c["sel"] for c in res["cars"]] == [0, 0, 1]

    ok, res = g.dev_update({"add_car": 9999})
    assert not ok and "unknown model" in res
    ok, res = g.dev_update({"lid": 123})
    assert not ok and "unknown lid" in res
    # Failed patch must not have changed anything else irreversibly.
    assert g.snapshot()["lid"] == 500

    # A known phrase that is also accepted by the old admin flags.
    ok, res = g.dev_update({"clear_impound": True, "reset_home": True, "reset_balance": True})
    assert ok and res["lid"] == 100 and res["money"] == 25000 and res["points"] == 100

    # Hot reload keeps account state and reports the catalog.
    ok, res = g.reload_config()
    assert ok and res["catalog"]["models"] == 151 and res["lid"] == 100 and len(res["cars"]) == 3

    print("DEVCTL OK")


if __name__ == "__main__":
    main()
