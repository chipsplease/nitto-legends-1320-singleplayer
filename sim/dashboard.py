"""Standalone live dashboard for the simulated players.

Run:
    python nitto1320/sim/dashboard.py [--port 8770] [--sim-url http://127.0.0.1:8766]
                                      [--save work/saves/default/playersim.json] [--open]

The page is plain HTML/CSS/JS served on http://127.0.0.1:8770/ and refreshes itself
every 1.5 s:

* While the simulator is running, /data forwards its live snapshot (GET /dashboard
  on the player-sim server), so bot races, wins/losses, wallets, new homes and new
  cars appear as they settle.
* When the simulator is off (or the stack was stopped), /data reads the last
  playersim.json save instead and marks the snapshot ``source: "save"``; the page
  shows an OFFLINE banner with the last saved numbers. This server itself is tiny
  and can be left running or started on demand with ``devrun.py dashboard``.

All figures are mock simulator data, not recovered original server data.
"""
from __future__ import annotations

import argparse
import http.server
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import ledger  # noqa: E402

DEFAULT_PORT = 8770
DEFAULT_SIM_URL = "http://127.0.0.1:8766"
DEFAULT_SAVE = ROOT / "work" / "saves" / "default" / "playersim.json"
DEFAULT_WORLD = ROOT / "mock" / "world.json"
PAGE_PATH = HERE / "dashboard.html"


def log(*parts: Any) -> None:
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


