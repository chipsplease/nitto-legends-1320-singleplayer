"""Standalone live World page for the simulated Nitto 1320 city (Milestone 25).

Run:
    python nitto1320/sim/world.py [--port 8771] [--sim-url http://127.0.0.1:8766]
                                  [--save work/saves/default/playersim.json] [--open]

The page is plain HTML/CSS/JS served on http://127.0.0.1:8771/ and refreshes itself
every couple of seconds:

* While the simulator is running, /data forwards its live world snapshot (GET /world
  on the player-sim server): map places, residents, crews, moods, story feed, weekly
  standings and Race Night archives.
* When the simulator is off, /data reads the last playersim.json save instead and
  marks the snapshot ``source: "save"``; the page shows an OFFLINE banner with the
  last saved world.

All world content (venues, crews, routines, moods, stories, scoring) is mock
simulator content, not recovered original server data, and there are no outside
jobs or wages. The stats dashboard stays a separate page on port 8770.
"""
from __future__ import annotations

import argparse
import http.server
import json
import sys
import time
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
import worldsim  # noqa: E402

DEFAULT_PORT = 8771
DEFAULT_SIM_URL = "http://127.0.0.1:8766"
DEFAULT_SAVE = ROOT / "work" / "saves" / "default" / "playersim.json"
DEFAULT_WORLD = ROOT / "mock" / "world.json"
DEFAULT_TOWNLIFE = ROOT / "mock" / "townlife.json"
PAGE_PATH = HERE / "world.html"


def log(*parts: Any) -> None:
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


def offline_world_snapshot(save_path: Path | str, world_path: Path | str | None = None,
                           townlife_path: Path | str | None = None, now: float | None = None,
                           reason: str = "Simulator offline") -> dict[str, Any]:
    """Build the World page payload from the save file when the simulator is unreachable."""
    now_f = float(time.time() if now is None else now)
    townlife = worldsim.load_townlife(townlife_path or DEFAULT_TOWNLIFE)
    locations = ledger.load_locations(world_path or DEFAULT_WORLD)
    path = Path(save_path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("save is not a JSON object")
    except FileNotFoundError:
        snap = worldsim.empty_snapshot(townlife, now_f, "No simulation save found yet. Start the stack and the city will appear here.")
        snap["offline_reason"] = reason
        return snap
    except Exception as exc:
        snap = worldsim.empty_snapshot(townlife, now_f, "The simulation save could not be read.")
        snap["offline_reason"] = f"{reason}: {type(exc).__name__}"
        return snap
    try:
        snap = worldsim.snapshot_from_save(raw, locations, townlife, generated_at=now_f, reason=reason)
    except Exception as exc:
        snap = worldsim.empty_snapshot(townlife, now_f, "The simulated world could not be summarised.")
        snap["offline_reason"] = f"{reason}: {type(exc).__name__}"
        return snap
    snap["offline_reason"] = reason
    snap["sim_online"] = False
    snap["source"] = "save"
    return snap


class WorldHandler(http.server.BaseHTTPRequestHandler):
    server_version = "NittoWorld/1.0"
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
        if path in ("/", "/index.html", "/world"):
            try:
                html = Path(srv.page_path).read_bytes()
            except OSError as exc:
                self._send_json(500, {"ok": False, "error": f"world page missing: {exc}"})
                return
            self._send(200, html, "text/html; charset=utf-8")
            return
        if path in ("/data", "/world.json"):
            self._send_json(200, self._data())
            return
        if path in ("/health", "/healthz"):
            self._send_json(200, {"ok": True, "service": "nitto-world", "port": int(srv.server_address[1])})
            return
        if path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._send_json(404, {"ok": False, "error": "not found"})

    def _data(self) -> dict[str, Any]:
        srv = self.server
        now = time.time()
        live_url = str(srv.sim_url).rstrip("/") + "/world"
        try:
            with urllib.request.urlopen(live_url, timeout=float(srv.timeout)) as r:
                data = json.loads(r.read().decode("utf-8"))
            if not isinstance(data, dict) or not data.get("ok") or not isinstance(data.get("residents"), list):
                raise ValueError("unexpected simulator reply")
            data["source"] = "live"
            data["sim_online"] = True
            data["offline_reason"] = None
            return data
        except Exception:
            return offline_world_snapshot(srv.save_path, srv.world_path, srv.townlife_path, now, "Simulator not reachable")


class WorldServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], handler: type[http.server.BaseHTTPRequestHandler],
                 sim_url: str = DEFAULT_SIM_URL, save_path: Path | str = DEFAULT_SAVE,
                 world_path: Path | str | None = DEFAULT_WORLD, townlife_path: Path | str | None = DEFAULT_TOWNLIFE,
                 page_path: Path | str = PAGE_PATH, timeout: float = 1.2, verbose: bool = False) -> None:
        super().__init__(addr, handler)
        self.sim_url = sim_url
        self.save_path = Path(save_path)
        self.world_path = Path(world_path) if world_path else DEFAULT_WORLD
        self.townlife_path = Path(townlife_path) if townlife_path else DEFAULT_TOWNLIFE
        self.page_path = Path(page_path)
        self.timeout = float(timeout)
        self.verbose = bool(verbose)


def create_server(host: str = "127.0.0.1", port: int = DEFAULT_PORT, sim_url: str = DEFAULT_SIM_URL,
                  save_path: Path | str = DEFAULT_SAVE, world_path: Path | str | None = DEFAULT_WORLD,
                  townlife_path: Path | str | None = DEFAULT_TOWNLIFE, page_path: Path | str = PAGE_PATH,
                  timeout: float = 1.2, verbose: bool = False) -> WorldServer:
    return WorldServer((host, int(port)), WorldHandler, sim_url=sim_url, save_path=save_path,
                       world_path=world_path, townlife_path=townlife_path, page_path=page_path,
                       timeout=timeout, verbose=verbose)


def main() -> None:
    ap = argparse.ArgumentParser(description="Nitto 1320 simulated world page (live web page)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--sim-url", default=DEFAULT_SIM_URL, help="player-sim base URL (default 127.0.0.1:8766)")
    ap.add_argument("--save", default=str(DEFAULT_SAVE), help="playersim.json used when the simulator is off")
    ap.add_argument("--world", default=str(DEFAULT_WORLD), help="world.json with the neighborhood ladder")
    ap.add_argument("--townlife", default=str(DEFAULT_TOWNLIFE), help="townlife.json with mock venues/crews")
    ap.add_argument("--timeout", type=float, default=1.2, help="seconds to wait for the simulator reply")
    ap.add_argument("--open", action="store_true", help="open the page in the default browser")
    ap.add_argument("--verbose", action="store_true", help="log every HTTP request")
    args = ap.parse_args()
    srv = create_server(args.host, args.port, sim_url=args.sim_url, save_path=args.save,
                        world_path=args.world, townlife_path=args.townlife, timeout=args.timeout,
                        verbose=args.verbose)
    url = f"http://{args.host}:{int(srv.server_address[1])}/"
    log("simulated world on", url, "| sim", args.sim_url, "| fallback save", args.save)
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
