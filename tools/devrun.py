"""One-command dev cycles for the Nitto mock + dev client.

  python nitto1320/tools/devrun.py start                     # resume save, or fresh Tester at $0
  python nitto1320/tools/devrun.py start --scenario work/scenarios/diamond.json  # reset save from scenario
  python nitto1320/tools/devrun.py reset-save                # wipe save slot and start fresh
  python nitto1320/tools/devrun.py fresh-bots [--seed X]     # wipe all bots, add 39 new rookie bots, keep accounts
  python nitto1320/tools/devrun.py run work/scripts/diamond_showroom.txt
  python nitto1320/tools/devrun.py dashboard                 # start the live web dashboard (port 8770) and open it
  python nitto1320/tools/devrun.py world                     # start the simulated World page (port 8771) and open it
  python nitto1320/tools/devrun.py stop
  python nitto1320/tools/devrun.py state

`start` also launches the standalone simulated-players dashboard on http://127.0.0.1:8770/
and the separate simulated World page on http://127.0.0.1:8771/ ; `stop` stops both too.
`dashboard` and `world` can start their own server: each shows live data while the
player-sim server is running and the last saved snapshot when the stack is off.

Saving: the stack keeps one save slot in work/saves/default/ (accounts.json for the game
server, playersim.json for the simulated-player server). Both servers auto-load on start
and auto-save after every change. A plain `start` resumes an existing save, or creates a
fresh Tester (Toreno, $0, 100 points, 0 SC, random stock starter car) when none exists.
`--scenario` resets both halves and replaces the save with that scenario's starting state;
`reset-save` deletes the slot and starts a fresh game.

`start` stops the old game + mock server, starts the mock server (optionally
applying a dev state scenario), launches the extracted dev client from
nitto1320/devclient, patches its hostnames in memory, logs in through the
scripted window robot (tools/gamebot.py) and prints the resulting state.
`run` executes a gamebot script against the running game.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "sim"))

import gamebot  # noqa: E402
import devctl  # noqa: E402
import roster  # noqa: E402

SERVER_PID = ROOT / "mock" / "server.pid"
SIM_PID = ROOT / "mock" / "sim.pid"
GAME_PID = ROOT / "mock" / "game.pid"
DASHBOARD_PID = ROOT / "mock" / "dashboard.pid"
WORLD_PID = ROOT / "mock" / "world.pid"
SAVE_DIR = ROOT / "work" / "saves" / "default"
SAVE_ACCOUNTS = SAVE_DIR / "accounts.json"
SAVE_SIM = SAVE_DIR / "playersim.json"
SIM_PORT = 8766
DASHBOARD_PORT = 8770
WORLD_PORT = 8771
DETACHED = 0x00000008 | 0x00000200 | 0x01000000  # DETACHED_PROCESS | NEW_GROUP | BREAKAWAY_FROM_JOB


def _health(timeout: float = 0.5) -> bool:
    try:
        with urllib.request.urlopen(devctl.base_url() + "/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _sim_health(port: int = SIM_PORT, timeout: float = 0.5) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/health", timeout=timeout) as r:
            if r.status != 200:
                return False
            return bool(json.loads(r.read().decode("utf-8")).get("ok"))
    except Exception:
        return False


def _dashboard_health(port: int = DASHBOARD_PORT, timeout: float = 0.5) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/health", timeout=timeout) as r:
            if r.status != 200:
                return False
            return bool(json.loads(r.read().decode("utf-8")).get("ok"))
    except Exception:
        return False


def _world_health(port: int = WORLD_PORT, timeout: float = 0.5) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/health", timeout=timeout) as r:
            if r.status != 200:
                return False
            return bool(json.loads(r.read().decode("utf-8")).get("ok"))
    except Exception:
        return False


def _kill_pid_file(path: Path) -> None:
    if not path.exists():
        return
    try:
        os.kill(int(path.read_text().strip()), 15)
    except (ValueError, OSError, SystemExit):
        pass


def stop_all() -> None:
    subprocess.run(["taskkill", "/F", "/IM", "NittoLegendsBeta.exe"], capture_output=True)
    _kill_pid_file(SERVER_PID)
    _kill_pid_file(SIM_PID)
    _kill_pid_file(DASHBOARD_PID)
    _kill_pid_file(WORLD_PID)
    # Wait for the admin/sim ports to close (old processes really gone).
    deadline = time.time() + 4
    while time.time() < deadline and _health(0.2):
        time.sleep(0.2)
    deadline = time.time() + 3
    while time.time() < deadline and _sim_health(SIM_PORT, 0.2):
        time.sleep(0.15)
    deadline = time.time() + 3
    while time.time() < deadline and _dashboard_health(DASHBOARD_PORT, 0.2):
        time.sleep(0.15)
    deadline = time.time() + 3
    while time.time() < deadline and _world_health(WORLD_PORT, 0.2):
        time.sleep(0.15)


def _spawn_detached(args: list[str], log_out_path: Path, log_err_path: Path) -> int:
    log_out = log_out_path.open("w", encoding="utf-8")
    log_err = log_err_path.open("w", encoding="utf-8")
    try:
        proc = subprocess.Popen(
            args, cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=log_out, stderr=log_err,
            close_fds=True, creationflags=DETACHED,
        )
    except OSError:
        proc = subprocess.Popen(
            args, cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=log_out, stderr=log_err,
            close_fds=True, creationflags=DETACHED & ~0x01000000,
        )
    return proc.pid


def start_sim_server(port: int = SIM_PORT, reset: bool = False) -> None:
    """Start the separate simulated-player service (roster, wallets, Rivals, tournaments) with its save file."""
    args = [sys.executable, "-u", str(ROOT / "sim" / "playersim.py"), "--port", str(int(port)),
            "--save", str(SAVE_SIM)]
    if reset:
        args.append("--reset")
    pid = _spawn_detached(args, ROOT / "mock" / "sim_stdout.log", ROOT / "mock" / "sim_stderr.log")
    SIM_PID.write_text(str(pid), encoding="ascii")
    deadline = time.time() + 5
    while time.time() < deadline and not _sim_health(port):
        time.sleep(0.15)
    if not _sim_health(port):
        raise SystemExit("player simulation server did not come up; see mock/sim_stdout.log and mock/sim_stderr.log")


def start_dashboard_server(port: int = DASHBOARD_PORT, sim_port: int = SIM_PORT) -> None:
    """Start the standalone simulated-players dashboard (live from the sim, saved snapshot when it is off)."""
    args = [sys.executable, "-u", str(ROOT / "sim" / "dashboard.py"), "--port", str(int(port)),
            "--sim-url", f"http://127.0.0.1:{int(sim_port)}", "--save", str(SAVE_SIM)]
    pid = _spawn_detached(args, ROOT / "mock" / "dashboard_stdout.log", ROOT / "mock" / "dashboard_stderr.log")
    DASHBOARD_PID.write_text(str(pid), encoding="ascii")
    deadline = time.time() + 5
    while time.time() < deadline and not _dashboard_health(port):
        time.sleep(0.15)
    if not _dashboard_health(port):
        raise SystemExit("dashboard did not come up; see mock/dashboard_stdout.log and mock/dashboard_stderr.log")


def _start_dashboard_quietly(port: int = DASHBOARD_PORT, sim_port: int = SIM_PORT) -> None:
    try:
        if not _dashboard_health(port):
            start_dashboard_server(port, sim_port)
        print(f"simulated-players dashboard: http://127.0.0.1:{int(port)}/")
    except SystemExit as exc:
        print(f"dashboard not started: {exc}")


def start_world_server(port: int = WORLD_PORT, sim_port: int = SIM_PORT) -> None:
    """Start the standalone simulated World page (map, residents, crews, feed, Race Night)."""
    args = [sys.executable, "-u", str(ROOT / "sim" / "world.py"), "--port", str(int(port)),
            "--sim-url", f"http://127.0.0.1:{int(sim_port)}", "--save", str(SAVE_SIM)]
    pid = _spawn_detached(args, ROOT / "mock" / "world_stdout.log", ROOT / "mock" / "world_stderr.log")
    WORLD_PID.write_text(str(pid), encoding="ascii")
    deadline = time.time() + 5
    while time.time() < deadline and not _world_health(port):
        time.sleep(0.15)
    if not _world_health(port):
        raise SystemExit("world page did not come up; see mock/world_stdout.log and mock/world_stderr.log")


def _start_world_quietly(port: int = WORLD_PORT, sim_port: int = SIM_PORT) -> None:
    try:
        if not _world_health(port):
            start_world_server(port, sim_port)
        print(f"simulated world: http://127.0.0.1:{int(port)}/")
    except SystemExit as exc:
        print(f"world page not started: {exc}")


def start_server(scenario: str | None, sim_url: str | None = None, reset: bool = False) -> None:
    args = [sys.executable, "-u", str(ROOT / "mock" / "server.py"), "--save", str(SAVE_ACCOUNTS)]
    if reset:
        args.append("--reset")
    if scenario:
        args += ["--scenario", scenario]
    if sim_url:
        args += ["--sim-url", sim_url]
    pid = _spawn_detached(args, ROOT / "mock" / "stdout.log", ROOT / "mock" / "stderr.log")
    SERVER_PID.write_text(str(pid), encoding="ascii")
    deadline = time.time() + 5
    while time.time() < deadline and not _health():
        time.sleep(0.15)
    if not _health():
        raise SystemExit("mock game server did not come up; see mock/stdout.log and mock/stderr.log")


def launch_and_login(login: bool, wait_map: float = 7.5) -> int:
    out = subprocess.run([sys.executable, str(HERE / "launch_game.py")], capture_output=True, text=True, timeout=20)
    if out.returncode != 0:
        raise SystemExit(f"launch_game failed: {out.stderr}")
    # Patching right after launch catches the client's startup requests reliably,
    # while two passes keep the start-up wait short.
    patched = subprocess.run(
        [sys.executable, str(HERE / "patch_mem.py"), "--wait", "15", "--repeat", "2", "--interval", "0.5"],
        capture_output=True, text=True, timeout=60,
    )
    if patched.returncode != 0 or "game.nittolegends.com" not in patched.stdout:
        print(patched.stdout[-500:], patched.stderr[-500:])
        raise SystemExit("patch_mem failed")
    deadline = time.time() + 20
    hwnd = 0
    while time.time() < deadline:
        try:
            hwnd = gamebot.find_window()
            break
        except SystemExit:
            time.sleep(0.25)
    if not hwnd:
        raise SystemExit("game window did not appear")
    gw = gamebot.GameWindow(hwnd)
    if not login:
        return gw.pid
    # The login UI needs a few seconds after the window appears before it takes input.
    time.sleep(3.5)
    log_path = ROOT / "mock" / "stdout.log"
    start_size = log_path.stat().st_size if log_path.exists() else 0
    for attempt in range(2):
        # Login field positions inside the 800x600 client area (dev space).
        # fg=True: posted (background) clicks did not reach the Flash fields.
        gw.click(*gw.from_client(637, 262), fg=True)
        time.sleep(0.25)
        gw.type_text("Tester", clear=True)
        time.sleep(0.15)
        gw.click(*gw.from_client(637, 312), fg=True)
        time.sleep(0.25)
        gw.type_text("password", clear=True)
        time.sleep(0.15)
        gw.click(*gw.from_client(682, 355), fg=True)
        deadline = time.time() + 4.0
        while time.time() < deadline:
            time.sleep(0.25)
            try:
                tail = log_path.read_text(encoding="utf-8", errors="ignore")[start_size:]
            except OSError:
                tail = ""
            if "action= login" in tail:
                break
        if "action= login" in tail:
            break
        print(f"login attempt {attempt + 1} did not reach the server; retrying ...")
    else:
        raise SystemExit("login did not reach the mock server; see mock/stdout.log")
    time.sleep(wait_map)
    out_png = ROOT / "work" / "captures" / "devrun_map.png"
    gw.shot(out_png, client_only=True)
    return gw.pid


def cmd_start(args: argparse.Namespace) -> None:
    scenario = None
    if args.scenario:
        scenario = args.scenario
        p = Path(scenario)
        if not p.is_absolute() and (ROOT / p).exists():
            scenario = str(ROOT / p)
    reset = bool(scenario)
    save_existed = SAVE_ACCOUNTS.exists() or SAVE_SIM.exists()
    print("stopping old game/server ...")
    stop_all()
    sim_port = int(getattr(args, "sim_port", SIM_PORT) or SIM_PORT)
    sim_url = f"http://127.0.0.1:{sim_port}"
    if reset:
        print(f"resetting save slot from scenario {scenario} ...")
    elif getattr(args, "fresh_bots", False):
        print(f"starting a fresh rookie bot roster (human accounts kept) in {SAVE_DIR} ...")
    elif save_existed:
        print(f"resuming saved game from {SAVE_DIR} ...")
    else:
        print(f"starting a fresh game (Tester at Toreno, $0, random starter car) in {SAVE_DIR} ...")
    print(f"starting player simulation server on 127.0.0.1:{sim_port} ...")
    start_sim_server(sim_port, reset=reset)
    _start_dashboard_quietly(DASHBOARD_PORT, sim_port)
    _start_world_quietly(WORLD_PORT, sim_port)
    print("starting mock game server" + (f" with scenario {scenario}" if scenario else "") + f" (sim {sim_url}) ...")
    start_server(scenario, sim_url, reset=reset)
    print("launching dev client + patching hostnames + logging in ...")
    pid = launch_and_login(not args.no_login)
    print(f"game pid {pid}; map screenshot work/captures/devrun_map.png")
    devctl.print_state(devctl.request("GET", "/state"))


def cmd_reset(args: argparse.Namespace) -> None:
    print("stopping old game/server ...")
    stop_all()
    shutil.rmtree(SAVE_DIR, ignore_errors=True)
    sim_port = int(getattr(args, "sim_port", SIM_PORT) or SIM_PORT)
    sim_url = f"http://127.0.0.1:{sim_port}"
    print(f"save slot cleared ({SAVE_DIR}); starting a fresh game (Tester at Toreno, $0, random starter car) ...")
    start_sim_server(sim_port, reset=True)
    _start_dashboard_quietly(DASHBOARD_PORT, sim_port)
    _start_world_quietly(WORLD_PORT, sim_port)
    start_server(None, sim_url, reset=True)
    print("launching dev client + patching hostnames + logging in ...")
    pid = launch_and_login(not args.no_login)
    print(f"game pid {pid}; map screenshot work/captures/devrun_map.png")
    devctl.print_state(devctl.request("GET", "/state"))


def archive_bot_save(label: str = "wipe") -> Path | None:
    """Copy the current bot save (playersim.json) to work/saves/archive before a bot wipe.

    Human accounts live in accounts.json and are never touched by a bot wipe.
    """
    if not SAVE_SIM.exists():
        return None
    archive = ROOT / "work" / "saves" / "archive"
    archive.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dest = archive / f"playersim_before_{label}_{stamp}.json"
    shutil.copy2(SAVE_SIM, dest)
    return dest


def cmd_fresh_bots(args: argparse.Namespace) -> None:
    """Wipe the simulated racers: archive the old bot save, write a new rookie roster, restart.

    All 39 bots are replaced by new rookies (sim/roster.py): $0 wallet, 0 SC, Toreno,
    one random starter car, and every bot opens in an Amateur tournament. The human
    account save (accounts.json) is kept, so Tester resumes unchanged.
    """
    seed = str(getattr(args, "seed", "") or "").strip() or ("rookies-" + time.strftime("%Y%m%d-%H%M%S"))
    print("stopping old game/server ...")
    stop_all()
    dest = archive_bot_save("fresh_bots")
    if dest is not None:
        print(f"archived old bot save to {dest}")
    roster.write_roster(seed=seed)
    summary = roster.rookie_summary(roster.generate_rookies(seed))
    print(f"new rookie roster (seed {seed}): {summary['racers']} bots, starter cars {summary['by_model']}, "
          f"styles {summary['by_style']}, wallets ${summary['wallet_total']}, SC {summary['sc_total']}")
    if SAVE_SIM.exists():
        SAVE_SIM.unlink()
    start_args = argparse.Namespace(scenario=None, no_login=bool(getattr(args, "no_login", False)),
                                    sim_port=int(getattr(args, "sim_port", SIM_PORT) or SIM_PORT), fresh_bots=True)
    cmd_start(start_args)


def cmd_run(args: argparse.Namespace) -> None:
    script = Path(args.script)
    if not script.is_absolute() and not script.exists():
        script = (ROOT / script).resolve()
    if not script.exists():
        raise SystemExit(f"script not found: {args.script}")
    gw = gamebot.GameWindow(gamebot.find_window())
    gamebot.run_script(gw, script.read_text(encoding="utf-8").splitlines(), default_fg=not args.bg)


def cmd_dashboard(args: argparse.Namespace) -> None:
    port = int(getattr(args, "port", DASHBOARD_PORT) or DASHBOARD_PORT)
    if not _dashboard_health(port):
        start_dashboard_server(port, SIM_PORT)
    url = f"http://127.0.0.1:{port}/"
    live = _sim_health(SIM_PORT, 0.4)
    print(f"simulated-players dashboard: {url} ({'live simulator data' if live else 'simulator off: showing the last saved snapshot'})")
    if not getattr(args, "no_open", False):
        try:
            webbrowser.open(url)
        except Exception as exc:
            print(f"could not open the browser automatically: {exc}")


def cmd_world(args: argparse.Namespace) -> None:
    port = int(getattr(args, "port", WORLD_PORT) or WORLD_PORT)
    if not _world_health(port):
        start_world_server(port, SIM_PORT)
    url = f"http://127.0.0.1:{port}/"
    live = _sim_health(SIM_PORT, 0.4)
    print(f"simulated world: {url} ({'live simulator data' if live else 'simulator off: showing the last saved world'})")
    if not getattr(args, "no_open", False):
        try:
            webbrowser.open(url)
        except Exception as exc:
            print(f"could not open the browser automatically: {exc}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Dev cycle helper for Nitto 1320 Legends")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_start = sub.add_parser("start", help="start the stack; resumes the save slot, or starts a fresh player")
    p_start.add_argument("--scenario", default=None,
                         help="state JSON, e.g. work/scenarios/diamond.json; resets and replaces the save slot")
    p_start.add_argument("--no-login", action="store_true")
    p_start.add_argument("--sim-port", type=int, default=SIM_PORT,
                         help=f"localhost port for the separate player simulation server (default {SIM_PORT})")
    p_reset = sub.add_parser("reset-save", aliases=["reset"], help="wipe the save slot and start a fresh game")
    p_reset.add_argument("--no-login", action="store_true")
    p_reset.add_argument("--sim-port", type=int, default=SIM_PORT,
                         help=f"localhost port for the separate player simulation server (default {SIM_PORT})")
    p_bots = sub.add_parser("fresh-bots", aliases=["new-bots", "wipe-bots"],
                            help="wipe all 39 simulated bots, add new $0 rookies with random starter cars, keep accounts")
    p_bots.add_argument("--seed", default="", help="roster seed for car/colour/skill picks (default: a new timestamp seed)")
    p_bots.add_argument("--no-login", action="store_true")
    p_bots.add_argument("--sim-port", type=int, default=SIM_PORT,
                        help=f"localhost port for the separate player simulation server (default {SIM_PORT})")
    p_run = sub.add_parser("run")
    p_run.add_argument("script")
    p_run.add_argument("--bg", action="store_true", help="try background messages (experimental)")
    p_dash = sub.add_parser("dashboard", help="start the standalone simulated-players web dashboard and open it")
    p_dash.add_argument("--port", type=int, default=DASHBOARD_PORT, help=f"dashboard port (default {DASHBOARD_PORT})")
    p_dash.add_argument("--no-open", action="store_true", help="do not open the browser")
    p_world = sub.add_parser("world", help="start the simulated World page (map, residents, crews, feed) and open it")
    p_world.add_argument("--port", type=int, default=WORLD_PORT, help=f"world page port (default {WORLD_PORT})")
    p_world.add_argument("--no-open", action="store_true", help="do not open the browser")
    sub.add_parser("stop")
    sub.add_parser("state")
    args = ap.parse_args(argv)
    if args.cmd == "start":
        cmd_start(args)
    elif args.cmd in ("reset-save", "reset"):
        cmd_reset(args)
    elif args.cmd in ("fresh-bots", "new-bots", "wipe-bots"):
        cmd_fresh_bots(args)
    elif args.cmd == "run":
        cmd_run(args)
    elif args.cmd == "dashboard":
        cmd_dashboard(args)
    elif args.cmd == "world":
        cmd_world(args)
    elif args.cmd == "stop":
        stop_all()
        print("stopped")
    elif args.cmd == "state":
        devctl.print_state(devctl.request("GET", "/state"))


if __name__ == "__main__":
    main()