def offline_snapshot(save_path: Path | str, world_path: Path | str | None, now: float | None = None,
                     reason: str = "Simulator offline") -> dict[str, Any]:
    """Build the dashboard payload from the save file when the simulator is unreachable."""
    now_f = float(time.time() if now is None else now)
    locations = ledger.load_locations(world_path)
    path = Path(save_path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("save is not a JSON object")
    except FileNotFoundError:
        snap = ledger.empty_snapshot(locations, now_f, "No simulation save found yet.")
        snap["offline_reason"] = reason
        return snap
    except Exception as exc:
        snap = ledger.empty_snapshot(locations, now_f, "The simulation save could not be read.")
        snap["offline_reason"] = f"{reason}: {type(exc).__name__}"
        return snap
    try:
        snap = ledger.snapshot_from_save(raw, locations, generated_at=now_f)
    except Exception as exc:
        snap = ledger.empty_snapshot(locations, now_f, "The simulation save could not be summarised.")
        snap["offline_reason"] = f"{reason}: {type(exc).__name__}"
        return snap
    snap["offline_reason"] = reason
    return snap


class DashboardHandler(http.server.BaseHTTPRequestHandler):
    server_version = "NittoDashboard/1.0"
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: N802
        if getattr(self.server, "verbose", False):
            log("HTTP", fmt % args)

    def _send(self, status: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _send_json(self, status: int, obj: Any) -> None:
        self._send(status, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path
        srv = self.server
        if path in ("/", "/index.html", "/dashboard"):
            try:
                html = Path(srv.page_path).read_bytes()
            except OSError as exc:
                self._send_json(500, {"ok": False, "error": f"dashboard page missing: {exc}"})
                return
            self._send(200, html, "text/html; charset=utf-8")
            return
        if path.startswith("/teamavatar/") and path.endswith(".jpg"):
            raw_tid = path[len("/teamavatar/"):-len(".jpg")]
            try:
                tid = int(raw_tid)
            except ValueError:
                self._send_json(400, {"ok": False, "error": "bad team id"})
                return
            if tid <= 0:
                self._send_json(400, {"ok": False, "error": "bad team id"})
                return
            url = str(srv.sim_url).rstrip("/") + f"/teams/{tid}/avatar.jpg"
            try:
                with urllib.request.urlopen(url, timeout=float(srv.timeout)) as r:
                    data = r.read()
                    ctype = r.headers.get("Content-Type") or "image/jpeg"
                self._send(200, data, ctype, "no-store")
            except Exception:
                self._send_json(404, {"ok": False, "error": "no custom team avatar"})
            return
        if path in ("/data", "/dashboard.json"):
            self._send_json(200, self._data())
            return
        if path in ("/health", "/healthz"):
            self._send_json(200, {"ok": True, "service": "nitto-dashboard", "port": int(srv.server_address[1])})
            return
        if path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path
        srv = self.server
        if path == "/api/team_action":
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                length = 0
            if length <= 0 or length > 2_500_000:
                self._send_json(400, {"ok": False, "code": 0, "error": "missing or oversized JSON body"})
                return
            body = self.rfile.read(length)
            url = str(srv.sim_url).rstrip("/") + "/teams/action"
            req = urllib.request.Request(url, data=body, method="POST",
                                         headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=6.0) as r:
                    status = int(getattr(r, "status", 200))
                    data = r.read()
                self._send(status, data, "application/json; charset=utf-8")
            except urllib.error.HTTPError as exc:
                try:
                    data = exc.read()
                except Exception:
                    data = b""
                if not data:
                    data = json.dumps({"ok": False, "code": 0, "error": f"simulator HTTP {exc.code}"}).encode("utf-8")
                self._send(int(exc.code), data, "application/json; charset=utf-8")
            except Exception:
                self._send_json(503, {"ok": False, "code": 0, "error": "Simulator offline; team actions need the live simulator."})
            return
        self._send_json(404, {"ok": False, "error": "not found"})

    def _data(self) -> dict[str, Any]:
        srv = self.server
        now = time.time()
        live_url = str(srv.sim_url).rstrip("/") + "/dashboard"
        try:
            with urllib.request.urlopen(live_url, timeout=float(srv.timeout)) as r:
                data = json.loads(r.read().decode("utf-8"))
            if not isinstance(data, dict) or not data.get("ok") or not isinstance(data.get("racers"), list):
                raise ValueError("unexpected simulator reply")
            data["source"] = "live"
            data["sim_online"] = True
            data["offline_reason"] = None
            return data
        except Exception:
            return offline_snapshot(srv.save_path, srv.world_path, now, "Simulator not reachable")


class DashboardServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], handler: type[http.server.BaseHTTPRequestHandler],
                 sim_url: str = DEFAULT_SIM_URL, save_path: Path | str = DEFAULT_SAVE,
                 world_path: Path | str | None = DEFAULT_WORLD, page_path: Path | str = PAGE_PATH,
                 timeout: float = 0.8, verbose: bool = False) -> None:
        super().__init__(addr, handler)
        self.sim_url = sim_url
        self.save_path = Path(save_path)
        self.world_path = Path(world_path) if world_path else DEFAULT_WORLD
        self.page_path = Path(page_path)
        self.timeout = float(timeout)
        self.verbose = bool(verbose)


def create_server(host: str = "127.0.0.1", port: int = DEFAULT_PORT, sim_url: str = DEFAULT_SIM_URL,
                  save_path: Path | str = DEFAULT_SAVE, world_path: Path | str | None = DEFAULT_WORLD,
                  page_path: Path | str = PAGE_PATH, timeout: float = 0.8,
                  verbose: bool = False) -> DashboardServer:
    return DashboardServer((host, int(port)), DashboardHandler, sim_url=sim_url, save_path=save_path,
                           world_path=world_path, page_path=page_path, timeout=timeout, verbose=verbose)


def main() -> None:
    ap = argparse.ArgumentParser(description="Nitto 1320 simulated-players dashboard (live web page)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--sim-url", default=DEFAULT_SIM_URL, help="player-sim base URL (default 127.0.0.1:8766)")
    ap.add_argument("--save", default=str(DEFAULT_SAVE), help="playersim.json used when the simulator is off")
    ap.add_argument("--world", default=str(DEFAULT_WORLD), help="world.json with the neighborhood ladder")
    ap.add_argument("--timeout", type=float, default=0.8, help="seconds to wait for the simulator reply")
    ap.add_argument("--open", action="store_true", help="open the page in the default browser")
    ap.add_argument("--verbose", action="store_true", help="log every HTTP request")
    args = ap.parse_args()
    srv = create_server(args.host, args.port, sim_url=args.sim_url, save_path=args.save,
                        world_path=args.world, timeout=args.timeout, verbose=args.verbose)
    url = f"http://{args.host}:{int(srv.server_address[1])}/"
    log("simulated-players dashboard on", url, "| sim", args.sim_url, "| fallback save", args.save)
    if args.open:
        try:
            webbrowser.open(url)
        except Exception as exc:
            log("could not open the browser automatically:", repr(exc))
    try:
        srv.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        log("shutting down")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
