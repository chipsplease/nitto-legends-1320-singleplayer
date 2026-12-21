"""Talk to the mock server's local dev control port (127.0.0.1:8765).

Commands:
  state (or show)                    print the in-memory game state
  set money=1000000 points=5000 lid=500 member=false
  addcar 90 [--color F9A825] [--select] [--count 1]
  addpart 5901 [--install] [--car ID] [--color FFFFFF]
  system 2 8702 8602 6102 6202   install a complete owned forced-induction system (or 1 = back to NA with headers)
  crate 5                           add a spare crate engine (parts.json type m product id)
  paint FF1744 [--car ID]            direct body colour patch for tests
  select <car id>                    make a garage car the selected one
  clearcars | clearparts | clearimpound | resethome | resetbalance
  reload                             reload world.json + dealer.json + parts.json + paints.json, keep account state

Every command prints the resulting state (add --json for the raw snapshot).
The port is read from mock/admin.port (written by server.py) or NITTO_ADMIN_PORT.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT_FILE = ROOT / "mock" / "admin.port"


def base_url() -> str:
    port = os.environ.get("NITTO_ADMIN_PORT")
    if not port and PORT_FILE.exists():
        port = PORT_FILE.read_text(encoding="ascii").strip()
    port = port or "8765"
    return f"http://127.0.0.1:{port}"


def request(method: str, path: str, payload: dict | None = None, timeout: float = 4.0) -> dict:
    url = base_url() + path
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = {"ok": False, "error": f"HTTP {exc.code}"}
        raise SystemExit(f"devctl: {body.get('error', body)}")
    except urllib.error.URLError as exc:
        raise SystemExit(
            f"devctl: cannot reach {url} ({exc.reason}). Is the mock server running "
            "with the admin port enabled (it is on by default)?"
        )


def _parse_value(text: str):
    low = text.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    try:
        return int(text)
    except ValueError:
        try:
            return float(text)
        except ValueError:
            return text


def print_state(state: dict) -> None:
    if not state.get("ok", True) and "money" not in state:
        print(json.dumps(state, indent=2))
        return
    print(
        f"home {state['home']} (lid {state['lid']})  money ${state['money']:,}  "
        f"points {state['points']}  member {'yes' if state['member'] else 'no'}  "
        f"parking {len(state['cars'])}/{state['parking_spaces']}"
    )
    if state["cars"]:
        by_car = {e["car"]: e for e in state.get("engines", []) if e.get("car") is not None}
        et_names = {1: "NA", 2: "turbo system", 3: "supercharger system"}
        for car in state["cars"]:
            mark = "  [selected]" if car["sel"] else ""
            eng = by_car.get(car["i"])
            eng_txt = ""
            if eng:
                eng_txt = f"  engine #{eng['aeid']} {eng['name']} ({et_names.get(eng['et'], eng['et'])}"
                if eng["et"] in (2, 3):
                    eng_txt += f", boost {eng['boost'] if eng['boost'] >= 0 else 'default'}"
                eng_txt += ")"
            print(f"  car #{car['i']}  model {car['model']}  {car['name']}  #{car['color']}{mark}{eng_txt}")
        for eng in state.get("engines", []):
            if eng.get("car") is None:
                trade = f", trade-in ${eng['trade_in']:,}" if eng.get("trade_in") else ""
                print(f"  spare engine #{eng['aeid']} {eng['name']} (catalog {eng.get('catalog_id')}{trade})")
    else:
        print("  cars: none")
    for car in state.get("impounded", []):
        print(f"  impounded #{car['i']}  model {car['model']}  {car['name']}  "
              f"days {car['days']}  fee ${car['fee']}")
    for part in state.get("parts", []):
        if part.get("stock"):
            continue
        if part["installed"]:
            where = f"car #{part['car']}" if part.get("engine") is None else f"engine #{part.get('engine')}"
        else:
            where = "spare"
        print(f"  part #{part['ai']}  [{part.get('type', 'c')}] {part['name']}  [cat {part['cat']}]  {where}  trade-in ${part['trade_in']}")
    cat = state.get("catalog", {})
    print(f"catalog: {cat.get('models')} models, {cat.get('categories')} categories, "
          f"{cat.get('entries')} listings")
    pc = state.get("parts_catalog", {})
    if pc:
        print(f"parts catalog: {pc.get('groups')} groups, {pc.get('categories')} categories, "
              f"{pc.get('parts')} parts, {pc.get('paint_colors')} paint colors")
    prof = state.get("profile")
    if prof:
        print(f"selected car engine: {prof['weight']:.0f} lb, {prof['redline']} rpm redline, "
              f"hpi +{prof.get('hpi', 0) * 100:.1f}% ({prof['peak_tq']:.1f} lb-ft stock peak), "
              f"grip {prof['grip']:.3f}, {prof['cyl']} cyl {prof['forced']}, {prof.get('boost_type')} "
              f"boost {prof.get('boost_setting')}/{prof.get('max_boost')} psi, "
              f"flow {prof.get('turbo_flow')} (limit {prof.get('z_limit')}, fuel {prof.get('fuel_limit')}), "
              f"comp {prof.get('compression')}, chip {prof.get('chip')}, "
              f"gears {'/'.join(f'{g:g}' for g in prof.get('gears', []))} FD {prof.get('final'):g} s={prof.get('tire_radius')}")
    dyno = state.get("dyno")
    if dyno and dyno.get("peak_hp") and dyno.get("peak_tq"):
        print(f"predicted dyno (client math): {dyno['peak_hp']['hp']:.2f} HP @ {dyno['peak_hp']['rpm']} RPM, "
              f"{dyno['peak_tq']['tq']:.2f} lb-ft @ {dyno['peak_tq']['rpm']} RPM")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Dev controls for the Nitto mock server")
    ap.add_argument("--json", action="store_true", help="print the raw JSON snapshot")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("state")
    sub.add_parser("show")

    p_set = sub.add_parser("set")
    p_set.add_argument("pairs", nargs="+", help="key=value: money, points, lid, member")

    p_add = sub.add_parser("addcar")
    p_add.add_argument("model", type=int)
    p_add.add_argument("--color")
    p_add.add_argument("--select", action="store_true")
    p_add.add_argument("--count", type=int, default=1)

    p_part = sub.add_parser("addpart")
    p_part.add_argument("part_id", type=int)
    p_part.add_argument("--install", action="store_true", help="install it on the selected / given car right away")
    p_part.add_argument("--car", type=int, default=None)
    p_part.add_argument("--color", default=None)

    p_sys = sub.add_parser("system")
    p_sys.add_argument("et", type=int, choices=[1, 2, 3], help="1 = back to NA (headers), 2 = turbo, 3 = supercharger")
    p_sys.add_argument("parts", type=int, nargs="+", help="catalog part ids already owned as spare parts")
    p_sys.add_argument("--car", type=int, default=None)

    p_crate = sub.add_parser("crate")
    p_crate.add_argument("product_id", type=int, help="crate-engine catalog id (parts.json type m: 2..7)")

    p_paint = sub.add_parser("paint")
    p_paint.add_argument("hex")
    p_paint.add_argument("--car", type=int, default=None)

    p_sel = sub.add_parser("select")
    p_sel.add_argument("car_id", type=int)

    for name in ("clearcars", "clearparts", "clearimpound", "resethome", "resetbalance", "reload"):
        sub.add_parser(name)

    args = ap.parse_args(argv)
    cmd = args.cmd
    if cmd in ("state", "show"):
        state = request("GET", "/state")
    elif cmd == "set":
        payload = {}
        for pair in args.pairs:
            if "=" not in pair:
                raise SystemExit(f"devctl: expected key=value, got {pair!r}")
            k, v = pair.split("=", 1)
            if k not in ("money", "points", "lid", "member"):
                raise SystemExit(f"devctl: unknown setting {k!r} (money, points, lid, member)")
            payload[k] = _parse_value(v)
        state = request("POST", "/state", payload)
    elif cmd == "addcar":
        count = max(1, args.count)
        car_spec = {"model": args.model, "color": args.color, "select": bool(args.select)}
        payload = {"add_cars": [dict(car_spec) for _ in range(count)]}
        state = request("POST", "/state", payload)
    elif cmd == "addpart":
        spec = {"id": args.part_id, "install": bool(args.install or args.car is not None)}
        if args.car is not None:
            spec["car"] = args.car
        if args.color:
            spec["color"] = args.color
        state = request("POST", "/state", {"add_part": spec})
    elif cmd == "system":
        spec = {"et": args.et, "parts": args.parts}
        if args.car is not None:
            spec["car"] = args.car
        state = request("POST", "/state", {"systems": [spec]})
    elif cmd == "crate":
        state = request("POST", "/state", {"add_engine": args.product_id})
    elif cmd == "paint":
        spec = {"color": args.hex}
        if args.car is not None:
            spec["car"] = args.car
        state = request("POST", "/state", {"paint": spec})
    elif cmd == "select":
        state = request("POST", "/state", {"select": args.car_id})
    elif cmd == "clearcars":
        state = request("POST", "/state", {"clear_cars": True})
    elif cmd == "clearparts":
        state = request("POST", "/state", {"clear_parts": True})
    elif cmd == "clearimpound":
        state = request("POST", "/state", {"clear_impound": True})
    elif cmd == "resethome":
        state = request("POST", "/state", {"reset_home": True})
    elif cmd == "resetbalance":
        state = request("POST", "/state", {"reset_balance": True})
    elif cmd == "reload":
        state = request("POST", "/reload", {})
    else:  # pragma: no cover
        raise SystemExit(f"unknown command {cmd}")
    if args.json:
        print(json.dumps(state, indent=2))
    else:
        print_state(state)


if __name__ == "__main__":
    main()
