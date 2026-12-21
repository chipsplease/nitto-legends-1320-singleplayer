"""Rivals Strip lobby + challenge protocol for the mock game socket.

The game mock stays the protocol/proxy side: this module tracks the live room, turns
simulated-player records from the separate player-simulation server into the Lingo
socket messages and XML the Flash client expects, relays challenges/wagers, and lets
the player-sim server score the race. Real-account money/cars stay in GameState.

All simulated players and their races are mock placeholders.
"""
from __future__ import annotations

import copy
import math
import random
import sys
import threading
import time
import urllib.parse
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Callable

_SIM_DIR = Path(__file__).resolve().parent.parent / "sim"
if str(_SIM_DIR) not in sys.path:
    sys.path.insert(0, str(_SIM_DIR))
import streetcred  # noqa: E402


def _attr(value: Any) -> str:
    return (str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _short_num(value: Any, places: int = 2) -> str:
    """Compact decimal string for client XML attributes (no trailing zeros)."""
    text = f"{float(value):.{int(places)}f}".rstrip("0").rstrip(".")
    return text or "0"


def rivals_light_plan(mode: str, human_dial: float, bot_dial: float) -> dict[str, Any]:
    """Compute UR (player lane) / OR (opponent lane) tree delays for a Rivals race.

    The client starts a zero-delay lane's amber3/timeGreen at 1.5 s and its green lamp at
    2.0 s after the light message. A non-zero `td` collapses amber1..3 at +0.5 s and sets
    timeGreen = td ms, so to delay a lane by delta seconds we send td = 1500 + delta*1000.
    In a bracket race the slower (higher-dial) car must leave first, so the other lane is
    delayed by abs(human_dial - bot_dial).
    """
    if str(mode) == "bracket":
        diff = float(human_dial) - float(bot_dial)
    else:
        diff = 0.0
    delta_ms = int(round(abs(diff) * 1000.0))
    human_td = 1500 + delta_ms if diff < 0 else 0   # bot has the higher dial -> bot leaves first
    bot_td = 1500 + delta_ms if diff > 0 else 0     # human has the higher dial -> human leaves first
    return {
        "human_td": human_td,
        "bot_td": bot_td,
        "human_timegreen_s": (human_td if human_td > 0 else 1500) / 1000.0,
        "bot_timegreen_s": (bot_td if bot_td > 0 else 1500) / 1000.0,
    }


STAGED_D = -1.8
# User-facing staging window: the player gets 30 seconds from when the race view is up.
# The client's RaceTreeLights.init shows/enforces `timeToStage - elapsed - 2`, so the RO
# reply carries `30 + 2 + expected race-view load time`. (RRA's t="30" is the separate
# challenge-dialog response window; do not confuse the two.)
STAGING_SECONDS = 30
RO_LEAD_SECONDS = 2
RO_COUNTDOWN_T = STAGING_SECONDS + RO_LEAD_SECONDS   # t with zero view-load time
# Live bot-vs-bot races (Milestone 18): the watching human's client is taken through
# the normal Rivals race-announce intro into its two-car spectator racePlay view.
BOT_RACE_POLL_SECONDS = 0.6
BOT_RACE_ROSTER_POLL_SECONDS = 1.5
BOT_RACE_QUEUE_POLL_SECONDS = 1.2    # refresh the upcoming-races queue preview
BOT_RACE_UPCOMING_LIMIT = 4          # races shown in the left "Next Match" queue
BOT_RACE_FRESH_SECONDS = 5.0        # only show a freshly settled race, never a backlog
BOT_RACE_HOLD_LEASE_S = 20.0        # sim pauses its bot-race clock this long per lease
BOT_RACE_HOLD_RENEW_S = 2.0         # watcher renews the lease this often while busy
BOT_RACE_RRA_DELAY_S = 1.8          # let the client's gettworacerscars lookup finish
BOT_RACE_INTRO_WAIT_S = 11.5        # raceAnnounce intro until racePlay attaches (tuned live)
BOT_RACE_PLAYBACK_LEAD_S = 4.0      # Race.startSpectatorController(0) waits 4 s from first I
BOT_RACE_R3_DELAY_S = 3.4           # first I -> R3; 0.5 s engine amber lead + 0.1 s safety
BOT_RACE_RESULT_MARGIN_S = 0.8      # wait past both cars crossing the line before RW
BOT_RACE_RETURN_HOLD_S = 12.0       # let result overlay / finish screen play before next race
# Milestone 32: always-on in-game Rivals race director. Unspectated races run as
# real-timed room-1 sessions (no client needed) and are kept in the game's race
# log + room results backlog. Spectated races keep the stock visual sequence.
BOT_RACE_DIRECTOR_POLL_S = 0.4
BOT_RACE_DIRECTOR_HOLD_TOKEN = "rivals-director"
BOT_RACE_UNSPECTATED_MARGIN_S = 0.3   # result margin after both cars cross, no client UI wait
# Bot lobby chat role classes. The role colours come from mock/gameStyles.css:
# player = black, member = green, admin = red (also used for the user-list colour .e0/.e1/.e2).
CHAT_CLASS_BY_ROLE = {"player": 5, "member": 6, "admin": 7}
CHAT_TEXT_COLOR = {"player": "#000000", "member": "#008000", "admin": "#C00000"}
MEMBER_STATUS_BY_ROLE = {"player": 0, "member": 1, "admin": 2}
# Live logs on this machine show the Rivals race view (racePlay + rc.swf) takes ~11 s from
# the RO reply to the first engine position report (S) from the client. The actual load is
# measured for each race and fed into the next RO's t so the full 30 s window is displayed
# once the view is actually visible.
RO_LOAD_ESTIMATE_S = 11.0
RO_LOAD_FALLBACK_S = 30.0   # backstop if a client never sends an S sample
# Opponent pre-stage/stage creep profile: (seconds after RO reply, feet from the start line).
# Client thresholds in raceRIVIntOpponentCB: pre lamp at -3 < d < 0, staged lamp at -2 < d < 1.
STAGING_CLIMB: list[tuple[float, float]] = [
    (0.55, -13.0),     # parked at the back of its lane
    (1.9, -3.3),       # rolls up towards the beams
    (2.6, -2.5),       # nose in, pre-stage lamp on
    (3.8, -2.25),      # pauses briefly in pre-stage
    (4.5, STAGED_D),   # eases in and settles with the staged lamp on
]


def creep_distance(t: float, climb: list[tuple[float, float]] | None = None) -> float:
    """Opponent distance at `t` seconds after the RO reply, easing between climb keyframes."""
    pts = climb or STAGING_CLIMB
    if t <= pts[0][0]:
        return float(pts[0][1])
    for (t0, d0), (t1, d1) in zip(pts, pts[1:]):
        if t <= t1:
            u = (t - t0) / (t1 - t0)
            s = u * u * (3.0 - 2.0 * u)
            return float(d0 + (d1 - d0) * s)
    return float(pts[-1][1])


def _normalise_role(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in ("admin", "administrator", "mod", "moderator", "system"):
        return "admin"
    if text in ("member", "vip", "subscriber"):
        return "member"
    return "player"


def player_chat_role(player: dict[str, Any] | None) -> str:
    """Mock role for a simulated player (all current bots are regular players)."""
    if not isinstance(player, dict):
        return "player"
    if player.get("admin") is True:
        return "admin"
    role = _normalise_role(player.get("role"))
    if role != "player" or str(player.get("role") or "").strip():
        return role
    if player.get("member") is True:
        return "member"
    return "player"


def state_chat_role(state: Any) -> str:
    """Mock role for a human account state (regular account unless flagged)."""
    if state is None:
        return "player"
    if bool(getattr(state, "admin", False)):
        return "admin"
    role = _normalise_role(getattr(state, "role", ""))
    if role != "player" or str(getattr(state, "role", "") or "").strip():
        return role
    if bool(getattr(state, "member", False)):
        return "member"
    return "player"


class RivalsService:
    """Rooms shared by all socket sessions in this mock process."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.rooms: dict[int, dict[str, Any]] = {
            1: {"id": 1, "name": "Rivals Strip", "rt": 5, "cy": 20, "sm": 1, "clients": []},
        }
        self.next_room = 2
        self.next_race = 100001
        # Milestone 32: always-on in-game PvP race host (Rivals Strip room 1).
        # Every bot-vs-bot race the player-sim settles is hosted here as an
        # in-game race, whether or not a human client is in the room/spectating.
        self.director: "RivalsRaceDirector | None" = None
        self.race_log: list[dict[str, Any]] = []
        self.room_results: list[str] = []

    def attach_director(self, sim_getter: Callable[[], Any], log_fn: Callable[..., None] | None = None) -> "RivalsRaceDirector":
        """Attach (and start) the always-on bot PvP race director."""
        with self.lock:
            old = self.director
            if old is not None:
                old.stop()
            director = RivalsRaceDirector(self, sim_getter, log_fn)
            self.director = director
        director.start()
        return director

    def director_active(self) -> bool:
        d = self.director
        return bool(d is not None and d.is_running())

    def record_bot_race(self, rec: dict[str, Any], line: str) -> None:
        """Store a finished in-game bot PvP race and its room result line."""
        with self.lock:
            self.race_log.append(copy.deepcopy(rec))
            if len(self.race_log) > 200:
                del self.race_log[:-200]
            self.room_results.append(str(line))
            if len(self.room_results) > 6:
                del self.room_results[:-6]

    def race_log_snapshot(self) -> list[dict[str, Any]]:
        with self.lock:
            return copy.deepcopy(self.race_log)

    def room_results_snapshot(self) -> list[str]:
        with self.lock:
            return list(self.room_results)

    def room(self, cid: int) -> dict[str, Any] | None:
        with self.lock:
            return self.rooms.get(int(cid))

    def default_room(self) -> dict[str, Any]:
        with self.lock:
            return self.rooms[1]

    def add_client(self, room: dict[str, Any], client: "RivalsClient") -> None:
        with self.lock:
            if client not in room["clients"]:
                room["clients"].append(client)

    def remove_client(self, room: dict[str, Any], client: "RivalsClient") -> None:
        with self.lock:
            if client in room["clients"]:
                room["clients"].remove(client)

    def create_room(self, name: str, rt: int = 5) -> dict[str, Any]:
        with self.lock:
            rid = self.next_room
            self.next_room += 1
            room = {"id": rid, "name": name.strip()[:40] or f"Rivals Strip {rid}", "rt": int(rt or 5),
                    "cy": 20, "sm": 0, "clients": []}
            self.rooms[rid] = room
            return room

    def next_guid(self) -> str:
        with self.lock:
            self.next_race += 1
            return str(self.next_race)

    def room_clients(self, room: dict[str, Any]) -> list["RivalsClient"]:
        with self.lock:
            return [c for c in room["clients"] if not c.closed]

    def rooms_snapshot(self) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.rooms.values()]


class RivalsRaceDirector:
    """Always-on host for in-game PvP races in Rivals Strip room 1 (Milestone 32).

    Every bot-vs-bot race that settles in the player-sim is hosted here as an
    in-game Rivals Strip race, whether or not any human client is in the room or
    spectating:

    * spectated: at least one watching client is sitting in room 1 -> the stock
      spectator sequence (RRA -> RO -> I x2 -> R3 -> RW) is sent to those clients
      and the sim's next-race clock is held while the race is shown;
    * unspectated: no client in room 1 -> the race still runs in room 1 for its
      real race duration (lights + ET/playback time, shorter than the 30-60 s gap,
      so the sim cadence is untouched and no hold lease is needed), and its result
      is stored in the game-side Rivals race log and room result backlog.

    The race result and the wallet/SC changes were already settled by the sim at
    the moment the race event is created; this director owns the in-game race
    session and records it, independent of any single socket session.
    """

    def __init__(self, service: RivalsService, sim_getter: Callable[[], Any] | None,
                 log: Callable[..., None] | None = None) -> None:
        self.service = service
        self._sim_getter = sim_getter
        self.log = log or (lambda *parts: None)
        self.lock = threading.RLock()
        self.queue: deque[dict[str, Any]] = deque()
        self.last_seq: int | None = None
        self.current: dict[str, Any] | None = None
        self.spectating = False
        self.hosted = 0
        self.hold_token = BOT_RACE_DIRECTOR_HOLD_TOKEN
        self._hold_live = False
        self.stop_event: threading.Event | None = None
        self.thread: threading.Thread | None = None
        # Milestone 33: the race session currently hosted in room 1. While it is
        # accepting, a watching client that enters room 1 gets a catch-up playback
        # of this race (from the start) instead of waiting for the next race.
        self.session: dict[str, Any] | None = None

    # --- lifecycle ----------------------------------------------------------
    def is_running(self) -> bool:
        th = self.thread
        return bool(th is not None and th.is_alive())

    def is_spectating(self) -> bool:
        with self.lock:
            return bool(self.spectating)

    def start(self) -> None:
        if self.is_running():
            return
        stop = threading.Event()
        self.stop_event = stop
        th = threading.Thread(target=self._run, args=(stop,), daemon=True, name="rivals-director")
        self.thread = th
        th.start()

    def stop(self) -> None:
        ev = self.stop_event
        self.stop_event = None
        self.thread = None
        if ev is not None:
            ev.set()
        self._release_hold(self._sim())

    def summary(self) -> dict[str, Any]:
        with self.lock:
            sess = self.session
            return {"running": self.is_running(), "last_seq": self.last_seq, "hosted": self.hosted,
                    "queued": len(self.queue), "current": copy.deepcopy(self.current),
                    "spectating": bool(self.spectating),
                    "accepting_joiners": bool(sess is not None and sess.get("accepting")),
                    "mid_race_joiners": int(sess.get("joiner_count", 0)) if sess else 0,
                    "race_log_entries": len(self.service.race_log_snapshot()),
                    "room_results": self.service.room_results_snapshot()}

    def _sim(self) -> Any:
        try:
            return self._sim_getter() if callable(self._sim_getter) else None
        except Exception:
            return None

    # --- hold lease helpers -------------------------------------------------
    def _lease_hold(self, sim: Any, seconds: float | None = None) -> bool:
        setter = getattr(sim, "hold_bot_races", None) if sim is not None else None
        if setter is None:
            return False
        secs = float(BOT_RACE_HOLD_LEASE_S if seconds is None else seconds)
        try:
            setter(self.hold_token, secs)
            self._hold_live = secs > 0
            return True
        except Exception:
            return False

    def _release_hold(self, sim: Any) -> None:
        if not self._hold_live:
            return
        setter = getattr(sim, "hold_bot_races", None) if sim is not None else None
        self._hold_live = False
        if setter is not None:
            try:
                setter(self.hold_token, 0.0)
            except Exception:
                pass

    def _wait(self, stop: threading.Event, seconds: float, sim: Any = None, hold: bool = False) -> None:
        end = time.monotonic() + max(0.0, float(seconds))
        while not stop.is_set():
            remaining = end - time.monotonic()
            if remaining <= 0:
                break
            if hold and sim is not None:
                self._lease_hold(sim)
            stop.wait(min(remaining, 0.25))

    def _session_wait(self, stop: threading.Event, seconds: float, session: dict[str, Any] | None,
                      sim: Any = None, hold: bool = False) -> None:
        """Wait while also taking in watching clients that join the live race (M33)."""
        end = time.monotonic() + max(0.0, float(seconds))
        while not stop.is_set():
            if session is not None and session.get("accepting"):
                self._service_joiners(session)
            with self.lock:
                spectated_now = bool(session and session.get("viewers"))
            if sim is not None and (hold or spectated_now):
                self._lease_hold(sim)
            remaining = end - time.monotonic()
            if remaining <= 0:
                break
            stop.wait(min(remaining, 0.05))

    def _service_joiners(self, session: dict[str, Any]) -> None:
        """Attach watching clients that entered room 1 while this race is still live."""
        stop = session.get("stop")
        if stop is None or stop.is_set():
            return
        with self.lock:
            if self.session is not session or not session.get("accepting"):
                return
            room_clients = self._room1_clients()
            live_watchers = [c for c in room_clients if self._watcher_ok(c)]
            live_set = set(live_watchers)
            # A client that left and came back may watch the live race again.
            session["served"] = {c for c in session["served"] if c in live_set}
            fresh = [c for c in live_watchers if c not in session["served"]]
            rec = session["rec"]
            for client in fresh:
                session["served"].add(client)
                session["viewers"].add(client)
                session["joiner_count"] = int(session.get("joiner_count", 0)) + 1
                rec["spectated"] = True
                rec["viewers"] = len(session["viewers"])
                rec["joined_mid_race"] = True
                self.spectating = True
                name = str(getattr(client.state, "username", "viewer"))
                elapsed = max(0.0, time.monotonic() - session["started_m"])
                self.log("RIVALS host race #%d mid-race join: %s entered room 1 at +%.1f s -> showing the current race in game"
                         % (session["seq"], name, elapsed))
                entry = {"client": client, "name": name, "rw_sent": False, "thread": None}
                th = threading.Thread(target=self._run_joiner, args=(session, client, entry),
                                      daemon=True,
                                      name="rivals-joiner-%d-%s" % (session["seq"], name))
                entry["thread"] = th
                session["joiners"].append(entry)
                th.start()

    def _close_join_window_if_results_done(self, session: dict[str, Any]) -> None:
        """Close a live race to new joiners as soon as every attached viewer has RW."""
        with self.lock:
            if not session.get("accepting"):
                return
            waiting = any(
                (j.get("thread") is not None and j["thread"].is_alive() and not j.get("rw_sent"))
                for j in session["joiners"])
            if not waiting:
                session["accepting"] = False

    def _finish_session(self, session: dict[str, Any], stop: threading.Event, sim: Any) -> None:
        """End the race after its base show and every catch-up viewer's playback.

        The race keeps accepting late joiners while a catch-up viewer is still
        waiting for the race to start/finish. Once every attached viewer has been
        sent the result (RW), the race closes to new joiners and waits for their
        normal post-result hold before it is recorded and the next race can start.
        """
        while not stop.is_set():
            if session.get("accepting"):
                self._service_joiners(session)
            with self.lock:
                waiting_for_result = any(
                    (j.get("thread") is not None and j["thread"].is_alive() and not j.get("rw_sent"))
                    for j in session["joiners"])
                if not waiting_for_result:
                    session["accepting"] = False
                    break
            self._lease_hold(sim)
            stop.wait(0.05)
        with self.lock:
            session["accepting"] = False
            threads = [j["thread"] for j in session["joiners"]
                       if j.get("thread") is not None and j["thread"].is_alive()]
        for th in threads:
            while th.is_alive() and not stop.is_set():
                self._lease_hold(sim)
                th.join(0.05)

    # --- sim event polling --------------------------------------------------
    def poll_once(self) -> list[dict[str, Any]]:
        """Baseline once, then queue every newly settled sim bot race in order."""
        sim = self._sim()
        poller = getattr(sim, "bot_race", None) if sim is not None else None
        if poller is None:
            return []
        if self.last_seq is None:
            try:
                base = poller(None)
            except Exception:
                return []
            if isinstance(base, dict):
                self.last_seq = int(base.get("seq", 0) or 0)
                self.log("RIVALS director attached at seq", self.last_seq)
            return []
        try:
            resp = poller(int(self.last_seq))
        except Exception:
            return []
        if not isinstance(resp, dict):
            return []
        seq_now = int(resp.get("seq", self.last_seq) or 0)
        events = resp.get("events")
        if not isinstance(events, list):
            ev = resp.get("event")
            events = [ev] if isinstance(ev, dict) else []
        added: list[dict[str, Any]] = []
        for ev in events:
            if not isinstance(ev, dict):
                continue
            eseq = int(ev.get("seq", 0) or 0)
            if eseq <= int(self.last_seq or 0):
                continue
            self.last_seq = eseq
            added.append(ev)
        if added:
            with self.lock:
                for ev in added:
                    self.queue.append(ev)
        if seq_now > int(self.last_seq or 0):
            self.last_seq = seq_now
        return added

    # --- room helpers -------------------------------------------------------
    def _room1_clients(self) -> list["RivalsClient"]:
        room = self.service.room(1)
        return self.service.room_clients(room) if room else []

    @staticmethod
    def _watcher_ok(c: "RivalsClient") -> bool:
        """A bound, watching client whose Rivals room is open (GR sent) in room 1."""
        return bool(c.watch_bot_races and not c.closed and c.room_id == 1 and c.state is not None
                    and getattr(c, "room_ready", False) and not c.bot_display_active())

    def _spectators(self) -> list["RivalsClient"]:
        return [c for c in self._room1_clients() if self._watcher_ok(c)]

    def on_client_ready(self, client: "RivalsClient") -> None:
        """Called when a client's Rivals room is ready (GR); lets it join a live race."""
        with self.lock:
            sess = self.session
            accepting = bool(sess is not None and sess.get("accepting") and self._watcher_ok(client))
        if accepting and sess is not None:
            self._service_joiners(sess)

    def _run(self, stop: threading.Event) -> None:
        try:
            self.poll_once()  # baseline: only races settled after the director attaches
            while not stop.is_set():
                self.poll_once()
                sim = self._sim()
                clients = self._room1_clients()
                pending = any(c._human_race_pending() for c in clients)
                with self.lock:
                    has_q = bool(self.queue)
                if has_q and pending and sim is not None:
                    # A settled race is waiting for a human challenge/race: hold the
                    # sim clock so no second race settles behind it (the waiting
                    # client's own watcher also holds while its human race runs).
                    self._lease_hold(sim)
                elif not self.spectating and self._hold_live and not (has_q and pending):
                    self._release_hold(sim)
                if not stop.is_set() and has_q and not pending:
                    with self.lock:
                        ev = self.queue.popleft() if self.queue else None
                    if ev is not None:
                        try:
                            self.host_race(ev, stop)
                        except Exception as exc:
                            self.log("RIVALS host race error:", repr(exc))
                stop.wait(BOT_RACE_DIRECTOR_POLL_S)
        finally:
            self._release_hold(self._sim())

    # --- hosting one race ---------------------------------------------------
    @staticmethod
    def _side(r: dict[str, Any]) -> dict[str, Any]:
        return {"id": int(r.get("id", 0) or 0), "name": str(r.get("name") or ""),
                "car_id": int(r.get("car_id", 0) or 0), "model_name": str(r.get("model_name") or ""),
                "rt": float(r.get("rt", 0.0) or 0.0), "et": float(r.get("et", 0.0) or 0.0),
                "ts": float(r.get("ts", 0.0) or 0.0),
                "sc_before": int(r.get("sc_before", 0) or 0),
                "sc_delta": int(r.get("sc_delta", 0) or 0),
                "wallet_delta": int(r.get("wallet_delta", 0) or 0)}

    @staticmethod
    def result_line(event: dict[str, Any]) -> str:
        """One-line room chat result for a finished in-game PvP race."""
        r1 = event.get("r1") or {}
        r2 = event.get("r2") or {}
        seq = int(event.get("seq", 0) or 0)
        wid = int(event.get("winner_id", 0) or 0)
        winner, loser = (r1, r2) if int(r1.get("id", 0) or 0) == wid else (r2, r1)
        bet = int(round(float(event.get("bet", event.get("stake", 0)) or 0)))
        total1 = float(r1.get("rt", 0.0) or 0.0) + float(r1.get("et", 0.0) or 0.0)
        total2 = float(r2.get("rt", 0.0) or 0.0) + float(r2.get("et", 0.0) or 0.0)
        return ("Race #%d: %s beat %s for $%d (%.3f s, RT %.3f vs %.3f, ET %.3f vs %.3f)."
                % (seq, winner.get("name", "?"), loser.get("name", "?"), bet, abs(total1 - total2),
                   float(r1.get("rt", 0.0) or 0.0), float(r2.get("rt", 0.0) or 0.0),
                   float(r1.get("et", 0.0) or 0.0), float(r2.get("et", 0.0) or 0.0)))

    @staticmethod
    def _rra_xml(r1: dict[str, Any], r2: dict[str, Any], bet: int) -> str:
        return (
            f'<race r1id="{int(r1["id"])}" r1cid="{int(r1["car_id"])}" '
            f'r2id="{int(r2["id"])}" r2cid="{int(r2["car_id"])}" '
            f'b1="-1" b2="-1" bt="{bet}" t="30" '
            f'sc1="{int(r1.get("sc_before", 0))}" sc2="{int(r2.get("sc_before", 0))}"/>'
        )

    @staticmethod
    def _rw_xml(event: dict[str, Any], r1: dict[str, Any], r2: dict[str, Any]) -> str:
        wid = int(event.get("winner_id", 0) or 0)
        return (
            f'<result wid="{wid}" r1id="{int(r1["id"])}" r2id="{int(r2["id"])}" '
            f'r1cid="{int(r1["car_id"])}" r2cid="{int(r2["car_id"])}" '
            f'rt1="{float(r1["rt"]):.3f}" rt2="{float(r2["rt"]):.3f}" '
            f'et1="{float(r1["et"]):.3f}" et2="{float(r2["et"]):.3f}" '
            f'ts1="{float(r1.get("ts", 0)):.2f}" ts2="{float(r2.get("ts", 0)):.2f}" '
            f'c1="{int(round(float(r1.get("sc_delta", 0))))}" '
            f'c2="{int(round(float(r2.get("sc_delta", 0))))}" '
            f'm1="{int(round(float(r1.get("wallet_delta", 0))))}" '
            f'm2="{int(round(float(r2.get("wallet_delta", 0))))}" h1="0" h2="0"/>'
        )

    def host_race(self, event: dict[str, Any], stop: threading.Event | None = None,
                  force_spectated: bool | None = None) -> dict[str, Any]:
        """Host one settled bot race in Rivals Strip room 1; returns its game race record."""
        if stop is None:
            stop = threading.Event()
        sim = self._sim()
        seq = int(event.get("seq", 0) or 0)
        r1 = event.get("r1") or {}
        r2 = event.get("r2") or {}
        if not r1 or not r2:
            raise ValueError("bot race event missing r1/r2")
        bet = int(round(float(event.get("bet", event.get("stake", 0)) or 0)))
        winner_id = int(event.get("winner_id", 0) or 0)
        winner, loser = (r1, r2) if int(r1.get("id", 0) or 0) == winner_id else (r2, r1)
        spectators = self._spectators()
        spectated = bool(spectators) if force_spectated is None else bool(force_spectated and spectators)
        started = time.time()
        rec: dict[str, Any] = {
            "seq": seq, "room_id": 1, "room": "Rivals Strip", "mode": str(event.get("mode") or "heads_up"),
            "status": "racing", "bet": bet, "stake": bet, "started_at": started, "finished_at": None,
            "duration_ms": int(event.get("duration_ms", 0) or 0),
            "winner_id": winner_id, "winner_name": str(winner.get("name") or ""),
            "loser_id": int(loser.get("id", 0) or 0), "loser_name": str(loser.get("name") or ""),
            "r1": self._side(r1), "r2": self._side(r2),
            "spectated": spectated, "viewers": len(spectators) if spectated else 0,
            "joined_mid_race": False,
            "actual_duration_s": None, "source": "player-sim bot race",
        }
        session: dict[str, Any] = {
            "seq": seq, "rec": rec, "event": event, "stop": stop, "sim": sim,
            "started_m": time.monotonic(), "accepting": True,
            "served": set(spectators), "viewers": set(spectators),
            "joiners": [], "joiner_count": 0,
        }
        with self.lock:
            self.current = rec
            self.spectating = spectated
            self.session = session
        try:
            if spectated:
                self._host_spectated(event, rec, spectators, sim, stop, session)
            else:
                self._host_unspectated(event, rec, stop, session, sim)
            self._finish_session(session, stop, sim)
        finally:
            with self.lock:
                session["accepting"] = False
                if self.session is session:
                    self.session = None
                self.spectating = False
            self._release_hold(sim)
        line = self.result_line(event)
        rec["status"] = "finished"
        rec["finished_at"] = time.time()
        rec["actual_duration_s"] = round(rec["finished_at"] - started, 3)
        with self.lock:
            viewers = len(session["viewers"])
            rec["spectated"] = viewers > 0
            rec["viewers"] = viewers
            rec["joined_mid_race"] = bool(session.get("joiner_count"))
        self.service.record_bot_race(rec, line)
        # Show the result line in room chat for anyone currently sitting in room 1
        # (unspectated race: someone may have walked in while it ran).
        for c in self._room1_clients():
            try:
                if not c.closed and c.room_id == 1 and c.state is not None:
                    c.send_gc("Rivals Strip", line, role="admin")
            except Exception:
                pass
        with self.lock:
            self.hosted += 1
            self.current = None
        return rec

    def _host_unspectated(self, event: dict[str, Any], rec: dict[str, Any], stop: threading.Event,
                          session: dict[str, Any], sim: Any) -> None:
        """Run a race session in room 1 with no spectator client attached yet."""
        seq = rec["seq"]
        race_s = max(0.05, float(event.get("duration_ms", 0) or 0) / 1000.0) + BOT_RACE_UNSPECTATED_MARGIN_S
        self.log("RIVALS host race #%d unspectated start: %s vs %s $%d (%.1f s in room 1)"
                 % (seq, rec["r1"]["name"], rec["r2"]["name"], rec["bet"], race_s))
        self._session_wait(stop, race_s, session, sim)
        with self.lock:
            joiners = int(session.get("joiner_count", 0))
            viewers = len(session["viewers"])
        if joiners:
            self.log("RIVALS host race #%d unspectated window ended after %.1f s; %d mid-race joiner(s) watching the current race"
                     % (seq, race_s, joiners))
        elif viewers:
            self.log("RIVALS host race #%d base window ended; viewer(s) still watching the current race"
                     % seq)
        else:
            self.log("RIVALS host race #%d unspectated finish: %s beat %s for $%d"
                     % (seq, rec["winner_name"], rec["loser_name"], rec["bet"]))

    def _host_spectated(self, event: dict[str, Any], rec: dict[str, Any],
                        spectators: list["RivalsClient"], sim: Any, stop: threading.Event,
                        session: dict[str, Any]) -> None:
        """Broadcast the stock spectator race sequence to watchers in room 1."""
        seq = rec["seq"]
        r1 = event["r1"]
        r2 = event["r2"]
        bet = rec["bet"]

        def live() -> list["RivalsClient"]:
            return [c for c in spectators
                    if not c.closed and c.room_id == 1 and c.state is not None
                    and getattr(c, "room_ready", False) and not c.bot_display_active()]

        def send_all(fields: list[tuple[str, Any]]) -> list["RivalsClient"]:
            cs = live()
            for c in cs:
                try:
                    c.send(fields)
                except Exception:
                    pass
            return cs

        def wait(seconds: float) -> bool:
            self._session_wait(stop, seconds, session, sim, hold=True)
            return bool(live()) and not stop.is_set()

        if sim is not None:
            self._lease_hold(sim)
        self.log("RIVALS host race #%d spectated start: %d viewer(s) in room 1" % (seq, len(live())))
        send_all([("ac", "RRA"), ("d", self._rra_xml(r1, r2, bet))])
        self.log("RIVALS host race #%d -> RRA %s vs %s heads-up $%d sc %d/%d"
                 % (seq, r1["name"], r2["name"], bet,
                    int(r1.get("sc_before", 0)), int(r2.get("sc_before", 0))))
        if not wait(BOT_RACE_RRA_DELAY_S):
            return
        ro_t = 0
        for c in live():
            ro_t = int(RO_COUNTDOWN_T + round(max(0.0, float(getattr(c, "ro_load_estimate", 0.0) or 0.0))))
            try:
                c.send([("ac", "RO"), ("t", ro_t)])
            except Exception:
                pass
        self.log("RIVALS host race #%d -> RO t=%s (intro wait %.1f s)" % (seq, ro_t or "-", BOT_RACE_INTRO_WAIT_S))
        if not wait(BOT_RACE_INTRO_WAIT_S):
            return
        trace = event.get("trace") or {}
        for lane, key in ((1, "r1"), (2, "r2")):
            arr = trace.get(key) or []
            if not arr:
                continue
            d_attr = ",".join(_short_num(v, 2) for v in arr)
            send_all([("ac", "I"), ("d", f'<i r="{lane}" t="0" d="{d_attr}"/>')])
        self.log("RIVALS host race #%d -> I traces r1 %d samples, r2 %d samples (t=0)"
                 % (seq, len(trace.get("r1") or []), len(trace.get("r2") or [])))
        if not wait(BOT_RACE_R3_DELAY_S):
            return
        send_all([("ac", "R3"), ("guid", f"bot-race-{seq}"), ("td", 0)])
        self.log("RIVALS host race #%d -> R3 lights td=0 (%.2f s after I)" % (seq, BOT_RACE_R3_DELAY_S))
        duration_s = float(event.get("duration_ms", 0) or 0) / 1000.0
        wait_after_r3 = (max(0.0, BOT_RACE_PLAYBACK_LEAD_S - BOT_RACE_R3_DELAY_S)
                         + duration_s + BOT_RACE_RESULT_MARGIN_S)
        if not wait(wait_after_r3):
            return
        wid = int(event.get("winner_id", 0) or 0)
        with self.lock:
            # The result is about to be shown: this race no longer takes new joiners.
            session["accepting"] = False
        send_all([("ac", "RW"), ("d", self._rw_xml(event, r1, r2))])
        self.log("RIVALS host race #%d -> RW winner %d | %s %.3f/%.3f vs %s %.3f/%.3f | sc %d/%d | money %d/%d"
                 % (seq, wid, r1["name"], float(r1["rt"]), float(r1["et"]),
                    r2["name"], float(r2["rt"]), float(r2["et"]),
                    int(round(float(r1.get("sc_delta", 0)))), int(round(float(r2.get("sc_delta", 0)))),
                    int(round(float(r1.get("wallet_delta", 0)))), int(round(float(r2.get("wallet_delta", 0))))))
        self._session_wait(stop, BOT_RACE_RETURN_HOLD_S, session, sim, hold=True)
        self.log("RIVALS host race #%d spectated finish" % seq)

    def _run_joiner(self, session: dict[str, Any], client: "RivalsClient", entry: dict[str, Any]) -> None:
        """Show the still-live current race to one client that joined mid-race (M33)."""
        stop = session["stop"]
        sim = session.get("sim")
        event = session["event"]
        rec = session["rec"]
        seq = int(session["seq"])
        name = str(entry["name"])
        r1 = event["r1"]
        r2 = event["r2"]
        bet = rec["bet"]

        def ok() -> bool:
            return (not stop.is_set() and not client.closed and client.room_id == 1
                    and client.state is not None and self.session is session)

        def hold_wait(seconds: float) -> bool:
            self._wait(stop, seconds, sim, hold=True)
            return ok()

        try:
            if not ok():
                return
            if sim is not None:
                self._lease_hold(sim)
            client.send([("ac", "RRA"), ("d", self._rra_xml(r1, r2, bet))])
            self.log("RIVALS host race #%d -> joiner %s RRA %s vs %s heads-up $%d (mid-race catch-up from start)"
                     % (seq, name, r1["name"], r2["name"], bet))
            if not hold_wait(BOT_RACE_RRA_DELAY_S):
                return
            ro_t = int(RO_COUNTDOWN_T + round(max(0.0, float(getattr(client, "ro_load_estimate", 0.0) or 0.0))))
            client.send([("ac", "RO"), ("t", ro_t)])
            self.log("RIVALS host race #%d -> joiner %s RO t=%d (intro wait %.1f s)"
                     % (seq, name, ro_t, BOT_RACE_INTRO_WAIT_S))
            if not hold_wait(BOT_RACE_INTRO_WAIT_S):
                return
            trace = event.get("trace") or {}
            for lane, key in ((1, "r1"), (2, "r2")):
                arr = trace.get(key) or []
                if not arr:
                    continue
                d_attr = ",".join(_short_num(v, 2) for v in arr)
                client.send([("ac", "I"), ("d", f'<i r="{lane}" t="0" d="{d_attr}"/>')])
            self.log("RIVALS host race #%d -> joiner %s I traces r1 %d samples, r2 %d samples (catch-up from start)"
                     % (seq, name, len(trace.get("r1") or []), len(trace.get("r2") or [])))
            if not hold_wait(BOT_RACE_R3_DELAY_S):
                return
            client.send([("ac", "R3"), ("guid", f"bot-race-{seq}"), ("td", 0)])
            self.log("RIVALS host race #%d -> joiner %s R3 lights td=0" % (seq, name))
            duration_s = float(event.get("duration_ms", 0) or 0) / 1000.0
            wait_after_r3 = (max(0.0, BOT_RACE_PLAYBACK_LEAD_S - BOT_RACE_R3_DELAY_S)
                             + duration_s + BOT_RACE_RESULT_MARGIN_S)
            if not hold_wait(wait_after_r3):
                return
            # Mark the result as delivered and close the join window before sending
            # RW, so a client arriving once the result goes out waits for the next race.
            with self.lock:
                entry["rw_sent"] = True
            self._close_join_window_if_results_done(session)
            client.send([("ac", "RW"), ("d", self._rw_xml(event, r1, r2))])
            wid = int(event.get("winner_id", 0) or 0)
            self.log("RIVALS host race #%d -> joiner %s RW winner %d | %s %.3f/%.3f vs %s %.3f/%.3f"
                     % (seq, name, wid, r1["name"], float(r1["rt"]), float(r1["et"]),
                        r2["name"], float(r2["rt"]), float(r2["et"])))
            self._wait(stop, BOT_RACE_RETURN_HOLD_S, sim, hold=True)
            self.log("RIVALS host race #%d joiner %s catch-up display done" % (seq, name))
        except Exception as exc:
            with self.lock:
                entry["rw_sent"] = True
            self._close_join_window_if_results_done(session)
            self.log("RIVALS host race #%d joiner %s error:" % (seq, name), repr(exc))


class RivalsClient:
    """Per-socket Rivals Strip state and message handling."""

    HANDLED = frozenset({
        "LRCR2", "CRC", "JRC", "LRC", "LRCU", "SRC", "GR", "RRQ", "RRS",
        "RO", "RR", "RIVRT", "RD", "RL", "S", "I",
        # Dormant Team Rivals panel (the simulator runs team races; the stock
        # panel lists eligible room teams, then gets a clear friendly message).
        "TRGT", "GTR", "TRPRQ", "TRRQ",
    })

    STAGING_CLIMB = STAGING_CLIMB

    def __init__(self, send_props: Callable[[list[tuple[str, Any]]], None], log: Callable[..., None],
                 service: RivalsService | None = None, watch_bot_races: bool = False) -> None:
        self._send_props = send_props
        self.log = log
        self.service = service or RivalsService()
        self.send_lock = threading.Lock()
        self.state: Any = None
        self.guid = ""
        self.room_id: int | None = None
        # True once the client's Rivals room is open and asks for the room state (GR).
        # The race director only sends race announcements to ready rooms, and uses this
        # to attach a client that enters while a race is live (Milestone 33).
        self.room_ready = False
        self.pending: dict[str, Any] | None = None
        self.timers: list[threading.Timer] = []
        self.threads: list[threading.Thread] = []
        self.closed = False
        self.ro_load_estimate = float(RO_LOAD_ESTIMATE_S)
        # Live lobby bot-race watcher/display (the real game socket enables this).
        self.watch_bot_races = bool(watch_bot_races)
        self.bot_last_seq: int | None = None
        self.bot_watch_stop: threading.Event | None = None
        self.bot_watch_thread: threading.Thread | None = None
        self.bot_display_stop: threading.Event | None = None
        self.bot_display_thread: threading.Thread | None = None
        self.bot_display_seq: int | None = None
        self.bot_lobby_roster: tuple[int, ...] | None = None
        # A settled race kept while the human finishes their own challenge/race: the
        # sim's bot-race clock is held meanwhile, so this stays the next race to show.
        self.bot_deferred_event: dict[str, Any] | None = None
        # Lease kept on the sim's bot-race clock while a display or human race needs
        # the room; renewed by the watcher loop and released when the room is free.
        self.bot_hold_token: str | None = None
        self.bot_hold_renew_at: float = 0.0
        self._bot_hold_client_id = uuid.uuid4().hex[:12]
        self._bot_hold_lock = threading.Lock()
        # Upcoming-races queue shown in the Rivals room ("Next Match" panel): nodes the
        # client currently has, in order, as {key, seq, uid1, car1, uid2, car2}.
        self.queue_ready = False
        self.queue_sent: list[dict[str, Any]] = []

    # --- live lobby bot-race watcher/display --------------------------------
    def bot_display_active(self) -> bool:
        th = self.bot_display_thread
        return bool(th is not None and th.is_alive())

    def bot_race_busy(self) -> bool:
        """True while a lobby bot race is being shown (client display or service director)."""
        if self.bot_display_active():
            return True
        d = self.service.director
        return bool(d is not None and d.is_spectating())

    def _stop_bot_watch(self) -> None:
        ev = self.bot_watch_stop
        self.bot_watch_stop = None
        self.bot_watch_thread = None
        self.bot_last_seq = None
        self.bot_lobby_roster = None
        self.bot_deferred_event = None
        self.queue_ready = False
        self.queue_sent = []
        if ev is not None:
            ev.set()
        # Release the sim's bot-race clock right away; the watcher's own cleanup also
        # releases it when the thread exits, and any missed release expires by lease.
        self._release_bot_hold()

    def _stop_bot_display(self) -> None:
        ev = self.bot_display_stop
        self.bot_display_stop = None
        self.bot_display_thread = None
        self.bot_display_seq = None
        if ev is not None:
            ev.set()

    def _stop_bot_activity(self) -> None:
        self._stop_bot_watch()
        self._stop_bot_display()

    def _ensure_bot_watch(self) -> None:
        """Start polling the player-sim for bot races while this client sits in room 1."""
        if not self.watch_bot_races or self.closed or self.room_id != 1 or self.state is None:
            return
        th = self.bot_watch_thread
        if th is not None and th.is_alive():
            return
        stop = threading.Event()
        self.bot_watch_stop = stop
        self.bot_last_seq = None
        self.bot_lobby_roster = None
        self.bot_deferred_event = None
        th = threading.Thread(target=self._bot_watch_loop, args=(stop,), daemon=True,
                              name="rivals-bot-watch")
        self.bot_watch_thread = th
        th.start()

    def _sim_hold(self, seconds: float) -> bool:
        """Renew (seconds > 0) or release this client's bot-race hold on the sim."""
        if self.state is None:
            return False
        sim = getattr(self.state, "sim", None)
        setter = getattr(sim, "hold_bot_races", None)
        if setter is None:
            return False
        token = self.bot_hold_token or ("rivals-" + self._bot_hold_client_id)
        with self._bot_hold_lock:
            try:
                setter(token, float(seconds))
            except Exception:
                return False
            if seconds > 0:
                self.bot_hold_token = token
            else:
                self.bot_hold_token = None
                self.bot_hold_renew_at = 0.0
            return True

    def _release_bot_hold(self) -> None:
        if self.bot_hold_token is not None:
            self._sim_hold(0.0)

    def _human_race_pending(self) -> bool:
        p = self.pending
        return bool(p is not None and not p.get("finished"))

    def _sync_bot_hold(self, now_m: float) -> None:
        """Hold the sim's bot-race clock while a display or a human race needs the room.

        One bot-race display (intro, race, 12 s winner hold) lasts about 45 s, longer
        than the 30-60 s gap between sim races. Without the hold the next race settles
        mid-display and would be dropped as stale, so wallets and SC would move for a
        race nobody saw. The hold is a short lease renewed while busy, so a crashed or
        disconnected viewer only delays the sim's bot races by at most one lease.
        """
        want = (self.bot_display_active() or self._human_race_pending()
                or self.bot_deferred_event is not None)
        if want:
            if self.bot_hold_token is None:
                if self._sim_hold(BOT_RACE_HOLD_LEASE_S):
                    self.bot_hold_renew_at = now_m + BOT_RACE_HOLD_RENEW_S
                    self.log("RIVALS bot-race hold -> on")
            elif now_m >= self.bot_hold_renew_at:
                if self._sim_hold(BOT_RACE_HOLD_LEASE_S):
                    self.bot_hold_renew_at = now_m + BOT_RACE_HOLD_RENEW_S
        elif self.bot_hold_token is not None:
            self._release_bot_hold()
            self.log("RIVALS bot-race hold -> off")

    def _bot_watch_loop(self, stop: threading.Event) -> None:
        roster_due = 0.0
        queue_due = 0.0
        try:
            while not stop.is_set() and not self.closed:
                try:
                    if self.room_id == 1 and self.state is not None:
                        sim = getattr(self.state, "sim", None)
                        if sim is not None:
                            now_m = time.monotonic()
                            self._sync_bot_hold(now_m)
                            if now_m >= roster_due:
                                roster_due = now_m + BOT_RACE_ROSTER_POLL_SECONDS
                                ids = tuple(int(p["id"]) for p in self.sim_players())
                                if self.bot_lobby_roster is None:
                                    self.bot_lobby_roster = ids
                                elif ids != self.bot_lobby_roster:
                                    old = list(self.bot_lobby_roster)
                                    self.bot_lobby_roster = ids
                                    self.log("RIVALS bot lobby roster ->", list(ids), "was", old)
                                    room = self.service.room(1)
                                    if room is not None and self.room_id == 1 and not self.closed:
                                        self.send_users(room)
                                    queue_due = 0.0  # roster swap invalidates queued pairings
                            # While a human race is pending, keep polling so a race that
                            # settled just before the hold is caught and deferred; once
                            # one is deferred, wait until the human race is over.
                            # Milestone 32: when the always-on service race director is
                            # attached, it hosts every bot race in room 1 itself (even
                            # with no spectator), so this client only refreshes roster +
                            # queue and never displays/polls bot races on its own.
                            if (not self.service.director_active()
                                    and not self.bot_display_active()
                                    and (self.bot_deferred_event is None or not self._human_race_pending())):
                                after = self.bot_last_seq
                                resp = sim.bot_race(after)
                                if isinstance(resp, dict):
                                    seq = int(resp.get("seq", after or 0) or 0)
                                    if after is None:
                                        self.bot_last_seq = seq
                                    else:
                                        ev = resp.get("event")
                                        if isinstance(ev, dict):
                                            outcome = self._maybe_show_bot_race(ev)
                                            if outcome == "deferred":
                                                # Retry the same event once the human race ends.
                                                self.bot_last_seq = int(after)
                                            else:
                                                self.bot_last_seq = max(int(after), seq,
                                                                        int(ev.get("seq", 0) or 0))
                                        else:
                                            # Nothing new: a previously deferred event is gone
                                            # (e.g. the sim restarted); forget it so the hold lifts.
                                            if not self._human_race_pending():
                                                self.bot_deferred_event = None
                                            self.bot_last_seq = max(int(after), seq)
                            if self.queue_ready and now_m >= queue_due:
                                queue_due = now_m + BOT_RACE_QUEUE_POLL_SECONDS
                                self._refresh_upcoming_queue()
                    else:
                        self.bot_lobby_roster = None
                except Exception:
                    pass
                stop.wait(BOT_RACE_POLL_SECONDS)
        finally:
            self._release_bot_hold()

    # --- upcoming-races queue (left "Next Match" panel) ---------------------
    @staticmethod
    def _queue_node(race: dict[str, Any]) -> dict[str, Any] | None:
        r1 = race.get("r1") if isinstance(race.get("r1"), dict) else {}
        r2 = race.get("r2") if isinstance(race.get("r2"), dict) else {}
        try:
            uid1, car1 = int(r1["id"]), int(r1["car_id"])
            uid2, car2 = int(r2["id"]), int(r2["car_id"])
            seq = int(race.get("seq", 0) or 0)
        except (KeyError, TypeError, ValueError):
            return None
        return {"key": f"{car1}_{car2}", "seq": seq, "uid1": uid1, "car1": car1,
                "uid2": uid2, "car2": car2}

    @staticmethod
    def _queue_node_xml(node: dict[str, Any]) -> str:
        return (f'<q id="{int(node["seq"])}" i="{int(node["uid1"])}" icid="{int(node["car1"])}" '
                f'ci="{int(node["uid2"])}" cicid="{int(node["car2"])}"/>')

    def _send_queue_add(self, node: dict[str, Any]) -> None:
        # RN expects a wrapper containing the new queue node as firstChild.firstChild.
        self.send([("ac", "RN"), ("d", "<queue>" + self._queue_node_xml(node) + "</queue>")])
        self.log("RIVALS queue + #%d %d/%d vs %d/%d"
                 % (node["seq"], node["uid1"], node["car1"], node["uid2"], node["car2"]))

    def _send_queue_remove(self, node: dict[str, Any]) -> None:
        # RLFT expects the node itself with icid/cicid as attributes of firstChild.
        self.send([("ac", "RLFT"), ("d", self._queue_node_xml(node))])
        self.log("RIVALS queue - #%d %d/%d vs %d/%d"
                 % (node["seq"], node["uid1"], node["car1"], node["uid2"], node["car2"]))

    def _refresh_upcoming_queue(self) -> None:
        """Sync the client's Next Match queue with the sim's upcoming bot races."""
        if not self.queue_ready or self.closed or self.room_id != 1 or self.state is None:
            return
        # While a human challenge/race is pending the queue panel is covered; keep the
        # last client state and refresh on the first poll after it finishes.
        if self.pending is not None and not self.pending.get("finished"):
            return
        sim = getattr(self.state, "sim", None)
        getter = getattr(sim, "upcoming_bot_races", None)
        if getter is None:
            return
        resp = getter(BOT_RACE_UPCOMING_LIMIT)
        if not isinstance(resp, dict):
            return
        desired: list[dict[str, Any]] = []
        seen: set[str] = set()
        queued_ids: set[int] = set()
        for race in resp.get("races") or []:
            node = self._queue_node(race) if isinstance(race, dict) else None
            if node is None or node["key"] in seen:
                continue
            # Each racer may be in only one pending race in the Next Match queue.
            if node["uid1"] == node["uid2"] or node["uid1"] in queued_ids or node["uid2"] in queued_ids:
                continue
            seen.add(node["key"])
            queued_ids.update((node["uid1"], node["uid2"]))
            desired.append(node)
        sent = list(self.queue_sent or [])
        sent_keys = [n["key"] for n in sent]
        desired_keys = [n["key"] for n in desired]
        if sent_keys == desired_keys:
            return
        # If the surviving nodes keep their order and new nodes only join at the tail,
        # remove dropped nodes and append the new ones (no need to rebuild everything).
        kept_sent = [n for n in sent if n["key"] in seen]
        kept_keys = [n["key"] for n in kept_sent]
        if desired_keys[:len(kept_keys)] == kept_keys:
            for node in sent:
                if node["key"] not in seen:
                    self._send_queue_remove(node)
            for node in desired:
                if node["key"] not in sent_keys:
                    self._send_queue_add(node)
        else:
            # An item must be inserted mid-queue (or the roster changed): the client can
            # only append/remove, so clear what is shown and re-add in the new order.
            for node in sent:
                self._send_queue_remove(node)
            for node in desired:
                self._send_queue_add(node)
        self.queue_sent = desired

    def _maybe_show_bot_race(self, event: dict[str, Any]) -> str:
        """Show a freshly settled bot race; returns "shown", "deferred" or "skipped"."""
        if self.closed or self.room_id != 1 or self.state is None or self.bot_display_active():
            return "skipped"
        try:
            seq = int(event.get("seq", 0))
            created = float(event.get("created_at", 0.0))
        except (TypeError, ValueError):
            return "skipped"
        if self._human_race_pending():
            # A human challenge/race has the room. Keep this race; the watcher holds
            # the sim's bot-race clock meanwhile, so it is shown right after the race.
            already = (isinstance(self.bot_deferred_event, dict)
                       and int(self.bot_deferred_event.get("seq", 0) or 0) == seq)
            if not already:
                self.log("RIVALS bot race #%d -> deferred until the human challenge/race finishes" % seq)
            self.bot_deferred_event = dict(event)
            return "deferred"
        deferred = self.bot_deferred_event
        keep = isinstance(deferred, dict) and int(deferred.get("seq", 0) or 0) == seq
        self.bot_deferred_event = None
        age = time.time() - created
        # A deferred race waited for the human race on purpose (the sim was held, so no
        # newer race can exist); everything else must still be fresh.
        if not keep and (age > BOT_RACE_FRESH_SECONDS or age < -BOT_RACE_FRESH_SECONDS):
            self.log("RIVALS bot race #%d -> skipped (stale %.1f s)" % (seq, age))
            return "skipped"
        if keep:
            self.log("RIVALS bot race #%d -> showing deferred race after the human race" % seq)
        self._start_bot_display(event)
        return "shown"

    def _start_bot_display(self, event: dict[str, Any]) -> None:
        stop = threading.Event()
        self.bot_display_stop = stop
        self.bot_display_seq = int(event.get("seq", 0) or 0)
        th = threading.Thread(target=self._run_bot_race_display, args=(event, stop), daemon=True,
                              name="rivals-bot-race-%s" % self.bot_display_seq)
        self.bot_display_thread = th
        th.start()

    def _bot_display_ok(self, stop: threading.Event) -> bool:
        return not stop.is_set() and not self.closed and self.room_id == 1 and self.state is not None

    def _run_bot_race_display(self, event: dict[str, Any], stop: threading.Event) -> None:
        """Display one bot-vs-bot race in this human's client using the spectator pathway."""
        seq = int(event.get("seq", 0) or 0)
        try:
            r1 = event["r1"]
            r2 = event["r2"]
            bet = int(round(float(event.get("bet", event.get("stake", 0)) or 0)))
            if not self._bot_display_ok(stop):
                return
            d_rra = (
                f'<race r1id="{int(r1["id"])}" r1cid="{int(r1["car_id"])}" '
                f'r2id="{int(r2["id"])}" r2cid="{int(r2["car_id"])}" '
                f'b1="-1" b2="-1" bt="{bet}" t="30" '
                f'sc1="{int(r1.get("sc_before", 0))}" sc2="{int(r2.get("sc_before", 0))}"/>'
            )
            self.send([("ac", "RRA"), ("d", d_rra)])
            self.log("RIVALS bot race #%d -> RRA %s vs %s heads-up $%d sc %d/%d"
                     % (seq, r1["name"], r2["name"], bet,
                        int(r1.get("sc_before", 0)), int(r2.get("sc_before", 0))))
            if stop.wait(BOT_RACE_RRA_DELAY_S) or not self._bot_display_ok(stop):
                return
            # RO makes the client's Rivals room play the race-announce intro and then
            # attach racePlay; neither bot matches the human, so racePlay enters its
            # built-in two-car spectator mode. The observed t is not used while watching.
            ro_t = int(RO_COUNTDOWN_T + round(max(0.0, float(self.ro_load_estimate))))
            self.send([("ac", "RO"), ("t", ro_t)])
            self.log("RIVALS bot race #%d -> RO t=%d (intro wait %.1f s)"
                     % (seq, ro_t, BOT_RACE_INTRO_WAIT_S))
            if stop.wait(BOT_RACE_INTRO_WAIT_S) or not self._bot_display_ok(stop):
                return
            trace = event.get("trace") or {}
            for lane, key in ((1, "r1"), (2, "r2")):
                arr = trace.get(key) or []
                if not arr:
                    continue
                d_attr = ",".join(_short_num(v, 2) for v in arr)
                self.send([("ac", "I"), ("d", f'<i r="{lane}" t="0" d="{d_attr}"/>')])
            self.log("RIVALS bot race #%d -> I traces r1 %d samples, r2 %d samples (t=0)"
                     % (seq, len(trace.get("r1") or []), len(trace.get("r2") or [])))
            if stop.wait(BOT_RACE_R3_DELAY_S) or not self._bot_display_ok(stop):
                return
            # R3 starts the client RaceEngine's "b" tree sequence for both lanes
            # (amber 1 -> amber 2 -> amber 3 -> green at 0.5 s steps). Sending it
            # ~0.5 s before Race.startSpectatorController(0)'s 4 s timer ends makes
            # each lamp's isOn flip just before the spectator's syncLight call, so
            # the tree visibly runs down to green as both trace clocks start.
            self.send([("ac", "R3"), ("guid", f"bot-race-{seq}"), ("td", 0)])
            self.log("RIVALS bot race #%d -> R3 lights td=0 (%.2f s after I)"
                     % (seq, BOT_RACE_R3_DELAY_S))
            duration_s = float(event.get("duration_ms", 0) or 0) / 1000.0
            wait_after_r3 = (max(0.0, BOT_RACE_PLAYBACK_LEAD_S - BOT_RACE_R3_DELAY_S)
                             + duration_s + BOT_RACE_RESULT_MARGIN_S)
            if stop.wait(wait_after_r3):
                return
            if not self._bot_display_ok(stop):
                return
            wid = int(event.get("winner_id", 0) or 0)
            d_rw = (
                f'<result wid="{wid}" r1id="{int(r1["id"])}" r2id="{int(r2["id"])}" '
                f'r1cid="{int(r1["car_id"])}" r2cid="{int(r2["car_id"])}" '
                f'rt1="{float(r1["rt"]):.3f}" rt2="{float(r2["rt"]):.3f}" '
                f'et1="{float(r1["et"]):.3f}" et2="{float(r2["et"]):.3f}" '
                f'ts1="{float(r1.get("ts", 0)):.2f}" ts2="{float(r2.get("ts", 0)):.2f}" '
                f'c1="{int(round(float(r1.get("sc_delta", 0))))}" '
                f'c2="{int(round(float(r2.get("sc_delta", 0))))}" '
                f'm1="{int(round(float(r1.get("wallet_delta", 0))))}" '
                f'm2="{int(round(float(r2.get("wallet_delta", 0))))}" h1="0" h2="0"/>'
            )
            self.send([("ac", "RW"), ("d", d_rw)])
            self.log("RIVALS bot race #%d -> RW winner %d | %s %.3f/%.3f vs %s %.3f/%.3f | sc %d/%d | money %d/%d"
                     % (seq, wid, r1["name"], float(r1["rt"]), float(r1["et"]),
                        r2["name"], float(r2["rt"]), float(r2["et"]),
                        int(round(float(r1.get("sc_delta", 0)))), int(round(float(r2.get("sc_delta", 0)))),
                        int(round(float(r1.get("wallet_delta", 0)))), int(round(float(r2.get("wallet_delta", 0))))))
            if stop.wait(BOT_RACE_RETURN_HOLD_S):
                return
            self.log("RIVALS bot race #%d -> display window done" % seq)
        except Exception as exc:
            self.log("RIVALS bot race #%d display error:" % seq, repr(exc))

    # --- low-level helpers -------------------------------------------------
    def room_watcher_count(self) -> int:
        """People in the room aside from the two racers (crowd stake factor)."""
        room = self.service.room(self.room_id or 1) or self.service.default_room()
        humans = len(self.service.room_clients(room)) if room else 0
        bots = len(self.sim_players()) if room and int(room["id"]) == 1 else 0
        return max(0, humans + bots - 2)

    def _stop_staging(self, race: dict[str, Any] | None) -> None:
        if race:
            ev = race.get("staging_stop")
            if ev is not None:
                ev.set()

    def bind(self, guid: str, state: Any) -> None:
        self._stop_bot_activity()
        self._stop_staging(self.pending)
        self.close_timers()
        if self.room_id is not None:
            room = self.service.room(self.room_id)
            if room:
                self.service.remove_client(room, self)
        self.guid = guid
        self.state = state
        self.room_id = None
        self.room_ready = False
        self.pending = None
        self.closed = False

    def send(self, fields: list[tuple[str, Any]]) -> None:
        if self.closed:
            return
        with self.send_lock:
            try:
                self._send_props(fields)
            except Exception as exc:
                self.log("RIVALS send failed:", repr(exc))

    def send_gc(self, username: str, message: str, class_num: int | None = None,
                role: str | None = None) -> None:
        """Send a room chat line coloured by role: player black, member green, admin red.

        The legacy client's external stylesheet does not reliably load in the dev
        projector, so the colour is also put inline with HTML <font> tags. The client
        builds `<span class="eN"><span class="eb">USERNAME: </span>MESSAGE</span>`;
        the username keeps a closing </font> and the unclosed opening tag in the
        message makes the client's own ": " separator take the same colour.
        """
        role_key = _normalise_role(role) if role is not None else "player"
        cls = CHAT_CLASS_BY_ROLE[role_key] if role is not None else (
            int(class_num) if class_num is not None else CHAT_CLASS_BY_ROLE["player"])
        color = CHAT_TEXT_COLOR[role_key]
        u_html = f'<b><font color="{color}">{username}</font></b><font color="{color}">'
        m_html = f'{message}</font>'
        self.send([("ac", "GC"), ("c", cls), ("u", u_html), ("m", m_html)])

    def handles(self, cmd: str) -> bool:
        return cmd in self.HANDLED

    def close_timers(self) -> None:
        for t in self.timers:
            try:
                t.cancel()
            except Exception:
                pass
        self.timers = []

    def timer(self, delay: float, fn: Callable[..., Any], *args: Any) -> threading.Timer:
        def run() -> None:
            if not self.closed:
                try:
                    fn(*args)
                except Exception as exc:
                    self.log("RIVALS timer error:", repr(exc))
        t = threading.Timer(delay, run)
        t.daemon = True
        self.timers.append(t)
        t.start()
        return t

    def close(self) -> None:
        self._stop_bot_activity()
        self._stop_staging(self.pending)
        self.close_timers()
        if self.room_id is not None:
            room = self.service.room(self.room_id)
            if room:
                self.service.remove_client(room, self)
            self.room_id = None
        if self.pending:
            self.pending["finished"] = True
        self.pending = None
        self.room_ready = False
        self.closed = True

    # --- simulated players from the separate player-sim server ------------
    def sim_players(self) -> list[dict[str, Any]]:
        if self.state is None:
            return []
        try:
            players = self.state.sim.rivals_players()
            return [dict(p) for p in players]
        except Exception as exc:
            self.log("RIVALS player sim unavailable:", exc)
            return []

    def aid_value(self) -> str:
        try:
            return str(int(getattr(self.state, "aid", "1")))
        except (TypeError, ValueError):
            return "1"

    # --- rooms and roster --------------------------------------------------
    def on_lrcr2(self, fields: list[str]) -> None:
        # LRCR2^<raceTrackID>^<typeID>: the client asks this same action for several
        # Race Track areas. A room's `rt` is its area/type (5 = Rivals Strip,
        # 7 = Spectator Arena/HTS, 8 = Team Rivals, 3/6 = KOTH). Only return rooms
        # for the requested area so the Rivals Strip room is not listed under
        # Spectator Arena or another strip.
        try:
            want_type: int | None = int(fields[2])
        except (IndexError, TypeError, ValueError):
            want_type = None
        sim_count = len(self.sim_players())
        all_rooms = self.service.rooms_snapshot()
        rooms = [r for r in all_rooms
                 if want_type is not None and int(r.get("rt", 5)) == want_type]
        nodes = []
        for r in rooms:
            human = len(self.service.room_clients(r))
            rc = human + (sim_count if int(r["id"]) == 1 else 0)
            nodes.append(
                f'<r cid="{int(r["id"])}" cy="{int(r["cy"])}" rc="{rc}" rn="{_attr(r["name"])}" '
                f'rt="{int(r["rt"])}" ip="0" mo="0" sm="{int(r["sm"])}" pro="0"/>'
            )
        d = "<rooms>" + "".join(nodes) + "</rooms>"
        self.send([("ac", "LRCR2"), ("d", d)])
        self.log("RIVALS LRCR2 type", want_type, "->", len(rooms), "room(s)")

    def on_crc(self, fields: list[str]) -> None:
        # CRC^rtid^tid^rname^ipriv^pw^memberOnly^isPro
        rname = urllib.parse.unquote(fields[3]) if len(fields) > 3 else ""
        room = self.service.create_room(rname or "Rivals Strip", int(fields[1] or 5) if len(fields) > 1 else 5)
        d = (f'<r cid="{int(room["id"])}" cy="{int(room["cy"])}" rc="{len(self.sim_players())}" '
             f'rn="{_attr(room["name"])}" rt="{int(room["rt"])}" ip="0" mo="0" sm="0" pro="0"/>')
        self.send([("ac", "CRC"), ("s", 1), ("d", d)])
        self.log("RIVALS CRC -> created room", room["id"], room["name"])

    def on_jrc(self, fields: list[str]) -> None:
        # JRC^rid^cid^pw^inv
        try:
            cid = int(fields[2])
        except (IndexError, ValueError):
            cid = 1
        room = self.service.room(cid) or self.service.default_room()
        if self.room_id is not None and self.room_id != room["id"]:
            old = self.service.room(self.room_id)
            if old:
                self.service.remove_client(old, self)
        self.room_id = int(room["id"])
        self.room_ready = False
        self.service.add_client(room, self)
        self._stop_bot_activity()
        self._stop_staging(self.pending)
        self.pending = None
        self.send([("ac", "JR"), ("s", 1)])
        self.log("RIVALS JRC -> joined room", self.room_id, room["name"])
        if self.room_id == 1:
            self._ensure_bot_watch()

    def on_lrc(self, fields: list[str]) -> None:
        self._stop_bot_activity()
        self._stop_staging(self.pending)
        self.close_timers()
        if self.room_id is not None:
            room = self.service.room(self.room_id)
            if room:
                self.service.remove_client(room, self)
        self.room_id = None
        self.room_ready = False
        if self.pending:
            self.pending["finished"] = True
        self.pending = None
        self.log("RIVALS LRC -> left chat room")

    def users_xml(self, room: dict[str, Any]) -> str:
        entries: list[str] = []
        seen: set[str] = set()
        for c in self.service.room_clients(room):
            if c.state is None:
                continue
            uid = c.aid_value()
            if uid in seen:
                continue
            seen.add(uid)
            un = _attr(getattr(c.state, "username", "Tester"))
            ms = MEMBER_STATUS_BY_ROLE[state_chat_role(c.state)]
            # Milestone 31: real in-game teams fill the room's Teams column; ti="0"
            # puts a racer under Individuals.
            h_ti = int(getattr(c.state, "team_id", 0) or 0)
            entries.append(f'<u i="{uid}" un="{un}" ti="{h_ti}" ms="{ms}" iv="0" tf="0" tid="{h_ti}"/>')
        # Only simulated players currently doing head-to-head activity are in the lobby.
        if int(room["id"]) == 1:
            for p in self.sim_players():
                uid = str(int(p["id"]))
                if uid in seen:
                    continue
                seen.add(uid)
                ms = MEMBER_STATUS_BY_ROLE[player_chat_role(p)]
                b_ti = int(p.get("team_id", 0) or 0)
                entries.append(
                    f'<u i="{uid}" un="{_attr(p["name"])}" ti="{b_ti}" ms="{ms}" iv="0" tf="0" tid="{b_ti}"/>'
                )
        return "<users>" + "".join(entries) + "</users>"

    def send_users(self, room: dict[str, Any]) -> None:
        self.send([("ac", "LRCU"), ("d", self.users_xml(room))])

    def on_lrcu(self, fields: list[str]) -> None:
        room = self.service.room(self.room_id or 1) or self.service.default_room()
        self.service.add_client(room, self)
        self.room_id = int(room["id"])
        self.send_users(room)
        if self.room_id == 1:
            self._ensure_bot_watch()

    def on_gr(self, fields: list[str]) -> None:
        """GETRIVALS: the Rivals room has finished opening and asks who is queued."""
        if self.room_id is None:
            room = self.service.default_room()
            self.room_id = int(room["id"])
            self.service.add_client(room, self)
        room = self.service.room(self.room_id) or self.service.default_room()
        # Users first so the client has Lookup names ready when the queue arrives.
        self.send_users(room)
        self.send([("ac", "LR"), ("d", "<queue></queue>")])
        if int(room["id"]) == 1:
            # The client asks GR once its room is up. Start with an empty queue and
            # push each upcoming bot race as its own RN so every "Next Match" row
            # fetches its two cars separately.
            self.room_ready = True
            self.queue_ready = True
            self.queue_sent = []
            try:
                self._refresh_upcoming_queue()
            except Exception as exc:
                self.log("RIVALS queue initial refresh failed:", repr(exc))
            self._ensure_bot_watch()
            # Milestone 33: if a bot race is live in room 1 right now, the race
            # director attaches this newly opened room to that current race and
            # plays it for this client (catch-up from the start).
            director = self.service.director
            if director is not None and self.service.director_active():
                try:
                    director.on_client_ready(self)
                except Exception as exc:
                    self.log("RIVALS director join notify failed:", repr(exc))
        players = self.sim_players()
        if players:
            self.log("RIVALS GR -> sent", len(players), "sim players +", len(self.service.room_clients(room)), "human(s)")
            # Milestone 32: show the latest in-game race results that finished while
            # this client was away (races are hosted even with nobody spectating).
            for i, line in enumerate(self.service.room_results_snapshot()[-3:]):
                self.timer(0.12 + i * 0.2, self.send_gc, "Rivals Strip", line, None, "admin")
            p0 = players[0]
            p1 = players[1] if len(players) > 1 else p0
            self.timer(0.9, self.send_gc, p0["name"], "Rivals Strip is open. Who wants a run?",
                       None, player_chat_role(p0))
            self.timer(2.2, self.send_gc, p1["name"], "I'm down for heads-up or bracket. Friendly, cash, or pinks.",
                       None, player_chat_role(p1))

    # --- chat --------------------------------------------------------------
    def on_src(self, fields: list[str]) -> None:
        msg = urllib.parse.unquote(fields[1]) if len(fields) > 1 else ""
        if not msg.strip():
            return
        room = self.service.room(self.room_id or 1) or self.service.default_room()
        for c in self.service.room_clients(room):
            c.send_gc(getattr(c.state, "username", "Tester"), msg, role=state_chat_role(c.state))
        players = self.sim_players()
        if players:
            p = players[len(msg) % len(players)]
            replies = ["Let's line them up.", "I'll take that run.", "Bring it to the strip.", "Bracket or heads-up?"]
            self.timer(1.1, self.send_gc, p["name"], replies[len(msg) % len(replies)],
                       None, player_chat_role(p))

    # --- challenge creation / acceptance ----------------------------------
    def on_rrq(self, fields: list[str]) -> None:
        """RREQ from the client: RRQ^acid^baid^bacid^bt^brt."""
        # fields: 0 RRQ, 1 acid (my car account id), 2 baid (opponent user id),
        #         3 bacid (opponent car id), 4 bt (0 fun / >0 money / -1 pink slips),
        #         5 brt (dial-in >0 bracket; -1 = heads-up)
        try:
            my_car = str(int(fields[1]))
            opp_uid = int(fields[2])
            opp_car = int(fields[3])
            bet = float(fields[4])
            brt = float(fields[5])
        except (IndexError, TypeError, ValueError):
            self.log("RIVALS RRQ -> bad fields", fields[:7])
            self.send([("ac", "RRQ"), ("s", "-11")])
            return
        def reject(code: int, why: str) -> None:
            self.log("RIVALS RRQ -> rejected", code, why)
            self.send([("ac", "RRQ"), ("s", str(code))])
        if self.state is None:
            reject(-3, "not bound")
            return
        if self.pending and self.pending.get("phase") in ("requesting", "announced", "ro", "racing"):
            reject(-1, "already in line")
            return
        if self.bot_race_busy():
            reject(-1, "watching a lobby bot race")
            return
        players = self.sim_players()
        bot = next((p for p in players if int(p["id"]) == opp_uid), None)
        if bot is None:
            reject(-3, f"sim player {opp_uid} not in room")
            return
        if int(bot["car_id"]) != opp_car:
            reject(-3, f"opponent car mismatch ({opp_car} != {bot['car_id']})")
            return
        car = self.state.find_car(my_car)
        if car is None:
            reject(-10, f"human car {my_car} not owned")
            return
        if bet == -1:
            # Pink slips: both sides need at least two cars so nobody loses their last car.
            # A simulated racer starts with one car and accepts pink slips only after buying another.
            if len(self.state.cars) < 2:
                reject(-4, "challenger only has one car")
                return
            if int(bot.get("cars_owned", 1) or 0) < 2:
                reject(-4, f"opponent {bot['name']} only has one car")
                return
        elif bet > 0:
            if bet > self.state.money:
                reject(-6, "not enough funds")
                return
            bot_wallet = max(0, int(bot.get("wallet", 0) or 0))
            if bet > bot_wallet:
                reject(-6, f"opponent {bot['name']} only has ${bot_wallet}")
                return
            if bet > 999999:
                reject(-22, "bet too large")
                return
        elif bet != 0:
            reject(-6, "invalid bet")
            return
        bracket = brt > 0
        if bracket and (not math.isfinite(brt) or brt > 60):
            reject(-11, "invalid dial-in")
            return
        human_dial = round(brt, 3) if bracket else -1.0
        bot_dial = round(float(bot["bt"]), 3) if bracket else -1.0
        guid = self.service.next_guid()
        race = {
            "guid": guid, "phase": "requesting", "finished": False,
            "mode": "bracket" if bracket else "heads_up",
            "bet": bet, "human_car": car.i, "human_uid": self.aid_value(),
            "human_dial": human_dial, "bot_dial": bot_dial,
            "bot": dict(bot), "human_rt": None, "human_et": None, "human_ts": None,
            "bot_done": False, "human_uid_i": int(self.aid_value()),
        }
        self.pending = race
        # Success is silent on the client (s=0 hits the default no-op); errors use negative codes.
        self.send([("ac", "RRQ"), ("s", 0)])
        self.log("RIVALS RRQ -> challenge", bot["name"], "car", my_car, "vs", bot["car_id"],
                 "mode", race["mode"], "bet", bet, "dial-ins", human_dial, bot_dial)
        self.timer(0.85, self.accept_challenge, race)

    def accept_challenge(self, race: dict[str, Any]) -> None:
        if self.pending is not race or race.get("finished") or race.get("phase") != "requesting":
            return
        race["phase"] = "announced"
        bot = race["bot"]
        # Refresh the opponent's Street Credit (it may have changed since RRQ) and read
        # the live human SC so RRA shows the two pre-race dials/levels on the result screen.
        bot_sc = int(bot.get("sc", 0))
        if self.state is not None:
            try:
                fresh = self.state.sim.player(int(bot["id"]))
                if fresh is not None and fresh.get("sc") is not None:
                    bot_sc = max(0, int(fresh["sc"]))
                    bot["sc"] = bot_sc
                if fresh is not None and fresh.get("wallet") is not None:
                    bot["wallet"] = max(0, int(fresh["wallet"]))
                if fresh is not None and fresh.get("cars_owned") is not None:
                    bot["cars_owned"] = max(1, int(fresh["cars_owned"]))
            except Exception:
                pass
        human_sc = max(0, int(getattr(self.state, "sc", 0))) if self.state is not None else 0
        race["bot_sc_before"] = bot_sc
        race["human_sc_before"] = human_sc
        d = (
            f'<race r1id="{int(bot["id"])}" r1cid="{int(bot["car_id"])}" '
            f'r2id="{int(race["human_uid_i"])}" r2cid="{int(race["human_car"])}" '
            f'b1="{race["bot_dial"]}" b2="{race["human_dial"]}" bt="{race["bet"]}" '
            f't="30" sc1="{bot_sc}" sc2="{human_sc}"/>'
        )
        self.send([("ac", "RRA"), ("d", d)])
        self.log("RIVALS RRA -> race", race["guid"], "vs", bot["name"], "car", race["human_car"],
                 "mode", race["mode"], "bet", race["bet"], "sc bot/human", bot_sc, human_sc)
        if race["mode"] == "bracket":
            self.timer(0.5, self.send_gc, bot["name"],
                       f"Bracket it is. I'm dialed {race['bot_dial']:.3f}.")
        elif race["bet"] == -1:
            self.timer(0.5, self.send_gc, bot["name"], "Pink slips? Hope you like my ride.")
        elif race["bet"] > 0:
            self.timer(0.5, self.send_gc, bot["name"], f"${int(race['bet'])} says I'm quicker.")
        else:
            self.timer(0.5, self.send_gc, bot["name"], "Heads-up, just for fun. Let's go.")

    def on_rrs(self, fields: list[str]) -> None:
        # RRS^isAccepted^cebt^guid — only needed if bots challenge the player later.
        self.log("RIVALS RRS ->", fields[:4])

    # --- pre-race handshake -------------------------------------------------
    def ro_countdown_t(self) -> int:
        """RO's t: 30 s visible window + 2 s client lead-in + expected race-view load time.

        raceRIVOKCB(t) stores stageTS/timeToStage when RO arrives, and RaceTreeLights.init
        displays `timeToStage - elapsed - 2`. The race view itself takes several seconds
        to finish loading before the player can see or act, so the measured load time is
        added here to keep the full STAGING_SECONDS visible once the view is up.
        """
        return int(RO_COUNTDOWN_T + round(max(0.0, float(self.ro_load_estimate))))

    def on_ro(self, fields: list[str]) -> None:
        """RIVOK: player clicked Stage Up and sent RO."""
        race = self.pending
        if not race or race.get("finished"):
            self.log("RIVALS RO -> no pending race")
            return
        if race.get("phase") == "ro":
            # Duplicate RO (e.g. client retry): repeat the reply, keep wait/creep state.
            self.send([("ac", "RO"), ("t", int(race.get("ro_t") or self.ro_countdown_t()))])
            return
        race["phase"] = "ro"
        race["ro_t0"] = time.monotonic()
        race["view_ready"] = False
        race["view_ready_t0"] = None
        race["staging_started"] = False
        race["staging_stop"] = threading.Event()
        t = self.ro_countdown_t()
        race["ro_t"] = t
        self.send([("ac", "RO"), ("t", t)])
        self.log("RIVALS RO -> stage ok for race", race["guid"], "window", STAGING_SECONDS,
                 "s", "ro_t", t, "load_est", round(self.ro_load_estimate, 2))
        self.timer(0.3, self.send_gc, "Rivals Strip",
                   f"Stage Up accepted. You have {STAGING_SECONDS} seconds: hold Gas to creep into pre-stage, "
                   "ease off in the staged zone, then shift with Up.", None, "admin")
        # The opponent stays parked at -13 ft until the client's race view is actually
        # running (its first engine S position report). Starting the creep on RO itself
        # would let a slow race-view load hide the entire creep, making the car look like
        # it teleported to the beams when the view finally appears.
        self.timer(float(t) + RO_LOAD_FALLBACK_S, self._expire_staging_if_waiting, race, True)

    def _begin_staging(self, race: dict[str, Any]) -> None:
        if race.get("staging_started") or race.get("finished") or race.get("phase") != "ro":
            return
        race["staging_started"] = True
        th = threading.Thread(target=self.run_bot_staging, args=(race,), daemon=True,
                              name=f"rival-stage-{race['guid']}")
        race["staging_thread"] = th
        self.threads.append(th)
        th.start()

    def mark_view_ready(self, race: dict[str, Any]) -> None:
        """First S/I engine report from the client: the race view is actually running."""
        if race.get("view_ready") or race.get("finished") or race.get("phase") != "ro":
            return
        now = time.monotonic()
        race["view_ready"] = True
        race["view_ready_t0"] = now
        measured = max(0.0, now - float(race.get("ro_t0", now)))
        # Refine the load estimate for the next RO. Clamp to a sane range so a stalled
        # first sample never makes the next countdown absurd.
        if 0.05 <= measured <= 30.0:
            self.ro_load_estimate = min(30.0, measured)
        self.log("RIVALS view ready ->", race["guid"], "load", round(measured, 2),
                 "s; next RO load_est", round(self.ro_load_estimate, 2), "creep starts now")
        self._begin_staging(race)
        # The client's staging timeout is local (no socket message), so stop the bot
        # stream and clear the race a little after the window closes.
        self.timer(STAGING_SECONDS + 4.0, self._expire_staging_if_waiting, race)

    def on_engine_sample(self, fields: list[str]) -> None:
        race = self.pending
        if not race or race.get("finished") or race.get("phase") != "ro":
            return
        if not race.get("view_ready"):
            self.mark_view_ready(race)

    def _expire_staging_if_waiting(self, race: dict[str, Any], wait_only: bool = False) -> None:
        if self.pending is not race or race.get("finished") or race.get("phase") != "ro":
            return
        if wait_only and race.get("view_ready"):
            return
        self._stop_staging(race)
        race["finished"] = True
        self.pending = None
        self.log("RIVALS staging expired -> no stage in", STAGING_SECONDS,
                 "s; stopped bot staging for race", race["guid"])

    def run_bot_staging(self, race: dict[str, Any]) -> None:
        """Stream the simulated opponent creeping from the line into pre-stage and stage.

        Starts when the client's race view reports its first engine position (S), so the
        creep is visible after any race-view loading time. Before the lights the client's
        own clock reads 0, so opponent IO samples are sent with t=0, v=0, a=0 and d from
        the creep profile: each new d moves the opponent car and flips the opponent-lane
        tree lamps (raceRIVIntOpponentCB: pre when -3 < d < 0, staged when -2 < d < 1).
        Samples stop when the human stages (RR -> staging_stop), the window expires, or
        the race is left/cancelled.
        """
        stop: threading.Event = race["staging_stop"]
        climb = self.STAGING_CLIMB
        start = float(race.get("view_ready_t0") or race["ro_t0"])
        stage_t = climb[-1][0]
        bot_name = race["bot"]["name"]
        pre_on = stage_on = False
        self.log("RIVALS bot staging ->", bot_name, "starting creep from", climb[0][1])
        while not stop.is_set():
            elapsed = time.monotonic() - start
            d = creep_distance(elapsed, climb)
            self.send([("ac", "IO"), ("d", round(d, 3)), ("v", 0), ("a", 0), ("t", 0)])
            if not pre_on and -3.0 < d < 0.0:
                pre_on = True
                self.log("RIVALS bot staging ->", bot_name, "pre-stage lamp on at d", round(d, 2))
            if not stage_on and -2.0 < d < 1.0:
                stage_on = True
                self.log("RIVALS bot staging ->", bot_name, "staged lamp on at d", round(d, 2))
            if elapsed >= stage_t:
                # Staged: hold position; a slow keep-alive keeps lastTS fresh until RR/timeout.
                if stop.wait(0.2):
                    return
            elif stop.wait(0.033):
                return
        self.log("RIVALS bot staging -> stop", bot_name)

    def on_rr(self, fields: list[str]) -> None:
        """RIVREADY from the staged player: reply RR s=1 then start the tree."""
        race = self.pending
        if not race or race.get("finished"):
            self.log("RIVALS RR -> no pending race")
            return
        if race.get("phase") == "racing":
            self.log("RIVALS RR -> duplicate ready ignored")
            return
        race["phase"] = "starting"
        self._stop_staging(race)
        self.send([("ac", "RR"), ("s", 1), ("t", 0), ("t2", 0)])
        self.log("RIVALS RR -> both ready, race", race["guid"], "mode", race["mode"])
        self.timer(0.08, self.start_lights, race)

    def start_lights(self, race: dict[str, Any]) -> None:
        if self.pending is not race or race.get("finished"):
            return
        self._stop_staging(race)
        race["phase"] = "racing"
        plan = rivals_light_plan(race["mode"], float(race["human_dial"]), float(race["bot_dial"]))
        race.update(plan)
        race["t0"] = time.monotonic()
        # UR starts the player's lane tree (and sets objRace.guid); OR starts the opponent lane.
        # Staggering td by the dial-in difference makes the slower bracket car leave first, so
        # the visible finish order matches the scored (rt + et - dial-in) result.
        self.send([("ac", "UR"), ("guid", race["guid"]), ("td", int(plan["human_td"]))])
        self.send([("ac", "OR"), ("td", int(plan["bot_td"]))])
        self.log("RIVALS UR/OR -> lights", race["guid"], "td", plan["human_td"], plan["bot_td"])
        th = threading.Thread(target=self.run_bot_race, args=(race,), daemon=True, name=f"rival-{race['guid']}")
        self.threads.append(th)
        th.start()

    def run_bot_race(self, race: dict[str, Any]) -> None:
        """Stream the simulated opponent's launch + 30 Hz positions over the socket."""
        t0 = float(race["t0"])
        bot = race["bot"]
        bot_rt = float(bot["rt"])
        bot_et = float(bot["et"])
        bot_ts = float(bot["ts"])
        # Opponent lane timeGreen is T + max(1.5, td/1000); CPU rt is measured from timeGreen.
        launch_t = float(race.get("bot_timegreen_s", 1.5)) + bot_rt
        # Launch from the staged position (the last staging IO sample) so the rendered car
        # picks up smoothly where it settled instead of hopping to the line at green.
        travel = 1320.0 - STAGED_D
        accel = 2.0 * travel / (bot_et * bot_et)
        # Hold the staged position on the wire until launch (t = ms since the lights, v=0, a=0)
        # so the client's 0.7 s look-back interpolation never bridges a long gap straight to the
        # launch samples (which would otherwise read as the car leaping forward at green).
        while True:
            if self.pending is not race or race.get("finished") or self.closed:
                return
            now = time.monotonic()
            if now >= t0 + launch_t:
                break
            t_ms = (now - t0) * 1000.0
            self.send([("ac", "IO"), ("d", STAGED_D), ("v", 0), ("a", 0), ("t", round(t_ms, 1))])
            time.sleep(0.028)
        if self.pending is not race or race.get("finished") or self.closed:
            return
        self.send([("ac", "RIVRTO"), ("rt", round(bot_rt, 3))])
        self.log("RIVALS RIVRTO ->", bot["name"], "rt", round(bot_rt, 3))
        while True:
            if self.pending is not race or race.get("finished") or self.closed:
                return
            now = time.monotonic()
            elapsed = now - (t0 + launch_t)
            if elapsed >= bot_et:
                break
            u = max(0.0, elapsed)
            d = STAGED_D + travel * (u / bot_et) ** 2
            v = accel * u
            t_ms = (now - t0) * 1000.0
            self.send([("ac", "IO"), ("d", round(d, 2)), ("v", round(v, 2)),
                       ("a", round(accel, 2)), ("t", round(t_ms, 1))])
            time.sleep(0.028)
        if self.pending is not race or race.get("finished") or self.closed:
            return
        # Final position + crossing telemetry for the opponent lane.
        t_ms = (time.monotonic() - t0) * 1000.0
        self.send([("ac", "IO"), ("d", 1320.06), ("v", round(accel * bot_et, 2)),
                   ("a", round(accel, 2)), ("t", round(t_ms, 1))])
        race["bot_done"] = True
        self.send([("ac", "RD"), ("d", f'<racer i="{int(bot["id"])}" et="{bot_et:.3f}" ts="{bot_ts:.2f}"/>')])
        self.log("RIVALS RD(bot) ->", bot["name"], "et", f"{bot_et:.3f}", "ts", f"{bot_ts:.2f}")

    def on_rivrt(self, fields: list[str]) -> None:
        # RIVRT^rt^guid from the client when its own car launches (or red-lights with -1).
        if not self.pending:
            return
        try:
            rt = float(fields[1])
        except (IndexError, ValueError):
            return
        self.pending["human_rt"] = rt
        self.log("RIVALS RIVRT -> human rt", rt)

    # --- finish / result ----------------------------------------------------
    def on_rd(self, fields: list[str]) -> None:
        # RD^et^ts^... from the client when the human car finishes.
        race = self.pending
        if not race or race.get("finished"):
            self.log("RIVALS RD -> no pending race")
            return
        try:
            et = float(fields[1])
            ts = float(fields[2]) if len(fields) > 2 else 0.0
        except (IndexError, ValueError):
            self.log("RIVALS RD -> bad finish fields", fields[:5])
            return
        race["human_et"] = et
        race["human_ts"] = ts
        self.log("RIVALS RD(human) -> et", et, "ts", ts, "rt", race.get("human_rt"))
        self.finish_race(race)

    def _remove_human_car_locked(self, car_id: int) -> None:
        state = self.state
        gone_engines = {e.aeid for e in state.engines if e.car_id == car_id}
        state.cars = [c for c in state.cars if int(c.i) != int(car_id)]
        state.engines = [e for e in state.engines if e.car_id != car_id]
        for aid in list(state.engines_by_id):
            if aid in gone_engines:
                state.engines_by_id.pop(aid, None)
        # Remove parts fitted to the lost car/engine (spares stay).
        state.owned_parts = [
            o for o in state.owned_parts
            if not ((o.ptype == "c" and o.installed and int(o.car_id or 0) == int(car_id))
                    or (o.ptype == "e" and o.installed and int(o.engine_id or 0) in gone_engines))
        ]
        if state.cars and not any(c.sel for c in state.cars):
            state.cars[0].sel = 1

    def finish_race(self, race: dict[str, Any]) -> None:
        if race.get("finished"):
            return
        race["finished"] = True
        self._stop_staging(race)
        if self.pending is race:
            # Keep it until after snapshot/payout, but block the bot thread from sending more.
            pass
        state = self.state
        bot = race["bot"]
        human_rt = race.get("human_rt")
        if human_rt is None:
            human_rt = 0.6
        et = float(race.get("human_et") or 0.0)
        ts = float(race.get("human_ts") or 0.0)
        mode = "bracket" if race["mode"] == "bracket" else "heads_up"
        bet = float(race["bet"])
        watchers = self.room_watcher_count()
        with state.lock:
            human_sc_before = max(0, int(state.sc))
        bot_sc_before = max(0, int(bot.get("sc", 0)))
        payload: dict[str, Any] = {
            "opponent_id": int(bot["id"]), "player_rt": float(human_rt), "player_et": et, "mode": mode,
            # Street Credit uses the same symmetric rule for both racers; player-sim
            # scores the match, updates the opponent's stored SC, and returns both deltas.
            "street_cred": True, "player_sc": human_sc_before, "bet": bet, "crowd": watchers,
        }
        if mode == "bracket":
            payload["player_bt"] = float(race["human_dial"])
        try:
            outcome = state.sim.match(payload)
        except Exception as exc:
            self.log("RIVALS match -> player sim unavailable, local fallback:", repr(exc))
            if mode == "bracket":
                pt = human_rt + et - float(race["human_dial"])
                ot = float(bot["rt"]) + float(bot["et"]) - float(bot["bt"])
                win = (et >= float(race["human_dial"]) - 1e-9) and (human_rt >= 0) and (pt < ot)
            else:
                win = (human_rt >= 0) and ((human_rt + et) < (float(bot["rt"]) + float(bot["et"])))
            outcome = {"win": bool(win)}
        win = bool(outcome.get("win"))
        if "player_sc_delta" in outcome and "opponent_sc_delta" in outcome:
            human_sc_delta = int(outcome["player_sc_delta"])
            bot_sc_delta = int(outcome["opponent_sc_delta"])
            sc_stake = int(outcome.get("sc_stake", abs(human_sc_delta)))
        else:
            sc = streetcred.sc_deltas(human_sc_before, bot_sc_before, win, bet=bet, crowd=watchers)
            human_sc_delta = int(sc["player_delta"])
            bot_sc_delta = int(sc["opponent_delta"])
            sc_stake = int(sc["stake"])
        human_uid_i = int(race["human_uid_i"])
        bot_uid = int(bot["id"])
        human_car_id = int(race["human_car"])
        m2 = 0.0
        pink_note = ""
        with state.lock:
            # Profile W/L tracker for the real local account (every settled Rivals race).
            if win:
                state.wins = max(0, int(getattr(state, "wins", 0))) + 1
            else:
                state.losses = max(0, int(getattr(state, "losses", 0))) + 1
            before_sc = max(0, int(state.sc))
            state.sc = max(0, before_sc + human_sc_delta)
            human_sc_delta = int(state.sc) - before_sc
            human_sc_after = int(state.sc)
            if bet > 0:
                amount = int(round(bet))
                if win:
                    state.money += amount
                    m2 = float(amount)
                else:
                    state.money = max(0, int(state.money) - amount)
                    m2 = -float(amount)
            elif bet == -1:
                if win:
                    # Prize: a stock copy of the opponent's car goes into the player's garage.
                    had = [c.name for c in state.cars]
                    try:
                        new_car = state.make_car(int(bot["model"]), str(bot.get("color", "C62828")), select=False)
                        if new_car is not None:
                            pink_note = f"won {new_car.name}"
                    except Exception as exc:
                        self.log("RIVALS pinks prize failed:", repr(exc))
                else:
                    # Loss: the human's raced car is gone (with its engine/installed parts).
                    self._remove_human_car_locked(human_car_id)
                    pink_note = f"lost car #{human_car_id}"
            money_after = state.money
        m1 = -m2
        wid = human_uid_i if win else bot_uid
        d = (
            f'<result wid="{wid}" r1id="{bot_uid}" r2id="{human_uid_i}" '
            f'r1cid="{int(bot["car_id"])}" r2cid="{human_car_id}" '
            f'rt1="{float(bot["rt"]):.3f}" rt2="{float(human_rt):.3f}" '
            f'et1="{float(bot["et"]):.3f}" et2="{float(et):.3f}" '
            f'ts1="{float(bot["ts"]):.2f}" ts2="{float(ts):.2f}" '
            f'c1="{int(bot_sc_delta)}" c2="{int(human_sc_delta)}" m1="{int(m1)}" m2="{int(m2)}" h1="0" h2="0"/>'
        )
        self.send([("ac", "RW"), ("d", d)])
        bot_wallet_note = ""
        if "opponent_wallet_after" in outcome:
            bot_wallet_note = (f"bot wallet {outcome.get('opponent_wallet_before')} -> "
                               f"{outcome.get('opponent_wallet_after')} (b_delta {outcome.get('opponent_wallet_delta', 0)})")
        if "opponent_cars_after" in outcome:
            bot_wallet_note += (f" | bot cars {outcome.get('opponent_cars_before')} -> "
                                f"{outcome.get('opponent_cars_after')} (b_delta {outcome.get('opponent_cars_delta', 0)})")
        self.log("RIVALS RW ->", "WIN" if win else "LOSS", "vs", bot["name"], "mode", race["mode"],
                 "bet", bet, "human rt/et", round(float(human_rt), 3), round(et, 3),
                 "-> money", money_after, "m_delta", int(m2),
                 "| sc", human_sc_before, "->", human_sc_after, "h_delta", int(human_sc_delta),
                 "b_delta", int(bot_sc_delta), "stake", sc_stake, "level", streetcred.level_name(human_sc_after),
                 pink_note, bot_wallet_note)
        self.pending = None
        # A small lobby chat line keeps the room alive after the race.
        if bet == -1:
            self.timer(1.2, self.send_gc, bot["name"], "Good run. Pink slips settled." if win else "Title's mine now.")
        elif win:
            self.timer(1.2, self.send_gc, bot["name"], "Good run, you got me.")
        else:
            self.timer(1.2, self.send_gc, bot["name"], "Good run. Rematch?")

    def on_rl(self, fields: list[str]) -> None:
        self._stop_staging(self.pending)
        self.close_timers()
        if self.pending:
            self.pending["finished"] = True
        self.pending = None
        self.send([("ac", "RL"), ("s", 1)])
        self.log("RIVALS RL -> left rivals queue/race")

    # --- Team Rivals panel (simulator-hosted races, dormant client UI) -------
    def on_trgt(self, fields: list[str]) -> None:
        """TRGETTEAMS: list opposing teams with 2+ racers currently in this room."""
        if self.state is None:
            self.send([("ac", "TRGT"), ("d", '<teams mb="0"></teams>')])
            return
        room = self.service.room(self.room_id or 1) or self.service.default_room()
        counts: dict[int, int] = {}
        for c in self.service.room_clients(room):
            if c.state is None:
                continue
            tid = int(getattr(c.state, "team_id", 0) or 0)
            if tid > 0:
                counts[tid] = counts.get(tid, 0) + 1
        for p in self.sim_players():
            tid = int(p.get("team_id", 0) or 0)
            if tid > 0:
                counts[tid] = counts.get(tid, 0) + 1
        try:
            views = self.state._team_views() if hasattr(self.state, "_team_views") else []
        except Exception as exc:
            self.log("RIVALS TRGT team views failed:", repr(exc))
            views = []
        nodes: list[str] = []
        for tv in views or []:
            if not isinstance(tv, dict):
                continue
            tid = int(tv.get("id", 0) or 0)
            if tid <= 0 or counts.get(tid, 0) < 2:
                continue
            leader = next((m for m in tv.get("members") or [] if int(m.get("tr", 0) or 0) == 1), {})
            nodes.append(
                f'<t i="{tid}" n="{_attr(tv.get("name", ""))}" l="{_attr(leader.get("n", ""))}" '
                f'li="{_attr(leader.get("i", "0"))}" sc="{int(tv.get("sc", 0) or 0)}" mb="0"/>'
            )
        # Which teams exist in the room is useful in the mock log.
        self.send([("ac", "TRGT"), ("d", '<teams mb="0">' + "".join(nodes) + "</teams>")])
        self.log("RIVALS TRGT ->", len(nodes), "team(s) with 2+ racers in room", self.room_id or 1)

    def on_gtr(self, fields: list[str]) -> None:
        self.send([("ac", "GTR"), ("d", "<queue></queue>")])
        self.log("RIVALS GTR -> empty team-rivals queue")

    def on_trprq(self, fields: list[str]) -> None:
        try:
            tid = int(fields[1])
        except (IndexError, TypeError, ValueError):
            tid = 0
        own = int(getattr(self.state, "team_id", 0) or 0) if self.state is not None else 0
        ok = bool(tid and tid != own)
        self.send([("ac", "TRPRQ"), ("s", 1 if ok else 0), ("d", "<ok/>" if ok else "<e>Team not available.</e>")])
        self.log("RIVALS TRPRQ team", tid, "-> s", 1 if ok else 0)

    def on_trrq(self, fields: list[str]) -> None:
        # The stock Team Challenge wizard is dormant in the original game
        # ("Team Racing: Coming Soon"). This build runs Team Rivals races in the
        # simulator and dashboard, so tell a client user instead of hanging.
        msg = "Team Rivals races run from the local Team play dashboard in this singleplayer build."
        self.send([("ac", "TRRQ"), ("s", 0), ("d", "<e>" + _attr(msg) + "</e>")])
        self.log("RIVALS TRRQ -> guided to the Team play dashboard")

    # --- dispatch -----------------------------------------------------------
    def on_command(self, cmd: str, fields: list[str]) -> None:
        handler = {
            "LRCR2": self.on_lrcr2, "CRC": self.on_crc, "JRC": self.on_jrc,
            "LRC": self.on_lrc, "LRCU": self.on_lrcu, "SRC": self.on_src,
            "GR": self.on_gr, "RRQ": self.on_rrq, "RRS": self.on_rrs,
            "RO": self.on_ro, "RR": self.on_rr, "RIVRT": self.on_rivrt,
            "RD": self.on_rd, "RL": self.on_rl,
            "TRGT": self.on_trgt, "GTR": self.on_gtr, "TRPRQ": self.on_trprq,
            "TRRQ": self.on_trrq,
            "S": self.on_engine_sample, "I": self.on_engine_sample,
        }.get(cmd)
        if handler is not None:
            handler(fields)
