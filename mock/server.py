"""Mock Nitto 1320 Legends game backend (HTTP + SMUS/Multiuser socket).

This process is for the game protocol only. Simulated computer racers, their cars,
stats, opponent traces, tournament configs and match scoring live in the separate
player-simulation server (nitto1320/sim/playersim.py, default http://127.0.0.1:8766).
Tournament actions here relay data to/from that service, build the client's XML and
apply real-account payouts. `GameState()` uses an in-process embedded adapter only for
offline library/tests; the service switches to HTTP via `--sim-url`.

Run both via `python nitto1320/tools/devrun.py start ...`, or manually:
    python nitto1320/sim/playersim.py --port 8766
    python nitto1320/mock/server.py --sim-url http://127.0.0.1:8766

Listens on 0.0.0.0:80 (HTTP game API) and 0.0.0.0:3724 (Multiuser socket).
For local testing without admin rights, launch the game and run
    python nitto1320/tools/patch_mem.py
to rewrite the two dead hostnames in the running process to loopback
hostnames of the same length (xxxx.127.0.0.1.nip.io).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.server
import io
import json
import math
import os
import random
import re
import shutil
import socket
import socketserver
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import crypto  # noqa: E402
import leaderboard as leaderboard_mod  # noqa: E402
import teamxml  # noqa: E402
import viewer as viewer_mod  # noqa: E402
import rivals as rivals_mod  # noqa: E402
_SIM_DIR = HERE.parent / "sim"
if str(_SIM_DIR) not in sys.path:
    sys.path.insert(0, str(_SIM_DIR))
import garage as garage_mod  # noqa: E402
import nitrous as nitrous_mod  # noqa: E402
import plates as plates_mod  # noqa: E402
import streetcred  # noqa: E402
import teams as simteams_mod  # noqa: E402
import usedcars as usedcars_mod  # noqa: E402

LOG_PATH = HERE / "server.log"
LOG_LOCK = threading.Lock()
RIVALS_SERVICE = rivals_mod.RivalsService()
# Milestone 31: team socket commands from the client (Lscr-104 TEAM* functions).
TEAM_SOCKET_COMMANDS = frozenset({"TC", "TDP", "TW", "TDB", "TQ", "TAT", "TK", "TCR", "TUB", "TL"})
SAVE_VERSION = 1
SAVE_PATH: Path | None = None        # set by main() when --save is passed (devrun enables it)
_SAVE_LOCK = threading.Lock()


def log(*parts: Any) -> None:
    msg = " ".join(str(p) for p in parts)
    line = time.strftime("%H:%M:%S") + " " + msg
    with LOG_LOCK:
        print(line, flush=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


# ---------------------------------------------------------------------------
# Lingo propList helpers
# ---------------------------------------------------------------------------

class Raw:
    """Emit a literal expression (e.g. a JS/Lingo array) instead of a quoted string."""

    def __init__(self, text: str) -> None:
        self.text = text


def lingo_value(v: Any) -> str:
    if isinstance(v, Raw):
        return v.text
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if v is None:
        return '""'
    s = str(v)
    # Lingo accepts single- or double-quoted string literals. Use single quotes
    # when possible so XML attributes inside a propList value can use normal
    # double quotes without any escape processing.
    if "'" not in s:
        return "'" + s + "'"
    s = s.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "").replace("\n", " ")
    return '"' + s + '"'


def make_proplist(fields: list[tuple[str, Any]]) -> str:
    # The client evaluates "propList(" + response + ")". Lingo's propList()
    # function takes alternating property-name and value arguments.
    return ",".join(f'"{k}",{lingo_value(v)}' for k, v in fields)


# ---------------------------------------------------------------------------
# World config (home locations, impound fees)
# ---------------------------------------------------------------------------

WORLD_PATH = HERE / "world.json"

DEFAULT_WORLD: dict[str, Any] = {
    "locations": [
        {"lid": 100, "name": "Toreno", "move_fee_cash": 0, "move_fee_points": 0, "weekly_rent": 0, "parking_spaces": 1},
        {"lid": 200, "name": "Newburge", "move_fee_cash": 500, "move_fee_points": 1, "weekly_rent": 50, "parking_spaces": 3},
        {"lid": 300, "name": "Creekside", "move_fee_cash": 15000, "move_fee_points": 30, "weekly_rent": 500, "parking_spaces": 7},
        {"lid": 400, "name": "Vista Heights", "move_fee_cash": 50000, "move_fee_points": 100, "weekly_rent": 2000, "parking_spaces": 15},
        {"lid": 500, "name": "Diamond Point", "move_fee_cash": 500000, "move_fee_points": 1000, "weekly_rent": 10000, "parking_spaces": 100},
    ],
    "impound": {"release_fee": 100, "daily_fee": 25},
}


def load_world() -> dict[str, Any]:
    if WORLD_PATH.exists():
        with WORLD_PATH.open("r", encoding="utf-8") as f:
            return json.load(f)
    return DEFAULT_WORLD


DEALER_PATH = HERE / "dealer.json"

# Fallback if dealer.json is missing. The full editable catalog lives in
# dealer.json: categories plus one entry per model with the dealership
# locations (locs) that sell it.
DEFAULT_DEALER: dict[str, Any] = {
    "categories": [
        {"id": 1, "name": "Compacts", "color": "4FC3F7"},
    ],
    "models": [
        {
            "id": 13, "name": "Scion tC", "cat": 1, "locs": [100], "cash": 6500, "points": 12,
            "grade": "Class D", "year": 2007, "engine": "2.4L I4", "disp": "2.4L", "drive": "FWD",
            "seats": 4, "body": "Coupe", "trans": "5-speed", "weight": 3060, "zero60": 7.8,
            "wheel": 17, "ride": 4, "tire": 0, "swatches": ["E0E0E0", "C62828", "1565C0", "111111"],
        },
    ],
}


def load_dealer() -> dict[str, Any]:
    if DEALER_PATH.exists():
        with DEALER_PATH.open("r", encoding="utf-8") as f:
            return json.load(f)
    return DEFAULT_DEALER


PARTS_PATH = HERE / "parts.json"
PAINTS_PATH = HERE / "paints.json"

# New-account setup (in-game Create an Account): starter car list, start balances, name/password limits.
NEWPLAYER_PATH = HERE / "newplayer.json"
DEFAULT_NEWPLAYER: dict[str, Any] = {
    "starter_models": [13, 1, 47],
    "starter_wheels": {"13": 1402, "1": 1401, "47": 1401},
    "start_money": 0, "start_points": 0, "start_lid": 100, "start_sc": 0,
    "name_min": 3, "name_max": 20, "password_min": 6, "password_max": 20,
}


def load_newplayer() -> dict[str, Any]:
    if NEWPLAYER_PATH.exists():
        with NEWPLAYER_PATH.open("r", encoding="utf-8") as f:
            return json.load(f)
    return DEFAULT_NEWPLAYER


# The client's Create an Account dialog (dialogCreateAccountContent frame 9) loads
# "<mainURL>newuserform.swf". The original Step 2 form is not in the all-versions ZIP; the Nev-l
# cache supplies an older original form (with a tampered splash and car photo) that
# tools/build_newuserform.py adapts for 1.003 (art/layout kept, hack text and added car photo
# removed, scripts wired to the mock's createaccount action). Served from the same HTTP port.
NEWUSERFORM_PATH = HERE / "newuserform.swf"


def load_parts() -> dict[str, Any]:
    with PARTS_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_paints() -> dict[str, Any]:
    with PAINTS_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


# License & Registration plate style catalogue (stock plates.swf styles 1-12). The ids and
# regions come from the client artwork; the prices and town assignment are mock placeholders.
PLATES_PATH = HERE / "plates.json"
DEFAULT_PLATES: dict[str, Any] = {
    "styles": [
        {"i": 1, "c": "usa", "d": "Toreno", "ml": 100, "m": 100, "p": 1, "ms": 0, "mc": 0, "vm": 250, "vp": 3, "fmt": "usa"},
    ]
}
PLATE_FMTS = ("usa", "japan", "euro8", "euro9", "euro10")
# Plate styles that carry a neighbourhood name (the town license plate handed out with new cars).
LOCATION_PLATE_STYLE = plates_mod.LOCATION_PLATE_STYLE


def load_plates() -> dict[str, Any]:
    if PLATES_PATH.exists():
        with PLATES_PATH.open("r", encoding="utf-8") as f:
            return json.load(f)
    return DEFAULT_PLATES


# --- Repair Shop and wear (Milestone 40, mock rules) -------------------------------------
# Every car keeps its wear in car.extra["wear"] as percentages 0..100. Engine parts use the
# same units the stock RaceEngine reports (pd/vd/rd/hd/bd) and puts in the engine XML
# (aj piston, ak rod, al valve, am gasket, an block); fluids/oil filter/coolant map to
# ap / av / ax. A part is fully broken at 100 (pistons/rods: 100 = all cylinders broken).
WEAR_KEYS = ("piston", "rod", "valve", "gasket", "block", "oil", "oil_filter", "coolant")
# Mock per-race wear at zero stress (percent): a stock naturally aspirated pass.
WEAR_RACE_BASE = {
    "piston": 0.60, "rod": 0.40, "valve": 0.35, "gasket": 0.45, "block": 0.30,
    "oil": 1.60, "oil_filter": 1.20, "coolant": 1.00,
}
# Repair Shop catalogue: (item id sent back as aepids, wear key, client ci, label, cash price at 100% wear)
REPAIR_ITEMS = (
    (1, "piston", 44, "Pistons", 600),
    (2, "rod", 135, "Connecting Rods", 800),
    (3, "valve", 45, "Valves", 500),
    (4, "gasket", 136, "Head Gasket", 350),
    (5, "block", 39, "Engine Block", 1100),
    (6, "oil", 165, "Oil Flush", 120),
    (7, "oil_filter", 168, "Oil Filter", 60),
    (8, "coolant", 169, "Coolant", 90),
)
REPAIR_BY_KEY = {key: (rid, ci, label, base) for rid, key, ci, label, base in REPAIR_ITEMS}
REPAIR_BY_ID = {rid: (key, ci, label, base) for rid, key, ci, label, base in REPAIR_ITEMS}


def render_tournament_key_png(code: str) -> bytes:
    """Small PNG shown inside the Enter Tournament dialog's codeContainer clip.

    The original generateTournamentKey.aspx output is not in the archive; this rebuilt helper image
    just displays the racer number the mock issued for the account.
    """
    from PIL import Image, ImageDraw, ImageFont

    width, height = 148, 38
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = None
    for name in ("arialbd.ttf", "impact.ttf", "arial.ttf"):
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/" + name, 28)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()
    box = draw.textbbox((0, 0), code, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    x = (width - tw) // 2 - box[0]
    y = (height - th) // 2 - box[1]
    draw.text((x, y), code, font=font, fill=(255, 221, 51, 255), stroke_width=2, stroke_fill=(0, 0, 0, 255))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def xml_escape(text: Any) -> str:
    s = str(text)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def norm_hex(text: Any) -> str:
    s = str(text or "").strip().upper().lstrip("#")
    if len(s) == 6 and all(ch in "0123456789ABCDEF" for ch in s):
        return s
    return ""


def parse_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def parse_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Game state / fixtures
# ---------------------------------------------------------------------------

@dataclass
class Car:
    i: int
    sel: int = 0
    model: int = 1          # client cache car id -> <ci> attribute (body art)
    name: str = "Compact"   # <n> attribute
    color: str = "CFFFFF"   # <c>, <c2>, <cc> attributes
    ae: int = 0             # account engine id installed in this car (<ae> attribute)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class OwnedPart:
    """One bought part instance (account part id 'ai' is what the client sends back)."""
    ai: int
    part_id: int
    ptype: str = "c"        # "c" car part, "e" engine-internal part (catalog <t>)
    installed: bool = False
    car_id: int | None = None      # car parts: car the part is installed on
    color: str = "0"        # "0" = default/unpainted, otherwise 6-digit hex from the paint shop
    engine_id: int | None = None   # engine-internal parts: account engine id the part is installed on


@dataclass
class Engine:
    """One account engine: fitted to a garage car (car_id set) or spare in the garage (car_id None)."""
    aeid: int
    car_id: int | None
    et: int = 1             # 1 = naturally aspirated, 2 = turbo system, 3 = supercharger system
    ei: int = 2             # engine image: cache/parts/m<ei>.swf (mock uses 2..7)
    name: str = "2.0L I4"
    boost: int = -1         # saved boost-controller setting (engine XML <e>); -1 = not set, mock default applies
    chip: int = 0           # saved engine-management A/F trim (engine XML <ad>)
    shift_rpm: int = 0      # saved shift-light RPM (engine XML <sl>), 0 = default
    spec: dict[str, Any] = field(default_factory=dict)   # engine numbers: engine_text, disp, cyl, forced, peak_tq, peak_rpm, redline
    catalog_id: int | None = None   # crate-engine product id (parts.json type "m"); None for factory engines


class PlayerSimUnavailable(RuntimeError):
    """The separate player-simulation server could not be reached or rejected a request."""


def _import_playersim():
    sim_dir = str(HERE.parent / "sim")
    if sim_dir not in sys.path:
        sys.path.insert(0, sim_dir)
    import playersim  # noqa: PLC0415
    return playersim


class EmbeddedPlayerSim:
    """In-process adapter for offline tests/library use. The running mock uses HTTP."""

    def __init__(self, config_path: str | Path | None = None, dealer_path: str | Path | None = None) -> None:
        playersim = _import_playersim()
        self._sim = playersim.PlayerSim(config_path=config_path, dealer_path=dealer_path)
        self.service_label = "embedded"

    def players(self) -> list[dict[str, Any]]:
        return self._sim.players()

    def player(self, racer_id: int) -> dict[str, Any] | None:
        return self._sim.player(racer_id)

    def player_by_car(self, car_id: int) -> dict[str, Any] | None:
        return self._sim.player_by_car(car_id)

    def rivals_players(self) -> list[dict[str, Any]]:
        return self._sim.rivals_players()

    def tournaments(self) -> dict[int, dict[str, Any]]:
        return self._sim.tournaments_map()

    def tournament(self, ctid: int) -> dict[str, Any] | None:
        return self._sim.tournament(ctid)

    def ct_racer(self, ctid: int, racer_id: int) -> dict[str, Any] | None:
        return self._sim.ct_racer(ctid, racer_id)

    def match(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._sim.match(payload)

    def reload(self) -> dict[str, Any]:
        return self._sim.reload()

    def bot_race(self, after: int | None = None) -> dict[str, Any]:
        return self._sim.bot_race_event(after)

    def hold_bot_races(self, token: str, seconds: float = 0.0) -> dict[str, Any]:
        return self._sim.hold_bot_races(token, seconds)

    def grant_bot_wallets(self, amount: float) -> dict[str, Any]:
        return self._sim.grant_bot_wallets(amount)

    # Milestone 48: Used Cars relay (the simulator owns bot listings and bot-owned market state).
    def usedcar_browse(self, model: int = 0, engine: int = 0, page: int = 1) -> dict[str, Any]:
        return self._sim.usedcar_browse(model, engine, page)

    def usedcar_get(self, listing_id: int) -> dict[str, Any] | None:
        return self._sim.usedcar_get(listing_id)

    def usedcar_car_xml(self, aci: int) -> str | None:
        return self._sim.usedcar_car_xml(aci)

    def usedcar_history(self, seller_kind: str, seller_id: Any) -> list[dict[str, Any]]:
        return self._sim.usedcar_history(seller_kind, seller_id)

    def usedcar_create(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._sim.usedcar_create_account(payload)

    def usedcar_buy(self, listing_id: int, buyer_kind: str, buyer_id: str, buyer_name: str,
                    password: str = "") -> dict[str, Any]:
        return self._sim.usedcar_buy(listing_id, buyer_kind, buyer_id, buyer_name, password)

    def usedcar_cancel(self, listing_id: int, seller_kind: str, seller_id: Any) -> dict[str, Any]:
        return self._sim.usedcar_cancel(listing_id, seller_kind, seller_id)

    def usedcar_settle(self, listing_ids: list[int]) -> dict[str, Any]:
        return self._sim.usedcar_settle(listing_ids)

    def usedcar_trades(self, account_id: Any) -> list[dict[str, Any]]:
        return self._sim.usedcar_trades_for_account(account_id)

    def usedcar_trade_outgoing(self, account_id: Any) -> list[dict[str, Any]]:
        return self._sim.usedcar_trade_outgoing(account_id)

    def usedcar_trade_pending(self, listing_id: int, account_id: Any) -> list[dict[str, Any]]:
        return self._sim.usedcar_trade_pending(listing_id, account_id)

    def usedcar_trade_find(self, offer_listing_id: int, target_listing_id: int,
                           pending_only: bool = True) -> dict[str, Any] | None:
        return self._sim.usedcar_trade_find(offer_listing_id, target_listing_id, pending_only)

    def usedcar_trade_request(self, offer_listing_id: int, target_listing_id: int, offerer_id: Any,
                              offerer_name: str, password: str = "") -> dict[str, Any]:
        return self._sim.usedcar_trade_request(offer_listing_id, target_listing_id, offerer_id,
                                               offerer_name, password)

    def usedcar_trade_respond(self, offer_listing_id: int, target_listing_id: int, accept: bool,
                              actor_id: Any, actor_name: str = "") -> dict[str, Any]:
        return self._sim.usedcar_trade_respond(offer_listing_id, target_listing_id, accept,
                                               actor_id, actor_name)

    def usedcar_trade_cancel(self, offer_listing_id: int, target_listing_id: int,
                             offerer_id: Any) -> dict[str, Any]:
        return self._sim.usedcar_trade_cancel(offer_listing_id, target_listing_id, offerer_id)

    def usedcar_trade_ack(self, trade_id: int, side: str = "both") -> dict[str, Any]:
        return self._sim.usedcar_trade_ack(trade_id, side)

    def upcoming_bot_races(self, limit: int = 4) -> dict[str, Any]:
        return self._sim.upcoming_bot_races(limit)

    def load_config(self, cfg: dict[str, Any]) -> dict[str, Any]:
        return self._sim.load_config(cfg)

    def summary(self) -> dict[str, Any]:
        return self._sim.summary()

    def dashboard(self) -> dict[str, Any]:
        return self._sim.dashboard()

    def teams(self) -> list[dict[str, Any]]:
        return self._sim.team_views()

    def team_action(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._sim.team_action(action, payload or {})

    def team_play(self) -> dict[str, Any]:
        return self._sim.team_play()

    def team_avatar_bytes(self, tid: Any) -> bytes | None:
        return self._sim.team_avatar_bytes(tid)


class HttpPlayerSimClient:
    """Localhost HTTP client for the standalone simulated-player server."""

    def __init__(self, base_url: str = "http://127.0.0.1:8766", timeout: float = 3.0) -> None:
        self.base_url = str(base_url).rstrip("/")
        self.timeout = float(timeout)
        self.service_label = self.base_url

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        url = self.base_url + path
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                out = json.loads(resp.read().decode("utf-8"))
                return out if isinstance(out, dict) else {"ok": False, "error": "bad JSON reply"}
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return {"ok": False, "error": "not found", "_status": 404}
            raise PlayerSimUnavailable(f"HTTP {exc.code} from player sim") from exc
        except Exception as exc:
            raise PlayerSimUnavailable(str(exc)) from exc

    def _ok_json(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        data = self._request(method, path, payload)
        if not data.get("ok"):
            raise PlayerSimUnavailable(str(data.get("error", "player sim request failed")))
        return data

    def players(self) -> list[dict[str, Any]]:
        return [dict(r) for r in (self._ok_json("GET", "/players").get("players") or [])]

    def player(self, racer_id: int) -> dict[str, Any] | None:
        data = self._request("GET", f"/players/{int(racer_id)}")
        p = data.get("player") if isinstance(data, dict) else None
        return p if isinstance(p, dict) else None

    def player_by_car(self, car_id: int) -> dict[str, Any] | None:
        data = self._request("GET", f"/players?car_id={int(car_id)}")
        p = data.get("player") if isinstance(data, dict) else None
        return p if isinstance(p, dict) else None

    def rivals_players(self) -> list[dict[str, Any]]:
        return [dict(r) for r in (self._ok_json("GET", "/rivals/players").get("players") or [])]

    def tournaments(self) -> dict[int, dict[str, Any]]:
        raw = self._ok_json("GET", "/tournaments").get("tournaments") or {}
        return {int(k): dict(v) for k, v in raw.items()}

    def tournament(self, ctid: int) -> dict[str, Any] | None:
        data = self._request("GET", f"/tournaments/{int(ctid)}")
        tc = data.get("tournament") if isinstance(data, dict) else None
        return tc if isinstance(tc, dict) else None

    def ct_racer(self, ctid: int, racer_id: int) -> dict[str, Any] | None:
        data = self._request("GET", f"/tournaments/{int(ctid)}/racers/{int(racer_id)}")
        p = data.get("player") if isinstance(data, dict) else None
        return p if isinstance(p, dict) else None

    def match(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._ok_json("POST", "/match", payload)

    def reload(self) -> dict[str, Any]:
        return self._ok_json("POST", "/reload", {})

    def bot_race(self, after: int | None = None) -> dict[str, Any]:
        path = "/rivals/bot-race" if after is None else f"/rivals/bot-race?after={int(after)}"
        return self._ok_json("GET", path)

    def hold_bot_races(self, token: str, seconds: float = 0.0) -> dict[str, Any]:
        return self._ok_json("POST", "/rivals/hold", {"token": str(token), "seconds": float(seconds)})

    def grant_bot_wallets(self, amount: float) -> dict[str, Any]:
        return self._ok_json("POST", "/players/grant", {"amount": float(amount)})

    def usedcar_browse(self, model: int = 0, engine: int = 0, page: int = 1) -> dict[str, Any]:
        return self._ok_json("GET", f"/usedcars?model={int(model)}&engine={int(engine)}&page={int(page)}")

    def usedcar_get(self, listing_id: int) -> dict[str, Any] | None:
        data = self._request("GET", f"/usedcars/listing/{int(listing_id)}")
        rec = data.get("listing") if isinstance(data, dict) else None
        return rec if isinstance(rec, dict) else None

    def usedcar_car_xml(self, aci: int) -> str | None:
        data = self._request("GET", f"/usedcars/car/{int(aci)}")
        xml = data.get("car_xml") if isinstance(data, dict) else None
        return str(xml) if xml else None

    def usedcar_history(self, seller_kind: str, seller_id: Any) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode({"seller_kind": str(seller_kind), "seller_id": str(seller_id)})
        data = self._ok_json("GET", "/usedcars/history?" + query)
        return [dict(x) for x in (data.get("listings") or []) if isinstance(x, dict)]

    def usedcar_create(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/usedcars/list", payload)

    def usedcar_buy(self, listing_id: int, buyer_kind: str, buyer_id: str, buyer_name: str,
                    password: str = "") -> dict[str, Any]:
        return self._request("POST", "/usedcars/buy", {
            "listing_id": int(listing_id), "buyer_kind": str(buyer_kind), "buyer_id": str(buyer_id),
            "buyer_name": str(buyer_name), "password": str(password or ""),
        })

    def usedcar_cancel(self, listing_id: int, seller_kind: str, seller_id: Any) -> dict[str, Any]:
        return self._request("POST", "/usedcars/cancel", {
            "listing_id": int(listing_id), "seller_kind": str(seller_kind), "seller_id": str(seller_id),
        })

    def usedcar_settle(self, listing_ids: list[int]) -> dict[str, Any]:
        return self._request("POST", "/usedcars/settle", {"listing_ids": [int(x) for x in listing_ids]})

    def usedcar_trades(self, account_id: Any) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode({"account": str(account_id)})
        data = self._request("GET", "/usedcars/trades?" + query)
        return [dict(x) for x in (data.get("trades") or []) if isinstance(x, dict)] if data.get("ok") else []

    def usedcar_trade_outgoing(self, account_id: Any) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode({"account": str(account_id)})
        data = self._ok_json("GET", "/usedcars/trades/outgoing?" + query)
        return [dict(x) for x in (data.get("trades") or []) if isinstance(x, dict)]

    def usedcar_trade_pending(self, listing_id: int, account_id: Any) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode({"listing_id": str(int(listing_id)), "account": str(account_id)})
        data = self._ok_json("GET", "/usedcars/trades/pending?" + query)
        return [dict(x) for x in (data.get("trades") or []) if isinstance(x, dict)]

    def usedcar_trade_find(self, offer_listing_id: int, target_listing_id: int,
                           pending_only: bool = True) -> dict[str, Any] | None:
        query = urllib.parse.urlencode({"offer_listing_id": str(int(offer_listing_id)),
                                        "target_listing_id": str(int(target_listing_id)),
                                        "pending_only": "1" if pending_only else "0"})
        data = self._request("GET", "/usedcars/trades/find?" + query)
        tr = data.get("trade") if isinstance(data, dict) else None
        return tr if isinstance(tr, dict) else None

    def usedcar_trade_request(self, offer_listing_id: int, target_listing_id: int, offerer_id: Any,
                              offerer_name: str, password: str = "") -> dict[str, Any]:
        return self._request("POST", "/usedcars/trade/request", {
            "offer_listing_id": int(offer_listing_id), "target_listing_id": int(target_listing_id),
            "offerer_id": str(offerer_id), "offerer_name": str(offerer_name), "password": str(password or ""),
        })

    def usedcar_trade_respond(self, offer_listing_id: int, target_listing_id: int, accept: bool,
                              actor_id: Any, actor_name: str = "") -> dict[str, Any]:
        return self._request("POST", "/usedcars/trade/respond", {
            "offer_listing_id": int(offer_listing_id), "target_listing_id": int(target_listing_id),
            "accept": bool(accept), "actor_id": str(actor_id), "actor_name": str(actor_name),
        })

    def usedcar_trade_cancel(self, offer_listing_id: int, target_listing_id: int,
                             offerer_id: Any) -> dict[str, Any]:
        return self._request("POST", "/usedcars/trade/cancel", {
            "offer_listing_id": int(offer_listing_id), "target_listing_id": int(target_listing_id),
            "offerer_id": str(offerer_id),
        })

    def usedcar_trade_ack(self, trade_id: int, side: str = "both") -> dict[str, Any]:
        return self._request("POST", "/usedcars/trade/ack", {"trade_id": int(trade_id), "side": str(side)})

    def upcoming_bot_races(self, limit: int = 4) -> dict[str, Any]:
        return self._ok_json("GET", f"/rivals/upcoming?limit={int(limit)}")

    def summary(self) -> dict[str, Any]:
        return self._ok_json("GET", "/health")

    def dashboard(self) -> dict[str, Any]:
        return self._ok_json("GET", "/dashboard")

    def teams(self) -> list[dict[str, Any]]:
        return [dict(t) for t in (self._ok_json("GET", "/teams").get("teams") or [])]

    def team_action(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = dict(payload or {})
        body["action"] = str(action)
        return self._request("POST", "/teams/action", body)

    def team_play(self) -> dict[str, Any]:
        return self._ok_json("GET", "/teams/play")

    def team_avatar_bytes(self, tid: Any) -> bytes | None:
        """Custom team crest uploaded to the simulator, or None when absent/unreachable."""
        try:
            tid_i = int(tid)
        except (TypeError, ValueError):
            return None
        if tid_i <= 0:
            return None
        req = urllib.request.Request(self.base_url + f"/teams/{tid_i}/avatar.jpg", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = resp.read()
                return data if data[:3] == b"\xff\xd8\xff" else None
        except Exception:
            return None


def extract_upload_file(body: bytes, content_type: str) -> bytes | None:
    """Pull the first uploaded file out of a Flash FileReference multipart POST."""
    if not isinstance(body, (bytes, bytearray)) or not body:
        return None
    raw = bytes(body)
    m = re.search(r'boundary="?([^";]+)"?', content_type or "", re.IGNORECASE)
    if not m:
        return raw if raw[:3] == b"\xff\xd8\xff" else None
    boundary = ("--" + m.group(1)).encode("latin-1")
    parts = raw.split(boundary)
    fallback = None
    for part in parts:
        if not part or part in (b"--\r\n", b"--", b"\r\n"):
            continue
        idx = part.find(b"\r\n\r\n")
        if idx < 0:
            continue
        head = part[:idx].decode("latin-1", "replace")
        content = part[idx + 4:]
        if content.endswith(b"\r\n"):
            content = content[:-2]
        if "filename=" in head or "filedata" in head.lower():
            return content
        if fallback is None and content:
            fallback = content
    return fallback if fallback and fallback[:3] == b"\xff\xd8\xff" else None


class GameState:
    def __init__(self, sim: Any | None = None) -> None:
        self.aid = "1"
        self.guid = "MOCK-GUID-0001"
        self.username = "Tester"
        self.money = 25000
        self.points = 100
        self.sc = 0
        self.lid = 100
        self.member = False
        # Profile W/L tracker for real local accounts: settled Rivals races + 24/7
        # tournament rounds (practice/qualifying passes are not counted).
        self.wins = 0
        self.losses = 0
        # Milestone 31: in-game team membership (0 = none). Role ids match the
        # client: 1 leader, 2 co-leader, 3 dealer, 4 regular member.
        self.team_id = 0
        self.team_role = 0
        self.team_name = ""
        # Server->client pushes queued by team socket commands (e.g. TNR d=0 after quit).
        self._team_pushes: list[tuple[str, list[tuple[str, Any]]]] = []
        # Pending FileReference team-avatar upload (armed by HTTP uploadrequest,
        # consumed by the multipart POST to /AccountUpload.aspx).
        self._pending_team_upload: dict[str, Any] | None = None
        self.world = load_world()
        self.usedcar_cfg = usedcars_mod.config_from_world(self.world)
        self.usedcar_credited: set[int] = set()
        self.usedcar_trades_done: set[int] = set()
        self._usedcar_sync_at = 0.0
        self.locations: list[dict[str, Any]] = sorted(self.world["locations"], key=lambda l: int(l["lid"]))
        imp = self.world.get("impound", {})
        self.impound_release_fee = int(imp.get("release_fee", 100))
        self.impound_daily_fee = int(imp.get("daily_fee", 25))
        self.dealer = load_dealer()
        self.categories: list[dict[str, Any]] = list(self.dealer.get("categories", []))
        self.models: list[dict[str, Any]] = list(self.dealer.get("models", []))
        self.models_by_id: dict[int, dict[str, Any]] = {int(m["id"]): m for m in self.models}
        self.next_car_id = 2
        self.cars: list[Car] = [Car(i=1, sel=1)]
        # car id -> (car, timestamp when it was impounded)
        self.impounded: dict[int, tuple[Car, float]] = {}
        self.parts_cfg: dict[str, Any] = {}
        self.groups: list[dict[str, Any]] = []
        self.part_cats: list[dict[str, Any]] = []
        self.part_cats_by_id: dict[int, dict[str, Any]] = {}
        self.parts_catalog: list[dict[str, Any]] = []
        self.parts_by_id: dict[int, dict[str, Any]] = {}
        self.pricing: dict[str, Any] = {"trade_in_rate": 0.5, "car_sell_rate": 0.6}
        self.paint_cfg: dict[str, Any] = {}
        self.owned_parts: list[OwnedPart] = []
        self.next_part_ai = 1
        self.next_stock_ai = 900001   # factory internals use a separate ai range so tuned part ids start at 1
        self.engines: list[Engine] = []
        self.engines_by_id: dict[int, Engine] = {}
        self.next_engine_id = 1
        self.dyno_pulls = 0
        self.password: str | None = None   # None = built-in dev fixture account (Tester): any password accepted
        self.created = False               # True for accounts created through the in-game Create an Account flow
        self.newplayer = load_newplayer()
        # License & Registration: plate styles from mock/plates.json plus the plate numbers
        # this account has issued (generated stock plates and bought custom numbers).
        self.plates_cfg: dict[str, Any] = load_plates()
        self.plate_styles: dict[int, dict[str, Any]] = {}
        for s in self.plates_cfg.get("styles", []):
            sid = int(s["i"])
            self.plate_styles[sid] = {
                "i": sid, "c": str(s.get("c", "usa")), "d": str(s.get("d", f"Plate {sid}")),
                "ml": int(s.get("ml", 100)), "m": int(s.get("m", 0)), "p": int(s.get("p", -1)),
                "ms": int(s.get("ms", 0)), "mc": int(s.get("mc", 0)),
                "vm": int(s.get("vm", 0)), "vp": int(s.get("vp", -1)), "fmt": str(s.get("fmt", "usa")),
            }
        self.issued_plates: dict[int, set[str]] = {}
        self._plate_rng = random.Random()
        # Simulated players live in a separate server (sim/playersim.py). GameState keeps a
        # read cache of its roster/tournaments plus this account's in-progress tournament entry.
        self.sim: Any = sim if sim is not None else EmbeddedPlayerSim()
        self.tournaments_cfg: dict[str, Any] = {}
        self.ct_tournaments: dict[int, dict[str, Any]] = {}
        self.ct_racers: list[dict[str, Any]] = []
        self.ct_racers_by_id: dict[int, dict[str, Any]] = {}
        self.ct_racers_by_car: dict[int, dict[str, Any]] = {}
        self.ct_sim_error: str | None = None
        self.ct_key = ""            # racer number issued by generateTournamentKey.aspx
        self.ct_run: dict[str, Any] | None = None
        self.lock = threading.Lock()
        self._load_catalogs(load_parts(), load_paints())
        self._refresh_sim_cache_locked()
        self.new_engine_for_car(self.cars[0])
        self.ensure_car_plate(self.cars[0])

    def _load_catalogs(self, parts_cfg: dict[str, Any], paints_cfg: dict[str, Any]) -> None:
        """Validate and store the editable mock catalogs (raises ValueError)."""
        groups: list[dict[str, Any]] = []
        cats: list[dict[str, Any]] = []
        parts: list[dict[str, Any]] = []
        gids: set[int] = set()
        for g in parts_cfg.get("groups", []):
            gid = int(g["id"])
            if gid in gids:
                raise ValueError(f"duplicate part group id {gid}")
            gids.add(gid)
            groups.append({"id": gid, "name": str(g["name"]), "color": str(g.get("color", "888888"))})
        cids: set[int] = set()
        for c in parts_cfg.get("categories", []):
            cid = int(c["id"])
            gid = int(c["group"])
            if cid in cids:
                raise ValueError(f"duplicate part category id {cid}")
            if gid not in gids:
                raise ValueError(f"part category {cid} uses unknown group {gid}")
            cids.add(cid)
            cats.append({
                "id": cid, "group": gid, "name": str(c["name"]),
                "req": [int(x) for x in c.get("req", [])],
                "conflicts": [int(x) for x in c.get("conflicts", [])],
            })
        pids: set[int] = set()
        for p in parts_cfg.get("parts", []):
            pid = int(p["id"])
            cid = int(p["cat"])
            if pid in pids:
                raise ValueError(f"duplicate part id {pid}")
            if cid not in cids:
                raise ValueError(f"part {pid} uses unknown category {cid}")
            pids.add(pid)
            eff = {str(k): float(v) for k, v in (p.get("effects") or {}).items()}
            ptype = str(p.get("type", "c"))
            if ptype not in ("c", "e", "m"):
                raise ValueError(f"part {pid} has bad type {ptype!r}")
            for key in ("compression", "air_flow_add", "fuel_flow_add", "turbo_flow", "max_psi", "default_psi", "air_hpi",
                        "disp_add", "piston_dur", "rod_dur", "valve_dur", "gasket_dur", "block_dur"):
                eff.setdefault(key, 0.0)
            spec = p.get("spec") if isinstance(p.get("spec"), dict) else {}
            if ptype == "m":
                if not spec or "peak_tq" not in spec or "redline" not in spec:
                    raise ValueError(f"crate engine {pid} needs a spec with peak_tq/redline")
            parts.append({
                "id": pid, "cat": cid, "ptype": ptype, "name": str(p["name"]),
                "cash": int(p.get("cash", 0)), "points": int(p.get("points", 0)),
                "lid": int(p.get("lid", 100)), "brand": int(p.get("brand", 66)),
                "bn": str(p.get("bn", "")), "mn": str(p.get("mn", p["name"])),
                "di": int(p.get("di", 0)), "ps": p.get("ps", 0), "cc": str(p.get("cc", "0")),
                "effects": eff, "desc": str(p.get("desc", "") or ""),
                "mo": int(p.get("mo", 0) or 0), "repair_title": str(p.get("repair_title", "") or ""),
                "stock": bool(p.get("stock", False)), "ei": int(p.get("ei", 0) or 0),
                "spec": dict(spec),
            })
        pricing = {
            "trade_in_rate": float(parts_cfg.get("pricing", {}).get("trade_in_rate", 0.5)),
            "car_sell_rate": float(parts_cfg.get("pricing", {}).get("car_sell_rate", 0.6)),
            "swap_engine_fee": int(parts_cfg.get("pricing", {}).get("swap_engine_fee", 100)),
        }
        eng_cfg_in = parts_cfg.get("engines") or {}
        engine_cfg = {
            "airflow_base": float(eng_cfg_in.get("airflow_base", 10.0)),
            "airflow_per_l": float(eng_cfg_in.get("airflow_per_l", 2.5)),
            "default_boost": {int(k): int(v) for k, v in (eng_cfg_in.get("default_boost") or {"2": 6, "3": 5}).items()},
            "base_durability": {str(k): float(v) for k, v in (
                eng_cfg_in.get("base_durability") or {"piston": 120, "rod": 140, "valve": 110, "gasket": 130, "block": 160}
            ).items()},
        }
        systems: dict[int, list[int]] = {}
        for key, sysdef in (parts_cfg.get("systems") or {}).items():
            try:
                et = int(key)
            except (TypeError, ValueError):
                raise ValueError(f"bad system key {key!r}")
            if et not in (1, 2, 3):
                raise ValueError(f"bad system type {et}")
            sys_cats = [int(x) for x in (sysdef or {}).get("cats", [])]
            for c in sys_cats:
                if c not in cids:
                    raise ValueError(f"system {et} uses unknown category {c}")
            systems[et] = sys_cats
        dyno_price = int((parts_cfg.get("dyno") or {}).get("price", 250))
        gear_in = parts_cfg.get("gears") or {}
        gear_cfg = {
            "cash": int(gear_in.get("cash", 125)),
            "points": int(gear_in.get("points", 23)),
            "source": str(gear_in.get("source", "")),
        }
        if gear_cfg["cash"] < 0 or gear_cfg["points"] < 0:
            raise ValueError("parts.json gears cash/points price cannot be negative")
        paint_cfg = {
            "full": {k: int(v) for k, v in paints_cfg.get("full", {"cash": 1500, "points": 15}).items()},
            "main": {k: int(v) for k, v in paints_cfg.get("main", {"cash": 700, "points": 7}).items()},
            "panel": {k: int(v) for k, v in paints_cfg.get("panel", {"cash": 200, "points": 2}).items()},
            "panel_categories": [
                {"id": int(pc["id"]), "name": str(pc["name"])} for pc in paints_cfg.get("panel_categories", [])
            ],
            "palette": [],
        }
        paint_cfg["paintable"] = [pc["id"] for pc in paint_cfg["panel_categories"]]
        seen_colors: set[str] = set()
        for col in paints_cfg.get("palette", []):
            hx = norm_hex(col)
            if not hx:
                raise ValueError(f"bad paint color {col!r}")
            if hx not in seen_colors:
                seen_colors.add(hx)
                paint_cfg["palette"].append(hx)
        self.parts_cfg = parts_cfg
        self.groups = groups
        self.part_cats = cats
        self.part_cats_by_id = {c["id"]: c for c in cats}
        self.parts_catalog = parts
        self.parts_by_id = {p["id"]: p for p in parts}
        self.pricing = pricing
        self.systems = systems
        self.system_cats: set[int] = {c for cats in systems.values() for c in cats}
        self.dyno_price = dyno_price
        self.gear_cfg = gear_cfg
        self.paint_cfg = paint_cfg
        self.engine_cfg = engine_cfg
        # Mock factory internals: one stock part per engine-internal category.
        self.stock_part_by_cat: dict[int, int] = {
            p["cat"]: p["id"] for p in parts if p["stock"] and p["ptype"] == "e"
        }
        self.internals_cats: list[int] = list(self.stock_part_by_cat.keys())
        crate_cats = [p["cat"] for p in parts if p["ptype"] == "m"]
        self.engine_cat: int = crate_cats[0] if crate_cats else 132
        if not self.internals_cats:
            raise ValueError("parts.json needs 'stock': true engine-internal parts (one per engine category)")

    # --- Engines ----------------------------------------------------------

    # --- 24/7 Computer Tournaments: game-side entry state + player-sim relay ---
    def set_sim(self, sim: Any, preserve_run: bool = False) -> None:
        """Switch to a player-simulation backend (e.g. HttpPlayerSimClient) and refresh the cache.

        preserve_run keeps a saved in-progress tournament entry (ct_key/ct_run) when attaching
        the live sim backend after loading a save.
        """
        with self.lock:
            self.sim = sim
            if not preserve_run:
                self.ct_key = ""
                self.ct_run = None
            self._refresh_sim_cache_locked()

    def _refresh_sim_cache_locked(self) -> bool:
        """Pull simulated players/tournaments from the player-sim backend into the read cache."""
        try:
            racers = [r for r in self.sim.players() if r.get("tournament", True)]
            tcfg = self.sim.tournaments()
        except Exception as exc:
            self.ct_sim_error = str(exc)
            log("player sim unavailable:", exc)
            return False
        self.ct_sim_error = None
        self.ct_racers = list(racers)
        self.ct_racers_by_id = {int(r["id"]): r for r in self.ct_racers}
        self.ct_racers_by_car = {int(r["car_id"]): r for r in self.ct_racers}
        self.ct_tournaments = {int(k): dict(v) for k, v in (tcfg or {}).items()}
        self.tournaments_cfg = {
            "tournaments": {str(k): v for k, v in self.ct_tournaments.items()},
            "racers": self.ct_racers,
        }
        return True

    def _load_tournaments_locked(self, cfg: dict[str, Any] | None = None) -> None:
        """Compatibility/test hook: reload the player-sim backend or load an explicit test config.

        Explicit configs are supported only by the embedded test backend; the running game
        server's HTTP backend owns its own tournaments.json in the separate sim process.
        """
        if cfg is not None:
            loader = getattr(self.sim, "load_config", None)
            if loader is None:
                raise RuntimeError("explicit tournament config reload requires the embedded player sim")
            loader(cfg)
        else:
            self.sim.reload()
        if not self._refresh_sim_cache_locked():
            raise PlayerSimUnavailable(self.ct_sim_error or "player sim unavailable")

    def ct_racer_xml(self) -> str:
        parts = [
            f'<c i="{r["id"]}" u="{xml_escape(r["name"])}" w="{r["weight"]:.0f}" hp="{r["hp"]:.0f}"/>'
            for r in self.ct_racers
        ]
        return "<comp>" + "".join(parts) + "</comp>"

    def ct_car_xml(self, racer: dict[str, Any], car: dict[str, Any] | None = None) -> str:
        """Account-car node for a computer racer's virtual car (race announce / on track).

        With ``car`` (one entry from garage.view_cars) the node describes a spare car
        owned by the same racer; the racer keeps its one fixed mock plate.
        """
        source = car if isinstance(car, dict) else racer
        color = str(source.get("color") or racer["color"])
        car_id = int(source.get("car_id", racer["car_id"]) or racer["car_id"])
        model_id = int(source.get("model", racer["model"]) or racer["model"])
        model_name = str(source.get("model_name") or racer.get("model_name") or "")
        attrs = {
            "i": car_id, "sel": 0, "ci": model_id, "ii": 0, "lk": 0, "td": 0, "tdex": 0,
            "tid": 0, "p": 0, "pp": 0, "rh": 0, "vw": 0, "ae": 0, "et": 1,
            "c": color, "c2": color, "cc": color, "n": xml_escape(model_name), "st": 1, "ty": 0,
            "li": 0, "fi": 0, "cp": 0, "mr": 0, "mn": 0, "pm": 0, "po": 0, "f": 0, "tm": 0,
            "fx": 0, "s": 0, "v": 0, "ct": 0, "d": 0, "ip": 0, "r": 0, "x": 0, "y": 0, "z": 0, "h": 0,
        }
        plate_id, plate_num = plates_mod.racer_plate(racer, self.plate_styles)
        attrs["pi"] = plate_id
        attrs["pn"] = xml_escape(plate_num)
        attr_text = " ".join(f'{k}="{v}"' for k, v in attrs.items())
        return f"<car {attr_text}><parts/><decals/></car>"

    def ct_garage_cars_xml(self, racer: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        """All owned cars for Viewer -> simulated racer profile -> Garage."""
        specs = garage_mod.view_cars(racer, self.models_by_id)
        return "".join(self.ct_car_xml(racer, spec) for spec in specs), specs

    def ct_issue_key(self) -> str:
        with self.lock:
            self.ct_key = str(random.randint(100, 999))
            return self.ct_key

    def engine_specs(self, model: dict[str, Any]) -> dict[str, Any]:
        """Derive mock base-engine numbers from a dealer.json model entry."""
        eng = str(model.get("engine", "2.0L I4"))
        low = eng.lower()
        disp_m = re.search(r"(\d+(?:\.\d+)?)", str(model.get("disp", eng)))
        disp = float(disp_m.group(1)) if disp_m else 2.0
        cyl_m = re.search(r"\b(?:I|V|W)(\d+)\b", eng) or re.search(r"Flat-(\d+)", eng)
        cyl = int(cyl_m.group(1)) if cyl_m else 4
        rotary = "rotary" in low
        if rotary:
            cyl = 2
        if "twin-turbo" in low or "bi-turbo" in low:
            forced, tq_per_l, peak_rpm, redline = "twin-turbo", 110.0, 3800, 7000
        elif "turbo" in low:
            forced, tq_per_l, peak_rpm, redline = "turbo", 104.0, 3600, 6800
        elif "supercharg" in low:
            forced, tq_per_l, peak_rpm, redline = "supercharged", 98.0, 4200, 6500
        else:
            forced, tq_per_l, peak_rpm, redline = "na", 78.0, 4600, 6500
        if rotary:
            tq_per_l *= 1.6
            peak_rpm, redline = 5500, 8000
        elif cyl >= 10:
            peak_rpm, redline = 5000, 8200
        elif cyl >= 8 and forced == "na":
            peak_rpm = 4800
        drive = str(model.get("drive", "FWD")).upper()
        if "AWD" in drive or "4WD" in drive:
            base_grip = 1.20
        elif "RWD" in drive:
            base_grip = 1.10
        else:
            base_grip = 1.05
        if rotary:
            ei = 3
        elif forced != "na":
            ei = 5
        elif cyl <= 4:
            ei = 2
        else:
            ei = 4
        spec = {
            "engine_text": eng, "disp": disp, "cyl": cyl, "forced": forced, "peak_tq": disp * tq_per_l,
            "peak_rpm": peak_rpm, "redline": redline, "weight": float(model.get("weight", 3000) or 3000),
            "base_grip": base_grip, "ei": ei,
        }
        # Optional per-model stock torque curve override (mock calibration placeholder; see
        # dealer.json _notes.stock_torque). Only naturally aspirated models use it.
        stock_curve = model.get("stock_torque")
        if isinstance(stock_curve, dict) and forced == "na":
            base_peak = float(stock_curve.get("peak_tq", spec["peak_tq"])) or 1.0
            spec["peak_tq"] = round(base_peak, 4)
            spec["peak_rpm"] = int(stock_curve.get("peak_rpm", spec["peak_rpm"]))
            spec["redline"] = int(stock_curve.get("redline", spec["redline"]))
            spec["torque_curve"] = {
                "end_fraction": round(float(stock_curve.get("end_tq", 0.0)) / base_peak, 6),
                "low_fraction": float(stock_curve.get("low_fraction", 0.75)),
                "start_fraction": float(stock_curve.get("start_fraction", 0.80)),
                "falloff_exp": float(stock_curve.get("falloff_exp", 1.6)),
                "source": str(stock_curve.get("source", "")),
            }
        return spec

    def finish_engine_spec(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Fill derived mock numbers (airflow capacity, image id) on an engine spec dict."""
        out = dict(spec)
        peak_tq = float(out.get("peak_tq", 150.0))
        out["peak_tq"] = peak_tq
        out["peak_rpm"] = int(out.get("peak_rpm", 4600))
        out["redline"] = int(out.get("redline", 6500))
        out["cyl"] = max(1, int(out.get("cyl", 4)))
        out["forced"] = str(out.get("forced", "na"))
        out["disp"] = float(out.get("disp", 2.0))
        out["engine_text"] = str(out.get("engine_text", "2.0L I4"))
        # Mock stock breathing capacity: base + per-litre (see parts.json "engines").
        out["airflow"] = round(float(self.engine_cfg.get("airflow_base", 10.0))
                               + float(self.engine_cfg.get("airflow_per_l", 2.5)) * out["disp"], 2)
        out["ei"] = int(out.get("ei", 2) or 2)
        return out

    def _new_owned_locked(self, part: dict[str, Any], *, installed: bool = False, car_id: int | None = None,
                          engine_id: int | None = None, color: str = "0") -> OwnedPart:
        owned = OwnedPart(ai=self.next_part_ai, part_id=int(part["id"]), ptype=part["ptype"], installed=installed,
                          car_id=car_id, engine_id=engine_id, color=color or "0")
        self.next_part_ai += 1
        self.owned_parts.append(owned)
        return owned

    def engine_installed_parts(self, engine_id: int, include_stock: bool = False) -> list[OwnedPart]:
        """Engine-internal parts currently fitted to one engine (stock internals hidden unless asked)."""
        out = []
        for o in self.owned_parts:
            if o.ptype != "e" or not o.installed or o.engine_id != engine_id:
                continue
            p = self.parts_by_id.get(o.part_id)
            if p and (include_stock or not p.get("stock")):
                out.append(o)
        return out

    def _ensure_stock_internals_locked(self, engine: Engine) -> None:
        """Every engine always owns exactly one installed internal part per engine category."""
        present = {self.parts_by_id[o.part_id]["cat"] for o in self.engine_installed_parts(engine.aeid, include_stock=True)
                   if o.part_id in self.parts_by_id}
        for cat in self.internals_cats:
            if cat in present:
                continue
            pid = self.stock_part_by_cat.get(cat)
            if pid is not None and pid in self.parts_by_id:
                part = self.parts_by_id[pid]
                self.owned_parts.append(OwnedPart(ai=self.next_stock_ai, part_id=pid, ptype="e",
                                                  installed=True, engine_id=engine.aeid))
                self.next_stock_ai += 1

    def _clear_engine_slot_locked(self, engine: Engine, cat: int, keep: OwnedPart | None = None) -> None:
        """Free one engine-internal slot: tuned parts become spare, factory stock parts are discarded."""
        for o in self.engine_installed_parts(engine.aeid, include_stock=True):
            if o is keep or o.part_id not in self.parts_by_id:
                continue
            p = self.parts_by_id[o.part_id]
            if p["cat"] != cat:
                continue
            if p.get("stock"):
                self.owned_parts.remove(o)
            else:
                o.installed = False
                o.engine_id = None

    def new_engine_for_car(self, car: Car, et: int = 1) -> Engine:
        model = self.models_by_id.get(car.model, {})
        specs = self.finish_engine_spec(self.engine_specs(model))
        engine = Engine(
            aeid=self.next_engine_id, car_id=car.i, et=et, ei=specs["ei"],
            name=f"{specs['engine_text']} ({car.name})", spec=specs,
        )
        self.next_engine_id += 1
        self.engines.append(engine)
        self.engines_by_id[engine.aeid] = engine
        car.ae = engine.aeid
        self._ensure_stock_internals_locked(engine)
        return engine

    def engine_for_car(self, car_id: int) -> Engine | None:
        for e in self.engines:
            if e.car_id == car_id:
                return e
        return None

    def system_type_of_part(self, part: dict[str, Any]) -> int:
        """2 = turbo-system category, 3 = supercharger-system category, 0 = normal part."""
        cat = int(part["cat"])
        for et in (2, 3):
            if cat in self.systems.get(et, []):
                return et
        return 0

    def system_label(self, et: int) -> str:
        sysdef = (self.parts_cfg.get("systems") or {}).get(str(et)) or {}
        return str(sysdef.get("name") or {1: "Headers", 2: "Turbo", 3: "Supercharger"}.get(et, "System"))

    # --- Locations --------------------------------------------------------

    def location(self, lid: int | None = None) -> dict[str, Any] | None:
        target = self.lid if lid is None else int(lid)
        for loc in self.locations:
            if int(loc["lid"]) == target:
                return loc
        return None

    def parking_spaces(self, lid: int | None = None) -> int:
        loc = self.location(lid)
        if not loc:
            return 1
        spaces = int(loc["parking_spaces"])
        return spaces * (2 if self.member else 1)

    def locations_inner_xml(self) -> str:
        # The client reads lid (location id), ln (name), f (cash move-in fee),
        # pf (points move-in fee), r (weekly rent) and ps (parking spaces).
        parts = []
        for loc in self.locations:
            parts.append(
                f"<loc lid='{loc['lid']}' ln='{loc['name']}' f='{int(loc['move_fee_cash'])}' "
                f"pf='{int(loc['move_fee_points'])}' r='{int(loc['weekly_rent'])}' ps='{int(loc['parking_spaces'])}'/>"
            )
        return "".join(parts).replace("'", '"')

    def locations_xml(self) -> str:
        return "<locations>" + self.locations_inner_xml() + "</locations>"

    def impound_xml(self) -> str:
        return (
            f"<impound id='impound' p='{self.impound_release_fee}' pd='{self.impound_daily_fee}'/>"
        ).replace("'", '"')

    def impound_excess(self) -> list[int]:
        """Move cars beyond the current home's parking spaces into impound.

        Called with self.lock held after a home change. Keeps the selected car
        when possible and impounds the newest non-selected cars first.
        """
        cap = self.parking_spaces()
        moved: list[int] = []
        while len(self.cars) > cap:
            idx = next((i for i in range(len(self.cars) - 1, -1, -1) if not self.cars[i].sel), len(self.cars) - 1)
            car = self.cars.pop(idx)
            self.impounded[car.i] = (car, time.time())
            moved.append(car.i)
        if self.cars and not any(c.sel for c in self.cars):
            self.cars[0].sel = 1
        return moved

    # --- Dev controls (127.0.0.1 admin port only) -------------------------

    def _snapshot_locked(self) -> dict[str, Any]:
        loc = self.location()
        now = time.time()
        impounded = []
        for car, since in self.impounded.values():
            days = int(max(0.0, now - since) // 86400)
            impounded.append({
                "i": car.i, "model": car.model, "name": car.name, "color": car.color,
                "days": days, "fee": self.impound_release_fee + self.impound_daily_fee * days,
            })
        owned = []
        for o in self.owned_parts:
            p = self.parts_by_id.get(o.part_id, {})
            owned.append({
                "ai": o.ai, "id": o.part_id, "cat": p.get("cat"), "type": o.ptype, "name": p.get("name", "?"),
                "installed": o.installed, "car": o.car_id, "engine": o.engine_id, "color": o.color,
                "stock": bool(p.get("stock")),
                "trade_in": self.trade_in_value(p) if (p and not p.get("stock")) else 0,
            })
        engines = [
            {"aeid": e.aeid, "car": e.car_id, "et": e.et, "ei": e.ei, "name": e.name,
             "boost": e.boost, "chip": e.chip, "shift_rpm": e.shift_rpm, "catalog_id": e.catalog_id,
             "trade_in": self.engine_trade_in(e), "stock_parts": [
                 self.parts_by_id[o.part_id]["name"] for o in self.engine_installed_parts(e.aeid, include_stock=True)
                 if o.part_id in self.parts_by_id
             ]}
            for e in self.engines
        ]
        car = next((c for c in self.cars if c.sel), self.cars[0] if self.cars else None)
        prof = self.vehicle_profile(car) if car else None
        dyno = self.simulate_dyno(car) if car else None
        return {
            "ok": True,
            "username": self.username, "aid": self.aid, "guid": self.guid,
            "money": self.money, "points": self.points, "sc": int(self.sc), "lid": self.lid,
            "home": loc["name"] if loc else None, "member": self.member,
            "parking_spaces": self.parking_spaces(),
            "profile": {k: (round(v, 3) if isinstance(v, float) else v) for k, v in prof.items()} if prof else None,
            "dyno": {
                "peak_tq": dyno["peak_tq"], "peak_hp": dyno["peak_hp"],
            } if dyno and dyno["peak_tq"] and dyno["peak_hp"] else None,
            "cars": [{"i": c.i, "model": c.model, "name": c.name, "color": c.color, "sel": c.sel,
                      "engine": c.ae, "et": (self.engine_for_car(c.i).et if self.engine_for_car(c.i) else 1),
                      "custom_gears": c.extra.get("custom_gears")} for c in self.cars],
            "impounded": impounded,
            "next_car_id": self.next_car_id,
            "parts": owned,
            "next_part_ai": self.next_part_ai,
            "engines": engines,
            "dyno_pulls": self.dyno_pulls,
            "catalog": {
                "categories": len(self.categories), "models": len(self.models),
                "entries": sum(len(m.get("locs", [])) for m in self.models),
            },
            "parts_catalog": {
                "groups": len(self.groups), "categories": len(self.part_cats),
                "parts": len(self.parts_catalog), "paint_colors": len(self.paint_cfg.get("palette", [])),
            },
            "locations": [{"lid": int(l["lid"]), "name": l["name"]} for l in self.locations],
            "tournaments": {
                "racers": len(self.ct_racers),
                "enabled": [tid for tid, cfg in sorted(self.ct_tournaments.items()) if cfg.get("enabled")],
                "key": self.ct_key,
                "run": dict(self.ct_run) if self.ct_run else None,
            },
        }

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return self._snapshot_locked()

    def make_car(self, model_id: int, color: str | None = None, select: bool = False) -> Car | None:
        """Create a garage car for a catalog model (caller holds self.lock)."""
        model = self.models_by_id.get(int(model_id))
        if not model:
            return None
        if not color:
            swatches = model.get("swatches") or ["CFFFFF"]
            color = str(swatches[-1])
        color = str(color).upper()
        if len(color) != 6 or any(ch not in "0123456789ABCDEF" for ch in color):
            color = "CFFFFF"
        car = Car(i=self.next_car_id, model=int(model["id"]), name=str(model["name"]), color=color)
        self.next_car_id += 1
        if select:
            for c in self.cars:
                c.sel = 0
            car.sel = 1
        self.cars.append(car)
        self.new_engine_for_car(car)
        self.ensure_car_plate(car)
        return car

    # --- New accounts: starter showroom + brand-new player state ----------------

    def starter_catalog(self) -> list[dict[str, Any]]:
        """Starter showroom entries for the Create Account Step 1 picker (newplayer.json + dealer/parts)."""
        cfg = self.newplayer or {}
        wheels_map = cfg.get("starter_wheels") or {}
        out: list[dict[str, Any]] = []
        for raw_id in cfg.get("starter_models", [13, 1, 47]):
            mid = parse_int(raw_id, -1)
            model = self.models_by_id.get(mid)
            if not model:
                continue
            raw_wid = wheels_map.get(str(mid), wheels_map.get(mid, 0)) if isinstance(wheels_map, dict) else 0
            wheel = self.parts_by_id.get(parse_int(raw_wid, 0))
            if not wheel or int(wheel.get("cat", 0)) != 14 or wheel.get("stock"):
                wheel = None
            colors = [norm_hex(c) for c in (model.get("swatches") or []) if norm_hex(c)] or ["CFFFFF"]
            out.append({"model": model, "colors": colors, "wheel": wheel})
        return out

    def starter_showroom_xml(self) -> str:
        """getstartershowroom reply XML: one <car> per starter, children [0]=<wheels><w .../></wheels>,
        children [1]=<colors><c cd="RRGGBB"/>...</colors>. Attributes read by the client:
        car i (model id), ts (tire size), rh (ride height); wheel id (part id), wid (thumbnail id for
        cache/parts/14_<wid>.swf), ws (wheel size); color cd."""
        parts = ["<starters>"]
        for ent in self.starter_catalog():
            m, w = ent["model"], ent["wheel"]
            wheel_pid = int(w["id"]) if w else 0
            wid = int(w.get("di", 0) or 0) if w else 0
            ws = int(w.get("ps", m.get("wheel", 16)) or 16) if w else int(m.get("wheel", 16) or 16)
            colors = "".join(f"<c cd='{c}'/>" for c in ent["colors"])
            name = xml_escape(str(m.get("name", "")))
            parts.append(
                f"<car i='{int(m['id'])}' n='{name}' ts='{parse_int(m.get('tire', 0), 0)}' rh='{parse_int(m.get('ride', 3), 3)}'>"
                f"<wheels><w id='{wheel_pid}' wid='{wid}' ws='{ws}'/></wheels>"
                f"<colors>{colors}</colors></car>"
            )
        parts.append("</starters>")
        return "".join(parts).replace("'", '"')

    def _become_new_player(self, username: str, password: str, *, aid: str, guid: str) -> None:
        """Reset this freshly constructed state into a brand-new player's account: no cars, no parts,
        start balances/home from newplayer.json. Caller registers it in the AccountStore."""
        cfg = self.newplayer or {}
        self.aid = str(aid)
        self.guid = str(guid)
        self.username = str(username)
        self.password = str(password)
        self.money = parse_int(cfg.get("start_money", 0), 0)
        self.points = parse_int(cfg.get("start_points", 0), 0)
        self.lid = parse_int(cfg.get("start_lid", 100), 100)
        self.sc = parse_int(cfg.get("start_sc", 0), 0)
        self.member = False
        self.wins = 0
        self.losses = 0
        self.ct_key = ""
        self.ct_run = None
        # Drop the fixture car/engine/stock internals created by __init__.
        self.cars = []
        self.engines = []
        self.engines_by_id = {}
        self.owned_parts = []
        self.impounded = {}
        self.next_car_id = 1
        self.next_engine_id = 1
        self.next_part_ai = 1
        self.next_stock_ai = 900001
        self.dyno_pulls = 0
        self.created = True

    def choose_starter_car(self, model_id: int, color: str = "", wheel_pid: int = 0) -> dict[str, Any] | None:
        """Create the chosen starter car (color + starter wheel fitted free) on a new account."""
        with self.lock:
            if self.cars:
                return None
            entries = {int(e["model"]["id"]): e for e in self.starter_catalog()}
            ent = entries.get(parse_int(model_id, -1))
            if ent is None:
                return None
            colors = ent["colors"]
            col = norm_hex(color)
            if col not in colors:
                col = colors[0]
            wheel = self.parts_by_id.get(parse_int(wheel_pid, 0))
            if not wheel or int(wheel.get("cat", 0)) != 14 or wheel.get("stock"):
                wheel = ent["wheel"]
            car = self.make_car(int(ent["model"]["id"]), col, select=True)
            if car is None:
                return None
            wheel_id = 0
            if wheel is not None and int(wheel["id"]) in self.parts_by_id:
                owned = self._new_owned_locked(wheel, color="0")
                res = self.try_install_locked(owned, car, from_buy=True)
                if 's="1"' not in res and 's="0"' not in res:
                    self.owned_parts.remove(owned)   # should not happen for a wheel; keep the car clean
                else:
                    wheel_id = int(wheel["id"])
            return {"car": car, "model": ent["model"], "color": col, "wheel": wheel_id}

    def become_fresh_tester(self, rng: Any | None = None) -> dict[str, Any]:
        """Reset this state into a brand-new live Tester: $0, 0 points, 0 SC, Toreno, random starter car."""
        self._become_new_player("Tester", "", aid="1", guid="MOCK-GUID-0001")
        self.password = None      # built-in dev account keeps accepting any password
        self.created = False
        picker = rng or random
        entries = self.starter_catalog()
        if not entries:
            raise RuntimeError("no starter cars available for a fresh player")
        ent = picker.choice(entries)
        colors = ent.get("colors") or ["CFFFFF"]
        color = picker.choice(colors)
        wheel = ent.get("wheel")
        wheel_id = int(wheel["id"]) if wheel else 0
        res = self.choose_starter_car(int(ent["model"]["id"]), color, wheel_id)
        if res is None:
            raise RuntimeError("fresh Tester starter car could not be created")
        return res

    # --- Parts, tuning, paint and car sales --------------------------------

    def trade_in_value(self, part: dict[str, Any]) -> int:
        return int(round(int(part.get("cash", 0)) * float(self.pricing.get("trade_in_rate", 0.5))))

    def find_car(self, acid: Any) -> Car | None:
        target = parse_int(acid, -1)
        return next((c for c in self.cars if c.i == target), None)

    def find_owned(self, ai: Any) -> OwnedPart | None:
        target = parse_int(ai, -1)
        return next((o for o in self.owned_parts if o.ai == target), None)

    def installed_parts(self, car_id: int) -> list[OwnedPart]:
        """Installed tuned parts on a car: car parts on the car + engine-internal parts on its engine."""
        eng = self.engine_for_car(car_id)
        out = [o for o in self.owned_parts if o.ptype == "c" and o.installed and o.car_id == car_id]
        if eng is not None:
            out += self.engine_installed_parts(eng.aeid)
        return out

    def category_name(self, cid: int) -> str:
        c = self.part_cats_by_id.get(int(cid))
        return c["name"] if c else f"Category {cid}"

    def car_part_node_xml(self, owned: OwnedPart, part: dict[str, Any]) -> str:
        di = int(part.get("di", 0) or 0)
        color = owned.color if len(str(owned.color)) == 6 else "0"
        return (
            f'<p ai="{owned.ai}" i="{part["id"]}" ci="{part["cat"]}" n="{xml_escape(part["name"])}" '
            f'in="1" cc="{color}" pdi="{di}" di="{di}" pt="{owned.ptype}" ps="{part.get("ps", 0)}" sl="10000"/>'
        )

    def part_effects_summary(self, part: dict[str, Any]) -> str:
        eff = part.get("effects") or {}
        bits = []
        if eff.get("torque_pct"):
            bits.append(f"+{float(eff['torque_pct']) * 100:.1f}% torque")
        if eff.get("redline_add"):
            bits.append(f"+{int(float(eff['redline_add']))} RPM redline")
        if eff.get("weight_lb"):
            bits.append(f"{float(eff['weight_lb']):+.0f} lb weight")
        if eff.get("grip_add"):
            bits.append(f"+{float(eff['grip_add']) * 100:.1f}% launch grip")
        if eff.get("compression"):
            bits.append(f"{float(eff['compression']):+.2f} compression level")
        if eff.get("disp_add"):
            bits.append(f"{float(eff['disp_add']):+.1f} L displacement")
        if eff.get("air_flow_add"):
            bits.append(f"+{float(eff['air_flow_add']):g} airflow limit")
        if eff.get("fuel_flow_add"):
            bits.append(f"+{float(eff['fuel_flow_add']):g} fuel flow limit")
        if eff.get("turbo_flow"):
            bits.append(f"{float(eff['turbo_flow']):g} max airflow")
        if eff.get("max_psi"):
            bits.append(f"+{float(eff['max_psi']):g} psi max boost")
        if eff.get("default_psi"):
            bits.append(f"{float(eff['default_psi']):g} psi base boost")
        if eff.get("air_hpi"):
            bits.append(f"+{float(eff['air_hpi']) * 100:.1f}% system power")
        for key, label in (("piston_dur", "piston"), ("rod_dur", "rod"), ("valve_dur", "valve"),
                           ("gasket_dur", "head gasket"), ("block_dur", "block")):
            if eff.get(key):
                bits.append(f"{float(eff[key]):+g} {label} durability")
        return ", ".join(bits)

    def part_description(self, part: dict[str, Any]) -> str:
        if part.get("desc"):
            return str(part["desc"])
        eff = self.part_effects_summary(part)
        if eff:
            return f"{part['name']}. Mock tuning part. Effects while installed: {eff}."
        return f"{part['name']}. Mock tuning part. No effect on the mock race model yet; visual or maintenance item."

    # --- XML builders ---

    def part_categories_xml(self) -> str:
        # ShopMenu2 / GaragePartMenu read flat <cat> nodes: i, pi (parent),
        # n (name), c (1 = has children), s (store type, "0" = parts),
        # cl (dot colour), p/pp availability (recomputed by the client).
        # Each node carries <r> requirements and <k> conflicts as children:
        # getPartReqsAndCons uses node.firstChild and node.childNodes[1].
        out = []
        for g in self.groups:
            out.append(
                f'<cat i="{g["id"]}" pi="0" n="{xml_escape(g["name"])}" c="1" s="0" cl="{g["color"]}" p="0" pp="0"><r/><k/></cat>'
            )
        for c in self.part_cats:
            reqs = "".join(f'<c i="{int(x)}"/>' for x in c.get("req", []))
            cons = "".join(f'<c i="{int(x)}"/>' for x in c.get("conflicts", []))
            out.append(
                f'<cat i="{c["id"]}" pi="{c["group"]}" n="{xml_escape(c["name"])}" c="0" s="0" p="0" pp="0">'
                f'<r>{reqs}</r><k>{cons}</k></cat>'
            )
        return "<partCats>" + "".join(out) + "</partCats>"

    def parts_catalog_xml(self, only_type: str | None = None) -> str:
        out = []
        for p in self.parts_catalog:
            if p.get("stock"):
                continue  # factory internals are never sold
            if only_type is not None and p["ptype"] != only_type:
                continue
            di = int(p.get("di", 0) or 0)
            out.append(
                f'<p i="{p["id"]}" pi="{p["cat"]}" t="{p["ptype"]}" n="{xml_escape(p["name"])}" p="{p["cash"]}" '
                f'pp="{p["points"]}" l="{p["lid"]}" b="{p["brand"]}" di="{di}" pdi="{di}" '
                f'ps="{p.get("ps", 0)}" cc="{p.get("cc", "0")}" pvid="0" mo="{int(p.get("mo", 0) or 0)}" '
                f'bn="{xml_escape(p.get("bn", ""))}" mn="{xml_escape(p.get("mn", p["name"]))}"/>'
            )
        return "<parts>" + "".join(out) + "</parts>"

    def wheels_tires_catalog_xml(self) -> str:
        """getallwheelstires reply d: the Tires & Wheels shop catalog (categories 13 and 14 only).

        The stock Tires shop (DefineSprite_3813) builds its own wheelCatXML (Tires, Wheels) and
        ShopMenu2CPR groups parts by the bn (brand name) and mn (model name) attributes, so the
        catalog has to carry those names in addition to the usual part fields."""
        out = []
        for p in self.parts_catalog:
            if p.get("stock") or int(p["cat"]) not in (13, 14):
                continue
            di = int(p.get("di", 0) or 0)
            out.append(
                f'<p i="{p["id"]}" pi="{p["cat"]}" t="{p["ptype"]}" n="{xml_escape(p["name"])}" p="{p["cash"]}" '
                f'pp="{p["points"]}" l="{p["lid"]}" b="{p["brand"]}" di="{di}" pdi="{di}" '
                f'ps="{p.get("ps", 0)}" cc="{p.get("cc", "0")}" pvid="0" mo="{int(p.get("mo", 0) or 0)}" '
                f'bn="{xml_escape(p.get("bn", p["name"]))}" mn="{xml_escape(p.get("mn", p["name"]))}"/>'
            )
        return "<parts>" + "".join(out) + "</parts>"

    def wheels_tires_owned_xml(self) -> str:
        """getallwheelstires reply d1: the player's owned, uninstalled wheels and tires."""
        nodes = []
        for o in self.owned_parts:
            p = self.parts_by_id.get(o.part_id)
            if not p or p.get("stock") or int(p["cat"]) not in (13, 14) or o.installed:
                continue
            nodes.append(f'<p i="{o.part_id}" t="{o.ptype}"/>')
        return "<owned>" + "".join(nodes) + "</owned>"

    def owned_uninstalled_xml(self, only_type: str | None = None) -> str:
        # getallparts reply field d1: parts the player already owns (the shop
        # menu marks them "(installed)" from the car XML or "(own)" from here).
        nodes = "".join(
            f'<p i="{o.part_id}" t="{o.ptype}"/>'
            for o in self.owned_parts
            if o.part_id in self.parts_by_id and not self.parts_by_id[o.part_id].get("stock")
            and (only_type is None or o.ptype == only_type)
        )
        if only_type in (None, "m"):
            nodes += "".join(
                f'<p i="{e.catalog_id}" t="m"/>' for e in self.engines
                if e.catalog_id is not None and e.catalog_id in self.parts_by_id
            )
        return "<owned>" + nodes + "</owned>"

    def engine_trade_in(self, engine: Engine) -> int:
        """Trade-in for a spare crate engine (50% of the catalog cash price); factory engines cannot be traded alone."""
        if engine.catalog_id is None:
            return 0
        p = self.parts_by_id.get(engine.catalog_id)
        if not p or p["ptype"] != "m":
            return 0
        return self.trade_in_value(p)

    def parts_bin_xml(self, car_id: int | None = None, spare_only: bool = False) -> str:
        nodes = []
        for o in self.owned_parts:
            p = self.parts_by_id.get(o.part_id)
            if not p or p.get("stock"):
                continue
            if o.ptype == "c":
                on_car = o.installed and o.car_id == car_id
            elif o.ptype == "e":
                eng = self.engines_by_id.get(o.engine_id) if (o.installed and o.engine_id is not None) else None
                on_car = bool(eng is not None and eng.car_id == car_id)
            else:
                continue
            if spare_only:
                if o.installed:
                    continue
            elif o.installed and not on_car:
                continue
            di = int(p.get("di", 0) or 0)
            color = o.color if len(str(o.color)) == 6 else "0"
            in_flag = 1 if (o.installed and not spare_only) else 0
            nodes.append(
                f'<p ai="{o.ai}" i="{p["id"]}" pi="{p["cat"]}" t="{o.ptype}" pt="{o.ptype}" n="{xml_escape(p["name"])}" '
                f'p="{self.trade_in_value(p)}" di="{di}" pdi="{di}" ps="{p.get("ps", 0)}" cc="{color}" '
                f'in="{in_flag}"/>'
            )
        # Whole engines: spare engines in Spare Parts; the fitted engine + spares in Car Parts.
        for e in self.engines:
            if spare_only:
                if e.car_id is not None:
                    continue
                in_flag = 0
            else:
                if e.car_id is not None and e.car_id != car_id:
                    continue
                in_flag = 1 if e.car_id == car_id else 0
            prod = self.parts_by_id.get(e.catalog_id) if e.catalog_id is not None else None
            cat_id = prod["cat"] if prod else self.engine_cat
            nodes.append(
                f'<p ai="{e.aeid}" i="{prod["id"] if prod else 0}" pi="{cat_id}" t="m" pt="m" '
                f'n="{xml_escape(e.name)}" p="{self.engine_trade_in(e)}" di="0" pdi="0" ps="0" cc="0" in="{in_flag}"/>'
            )
        return "<partsBin>" + "".join(nodes) + "</partsBin>"

    @staticmethod
    def check_xml(s: int, messages: list[str] | None = None) -> str:
        body = "".join(f"<r>{xml_escape(m)}</r>" for m in (messages or []))
        return f'<n2 s="{s}">{body}</n2>'

    def effective_part_cats(self, car: Car) -> set[int]:
        return {self.parts_by_id[o.part_id]["cat"] for o in self.installed_parts(car.i) if o.part_id in self.parts_by_id}

    def try_install_locked(self, owned: OwnedPart, car: Car, from_buy: bool = False) -> str:
        """Install an owned part on a garage car (car part on the car, engine part on its engine)."""
        part = self.parts_by_id.get(owned.part_id)
        if not part or part.get("stock"):
            return self.check_xml(-1, ["Unknown part."])
        if owned.ptype == "e":
            engine = self.engine_for_car(car.i)
            if engine is None:
                return self.check_xml(-1, ["Unknown engine."])
            if owned.installed and owned.engine_id == engine.aeid:
                return self.check_xml(0)
            if owned.installed:
                # Moving a part that sits on another engine: that engine gets a stock internal back.
                prev = self.engines_by_id.get(owned.engine_id) if owned.engine_id is not None else None
                owned.installed = False
                owned.engine_id = None
                if prev is not None:
                    self._ensure_stock_internals_locked(prev)
            # One part per engine category: the current tuned part goes to spare, a stock part is discarded.
            self._clear_engine_slot_locked(engine, part["cat"])
            owned.installed = True
            owned.engine_id = engine.aeid
            owned.car_id = None
            return self.check_xml(1)
        if owned.ptype != "c":
            return self.check_xml(-1, ["Unknown part."])
        if owned.installed and owned.car_id == car.i:
            return self.check_xml(0)
        sys_type = self.system_type_of_part(part)
        if sys_type:
            engine = self.engine_for_car(car.i)
            cur_et = engine.et if engine else 1
            if from_buy:
                # Bought in the showroom: land in spare parts; the turbo /
                # supercharger wizard in the garage installs the whole system.
                return self.check_xml(-2, [f"Part of a {self.system_label(sys_type)} system. Install the complete system from your garage."])
            if cur_et != sys_type:
                return self.check_xml(-2, [f"Requires a complete {self.system_label(sys_type)} system from your garage."])
        installed = [o for o in self.owned_parts
                     if o.ptype == "c" and o.installed and o.car_id == car.i and o.part_id in self.parts_by_id and o is not owned]
        cats = {self.parts_by_id[o.part_id]["cat"] for o in installed}
        cat_def = self.part_cats_by_id.get(part["cat"], {})
        missing = [c for c in cat_def.get("req", []) if c not in cats]
        if missing:
            return self.check_xml(-2, [f"Requires: {self.category_name(c)}" for c in missing])
        clash = [c for c in cat_def.get("conflicts", []) if c in cats]
        if clash:
            names = []
            for c in clash:
                for o in installed:
                    p2 = self.parts_by_id.get(o.part_id)
                    if p2 and p2["cat"] == c:
                        names.append(p2["name"])
            return self.check_xml(-1, names or [f"Conflicts with: {self.category_name(c)}" for c in clash])
        # One part per category: the current part in this slot goes to spare parts.
        for o in installed:
            p2 = self.parts_by_id.get(o.part_id)
            if p2 and p2["cat"] == part["cat"]:
                o.installed = False
                o.car_id = None
        owned.installed = True
        owned.car_id = car.i
        owned.engine_id = None
        if int(part.get("cat", 0)) == nitrous_mod.NITROUS_TANK_CAT:
            tank = float((part.get("effects") or {}).get("nitrous_tank", 0.0) or 0.0)
            prev_bottle = int(car.extra.get("nitrous_bottle", 0) or 0)
            if tank > 0:
                # A bought or different bottle starts full; reinstalling the same bottle keeps its fuel.
                if from_buy or prev_bottle != int(part["id"]) or "nitrous" not in car.extra:
                    car.extra["nitrous"] = tank
                car.extra["nitrous_bottle"] = int(part["id"])
        return self.check_xml(1)

    def try_uninstall_locked(self, owned: OwnedPart, car: Car) -> str:
        part = self.parts_by_id.get(owned.part_id)
        if not part:
            return self.check_xml(-1, ["Unknown part."])
        if owned.ptype == "e":
            engine = self.engine_for_car(car.i)
            if engine is None or not owned.installed or owned.engine_id != engine.aeid:
                return self.check_xml(0)
            if part.get("stock"):
                return self.check_xml(-1, ["Factory parts cannot be uninstalled."])
            owned.installed = False
            owned.engine_id = None
            self._ensure_stock_internals_locked(engine)
            return self.check_xml(1)
        if owned.ptype != "c" or not owned.installed or owned.car_id != car.i:
            return self.check_xml(0)
        sys_type = self.system_type_of_part(part)
        if sys_type:
            return self.check_xml(-1, [f"Uninstall the complete {self.system_label(sys_type)} system with the garage wizard."])
        # Other installed car parts on this car that require this part's category.
        dependents = []
        for o in self.owned_parts:
            if o is owned or o.ptype != "c" or not o.installed or o.car_id != car.i:
                continue
            p2 = self.parts_by_id.get(o.part_id)
            if not p2:
                continue
            if part["cat"] in self.part_cats_by_id.get(p2["cat"], {}).get("req", []):
                dependents.append(f"{p2['name']} requires {self.category_name(part['cat'])}")
        if dependents:
            return self.check_xml(-1, dependents)
        owned.installed = False
        owned.car_id = None
        return self.check_xml(1)

    def buy_part_locked(self, pid: int, pt: str, car: Car | None, car_id: int, expect: str | None = None) -> tuple[str, str]:
        """Buy a catalog part and auto-install it; returns (install_xml, purchase_xml)."""
        part = self.parts_by_id.get(pid)
        if not part or part.get("stock") or (expect is not None and part["ptype"] != expect):
            return self.check_xml(0), self.check_xml(0)
        if any(o.part_id == pid and not self.parts_by_id.get(o.part_id, {}).get("stock") for o in self.owned_parts):
            log("HTTP buypart already owned", pid)
            return self.check_xml(0), self.check_xml(0)
        if pt not in ("m", "p"):
            return self.check_xml(0), self.check_xml(-2)
        if car is None:
            code = -6 if parse_int(car_id, -1) in self.impounded else -8
            return self.check_xml(0), self.check_xml(code)
        if int(part.get("mo", 0) or 0) == 1 and not self.member:
            log("HTTP buypart members only", pid, part["name"])
            return self.check_xml(0), self.check_xml(-1)
        if pt == "m":
            # Cash works only at shops in or below the player's home tier.
            if int(part.get("lid", 100)) > self.lid:
                return self.check_xml(0), self.check_xml(-5)
            cost = int(part.get("cash", 0))
            if self.money < cost:
                return self.check_xml(0), self.check_xml(-3)
            self.money -= cost
            balance = self.money
            s_pay = 2
        else:
            cost = int(part.get("points", 0))
            if cost < 0:
                return self.check_xml(0), self.check_xml(-2)
            if self.points < cost:
                return self.check_xml(0), self.check_xml(-3)
            self.points -= cost
            balance = self.points
            s_pay = 1
        default_color = norm_hex(part.get("cc", "0")) or "0"
        owned = self._new_owned_locked(part, color=default_color)
        install_xml = self.try_install_locked(owned, car, from_buy=True)
        s_inst = int(re.search(r's="(-?\d+)"', install_xml).group(1))
        purchase_xml = f'<n2 s="{s_pay}" b="{balance}" ai="{owned.ai}"/>'
        log("HTTP buypart", part["name"], "ai", owned.ai, "type", owned.ptype, "pt", pt, "cost", cost,
            "balance", balance, "install s", s_inst)
        return install_xml, purchase_xml

    def buy_engine_part_locked(self, pid: int, pt: str) -> str:
        """Engine-internals shopping (ebep): buy a t='e' part into the garage, no auto-install."""
        part = self.parts_by_id.get(pid)
        if not part or part["ptype"] != "e" or part.get("stock"):
            return self.check_xml(0)
        if any(o.part_id == pid and not self.parts_by_id.get(o.part_id, {}).get("stock") for o in self.owned_parts):
            log("HTTP ebep already owned", pid)
            return self.check_xml(0)
        if int(part.get("mo", 0) or 0) == 1 and not self.member:
            return self.check_xml(-1)
        if pt not in ("m", "p"):
            return self.check_xml(-2)
        if pt == "m":
            if int(part.get("lid", 100)) > self.lid:
                return self.check_xml(-5)
            cost = int(part.get("cash", 0))
            if self.money < cost:
                return self.check_xml(-3)
            self.money -= cost
            balance = self.money
            s_pay = 2
        else:
            cost = int(part.get("points", 0))
            if cost < 0:
                return self.check_xml(-2)
            if self.points < cost:
                return self.check_xml(-3)
            self.points -= cost
            balance = self.points
            s_pay = 1
        default_color = norm_hex(part.get("cc", "0")) or "0"
        owned = self._new_owned_locked(part, color=default_color)
        log("HTTP ebep", part["name"], "ai", owned.ai, "pt", pt, "cost", cost, "balance", balance)
        return f'<n2 s="{s_pay}" b="{balance}"/>'

    # --- Whole engines: crate-engine products, swapping, trading in --------

    def new_crate_engine_locked(self, product: dict[str, Any]) -> Engine:
        """Create a spare crate engine from a type 'm' catalog product (with factory stock internals)."""
        spec = self.finish_engine_spec({**dict(product.get("spec") or {}), "ei": int(product.get("ei", 2) or 2)})
        engine = Engine(
            aeid=self.next_engine_id, car_id=None, et=1, ei=int(spec.get("ei", 2)), name=str(product["name"]),
            spec=spec, catalog_id=int(product["id"]),
        )
        self.next_engine_id += 1
        self.engines.append(engine)
        self.engines_by_id[engine.aeid] = engine
        self._ensure_stock_internals_locked(engine)
        return engine

    def buy_engine_locked(self, eid: int, pt: str, car: Car | None, car_id: int) -> tuple[str, str]:
        """buyengine: buy a whole crate engine (catalog type 'm') and install it in the selected car."""
        part = self.parts_by_id.get(eid)
        if not part or part["ptype"] != "m" or part.get("stock"):
            return self.check_xml(0), self.check_xml(0)
        if car is None:
            return self.check_xml(0), self.check_xml(-6 if car_id in self.impounded else -8)
        if pt not in ("m", "p"):
            return self.check_xml(0), self.check_xml(-2)
        if pt == "m":
            if int(part.get("lid", 100)) > self.lid:
                return self.check_xml(0), self.check_xml(-5)
            cost = int(part.get("cash", 0))
            if self.money < cost:
                return self.check_xml(0), self.check_xml(-3)
            self.money -= cost
            balance = self.money
            s_pay = 2
        else:
            cost = int(part.get("points", 0))
            if cost < 0:
                return self.check_xml(0), self.check_xml(-2)
            if self.points < cost:
                return self.check_xml(0), self.check_xml(-3)
            self.points -= cost
            balance = self.points
            s_pay = 1
        old = self.engine_for_car(car.i)
        new = self.new_crate_engine_locked(part)
        # The forced-induction kit (car parts) stays on the car, so the new engine takes over its system type.
        new.et = old.et if old is not None else 1
        new.car_id = car.i
        car.ae = new.aeid
        if old is not None:
            old.car_id = None
        purchase = f'<n2 s="{s_pay}" b="{balance}" ai="{new.aeid}"/>'
        log("HTTP buyengine", part["name"], "new engine", new.aeid, "old engine", old.aeid if old else None,
            "pt", pt, "cost", cost, "balance", balance)
        return self.check_xml(1), purchase

    def swap_engine_locked(self, aeid_raw: Any, acid_raw: Any) -> str:
        """swapengine: fit a spare engine directly (keeps each engine's fitted internal parts); charges the swap fee."""
        spare = self.engines_by_id.get(parse_int(aeid_raw, -1))
        acid = parse_int(acid_raw, -1)
        car = self.find_car(acid)
        if car is None:
            return self.check_xml(-4 if acid in self.impounded else -6)
        if spare is None or spare.car_id is not None:
            return self.check_xml(-1, ["Engine not found."])
        old = self.engine_for_car(car.i)
        if old is not None and old.aeid == spare.aeid:
            return self.check_xml(0)
        fee = int(self.pricing.get("swap_engine_fee", 100))
        if self.money < fee:
            return self.check_xml(-2, [f"You need ${fee} to swap an engine."])
        self.money -= fee
        if old is not None:
            old.car_id = None
        car_system = old.et if old is not None else 1
        spare.car_id = car.i
        spare.et = car_system
        car.ae = spare.aeid
        log("HTTP swapengine car", car.i, "engine", spare.aeid, "old engine", old.aeid if old else None, "fee", fee, "money", self.money)
        return f'<n2 s="1" b="{self.money}"></n2>'

    def sell_engine_locked(self, aeid_raw: Any) -> tuple[int, int]:
        """sellengine: trade in a spare crate engine together with its fitted tuned internals."""
        engine = self.engines_by_id.get(parse_int(aeid_raw, -1))
        if engine is None:
            return -1, 0
        if engine.car_id is not None:
            return 0, 0
        price = self.engine_trade_in(engine)
        if price <= 0:
            return 0, 0
        for o in self.engine_installed_parts(engine.aeid):
            p = self.parts_by_id.get(o.part_id)
            if p:
                price += self.trade_in_value(p)
        # Remove internals fitted to this engine (stock + tuned) and uninstalled factory stock leftovers.
        remove: set[int] = set()
        for o in self.owned_parts:
            p = self.parts_by_id.get(o.part_id)
            if o.ptype != "e" or not p:
                continue
            if o.installed and o.engine_id == engine.aeid:
                remove.add(id(o))
            elif not o.installed and p.get("stock"):
                remove.add(id(o))
        self.owned_parts = [o for o in self.owned_parts if id(o) not in remove]
        self.engines.remove(engine)
        self.engines_by_id.pop(engine.aeid, None)
        self.money += price
        log("HTTP sellengine aeid", engine.aeid, engine.name, "->", price, "money", self.money)
        return 1, self.money

    def sell_engine_part_locked(self, aepid_raw: Any) -> tuple[int, int]:
        """sellenginepart: trade in one uninstalled tuned engine-internal part."""
        owned = self.find_owned(aepid_raw)
        if owned is None:
            return -1, 0
        part = self.parts_by_id.get(owned.part_id)
        if owned.ptype != "e" or part is None:
            return -1, 0
        if owned.installed or part.get("stock"):
            return 0, 0
        self.money += self.trade_in_value(part)
        self.owned_parts.remove(owned)
        log("HTTP sellenginepart ai", owned.ai, part["name"], "money", self.money)
        return 1, self.money

    # --- Forced induction system wizard -------------------------------------

    def engines_xml(self) -> str:
        """egue reply: one <e> per engine in the garage (i = account engine id, ei = image id, n = name)."""
        nodes = []
        for car in self.cars:
            eng = self.engine_for_car(car.i)
            if eng is None:
                continue
            nodes.append(f'<e i="{eng.aeid}" ei="{eng.ei}" n="{xml_escape(eng.name)}"/>')
        return "<engines>" + "".join(nodes) + "</engines>"

    def get_system_parts_xml(self, car: Car, etid: int) -> str | None:
        """getsystemparts reply: one <s> per system category with the owned options as children."""
        cats = self.systems.get(etid)
        if cats is None:
            return None
        installed_here = {o.ai for o in self.installed_parts(car.i)}
        parts = []
        for cid in cats:
            options = [o for o in self.owned_parts
                       if o.part_id in self.parts_by_id and self.parts_by_id[o.part_id]["cat"] == cid]
            # The part already in this car comes first so it becomes the default <sid>.
            options.sort(key=lambda o: (0 if o.ai in installed_here else 1, o.ai))
            opts_xml = []
            for o in options:
                p = self.parts_by_id[o.part_id]
                summary = self.part_effects_summary(p) or "Cosmetic / no effect on the mock engine"
                opts_xml.append(
                    f'<s ai="{o.ai}" i="{p["id"]}" pi="{cid}" n="{xml_escape(p["name"])}">{xml_escape(summary)}</s>'
                )
            parts.append(
                f'<c i="{cid}" n="{xml_escape(self.category_name(cid))}">' + "".join(opts_xml) + "</c>"
            )
        # AS2 XML.firstChild is the root element itself, so the categories are
        # the direct children of the root <n2> (no extra wrapper).
        return "<n2>" + "".join(parts) + "</n2>"

    def system_swap_locked(self, car: Car, etid: int, aepids: list[int]) -> str:
        """Install a complete forced-induction system (or return to NA headers); returns result XML."""
        engine = self.engine_for_car(car.i)
        if engine is None:
            return self.check_xml(-12)
        target = self.systems.get(etid)
        if not target:
            return self.check_xml(-1, ["Incomplete parts for this system."])
        chosen: list[OwnedPart] = []
        seen_cats: dict[int, OwnedPart] = {}
        for ai in aepids:
            o = self.find_owned(ai)
            if o is None:
                return self.check_xml(-1, ["Incomplete parts for this system."])
            p = self.parts_by_id.get(o.part_id)
            if p is None or p["cat"] not in target or p["cat"] in seen_cats:
                return self.check_xml(-1, ["Incomplete parts for this system."])
            seen_cats[p["cat"]] = o
            chosen.append(o)
        if any(c not in seen_cats for c in target):
            return self.check_xml(-1, ["Incomplete parts for this system."])
        if etid in (2, 3):
            drop_cats = set(self.systems.get(1, [])) | set(self.systems.get(3 if etid == 2 else 2, []))
        else:
            drop_cats = set(self.systems.get(2, [])) | set(self.systems.get(3, []))
        for o in list(self.installed_parts(car.i)):
            if o in chosen:
                continue
            p = self.parts_by_id.get(o.part_id)
            if p and p["cat"] in drop_cats:
                o.installed = False
                o.car_id = None
        for o in chosen:
            p = self.parts_by_id[o.part_id]
            for other in list(self.installed_parts(car.i)):
                if other is o:
                    continue
                p2 = self.parts_by_id.get(other.part_id)
                if p2 and p2["cat"] == p["cat"]:
                    other.installed = False
                    other.car_id = None
        for o in chosen:
            o.installed = True
            o.car_id = car.i
        old_et = engine.et
        engine.et = etid
        if etid == 1 or etid != old_et:
            engine.boost = -1
        log("HTTP systemswap car", car.i, "et", old_et, "->", etid, "parts", [o.ai for o in chosen])
        return self.check_xml(1)

    # --- Engine swap wizard (esst / esfi): choose the internal parts for a spare engine ---

    def get_engine_swap_parts_xml(self, spare: Engine) -> str:
        """esst reply body: one <c> slot per engine-internal category.
        Options = the spare engine's own fitted part (default) plus tuned parts owned as spares,
        fitted to the spare engine, or fitted to the engine currently in the selected car."""
        car = next((c for c in self.cars if c.sel), None) or (self.cars[0] if self.cars else None)
        old = self.engine_for_car(car.i) if car is not None else None
        parts = []
        for cid in self.internals_cats:
            opts: list[tuple[int, OwnedPart]] = []
            for o in self.owned_parts:
                if o.ptype != "e":
                    continue
                p = self.parts_by_id.get(o.part_id)
                if not p or p["cat"] != cid:
                    continue
                if o.installed and o.engine_id == spare.aeid:
                    opts.append((0, o))                      # spare engine's own part -> default <sid>
                elif not p.get("stock") and (not o.installed or (old is not None and o.engine_id == old.aeid)):
                    opts.append((1 if (o.installed and old is not None and o.engine_id == old.aeid) else 2, o))
            opts.sort(key=lambda t: (t[0], t[1].ai))
            opts_xml = []
            for _, o in opts:
                p = self.parts_by_id[o.part_id]
                summary = self.part_effects_summary(p) or ("Factory stock part" if p.get("stock") else "No effect on the mock engine")
                opts_xml.append(
                    f'<s ai="{o.ai}" i="{p["id"]}" pi="{cid}" n="{xml_escape(p["name"])}">{xml_escape(summary)}</s>'
                )
            parts.append(f'<c i="{cid}" n="{xml_escape(self.category_name(cid))}">' + "".join(opts_xml) + "</c>")
        return "<n2>" + "".join(parts) + "</n2>"

    def engine_swap_finish_locked(self, acid_raw: Any, aeid_raw: Any, aepids: list[int]) -> str:
        """esfi: fit the spare engine into the car, carrying over the chosen internal parts.
        Returns result XML (the handler wraps a success payload as the reply's d)."""
        acid = parse_int(acid_raw, -1)
        car = self.find_car(acid)
        if car is None:
            return self.check_xml(-7 if acid in self.impounded else -1)
        spare = self.engines_by_id.get(parse_int(aeid_raw, -1))
        old = self.engine_for_car(car.i)
        if spare is None or spare.car_id is not None or old is None or spare.aeid == old.aeid:
            return self.check_xml(-2, ["Engine not found."])
        chosen: dict[int, OwnedPart] = {}
        for ai in aepids:
            o = self.find_owned(ai)
            p = self.parts_by_id.get(o.part_id) if o is not None else None
            if o is None or p is None or o.ptype != "e" or p["cat"] not in self.internals_cats or p["cat"] in chosen:
                return self.check_xml(-3, ["Those parts cannot be used on this engine."])
            if p.get("stock"):
                if not (o.installed and o.engine_id == spare.aeid):
                    return self.check_xml(-3, ["Those parts cannot be used on this engine."])
            elif o.installed and o.engine_id not in (spare.aeid, old.aeid):
                return self.check_xml(-3, ["Those parts cannot be used on this engine."])
            chosen[p["cat"]] = o
        if any(cid not in chosen for cid in self.internals_cats):
            return self.check_xml(-4, ["Missing parts for the engine swap."])
        # Swap the engines (the forced-induction kit stays with the car -> system type follows the car).
        old.car_id = None
        spare.car_id = car.i
        spare.et = old.et
        car.ae = spare.aeid
        for cid, o in chosen.items():
            for cur in self.engine_installed_parts(spare.aeid, include_stock=True):
                p = self.parts_by_id.get(cur.part_id)
                if cur is o or not p or p["cat"] != cid:
                    continue
                if p.get("stock"):
                    self.owned_parts.remove(cur)
                else:
                    cur.installed = False
                    cur.engine_id = None
        for o in chosen.values():
            o.installed = True
            o.engine_id = spare.aeid
            o.car_id = None
        self._ensure_stock_internals_locked(old)
        log("HTTP esfi car", car.i, "engine", spare.aeid, "old engine", old.aeid, "parts", sorted(o.ai for o in chosen.values()))
        return f'<n2 ae="{spare.aeid}" et="{spare.et}"/>'

    def sell_part_locked(self, ai: Any) -> tuple[int, int]:
        owned = self.find_owned(ai)
        if owned is None:
            return -1, 0
        part = self.parts_by_id.get(owned.part_id)
        if not part or part.get("stock"):
            return -1, 0
        if owned.installed:
            return 0, 0
        self.money += self.trade_in_value(part)
        self.owned_parts.remove(owned)
        return 1, self.money

    def _spare_sale_engines(self) -> list[Engine]:
        return [e for e in self.engines if e.car_id is None and self.engine_trade_in(e) > 0]

    def engine_sale_value(self, engine: Engine) -> int:
        total = self.engine_trade_in(engine)
        for o in self.engine_installed_parts(engine.aeid):
            p = self.parts_by_id.get(o.part_id)
            if p and not p.get("stock"):
                total += self.trade_in_value(p)
        return total

    def spare_parts_total(self) -> int:
        total = 0
        for o in self.owned_parts:
            if not o.installed:
                p = self.parts_by_id.get(o.part_id)
                if p and not p.get("stock"):
                    total += self.trade_in_value(p)
        total += sum(self.engine_sale_value(e) for e in self._spare_sale_engines())
        return total

    def sell_all_spare_locked(self) -> tuple[int, int]:
        total = 0
        keep = []
        for o in self.owned_parts:
            p = self.parts_by_id.get(o.part_id)
            if not o.installed and p and not p.get("stock"):
                total += self.trade_in_value(p)
            else:
                keep.append(o)
        self.owned_parts = keep
        sale_engines = self._spare_sale_engines()
        for e in sale_engines:
            total += self.engine_sale_value(e)
        ids = {e.aeid for e in sale_engines}
        self.owned_parts = [o for o in self.owned_parts if not (o.ptype == "e" and o.installed and o.engine_id in ids)]
        self.engines = [e for e in self.engines if e.aeid not in ids]
        self.engines_by_id = {e.aeid: e for e in self.engines}
        self.money += total
        return 1, self.money

    # --- Paint shop ---

    def paint_categories_inner_xml(self) -> str:
        cfg = self.paint_cfg
        out = []
        for loc in self.locations:
            lid = int(loc["lid"])
            out.append(f'<pc i="-2" l="{lid}" p="{cfg["full"]["cash"]}" pp="{cfg["full"]["points"]}">Full car paint job</pc>')
            out.append(f'<pc i="-1" l="{lid}" p="{cfg["main"]["cash"]}" pp="{cfg["main"]["points"]}">Main Body</pc>')
            for pc in cfg["panel_categories"]:
                out.append(f'<pc i="{pc["id"]}" l="{lid}" p="{cfg["panel"]["cash"]}" pp="{cfg["panel"]["points"]}">{xml_escape(pc["name"])}</pc>')
        return "".join(out)

    def paint_categories_xml(self) -> str:
        return "<paintCats>" + self.paint_categories_inner_xml() + "</paintCats>"

    def paints_inner_xml(self) -> str:
        out = []
        for loc in self.locations:
            lid = int(loc["lid"])
            for hx in self.paint_cfg["palette"]:
                out.append(f'<paint l="{lid}" c="{hx}"/>')
        return "".join(out)

    def paints_xml(self) -> str:
        return "<paints>" + self.paints_inner_xml() + "</paints>"

    def buy_paint_locked(self, car_id: Any, spec: str, pt: str) -> tuple[int, int]:
        """Apply a buypaint request; returns (s, balance). s>0: 2 = cash, 1 = points."""
        cfg = self.paint_cfg
        acid = parse_int(car_id, -1)
        car = self.find_car(acid)
        if car is None:
            return (-3 if acid in self.impounded else -5), 0
        if pt not in ("m", "p"):
            return 0, 0
        # The client sends comma-separated "category~color" jobs, escaped once:
        # p=-2~4FC3F7  or  p=-2~4FC3F7,-1~FF0000
        jobs_in = [x for x in str(spec).split(",") if x != ""]
        if not jobs_in:
            return -1, 0
        palette = set(cfg.get("palette", []))
        installed = {self.parts_by_id[o.part_id]["cat"]: o for o in self.installed_parts(car.i) if o.part_id in self.parts_by_id}
        jobs: list[tuple[int, str, int, int]] = []
        for item in jobs_in:
            bits = item.split("~")
            if len(bits) != 2:
                return -1, 0
            cat = parse_int(bits[0], -99)
            color = norm_hex(bits[1])
            if not color or color not in palette:
                log("HTTP buypaint rejected: bad color", bits[1])
                return -1, 0
            if cat == -2:
                price_c = cfg["full"]["cash"]
                price_p = cfg["full"]["points"]
            elif cat == -1:
                price_c = cfg["main"]["cash"]
                price_p = cfg["main"]["points"]
            elif cat in installed:
                price_c = cfg["panel"]["cash"]
                price_p = cfg["panel"]["points"]
            else:
                log("HTTP buypaint rejected: category not installed", cat)
                return -1, 0
            jobs.append((cat, color, price_c, price_p))
        total_c = sum(j[2] for j in jobs)
        total_p = sum(j[3] for j in jobs)
        if pt == "m":
            if self.money < total_c:
                return -2, 0
            self.money -= total_c
            balance = self.money
            s_pay = 2
        else:
            if self.points < total_p:
                return -2, 0
            self.points -= total_p
            balance = self.points
            s_pay = 1
        paintable = set(self.paint_cfg.get("paintable", []))
        for cat, color, _c, _p in jobs:
            if cat == -2:
                car.color = color
                for o in self.installed_parts(car.i):
                    p = self.parts_by_id.get(o.part_id)
                    if p and p["cat"] in paintable:
                        o.color = color
            elif cat == -1:
                car.color = color
            else:
                for o in self.installed_parts(car.i):
                    p = self.parts_by_id.get(o.part_id)
                    if p and p["cat"] == cat:
                        o.color = color
        log("HTTP buypaint car", car.i, "jobs", [(j[0], j[1]) for j in jobs], "pt", pt, "paid",
            total_c if pt == "m" else total_p, "balance", balance)
        return s_pay, balance

    # --- Selling a car ---

    def car_sell_price(self, car: Car) -> int:
        model = self.models_by_id.get(car.model, {})
        cash = float(model.get("cash", 0))
        price = cash * float(self.pricing.get("car_sell_rate", 0.6))
        # The client's sell dialog says the car is sold "with its currently
        # installed parts"; value them at the trade-in rate.
        for o in self.installed_parts(car.i):
            p = self.parts_by_id.get(o.part_id)
            if p:
                price += self.trade_in_value(p)
        return int(round(price))

    def sell_car_locked(self, acid: Any) -> tuple[int, int]:
        car = self.find_car(acid)
        if car is None:
            return -2, 0
        if car.extra.get("classified_locked"):
            return -3, 0
        if len(self.cars) <= 1:
            return -1, 0
        price = self.car_sell_price(car)
        # Installed parts go with the car: its car parts and everything fitted to its engine.
        eng = self.engine_for_car(car.i)
        self.owned_parts = [
            o for o in self.owned_parts
            if not ((o.ptype == "c" and o.installed and o.car_id == car.i)
                    or (o.ptype == "e" and eng is not None and o.installed and o.engine_id == eng.aeid))
        ]
        self.engines = [e for e in self.engines if e.car_id != car.i]
        self.engines_by_id = {e.aeid: e for e in self.engines}
        self.cars.remove(car)
        self.money += price
        if car.sel or not any(c.sel for c in self.cars):
            if self.cars:
                self.cars[0].sel = 1
        log("HTTP sellcar car", car.i, car.name, "for", price, "money", self.money)
        return 1, self.money

    # --- Dyno garage ------------------------------------------------------

    def max_boost(self, engine: Engine | None) -> int:
        """Maximum boost (psi) the fitted forced-induction hardware allows, from the client's engine XML <u>."""
        if engine is None or engine.et not in (2, 3) or engine.car_id is None:
            return 0
        car = self.find_car(engine.car_id)
        if car is None:
            return 0
        return int(self.vehicle_profile(car)["max_boost"])

    def buy_dyno_locked(self, acid: Any) -> tuple[int, int, str, list[float]]:
        """buydyno: charge a mock dyno session; returns (s, new_money, engine_xml, torque_values)."""
        acid_i = parse_int(acid, -1)
        car = self.find_car(acid_i)
        if car is None:
            return (-3 if acid_i in self.impounded else 0), 0, "", []
        cost = 0 if self.member else int(self.dyno_price)
        if self.money < cost:
            return -2, self.money, "", []
        self.money -= cost
        self.dyno_pulls += 1
        log("HTTP buydyno car", car.i, "cost", cost, "money", self.money)
        return 1, self.money, self.engine_xml(car), self.torque_values(car)

    def _tuning_car_engine(self, acid: Any) -> tuple[Car | None, Engine | None, int]:
        acid_i = parse_int(acid, -1)
        car = self.find_car(acid_i)
        if car is None:
            return None, None, (-2 if acid_i in self.impounded else -4)
        engine = self.engine_for_car(car.i)
        if engine is None:
            return None, None, -4
        return car, engine, 0

    def _car_has_cat(self, car: Car, cat: int) -> bool:
        return any(self.parts_by_id.get(o.part_id, {}).get("cat") == cat for o in self.installed_parts(car.i))

    def change_boost_locked(self, acid: Any, bs_raw: Any) -> int:
        car, engine, err = self._tuning_car_engine(acid)
        if car is None or engine is None:
            return err
        if not self._car_has_cat(car, 23) or engine.et not in (2, 3):
            return 1  # client: "No Controller"
        bs = parse_int(bs_raw, -999)
        if bs < 0 or bs > self.max_boost(engine):
            return -1
        engine.boost = bs
        log("HTTP changeboost car", car.i, "bs", bs)
        return 2

    def change_airfuel_locked(self, acid: Any, af_raw: Any) -> int:
        car, engine, err = self._tuning_car_engine(acid)
        if car is None or engine is None:
            return err
        if not self._car_has_cat(car, 26):
            return 1  # client: "No Controller"
        af = parse_int(af_raw, -999)
        if af < -5 or af > 5:
            return -1
        engine.chip = af
        log("HTTP changeairfuel car", car.i, "af", af)
        return 2

    def change_shift_rpm_locked(self, acid: Any, slr_raw: Any) -> tuple[int, int]:
        car, engine, err = self._tuning_car_engine(acid)
        if car is None or engine is None:
            return err, 0
        if not self._car_has_cat(car, 15):
            return 0, 0  # client: "No Indicator"
        slr = parse_int(slr_raw, -1)
        prof = self.vehicle_profile(car)
        if slr < 500 or slr > prof["redline"] + 500:
            return -1, 0
        engine.shift_rpm = slr
        log("HTTP changeshiftlightrpm car", car.i, "rpm", slr)
        return 1, slr

    def dev_update(self, payload: dict[str, Any]) -> tuple[bool, Any]:
        """Apply a debug patch to in-memory state, e.g. money, points, lid, cars."""
        with self.lock:
            try:
                for key in ("money", "points", "sc"):
                    if key in payload:
                        setattr(self, key, int(payload[key]))
                if "member" in payload:
                    self.member = bool(payload["member"])
                if "lid" in payload:
                    lid = int(payload["lid"])
                    if self.location(lid) is None:
                        return False, f"unknown lid {lid}"
                    self.lid = lid
                if payload.get("clear_impound"):
                    self.impounded.clear()
                if payload.get("reset_tournament"):
                    self.ct_run = None
                    self.ct_key = ""
                if payload.get("clear_cars"):
                    gone_cars = {c.i for c in self.cars}
                    gone_engines = {e.aeid for e in self.engines}
                    self.cars = []
                    self.engines = []
                    self.engines_by_id = {}
                    self.next_engine_id = 1
                    self.impounded.clear()
                    # Parts fitted to the removed cars/engines go away with them; spare parts stay.
                    self.owned_parts = [
                        o for o in self.owned_parts
                        if not ((o.ptype == "c" and o.installed and o.car_id in gone_cars)
                                or (o.ptype == "e" and o.installed and o.engine_id in gone_engines))
                    ]
                add = payload.get("add_car")
                add_list = [add] if add is not None else list(payload.get("add_cars") or [])
                for item in add_list:
                    if isinstance(item, (int, str)):
                        item = {"model": item}
                    mid = item.get("model", item.get("id"))
                    try:
                        car = self.make_car(int(mid), item.get("color"), bool(item.get("select")))
                    except (TypeError, ValueError):
                        car = None
                    if car is None:
                        return False, f"unknown model {mid}"
                if payload.get("select") is not None:
                    target = int(payload["select"])
                    if not any(c.i == target for c in self.cars):
                        return False, f"no car {target}"
                    for c in self.cars:
                        c.sel = 1 if c.i == target else 0
                if payload.get("reset_home"):
                    self.lid = 100
                if payload.get("reset_balance"):
                    self.money = 25000
                    self.points = 100
                if payload.get("clear_parts"):
                    # Factory stock internals fitted to existing engines stay; every other owned part and
                    # any leftover factory stock part is cleared.
                    live = {e.aeid for e in self.engines}
                    self.owned_parts = [
                        o for o in self.owned_parts
                        if o.ptype == "e" and o.installed and o.engine_id in live and self.parts_by_id.get(o.part_id, {}).get("stock")
                    ]
                    for e in self.engines:
                        self._ensure_stock_internals_locked(e)
                add_engines = payload.get("add_engines")
                if add_engines is None:
                    add_engines = list(payload.get("add_engine") or []) if isinstance(payload.get("add_engine"), list) else ([payload["add_engine"]] if payload.get("add_engine") is not None else [])
                for item in add_engines:
                    if isinstance(item, (int, str)):
                        item = {"part": item}
                    pid = parse_int(item.get("part", item.get("id")), -1)
                    prod = self.parts_by_id.get(pid)
                    if prod is None or prod["ptype"] != "m":
                        return False, f"unknown crate engine {item.get('part', item.get('id'))}"
                    self.new_crate_engine_locked(prod)
                add_parts = payload.get("add_part")
                if add_parts is None:
                    add_parts = list(payload.get("add_parts") or [])
                elif isinstance(add_parts, (dict, int, str)):
                    add_parts = [add_parts]
                for item in add_parts:
                    if isinstance(item, (int, str)):
                        item = {"id": item}
                    pid = parse_int(item.get("id", item.get("part")), -1)
                    part = self.parts_by_id.get(pid)
                    if part is None or part["ptype"] == "m" or part.get("stock"):
                        return False, f"unknown part {item.get('id', item.get('part'))}"
                    color = norm_hex(item.get("color", "")) or (norm_hex(part.get("cc", "0")) or "0")
                    owned = self._new_owned_locked(part, color=color)
                    if item.get("install", item.get("car") is not None):
                        target = item.get("car")
                        car = next((c for c in self.cars if c.sel), None) if target is None else self.find_car(target)
                        if car is None:
                            return False, f"unknown car {target}"
                        res = self.try_install_locked(owned, car)
                        if 's="1"' not in res:
                            self.owned_parts.remove(owned)
                            return False, f"part {pid} cannot be installed on car {car.i}: {res}"
                systems_patch = list(payload.get("systems") or [])
                if isinstance(payload.get("system"), dict):
                    systems_patch.append(payload["system"])
                for sp in systems_patch:
                    target = sp.get("car")
                    car = next((c for c in self.cars if c.sel), None) if target is None else self.find_car(target)
                    if car is None:
                        return False, f"unknown car {target}"
                    et = parse_int(sp.get("et"), -1)
                    ais: list[int] = []
                    for pidv in sp.get("parts", []):
                        pid = parse_int(pidv, -1)
                        owned = next((o for o in self.owned_parts if o.part_id == pid and not o.installed), None)
                        if owned is None:
                            owned = next((o for o in self.owned_parts if o.part_id == pid), None)
                        if owned is None:
                            return False, f"system part {pidv} is not owned (add it with add_parts first)"
                        ais.append(owned.ai)
                    res = self.system_swap_locked(car, et, ais)
                    if 's="1"' not in res:
                        return False, f"system patch failed: {res}"
                if isinstance(payload.get("wear"), dict) or "nitrous" in payload:
                    target = next((c for c in self.cars if c.sel), self.cars[0] if self.cars else None)
                    if payload.get("car") is not None:
                        target = self.find_car(payload.get("car"))
                        if target is None:
                            return False, f"unknown car {payload.get('car')}"
                    if target is not None:
                        if isinstance(payload.get("wear"), dict):
                            w = target.extra.setdefault("wear", {})
                            for k, v in payload["wear"].items():
                                if k in WEAR_KEYS:
                                    w[k] = max(0.0, min(100.0, float(v)))
                        if "nitrous" in payload:
                            nst = self.car_nitrous_state(target)
                            if nst["installed"]:
                                target.extra["nitrous"] = round(
                                    max(0.0, min(float(nst["tank"]), float(payload["nitrous"]))), 3)
                paints = payload.get("paint")
                for paint in ([paints] if isinstance(paints, dict) else list(paints or [])):
                    hx = norm_hex(paint.get("color"))
                    car = next((c for c in self.cars if c.sel), None) if paint.get("car") is None else self.find_car(paint.get("car"))
                    if car is None or not hx:
                        return False, "bad paint patch"
                    car.color = hx
            except (KeyError, TypeError, ValueError) as exc:
                return False, f"bad value: {exc}"
            return True, self._snapshot_locked()

    def reload_config(self) -> tuple[bool, Any]:
        """Reload game catalogs plus the separate player-sim server without restarting."""
        try:
            world = load_world()
            dealer = load_dealer()
            parts_cfg = load_parts()
            paints_cfg = load_paints()
            newplayer_cfg = load_newplayer()
            locations = sorted(world["locations"], key=lambda l: int(l["lid"]))
            models = list(dealer.get("models", []))
            categories = list(dealer.get("categories", []))
            models_by_id = {int(m["id"]): m for m in models}
            imp = world.get("impound", {})
            release_fee = int(imp.get("release_fee", 100))
            daily_fee = int(imp.get("daily_fee", 25))
            # The player simulation owns tournaments.json; reload it there first. If that
            # fails, leave the game catalogs untouched and report the error.
            self.sim.reload()
            sim_racers = [r for r in self.sim.players() if r.get("tournament", True)]
            sim_tournaments = {int(k): dict(v) for k, v in self.sim.tournaments().items()}
        except Exception as exc:
            return False, f"reload failed: {exc}"
        with self.lock:
            prev_models = self.models
            try:
                self._load_catalogs(parts_cfg, paints_cfg)
                self.models = models
                self.models_by_id = models_by_id
            except Exception as exc:
                # The edited files were inconsistent: keep the previous dealer model list.
                self.models = prev_models
                self.models_by_id = {int(m["id"]): m for m in prev_models}
                return False, f"reload failed: {exc}"
            self.world = world
            self.locations = locations
            self.dealer = dealer
            self.categories = categories
            self.impound_release_fee = release_fee
            self.impound_daily_fee = daily_fee
            self.newplayer = newplayer_cfg
            self.ct_racers = sim_racers
            self.ct_racers_by_id = {int(r["id"]): r for r in self.ct_racers}
            self.ct_racers_by_car = {int(r["car_id"]): r for r in self.ct_racers}
            self.ct_tournaments = sim_tournaments
            self.tournaments_cfg = {
                "tournaments": {str(k): v for k, v in self.ct_tournaments.items()},
                "racers": self.ct_racers,
            }
            self.ct_sim_error = None
            self.ct_run = None
            if self.location(self.lid) is None:
                self.lid = int(locations[0]["lid"]) if locations else 100
            # Owned parts that no longer exist in the edited catalog are dropped.
            self.owned_parts = [o for o in self.owned_parts if o.part_id in self.parts_by_id]
            for e in self.engines:
                self._ensure_stock_internals_locked(e)
            return True, self._snapshot_locked()

    # --- XML fixtures -----------------------------------------------------

    def login_xml(self) -> str:
        u = self.username
        xml = (
            "<idMap>"
            f"<login id='login'><row u='{u}' i='{self.aid}' r='1' m='{self.money}' p='{self.points}' "
            f"sc='{int(self.sc)}' vip='0' fbc='0' alr='1' bpr='1' sr='0' dc='1' mb='{1 if self.member else 0}' im='0' "
            f"act='0' dt='0' lid='{self.lid}' t='0' f='0' lvl='1' xp='0' cr='0' rank='1' "
            "hc='0' hc2='0' hc3='0' bd='0' st='0' cc='0' ck='0' ln='0' pr='0' ms='0' "
            "k='0' e='0' td='0' tde='0' tid='0' pt='0' ps='0' pp='0' ai='0' mr='0' "
            f"ti='{int(getattr(self, 'team_id', 0) or 0)}' tr='{int(getattr(self, 'team_role', 0) or 0)}' "
            f"ema='0' tn='{xml_escape(getattr(self, 'team_name', ''))}' tfa='0'/></login>"
            f"<locations id='locations'>{self.locations_inner_xml()}</locations>"
            + streetcred.sclevels_xml() +
            "<getlicenseplates id='getlicenseplates'>" + self.plates_catalog_inner() + "</getlicenseplates>"
            "<getpaintcats id='getpaintcats'>" + self.paint_categories_inner_xml() + "</getpaintcats>"
            "<getpaints id='getpaints'>" + self.paints_inner_xml() + "</getpaints>"
            "<banners id='banners'></banners>"
            f"<getallcars id='getallcars'>{self.garage_inner()}</getallcars>"
            # dynoXML is read as firstChild.attributes.p, so the price lives on
            # the indexed <dyno id="dyno"> node itself.
            f"<dyno id='dyno' i='0' n='Dyno Pull' p='{self.dyno_price}' t='0' m='0'/>"
            "<badges id='badges'>" + viewer_mod.location_badges_inner() + "".join(
                f"<b i='{int(b['i'])}' n='{teamxml.xml_escape(b['name'])}' d='{teamxml.xml_escape(b['desc'])}'/>"
                for b in simteams_mod.BADGE_CATALOG.values()) + "</badges>"
            # showGearRatio() reads _global.gearsXML.firstChild.attributes.p / .pp, so the price
            # lives on the indexed <gears id="gears"> element itself (the inner <gear> child keeps
            # the same values for any code that walks into it).
            f"<gears id='gears' p='{int(self.gear_cfg.get('cash', 125))}' pp='{int(self.gear_cfg.get('points', 23))}'><gear i='0' n='Custom Gear Ratio' p='{int(self.gear_cfg.get('cash', 125))}' pp='{int(self.gear_cfg.get('points', 23))}' c='0' mr='0' mn='0' pm='0' po='0' ty='0' li='0' fi='0' ci='0' cp='0' f='0' st='0' tm='0'/></gears>"
            "<broadcast id='broadcast'><b i='5' m='Welcome to Nitto 1320 Legends!'/></broadcast>"
            # Lookup.carModelName / the Used Cars car dropdown read <car id c l>: one
            # entry per dealer model so names resolve instead of showing "unknown".
            "<cars id='cars'>" + "".join(
                f"<car id='{int(m['id'])}' c='{xml_escape(m.get('name', 'Model'))}' "
                f"l='{min(int(v) for v in m.get('locs', [100]))}'/>"
                for m in self.models
            ) + "</cars>"
            f"<impound id='impound' p='{self.impound_release_fee}' pd='{self.impound_daily_fee}'/>"
            f"{self.usedcar_config_xml()}"
            "<specialEvent></specialEvent>"
            "<testdrivecar id='testdrivecar' acid='0'/>"
            "<intro id='intro'>"
            "<pwc id='pwc'/>"
            "<banner id='banner'><row/></banner>"
            "<poll id='poll'/>"
            "<dailyLogin id='dailyLogin'><row a='0'/><row a='0'/><row a='0'/><row a='0'/><row a='0'/><row i=''/></dailyLogin>"
            "<dailyChallenge id='dailyChallenge'><row ct='0'/></dailyChallenge>"
            "</intro>"
            "<userDecalBans id='userDecalBans' s='0'/>"
            "</idMap>"
        )
        return xml.replace("'", '"')

    # --- Used Cars (classifieds, Milestone 48) ---------------------------------

    def usedcar_config_xml(self) -> str:
        """The <usedcar> node in the login reply; the sell dialogs read these fee numbers."""
        cfg = self.usedcar_cfg
        return (
            f"<usedcar id='usedcar' p='{int(cfg['listing_fee'])}' mp='{int(cfg['member_listing_fee'])}' "
            f"c='{float(cfg['sale_fee']):.4f}' mc='{float(cfg['member_sale_fee']):.4f}' "
            f"t='{int(cfg['trade_fee'])}' mt='{int(cfg['member_trade_fee'])}'/>"
        )

    @staticmethod
    def _usedcar_expiry_text(ts: Any) -> str:
        try:
            return time.strftime("%b %d, %Y", time.localtime(float(ts)))
        except (TypeError, ValueError, OSError):
            return ""

    def _find_account_state(self, accounts: list[Any] | None, aid: Any) -> "GameState | None":
        target = str(aid if aid is not None else "").strip()
        for st in (accounts or [self]):
            if str(getattr(st, "aid", "")).strip() == target:
                return st
        if target and target == str(getattr(self, "aid", "")).strip():
            return self
        return None

    def usedcar_catalog_view(self) -> dict[str, Any]:
        """Part catalog in the shape sim.usedcars reads (part ids, systems, trade-in rate)."""
        return {
            "loaded": True, "parts": self.parts_by_id, "categories": self.part_cats_by_id,
            "systems": self.systems,
            "systems_of_cat": {c: et for et, cats in self.systems.items() for c in cats},
            "trade_in_rate": float(self.pricing.get("trade_in_rate", 0.5)),
        }

    def installed_parts_payload(self, car: Car) -> list[dict[str, Any]]:
        """Installed non-stock parts on a car (car parts + engine internals) for a Used Cars listing."""
        out: list[dict[str, Any]] = []
        for owned in self.installed_parts(car.i):
            part = self.parts_by_id.get(owned.part_id)
            if not part or part.get("stock"):
                continue
            out.append({"part_id": int(owned.part_id), "ptype": str(owned.ptype or "c"),
                        "color": str(owned.color or "0")})
        return out

    def _install_listed_parts_locked(self, car: Car, parts: Any) -> int:
        """Fit the parts that were installed on a used car onto a newly created stock car.

        Used when a listing whose actual car is not in this process's garage is bought
        (a bot's listing, a traded-in bot car or a remote account car).  Installed parts
        become real owned, installed parts of the buyer's account, so they show in the
        garage, can be uninstalled/traded in and count in the engine/dyno maths.
        """
        catalog = self.usedcar_catalog_view()
        items = usedcars_mod.normalize_listing_parts(parts, catalog)
        if not items:
            return 0
        engine = self.engine_for_car(car.i)
        sys_type = usedcars_mod.parts_system(items, catalog)
        if engine is not None and sys_type in (2, 3):
            engine.et = sys_type
            engine.boost = -1
        installed = 0
        for item in items:
            pid = int(item.get("part_id", 0) or 0)
            part = self.parts_by_id.get(pid)
            if part is None or part.get("stock"):
                continue
            ptype = str(item.get("ptype") or part.get("ptype") or "c")
            if ptype == "e":
                if engine is None:
                    continue
                # Replace the factory stock internal in this category (it is discarded).
                for stock in list(self.engine_installed_parts(engine.aeid, include_stock=True)):
                    sp = self.parts_by_id.get(stock.part_id)
                    if sp and int(sp["cat"]) == int(part["cat"]):
                        self.owned_parts.remove(stock)
                self.owned_parts.append(OwnedPart(
                    ai=self.next_part_ai, part_id=pid, ptype="e", installed=True, engine_id=engine.aeid))
                self.next_part_ai += 1
                installed += 1
                continue
            color = str(item.get("color") or "0")
            if len(color) != 6 or any(ch not in "0123456789ABCDEF" for ch in color):
                color = "0"
            self.owned_parts.append(OwnedPart(
                ai=self.next_part_ai, part_id=pid, ptype="c", installed=True,
                car_id=car.i, color=color))
            self.next_part_ai += 1
            installed += 1
            if int(part.get("cat", 0)) == nitrous_mod.NITROUS_TANK_CAT:
                tank = float((part.get("effects") or {}).get("nitrous_tank", 0.0) or 0.0)
                if tank > 0:
                    car.extra["nitrous"] = tank
                    car.extra["nitrous_bottle"] = pid
        return installed

    def _remove_car_assets_locked(self, car: Car) -> None:
        """Remove one car and everything bolted to it from this account (no money moves)."""
        eng = self.engine_for_car(car.i)
        self.owned_parts = [
            o for o in self.owned_parts
            if not ((o.ptype == "c" and o.installed and o.car_id == car.i)
                    or (o.ptype == "e" and eng is not None and o.installed and o.engine_id == eng.aeid))
        ]
        self.engines = [e for e in self.engines if e.car_id != car.i]
        self.engines_by_id = {e.aeid: e for e in self.engines}
        if car in self.cars:
            self.cars.remove(car)
        if self.cars and not any(c.sel for c in self.cars):
            self.cars[0].sel = 1

    def _sync_usedcars(self, accounts: list[Any] | None = None, force: bool = False) -> bool:
        """Reconcile this account's listed cars and sale proceeds with the Used Cars market.

        Bot purchases and six-day expiries happen in the simulator, so every request
        may settle them here: sold cars leave the garage, expired/retracted listings
        unlock, and net sale proceeds are paid into the wallet once.
        """
        if not hasattr(self.sim, "usedcar_history"):
            return False
        now = time.time()
        if not force and now - float(getattr(self, "_usedcar_sync_at", 0.0) or 0.0) < 1.0:
            return False
        self._usedcar_sync_at = now
        try:
            hist = self.sim.usedcar_history("account", str(self.aid))
        except Exception as exc:
            log("HTTP usedcars sync unavailable:", exc)
            return False
        trades: list[dict[str, Any]] = []
        if hasattr(self.sim, "usedcar_trades"):
            try:
                trades = self.sim.usedcar_trades(str(self.aid)) or []
            except Exception as exc:
                log("HTTP usedcars trade sync unavailable:", exc)
                trades = []
        changed = False
        by_id: dict[int, dict[str, Any]] = {}
        for rec in hist or []:
            if not isinstance(rec, dict):
                continue
            try:
                by_id[int(rec.get("id"))] = rec
            except (TypeError, ValueError):
                continue
        credited = self.usedcar_credited if isinstance(self.usedcar_credited, set) else set()
        self.usedcar_credited = credited
        for car in list(self.cars):
            raw_id = car.extra.get("classified_id")
            if raw_id is None:
                continue
            try:
                lid = int(raw_id)
            except (TypeError, ValueError):
                car.extra.pop("classified_locked", None)
                car.extra.pop("classified_id", None)
                changed = True
                continue
            rec = by_id.get(lid)
            if rec is None:
                # The simulator no longer knows this listing (fresh market save): unlock the car.
                car.extra.pop("classified_locked", None)
                car.extra.pop("classified_id", None)
                changed = True
                continue
            status = str(rec.get("status") or "")
            if status in ("sold", "traded"):
                self._remove_car_assets_locked(car)
                log("HTTP usedcar account %s: listing #%d %s, car %d removed from garage"
                    % (self.aid, lid, status, car.i))
                changed = True
            elif status in ("expired", "retracted") and car.extra.get("classified_locked"):
                car.extra.pop("classified_locked", None)
                car.extra.pop("classified_id", None)
                log("HTTP usedcar account %s: listing #%d %s, car %d unlocked" % (self.aid, lid, status, car.i))
                changed = True
        to_settle: list[int] = []
        for rec in by_id.values():
            status = str(rec.get("status") or "")
            if status not in ("sold", "traded"):
                continue
            try:
                lid = int(rec.get("id") or 0)
            except (TypeError, ValueError):
                continue
            if lid <= 0 or lid in credited:
                continue
            if rec.get("payout_settled"):
                credited.add(lid)
                continue
            proceeds = int(rec.get("proceeds") or 0)
            if proceeds > 0:
                self.money += proceeds
                log("HTTP usedcar payout account %s: listing #%d net $%d; money %d"
                    % (self.aid, lid, proceeds, self.money))
            credited.add(lid)
            to_settle.append(lid)
            changed = True
        if to_settle:
            try:
                self.sim.usedcar_settle(to_settle)
            except Exception as exc:
                log("HTTP usedcars settle unavailable:", exc)
        # Trade offers accepted by a bot listing owner: the offered car left this account's
        # garage above; hand over the bot's listed car once and acknowledge the trade.
        done = self.usedcar_trades_done if isinstance(self.usedcar_trades_done, set) else set()
        self.usedcar_trades_done = done
        for tr in trades:
            if not isinstance(tr, dict) or str(tr.get("status")) != "traded":
                continue
            try:
                tid = int(tr.get("id") or 0)
            except (TypeError, ValueError):
                continue
            if tid <= 0 or tid in done:
                continue
            side = ""
            snap: dict[str, Any] | None = None
            if str(tr.get("offerer_kind")) == "account" and str(tr.get("offerer_id")) == str(self.aid) \
                    and not tr.get("delivered_offerer"):
                side = "offerer"
                snap = tr.get("target_snapshot") if isinstance(tr.get("target_snapshot"), dict) else {}
            elif str(tr.get("target_kind")) == "account" and str(tr.get("target_id")) == str(self.aid) \
                    and not tr.get("delivered_target"):
                side = "target"
                snap = tr.get("offer_snapshot") if isinstance(tr.get("offer_snapshot"), dict) else {}
            if not side or not snap:
                continue
            model = parse_int(snap.get("model"), 0)
            if model > 0:
                # The traded-in car arrives with the parts that were installed on it.
                car = self._add_stock_used_car_locked(model, str(snap.get("model_name") or ""),
                                                       str(snap.get("color") or "E0E0E0"),
                                                       parts=snap.get("parts"))
                log("HTTP usedcar trade #%d: account %s received a %s (car %d) in trade"
                    % (tid, self.aid, car.name, car.i))
            done.add(tid)
            changed = True
            try:
                self.sim.usedcar_trade_ack(tid, side)
            except Exception as exc:
                log("HTTP usedcars trade ack unavailable:", exc)
        return changed

    def usedcar_list_xml(self, data: dict[str, Any]) -> str:
        items: list[str] = []
        for lst in data.get("listings") or []:
            if not isinstance(lst, dict):
                continue
            items.append(
                f'<i i="{int(lst.get("id", 0) or 0)}" p="{int(lst.get("price", 0) or 0)}" '
                f'ci="{int(lst.get("model", 0) or 0)}" eti="{int(lst.get("engine_type", 1) or 1)}" '
                f'u="{xml_escape(lst.get("seller_name", ""))}" hp="{int(lst.get("hp", 0) or 0)}" '
                f'tq="{int(lst.get("tq", 0) or 0)}" t="{1 if lst.get("trades") else 0}" '
                f'pv="{1 if lst.get("private") else 0}" s="1"/>'
            )
        return f'<listings p="{int(data.get("pages") or 1)}">' + "".join(items) + "</listings>"

    def usedcar_history_xml(self, listings: list[dict[str, Any]]) -> str:
        items: list[str] = []
        for lst in listings or []:
            if not isinstance(lst, dict):
                continue
            lid = int(lst.get("id", 0) or 0)
            status = int(usedcars_mod.status_code(lst.get("status")) or 1)
            when = lst.get("expires_at") if status == 1 else (lst.get("closed_at") or lst.get("expires_at"))
            ex = self._usedcar_expiry_text(when or time.time())
            items.append(
                f'<i i="{lid}" s="{status}" p="{int(lst.get("price", 0) or 0)}" '
                f'ci="{int(lst.get("model", 0) or 0)}" eti="{int(lst.get("engine_type", 1) or 1)}" '
                f'ex="{xml_escape(ex)}" pv="{1 if lst.get("private") else 0}" '
                f't="{1 if lst.get("trades") else 0}" pt="0"/>'
            )
        return "<listings>" + "".join(items) + "</listings>"

    def usedcar_detail_xml(self, lst: dict[str, Any], pending_trades: int = 0) -> str:
        lid = int(lst.get("id", 0) or 0)
        status = int(usedcars_mod.status_code(lst.get("status")) or 0)
        when = lst.get("expires_at") if status == 1 else (lst.get("closed_at") or lst.get("expires_at"))
        ex = self._usedcar_expiry_text(when or time.time())
        buyer = str(lst.get("buyer_name") or "") if status in (3, 4) else ""
        attrs = {
            "i": lid, "ci": int(lst.get("model", 0) or 0), "eti": int(lst.get("engine_type", 1) or 1),
            "p": int(lst.get("price", 0) or 0), "u": xml_escape(lst.get("seller_name", "")),
            "hp": int(lst.get("hp", 0) or 0), "tq": int(lst.get("tq", 0) or 0), "s": status,
            "t": 1 if lst.get("trades") else 0, "pv": 1 if lst.get("private") else 0,
            "ex": xml_escape(ex), "pt": int(pending_trades or 0), "bu": xml_escape(buyer),
        }
        attr_text = " ".join(f'{k}="{v}"' for k, v in attrs.items())
        car_xml = str(lst.get("car_xml") or "<car></car>")
        return f"<listing {attr_text}>{car_xml}<damage p=\"0\" v=\"0\"/></listing>"

    def usedcar_trade_child_xml(self, tag: str, snap: dict[str, Any]) -> str:
        return (
            f'<{tag} i="{int(snap.get("id", 0) or 0)}" aci="{int(snap.get("aci", 0) or 0)}" '
            f'ci="{int(snap.get("model", 0) or 0)}" eti="{int(snap.get("engine_type", 1) or 1)}" '
            f'p="{int(snap.get("price", 0) or 0)}" u="{xml_escape(snap.get("seller_name", ""))}" if="0"/>'
        )

    def usedcar_trade_node_xml(self, trade: dict[str, Any], incoming_pending: bool = False) -> str:
        offer = trade.get("offer_snapshot") if isinstance(trade.get("offer_snapshot"), dict) else {}
        target = trade.get("target_snapshot") if isinstance(trade.get("target_snapshot"), dict) else {}
        if incoming_pending:
            # Incoming offers on my listing: child 0 is my listing (target), child 1 is the offer.
            head = '<t s="Pending">' + self.usedcar_trade_child_xml("m", target) \
                + self.usedcar_trade_child_xml("o", offer)
        else:
            # Offers I sent: child 0 is my listing (offer), child 1 is the listing I want.
            code = int(usedcars_mod.trade_status_code(trade.get("status")) or 0)
            head = f'<t s="{code}">' + self.usedcar_trade_child_xml("m", offer) \
                + self.usedcar_trade_child_xml("o", target)
        return head + "</t>"

    def usedcar_trades_xml(self, trades: list[dict[str, Any]], incoming_pending: bool = False) -> str:
        nodes = "".join(self.usedcar_trade_node_xml(tr, incoming_pending)
                        for tr in (trades or []) if isinstance(tr, dict))
        return "<trades>" + nodes + "</trades>"

    def respond_usedcar_trade_locked(self, cid1_raw: Any, cid2_raw: Any, accept: Any,
                                     accounts: list[Any] | None = None) -> tuple[int, str, int, int]:
        """respondtrade: decline or accept an incoming offer on one of my listings (accept swaps cars + fee)."""
        try:
            cid1 = int(cid1_raw)
            cid2 = int(cid2_raw)
        except (TypeError, ValueError):
            return 0, "Trade offer cannot be found.", 0, self.money
        want_accept = bool(parse_int(accept, 0))
        if not hasattr(self.sim, "usedcar_trade_respond"):
            return 0, "The Used Cars service is unavailable. Try again shortly.", 0, self.money
        if not want_accept:
            try:
                res = self.sim.usedcar_trade_respond(cid1, cid2, False, str(self.aid), str(self.username))
            except Exception as exc:
                log("HTTP respondtrade -> player sim unavailable:", exc)
                return 0, "The Used Cars service is unavailable. Try again shortly.", 0, self.money
            if not res or not res.get("ok"):
                return 0, str((res or {}).get("error") or "Trade offer cannot be found."), 0, self.money
            return 1, "", 0, self.money
        try:
            trade = self.sim.usedcar_trade_find(cid1, cid2, True)
        except Exception as exc:
            log("HTTP respondtrade -> player sim unavailable:", exc)
            return 0, "The Used Cars service is unavailable. Try again shortly.", 0, self.money
        if not trade:
            return 0, "Trade offer cannot be found.", 0, self.money
        offerer = self._find_account_state(accounts, trade.get("offerer_id"))
        if offerer is None or offerer is self:
            return 0, "The other racer is not available to complete this trade.", 0, self.money
        offer_car = next((c for c in offerer.cars
                          if str(c.extra.get("classified_id") or "") == str(cid1)), None)
        target_car = next((c for c in self.cars
                           if str(c.extra.get("classified_id") or "") == str(cid2)), None)
        if offer_car is None or target_car is None:
            return 0, "One of the cars in this trade is no longer available.", 0, self.money
        fee = usedcars_mod.trade_fee(self.usedcar_cfg, self.member)
        if self.money < fee:
            return 0, f"You need ${fee} to cover the secure trade fee.", 0, self.money
        try:
            res = self.sim.usedcar_trade_respond(cid1, cid2, True, str(self.aid), str(self.username))
        except Exception as exc:
            log("HTTP respondtrade -> player sim unavailable:", exc)
            return 0, "The Used Cars service is unavailable. Try again shortly.", 0, self.money
        if not res or not res.get("ok") or not res.get("accepted"):
            return 0, str((res or {}).get("error") or "Trade offer cannot be found."), 0, self.money
        tr = res.get("trade") if isinstance(res.get("trade"), dict) else trade
        tid = parse_int(tr.get("id"), 0)
        self.money -= fee
        with offerer.lock:
            # The car I offered to trade away goes to the offerer; their car comes to me.
            self._transfer_listed_car_locked(offerer, offer_car, self)
            self._transfer_listed_car_locked(self, target_car, offerer)
        if tid > 0:
            self.usedcar_trades_done.add(tid)
            offerer.usedcar_trades_done.add(tid)
            try:
                self.sim.usedcar_trade_ack(tid, "both")
            except Exception as exc:
                log("HTTP respondtrade ack unavailable:", exc)
        log("HTTP respondtrade accepted: account %s traded %s (#%d) to account %s for %s (#%d); fee $%d money %d"
            % (self.aid, target_car.name, cid2, offerer.aid, offer_car.name, cid1, fee, self.money))
        self._sync_usedcars(accounts, force=True)
        return 1, "", 1, self.money

    def list_used_car_locked(self, acid: Any, price_raw: Any, pw: str, trades_raw: Any) -> tuple[int, str, int, int]:
        """putcaronclassified: lock an owned car, charge the listing fee and create the listing."""
        car = self.find_car(acid)
        if car is None:
            return 0, "This car is invalid.", 0, self.money
        if any(c.i == car.i for _c, _since in self.impounded.values()):
            return 0, "Impounded cars cannot be listed for sale.", 0, self.money
        if car.extra.get("classified_locked"):
            return 0, "This car is already listed for sale.", 0, self.money
        if len(self.cars) <= 1:
            return 0, "You must keep at least one car in your garage.", 0, self.money
        try:
            price = int(str(price_raw if price_raw is not None else "").strip() or "0")
        except (TypeError, ValueError):
            price = 0
        if price < 1 or price > 99_999_999:
            return 0, "Enter a valid price between $1 and $99,999,999.", 0, self.money
        password = str(pw or "")
        if password and len(password) < 5:
            return 0, "Private listing passwords must be at least 5 characters long.", 0, self.money
        trade_flag = str(trades_raw if trades_raw is not None else "0").strip().lower() in ("1", "true", "yes", "on")
        fee = usedcars_mod.listing_fee(self.usedcar_cfg, self.member)
        if self.money < fee:
            return 0, f"You need ${fee} to cover the non-refundable listing fee.", 0, self.money
        model = self.models_by_id.get(int(car.model), {})
        model_name = str(car.name or model.get("name") or f"Model {car.model}")
        # Installed parts are part of the deal: the buyer gets them and they are listed.
        installed_parts = self.installed_parts_payload(car)
        eng = self.engine_for_car(car.i)
        et = int(eng.et) if (eng is not None and int(eng.et) in (1, 2, 3)) else \
            usedcars_mod.engine_type_for_parts(self.models_by_id, car.model, installed_parts, self.usedcar_catalog_view())
        hp, tq = usedcars_mod.model_power(self.models_by_id, car.model)
        payload = {
            "seller_kind": "account", "seller_id": str(self.aid), "seller_name": str(self.username),
            "model": int(car.model), "model_name": model_name, "color": str(car.color), "price": int(price),
            "private": bool(password), "password": password, "trades": bool(trade_flag),
            "car_xml": self.car_xml(car, selected=False, listing=True), "parts": installed_parts,
            "engine_type": int(et), "hp": int(hp), "tq": int(tq),
            "source_car_id": int(car.i), "fee_paid": int(fee),
        }
        try:
            res = self.sim.usedcar_create(payload)
        except Exception as exc:
            log("HTTP putcaronclassified -> player sim unavailable:", exc)
            return 0, "The Used Cars service is unavailable. Try again shortly.", 0, self.money
        if not res or not res.get("ok"):
            return 0, str((res or {}).get("error") or "Could not list this car."), 0, self.money
        listing = res.get("listing") or {}
        try:
            lid = int(listing.get("id") or 0)
        except (TypeError, ValueError):
            lid = 0
        if lid <= 0:
            return 0, "Could not list this car.", 0, self.money
        self.money -= fee
        car.extra["classified_locked"] = True
        car.extra["classified_id"] = lid
        log("HTTP putcaronclassified account %s car %d (%s) listing #%d price $%d fee $%d private %s trades %s"
            % (self.aid, car.i, model_name, lid, price, fee, bool(password), trade_flag))
        return 1, "", lid, self.money

    def _add_stock_used_car_locked(self, model_id: int, name: str, color: str, parts: Any = None) -> Car:
        """Add a used car to the garage; installed parts that came with the listing are fitted too."""
        model = self.models_by_id.get(int(model_id), {})
        car_name = str(name or model.get("name") or f"Model {model_id}")
        colour = str(color or "E0E0E0").upper()
        if len(colour) != 6 or any(ch not in "0123456789ABCDEF" for ch in colour):
            colour = "E0E0E0"
        car = Car(i=self.next_car_id, model=int(model_id), name=car_name, color=colour)
        self.next_car_id += 1
        if not self.cars:
            car.sel = 1
        self.new_engine_for_car(car)
        self.ensure_car_plate(car)
        self.cars.append(car)
        if parts:
            added = self._install_listed_parts_locked(car, parts)
            if added:
                log("HTTP used car %d (%s) came with %d installed part(s)" % (car.i, car.name, added))
        return car

    def _transfer_listed_car_locked(self, seller: "GameState", car: Car, buyer: "GameState") -> None:
        """Move a sold account car (and everything fitted to it) from seller to buyer."""
        old_car_id = car.i
        eng = seller.engine_for_car(old_car_id)
        car_parts = [o for o in seller.owned_parts if o.ptype == "c" and o.installed and o.car_id == old_car_id]
        eng_parts = ([o for o in seller.owned_parts
                      if o.ptype == "e" and o.installed and eng is not None and o.engine_id == eng.aeid]
                     if eng is not None else [])
        moved_parts = car_parts + eng_parts
        seller.owned_parts = [o for o in seller.owned_parts if o not in moved_parts]
        if eng is not None:
            seller.engines = [e for e in seller.engines if e.aeid != eng.aeid]
            seller.engines_by_id = {e.aeid: e for e in seller.engines}
        if car in seller.cars:
            seller.cars.remove(car)
        if seller.cars and not any(c.sel for c in seller.cars):
            seller.cars[0].sel = 1
        new_car_id = buyer.next_car_id
        buyer.next_car_id += 1
        car.i = new_car_id
        car.sel = 1 if not buyer.cars else 0
        car.extra.pop("classified_locked", None)
        car.extra.pop("classified_id", None)
        for part in car_parts:
            part.car_id = new_car_id
            buyer.owned_parts.append(part)
        if eng is not None:
            eng.car_id = new_car_id
            eng.aeid = buyer.next_engine_id
            buyer.next_engine_id += 1
            car.ae = eng.aeid
            for part in eng_parts:
                part.engine_id = eng.aeid
                buyer.owned_parts.append(part)
            buyer.engines.append(eng)
            buyer.engines_by_id[eng.aeid] = eng
        buyer.cars.append(car)

    def buy_used_car_locked(self, cid_raw: Any, pw: str, accounts: list[Any] | None = None) -> tuple[int, str, int]:
        """buyfromclassified: buy an active listing, paying the seller through the market."""
        try:
            cid = int(cid_raw)
        except (TypeError, ValueError):
            return 0, "This listing is invalid.", self.money
        if cid <= 0:
            return 0, "This listing is invalid.", self.money
        if not hasattr(self.sim, "usedcar_buy"):
            return 0, "The Used Cars service is unavailable. Try again shortly.", self.money
        try:
            listing = self.sim.usedcar_get(cid)
        except Exception as exc:
            log("HTTP buyfromclassified -> player sim unavailable:", exc)
            return 0, "The Used Cars service is unavailable. Try again shortly.", self.money
        if not listing:
            return 0, "This listing is invalid.", self.money
        status = str(listing.get("status") or "")
        if status == "expired":
            return 0, "This listing has expired.", self.money
        if status != "listed":
            return 0, "This car is no longer available.", self.money
        if str(listing.get("seller_kind")) == "account" and str(listing.get("seller_id")) == str(self.aid):
            return 0, "You cannot buy your own listing.", self.money
        try:
            price = int(listing.get("price", 0) or 0)
        except (TypeError, ValueError):
            price = 0
        if price <= 0:
            return 0, "This listing is invalid.", self.money
        if self.money < price:
            return 0, "You do not have enough money to buy this car.", self.money
        if len(self.cars) >= self.parking_spaces():
            return 0, "Your garage is full. You need an empty parking space to buy another car.", self.money
        password = str(pw or "")
        if listing.get("private") and not password:
            return 0, "This is a private listing. Enter the password to buy it.", self.money
        try:
            res = self.sim.usedcar_buy(cid, "account", str(self.aid), str(self.username), password)
        except Exception as exc:
            log("HTTP buyfromclassified -> player sim unavailable:", exc)
            return 0, "The Used Cars service is unavailable. Try again shortly.", self.money
        if not res or not res.get("ok"):
            return 0, str((res or {}).get("error") or "This car is no longer available."), self.money
        sold = res.get("listing") if isinstance(res.get("listing"), dict) else listing
        seller_kind = str(sold.get("seller_kind") or listing.get("seller_kind") or "")
        seller_id = str(sold.get("seller_id") or listing.get("seller_id") or "")
        moved = False
        if seller_kind == "account" and seller_id != str(self.aid):
            seller = self._find_account_state(accounts, seller_id)
            if seller is not None and seller is not self:
                with seller.lock:
                    listed_car = next((c for c in seller.cars
                                       if str(c.extra.get("classified_id") or "") == str(cid)), None)
                    if listed_car is not None:
                        self._transfer_listed_car_locked(seller, listed_car, self)
                        moved = True
        if not moved:
            snap_parts = sold.get("parts") if isinstance(sold.get("parts"), list) else listing.get("parts")
            self._add_stock_used_car_locked(int(sold.get("model") or listing.get("model") or 0),
                                            str(sold.get("model_name") or listing.get("model_name") or ""),
                                            str(sold.get("color") or listing.get("color") or "E0E0E0"),
                                            parts=snap_parts)
        self.money -= price
        log("HTTP buyfromclassified account %s bought listing #%d (%s from %s) for $%d; money %d"
            % (self.aid, cid, sold.get("model_name"), sold.get("seller_name"), price, self.money))
        # Credit a local account seller right away when there is one; bot sellers were paid inside the sim.
        if seller_kind == "account" and seller_id != str(self.aid):
            seller = self._find_account_state(accounts, seller_id)
            if seller is not None and seller is not self:
                with seller.lock:
                    seller._sync_usedcars(accounts, force=True)
        self._sync_usedcars(accounts, force=True)
        return 1, "", self.money

    def cancel_used_car_locked(self, cid_raw: Any) -> tuple[int, str, int, int]:
        """cancelclassified: retract an active listing and unlock the car in the garage."""
        try:
            cid = int(cid_raw)
        except (TypeError, ValueError):
            return 0, "Listing is invalid.", 0, self.money
        if cid <= 0:
            return 0, "Listing is invalid.", 0, self.money
        if not hasattr(self.sim, "usedcar_cancel"):
            return 0, "The Used Cars service is unavailable. Try again shortly.", 0, self.money
        local_car = next((c for c in self.cars if str(c.extra.get("classified_id") or "") == str(cid)), None)
        try:
            res = self.sim.usedcar_cancel(cid, "account", str(self.aid))
        except Exception as exc:
            log("HTTP cancelclassified -> player sim unavailable:", exc)
            return 0, "The Used Cars service is unavailable. Try again shortly.", 0, self.money
        if not res or not res.get("ok"):
            return 0, str((res or {}).get("error") or "Listing is invalid."), 0, self.money
        rec = res.get("listing") if isinstance(res.get("listing"), dict) else {}
        if str(rec.get("status") or "") in ("sold", "traded"):
            return 0, "This listing is no longer active.", 0, self.money
        if local_car is None:
            return 0, "This car is no longer in your garage.", 0, self.money
        local_car.extra.pop("classified_locked", None)
        local_car.extra.pop("classified_id", None)
        acid = int(local_car.i)
        log("HTTP cancelclassified account %s listing #%d retracted; car %d unlocked" % (self.aid, cid, acid))
        return 1, "", acid, self.money

    # --- Repair Shop and wear ---------------------------------------------------------------

    NITROUS_REFILL_ITEM_ID = 9
    NITROUS_REFILL_CI = 102

    def car_nitrous_state(self, car: Car | None) -> dict[str, Any]:
        """Installed nitrous system state for a car; never mutates the saved car.

        A complete system needs one installed nitrous bottle (category 112) and one
        installed jet/fogger unit (category 103). Missing saved fuel defaults to a full tank.
        """
        empty = {"installed": False, "shot": 0.0, "tank": 0.0, "bottles": 0, "remaining": 0.0,
                 "pct": 0.0, "title": ""}
        if car is None:
            return empty
        tank_part = shot_part = None
        for owned in self.installed_parts(car.i):
            p = self.parts_by_id.get(owned.part_id)
            if not p or p.get("ptype") != "c":
                continue
            eff = p.get("effects") or {}
            if int(p.get("cat", 0)) == nitrous_mod.NITROUS_TANK_CAT and float(eff.get("nitrous_tank", 0.0) or 0.0) > 0:
                tank_part = p
            elif int(p.get("cat", 0)) == nitrous_mod.NITROUS_SHOT_CAT and float(eff.get("nitrous_shot", 0.0) or 0.0) > 0:
                shot_part = p
        if tank_part is None or shot_part is None:
            return empty
        tank = float(tank_part["effects"]["nitrous_tank"])
        shot = float(shot_part["effects"]["nitrous_shot"])
        raw = car.extra.get("nitrous")
        try:
            remaining = float(raw) if raw is not None else tank
        except (TypeError, ValueError):
            remaining = tank
        if not math.isfinite(remaining):
            remaining = tank
        remaining = max(0.0, min(tank, remaining))
        return {
            "installed": True, "shot": shot, "tank": tank,
            "bottles": max(1, int((tank_part.get("effects") or {}).get("nitrous_bottles", 1) or 1)),
            "remaining": remaining, "pct": (remaining / tank * 100.0) if tank > 0 else 0.0,
            "title": str(tank_part.get("repair_title") or tank_part.get("name") or "Nitrous Bottle"),
        }

    def apply_reported_nitrous(self, car: Car | None, reported: Any) -> float:
        """Store the RaceEngine's reported nitrous remaining after a run.

        Returns the nitrous used (lb) compared with the previously stored amount. Leaves the
        car unchanged when no complete nitrous system is installed or the report is missing.
        """
        st = self.car_nitrous_state(car)
        if not st["installed"] or car is None:
            return 0.0
        try:
            val = float(reported)
        except (TypeError, ValueError):
            return 0.0
        if not math.isfinite(val) or val < 0:
            return 0.0
        before = float(st["remaining"])
        after = max(0.0, min(before, val, float(st["tank"])))
        car.extra["nitrous"] = round(after, 3)
        return round(before - after, 3)

    def car_wear_values(self, car: Car | None) -> dict[str, float]:
        """Current wear percentages for a car (0..100); never mutates the saved car."""
        raw = (car.extra.get("wear") if car is not None else None) or {}
        out: dict[str, float] = {}
        for k in WEAR_KEYS:
            try:
                v = float(raw.get(k, 0.0) or 0.0)
            except (TypeError, ValueError):
                v = 0.0
            out[k] = max(0.0, min(100.0, v))
        return out

    def race_wear_delta(self, car: Car, nitrous_used: float = 0.0) -> dict[str, float]:
        """Mock wear added by one completed race run, scaled by the car's stress:
        boost pressure, compression, parts torque gain (hpi) and nitrous sprayed."""
        prof = self.vehicle_profile(car)
        et = int(prof.get("et", 1) or 1)
        boost = max(0, int(prof.get("boost_setting", 0) or 0)) if et in (2, 3) else 0
        comp = max(0.0, float(prof.get("compression", 0.0) or 0.0))
        hpi = max(0.0, float(prof.get("hpi", 0.0) or 0.0))
        nstate = self.car_nitrous_state(car)
        nitro_load = nitrous_mod.wear_load(nitrous_used, nstate["shot"]) if nstate["installed"] else 0.0
        load = min(3.0, 1.0 + 0.04 * boost + 0.6 * comp + 0.8 * hpi + nitro_load)
        return {k: round(v * load, 3) for k, v in WEAR_RACE_BASE.items()}

    @staticmethod
    def reported_wear(values: dict[str, Any]) -> dict[str, float]:
        """Client RaceEngine telemetry keys (pd/vd/rd/hd/bd/od/fd/cd) mapped to wear keys."""
        mapping = {"piston": "pd", "valve": "vd", "rod": "rd", "gasket": "hd", "block": "bd",
                   "oil": "od", "oil_filter": "fd", "coolant": "cd"}
        out: dict[str, float] = {}
        for key, src in mapping.items():
            try:
                v = float(values.get(src, 0) or 0)
            except (TypeError, ValueError):
                v = 0.0
            if v > 0 and math.isfinite(v):
                out[key] = min(100.0, v)
        return out

    def apply_race_wear(self, car: Car, reported: dict[str, float] | None = None,
                        nitrous_used: float = 0.0) -> dict[str, float]:
        """Add one race's mock wear to a car. If the stock RaceEngine reported more wear for
        a part than the mock increment, its larger value is used. Caller holds self.lock."""
        delta = self.race_wear_delta(car, nitrous_used)
        wear = car.extra.setdefault("wear", {})
        added: dict[str, float] = {}
        for k in WEAR_KEYS:
            cur = self.car_wear_values(car)[k]
            inc = float(delta.get(k, 0.0))
            if reported and k in reported:
                inc = max(inc, float(reported[k]))
            new = min(100.0, round(cur + inc, 2))
            wear[k] = new
            added[k] = round(new - cur, 3)
        return added

    @staticmethod
    def repair_price(base: int, damage: float) -> tuple[int, int]:
        """Repair cost for a part at the given damage %: cash scales with wear; points = ceil(cash / 25)."""
        cash = max(1, int(math.ceil(base * max(0.0, damage) / 100.0)))
        return cash, max(1, int(math.ceil(cash / 25.0)))

    def repair_items_for_car(self, car: Car) -> list[dict[str, Any]]:
        wear = self.car_wear_values(car)
        items: list[dict[str, Any]] = []
        for rid, key, ci, label, base in REPAIR_ITEMS:
            dmg = wear.get(key, 0.0)
            if dmg <= 0.005:
                continue
            cash, pts = self.repair_price(base, dmg)
            items.append({"i": rid, "key": key, "ci": ci, "d": round(dmg, 2), "p": cash,
                          "pp": pts, "n": label})
        nstate = self.car_nitrous_state(car)
        if nstate["installed"]:
            missing = max(0.0, float(nstate["tank"]) - float(nstate["remaining"]))
            cash, pts = nitrous_mod.refill_price(missing)
            items.append({"i": self.NITROUS_REFILL_ITEM_ID, "key": "nitrous",
                          "ci": self.NITROUS_REFILL_CI, "d": round(float(nstate["pct"]), 2),
                          "p": cash, "pp": pts, "n": nstate["title"]})
        return items

    def repair_xml(self, car: Car) -> str:
        """getrepairparts reply d: stock Repair Shop menu XML (root p=cylinders, v=valves)."""
        prof = self.vehicle_profile(car)
        cyl = int(prof.get("cyl", 4) or 4)
        nodes = []
        for it in self.repair_items_for_car(car):
            nodes.append(
                f'<r i="{it["i"]}" ci="{it["ci"]}" d="{it["d"]:.2f}" p="{it["p"]}" pp="{it["pp"]}" '
                f'n="{xml_escape(it["n"])}"/>'
            )
        return f'<repair p="{cyl}" v="{cyl * 4}">' + "".join(nodes) + "</repair>"

    def repair_parts_locked(self, acid_raw: Any, aepids_raw: Any, pt: str) -> tuple[int, int]:
        """repairparts: repair the selected items (aepids) with cash (s=2) or points (s=1).
        Returns (result code, amount charged); error codes follow the stock client:
        0 error, -1 not enough cash, -2 not enough points, -3 impounded, -4 locked, -5 not yours."""
        car = self.find_car(acid_raw)
        acid = parse_int(acid_raw, -1)
        if car is None:
            return (-3 if acid in self.impounded else -5), 0
        if str(car.extra.get("td", 0) or 0) not in ("", "0", "None"):
            return -4, 0
        ids: list[int] = []
        for tok in str(aepids_raw or "").replace(" ", "").split(","):
            if tok:
                ids.append(parse_int(tok, -1))
        available = {it["i"]: it for it in self.repair_items_for_car(car)}
        chosen: list[dict[str, Any]] = []
        for rid in ids:
            if rid not in available or any(c["i"] == rid for c in chosen):
                return 0, 0
            chosen.append(available[rid])
        if not chosen:
            return 0, 0
        cash = sum(int(it["p"]) for it in chosen)
        points = sum(int(it["pp"]) for it in chosen)
        if pt == "m":
            if self.money < cash:
                return -1, 0
            self.money -= cash
            pay, charged = 2, cash
        elif pt == "p":
            if self.points < points:
                return -2, 0
            self.points -= points
            pay, charged = 1, points
        else:
            return 0, 0
        wear = car.extra.setdefault("wear", {})
        labels = []
        for it in chosen:
            if it["key"] == "nitrous":
                tank = float(self.car_nitrous_state(car)["tank"])
                if tank > 0:
                    car.extra["nitrous"] = round(tank, 3)
                labels.append("nitrous")
            else:
                wear[it["key"]] = 0.0
                labels.append(it["key"])
        log("HTTP repairparts car", car.i, "items", labels, "pt", pt, "charged", charged,
            "money", self.money, "points", self.points)
        return pay, charged

    # --- License & Registration: plate styles, stock plates and custom numbers ------------

    @staticmethod
    def _plate_pattern(fmt: str) -> str:
        return {
            "usa": "01ABC23", "japan": "01_AB_23", "euro8": "01_AB_C23",
            "euro9": "01_ABC_23", "euro10": "01A_BC_23",
        }.get(fmt, "01ABC23")

    @classmethod
    def format_plate_number(cls, fmt: str, value: int) -> str:
        """Build a plate number from an index using the style's own layout (mock generator)."""
        pattern = cls._plate_pattern(fmt)
        digits = "0123456789"
        letters = "ABCDEFGHJKLMNPRSTUVWXYZ"
        out: list[str] = []
        v = int(value)
        for ch in pattern:
            if ch == "_":
                out.append("_")
            elif ch.isdigit():
                out.append(digits[v % 10])
                v //= 10
            else:
                out.append(letters[v % len(letters)])
                v //= len(letters)
        return "".join(out)

    def default_plate_style_for_model(self, model_id: int) -> int:
        """Stock plate style a new car comes with: the neighborhood of its cheapest dealership."""
        model = self.models_by_id.get(int(model_id)) or {}
        locs = sorted(int(x) for x in (model.get("locs") or []) if str(x).isdigit())
        loc = locs[0] if locs else 100
        for lid in sorted(LOCATION_PLATE_STYLE, reverse=True):
            if loc >= lid:
                return LOCATION_PLATE_STYLE[lid]
        return 1

    def _plate_number_free(self, style_id: int, number: str) -> bool:
        num = number.upper()
        if num in self.issued_plates.get(style_id, set()):
            return False
        for c in list(self.cars) + [car for car, _ in self.impounded.values()]:
            if int(c.extra.get("plate_id", 0) or 0) == style_id and str(c.extra.get("plate_num", "")).upper() == num:
                return False
        return True

    def generate_plate_number(self, style_id: int) -> str:
        """Random stock number in the style's format, unique among issued plates (mock rule)."""
        style = self.plate_styles.get(style_id) or self.plate_styles.get(1) or {"fmt": "usa"}
        fmt = str(style.get("fmt", "usa"))
        pattern = self._plate_pattern(fmt)
        space = 1
        for ch in pattern:
            if ch == "_":
                continue
            space *= 10 if ch.isdigit() else 23
        for _ in range(300):
            num = self.format_plate_number(fmt, self._plate_rng.randrange(space))
            if self._plate_number_free(style_id, num):
                self.issued_plates.setdefault(style_id, set()).add(num)
                return num
        for value in range(space):
            num = self.format_plate_number(fmt, value)
            if self._plate_number_free(style_id, num):
                self.issued_plates.setdefault(style_id, set()).add(num)
                return num
        return self.format_plate_number(fmt, 0)

    def ensure_car_plate(self, car: Car) -> tuple[int, str]:
        """Give a car its stock plate if it has none yet (new cars and pre-plate saves)."""
        sid = int(car.extra.get("plate_id", 0) or 0)
        if sid not in self.plate_styles:
            sid = self.default_plate_style_for_model(car.model)
            if sid not in self.plate_styles:
                sid = next(iter(self.plate_styles), 1)
            car.extra["plate_id"] = sid
            car.extra["plate_num"] = ""
        num = str(car.extra.get("plate_num", "") or "").upper()
        if not num:
            num = self.generate_plate_number(sid)
            car.extra["plate_num"] = num
        else:
            self.issued_plates.setdefault(sid, set()).add(num)
            car.extra["plate_num"] = num
        return sid, num

    def car_plate(self, car: Car) -> tuple[int, str]:
        sid = int(car.extra.get("plate_id", 0) or 0)
        num = str(car.extra.get("plate_num", "") or "")
        if sid not in self.plate_styles or not num:
            sid, num = self.ensure_car_plate(car)
        return sid, num

    def plates_catalog_inner(self) -> str:
        """<plate> nodes for the login XML getlicenseplates dataset and the getlicenseplates action.

        Attributes read by the stock client: i style id, c region (usa/japan/euro),
        d name, m cash price, p point price, ms member only, ml shop location id (the
        license shop lists only entries whose l == its locationID), vm/vp custom number price."""
        out = []
        for sid in sorted(self.plate_styles):
            s = self.plate_styles[sid]
            out.append(
                f"<plate i='{sid}' c='{xml_escape(s['c'])}' d='{xml_escape(s['d'])}' "
                f"m='{int(s['m'])}' p='{int(s['p'])}' ms='{int(s['ms'])}' ml='{int(s['ml'])}' "
                f"mc='{int(s['mc'])}' vm='{int(s['vm'])}' vp='{int(s['vp'])}'/>"
            )
        return "".join(out).replace("'", '"')

    def plates_catalog_xml(self) -> str:
        return "<getlicenseplates>" + self.plates_catalog_inner() + "</getlicenseplates>"

    def normalize_vanity_plate(self, style_id: int, raw: Any) -> tuple[str, int]:
        """Validate a custom plate number for a style. Returns (normalized, error): error 0 = ok,
        -2 = too many characters (client: "Too Many Characters"), -1 = not available
        (bad characters or wrong layout for the style)."""
        style = self.plate_styles.get(style_id) or {"fmt": "usa"}
        fmt = str(style.get("fmt", "usa"))
        text = str(raw or "").strip().upper().replace("-", "_").replace(" ", "_")
        if not text or "__" in text or text.startswith("_") or text.endswith("_"):
            return "", -1
        if any(ch not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_" for ch in text):
            return "", -1
        pattern = self._plate_pattern(fmt)
        if fmt == "usa":
            if "_" in text:
                return "", -1
            if len(text) > len(pattern):
                return "", -2
            return text, 0
        limits = [len(p) for p in pattern.split("_")]
        chunks = text.split("_")
        if len(chunks) != len(limits):
            return "", -2 if len(text.replace("_", "")) > sum(limits) else -1
        if any(len(c) > lim for c, lim in zip(chunks, limits)):
            return "", -2
        return text, 0

    def buy_plate_locked(self, acid_raw: Any, pid_raw: Any, pt: str) -> tuple[str, list[tuple[str, Any]]]:
        """buyplate: buy a plate style for the car; a fresh stock number is generated (no carry-over)."""
        car = self.find_car(acid_raw)
        acid = parse_int(acid_raw, -1)
        sid = parse_int(pid_raw, -1)
        style = self.plate_styles.get(sid)
        if car is None:
            return "buyplate", [("s", -5 if acid in self.impounded else -8)]
        if style is None:
            return "buyplate", [("s", 0)]
        if str(car.extra.get("td", 0) or 0) not in ("", "0", "None"):
            return "buyplate", [("s", -9)]
        if pt not in ("m", "p"):
            return "buyplate", [("s", 0)]
        if int(style["ms"]) and not self.member:
            return "buyplate", [("s", -6)]
        if pt == "m":
            if int(style["ml"]) > self.lid:
                return "buyplate", [("s", -1)]
            cost = int(style["m"])
            if cost < 0:
                return "buyplate", [("s", -2)]
            if self.money < cost:
                return "buyplate", [("s", -3)]
            self.money -= cost
            balance, pay = self.money, 2
        else:
            cost = int(style["p"])
            if cost < 0:
                return "buyplate", [("s", -2)]
            if self.points < cost:
                return "buyplate", [("s", -3)]
            self.points -= cost
            balance, pay = self.points, 1
        old_sid, old_num = self.car_plate(car)
        self.issued_plates.setdefault(old_sid, set()).discard(str(old_num).upper())
        new_num = self.generate_plate_number(sid)
        car.extra["plate_id"] = sid
        car.extra["plate_num"] = new_num
        log("HTTP buyplate car", car.i, "style", sid, style["d"], "pt", pt, "cost", cost, "balance", balance,
            "new number", new_num, "(old", old_sid, old_num, ")")
        return "buyplate", [("s", pay), ("b", balance), ("i", new_num)]

    def buy_vanity_locked(self, acid_raw: Any, raw_pn: Any, pt: str) -> tuple[str, list[tuple[str, Any]]]:
        """buyvanity: buy a custom number for the car's current plate style (unique per style)."""
        car = self.find_car(acid_raw)
        acid = parse_int(acid_raw, -1)
        if car is None:
            return "buyvanity", [("s", -4 if acid in self.impounded else -6)]
        if str(car.extra.get("td", 0) or 0) not in ("", "0", "None"):
            return "buyvanity", [("s", -7)]
        if pt not in ("m", "p"):
            return "buyvanity", [("s", 0)]
        sid, _old_num = self.car_plate(car)
        style = self.plate_styles.get(sid)
        if style is None:
            return "buyvanity", [("s", -1)]
        number, err = self.normalize_vanity_plate(sid, raw_pn)
        if err:
            return "buyvanity", [("s", err)]
        if not self._plate_number_free(sid, number):
            return "buyvanity", [("s", -1)]
        if pt == "m":
            cost = int(style["vm"])
            if cost < 0:
                return "buyvanity", [("s", -1)]
            if self.money < cost:
                return "buyvanity", [("s", -3)]
            self.money -= cost
            balance, pay = self.money, 2
        else:
            cost = int(style["vp"])
            if cost < 0:
                return "buyvanity", [("s", -3)]
            if self.points < cost:
                return "buyvanity", [("s", -3)]
            self.points -= cost
            balance, pay = self.points, 1
        old_num = str(car.extra.get("plate_num", "") or "").upper()
        self.issued_plates.setdefault(sid, set()).discard(old_num)
        self.issued_plates.setdefault(sid, set()).add(number)
        car.extra["plate_id"] = sid
        car.extra["plate_num"] = number
        log("HTTP buyvanity car", car.i, "style", sid, style["d"], "number", number, "pt", pt,
            "cost", cost, "balance", balance)
        return "buyvanity", [("s", pay), ("b", balance)]

    def car_xml(self, car: Car, selected: bool | None = None, extra_attrs: dict[str, Any] | None = None,
                listing: bool = False) -> str:
        """Garage/race <car> node. With listing=True the children are only installed parts
        (or the no-parts marker): the Used Cars "Installed Parts" popup reads n from every
        child and shows undefined for the garage <parts/> / <decals/> placeholders."""
        sel = car.sel if selected is None else (1 if selected else 0)
        engine = self.engine_for_car(car.i)
        plate_id, plate_num = self.car_plate(car)
        attrs: dict[str, Any] = {
            "i": car.i, "sel": sel, "ci": car.model, "ii": 0,
            "lk": 1 if car.extra.get("classified_locked") else 0, "td": 0, "tdex": 0,
            "tid": 0, "p": 0, "pp": 0, "rh": 0, "vw": 0, "pn": plate_num, "pi": plate_id,
            "ae": engine.aeid if engine else (car.ae or 1), "et": engine.et if engine else 1,
            "c": car.color, "c2": car.color, "cc": car.color, "n": car.name, "st": 1, "ty": 0,
            "li": 0, "fi": 0, "cp": 0, "mr": 0, "mn": 0, "pm": 0, "po": 0, "f": 0, "tm": 0,
            "fx": 0, "s": 0, "v": 0, "ct": 0, "d": 0, "ip": 0, "r": 0, "x": 0, "y": 0,
            "z": 0, "h": 0,
        }
        if extra_attrs:
            attrs.update(extra_attrs)
        attr_text = " ".join(f'{k}="{v}"' for k, v in attrs.items())
        installed = []
        for owned in self.installed_parts(car.i):
            part = self.parts_by_id.get(owned.part_id)
            if part:
                installed.append(self.car_part_node_xml(owned, part))
        if listing:
            inner = "".join(installed) if installed else usedcars_mod.LISTING_NO_PARTS_NODE
        else:
            inner = "".join(installed) + "<decals/>" if installed else "<parts/><decals/>"
        return f"<car {attr_text}>{inner}</car>"

    def garage_inner(self) -> str:
        return "".join(self.car_xml(c) for c in self.cars)

    def dealer_categories_xml(self) -> str:
        # ShopMenu builds any menu depth from the dealerCategories tree:
        # i = category id, pi = parent (0 at root), n = name, c = has children
        # (1 branch, 0 leaf; a leaf lists the <car> nodes whose pi matches its
        # id), cl = dot colour. The mock's tree follows the original showroom:
        # OE Cars (branch) -> manufacturer leaves; Premium Cars; Trophy Cars.
        parts = []
        for cat in self.categories:
            parent = int(cat.get("parent", 0))
            has_child = 0 if cat.get("leaf", True) else 1
            parts.append(
                f"<cat i='{int(cat['id'])}' pi='{parent}' n='{cat['name']}' c='{has_child}' cl='{cat.get('color', '888888')}'/>"
            )
        return ("<dealerCategories>" + "".join(parts) + "</dealerCategories>").replace("'", '"')

    EFFECT_KEYS = ("torque_pct", "redline_add", "weight_lb", "grip_add", "stick_add", "disp_add",
                   "compression", "air_flow_add", "fuel_flow_add", "turbo_flow", "max_psi", "default_psi", "air_hpi",
                   "piston_dur", "rod_dur", "valve_dur", "gasket_dur", "block_dur",
                   "nitrous_tank", "nitrous_shot", "nitrous_bottles")

    def gear_spec(self, model: dict[str, Any]) -> dict[str, Any]:
        """Stock gear ratios for an engine XML: f..k = grs[1..6] (0 = no such gear), l = final drive.
        24 models use original player-posted ratios (nittolegends.com forum thread 81812 via the
        Wayback Machine, plus the three starter cars from the weebly archive); the rest are
        labelled real-world references or placeholders in dealer.json ('gears': {ratios, final, source})."""
        g = model.get("gears") if isinstance(model, dict) else None
        if isinstance(g, dict) and isinstance(g.get("ratios"), list) and g["ratios"]:
            ratios = [float(x) for x in g["ratios"]][:6]
            while len(ratios) < 6:
                ratios.append(0.0)
            return {"ratios": ratios, "final": float(g.get("final", 3.9) or 3.9),
                    "source": str(g.get("source", "dealer.json"))}
        return {"ratios": [3.2, 2.0, 1.4, 1.05, 0.85, 0.7], "final": 3.9, "source": "placeholder default"}

    def car_gear_spec(self, car: Car | None) -> dict[str, Any]:
        """Effective gear set for a car: a custom set bought with buygears wins over the stock dealer.json set."""
        model = self.models_by_id.get(car.model, {}) if car is not None else {}
        stock = self.gear_spec(model)
        custom = (car.extra or {}).get("custom_gears") if car is not None else None
        if isinstance(custom, dict) and isinstance(custom.get("ratios"), list):
            ratios = [float(x) for x in custom["ratios"]][:6]
            while len(ratios) < 6:
                ratios.append(0.0)
            return {
                "ratios": ratios,
                "final": float(custom.get("final", stock["final"])),
                "source": str(custom.get("source") or "custom: bought in-game via Drivetrain Custom Gear Box"),
            }
        return stock

    def gear_info_xml(self, car: Car) -> str:
        """getgearinfo reply XML for the Custom Gear Ratio editor (showGearRatio reads firstChild.firstChild)."""
        spec = self.car_gear_spec(car)
        ratios = (list(spec["ratios"]) + [0.0, 0.0, 0.0, 0.0, 0.0, 0.0])[:6]
        attrs = {f"g{i + 1}": f"{float(v):.3f}" for i, v in enumerate(ratios)}
        attrs["fg"] = f"{float(spec['final']):.3f}"
        return "<gears><gear " + " ".join(f'{k}="{v}"' for k, v in attrs.items()) + "/></gears>"

    def buy_gears_locked(self, acid_raw: Any, pt: str, raw_vals: list[Any]) -> tuple[int, int]:
        """Buy a custom gear set for one owned car (the client's buygears action).

        Returns (status, new_balance). Positive status: 2 = paid cash (balance = money),
        1 = paid points (balance = points). Negative errors mirror buyGearsCB() in frame_12/DoAction.as:
        0 engine/car unavailable on the client side, -1 too many gears, -2 negative value, -3 missing value,
        -4 ratios not in descending order, -5/-6 insufficient cash/points, -7 value above 10,
        -8 impounded, -9 locked, -10 not yours, -11/-12/-13 1st/2nd/3rd gear too low, -14 final drive too low,
        -15 expired test drive. The mock does not sell test drives, and cars have no lock flag.
        """
        target = parse_int(acid_raw, -1)
        if target in self.impounded:
            return -8, 0
        car = self.find_car(target)
        if car is None:
            return -10, 0
        stock_ratios = self.gear_spec(self.models_by_id.get(car.model, {})).get("ratios", [])
        n_gears = sum(1 for r in stock_ratios[:6] if float(r) > 0)
        n_gears = max(1, min(6, n_gears))
        if len(raw_vals) != 7:
            return -3, 0
        vals: list[float] = []
        for raw in raw_vals:
            txt = str(raw).strip() if raw is not None else ""
            try:
                v = float(txt)
            except (TypeError, ValueError):
                return -3, 0
            if not math.isfinite(v):
                return -3, 0
            vals.append(round(v, 3))
        ratios, fg = vals[:6], vals[6]
        if any(v < 0 for v in vals):
            return -2, 0
        if any(v > 10.0 for v in vals):
            return -7, 0
        # Gears the car does not have must stay 0; gears it does have need a positive value.
        if any(v != 0.0 for v in ratios[n_gears:]):
            return -1, 0
        if any(v <= 0.0 for v in ratios[:n_gears]) or fg <= 0.0:
            return -3, 0
        if ratios[0] <= 2.50:
            return -11, 0
        if n_gears >= 2 and ratios[1] <= 1.60:
            return -12, 0
        if n_gears >= 3 and ratios[2] <= 1.20:
            return -13, 0
        if fg <= 2.50:
            return -14, 0
        if any(ratios[i] <= ratios[i + 1] for i in range(n_gears - 1)):
            return -4, 0
        price_cash = int(self.gear_cfg.get("cash", 125))
        price_points = int(self.gear_cfg.get("points", 23))
        if pt == "m":
            if self.money < price_cash:
                return -5, 0
            self.money -= price_cash
            paid: dict[str, Any] = {"paid_cash": price_cash}
            status, balance = 2, self.money
        elif pt == "p":
            if self.points < price_points:
                return -6, 0
            self.points -= price_points
            paid = {"paid_points": price_points}
            status, balance = 1, self.points
        else:
            return -5, 0
        car.extra["custom_gears"] = {
            "ratios": [float(v) for v in ratios],
            "final": float(fg),
            "source": "custom: bought in-game via Drivetrain Custom Gear Box (buygears)",
            **paid,
        }
        return status, balance

    def _installed_effects(self, car: Car) -> dict[str, float]:
        eff = {k: 0.0 for k in self.EFFECT_KEYS}
        for owned in self.installed_parts(car.i):
            p = self.parts_by_id.get(owned.part_id)
            if not p:
                continue
            for k, v in (p.get("effects") or {}).items():
                if k in eff:
                    eff[k] += float(v)
        return eff

    def _engine_base(self, car: Car, engine: Engine | None) -> dict[str, Any]:
        model = self.models_by_id.get(car.model, {})
        model_specs = self.engine_specs(model)
        if engine is not None and engine.spec:
            spec = self.finish_engine_spec({k: v for k, v in engine.spec.items() if k != "weight"})
        else:
            spec = self.finish_engine_spec({k: v for k, v in model_specs.items() if k != "weight"})
        return {
            "spec": spec,
            "weight": float(model.get("weight", 3000) or 3000),
            "base_grip": float(model_specs["base_grip"]),
        }

    def vehicle_profile(self, car: Car | None = None) -> dict[str, Any]:
        """Mock base vehicle numbers plus installed-part effects and the client RaceEngine physics inputs.
        Everything here is a mock placeholder except the attribute meanings, which are the client's own."""
        if car is None:
            car = next((c for c in self.cars if c.sel), self.cars[0] if self.cars else None)
        engine = self.engine_for_car(car.i) if car is not None else None
        base = self._engine_base(car, engine) if car is not None else None
        spec = base["spec"] if base else {}
        eff = self._installed_effects(car) if car is not None else {k: 0.0 for k in self.EFFECT_KEYS}
        et = engine.et if engine else 1
        cfg = self.engine_cfg
        hpi = round(max(-0.9, eff["torque_pct"]), 4)
        stock_redline = int(spec.get("redline", 6500)) if spec else 6500
        final_redline = max(3000, int(round(stock_redline + eff["redline_add"])))
        default_sl = max(1000, final_redline - 300)
        shift_rpm = engine.shift_rpm if (engine and 500 <= engine.shift_rpm) else default_sl
        weight = max(1200.0, (base["weight"] if base else 3000.0) + eff["weight_lb"])
        grip = round((base["base_grip"] if base else 1.05) + eff["grip_add"], 3)
        flow_base = float(spec.get("airflow", 19.0)) if spec else 19.0
        peak_tq = float(spec.get("peak_tq", 150.0)) if spec else 0.0
        base_disp = float(spec.get("disp", 2.0)) if spec else 2.0
        disp_add = eff["disp_add"]
        if disp_add and base_disp > 0:
            # e.g. "Hunter Dura-made III Block +0.4L": extra displacement scales stock torque and airflow
            peak_tq = round(peak_tq * (base_disp + disp_add) / base_disp, 4)
            flow_base = round(float(cfg.get("airflow_base", 10.0))
                              + float(cfg.get("airflow_per_l", 2.5)) * (base_disp + disp_add), 4)
        gear = self.car_gear_spec(car) if car is not None else self.gear_spec({})
        wheel_in = float(self.models_by_id.get(car.model, {}).get("wheel", 17) or 17) if car is not None else 17.0
        tire_radius = round((wheel_in + 8.5) / 24.0, 4)   # mock estimate: rim + 4.25 in sidewall, in feet
        z_limit = round(max(1.0, flow_base + eff["air_flow_add"]), 2)      # engine XML <z> overallAirFlowLimit
        y_limit = round(max(1.0, flow_base + eff["fuel_flow_add"]), 2)     # engine XML <y> fuelFlowLimit
        airhpi = round(eff["air_hpi"], 4)                                  # engine XML <w> airhpi (system power)
        compression = round(eff["compression"], 3)                         # engine XML <ac> pistonCompressionLevel
        durs_cfg = cfg.get("base_durability", {})
        durability = {
            "piston": max(10.0, float(durs_cfg.get("piston", 120)) + eff["piston_dur"]),
            "rod": max(10.0, float(durs_cfg.get("rod", 140)) + eff["rod_dur"]),
            "valve": max(10.0, float(durs_cfg.get("valve", 110)) + eff["valve_dur"]),
            "gasket": max(10.0, float(durs_cfg.get("gasket", 130)) + eff["gasket_dur"]),
            "block": max(10.0, float(durs_cfg.get("block", 160)) + eff["block_dur"]),
        }
        if et == 2:
            boost_type, def_boost = "T", int(cfg.get("default_boost", {}).get(2, 6))
        elif et == 3:
            boost_type, def_boost = "S", int(cfg.get("default_boost", {}).get(3, 5))
        else:
            boost_type, def_boost = "N", 0
        if et in (2, 3):
            max_psi = int(round(eff["max_psi"])) or (6 if et == 2 else 5)
            turbo_flow = round(eff["turbo_flow"], 2) or round(max(4.0, z_limit * 0.7), 2)
            # Without a boost controller the wastegate / pulley rating sets the boost; the controller
            # can move it anywhere from 0 to maxPsi.
            rated = int(round(eff["default_psi"])) or def_boost
            if engine is not None and engine.boost >= 0:
                boost_setting = max(0, min(int(engine.boost), max_psi))
            else:
                boost_setting = min(rated, max_psi)
            def_boost = min(rated, max_psi)
        else:
            max_psi = 0
            turbo_flow = z_limit            # naturally aspirated: the engine breathes up to its overall flow limit
            boost_setting = 0
        chip = max(-5, min(5, int(engine.chip if engine else 0)))
        return {
            "car": car.i if car else 0,
            "model": car.model if car else 0,
            "engine_name": engine.name if engine else "",
            "weight": weight,
            "stock_redline": stock_redline,
            "redline": final_redline,
            "rev_limit": final_redline + 200,
            "peak_tq": peak_tq,
            "peak_rpm": int(spec.get("peak_rpm", 4600)) if spec else 4600,
            "torque_curve": dict(spec["torque_curve"]) if spec.get("torque_curve") else None,
            "disp": round(base_disp + disp_add, 3),
            "disp_add": disp_add,
            "gears": gear["ratios"],
            "final": gear["final"],
            "gears_source": gear["source"],
            "tire_radius": tire_radius,
            "torque_scale": round(1.0 + hpi, 4),
            "hpi": hpi,
            "grip": grip,
            "stick": eff["stick_add"],
            "cyl": int(spec.get("cyl", 4)) if spec else 4,
            "forced": str(spec.get("forced", "na")) if spec else "na",
            "parts_torque_pct": eff["torque_pct"],
            "et": et,
            "boost": engine.boost if engine else -1,
            "boost_setting": boost_setting,
            "default_boost": def_boost,
            "boost_type": boost_type,
            "chip": chip,
            "max_boost": max_psi,
            "shift_rpm": shift_rpm,
            "z_limit": z_limit,
            "fuel_limit": y_limit,
            "turbo_flow": turbo_flow,
            "airhpi": airhpi,
            "compression": compression,
            "durability": durability,
            "wear": self.car_wear_values(car),
        }

    def torque_values(self, car: Car | None = None) -> list[float]:
        """101-point STOCK torque curve (lb-ft at rpm = index * 100); parts act through the engine XML modifiers."""
        prof = self.vehicle_profile(car)
        peak_tq, peak_rpm, red = prof["peak_tq"], prof["peak_rpm"], prof["redline"]
        curve = prof.get("torque_curve")
        vals: list[float] = []
        if curve:
            # Per-model stock curve override (Milestone 14): strong low/mid range, then a
            # deliberate top-end falloff so shifting later does not turn the stock tC into a
            # 13.9 s car. The absolute peak follows displacement parts via prof["peak_tq"].
            low = float(curve.get("low_fraction", 0.75))
            start = float(curve.get("start_fraction", 0.80))
            end_frac = float(curve.get("end_fraction", 0.10))
            exp = float(curve.get("falloff_exp", 1.6))
            for i in range(101):
                rpm = i * 100
                if rpm <= 1000:
                    f = low + (start - low) * rpm / 1000.0
                elif rpm <= peak_rpm:
                    f = start + (1.0 - start) * (rpm - 1000) / max(1, peak_rpm - 1000)
                elif rpm <= red:
                    x = (rpm - peak_rpm) / max(1, red - peak_rpm)
                    f = 1.0 - (1.0 - end_frac) * (x ** exp)
                else:
                    f = max(0.02, end_frac * 0.5)
                vals.append(round(max(peak_tq * f, 0.0), 2))
            return vals
        for i in range(101):
            rpm = i * 100
            if rpm <= 1000:
                f = 0.75 + 0.05 * rpm / 1000.0
            elif rpm <= peak_rpm:
                f = 0.80 + 0.20 * (rpm - 1000) / max(1, peak_rpm - 1000)
            elif rpm <= red:
                f = 1.0 - 0.18 * (rpm - peak_rpm) / max(1, red - peak_rpm)
            else:
                f = max(0.15, 0.82 - 0.5 * (rpm - red) / 1200.0)
            vals.append(round(max(peak_tq * f, 0.0), 2))
        return vals

    def simulate_dyno(self, car: Car | None = None) -> dict[str, Any]:
        """Python mirror of the client's runEngineDyno() sweep (Lscr-103.js + RaceEngine.calculateExtraHpi in
        Lscr-102.js). Used by tests/dev tools to predict what the real client will draw from engine_xml()."""
        prof = self.vehicle_profile(car)
        tq = self.torque_values(car)
        boost = prof["boost_setting"]
        if prof["boost_type"] == "T":
            boost_lag, boost_range = 0.7 * boost, 1.7 * boost
        else:
            boost_lag, boost_range = 0.0, float(boost)
        pb = prof["turbo_flow"] * 0.0075 * prof["stock_redline"]
        rows = []
        for i in range(17, 101):
            rpm = i * 100
            if rpm > prof["rev_limit"]:
                break
            pos_tq = tq[i] if i < len(tq) else 0.0
            rpm_boost = min(1.0, rpm / pb) if pb > 0 else 1.0
            hp_boost = (rpm_boost * boost_range - boost_lag) * 7.5 / 100.0
            if hp_boost < 0:
                hp_boost = 0.0
            boost_psi = max(0.0, rpm_boost * boost_range - boost_lag)
            ac = prof["compression"]
            if ac < 0:
                comp = -(ac * -0.4 - boost_psi * 5) / 100.0
                if comp > 0:
                    comp = 0.0
            elif ac > 0:
                comp = (ac * 2 - boost_psi) / 100.0
            else:
                comp = 0.0
            tfs = (boost_psi / prof["max_boost"] * prof["turbo_flow"]) if prof["max_boost"] > 0 else prof["turbo_flow"]
            if prof["z_limit"] > tfs:
                air_delta = prof["z_limit"] - tfs
                air_limit = tfs
            else:
                air_delta = tfs - prof["z_limit"]
                air_limit = prof["z_limit"]
            fuel_setting = air_limit + prof["chip"]
            if fuel_setting > prof["fuel_limit"]:
                fuel_setting = prof["fuel_limit"]
            danger = air_limit
            af_meter = fuel_setting - air_limit
            af_delta = max(1.0, abs(af_meter))
            if air_limit > fuel_setting:
                damage_risk = danger * af_delta * (0.09 if af_delta > 5 else 0.07)
                af_power = min(10.0, af_delta * 2.5)
            else:
                damage_risk = danger / af_delta / 100.0
                af_power = 1.0 / af_delta
                if af_power < 0.1:
                    af_power = 0.0
            air_loss = air_delta / 2.0
            boost_used = air_limit - air_loss
            ecu = af_power / 100.0
            system_power = prof["airhpi"] - air_loss / 100.0
            boost_power = hp_boost * boost_used / 100.0
            total = 1.0 + prof["hpi"] + boost_power + system_power + ecu + comp
            tq_out = math.floor(pos_tq * total * 100.0) / 100.0
            rows.append({
                "rpm": rpm, "tq": tq_out, "hp": round(tq_out * rpm / 5252.0, 2),
                "boost_psi": round(boost_psi, 3), "airflow_limit": round(air_limit, 3),
                "air_fuel": round(af_meter, 3),
                "flow_maxed": 0 if prof["z_limit"] < tfs else 1,
                "boost_power": round(boost_power, 4), "system_power": round(system_power, 4),
                "ecu_tune": round(ecu, 4), "compression_delta": round(comp, 4), "damage_risk": round(damage_risk, 3),
            })
        peak_tq_row = max(rows, key=lambda r: r["tq"]) if rows else None
        peak_hp_row = max(rows, key=lambda r: r["hp"]) if rows else None
        return {"rows": rows, "peak_tq": peak_tq_row, "peak_hp": peak_hp_row}

    def engine_xml(self, car: Car | None = None) -> str:
        """Engine setup XML for RaceEngine.startRace() (practice, dyno) / getOneCarEngineCB()."""
        prof = self.vehicle_profile(car)
        nstate = self.car_nitrous_state(car)
        d = prof["durability"]
        wear = prof["wear"]
        gears = prof["gears"]
        attrs = {
            # RaceEngine.startRace attrs (root element must be named n2)
            "r": f"{prof['weight']:.0f}", "v": f"{prof['hpi']:.4f}", "a": str(prof["stock_redline"]),
            "n": str(prof["redline"]), "o": str(prof["rev_limit"]),
            "s": f"{prof['tire_radius']:.4f}", "b": "0", "p": f"{prof['grip']:.3f}", "c": "0",
            "e": str(prof["boost_setting"]), "d": prof["boost_type"],
            "f": f"{gears[0]:g}", "g": f"{gears[1]:g}", "h": f"{gears[2]:g}",
            "i": f"{gears[3]:g}", "j": f"{gears[4]:g}", "k": f"{gears[5]:g}", "l": f"{prof['final']:g}",
            "q": str(int(round(nstate["shot"]))) if nstate["installed"] else "0",
            "m": f"{nstate['remaining']:.2f}" if nstate["installed"] else "0",
            "t": f"{nstate['tank']:g}" if nstate["installed"] else "0",
            "u": str(prof["max_boost"]),
            "w": f"{prof['airhpi']:.4f}", "x": f"{prof['turbo_flow']:.2f}",
            "y": f"{prof['fuel_limit']:.2f}", "z": f"{prof['z_limit']:.2f}",
            "aa": str(prof["cyl"]), "ab": str(prof["cyl"] * 4), "ac": f"{prof['compression']:.3f}", "ad": str(prof["chip"]),
            "ae": f"{d['piston']:.0f}", "af": f"{d['rod']:.0f}", "ag": f"{d['valve']:.0f}",
            "ah": f"{d['gasket']:.0f}", "ai": f"{d['block']:.0f}",
            "aj": f"{wear['piston']:.2f}", "ak": f"{wear['rod']:.2f}", "al": f"{wear['valve']:.2f}",
            "am": f"{wear['gasket']:.2f}", "an": f"{wear['block']:.2f}",
            "ao": "100", "ap": f"{wear['oil']:.2f}", "at": "100", "au": "100",
            "av": f"{wear['oil_filter']:.2f}", "aw": "100", "ax": f"{wear['coolant']:.2f}",
            "aq": "0", "ar": "1" if prof["stick"] > 0 else "0", "as": "0",
            # Flash gauge fields read by getOneCarEngineCB()
            "es": "1", "sl": str(prof["shift_rpm"]), "sg": "0", "rc": "1", "tmp": "0",
        }
        xml = "<n2 " + " ".join(f"{k}='{v}'" for k, v in attrs.items()) + "/>"
        return xml.replace("'", '"')

    def two_racers_cars_xml(self, acid: str, acid2: str = "") -> str:
        """Reply for gettworacerscars: two <car> nodes in the order asked (r1acid, r2acid).

        A node is the player's own car, a computer racer's virtual car (ids 90001+ from
        tournaments.json), or an empty <car></car> for a blank lane (for example r2acid=0 during
        solo qualifying). The client's raceGetTwoRacersCarsCB indexes childNodes[0] and [1].
        """
        def node_for(raw: Any, first: bool = False) -> str:
            text = str(raw if raw is not None else "").strip()
            if not text or text == "0":
                return "<car></car>"
            try:
                car_lookup = int(text)
            except ValueError:
                car_lookup = None
            if car_lookup is not None and car_lookup > usedcars_mod.ACI_BASE:
                # Used Cars listing snapshot (trade offer detail draws both listed cars).
                try:
                    snap = self.sim.usedcar_car_xml(car_lookup)
                except Exception:
                    snap = None
                return snap or "<car></car>"
            car = self.find_car(text)
            if car is not None:
                return self.car_xml(car, selected=True)
            racer = None
            if car_lookup is not None:
                # Prefer the live sim record so a bot's newly bought model and colour
                # show up immediately in a race view even before the cache refreshes.
                try:
                    racer = self.sim.player_by_car(car_lookup)
                except Exception:
                    racer = None
                if racer is None:
                    racer = self.ct_racers_by_car.get(car_lookup)
            if racer is not None:
                return self.ct_car_xml(racer)
            if first and self.cars:
                return self.car_xml(self.cars[0], selected=True)
            return "<car></car>"

        return "<n2>" + node_for(acid, first=True) + node_for(acid2) + "</n2>"

    def dealer_cars_xml(self) -> str:
        # One <car> node per (model, dealership) pair. The client's dealer
        # screen filters by l == current dealership lid and pi == category id.
        # i is the client cache car id, so the preview/logos load
        # cache/car/packages/<i>f|b and cache/car/logo_<i>.swf.
        cars = []
        for m in self.models:
            mid = int(m["id"])
            for loc in sorted(int(v) for v in m.get("locs", [])):
                swatches = "".join(f"<swatch cd='{c}'/>" for c in m.get("swatches", ["E0E0E0"]))
                # Optional display overrides: the old showroom shows layout
                # (eo "Front" + " engine, "), an engine code/name in et, a
                # transmission caption in tt, and sw/st warnings; physics still
                # comes from engine/disp/drive/weight/zero60.
                eo = m.get("eo", "Front")
                et = m.get("et", m.get("disp", "2.0L"))
                tt = m.get("tt", m.get("trans", "5-speed"))
                sw = int(m.get("sw", m.get("weight", 3000)))
                st = m.get("st", m.get("zero60", 8.0))
                cars.append(
                    f"<car i='{mid}' pi='{int(m['cat'])}' l='{loc}' n='{m['name']}' "
                    f"p='{int(m.get('cash', 0))}' pp='{int(m.get('points', -1))}' g='{m.get('grade', 'Class D')}' "
                    f"y='{int(m.get('year', 2010))}' mo='{int(m.get('mo', 0))}' eo='{eo}' "
                    f"dt='{m.get('drive', 'FWD')}' np='{int(m.get('seats', 4))}' ct='{m.get('body', 'Coupe')}' "
                    f"et='{et}' tt='{tt}' sw='{sw}' "
                    f"st='{st}' cbl='0' cb='0' po='0' poc='0' rid='0' "
                    f"rh='{int(m.get('ride', 3))}' ws='{int(m.get('wheel', 16))}' wid='{mid}' ts='{int(m.get('tire', 0))}' "
                    f"led='Available now at this dealership.'>{swatches}</car>"
                )
        xml = "<dealerCars>" + "".join(cars) + "</dealerCars>"
        return xml.replace("'", '"')

    # --- In-game teams (Milestone 31, mock; server side of the stock Team HQ) ---

    def _teams_raw(self) -> list[dict[str, Any]] | None:
        """Team registry from the simulator, or None when the simulator is unreachable."""
        try:
            raw = self.sim.teams()
        except Exception as exc:
            log("teams: simulator unavailable:", repr(exc))
            return None
        return [dict(t) for t in (raw or []) if isinstance(t, dict)]

    def _team_views(self, accounts: list[Any] | None = None) -> list[dict[str, Any]]:
        """Resolved team views with live local-account names and SC applied."""
        raw = self._teams_raw()
        if raw is None:
            return []
        states: list[Any] = []
        for st in list(accounts or []) + [self]:
            if st is not None and st not in states:
                states.append(st)
        return teamxml.apply_accounts(raw, states)

    def reconcile_team(self, raw: list[dict[str, Any]] | None = None) -> bool:
        """Sync this account's team membership from the simulator registry.

        Returns True when the account is on a team.  If the simulator is down the
        stored account fields are kept untouched.
        """
        if raw is None:
            raw = self._teams_raw()
        if raw is None:
            return bool(getattr(self, "team_id", 0))
        mine = None
        for t in raw:
            for m in t.get("members") or []:
                if str(m.get("i")) == str(self.aid):
                    mine = (t, m)
                    break
            if mine:
                break
        if mine:
            t, m = mine
            self.team_id = int(t.get("id", 0) or 0)
            self.team_role = int(m.get("tr", 0) or 0)
            self.team_name = str(t.get("name", "") or "")
            return True
        self.team_id = 0
        self.team_role = 0
        self.team_name = ""
        return False

    def _team_action(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            res = self.sim.team_action(action, payload or {})
            return res if isinstance(res, dict) else {"ok": False, "code": 0}
        except Exception as exc:
            log("team action", action, "-> simulator unavailable:", repr(exc))
            return {"ok": False, "code": 0}

    def pop_team_pushes(self) -> list[tuple[str, list[tuple[str, Any]]]]:
        """Queued server->client team pushes (consumed by the socket session)."""
        out = list(getattr(self, "_team_pushes", []) or [])
        if getattr(self, "_team_pushes", None):
            self._team_pushes.clear()
        return out

    def accept_team_upload(self, body: bytes, content_type: str) -> tuple[int, dict[str, Any]]:
        """Consume the pending /AccountUpload.aspx POST for this account.

        Returns (HTTP status, info) mirroring the stock AvatarUploadBox error codes:
        200 ok, 404 bad format, 406 too large, 408 wrong format, 409 write error,
        410 script error / no pending request / not the leader.
        """
        pending = getattr(self, "_pending_team_upload", None)
        if not isinstance(pending, dict) or time.time() > float(pending.get("expires", 0.0)):
            self._pending_team_upload = None
            return 410, {"ok": False, "error": "no pending team avatar upload"}
        if str(pending.get("aid") or "") != str(self.aid):
            return 410, {"ok": False, "error": "pending upload belongs to another account"}
        data = extract_upload_file(body, content_type)
        self._pending_team_upload = None
        if data is None:
            return 404, {"ok": False, "error": "no JPEG file in upload"}
        if len(data) > simteams_mod.AVATAR_MAX_BYTES:
            return 406, {"ok": False, "error": "image larger than 1 MB"}
        if len(data) < 4 or data[:3] != b"\xff\xd8\xff" or b"\xff\xd9" not in data[-64:]:
            return 408, {"ok": False, "error": "JPG format required"}
        res = self._team_action("set_avatar", {
            "tid": int(pending.get("tid") or 0), "actor": self.aid,
            "data_b64": base64.b64encode(data).decode("ascii"),
        })
        code = int(res.get("code", 0) or 0)
        if code == 1:
            self.team_id = int(pending.get("tid") or self.team_id or 0)
            log("TEAM AVATAR uploaded tid", pending.get("tid"), "aid", self.aid, "bytes", len(data),
                "fn", pending.get("fn"))
            return 200, {"ok": True, "tid": int(pending.get("tid") or 0), "bytes": len(data),
                         "avatar_updated_at": res.get("avatar_updated_at")}
        if code == -3:
            return 406, {"ok": False, "error": "image larger than 1 MB"}
        if code == -2:
            return 408, {"ok": False, "error": "JPG format required"}
        if code == -4:
            return 409, {"ok": False, "error": "could not store team avatar"}
        return 410, {"ok": False, "error": "not allowed to update this team avatar", "code": code}

    @staticmethod
    def _team_find(views: list[dict[str, Any]], tid: Any) -> dict[str, Any] | None:
        try:
            wanted = int(tid)
        except (TypeError, ValueError):
            return None
        return next((t for t in views if int(t.get("id", 0) or 0) == wanted), None)

    def _credit_human(self, aid: Any, amount: Any, accounts: list[Any] | None = None) -> bool:
        """Credit a local account wallet (team disbursement / returned funds share)."""
        try:
            amt = int(amount)
        except (TypeError, ValueError):
            return False
        if amt <= 0:
            return False
        states: list[Any] = []
        for st in list(accounts or []) + [self]:
            if st is not None and st not in states:
                states.append(st)
        for st in states:
            if str(getattr(st, "aid", "")) == str(aid):
                with st.lock:
                    st.money = int(st.money) + amt
                return True
        return False

    def team_command(self, cmd: str, fields: list[str], accounts: list[Any] | None = None) -> tuple[str | None, list[tuple[str, Any]]]:
        """Handle one team socket command. Returns (reply action, proplist fields) or (None, [])."""
        def iarg(idx: int, default: int = 0) -> int:
            if len(fields) <= idx:
                return default
            try:
                return int(float(str(fields[idx]).strip()))
            except (TypeError, ValueError):
                return default

        def sarg(idx: int) -> str:
            return str(fields[idx]).strip() if len(fields) > idx else ""

        if cmd == "TC":
            raw = self._teams_raw()
            if raw is None:
                return "TCRT", [("s", 0)]
            self.reconcile_team(raw)
            name = re.sub(r"\s+", " ", (fields[1] if len(fields) > 1 else "")).strip()
            ok, clean = simteams_mod.valid_team_name(name)
            if self.team_id:
                return "TCRT", [("s", -1)]
            if not ok:
                log("TEAM CREATE invalid name", repr(name))
                return "TCRT", [("s", 0)]
            if any(str(t.get("name", "")).lower() == clean.lower() for t in raw):
                return "TCRT", [("s", -2)]
            if int(self.sc) < simteams_mod.CREATE_SC_MIN:
                log("TEAM CREATE denied: need", simteams_mod.CREATE_SC_MIN, "SC, account has", self.sc)
                return "TCRT", [("s", -5)]
            res = self._team_action("create", {
                "name": clean, "aid": self.aid, "creator_name": self.username,
                "kind": "human", "creator_sc": int(self.sc),
            })
            if res.get("ok"):
                team = res.get("team") or {}
                self.team_id = int(team.get("id") or 0)
                self.team_role = 1
                self.team_name = str(team.get("name") or clean)
                log("TEAM CREATE ok id", self.team_id, repr(clean), "leader", self.aid, "SC", self.sc)
                return "TCRT", [("s", 1), ("id", self.team_id)]
            code = int(res.get("code", 0) or 0)
            log("TEAM CREATE failed s", code, repr(clean), "SC", self.sc)
            return "TCRT", [("s", code)]

        if cmd == "TDP":
            amount = iarg(1, 0)
            if not self.team_id:
                return "TDEP", [("s", 0)]
            if amount <= 0 or amount > simteams_mod.MAX_AMOUNT:
                return "TDEP", [("s", -2)]
            if amount > int(self.money):
                return "TDEP", [("s", -1)]
            res = self._team_action("deposit", {
                "tid": self.team_id, "aid": self.aid, "amount": amount,
                "actor_name": self.username, "actor_sc": int(self.sc),
            })
            code = int(res.get("code", 0) or 0)
            if code == 1:
                self.money = int(self.money) - amount
                log("TEAM DEPOSIT", amount, "team", self.team_id, "by", self.aid, "balance", self.money)
            return "TDEP", [("s", code)]

        if cmd == "TW":
            amount = iarg(1, 0)
            if not self.team_id:
                return "TWDL", [("s", 0)]
            res = self._team_action("withdraw", {"tid": self.team_id, "aid": self.aid, "amount": amount})
            code = int(res.get("code", 0) or 0)
            if code == 1:
                self.money = int(self.money) + amount
                log("TEAM WITHDRAW", amount, "team", self.team_id, "by", self.aid, "balance", self.money)
            return "TWDL", [("s", code)]

        if cmd == "TDB":
            amount = iarg(1, 0)
            target = sarg(2)
            if not self.team_id:
                return "TDSP", [("s", 0)]
            res = self._team_action("disburse", {
                "tid": self.team_id, "actor": self.aid, "target": target, "amount": amount,
            })
            code = int(res.get("code", 0) or 0)
            if code == 1:
                if res.get("credit_kind") == "human":
                    self._credit_human(res.get("credit_aid"), res.get("credit_amount"), accounts)
                log("TEAM DISBURSE", amount, "team", self.team_id, "to", target, "kind", res.get("credit_kind"))
            return "TDSP", [("s", code)]

        if cmd == "TQ":
            if not self.team_id:
                return "TQ", [("s", 0)]
            res = self._team_action("quit", {"tid": self.team_id, "aid": self.aid})
            code = int(res.get("code", 0) or 0)
            if code == 1:
                # Stock Quit dialog: ownership is forfeited to the remaining members;
                # no wallet refund.  Team funds remain with the team.
                self.team_id = 0
                self.team_role = 0
                self.team_name = ""
                # The stock teamQuitCB(s=1) never invokes the dialog callback, so the
                # client only clears its team state on the server-pushed TNR d=0
                # (teamRoleCB(0) -> "Off the Team", clears GlobalData ti/tr, Team HQ).
                self._team_pushes.append(("TNR", [("d", 0), ("m", 0)]))
                log("TEAM QUIT by", self.aid, "forfeited", int(res.get("forfeited", 0) or 0),
                    "disbanded", res.get("disbanded"))
            return "TQ", [("s", code)]

        if cmd == "TAT":
            tid = iarg(1, 0)
            res = self._team_action("accept", {"tid": tid, "aid": self.aid, "name": self.username})
            code = int(res.get("code", 0) or 0)
            if code == 1:
                self.reconcile_team()
                log("TEAM JOIN ok", self.aid, "-> team", self.team_id, repr(self.team_name), "role", self.team_role)
            return "TACPT", [("s", code)]

        if cmd == "TK":
            target = sarg(1)
            if not self.team_id:
                return "TKCK", [("s", -2)]
            res = self._team_action("kick", {"tid": self.team_id, "actor": self.aid, "target": target})
            code = int(res.get("code", 0) or 0)
            return "TKCK", [("s", code)]

        if cmd == "TCR":
            target, role, max_bet = sarg(1), iarg(2, 0), iarg(3, -1)
            if not self.team_id:
                return "TCR", [("s", -1)]
            res = self._team_action("role", {
                "tid": self.team_id, "actor": self.aid, "target": target, "role": role, "max_bet": max_bet,
            })
            code = int(res.get("code", 0) or 0)
            if code == 1:
                self.reconcile_team()
            return "TCR", [("s", code)]

        if cmd == "TUB":
            target, max_bet = sarg(1), iarg(2, -1)
            if not self.team_id:
                return "TUB", [("s", -1)]
            res = self._team_action("max_bet", {
                "tid": self.team_id, "actor": self.aid, "target": target, "max_bet": max_bet,
            })
            return "TUB", [("s", int(res.get("code", 0) or 0))]

        if cmd == "TL":
            if not self.team_id:
                return "TLSD", [("s", 0)]
            res = self._team_action("stepdown", {"tid": self.team_id, "aid": self.aid})
            code = int(res.get("code", 0) or 0)
            if code == 1:
                self.reconcile_team()
                log("TEAM STEPDOWN by", self.aid, "-> new leader", res.get("new_leader"), "role now", self.team_role)
            return "TLSD", [("s", code)]

        return None, []

    # --- In-game leaderboard (Milestone 26, reconstructed from client XML parsing) ---

    def _leaderboard_sim_data(self) -> tuple[list[dict[str, Any]], int]:
        """Simulated-player rows and the legacy spare-car price, or ([], 4500) when the sim is down."""
        price = 4500
        try:
            dash_fn = getattr(self.sim, "dashboard", None)
            if callable(dash_fn):
                snap = dash_fn()
                if isinstance(snap, dict) and isinstance(snap.get("racers"), list):
                    price = parse_int((snap.get("sim") or {}).get("bot_car_price", price), price)
                    return snap["racers"], max(1, price)
        except Exception as exc:
            log("leaderboard: simulator dashboard unavailable:", repr(exc))
        try:
            players = list(self.sim.players() or [])
        except Exception as exc:
            log("leaderboard: simulator players unavailable:", repr(exc))
            players = []
        try:
            sm = self.sim.summary()
            if isinstance(sm, dict):
                price = parse_int(sm.get("bot_car_price", price), price)
        except Exception:
            pass
        return players, max(1, price)

    def _leaderboard_human_players(self, accounts: list[Any] | None = None) -> list[dict[str, Any]]:
        """Real local account rows for the leaderboard (SC, cash, owned cars, home)."""
        states: list[Any] = []
        for st in (accounts or [self]):
            if st is not None and st not in states:
                states.append(st)
        if self not in states:
            states.insert(0, self)
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for st in states:
            aid = str(getattr(st, "aid", "") or "").strip()
            if not aid or aid in seen:
                continue
            seen.add(aid)
            models: list[int] = []
            for car in getattr(st, "cars", []) or []:
                mid = parse_int(getattr(car, "model", 0), 0)
                if mid > 0:
                    models.append(mid)
            imp = getattr(st, "impounded", {}) or {}
            if isinstance(imp, dict):
                for item in imp.values():
                    car = item[0] if isinstance(item, (tuple, list)) and item else item
                    mid = parse_int(getattr(car, "model", 0), 0)
                    if mid > 0:
                        models.append(mid)
            out.append({
                "id": aid, "name": str(getattr(st, "username", "") or aid),
                "sc": parse_int(getattr(st, "sc", 0), 0),
                "money": max(0, parse_int(getattr(st, "money", 0), 0)),
                "wins": max(0, parse_int(getattr(st, "wins", 0), 0)),
                "losses": max(0, parse_int(getattr(st, "losses", 0), 0)),
                "car_models": models, "lid": parse_int(getattr(st, "lid", 100), 100) or 100,
                "member": bool(getattr(st, "member", False)),
                "ti": max(0, parse_int(getattr(st, "team_id", 0), 0)),
                "tn": str(getattr(st, "team_name", "") or ""),
            })
        return out

    def _leaderboard_boards(self, accounts: list[Any] | None = None) -> dict[str, Any]:
        sim_racers, bot_price = self._leaderboard_sim_data()
        humans = self._leaderboard_human_players(accounts)
        locs = [{"id": parse_int(l.get("id", l.get("lid", 0)), 0), "name": str(l.get("name", "")),
                 "move_fee_cash": parse_int(l.get("move_fee_cash", 0), 0)}
                for l in (self.locations or []) if isinstance(l, dict)]
        teams = self._team_views(accounts)
        return leaderboard_mod.build_boards(sim_racers, humans, self.models_by_id, bot_price, locs, teams=teams)

    def leaderboard_menu_xml(self, accounts: list[Any] | None = None) -> str:
        boards = self._leaderboard_boards(accounts)
        return leaderboard_mod.menu_xml(boards.get("car_models") or [])

    def leaderboard_content_xml(self, report: str, period_type: str = "All", period_num: Any = 0,
                                car_id: Any = 0, bracket_flag: Any = 0,
                                accounts: list[Any] | None = None) -> str:
        boards = self._leaderboard_boards(accounts)
        return leaderboard_mod.content_xml(boards, report, period_type, period_num, car_id, bracket_flag)

    def _viewer_entries(self, accounts: list[Any] | None = None) -> list[dict[str, Any]]:
        """Viewer -> Racers directory: simulated players + real local accounts."""
        sim_players: list[dict[str, Any]] = []
        # Dashboard racer views carry the ledger's real bot-vs-bot Rivals W/L record
        # (the raw /players dicts do not); fall back to raw players if unavailable.
        try:
            dash = self.sim.dashboard()
            if isinstance(dash, dict):
                sim_players = [r for r in (dash.get("racers") or []) if isinstance(r, dict)]
        except Exception as exc:
            log("viewer: simulator dashboard unavailable:", repr(exc))
        if not sim_players:
            try:
                sim_players = list(self.sim.players() or [])
            except Exception as exc:
                log("viewer: simulator players unavailable:", repr(exc))
                sim_players = []
        teams = self._team_views(accounts)
        return viewer_mod.build_directory(sim_players, self._leaderboard_human_players(accounts), teams=teams)

    # --- Action handlers --------------------------------------------------

    def handle_http(self, action: str, params: dict[str, list[str]],
                    accounts: list[Any] | None = None) -> str:
        def p(name: str, default: str = "") -> str:
            vals = params.get(name)
            return vals[0] if vals else default

        # Used Cars: settle this account's bot-bought listings, expiries and proceeds.
        if hasattr(self.sim, "usedcar_history"):
            try:
                self._sync_usedcars(accounts, force=action in (
                    "login", "getallcars", "listclassified", "getclassifieddetail", "classifiedhistory",
                    "putcaronclassified", "buyfromclassified", "cancelclassified", "gettotalnewmail",
                    "getpendingtrades", "getoutgoingtradehistory", "requesttrade", "respondtrade", "canceltrade"))
            except Exception as exc:
                log("HTTP usedcars sync skipped:", repr(exc))

        if action == "login":
            log("HTTP login", {k: p(k) for k in ("u", "p", "fbl", "dt", "md5", "cna", "mid", "nid", "prid")})
            dbg = HERE / "debug_reply.txt"
            if dbg.exists():
                return dbg.read_text(encoding="utf-8")
            if (HERE / "simple_login.flag").exists():
                return make_proplist([("s", 0), ("d", "")])
            # Milestone 31: keep account team membership (ti/tr/tn in login XML) in
            # sync with the simulator registry; if the simulator is down keep the
            # values stored in the account save.
            try:
                self.reconcile_team()
            except Exception as exc:
                log("login team reconcile failed:", repr(exc))
            d = self.login_xml()
            return make_proplist([
                ("s", 1), ("d", d), ("at", 0), ("am", 0),
                ("aid", self.aid), ("guid", self.guid),
                ("cp", "mock-cp"), ("cw", "mock-cw"), ("cwc", "mock-cwc"),
            ])

        if action == "getstartershowroom":
            with self.lock:
                d = self.starter_showroom_xml()
            log("HTTP getstartershowroom ->", len(self.starter_catalog()), "starter cars", repr(d[:200]))
            return make_proplist([("s", 1), ("d", d)])

        if action == "createaccount":
            # In-game Create an Account (Step 2 form -> mock/newuserform.swf). New-account logic is
            # global (the store creates and registers a fresh account state), not tied to this state.
            return STORE.create_account_reply(params)

        if action == "listclassified":
            cid = parse_int(p("cid"), 0)
            et = parse_int(p("et"), 0)
            pg = parse_int(p("p"), 1)
            try:
                data = self.sim.usedcar_browse(cid, et, pg)
            except Exception as exc:
                log("HTTP listclassified -> player sim unavailable:", exc)
                data = {"pages": 1, "listings": []}
            log("HTTP listclassified cid", cid, "et", et, "page", pg, "->",
                len(data.get("listings") or []), "of", data.get("total", 0), "listing(s),",
                data.get("pages", 1), "page(s)")
            return make_proplist([("d", self.usedcar_list_xml(data))])

        if action == "getclassifieddetail":
            cid = parse_int(p("cid"), 0)
            try:
                listing = self.sim.usedcar_get(cid) if cid > 0 else None
            except Exception as exc:
                log("HTTP getclassifieddetail -> player sim unavailable:", exc)
                listing = None
                d = '<n2 e="The Used Cars service is unavailable. Try again shortly."/>'
                return make_proplist([("s", 0), ("d", d)])
            if not listing:
                d = f'<n2 e="{xml_escape("This listing is invalid.")}"/>'
                return make_proplist([("s", 0), ("d", d)])
            log("HTTP getclassifieddetail cid", cid, "->", listing.get("seller_name"), listing.get("model_name"),
                "$" + format(int(listing.get("price", 0) or 0), ","), listing.get("status"))
            return make_proplist([("s", 1), ("d", self.usedcar_detail_xml(listing))])

        if action == "putcaronclassified":
            with self.lock:
                s, err, lid, money = self.list_used_car_locked(p("acid"), p("p"), p("pw"), p("t"))
            if s == 1:
                return make_proplist([("s", 1), ("d", f'<n2 e="" i="{int(lid)}" ub="{int(money)}"/>')])
            log("HTTP putcaronclassified rejected:", err)
            return make_proplist([("s", 0), ("d", f'<n2 e="{xml_escape(err)}"/>')])

        if action == "buyfromclassified":
            with self.lock:
                s, err, money = self.buy_used_car_locked(p("cid"), p("p"), accounts)
            if s == 1:
                return make_proplist([("s", 1), ("d", f'<n2 e="" ub="{int(money)}"/>')])
            log("HTTP buyfromclassified rejected:", err)
            return make_proplist([("s", 0), ("d", f'<n2 e="{xml_escape(err)}"/>')])

        if action == "cancelclassified":
            with self.lock:
                s, err, acid, money = self.cancel_used_car_locked(p("cid"))
            if s == 1:
                return make_proplist([("s", 1), ("d", f'<n2 e="" i="{int(acid)}"/>')])
            log("HTTP cancelclassified rejected:", err)
            return make_proplist([("s", 0), ("d", f'<n2 e="{xml_escape(err)}"/>')])

        if action == "classifiedhistory":
            try:
                hist = self.sim.usedcar_history("account", str(self.aid))
            except Exception as exc:
                log("HTTP classifiedhistory -> player sim unavailable:", exc)
                hist = []
            log("HTTP classifiedhistory account", self.aid, "->", len(hist), "listing(s)")
            return make_proplist([("d", self.usedcar_history_xml(hist))])

        if action == "getpendingtrades":
            cid = parse_int(p("cid"), 0)
            try:
                trades = self.sim.usedcar_trade_pending(cid, self.aid) if cid > 0 else []
            except Exception as exc:
                log("HTTP getpendingtrades -> player sim unavailable:", exc)
                trades = []
            log("HTTP getpendingtrades account", self.aid, "listing", cid, "->", len(trades), "offer(s)")
            return make_proplist([("s", 1), ("d", self.usedcar_trades_xml(trades, incoming_pending=True))])

        if action == "getoutgoingtradehistory":
            try:
                trades = self.sim.usedcar_trade_outgoing(self.aid)
            except Exception as exc:
                log("HTTP getoutgoingtradehistory -> player sim unavailable:", exc)
                trades = []
            log("HTTP getoutgoingtradehistory account", self.aid, "->", len(trades), "offer(s)")
            return make_proplist([("s", 1), ("d", self.usedcar_trades_xml(trades, incoming_pending=False))])

        if action == "requesttrade":
            cid1 = parse_int(p("cid1"), 0)
            cid2 = parse_int(p("cid2"), 0)
            try:
                res = self.sim.usedcar_trade_request(cid1, cid2, str(self.aid), str(self.username), p("p"))
            except Exception as exc:
                log("HTTP requesttrade -> player sim unavailable:", exc)
                res = {"ok": False, "error": "The Used Cars service is unavailable. Try again shortly."}
            if res and res.get("ok"):
                trade = res.get("trade") or {}
                log("HTTP requesttrade account", self.aid, "offers listing", cid1, "for", cid2,
                    "-> trade #", trade.get("id"), "target", trade.get("target_kind"), trade.get("target_name"))
                return make_proplist([("s", 1), ("d", '<n2 e=""/>')])
            err = str((res or {}).get("error") or "Trade offer cannot be sent.")
            log("HTTP requesttrade rejected:", err)
            return make_proplist([("s", 0), ("d", f'<n2 e="{xml_escape(err)}"/>')])

        if action == "respondtrade":
            with self.lock:
                s, err, accepted, money = self.respond_usedcar_trade_locked(p("cid1"), p("cid2"), p("a", "0"), accounts)
            if s == 1:
                return make_proplist([("s", 1), ("d", f'<n2 e="" a="{int(accepted)}" ub="{int(money)}"/>')])
            log("HTTP respondtrade rejected:", err)
            return make_proplist([("s", 0), ("d", f'<n2 e="{xml_escape(err)}"/>')])

        if action == "canceltrade":
            cid1 = parse_int(p("cid1"), 0)
            cid2 = parse_int(p("cid2"), 0)
            try:
                res = self.sim.usedcar_trade_cancel(cid1, cid2, self.aid)
            except Exception as exc:
                log("HTTP canceltrade -> player sim unavailable:", exc)
                res = {"ok": False, "error": "The Used Cars service is unavailable. Try again shortly."}
            if res and res.get("ok"):
                log("HTTP canceltrade account", self.aid, "withdrew offer", cid1, "->", cid2)
                return make_proplist([("s", 1), ("d", '<n2 e=""/>')])
            err = str((res or {}).get("error") or "Trade offer cannot be found.")
            log("HTTP canceltrade rejected:", err)
            return make_proplist([("s", 0), ("d", f'<n2 e="{xml_escape(err)}"/>')])

        if action == "getallcars":
            with self.lock:
                d = "<garage>" + self.garage_inner() + "</garage>"
            log("HTTP getallcars ->", len(self.cars), "cars")
            return make_proplist([("s", 1), ("d", d)])

        if action == "buycar":
            with self.lock:
                cid = p("cid", "1")
                pt = p("pt", "m")
                colour = (p("c", "") or "").upper()
                if len(colour) != 6 or any(ch not in "0123456789ABCDEF" for ch in colour):
                    colour = "CFFFFF"
                try:
                    model = self.models_by_id.get(int(cid))
                except ValueError:
                    model = None
                if not model:
                    log("HTTP buycar invalid vehicle cid", cid)
                    return make_proplist([("s", 0)])
                if pt not in ("m", "p"):
                    return make_proplist([("s", -2)])
                # Members-only cars (mo=1, "(members only)" in the showroom) need
                # a paid membership; the client shows s=-1 as "Access Denied".
                if int(model.get("mo", 0)) == 1 and not self.member:
                    log("HTTP buycar rejected: members only", cid, model["name"])
                    return make_proplist([("s", -1)])
                # p=-1 / pp=-1 in viewshowroom are shown as "N/A" (or hide the
                # points group) and cannot be bought with that currency.
                if pt == "m" and int(model.get("cash", 0)) < 0:
                    log("HTTP buycar rejected: not sold for Game Cash", cid, model["name"])
                    return make_proplist([("s", 0)])
                if pt == "p" and int(model.get("points", 0)) < 0:
                    log("HTTP buycar rejected: not sold for points", cid, model["name"])
                    return make_proplist([("s", 0)])
                # Game cash only works for a model that is sold at a dealership
                # in the player's neighborhood or a cheaper one; points work
                # anywhere. (The client also blocks cash purchases at a
                # dealership above the player's home before sending buycar.)
                min_loc = min(int(v) for v in model.get("locs", [100]))
                if pt == "m" and min_loc > self.lid:
                    log("HTTP buycar rejected: cheapest dealership loc", min_loc, "above home", self.lid, "for", model["name"])
                    return make_proplist([("s", -6)])
                spaces = self.parking_spaces()
                if len(self.cars) >= spaces:
                    log("HTTP buycar rejected: parking full", len(self.cars), "/", spaces, "at lid", self.lid)
                    return make_proplist([("s", -5)])
                if pt == "p":
                    cost_p = int(model["points"])
                    if self.points < cost_p:
                        return make_proplist([("s", -4)])
                    car = Car(i=self.next_car_id, model=int(model["id"]), name=str(model["name"]), color=colour)
                    self.next_car_id += 1
                    self.new_engine_for_car(car)
                    self.ensure_car_plate(car)
                    self.points -= cost_p
                    self.cars.append(car)
                    self.new_selected = car.i
                    xml = self.car_xml(car, selected=True)
                    log("HTTP buycar points cid", cid, model["name"], "new car", car.i, "balance", self.points)
                    return make_proplist([("s", 1), ("b", self.points), ("d", xml)])
                cost_m = int(model["cash"])
                if self.money < cost_m:
                    return make_proplist([("s", -4)])
                car = Car(i=self.next_car_id, model=int(model["id"]), name=str(model["name"]), color=colour)
                self.next_car_id += 1
                self.new_engine_for_car(car)
                self.ensure_car_plate(car)
                self.money -= cost_m
                self.cars.append(car)
                xml = self.car_xml(car, selected=False)
                log("HTTP buycar money cid", cid, model["name"], "new car", car.i, "balance", self.money)
                return make_proplist([("s", 2), ("b", self.money), ("d", xml)])

        if action == "updatedefaultcar":
            acid = p("acid")
            with self.lock:
                try:
                    target = int(acid)
                except ValueError:
                    target = -1
                if not any(c.i == target for c in self.cars):
                    log("HTTP updatedefaultcar unknown/impounded acid", acid)
                    return make_proplist([("s", -1)])
                for c in self.cars:
                    c.sel = 1 if c.i == target else 0
            log("HTTP updatedefaultcar acid", acid)
            return make_proplist([("s", 1)])

        if action == "getlocations":
            with self.lock:
                d = self.locations_xml()
            log("HTTP getlocations ->", len(self.locations), "locations; home", self.lid)
            return make_proplist([("s", 1), ("d", d)])

        if action == "movelocation":
            lid_raw = p("lid")
            pt = p("pt")
            try:
                lid = int(lid_raw)
            except ValueError:
                log("HTTP movelocation bad lid", repr(lid_raw))
                return make_proplist([("s", -2)])
            with self.lock:
                target = self.location(lid)
                if target is None:
                    log("HTTP movelocation unknown lid", lid_raw)
                    return make_proplist([("s", -2)])
                # The client only offers moves to any cheaper neighborhood or
                # exactly one step up (current + 100).
                if lid == self.lid or lid > self.lid + 100:
                    log("HTTP movelocation rejected", self.lid, "->", lid, "(can only move one level up)")
                    return make_proplist([("s", -4)])
                old_lid = self.lid
                if pt == "p":
                    cost_p = int(target["move_fee_points"])
                    if cost_p <= 0:
                        return make_proplist([("s", -2)])
                    if self.points < cost_p:
                        log("HTTP movelocation rejected: points", self.points, "<", cost_p)
                        return make_proplist([("s", -5)])
                    self.points -= cost_p
                    self.lid = lid
                    impounded = self.impound_excess()
                    log("HTTP movelocation", old_lid, "->", lid, "paid", cost_p, "points; left", self.points,
                        "parking", self.parking_spaces(), "impounded", impounded)
                    return make_proplist([("s", 1), ("m", self.points)])
                if pt == "m":
                    cost_m = int(target["move_fee_cash"])
                    if self.money < cost_m:
                        log("HTTP movelocation rejected: funds", self.money, "<", cost_m)
                        return make_proplist([("s", -3)])
                    self.money -= cost_m
                    self.lid = lid
                    impounded = self.impound_excess()
                    log("HTTP movelocation", old_lid, "->", lid, "paid", cost_m, "cash; left", self.money,
                        "parking", self.parking_spaces(), "impounded", impounded)
                    return make_proplist([("s", 2), ("m", self.money)])
                log("HTTP movelocation bad payment", repr(pt))
                return make_proplist([("s", -2)])

        if action == "getallimcars":
            with self.lock:
                nodes = []
                now = time.time()
                for car, since in self.impounded.values():
                    days = int(max(0.0, now - since) // 86400)
                    total = self.impound_release_fee + self.impound_daily_fee * days
                    nodes.append(self.car_xml(car, selected=False, extra_attrs={"ii": 1, "di": days, "tf": total}))
                d = "<impounded>" + "".join(nodes) + "</impounded>"
            log("HTTP getallimcars ->", len(self.impounded), "cars")
            return make_proplist([("s", 1), ("d", d)])

        if action == "getoutofimpound":
            acid = p("acid")
            try:
                cid = int(acid)
            except ValueError:
                cid = -1
            with self.lock:
                entry = self.impounded.get(cid)
                if entry is None:
                    log("HTTP getoutofimpound car not found", acid)
                    return make_proplist([("s", -1)])
                if len(self.cars) >= self.parking_spaces():
                    log("HTTP getoutofimpound rejected: garage full", len(self.cars), "/", self.parking_spaces())
                    return make_proplist([("s", -3)])
                car, since = entry
                days = int(max(0.0, time.time() - since) // 86400)
                total = self.impound_release_fee + self.impound_daily_fee * days
                if self.money < total:
                    log("HTTP getoutofimpound rejected: funds", self.money, "<", total)
                    return make_proplist([("s", -2)])
                self.money -= total
                del self.impounded[cid]
                car.sel = 0
                self.cars.append(car)
            log("HTTP getoutofimpound car", cid, "fee", total, "funds left", self.money)
            return make_proplist([("s", 1), ("b", self.money)])

        if action == "getcache":
            # fetchCacheXML() fetches http://download.nittolegends.com/content.htm
            # and parses idMap-style property "d" with XMLParser. An empty cache
            # tree makes the updater finish immediately.
            # An empty cache tree. The real endpoint responds with
            # "s", 1, "d", "<n2 />" (plain, not encrypted); we return the same
            # payload encrypted, and the client accepts either form.
            log("HTTP getcache")
            return make_proplist([("s", 1), ("d", "<n2 />")])

        if action == "getcarcategories":
            log("HTTP getcarcategories")
            return make_proplist([("s", 1), ("d", self.dealer_categories_xml())])

        if action == "viewshowroom":
            log("HTTP viewshowroom")
            return make_proplist([("s", 1), ("d", self.dealer_cars_xml())])

        if action == "gettotalnewmail":
            log("HTTP gettotalnewmail")
            return make_proplist([("s", 1), ("im", 0)])

        if action in ("getavatarage", "getteamavatarage"):
            # Client compareAvatarAge(tids, type) walks entries [aid, serverTimestamp].
            # For ids with a valid original JPEG in the dev cache (the 8 new Strip
            # regulars reuse cached originals 90-132), returning a large timestamp makes
            # it load the local original and refresh the file date instead of deleting
            # it or downloading the encrypted error page. Ids without valid cached art
            # are omitted so the client keeps its built-in grey default portrait; the
            # old empty [] reply had made every stale valid cache file look unavailable.
            if action == "getavatarage":
                ids: list[int] = []
                for raw_id in p("tids").split(","):
                    raw_id = raw_id.strip()
                    if raw_id.lstrip("-").isdigit():
                        ids.append(int(raw_id))
                cache_dir = HERE.parent / "devclient" / "cache" / "avatars"
                valid: list[int] = []
                for aid in ids:
                    if aid <= 0:
                        continue
                    try:
                        data = (cache_dir / f"{aid}.jpg").read_bytes()
                    except OSError:
                        continue
                    if len(data) > 500 and data[:3] == b"\xff\xd8\xff":
                        valid.append(aid)
                raw_tids = "[" + ",".join(f"[{aid},1500000000]" for aid in valid) + "]"
                log("HTTP getavatarage", ids, "-> valid original cache", valid)
                return make_proplist([("s", 1), ("tids", Raw(raw_tids))])
            # Team avatars: every positive team id is reported; custom uploaded
            # crests carry their upload timestamp so cached copies refresh, while
            # bundled/default crests keep the fixed base timestamp.
            tids: list[int] = []
            for raw_id in p("tids").split(","):
                raw_id = raw_id.strip()
                if raw_id.isdigit() and int(raw_id) > 0:
                    tids.append(int(raw_id))
            stamp_by_id: dict[int, int] = {}
            try:
                for tv in self._team_views(accounts):
                    tid_i = int(tv.get("id", 0) or 0)
                    if tv.get("avatar_custom") and tid_i:
                        stamp_by_id[tid_i] = int(max(1500000000, float(tv.get("avatar_updated_at") or 0)))
            except Exception as exc:
                log("HTTP getteamavatarage -> team view unavailable:", repr(exc))
            raw_tids = "[" + ",".join(f"[{tid},{stamp_by_id.get(tid, 1500000000)}]" for tid in tids) + "]"
            log("HTTP getteamavatarage", tids, "->", len(tids), "team avatar(s)")
            return make_proplist([("s", 1), ("tids", Raw(raw_tids))])

        if action == "getallcats":
            with self.lock:
                d = self.part_categories_xml()
            log("HTTP getallcats ->", len(self.groups), "groups,", len(self.part_cats), "categories")
            return make_proplist([("d", d)])

        if action == "getallwheelstires":
            # Tires shop (Toreno Tires and the other town wheel/tire stores): the stock
            # ShopMenu2CPR groups the reply d catalog by bn (brand) and mn (model), and d1
            # lists the player's owned, uninstalled wheels/tires.
            with self.lock:
                parts_xml = self.wheels_tires_catalog_xml()
                owned_xml = self.wheels_tires_owned_xml()
            log("HTTP getallwheelstires acid", p("acid"), "m", p("m"), "->", parts_xml.count("<p "), "wheel/tire parts")
            return make_proplist([("d", parts_xml), ("d1", owned_xml)])

        if action == "getallparts":
            with self.lock:
                parts_xml = self.parts_catalog_xml()
                owned_xml = self.owned_uninstalled_xml()
            log("HTTP getallparts acid", p("acid"), "m", p("m"), "->", len(self.parts_catalog), "parts,",
                len(self.owned_parts), "owned")
            return make_proplist([("d", parts_xml), ("d1", owned_xml)])

        if action == "getlicenseplates":
            with self.lock:
                d = self.plates_catalog_xml()
            log("HTTP getlicenseplates ->", len(self.plate_styles), "plate styles")
            return make_proplist([("d", d)])

        if action == "buyplate":
            with self.lock:
                _name, fields = self.buy_plate_locked(p("acid"), p("pid"), p("pt"))
            return make_proplist(fields)

        if action == "buyvanity":
            with self.lock:
                _name, fields = self.buy_vanity_locked(p("acid"), p("pn"), p("pt"))
            return make_proplist(fields)

        if action == "getrepairparts":
            with self.lock:
                car = self.find_car(p("acid"))
                if car is None:
                    log("HTTP getrepairparts acid", p("acid"), "-> car not found")
                    return make_proplist([("s", 0)])
                d = self.repair_xml(car)
                wear = self.car_wear_values(car)
            log("HTTP getrepairparts acid", p("acid"), "->", d.count("<r "), "item(s)")
            return make_proplist([("s", 1), ("d", d)])

        if action == "repairparts":
            with self.lock:
                code, charged = self.repair_parts_locked(p("acid"), p("aepids"), p("pt"))
            if code not in (1, 2):
                log("HTTP repairparts acid", p("acid"), "pt", p("pt"), "->", code)
            return make_proplist([("s", code)])

        if action == "practice":
            acid = p("acid")
            with self.lock:
                car = self.find_car(acid) or next((c for c in self.cars if c.sel), None) or (self.cars[0] if self.cars else None)
                d = self.engine_xml(car)
                t = Raw("[" + ",".join(str(v) for v in self.torque_values(car)) + "]")
                prof = self.vehicle_profile(car)
            log("HTTP practice acid", acid, "car", prof["car"], "weight", f"{prof['weight']:.0f}",
                "redline", prof["redline"], "torque_scale", round(prof["torque_scale"], 3), "grip", prof["grip"])
            return make_proplist([("s", 1), ("d", d), ("t", t)])

        if action == "uploadrequest":
            # Team avatar upload box -> FileReference selection. The client sends
            # t=teamavatars, fn=<filename>, id=<team id>; we approve only a team
            # leader and arm the follow-up POST to /AccountUpload.aspx.
            upload_type = p("t").strip().lower()
            tid = parse_int(p("id"), 0)
            fn = p("fn")
            if upload_type not in ("teamavatars", "team_avatar", "team"):
                log("HTTP uploadrequest unsupported avatar type", repr(upload_type))
                return make_proplist([("s", 0)])
            res = self._team_action("avatar_check", {"tid": tid, "actor": self.aid})
            code = int(res.get("code", 0) or 0)
            if code == 1:
                self._pending_team_upload = {"tid": int(tid), "aid": str(self.aid), "fn": fn,
                                             "at": time.time(), "expires": time.time() + 180.0}
                log("HTTP uploadrequest teamavatars allowed tid", tid, "aid", self.aid, "fn", repr(fn))
            else:
                log("HTTP uploadrequest teamavatars refused tid", tid, "aid", self.aid, "-> s", code)
            return make_proplist([("s", code)])

        if action == "teaminfo":
            # Team name lookup for Rivals/chat/UserInfo cards: <teams><t i n/>...</teams>.
            tids = [s.strip() for s in p("tids").split(",") if s.strip()]
            views = self._team_views(accounts)
            d = teamxml.teams_list_xml(views, tids)
            log("HTTP teaminfo tids", tids, "-> teams", d.count("<t "))
            return make_proplist([("d", d)])

        if action == "getteaminfo":
            # Team HQ + Viewer team profile + Leaderboard team card.
            tid = parse_int(p("tid"), 0)
            views = self._team_views(accounts)
            team = self._team_find(views, tid)
            d = teamxml.team_info_xml(team)
            log("HTTP getteaminfo tid", tid, "->", (team or {}).get("name", "not found"),
                "members", len((team or {}).get("members") or []), "xml", len(d), "bytes")
            return make_proplist([("s", 1), ("d", d)])

        if action == "getallmyapps":
            # Home -> Team Status: outgoing applications of this account.
            views = self._team_views(accounts)
            d = teamxml.my_apps_xml(views, self.aid)
            log("HTTP getallmyapps aid", self.aid, "->", d.count("<a "), "application(s)")
            return make_proplist([("s", 1), ("d", d)])

        if action == "getallteamapps":
            # Team HQ -> Applications (leader/co-leader controls only for officers).
            tid = parse_int(p("tid"), int(getattr(self, "team_id", 0) or 0))
            views = self._team_views(accounts)
            team = self._team_find(views, tid)
            is_member = bool(team and any(str(m.get("i")) == str(self.aid) for m in team.get("members") or []))
            d = teamxml.team_apps_xml(team) if is_member else "<apps></apps>"
            log("HTTP getallteamapps tid", tid, "aid", self.aid, "member", is_member, "->", d.count("<a "), "app(s)")
            return make_proplist([("s", 1), ("d", d)])

        if action == "addteamapp":
            # Viewer -> Team profile -> Join -> Send. No SC minimum to apply (user choice).
            tid = parse_int(p("tid"), 0)
            comment = p("c")
            res = self._team_action("apply", {
                "tid": tid, "aid": self.aid, "name": self.username, "kind": "human",
                "comment": comment, "sc": int(self.sc),
            })
            code = int(res.get("code", 0) or 0)
            log("HTTP addteamapp tid", tid, "aid", self.aid, "-> s", code, "status", res.get("status"))
            return make_proplist([("s", code)])

        if action == "deleteapp":
            tid = parse_int(p("tid"), 0)
            res = self._team_action("delete_application", {"tid": tid, "aid": self.aid})
            code = int(res.get("code", 0) or 0)
            log("HTTP deleteapp tid", tid, "aid", self.aid, "-> s", code)
            return make_proplist([("s", code)])

        if action == "updateteamapp":
            # Team HQ -> Applications: leader/co-leader accepts (r=1) or declines (r=0).
            aaid = p("aaid")
            accept = parse_int(p("r"), 0) == 1
            if not self.team_id:
                return make_proplist([("s", 0)])
            res = self._team_action("respond", {
                "tid": self.team_id, "applicant": aaid, "accept": accept, "actor": self.aid,
            })
            code = int(res.get("code", 0) or 0)
            log("HTTP updateteamapp aaid", aaid, "r", int(accept), "by", self.aid, "-> s", code,
                "joined", res.get("joined"))
            return make_proplist([("s", code)])

        if action == "teamtrans":
            tid = parse_int(p("tid"), int(getattr(self, "team_id", 0) or 0))
            views = self._team_views(accounts)
            team = self._team_find(views, tid)
            is_member = bool(team and any(str(m.get("i")) == str(self.aid) for m in team.get("members") or []))
            if is_member:
                d = teamxml.trans_xml(team)
                log("HTTP teamtrans tid", tid, "aid", self.aid, "->", d.count("<r "), "row(s)")
                return make_proplist([("s", 1), ("d", d)])
            log("HTTP teamtrans tid", tid, "aid", self.aid, "-> not a member")
            return make_proplist([("s", 0), ("d", "<trans><rows></rows></trans>")])

        if action == "setteamcolor":
            tid = parse_int(p("tid"), int(getattr(self, "team_id", 0) or 0))
            res = self._team_action("color", {"tid": tid, "actor": self.aid, "bg": p("bg")})
            code = int(res.get("code", 0) or 0)
            log("HTTP setteamcolor tid", tid, "bg", p("bg"), "-> s", code)
            return make_proplist([("s", code)])

        if action == "updateleadercomments":
            res = self._team_action("comment", {
                "tid": int(getattr(self, "team_id", 0) or 0), "actor": self.aid, "text": p("lc"),
            })
            code = int(res.get("code", 0) or 0)
            log("HTTP updateleadercomments aid", self.aid, "-> s", code)
            return make_proplist([("s", code)])

        if action == "updateteamreq":
            # Team requirements are team-defined in the original; the mock keeps
            # all seeded teams open so the local player can always apply.
            log("HTTP updateteamreq rt", p("rt"), "v", p("v"), "-> s 0 (not simulated)")
            return make_proplist([("s", 0)])

        if action == "getallotherusercars":
            tid = parse_int(p("tid"), 0)
            racer = None
            try:
                racer = self.sim.player(tid)
            except Exception as exc:
                log("HTTP getallotherusercars -> player sim unavailable:", exc)
            if racer:
                nodes, specs = self.ct_garage_cars_xml(racer)
                d = f'<garage i="{int(racer["id"])}" dc="{int(racer["car_id"])}">{nodes}</garage>'
                log("HTTP getallotherusercars tid", tid, "->", racer.get("name"),
                    "cars", len(specs), [spec.get("model_name") for spec in specs])
                return make_proplist([("s", 1), ("d", d)])
            # Viewer -> Racers -> Garage for a real local account: return that account's cars.
            state = None
            for st in (accounts or [self]):
                if str(getattr(st, "aid", "")).strip() == str(tid):
                    state = st
                    break
            if state is None and tid and tid == parse_int(getattr(self, "aid", 0), 0):
                state = self
            if state is None:
                return make_proplist([("s", 0), ("d", "")])
            with state.lock:
                cars = list(state.cars or [])
                selected = next((c for c in cars if c.sel), cars[0] if cars else None)
                nodes = "".join(state.car_xml(c, selected=False) for c in cars)
                d = f'<garage i="{xml_escape(state.aid)}" dc="{selected.i if selected else 0}">{nodes}</garage>'
                log("HTTP getallotherusercars tid", tid, "-> local account", state.username, "cars", len(cars))
            return make_proplist([("s", 1), ("d", d)])

        if action == "getracerscars":
            acids = [s.strip() for s in p("acids").split(",") if s.strip()]
            nodes = []
            for raw in acids:
                try:
                    cid = int(raw)
                except ValueError:
                    continue
                racer = None
                try:
                    racer = self.sim.player_by_car(cid)
                except Exception as exc:
                    log("HTTP getracerscars -> player sim unavailable:", exc)
                if racer is not None:
                    nodes.append(self.ct_car_xml(racer))
            d = "<cars>" + "".join(nodes) + "</cars>"
            log("HTTP getracerscars acids", acids, "->", len(nodes), "cars")
            return make_proplist([("s", 1), ("d", d)])

        if action == "gettworacerscars":
            acid = p("r1acid")
            acid2 = p("r2acid")
            with self.lock:
                d = self.two_racers_cars_xml(acid, acid2)
            log("HTTP gettworacerscars r1acid", acid, "r2acid", acid2)
            return make_proplist([("s", 1), ("d", d)])

        if action == "getgearinfo":
            acid = p("acid")
            with self.lock:
                car = self.find_car(acid)
                if car is None:
                    log("HTTP getgearinfo acid", acid, "-> car not in garage")
                    return make_proplist([("s", 0)])
                d = self.gear_info_xml(car)
                spec = self.car_gear_spec(car)
            log("HTTP getgearinfo acid", acid, "-> ratios", [round(float(v), 3) for v in spec["ratios"]],
                "final", round(float(spec["final"]), 3),
                "custom" if "custom" in spec["source"].lower() else "stock")
            return make_proplist([("s", 1), ("d", d)])

        if action == "buygears":
            acid = p("acid")
            pt = p("pt").lower()
            raw_vals = [p("g1"), p("g2"), p("g3"), p("g4"), p("g5"), p("g6"), p("fg")]
            with self.lock:
                s, balance = self.buy_gears_locked(acid, pt, raw_vals)
                car = self.find_car(acid)
                saved = car.extra.get("custom_gears") if car else None
            if s > 0:
                log("HTTP buygears acid", acid, "pt", pt, "-> s", s, "balance", balance,
                    "gears", raw_vals[:6], "final", raw_vals[6])
                return make_proplist([("s", s), ("b", balance)])
            log("HTTP buygears acid", acid, "pt", pt, "rejected s", s, "values", raw_vals)
            return make_proplist([("s", s)])

        if action == "getcarprice":
            acid = p("acid")
            with self.lock:
                car = self.find_car(acid)
                price = self.car_sell_price(car) if car else 0
            if not car:
                log("HTTP getcarprice acid", acid, "-> not in garage")
                return make_proplist([("s", -1)])
            log("HTTP getcarprice acid", acid, "->", price)
            return make_proplist([("s", 1), ("p", price)])

        if action == "sellcar":
            acid = p("acid")
            with self.lock:
                s, balance = self.sell_car_locked(acid)
            if s == 1:
                log("HTTP sellcar acid", acid, "sold; money", balance)
                return make_proplist([("s", 1), ("b", balance)])
            log("HTTP sellcar acid", acid, "rejected s", s)
            return make_proplist([("s", s)])

        if action == "getdescription":
            pid = parse_int(p("id"), -1)
            with self.lock:
                part = self.parts_by_id.get(pid)
                text = self.part_description(part) if part else ""
            log("HTTP getdescription id", p("id"), "pt", p("pt"))
            if not part:
                return make_proplist([("s", 0)])
            return make_proplist([("s", 1), ("d", f"<n2>{xml_escape(text)}</n2>")])

        if action == "getcarpartsbin":
            acid = parse_int(p("acid"), -1)
            with self.lock:
                d = self.parts_bin_xml(car_id=acid, spare_only=False)
                count = d.count("<p ")
            log("HTTP getcarpartsbin acid", acid, "->", count, "parts")
            return make_proplist([("d", d)])

        if action == "getpartsbin":
            with self.lock:
                d = self.parts_bin_xml(spare_only=True)
                count = d.count("<p ")
            log("HTTP getpartsbin ->", count, "spare parts")
            return make_proplist([("d", d)])

        if action == "buypart":
            pid = parse_int(p("pid"), -1)
            pt = p("pt")
            acid = parse_int(p("acid"), -1)
            with self.lock:
                car = self.find_car(acid)
                install_xml, purchase_xml = self.buy_part_locked(pid, pt, car, acid, expect="c")
            log("HTTP buypart pid", p("pid"), "pt", pt, "acid", p("acid"), "->", purchase_xml, install_xml)
            return make_proplist([("d", install_xml), ("d1", purchase_xml)])

        if action == "installpart":
            with self.lock:
                owned = self.find_owned(p("acpid"))
                acid = parse_int(p("acid"), -1)
                car = self.find_car(acid)
                if owned is None:
                    result = self.check_xml(-1)
                elif car is None:
                    result = self.check_xml(-4 if acid in self.impounded else -6)
                else:
                    result = self.try_install_locked(owned, car)
                log("HTTP installpart ai", p("acpid"), "pid", p("pid"), "car", p("acid"), "->", result)
            return make_proplist([("d", result)])

        if action == "uninstallpart":
            with self.lock:
                owned = self.find_owned(p("acpids"))
                acid = parse_int(p("acid"), -1)
                car = self.find_car(acid)
                if owned is None:
                    result = self.check_xml(0)
                elif car is None:
                    result = self.check_xml(-2 if acid in self.impounded else -5)
                else:
                    result = self.try_uninstall_locked(owned, car)
                log("HTTP uninstallpart ai", p("acpids"), "pid", p("pids"), "car", p("acid"), "->", result)
            return make_proplist([("d", result)])

        if action == "sellcarpart":
            with self.lock:
                s, balance = self.sell_part_locked(p("acpid"))
            log("HTTP sellcarpart acpid", p("acpid"), "-> s", s, "money", balance)
            if s == 1:
                return make_proplist([("s", 1), ("b", balance)])
            return make_proplist([("s", s)])

        if action == "getspareprice":
            with self.lock:
                total = self.spare_parts_total()
            log("HTTP getspareprice ->", total)
            return make_proplist([("s", 1), ("p", total)])

        if action == "sellallspare":
            with self.lock:
                s, balance = self.sell_all_spare_locked()
            log("HTTP sellallspare -> s", s, "money", balance)
            return make_proplist([("s", s), ("b", balance)])

        if action == "getonecar":
            acid = p("acid")
            with self.lock:
                car = self.find_car(acid)
                d = ("<garage>" + self.car_xml(car) + "</garage>") if car else ""
            log("HTTP getonecar acid", acid, "->", "ok" if car else "not found")
            if not car:
                return make_proplist([("s", -1)])
            return make_proplist([("s", 1), ("d", d)])

        if action == "getonecarengine":
            acid = p("acid")
            with self.lock:
                car = self.find_car(acid) or next((c for c in self.cars if c.sel), None)
                if car is None:
                    return make_proplist([("s", 0)])
                d = self.engine_xml(car)
                t = Raw("[" + ",".join(str(v) for v in self.torque_values(car)) + "]")
            log("HTTP getonecarengine acid", acid, "car", car.i)
            return make_proplist([("s", 1), ("d", d), ("t", t)])

        if action == "getpaintcats":
            with self.lock:
                d = self.paint_categories_xml()
            log("HTTP getpaintcats ->", len(self.locations), "locations,",
                len(self.paint_cfg.get("panel_categories", [])), "panel categories")
            return make_proplist([("d", d)])

        if action == "getpaints":
            with self.lock:
                d = self.paints_xml()
            log("HTTP getpaints ->", len(self.paint_cfg.get("palette", [])), "colors")
            return make_proplist([("d", d)])

        if action == "buypaint":
            with self.lock:
                s, balance = self.buy_paint_locked(p("acid"), p("p"), p("pt"))
            log("HTTP buypaint acid", p("acid"), "pt", p("pt"), "-> s", s, "balance", balance)
            if s > 0:
                return make_proplist([("s", s), ("b", balance)])
            return make_proplist([("s", s)])

        if action == "getleaderboardmenu":
            # In-game Leaderboard window (cache/misc/lb.swf -> imp.genericWebCB):
            # menu XML with tc/ttc, idMap.periodMenu and idMap.carMenu.
            d = self.leaderboard_menu_xml(accounts)
            log("HTTP getleaderboardmenu -> xml", len(d), "bytes")
            return make_proplist([("s", 1), ("d", d)])

        if action == "getleaderboard":
            # In-game Leaderboard content: n=sc|ba|ks|fc (or team lists tsc|tba|tft),
            # t=period type, p=period number, cid=car filter (0 all), b=team bracket flag.
            d = self.leaderboard_content_xml(p("n"), p("t"), p("p"), p("cid"), p("b"), accounts)
            log("HTTP getleaderboard n", p("n"), "t", p("t"), "p", p("p"), "cid", p("cid"), "b", p("b"),
                "-> xml", len(d), "bytes")
            return make_proplist([("s", 1), ("d", d)])

        if action == "racersearch":
            # Viewer -> Racers (and shared racer search): st=search text, pn=page (20 per page).
            st = p("st")
            page = parse_int(p("pn"), 1) or 1
            entries = self._viewer_entries(accounts)
            d = viewer_mod.racer_search_xml(entries, st, page)
            matches = viewer_mod.search(entries, st)
            log("HTTP racersearch st", repr(st), "pn", page, "->", len(matches), "match(es), xml", len(d), "bytes")
            return make_proplist([("s", 1), ("d", d)])

        if action == "racersearchnopage":
            # Racer search dropdown (mail / challenge pickers): same racer rows without paging.
            st = p("st")
            entries = self._viewer_entries(accounts)
            d = viewer_mod.racer_search_nopage_xml(entries, st)
            log("HTTP racersearchnopage st", repr(st), "-> xml", len(d), "bytes")
            return make_proplist([("s", 1), ("d", d)])

        if action == "teamsearch":
            # Viewer -> Teams: simulated in-game teams, 20 per page (Milestone 31).
            st = p("st")
            page = parse_int(p("pn"), 1) or 1
            views = self._team_views(accounts)
            d = teamxml.team_search_xml(views, st, page)
            log("HTTP teamsearch st", repr(st), "pn", page, "->", d.count("<t "), "row(s), xml", len(d), "bytes")
            return make_proplist([("s", 1), ("d", d)])

        if action == "getremarks":
            # Home -> My Buddies: Remark.drawAllRemark walks firstChild.childNodes,
            # so an empty <remarks> root is enough for a fresh account.
            log("HTTP getremarks")
            return make_proplist([("s", 1), ("d", "<remarks></remarks>")])

        if action == "getuserremarks":
            # Viewer profile -> Remarks: same empty shape as getremarks.
            log("HTTP getuserremarks tid", p("tid"))
            return make_proplist([("s", 1), ("d", viewer_mod.empty_remarks_xml())])

        if action == "getbuddies":
            # Viewer profile -> Buddies (main UI routes getUserBuddies to action "getbuddies").
            log("HTTP getbuddies tid", p("tid"))
            return make_proplist([("s", 1), ("d", viewer_mod.empty_buddies_xml())])

        if action == "getuser":
            # Viewer profile header + UserInfo cards: firstChild.firstChild row with
            # i/u/sc/lid/w/l/bg/ti/tn/vip/r. Viewer.initUser reads bg.length and w/l.
            tid = p("tid")
            entries = self._viewer_entries(accounts)
            entry = next((e for e in entries if str(e["id"]) == str(tid).strip()), None)
            if entry is None and str(tid).strip() in ("", "0"):
                entry = next((e for e in entries if str(e["id"]) == str(self.aid)), None)
            if entry is not None:
                d = viewer_mod.user_xml(entry)
                log("HTTP getuser", tid, "->", entry["kind"], entry["name"], "sc", entry["sc"], "w/l", entry["w"], entry["l"])
            else:
                d = viewer_mod.unknown_user_xml(tid)
                log("HTTP getuser", tid, "-> unknown racer")
            return make_proplist([("s", 1), ("d", d)])

        if action == "getblackcardprogress":
            # SectionHome.CB_getBlackCardProgress reads firstChild.attributes.s.
            log("HTTP getblackcardprogress")
            return make_proplist([("s", 1), ("d", '<blackCardProgress s="0" />')])

        # --- Engine internals, forced induction systems, dyno -----------------

        if action == "buyenginepart":
            pid = parse_int(p("pid"), -1)
            pt = p("pt")
            acid = parse_int(p("acid"), -1)
            with self.lock:
                car = self.find_car(acid)
                install_xml, purchase_xml = self.buy_part_locked(pid, pt, car, acid, expect="e")
            log("HTTP buyenginepart pid", p("pid"), "pt", pt, "acid", p("acid"), "->", purchase_xml, install_xml)
            return make_proplist([("d", install_xml), ("d1", purchase_xml)])

        if action == "installenginepart":
            # aepid = account part id, epid = catalog part id, acid = car id, aeid = the car's fitted engine id
            with self.lock:
                owned = self.find_owned(p("aepid"))
                acid = parse_int(p("acid"), -1)
                car = self.find_car(acid)
                if owned is None or owned.ptype != "e":
                    result = self.check_xml(-1)
                elif car is None:
                    result = self.check_xml(-4 if acid in self.impounded else -6)
                else:
                    result = self.try_install_locked(owned, car)
                log("HTTP installenginepart ai", p("aepid"), "pid", p("epid"), "car", p("acid"), "ae", p("aeid"), "->", result)
            return make_proplist([("d", result)])

        if action == "uninstallenginepart":
            # aepids = account part id, epids = catalog part id, aeid = engine id (the car's ae attribute)
            with self.lock:
                owned = self.find_owned(p("aepids"))
                engine = self.engines_by_id.get(parse_int(p("aeid"), -1))
                car = self.find_car(engine.car_id) if (engine is not None and engine.car_id is not None) else None
                if owned is None:
                    result = self.check_xml(0)
                elif engine is None:
                    result = self.check_xml(-5)
                elif car is None:
                    result = self.check_xml(-2 if engine.car_id in self.impounded else -5)
                else:
                    result = self.try_uninstall_locked(owned, car)
                log("HTTP uninstallenginepart ai", p("aepids"), "pid", p("epids"), "ae", p("aeid"), "->", result)
            return make_proplist([("d", result)])

        if action == "buyengine":
            # whole crate engine product: eid = catalog product id (catalog type "m"), pt = m cash | p points
            eid = parse_int(p("eid"), -1)
            acid = parse_int(p("acid"), -1)
            with self.lock:
                car = self.find_car(acid)
                install_xml, purchase_xml = self.buy_engine_locked(eid, p("pt"), car, acid)
            log("HTTP buyengine eid", p("eid"), "pt", p("pt"), "acid", p("acid"), "->", purchase_xml, install_xml)
            return make_proplist([("d", install_xml), ("d1", purchase_xml)])

        if action == "sellengine":
            with self.lock:
                s, balance = self.sell_engine_locked(p("aeid"))
            log("HTTP sellengine aeid", p("aeid"), "-> s", s, "money", balance)
            if s == 1:
                return make_proplist([("s", 1), ("b", balance)])
            return make_proplist([("s", s)])

        if action == "sellenginepart":
            with self.lock:
                s, balance = self.sell_engine_part_locked(p("aepid"))
            log("HTTP sellenginepart aepid", p("aepid"), "-> s", s, "money", balance)
            if s == 1:
                return make_proplist([("s", 1), ("b", balance)])
            return make_proplist([("s", s)])

        if action == "swapengine":
            # direct swap of a spare engine (aeid = spare engine id) into a car; pt is always "m" from the client
            with self.lock:
                result = self.swap_engine_locked(p("aeid"), p("acid"))
            log("HTTP swapengine aeid", p("aeid"), "acid", p("acid"), "->", result)
            s = int(re.search(r's="(-?\d+)"', result).group(1))
            if s == 1:
                b = int(re.search(r'b="(-?\d+)"', result).group(1))
                return make_proplist([("s", 1), ("b", b)])
            messages = re.findall(r"<r>([^<]*)</r>", result)
            return make_proplist([("s", s)] + ([("d", "".join(f"<r>{m}</r>" for m in messages))] if messages else []))

        if action == "esst":
            # engine swap wizard start: aeid = spare engine id
            aeid = parse_int(p("aeid"), -1)
            with self.lock:
                spare = self.engines_by_id.get(aeid)
                xml = self.get_engine_swap_parts_xml(spare) if (spare is not None and spare.car_id is None) else None
            if xml is None:
                log("HTTP esst aeid", aeid, "-> s=0")
                return make_proplist([("s", 0)])
            log("HTTP esst aeid", aeid, "->", xml[:180])
            return make_proplist([("s", 1), ("d", xml)])

        if action == "esfi":
            # engine swap wizard finish: acid = car id, aeid = spare engine id, aepids = chosen account part ids
            ais = [parse_int(x, -1) for x in p("aepids").split(",") if x.strip() != ""]
            with self.lock:
                result = self.engine_swap_finish_locked(p("acid"), p("aeid"), ais)
            log("HTTP esfi acid", p("acid"), "aeid", p("aeid"), "aepids", p("aepids"), "->", result)
            if result.startswith('<n2 ae="'):
                return make_proplist([("s", 1), ("d", result)])
            s = int(re.search(r's="(-?\d+)"', result).group(1))
            messages = re.findall(r"<r>([^<]*)</r>", result)
            return make_proplist([("s", s)] + ([("d", "".join(f"<r>{m}</r>" for m in messages))] if messages else []))

        if action == "egue":
            with self.lock:
                d = self.engines_xml()
                count = len(self.engines)
            log("HTTP egue ->", count, "engines")
            return make_proplist([("s", 1), ("d", d)])

        if action == "egep":
            aeid = parse_int(p("aeid"), -1)
            with self.lock:
                engine = self.engines_by_id.get(aeid)
                if engine is None:
                    parts_xml, owned_xml = "<parts></parts>", "<owned></owned>"
                else:
                    parts_xml = self.parts_catalog_xml(only_type="e")
                    owned_xml = self.owned_uninstalled_xml(only_type="e")
            log("HTTP egep aeid", aeid, "m", p("m"), "->", parts_xml.count("<p "), "engine parts")
            return make_proplist([("d", parts_xml), ("d1", owned_xml)])

        if action == "ebep":
            pid = parse_int(p("epid"), -1)
            pt = p("pt")
            with self.lock:
                result = self.buy_engine_part_locked(pid, pt)
            log("HTTP ebep pid", p("epid"), "pt", pt, "->", result)
            return make_proplist([("d1", result)])

        if action == "getsystemparts":
            acid = parse_int(p("acid"), -1)
            etid = parse_int(p("etid"), -1)
            with self.lock:
                car = self.find_car(acid)
                xml = self.get_system_parts_xml(car, etid) if (car is not None and etid in (1, 2, 3)) else None
            if xml is None:
                log("HTTP getsystemparts acid", acid, "etid", etid, "-> s=0")
                return make_proplist([("s", 0)])
            log("HTTP getsystemparts acid", acid, "etid", etid, "->", xml[:180])
            return make_proplist([("s", 1), ("d", xml)])

        if action == "systemswap":
            acid = parse_int(p("acid"), -1)
            etid = parse_int(p("etid"), -1)
            ais = [parse_int(x, -1) for x in p("aepids").split(",") if x.strip() != ""]
            with self.lock:
                car = self.find_car(acid)
                if car is None:
                    result = self.check_xml(-10 if acid in self.impounded else -12)
                    d = ""
                else:
                    result = self.system_swap_locked(car, etid, ais)
                    d = ("<garage>" + self.car_xml(car) + "</garage>") if 's="1"' in result else ""
            log("HTTP systemswap acid", acid, "etid", etid, "aepids", p("aepids"), "->", result)
            if d:
                return make_proplist([("s", 1), ("d", d)])
            s = int(re.search(r's="(-?\d+)"', result).group(1))
            return make_proplist([("s", s)])

        if action == "buydyno":
            acid = p("acid")
            with self.lock:
                s, money, engine_xml, tq = self.buy_dyno_locked(acid)
            log("HTTP buydyno acid", acid, "-> s", s, "money", money)
            if s != 1:
                return make_proplist([("s", s)])
            return make_proplist([
                ("s", 1), ("b", money), ("d", engine_xml),
                ("t", Raw("[" + ",".join(str(v) for v in tq) + "]")),
            ])

        if action == "changeboost":
            with self.lock:
                s = self.change_boost_locked(p("acid"), p("bs"))
            log("HTTP changeboost acid", p("acid"), "bs", p("bs"), "-> s", s)
            return make_proplist([("s", s)])

        if action == "changeairfuel":
            with self.lock:
                s = self.change_airfuel_locked(p("acid"), p("af"))
            log("HTTP changeairfuel acid", p("acid"), "af", p("af"), "-> s", s)
            return make_proplist([("s", s)])

        if action == "changeshiftlightrpm":
            with self.lock:
                s, rpm = self.change_shift_rpm_locked(p("acid"), p("slr"))
            log("HTTP changeshiftlightrpm acid", p("acid"), "slr", p("slr"), "-> s", s, "rpm", rpm)
            if s == 1:
                return make_proplist([("s", 1), ("r", rpm)])
            return make_proplist([("s", s)])

        # ---- 24/7 Computer Tournaments (player simulation lives in sim/playersim.py) -----------
        if action == "ctgr":
            with self.lock:
                if not self._refresh_sim_cache_locked():
                    log("HTTP ctgr -> player sim unavailable:", self.ct_sim_error)
                    return make_proplist([("s", 0)])
                d = self.ct_racer_xml()
                n = len(self.ct_racers)
            log("HTTP ctgr ->", n, "computer racers")
            return make_proplist([("s", 1), ("d", d)])

        if action == "ctjt":
            ctid = parse_int(p("ctid"), 0)
            with self.lock:
                try:
                    cfg = self.sim.tournament(ctid)
                except Exception as exc:
                    log("HTTP ctjt ctid", ctid, "-> player sim unavailable:", exc)
                    return make_proplist([("s", 0)])
                if cfg is None:
                    log("HTTP ctjt ctid", ctid, "-> unknown tournament")
                    return make_proplist([("s", 0)])
                if not cfg.get("enabled"):
                    log("HTTP ctjt ctid", ctid, "->", cfg["name"], "not enabled yet")
                    return make_proplist([("s", -1)])
                self.ct_tournaments[ctid] = dict(cfg)
                self.ct_run = {
                    "ctid": ctid, "name": cfg["name"], "rounds_won": 0, "acid": None, "k": "",
                    "bt": 0.0, "opponent": None, "active": True, "champion": False,
                }
            log("HTTP ctjt ctid", ctid, "-> entered", cfg["name"])
            return make_proplist([("s", 1)])

        if action == "ctct":
            k = p("k").strip()
            acid = p("acid").strip()
            try:
                bt = float(p("bt"))
            except (TypeError, ValueError):
                bt = float("nan")
            with self.lock:
                run = self.ct_run
                cfg = None
                if run:
                    try:
                        cfg = self.sim.tournament(int(run["ctid"]))
                    except Exception as exc:
                        log("HTTP ctct -> player sim unavailable:", exc)
                        return make_proplist([("s", 0)])
                if not run or not cfg or not cfg.get("enabled"):
                    log("HTTP ctct -> no active enabled tournament entry")
                    return make_proplist([("s", -2)])
                car = self.find_car(acid)
                if car is None:
                    impounded = any(str(c.i) == acid for c, _ in self.impounded.values())
                    log("HTTP ctct acid", acid, "-> car not available")
                    return make_proplist([("s", -3 if impounded else -5)])
                if not k or len(k) > 12 or any(not ch.isalnum() for ch in k):
                    log("HTTP ctct -> missing/bad racer number", repr(k))
                    return make_proplist([("s", -1)])
                # generateTournamentKey.aspx issues the racer number for the dialog; when one has
                # been issued it must be the number typed into the dialog.
                expected = self.ct_key.strip()
                if expected and k.upper() != expected.upper():
                    log("HTTP ctct -> wrong racer number", repr(k), "expected", expected)
                    return make_proplist([("s", -1)])
                if not math.isfinite(bt) or bt <= 0 or bt > 60:
                    log("HTTP ctct -> bad dial-in", p("bt"))
                    return make_proplist([("s", -1)])
                run.update({"acid": car.i, "k": k.upper(), "bt": round(bt, 3), "rounds_won": 0,
                            "opponent": None, "active": True, "champion": False})
                d = self.engine_xml(car)
                tq = self.torque_values(car)
                prof = self.vehicle_profile(car)
            log("HTTP ctct k", k, "acid", acid, "dial-in bt", round(bt, 3), "car", prof["car"],
                "-> qualifying entry accepted")
            return make_proplist([
                ("s", 1), ("d", d), ("t", Raw("[" + ",".join(str(v) for v in tq) + "]")),
            ])

        if action == "ctrt":
            caid = parse_int(p("caid"), 0)
            with self.lock:
                run = self.ct_run
                if not run:
                    log("HTTP ctrt caid", caid, "-> no active tournament or unknown racer")
                    return make_proplist([("s", 0)])
                try:
                    cfg = self.sim.tournament(int(run["ctid"]))
                    ct_racer = getattr(self.sim, "ct_racer", None)
                    racer = (ct_racer(int(run["ctid"]), caid) if callable(ct_racer)
                             else self.sim.player(caid))
                except Exception as exc:
                    log("HTTP ctrt caid", caid, "-> player sim unavailable:", exc)
                    return make_proplist([("s", 0)])
                if not cfg or not cfg.get("enabled") or racer is None:
                    log("HTTP ctrt caid", caid, "-> no active tournament or unknown racer")
                    return make_proplist([("s", 0)])
                if run.get("champion") or not run.get("acid"):
                    log("HTTP ctrt caid", caid, "-> entry is not racing (acid", run.get("acid"), ")")
                    return make_proplist([("s", 0)])
                run["opponent"] = int(racer["id"])
                run["active"] = True
                d = (
                    f'<racer cid="{int(racer["id"])}" cacid="{int(racer["car_id"])}" '
                    f'et="{float(racer["et"]):.3f}" rt="{float(racer["rt"]):.3f}" '
                    f'ts="{float(racer["ts"]):.2f}" bt="{float(racer["bt"]):.3f}" pp="{racer["pp"]}"/>'
                )
                # Bracket-racing handicap (bkDiff / btd): the slower car (higher dial-in) leaves
                # first. The client's RaceEngine/Race.as handle the b-dependent tree/trace timing;
                # the lower (rt + et - dial-in) total still decides the round.
                b = round(float(run["bt"]) - float(racer["bt"]), 3)
                if b == 0:
                    b = 0
            log("HTTP ctrt", cfg.get("name", "Tournament"), "difficulty", cfg.get("difficulty"),
                "caid", caid, "-> opponent", racer["name"], racer["model_name"],
                "bt", racer["bt"], "rt", racer["rt"], "et", racer["et"], "bkDiff", b)
            return make_proplist([("s", 1), ("d", d), ("b", b)])

        if action == "ctst":
            # Head-to-head round result. The client sends run telemetry; the player-sim server
            # scores the human run against the simulated opponent, then the game server applies
            # payouts to the real account and updates this entry.
            with self.lock:
                run = self.ct_run
                if not run or not run.get("opponent"):
                    log("HTTP ctst -> no opponent on record for this entry")
                    return make_proplist([("s", 0)])
                try:
                    cfg = self.sim.tournament(int(run["ctid"]))
                    racer = self.sim.player(int(run["opponent"]))
                except Exception as exc:
                    log("HTTP ctst -> player sim unavailable:", exc)
                    return make_proplist([("s", 0)])
                if not cfg or not cfg.get("enabled") or not run.get("acid") or racer is None:
                    log("HTTP ctst -> no opponent on record for this entry")
                    return make_proplist([("s", 0)])
                try:
                    rt = float(p("rt"))
                    et = float(p("et"))
                except (TypeError, ValueError):
                    log("HTTP ctst -> bad rt/et", p("rt"), p("et"))
                    return make_proplist([("s", 0)])
                if not (math.isfinite(rt) and math.isfinite(et)) or et <= 0 or et > 120 or rt < -10 or rt > 60:
                    log("HTTP ctst -> rt/et out of range", rt, et)
                    return make_proplist([("s", 0)])
                bt_player = float(run["bt"])
                try:
                    outcome = self.sim.match({
                        "opponent_id": int(racer["id"]),
                        "player_bt": bt_player,
                        "player_rt": rt,
                        "player_et": et,
                        "ctid": int(run["ctid"]),
                    })
                except Exception as exc:
                    log("HTTP ctst -> player sim match failed:", exc)
                    return make_proplist([("s", 0)])
                win = bool(outcome.get("win"))
                reason = str(outcome.get("reason", "win" if win else "slower dial-in total"))
                player_total = float(outcome.get("player_total", rt + et - bt_player))
                opp_total = float(outcome.get("opponent_total", racer["rt"] + racer["et"] - racer["bt"]))
                run["opponent"] = None
                # Stock RaceEngine telemetry (pd/vd/rd/hd/bd/od/fd/cd) plus the mock per-race wear.
                wear_car = self.find_car(run.get("acid")) if run.get("acid") else None
                if wear_car is not None:
                    nitrous_used = self.apply_reported_nitrous(wear_car, p("nr"))
                    added = self.apply_race_wear(wear_car, self.reported_wear({
                        "pd": p("pd"), "vd": p("vd"), "rd": p("rd"), "hd": p("hd"), "bd": p("bd"),
                        "od": p("od"), "fd": p("fd"), "cd": p("cd"),
                    }), nitrous_used=nitrous_used)
                    log("HTTP ctst wear car", wear_car.i, "added", added, "now", self.car_wear_values(wear_car),
                        "nitrous used", nitrous_used)
                if win:
                    self.wins = max(0, int(getattr(self, "wins", 0))) + 1
                    run["rounds_won"] = int(run.get("rounds_won", 0)) + 1
                    if run["rounds_won"] >= int(cfg["rounds"]):
                        w = 2
                        # Sport/Pro stack the first-place purse on top of the final's
                        # round prize (user rule, Milestone 27); legacy Amateur keeps
                        # its single final payment of $100.
                        if cfg.get("stack_first_prize"):
                            prize = int(cfg["round_prize"]) + int(cfg["first_prize"])
                        else:
                            prize = int(cfg["first_prize"])
                        run["champion"] = True
                        run["active"] = False
                    else:
                        w = 1
                        prize = int(cfg["round_prize"])
                    self.money += prize
                else:
                    w = 0
                    prize = 0
                    self.losses = max(0, int(getattr(self, "losses", 0))) + 1
                    run["active"] = False       # out of the tournament; Try Again re-joins via ctjt
                money = self.money
                won = run["rounds_won"]
                et_player = et
            log("HTTP ctst vs", racer["name"], "rt", rt, "et", round(et_player, 3), "ts", p("ts"),
                "dial-in", bt_player, "total", round(player_total, 3), "vs opp", round(opp_total, 3),
                "->", reason, "| w", w, "prize", prize, "rounds won", won, "money", money)
            return make_proplist([
                ("s", 1), ("sk", self.guid), ("d", f'<result w="{w}" b="{prize}"/>'),
            ])

        log("HTTP UNHANDLED action", action, {k: v for k, v in params.items() if k not in ("md5",)})
        return make_proplist([("s", 0)])

    def login_reply_props(self) -> str:
        return make_proplist([
            ("s", 1), ("d", self.login_xml()), ("at", 0), ("am", 0),
            ("aid", self.aid), ("guid", self.guid),
            ("cp", "mock-cp"), ("cw", "mock-cw"), ("cwc", "mock-cwc"),
        ])

    def socket_reply(self, text: str) -> str:
        """Build the encrypted app-level record for a socket message."""
        return crypto.encrypt(text) + "\x04"


class AccountStore:
    """In-memory accounts for the mock; the live dev stack saves them to disk via --save.

    Without --save (offline tests/library use) accounts live in memory only. The built-in dev
    fixture account (GAME, 'Tester', aid 1) has password None, so any password is accepted for
    it and existing dev scripts keep working; on a live fresh save Tester is reset to a brand-new
    player (Toreno, $0, 0 points, 0 SC, random stock starter car). Accounts created through the
    in-game Create an Account flow get their own aid/guid, username and password, start at Toreno
    with $0, 0 points, 0 SC and one chosen free starter car, and log in with the password they chose.
    """

    def __init__(self, seed: "GameState | None" = None) -> None:
        self.accounts: list[GameState] = []
        self.by_guid: dict[str, GameState] = {}
        self.by_aid: dict[str, GameState] = {}
        self.by_name: dict[str, GameState] = {}
        self.next_number = 1
        self.lock = threading.RLock()
        if seed is not None:
            self.register(seed)

    def register(self, state: GameState) -> None:
        with self.lock:
            if state not in self.accounts:
                self.accounts.append(state)
            self.by_guid[str(state.guid)] = state
            self.by_aid[str(state.aid)] = state
            name = str(state.username).strip().lower()
            if name:
                self.by_name[name] = state
            n = parse_int(state.aid, 0)
            if n >= self.next_number:
                self.next_number = n + 1

    def authenticate(self, username: str, password: str) -> GameState | None:
        with self.lock:
            state = self.by_name.get(str(username or "").strip().lower())
            if state is None:
                return None
            if state.password is None:      # built-in dev fixture account
                return state
            return state if str(password) == state.password else None

    def state_for(self, guid: str = "", aid: str = "") -> GameState | None:
        with self.lock:
            if guid and str(guid) in self.by_guid:
                return self.by_guid[str(guid)]
            if aid and str(aid) in self.by_aid:
                return self.by_aid[str(aid)]
        return None

    def create_account(self, params: dict[str, list[str]]) -> tuple[int, str, GameState | None]:
        """Validate a Step 2 form post and create + register the new account.

        Status codes (sent to newuserform.swf createAccountCB): 1 ok; -2 Racer Name taken;
        -3 invalid Racer Name / password; -4 starter car pick invalid. The adapted original form
        shows Email, Zip/Postal Code, Birth Year, Male/Female, Color Code and Code visually, but
        they are optional and ignored; nothing extra is collected or required.
        """
        def q(key: str, default: str = "") -> str:
            vals = params.get(key)
            return str(vals[0]) if vals else default

        base = next(iter(self.accounts), None) or GAME
        cfg = base.newplayer or DEFAULT_NEWPLAYER
        username = (q("un") or q("u") or q("username")).strip()
        pw = q("pw") or q("p") or q("password")
        cpw = q("cpw") or pw
        nmin, nmax = parse_int(cfg.get("name_min", 3), 3), parse_int(cfg.get("name_max", 20), 20)
        pmin, pmax = parse_int(cfg.get("password_min", 6), 6), parse_int(cfg.get("password_max", 20), 20)
        log("HTTP createaccount request", {"un": username, "cid": q("cid"), "c": q("c"), "wd": q("wd"),
                                            "ws": q("ws"), "wid": q("wid")})
        if not (nmin <= len(username) <= nmax) or not re.fullmatch(r"[A-Za-z0-9_]+", username):
            return -3, f"Racer Name must be {nmin}-{nmax} letters, numbers or underscores.", None
        if not (pmin <= len(pw) <= pmax) or any(not (33 <= ord(ch) <= 126) for ch in pw) or pw != cpw:
            return -3, f"Password must be {pmin}-{pmax} characters and match the confirmation.", None
        if pw.lower() == username.lower():
            return -3, "Password cannot be the same as the Racer Name.", None
        cid = parse_int(q("cid"), -1)
        if cid not in {int(e["model"]["id"]) for e in base.starter_catalog()}:
            return -4, "Please go back and pick one of the starter cars.", None
        with self.lock:
            if username.lower() in self.by_name:
                return -2, "That Racer Name is already taken.", None
            n = self.next_number
            self.next_number += 1
            # Share the live player-simulation backend with the seed account so created accounts see
            # the same rosters, wallets, Rivals Strip and tournament state.
            state = GameState(sim=base.sim)
            state._become_new_player(username, pw, aid=str(n), guid=f"MOCK-GUID-{n:04d}")
            res = state.choose_starter_car(cid, q("c"), parse_int(q("wd"), 0))
            if res is None:
                return -4, "Please go back and pick one of the starter cars.", None
            self.register(state)
        log("HTTP createaccount OK", {"u": username, "aid": state.aid, "car": res["model"]["name"],
                                       "color": res["color"], "wheel": res["wheel"]})
        return 1, "", state

    def create_account_reply(self, params: dict[str, list[str]]) -> str:
        s, msg, state = self.create_account(params)
        fields: list[tuple[str, Any]] = [("s", s)]
        if s == 1 and state is not None:
            fields += [("u", state.username), ("aid", state.aid)]
        else:
            fields += [("e", msg)]
        return make_proplist(fields)

    def summary(self) -> list[dict[str, Any]]:
        with self.lock:
            return [{"aid": st.aid, "guid": st.guid, "username": st.username, "created": st.created,
                     "money": st.money, "points": st.points, "lid": st.lid,
                     "cars": [{"i": c.i, "model": c.model, "name": c.name, "color": c.color} for c in st.cars]}
                    for st in self.accounts]


GAME = GameState()
STORE = AccountStore(seed=GAME)


# ---------------------------------------------------------------------------
# Save slot: one accounts JSON owned by this process, auto-save/auto-load
# ---------------------------------------------------------------------------

def _car_to_dict(car: Car) -> dict[str, Any]:
    return {"i": int(car.i), "sel": int(car.sel), "model": int(car.model), "name": str(car.name),
            "color": str(car.color), "ae": int(car.ae), "extra": dict(car.extra or {})}


def _car_from_dict(data: dict[str, Any]) -> Car:
    return Car(i=int(data["i"]), sel=int(data.get("sel", 0)), model=int(data.get("model", 1)),
               name=str(data.get("name", "Compact")), color=str(data.get("color", "CFFFFF")),
               ae=int(data.get("ae", 0)), extra=dict(data.get("extra") or {}))


def _account_to_dict(st: "GameState") -> dict[str, Any]:
    return {
        "aid": str(st.aid), "guid": str(st.guid), "username": str(st.username),
        "password": st.password, "created": bool(st.created),
        "money": int(st.money), "points": int(st.points), "sc": int(st.sc),
        "lid": int(st.lid), "member": bool(st.member),
        "wins": max(0, int(getattr(st, "wins", 0))), "losses": max(0, int(getattr(st, "losses", 0))),
        "team_id": max(0, int(getattr(st, "team_id", 0) or 0)),
        "team_role": max(0, int(getattr(st, "team_role", 0) or 0)),
        "team_name": str(getattr(st, "team_name", "") or ""),
        "cars": [_car_to_dict(c) for c in st.cars],
        "impounded": [{"car": _car_to_dict(car), "since": float(since)} for car, since in st.impounded.values()],
        "owned_parts": [{
            "ai": int(o.ai), "part_id": int(o.part_id), "ptype": str(o.ptype),
            "installed": bool(o.installed), "car_id": (int(o.car_id) if o.car_id is not None else None),
            "color": str(o.color), "engine_id": (int(o.engine_id) if o.engine_id is not None else None),
        } for o in st.owned_parts],
        "engines": [{
            "aeid": int(e.aeid), "car_id": (int(e.car_id) if e.car_id is not None else None),
            "et": int(e.et), "ei": int(e.ei), "name": str(e.name), "boost": int(e.boost),
            "chip": int(e.chip), "shift_rpm": int(e.shift_rpm), "spec": dict(e.spec or {}),
            "catalog_id": (int(e.catalog_id) if e.catalog_id is not None else None),
        } for e in st.engines],
        "next_car_id": int(st.next_car_id), "next_engine_id": int(st.next_engine_id),
        "next_part_ai": int(st.next_part_ai), "next_stock_ai": int(st.next_stock_ai),
        "dyno_pulls": int(st.dyno_pulls), "ct_key": str(st.ct_key),
        "ct_run": dict(st.ct_run) if isinstance(st.ct_run, dict) else None,
        "issued_plates": {str(k): sorted(v) for k, v in sorted(st.issued_plates.items()) if v},
        "usedcar_credited": sorted(int(x) for x in getattr(st, "usedcar_credited", set())),
        "usedcar_trades_done": sorted(int(x) for x in getattr(st, "usedcar_trades_done", set())),
    }


def _restore_account(st: "GameState", data: dict[str, Any]) -> None:
    """Overwrite account fields on a freshly constructed GameState from a save dict."""
    st.aid = str(data.get("aid", st.aid))
    st.guid = str(data.get("guid", st.guid))
    st.username = str(data.get("username", st.username))
    pw = data.get("password")
    st.password = None if pw is None else str(pw)
    st.created = bool(data.get("created", False))
    st.money = int(data.get("money", 0))
    st.points = int(data.get("points", 0))
    st.sc = max(0, int(data.get("sc", 0)))
    st.lid = int(data.get("lid", 100))
    st.member = bool(data.get("member", False))
    st.wins = max(0, int(data.get("wins", 0)))
    st.losses = max(0, int(data.get("losses", 0)))
    st.team_id = max(0, int(data.get("team_id", 0) or 0))
    st.team_role = max(0, int(data.get("team_role", 0) or 0))
    st.team_name = str(data.get("team_name", "") or "")
    st.cars = [_car_from_dict(c) for c in (data.get("cars") or [])]
    st.impounded = {}
    for item in (data.get("impounded") or []):
        car = _car_from_dict(item["car"])
        st.impounded[int(car.i)] = (car, float(item.get("since", 0.0)))
    st.owned_parts = [OwnedPart(
        ai=int(o["ai"]), part_id=int(o["part_id"]), ptype=str(o.get("ptype", "c")),
        installed=bool(o.get("installed", False)),
        car_id=(int(o["car_id"]) if o.get("car_id") is not None else None),
        color=str(o.get("color", "0")),
        engine_id=(int(o["engine_id"]) if o.get("engine_id") is not None else None),
    ) for o in (data.get("owned_parts") or [])]
    st.engines = [Engine(
        aeid=int(e["aeid"]), car_id=(int(e["car_id"]) if e.get("car_id") is not None else None),
        et=int(e.get("et", 1)), ei=int(e.get("ei", 2)), name=str(e.get("name", "2.0L I4")),
        boost=int(e.get("boost", -1)), chip=int(e.get("chip", 0)), shift_rpm=int(e.get("shift_rpm", 0)),
        spec=dict(e.get("spec") or {}),
        catalog_id=(int(e["catalog_id"]) if e.get("catalog_id") is not None else None),
    ) for e in (data.get("engines") or [])]
    st.engines_by_id = {e.aeid: e for e in st.engines}
    st.next_car_id = int(data.get("next_car_id", 2))
    st.next_engine_id = int(data.get("next_engine_id", 1))
    st.next_part_ai = int(data.get("next_part_ai", 1))
    st.next_stock_ai = int(data.get("next_stock_ai", 900001))
    st.dyno_pulls = int(data.get("dyno_pulls", 0))
    st.ct_key = str(data.get("ct_key", ""))
    st.ct_run = dict(data["ct_run"]) if isinstance(data.get("ct_run"), dict) else None
    st.issued_plates = {}
    raw_issued = data.get("issued_plates") or {}
    if isinstance(raw_issued, dict):
        for k, vals in raw_issued.items():
            try:
                sid = int(k)
            except (TypeError, ValueError):
                continue
            if isinstance(vals, list):
                st.issued_plates[sid] = {str(v).upper() for v in vals if str(v)}
    st.usedcar_credited = set()
    for v in (data.get("usedcar_credited") or []):
        try:
            st.usedcar_credited.add(int(v))
        except (TypeError, ValueError):
            continue
    st.usedcar_trades_done = set()
    for v in (data.get("usedcar_trades_done") or []):
        try:
            st.usedcar_trades_done.add(int(v))
        except (TypeError, ValueError):
            continue
    # Note: older saves without plate fields are backfilled lazily by car_plate()/ensure_car_plate()
    # the first time a car is shown or edited, so the restored dict still round-trips exactly.


def account_digest(st: "GameState") -> str:
    """Stable digest of the saved part of an account, used to detect real changes."""
    with st.lock:
        raw = json.dumps(_account_to_dict(st), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def save_game_state(reason: str = "") -> bool:
    """Write every account (the whole game half of the save slot) to SAVE_PATH; no-op without --save."""
    if SAVE_PATH is None:
        return False
    try:
        with _SAVE_LOCK:
            with STORE.lock:
                accounts = []
                for st in STORE.accounts:
                    with st.lock:
                        accounts.append(_account_to_dict(st))
                data = {
                    "version": SAVE_VERSION,
                    "saved_at": time.time(),
                    "next_account_number": int(STORE.next_number),
                    "game_aid": str(GAME.aid),
                    "accounts": accounts,
                }
            _atomic_write_json(SAVE_PATH, data)
        log("SAVE game", reason, len(accounts), "account(s) ->", SAVE_PATH)
        return True
    except Exception as exc:
        log("SAVE FAILED game", reason, repr(exc))
        return False


def load_game_state(path: Path) -> tuple[bool, str]:
    """Replace GAME/STORE with accounts from a save file. Returns (ok, message)."""
    global GAME, STORE
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return False, "save is not a JSON object"
    if int(data.get("version", 0)) != SAVE_VERSION:
        return False, f"unsupported save version {data.get('version')!r}"
    raw_accounts = data.get("accounts")
    if not isinstance(raw_accounts, list) or not raw_accounts:
        return False, "save has no accounts"
    accounts: list[GameState] = []
    for raw in raw_accounts:
        if not isinstance(raw, dict):
            return False, "bad account entry"
        st = GameState()
        _restore_account(st, raw)
        accounts.append(st)
    store = AccountStore()
    for st in accounts:
        store.register(st)
    store.next_number = max(store.next_number, int(data.get("next_account_number", 1)))
    game = store.by_aid.get(str(data.get("game_aid", "1"))) or store.by_aid.get("1") or accounts[0]
    GAME, STORE = game, store
    return True, f"{len(accounts)} account(s), game {game.username} ({game.aid})"


def _apply_scenario_file(path_arg: str) -> bool:
    scenario_path = Path(path_arg)
    if not scenario_path.is_absolute():
        scenario_path = (HERE.parent / scenario_path) if (HERE.parent / scenario_path).exists() else scenario_path
    try:
        scenario = json.loads(scenario_path.read_text(encoding="utf-8"))
        ok, result = GAME.dev_update(scenario)
        if not ok:
            log("scenario FAILED:", result)
            return False
        log("scenario applied:", scenario_path, "->", {k: result[k] for k in ("lid", "money", "points") if k in result},
            "cars", len(result.get("cars", [])))
        return True
    except Exception as exc:
        log("scenario load failed:", scenario_path, exc)
        return False


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------

class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class GameHTTPHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: N802
        log("HTTP-RAW", fmt % args)

    def do_GET(self) -> None:  # noqa: N802
        self._handle()

    def do_POST(self) -> None:  # noqa: N802
        self._handle()

    def _serve_static(self, name: str, content_type: str) -> bool:
        path = HERE / name
        if not path.exists():
            return False
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        return True

    def _dispatch(self, action: str, params: dict[str, list[str]]) -> str:
        def q(key: str) -> str:
            vals = params.get(key)
            return str(vals[0]) if vals else ""

        if action == "createaccount":
            n_before = len(STORE.accounts)
            reply = STORE.create_account_reply(params)
            if len(STORE.accounts) != n_before:
                save_game_state("http createaccount")
            return reply
        if action == "login":
            state = STORE.authenticate(q("u"), q("p"))
            if state is None:
                log("HTTP login REJECTED", {"u": q("u")})
                return make_proplist([("s", 0), ("d", "")])
            log("HTTP login OK", {"u": state.username, "aid": state.aid, "created": state.created})
            return state.handle_http("login", params)
        # Session routing: the client sends aid + sk (the guid handed out at login) on every call.
        state = STORE.state_for(q("sk"), q("aid")) or GAME
        before = account_digest(state) if SAVE_PATH is not None else None
        reply = state.handle_http(action, params, accounts=STORE.accounts)
        # Auto-save every real account change without having to touch each mutating action.
        if before is not None and account_digest(state) != before:
            save_game_state("http " + action)
        return reply

    def _handle(self) -> None:
        try:
            split = urllib.parse.urlsplit(self.path)
            path_l = split.path.lower()
            if path_l.endswith("accountupload.aspx"):
                # Flash FileReference.upload() posts the selected JPEG here as
                # multipart/form-data (field "Filedata"). It belongs to the account
                # whose preceding executeCall "uploadrequest" armed a pending crest.
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except (TypeError, ValueError):
                    length = 0
                if length <= 0 or length > 2_500_000:
                    status, info = (406, {"ok": False, "error": "upload missing or too large"}) if length > 2_500_000 else (404, {"ok": False, "error": "empty upload"})
                else:
                    body = self.rfile.read(length)
                    ctype = self.headers.get("Content-Type") or ""
                    states: list[Any] = []
                    for st in [GAME] + list(getattr(STORE, "accounts", []) or []):
                        if st is not None and st not in states:
                            states.append(st)
                    hit = next((st for st in states if getattr(st, "_pending_team_upload", None)), None)
                    if hit is None:
                        status, info = 410, {"ok": False, "error": "no pending team avatar upload"}
                    else:
                        status, info = hit.accept_team_upload(body, ctype)
                log("HTTP AccountUpload.aspx ->", status, {k: v for k, v in info.items() if k != "bytes"})
                data = json.dumps(info).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return
            if path_l.endswith("generatetournamentkey.aspx"):
                # Enter Tournament dialog (code step): Flash loadMovie()s this URL into
                # codeContainer to show the racer number the player copies onto the car. The
                # original ASPX output is not in the archive; the mock issues a 3-digit number
                # per account and serves a small PNG with the digits.
                qs = urllib.parse.parse_qs(split.query)
                aid = qs.get("aid", [""])[0]
                state = STORE.state_for("", aid) or GAME
                code = state.ct_issue_key()
                save_game_state("http key")
                data = render_tournament_key_png(code)
                log("HTTP KEY", split.path, "aid", aid, "rid", qs.get("rid", [""])[0], "-> racer number", code)
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return
            if path_l.endswith("newuserform.swf"):
                # Create an Account dialog, Step 2 form: the client loads <mainURL>newuserform.swf
                # into the dialog's loadin clip. Served from mock/newuserform.swf (adapted original,
                # built by tools/build_newuserform.py).
                log("HTTP STATIC", split.path)
                if not self._serve_static("newuserform.swf", "application/x-shockwave-flash"):
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                return
            if path_l.endswith("gamestyles.css") or path_l.endswith("newsstyles.css"):
                # Chat/dialog stylesheet requested by the Flash client at startup. The mock
                # stylesheet sets the readable role colours (not recovered server data).
                name = "gameStyles.css" if path_l.endswith("gamestyles.css") else "newsStyles.css"
                log("HTTP STATIC", split.path)
                if not self._serve_static(name, "text/css; charset=utf-8"):
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                return
            if path_l.endswith(".jpg") and "avatar" in path_l:
                # Lingo's downloadAvatar asks for /avatars\<millions>\<ten-thousands>\<hundreds>\<last2>.jpg.
                # Serve mock placeholder helmet portraits for the 8 extra Strip regulars and a
                # generic fallback, so the client never stores an encrypted error page as a .jpg.
                # Milestone 31: /teamavatars\...\<id>.jpg serves the cached original team
                # avatars (2/4/9), generated mock crests (10/11/12) or the default crest.
                norm = path_l.replace("\\", "/")
                segs = [s for s in norm.split("/") if s]
                kind = "teamavatars" if "teamavatar" in path_l else "avatars"
                if segs and segs[0] in ("avatars", "teamavatars"):
                    kind = segs[0]
                    segs = segs[1:]
                if segs:
                    segs[-1] = segs[-1][:-4]
                aid = ""
                if len(segs) >= 4 and all(s.isdigit() for s in segs[-4:]):
                    a, b, c, d = (int(s) for s in segs[-4:])
                    aid = str(a * 1_000_000 + b * 10_000 + c * 100 + d)
                elif len(segs) == 1 and segs[0].isdigit():
                    aid = str(int(segs[0]))
                if kind == "teamavatars":
                    custom = None
                    try:
                        getter = getattr(getattr(GAME, "sim", None), "team_avatar_bytes", None)
                        if aid and callable(getter):
                            custom = getter(int(aid))
                    except Exception as exc:
                        log("HTTP AVATAR custom fetch failed:", repr(exc))
                    if custom and custom[:3] == b"\xff\xd8\xff":
                        log("HTTP AVATAR teamavatars", aid, "-> uploaded custom crest", len(custom), "bytes")
                        self.send_response(200)
                        self.send_header("Content-Type", "image/jpeg")
                        self.send_header("Content-Length", str(len(custom)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(custom)
                        return
                    valid_team = bool(aid and (HERE / "teamavatars" / f"{aid}.jpg").exists()
                                      and (HERE / "teamavatars" / f"{aid}.jpg").stat().st_size > 500)
                    name = f"teamavatars/{aid}.jpg" if valid_team else "teamavatars/default.jpg"
                else:
                    name = f"avatars/{aid}.jpg" if aid and (HERE / "avatars" / f"{aid}.jpg").exists() else "avatars/default.jpg"
                log("HTTP AVATAR", kind, aid or "?", "->", name)
                if not self._serve_static(name, "image/jpeg"):
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                return
            raw = split.query
            cipher = urllib.parse.unquote(raw)
            # Director's getNetText sends the URL query; the client applies
            # JavaScript escape() to the ciphertext.
            plain = ""
            if cipher:
                try:
                    plain = crypto.decrypt(cipher)
                except Exception as exc:
                    log("HTTP decrypt FAILED", repr(raw[:120]), exc)
                    plain = ""
            params = urllib.parse.parse_qs(plain, keep_blank_values=True)
            action = params.get("action", [""])[0]
            if not action and split.path.lower().endswith("content.htm"):
                action = "getcache"
            log("HTTP", self.command, split.path, "action=", action, "plain=", plain[:500])
            reply_plain = self._dispatch(action, params)
            if (HERE / "plain_reply.flag").exists():
                reply = reply_plain
            else:
                reply = crypto.encrypt(reply_plain)
            log("HTTP reply", "action=", action, "len=", len(reply), "plain=", repr(reply_plain[:220]), "cipher=", repr(reply[:80]))
            data = reply.encode("latin-1")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except Exception:
            log("HTTP handler exception\n" + traceback.format_exc())
            try:
                body = b""
                self.send_response(500)
                self.send_header("Content-Length", "0")
                self.end_headers()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Local dev control port (127.0.0.1 only): state, debug patching, hot reload
# ---------------------------------------------------------------------------

class AdminHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # keep stdout quiet
        return

    def _send(self, code: int, obj: Any) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"
        if path in ("/", "/state"):
            self._send(200, GAME.snapshot())
        elif path == "/accounts":
            self._send(200, {"ok": True, "accounts": STORE.summary()})
        elif path == "/rivals":
            d = RIVALS_SERVICE.director
            td = RIVALS_SERVICE.team_director
            self._send(200, {"ok": True,
                             "director": d.summary() if d is not None else {"attached": False, "running": False},
                             "race_log": RIVALS_SERVICE.race_log_snapshot(),
                             "room_results": RIVALS_SERVICE.room_results_snapshot(),
                             "team_director": td.summary() if td is not None else {"attached": False, "running": False},
                             "team_races_log": RIVALS_SERVICE.team_races_snapshot(),
                             "team_results": RIVALS_SERVICE.team_results_snapshot()})
        elif path == "/health":
            self._send(200, {"ok": True})
        else:
            self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception as exc:
            self._send(400, {"ok": False, "error": f"bad json: {exc}"})
            return
        if path == "/state":
            if not isinstance(payload, dict):
                self._send(400, {"ok": False, "error": "expected a JSON object"})
                return
            before = account_digest(GAME) if SAVE_PATH is not None else None
            ok, result = GAME.dev_update(payload)
            if ok:
                log("ADMIN update", {k: v for k, v in payload.items()})
                if before is not None and account_digest(GAME) != before:
                    save_game_state("admin update")
            self._send(200 if ok else 400, result if ok else {"ok": False, "error": result, "state": GAME.snapshot()})
        elif path == "/reload":
            before = account_digest(GAME) if SAVE_PATH is not None else None
            ok, result = GAME.reload_config()
            if ok:
                log("ADMIN reload", payload)
                if before is not None and account_digest(GAME) != before:
                    save_game_state("admin reload")
            self._send(200 if ok else 400, result if ok else {"ok": False, "error": result})
        else:
            self._send(404, {"ok": False, "error": "not found"})


class AdminHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def start_admin(port: int) -> AdminHTTPServer:
    srv = AdminHTTPServer(("127.0.0.1", port), AdminHandler)
    t = threading.Thread(target=srv.serve_forever, name="admin", daemon=True)
    t.start()
    return srv


def _write_admin_port(port: int) -> None:
    try:
        (HERE / "admin.port").write_text(str(port), encoding="ascii")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Socket server (SMUS / Multiuser Xtra)
# ---------------------------------------------------------------------------

class MultiuserSession:
    """One TCP connection from Director's Multiuser Xtra.

    In this client/Xtra combination the wire framing turned out to be just the
    raw app payload followed by chr(4). The first record sent by the client is
    encrypt("L" + FS + guid) + chr(4), before the server sends anything. The
    server replies with encrypt(propList(...)) + chr(4); no SMUS binary
    handshake is used on this connection.
    """

    def __init__(self, conn: socket.socket, addr: tuple[str, int]):
        self.conn = conn
        self.addr = addr
        self.buf = ""
        self.quiet_count = 0
        self.send_lock = threading.Lock()
        self.guid = ""
        self.state: Any = None
        self.rivals = rivals_mod.RivalsClient(self._send_props, log, RIVALS_SERVICE, watch_bot_races=True)

    def _send_props(self, fields: list[tuple[str, Any]]) -> None:
        self.send_app(make_proplist(fields))

    def send(self, data: bytes) -> None:
        self.conn.sendall(data)

    def send_app(self, plain_proplist: str) -> None:
        encrypted = crypto.encrypt(plain_proplist) + "\x04"
        data = encrypted.encode("latin-1")
        with self.send_lock:
            self.send(data)
        log("SOCKET sent", len(data), "bytes plain=", repr(plain_proplist[:200]))

    def run(self) -> None:
        log("SOCKET connected", self.addr)
        # The client heartbeat is every 600 s; a 600 s server timeout closed
        # the socket just before the first heartbeat and disconnected the game.
        self.conn.settimeout(1800)
        try:
            while True:
                chunk = self.conn.recv(65536)
                if not chunk:
                    log("SOCKET closed by peer", self.addr)
                    break
                if self.quiet_count == 0:
                    log("SOCKET recv", len(chunk), chunk[:160].hex(" "))
                self.buf += chunk.decode("latin-1")
                while "\x04" in self.buf:
                    record, self.buf = self.buf.split("\x04", 1)
                    if record:
                        self.handle_app_record(record)
        except socket.timeout:
            log("SOCKET timeout", self.addr)
        except Exception:
            log("SOCKET exception\n" + traceback.format_exc())
        finally:
            try:
                self.rivals.close()
            except Exception:
                pass
            try:
                self.conn.close()
            except Exception:
                pass

    def handle_app_record(self, record: str) -> None:
        plain = record
        try:
            plain = crypto.decrypt(record)
        except Exception as exc:
            log("SOCKET app decrypt failed, treating as plain", repr(record[:80]), exc)
        fields = plain.split("\x1e")
        cmd = fields[0] if fields else ""
        if cmd in ("STG", "INT", "S", "I"):
            # Engine position reports: STG()/INT() Lingo helpers send "S"/"I" records
            # at sendInterval ms while the engine is active.
            self.quiet_count += 1
            if self.quiet_count == 1 or self.quiet_count % 200 == 0:
                log("APP", cmd, "count", self.quiet_count, "sample", repr(plain[:120]))
            if cmd in ("S", "I"):
                # The first S/I after RO is the signal that the Rivals race view is actually
                # running (after its loading pause), so staging creep starts then.
                self.rivals.on_command(cmd, fields)
            return
        self.quiet_count = 0
        log("APP recv", repr(plain[:1000]))
        if cmd == "L":
            self.guid = fields[1] if len(fields) > 1 else ""
            self.state = STORE.state_for(self.guid, "") or GAME
            self.rivals.bind(self.guid, self.state)
            reply = make_proplist([
                ("ac", "L"), ("s", 1), ("ni", 100), ("ns", 1000),
                ("tid", 0), ("trp", 0), ("trbp", 0), ("lft", 1000),
            ])
            self.send_app(reply)
            log("APP sent ac=L success")
        elif cmd == "H":
            log("APP heartbeat")
        elif cmd == "LO":
            log("APP logout")
        elif cmd == "HTI":
            # Track screen asks for tournament/event headers.
            ut = int(time.time())
            d = f"<ht s='0' ut='{ut}' it='0' li='0'/>".replace("'", '"')
            self.send_app(make_proplist([("ac", "HTI"), ("d", d)]))
            log("APP HTI -> idle header")
        elif cmd in TEAM_SOCKET_COMMANDS:
            # Milestone 31: Team HQ socket commands (create, funds, roles, quit...).
            if self.state is None:
                self.state = STORE.state_for(self.guid, "") or GAME
            before = account_digest(self.state) if (SAVE_PATH is not None and self.state is not None) else None
            try:
                ac, extra = self.state.team_command(cmd, fields, accounts=STORE.accounts)
            except Exception:
                log("APP team command failed", repr(cmd), traceback.format_exc())
                ac, extra = None, []
            if ac:
                self.send_app(make_proplist([("ac", ac)] + extra))
            pushes = self.state.pop_team_pushes() if hasattr(self.state, "pop_team_pushes") else []
            for pac, pfields in pushes:
                time.sleep(0.15)
                self.send_app(make_proplist([("ac", pac)] + list(pfields)))
            if before is not None and self.state is not None and account_digest(self.state) != before:
                save_game_state("team " + cmd)
        elif self.rivals.handles(cmd):
            before = account_digest(self.state) if (SAVE_PATH is not None and self.state is not None) else None
            self.rivals.on_command(cmd, fields)
            if before is not None and account_digest(self.state) != before:
                save_game_state("rivals " + cmd)
        else:
            log("APP unhandled command", repr(cmd), fields)


class ThreadingTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


class MultiuserHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        MultiuserSession(self.request, self.client_address).run()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def start_http(port: int) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("0.0.0.0", port), GameHTTPHandler)
    t = threading.Thread(target=srv.serve_forever, name="http", daemon=True)
    t.start()
    return srv


def start_smus(port: int) -> ThreadingTCPServer:
    srv = ThreadingTCPServer(("0.0.0.0", port), MultiuserHandler)
    t = threading.Thread(target=srv.serve_forever, name="smus", daemon=True)
    t.start()
    return srv


def main() -> None:
    global GAME, STORE, SAVE_PATH
    ap = argparse.ArgumentParser()
    ap.add_argument("--http-port", type=int, default=80)
    ap.add_argument("--smus-port", type=int, default=3724)
    ap.add_argument("--admin-port", type=int, default=8765,
                    help="127.0.0.1 debug control port (0 disables)")
    ap.add_argument("--scenario", default="",
                    help="JSON file with a dev state patch applied before listening (implies a fresh live save)")
    ap.add_argument("--sim-url", default="http://127.0.0.1:8766",
                    help="separate player-simulation server URL (or 'embedded' for single-process debugging)")
    ap.add_argument("--save", default="",
                    help="JSON save file for accounts: auto-load on start, auto-save every change (omit for memory only)")
    ap.add_argument("--reset", action="store_true",
                    help="ignore an existing --save file and start a fresh player, replacing it")
    args = ap.parse_args()
    log("=" * 70)
    save_path: Path | None = None
    if args.save:
        raw_save = Path(args.save).expanduser()
        save_path = raw_save if raw_save.is_absolute() else (Path.cwd() / raw_save)
    SAVE_PATH = save_path
    fresh_live = False
    persistence_note = "memory only"
    if save_path is not None:
        force_fresh = bool(args.reset or args.scenario)
        if not force_fresh and save_path.exists():
            try:
                ok, msg = load_game_state(save_path)
            except Exception as exc:
                ok, msg = False, repr(exc)
            if ok:
                persistence_note = f"resumed save {save_path} ({msg})"
            else:
                log("save load failed:", msg, "- starting a fresh player")
                try:
                    shutil.copyfile(save_path, save_path.with_name(save_path.name + ".corrupt"))
                except OSError:
                    pass
                fresh_live = True
        else:
            fresh_live = True
            if force_fresh and save_path.exists():
                persistence_note = f"reset save {save_path}" + (" from scenario" if args.scenario else "")
            else:
                persistence_note = f"new save {save_path}"
        if fresh_live:
            GAME = GameState()
            pick = GAME.become_fresh_tester()
            STORE = AccountStore(seed=GAME)
            log("fresh player: Tester at", GAME.location()["name"], "(lid", GAME.lid, ") money", GAME.money,
                "points", GAME.points, "sc", GAME.sc, "| starter", pick["model"]["name"],
                "colour", pick["color"], "wheel", pick["wheel"])
    # Attach the separate player-simulation backend to every account; preserve saved tournament runs.
    if args.sim_url and args.sim_url.strip().lower() != "embedded":
        sim_client = HttpPlayerSimClient(args.sim_url.strip())
        for st in STORE.accounts:
            st.set_sim(sim_client, preserve_run=True)
        sim_label = args.sim_url.strip()
    else:
        sim_label = "embedded"
    # Milestone 32: all PvP (bot-vs-bot) races are hosted in-game by this mock's
    # always-on Rivals Strip director, with or without a spectator client.
    try:
        RIVALS_SERVICE.attach_director(lambda: getattr(GAME, "sim", None), log)
        log("rivals director: always-on PvP race hosting in Rivals Strip room 1")
    except Exception as exc:
        log("rivals director failed to start:", repr(exc))
    try:
        RIVALS_SERVICE.attach_team_director(lambda: getattr(GAME, "sim", None), log)
        log("team rivals director: stock Team Rivals Strip (room 2) hosting for simulator Team Rivals races")
    except Exception as exc:
        log("team rivals director failed to start:", repr(exc))
    log("mock game server starting", "http", args.http_port, "smus", args.smus_port,
        "admin", args.admin_port or "off", "models", len(GAME.models), "locations", len(GAME.locations))
    log("persistence:", persistence_note)
    log("player simulation:", sim_label, "online" if GAME.ct_sim_error is None else f"UNAVAILABLE ({GAME.ct_sim_error})")
    scenario_applied = _apply_scenario_file(args.scenario) if args.scenario else False
    if save_path is not None and (fresh_live or scenario_applied or args.reset):
        save_game_state("fresh start" + (" + scenario" if scenario_applied else ""))
    http_srv = start_http(args.http_port)
    smus_srv = start_smus(args.smus_port)
    admin_srv = None
    if args.admin_port:
        admin_srv = start_admin(args.admin_port)
        _write_admin_port(args.admin_port)
        log("admin listening on http://127.0.0.1:%d (state, debug patch, reload)" % args.admin_port)
    log("listening")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        log("shutting down")
        http_srv.shutdown()
        smus_srv.shutdown()
        if admin_srv:
            admin_srv.shutdown()


if __name__ == "__main__":
    main()
