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
import economy  # noqa: E402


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
BOT_RACE_LIGHTS_DELAY_S = 3.4       # first I -> R4T; 0.5 s engine amber lead + 0.1 s safety
BOT_RACE_RESULT_MARGIN_S = 0.8      # wait past both cars crossing the line before RW
BOT_RACE_RETURN_HOLD_S = 12.0       # let result overlay / finish screen play before next race
# Milestone 32: always-on in-game Rivals race director. Unspectated races run as
# real-timed room-1 sessions (no client needed) and are kept in the game's race
# log + room results backlog. Spectated races keep the stock visual sequence.
BOT_RACE_DIRECTOR_POLL_S = 0.4
BOT_RACE_DIRECTOR_HOLD_TOKEN = "rivals-director"
BOT_RACE_UNSPECTATED_MARGIN_S = 0.3   # result margin after both cars cross, no client UI wait


def bot_race_playback_traces(event: dict[str, Any]) -> dict[int, list[float]]:
    """Distance traces for the stock client's spectator controller, keyed by lane (1, 2).

    Same samples and timing as ``event["trace"]`` but shifted by the staged distance so
    a staged car sits at ``d = 0``.  The client's ``Race.setSpectatorController`` shows a
    lane's RT row only once its ``d > 0``; starting the staged car at 0 makes the RT row
    reveal itself the moment the car visibly launches (green + its RT) instead of ~0.5 s
    later.  The 1.8 ft shift (0.14% of the 1320 ft track) is visually imperceptible.
    """
    trace = event.get("trace") if isinstance(event.get("trace"), dict) else {}
    shift = -float(economy.BOT_RACE_STAGED_DISTANCE)
    out: dict[int, list[float]] = {}
    for lane, key in ((1, "r1"), (2, "r2")):
        arr = trace.get(key) if isinstance(trace, dict) else None
        if isinstance(arr, (list, tuple)) and arr:
            out[lane] = [round(float(v) + shift, 2) for v in arr]
    return out


def _event_num(source: Any, key: str, default: float = 0.0) -> float:
    try:
        if not isinstance(source, dict):
            return default
        value = source.get(key)
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def bot_race_hud_cues(event: dict[str, Any]) -> list[dict[str, Any]]:
    """Spectator HUD cues for one bot race, in playback order (seconds after the I traces).

    The stock client's built-in Rivals spectator callbacks for reaction time (``RIVRT``)
    and finish (``RD``) delay non-racers by 6 s, and ``raceRIVRTCB`` also dereferences a
    ``challengeXML`` that the Rivals Strip room never sets.  The same client therefore
    gets its HUD through stock callbacks that act on the active race container at once:

    * green  -> ``RR s=1``: ``raceRIVReadyCB(1)`` -> ``RacePlay.onRaceStart()`` hides the
                spectator cheer/boo buttons (``voteBtns``).
    * launch -> ``HTRT r=<lane> rt=<rt>``: ``htRTCB`` -> ``RacePlay.tripWire(id, rt)``
                fills the lane's RT digits.  Sent when the client's playback first moves
                that car (the 200 ms sample before its first moving sample).
    * line   -> ``RDONE d='<racer i et ts/>'``: ``raceQMHFinishCB`` ->
                ``RacePlay.crossWire(i, et, ts)`` fills ET + trap speed (and the bracket
                breakout flag) when the client's interpolated distance reaches 1320 ft.

    Times are scaled with the event's playback duration (equal to the natural trace
    duration in live events; compressed offline test events stay compressed).
    """
    r1 = event.get("r1") if isinstance(event.get("r1"), dict) else {}
    r2 = event.get("r2") if isinstance(event.get("r2"), dict) else {}
    mode = str(event.get("mode") or "heads_up")
    if mode == "bracket" and r1.get("dial_in") is not None and r2.get("dial_in") is not None:
        delay1, delay2 = economy.bracket_launch_delays(_event_num(r1, "dial_in"), _event_num(r2, "dial_in"))
    else:
        delay1 = delay2 = 0.0
    lead = float(economy.BOT_RACE_LIGHT_LEAD_SECONDS)
    try:
        sample_ms = int(event.get("sample_ms") or economy.BOT_RACE_SAMPLE_MS)
    except (TypeError, ValueError):
        sample_ms = int(economy.BOT_RACE_SAMPLE_MS)
    step = max(1, sample_ms) / 1000.0
    lead_s = float(BOT_RACE_PLAYBACK_LEAD_S)
    playback = bot_race_playback_traces(event)
    natural = 0.0
    lanes: list[dict[str, Any]] = []
    for lane, side, delay in ((1, r1, delay1), (2, r2, delay2)):
        rt = _event_num(side, "rt")
        et = _event_num(side, "et")
        ts = _event_num(side, "ts")
        natural = max(natural, lead + float(delay) + max(0.0, rt) + max(0.0, et))
        arr = playback.get(lane) or []
        vlaunch = None
        if len(arr) >= 2:
            for idx in range(1, len(arr)):
                if float(arr[idx]) > float(arr[idx - 1]) + 1e-9:
                    vlaunch = (idx - 1) * step
                    break
        if vlaunch is None:
            vlaunch = math.floor((lead + float(delay) + max(0.0, rt)) / step + 1e-9) * step
        t_cross = None
        if len(arr) >= 2:
            for idx in range(1, len(arr)):
                if float(arr[idx]) >= 1320.0:
                    a, b = float(arr[idx - 1]), float(arr[idx])
                    if b > a:
                        t_cross = (idx - 1) * step + step * (1320.0 - a) / (b - a)
                    break
        if t_cross is None:
            t_cross = lead + float(delay) + max(0.0, rt) + max(0.0, et)
        lanes.append({"lane": lane, "side": side, "rt": rt, "et": et, "ts": ts,
                      "vlaunch": max(0.0, float(vlaunch)), "cross": max(0.0, float(t_cross))})
    try:
        duration_s = float(event.get("duration_ms", 0) or 0) / 1000.0
    except (TypeError, ValueError):
        duration_s = 0.0
    k = (duration_s / natural) if (duration_s > 0.0 and natural > 0.0) else 1.0
    cues: list[tuple[float, int, dict[str, Any]]] = [
        (lead_s + k * lead, 0, {"kind": "green", "fields": [("ac", "RR"), ("s", 1), ("t", 0), ("t2", 0)]}),
    ]
    for idx, info in enumerate(lanes):
        lane, side = info["lane"], info["side"]
        rt, et, ts = info["rt"], info["et"], info["ts"]
        rid = int(side.get("id", 0) or 0)
        if rt > 0.0:
            cues.append((lead_s + k * info["vlaunch"], 1 + idx * 2,
                         {"kind": "rt", "lane": lane, "rt": f"{rt:.3f}",
                          "fields": [("ac", "HTRT"), ("r", lane), ("rt", f"{rt:.3f}")]}))
        if et > 0.0 and rid > 0:
            cues.append((lead_s + k * info["cross"], 2 + idx * 2,
                         {"kind": "finish", "lane": lane,
                          "fields": [("ac", "RDONE"),
                                     ("d", f'<racer i="{rid}" et="{et:.3f}" ts="{max(0.0, ts):.2f}"/>')]}))
    cues.sort(key=lambda item: (item[0], item[1]))
    return [{"at": round(at, 4), **cue} for at, _order, cue in cues]
# Team Rivals Strip (room 2, Race Track area type 8): the mock hosts simulator Team
# Rivals races in the stock client's Team Rivals room and race view. The client has
# its own fixed intro timings inside the room (9 s pre-announce + a ~271-frame match
# announce before racePlay opens), so the server waits those out between messages.
TEAM_RIVALS_ROOM_ID = 2
TEAM_RIVALS_POLL_S = 0.45
TEAM_RIVALS_TIMINGS: dict[str, float] = {
    "poll": 0.45,
    "roster": 6.5,            # team roster announce (182 frames) before the first match
    "attach_grace": 0.8,      # roster intro for a client joining at a match boundary
    "preroll": 19.5,          # TRA -> match announce (9 s) + 271-frame match card -> racePlay
    "lights_after_traces": 3.4,
    "play_lead": 4.0,
    "margin": 0.8,
    "match_hold": 5.0,        # finish overlay before the next match's TRA
    "final_hold": 22.0,       # TRF -> 9 s result delay -> teamRivWin screen viewing
}
TEAM_CHAT_POLL_S = 0.4
TEAM_CHAT_HISTORY_LINES = 12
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
    """Mock role for a simulated player.

    Milestone 53: every simulated player is a club member by default, so the
    player-sim records carry member=True and bots appear as members (green in
    the room list and chat). Explicit admin / role / member flags still win.
    """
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
            # Team Rivals Strip (Race Track area type 8): the stock client's own
            # Team Rivals room. Team Rivals races are hosted here by the team
            # rivals director below (see TeamRivalsDirector).
            2: {"id": 2, "name": "Team Rivals Strip", "rt": 8, "cy": 20, "sm": 0, "clients": []},
        }
        self.next_room = 3
        self.next_race = 100001
        # Milestone 32: always-on in-game PvP race host (Rivals Strip room 1).
        # Every bot-vs-bot race the player-sim settles is hosted here as an
        # in-game race, whether or not a human client is in the room/spectating.
        self.director: "RivalsRaceDirector | None" = None
        self.race_log: list[dict[str, Any]] = []
        self.room_results: list[str] = []
        # Team Rivals Strip (room 2) host: simulator Team Rivals races in the stock
        # client's Team Rivals room / race view, plus a small hosted-race log.
        self.team_director: "TeamRivalsDirector | None" = None
        self.team_races_log: list[dict[str, Any]] = []
        self.team_results: list[str] = []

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

    def attach_team_director(self, sim_getter: Callable[[], Any],
                             log_fn: Callable[..., None] | None = None,
                             timings: dict[str, float] | None = None) -> "TeamRivalsDirector":
        """Attach (and start) the Team Rivals Strip host for simulator Team Rivals races."""
        with self.lock:
            old = self.team_director
            if old is not None:
                old.stop()
            director = TeamRivalsDirector(self, sim_getter, log_fn, timings)
            self.team_director = director
        director.start()
        return director

    def team_director_active(self) -> bool:
        d = self.team_director
        return bool(d is not None and d.is_running())

    def record_team_race(self, rec: dict[str, Any], line: str) -> None:
        """Store a finished in-game Team Rivals race and its room chat line."""
        with self.lock:
            self.team_races_log.append(copy.deepcopy(rec))
            if len(self.team_races_log) > 60:
                del self.team_races_log[:-60]
            self.team_results.append(str(line))
            if len(self.team_results) > 6:
                del self.team_results[:-6]

    def team_races_snapshot(self) -> list[dict[str, Any]]:
        with self.lock:
            return copy.deepcopy(self.team_races_log)

    def team_results_snapshot(self) -> list[str]:
        with self.lock:
            return list(self.team_results)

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
      spectator sequence (RRA -> RO -> I x2 -> R4T -> RW) is sent to those clients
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
                    and getattr(c, "room_ready", False) and not c.bot_display_active()
                    and not c._human_race_pending())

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
        side: dict[str, Any] = {"id": int(r.get("id", 0) or 0), "name": str(r.get("name") or ""),
                "car_id": int(r.get("car_id", 0) or 0), "model_name": str(r.get("model_name") or ""),
                "rt": float(r.get("rt", 0.0) or 0.0), "et": float(r.get("et", 0.0) or 0.0),
                "ts": float(r.get("ts", 0.0) or 0.0),
                "sc_before": int(r.get("sc_before", 0) or 0),
                "sc_delta": int(r.get("sc_delta", 0) or 0),
                "wallet_delta": int(r.get("wallet_delta", 0) or 0)}
        if r.get("dial_in") is not None:
            side.update({"dial_in": float(r.get("dial_in") or 0.0), "breakout": bool(r.get("breakout")),
                         "corrected_total": r.get("corrected_total"), "outcome": str(r.get("outcome") or "")})
        return side

    @staticmethod
    def result_line(event: dict[str, Any]) -> str:
        """One-line room chat result for a finished in-game PvP race."""
        r1 = event.get("r1") or {}
        r2 = event.get("r2") or {}
        seq = int(event.get("seq", 0) or 0)
        wid = int(event.get("winner_id", 0) or 0)
        winner, loser = (r1, r2) if int(r1.get("id", 0) or 0) == wid else (r2, r1)
        bet = int(round(float(event.get("bet", event.get("stake", 0)) or 0)))
        rt1 = float(r1.get("rt", 0.0) or 0.0)
        rt2 = float(r2.get("rt", 0.0) or 0.0)
        et1 = float(r1.get("et", 0.0) or 0.0)
        et2 = float(r2.get("et", 0.0) or 0.0)
        total1 = rt1 + et1
        total2 = rt2 + et2
        if str(event.get("mode") or "heads_up") == "bracket":
            d1 = float(r1.get("dial_in", 0.0) or 0.0)
            d2 = float(r2.get("dial_in", 0.0) or 0.0)
            stake_text = "in a $%d bracket race" % bet if bet > 0 else "in a friendly bracket race"
            notes: list[str] = []
            if r1.get("breakout"):
                notes.append("%s broke out" % r1.get("name", "?"))
            if r2.get("breakout"):
                notes.append("%s broke out" % r2.get("name", "?"))
            if event.get("winner_reason"):
                notes.append(str(event.get("winner_reason")))
            note = (", " + "; ".join(notes)) if notes else ""
            return ("Race #%d: %s beat %s %s (dial %.3f vs %.3f%s; %.3f s, RT %.3f vs %.3f, ET %.3f vs %.3f)."
                    % (seq, winner.get("name", "?"), loser.get("name", "?"), stake_text, d1, d2, note,
                       abs((rt1 + et1 - d1) - (rt2 + et2 - d2)), rt1, rt2, et1, et2))
        stake_text = "for $%d" % bet if bet > 0 else "in a friendly race"
        return ("Race #%d: %s beat %s %s (%.3f s, RT %.3f vs %.3f, ET %.3f vs %.3f)."
                % (seq, winner.get("name", "?"), loser.get("name", "?"), stake_text,
                   abs(total1 - total2), rt1, rt2, et1, et2))

    @staticmethod
    def _rra_xml(r1: dict[str, Any], r2: dict[str, Any], bet: int, mode: str = "heads_up") -> str:
        """Race-announce card: dial-ins are -1 for heads-up, each bot's dial-in for bracket."""
        if str(mode) == "bracket":
            b1, b2 = _dial_attr(r1.get("dial_in")), _dial_attr(r2.get("dial_in"))
        else:
            b1 = b2 = "-1"
        return (
            f'<race r1id="{int(r1["id"])}" r1cid="{int(r1["car_id"])}" '
            f'r2id="{int(r2["id"])}" r2cid="{int(r2["car_id"])}" '
            f'b1="{b1}" b2="{b2}" bt="{bet}" t="30" '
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
        mode = str(event.get("mode") or "heads_up")
        bracket_txt = " bracket" if mode == "bracket" else ""
        race_s = max(0.05, float(event.get("duration_ms", 0) or 0) / 1000.0) + BOT_RACE_UNSPECTATED_MARGIN_S
        self.log("RIVALS host race #%d unspectated start: %s vs %s %s%s (%.1f s in room 1)"
                 % (seq, rec["r1"]["name"], rec["r2"]["name"],
                    ("$%d" % rec["bet"]) if rec["bet"] > 0 else "friendly", bracket_txt, race_s))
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
            pay_txt = ("for $%d%s" % (rec["bet"], bracket_txt) if rec["bet"] > 0
                       else "in a friendly%s race" % bracket_txt)
            self.log("RIVALS host race #%d unspectated finish: %s beat %s %s"
                     % (seq, rec["winner_name"], rec["loser_name"], pay_txt))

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
                    and getattr(c, "room_ready", False) and not c.bot_display_active()
                    and not c._human_race_pending()]

        def send_all(fields: list[tuple[str, Any]]) -> list["RivalsClient"]:
            sent: list["RivalsClient"] = []
            for c in live():
                if c.send_bot_race(fields):
                    sent.append(c)
            return sent

        def wait(seconds: float) -> bool:
            # Poll so a human challenge taken during the spectator view releases
            # the bot race promptly (the client is no longer a bot spectator).
            end = time.monotonic() + max(0.0, float(seconds))
            while not stop.is_set():
                if session.get("accepting"):
                    self._service_joiners(session)
                if not live():
                    return False
                if sim is not None:
                    self._lease_hold(sim)
                remaining = end - time.monotonic()
                if remaining <= 0:
                    return True
                stop.wait(min(remaining, 0.05))
            return False

        def wait_until(deadline: float) -> bool:
            # Like wait(), but wakes often enough for the launch/line HUD cues.
            while not stop.is_set():
                if session.get("accepting"):
                    self._service_joiners(session)
                if not live():
                    return False
                if sim is not None:
                    self._lease_hold(sim)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return True
                stop.wait(min(remaining, 0.02))
            return False

        if sim is not None:
            self._lease_hold(sim)
        self.log("RIVALS host race #%d spectated start: %d viewer(s) in room 1" % (seq, len(live())))
        mode = str(event.get("mode") or "heads_up")
        send_all([("ac", "RRA"), ("d", self._rra_xml(r1, r2, bet, mode))])
        self.log("RIVALS host race #%d -> RRA %s vs %s %s sc %d/%d"
                 % (seq, r1["name"], r2["name"], self._race_mode_text(mode, r1, r2, bet),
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
        playback = bot_race_playback_traces(event)
        for lane, key in ((1, "r1"), (2, "r2")):
            arr = playback.get(lane) or trace.get(key) or []
            if not arr:
                continue
            d_attr = ",".join(_short_num(v, 2) for v in arr)
            send_all([("ac", "I"), ("d", f'<i r="{lane}" t="0" d="{d_attr}"/>')])
        self.log("RIVALS host race #%d -> I traces r1 %d samples, r2 %d samples (t=0)"
                 % (seq, len(trace.get("r1") or []), len(trace.get("r2") or [])))
        t0 = time.monotonic()
        duration_s = float(event.get("duration_ms", 0) or 0) / 1000.0
        rw_at = t0 + BOT_RACE_PLAYBACK_LEAD_S + duration_s + BOT_RACE_RESULT_MARGIN_S
        # R4T starts the client RaceEngine's "sT" two-lane light sequence without the
        # player-lane raceStartTimeCB; bot_race_hud_cues adds green (hide cheer/boo),
        # per-lane launch RT and per-lane line ET/trap speed at their playback times.
        cues: list[tuple[float, int, str, list[tuple[str, Any]], dict[str, Any]]] = [
            (float(BOT_RACE_LIGHTS_DELAY_S), 0, "lights", [("ac", "R4T"), ("td", 0)], {}),
        ]
        for order, cue in enumerate(bot_race_hud_cues(event)):
            cues.append((float(cue["at"]), 1 + order, str(cue["kind"]), list(cue["fields"]), cue))
        cues.sort(key=lambda item: (item[0], item[1]))
        for at, _order, kind, fields, cue in cues:
            deadline = t0 + max(0.0, at)
            if deadline >= rw_at:
                continue
            if not wait_until(deadline):
                return
            if kind == "lights":
                send_all(fields)
                self.log("RIVALS host race #%d -> R4T lights td=0 (%.2f s after I)" % (seq, at))
            elif kind == "green":
                if send_all(fields):
                    self.log("RIVALS host race #%d -> RR green: hide spectator cheer/boo buttons (%.2f s after I)" % (seq, at))
            elif kind == "rt":
                if send_all(fields):
                    self.log("RIVALS host race #%d -> HTRT lane %d rt %s at launch (%.2f s after I)"
                             % (seq, int(cue.get("lane", 0)), cue.get("rt", "?"), at))
            elif kind == "finish":
                if send_all(fields):
                    self.log("RIVALS host race #%d -> RDONE lane %d %s at the line (%.2f s after I)"
                             % (seq, int(cue.get("lane", 0)), dict(fields).get("d", ""), at))
        if not wait_until(rw_at):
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

    @staticmethod
    def _race_mode_text(mode: str, r1: dict[str, Any], r2: dict[str, Any], bet: int) -> str:
        """Short log label: 'heads-up $100', 'bracket dials 12.798/13.460 friendly'."""
        stake = ("$%d" % bet) if bet > 0 else "friendly"
        if str(mode) == "bracket":
            return ("bracket dials %.3f/%.3f %s"
                    % (float(r1.get("dial_in") or 0.0), float(r2.get("dial_in") or 0.0), stake))
        return "heads-up %s" % stake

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
                    and client.state is not None and self.session is session
                    and not client._human_race_pending())

        def hold_wait(seconds: float) -> bool:
            end = time.monotonic() + max(0.0, float(seconds))
            while ok():
                if sim is not None:
                    self._lease_hold(sim)
                remaining = end - time.monotonic()
                if remaining <= 0:
                    return True
                stop.wait(min(remaining, 0.02))
            return False

        try:
            if not ok():
                return
            if sim is not None:
                self._lease_hold(sim)
            mode = str(event.get("mode") or "heads_up")
            if not client.send_bot_race([("ac", "RRA"), ("d", self._rra_xml(r1, r2, bet, mode))]):
                return
            self.log("RIVALS host race #%d -> joiner %s RRA %s vs %s %s (mid-race catch-up from start)"
                     % (seq, name, r1["name"], r2["name"], self._race_mode_text(mode, r1, r2, bet)))
            if not hold_wait(BOT_RACE_RRA_DELAY_S):
                return
            ro_t = int(RO_COUNTDOWN_T + round(max(0.0, float(getattr(client, "ro_load_estimate", 0.0) or 0.0))))
            if not client.send_bot_race([("ac", "RO"), ("t", ro_t)]):
                return
            self.log("RIVALS host race #%d -> joiner %s RO t=%d (intro wait %.1f s)"
                     % (seq, name, ro_t, BOT_RACE_INTRO_WAIT_S))
            if not hold_wait(BOT_RACE_INTRO_WAIT_S):
                return
            trace = event.get("trace") or {}
            playback = bot_race_playback_traces(event)
            for lane, key in ((1, "r1"), (2, "r2")):
                arr = playback.get(lane) or trace.get(key) or []
                if not arr:
                    continue
                d_attr = ",".join(_short_num(v, 2) for v in arr)
                if not client.send_bot_race([("ac", "I"), ("d", f'<i r="{lane}" t="0" d="{d_attr}"/>')]):
                    return
            self.log("RIVALS host race #%d -> joiner %s I traces r1 %d samples, r2 %d samples (catch-up from start)"
                     % (seq, name, len(trace.get("r1") or []), len(trace.get("r2") or [])))
            t0 = time.monotonic()
            duration_s = float(event.get("duration_ms", 0) or 0) / 1000.0
            rw_at = t0 + BOT_RACE_PLAYBACK_LEAD_S + duration_s + BOT_RACE_RESULT_MARGIN_S
            cues: list[tuple[float, int, str, list[tuple[str, Any]], dict[str, Any]]] = [
                (float(BOT_RACE_LIGHTS_DELAY_S), 0, "lights", [("ac", "R4T"), ("td", 0)], {}),
            ]
            for order, cue in enumerate(bot_race_hud_cues(event)):
                cues.append((float(cue["at"]), 1 + order, str(cue["kind"]), list(cue["fields"]), cue))
            cues.sort(key=lambda item: (item[0], item[1]))
            for at, _order, kind, fields, cue in cues:
                deadline = t0 + max(0.0, at)
                if deadline >= rw_at:
                    continue
                if not ok():
                    return
                remaining = deadline - time.monotonic()
                if remaining > 0 and not hold_wait(remaining):
                    return
                if not ok() or not client.send_bot_race(fields):
                    return
                if kind == "lights":
                    self.log("RIVALS host race #%d -> joiner %s R4T lights td=0" % (seq, name))
                elif kind == "green":
                    self.log("RIVALS host race #%d -> joiner %s RR green: hide spectator cheer/boo buttons (%.2f s after I)"
                             % (seq, name, at))
                elif kind == "rt":
                    self.log("RIVALS host race #%d -> joiner %s HTRT lane %d rt %s at launch (%.2f s after I)"
                             % (seq, name, int(cue.get("lane", 0)), cue.get("rt", "?"), at))
                elif kind == "finish":
                    self.log("RIVALS host race #%d -> joiner %s RDONE lane %d %s at the line (%.2f s after I)"
                             % (seq, name, int(cue.get("lane", 0)), dict(fields).get("d", ""), at))
            remaining = rw_at - time.monotonic()
            if remaining > 0 and not hold_wait(remaining):
                return
            if not ok():
                return
            # Mark the result as delivered and close the join window before sending
            # RW, so a client arriving once the result goes out waits for the next race.
            with self.lock:
                entry["rw_sent"] = True
            self._close_join_window_if_results_done(session)
            if not client.send_bot_race([("ac", "RW"), ("d", self._rw_xml(event, r1, r2))]):
                return
            wid = int(event.get("winner_id", 0) or 0)
            self.log("RIVALS host race #%d -> joiner %s RW winner %d | %s %.3f/%.3f vs %s %.3f/%.3f"
                     % (seq, name, wid, r1["name"], float(r1["rt"]), float(r1["et"]),
                        r2["name"], float(r2["rt"]), float(r2["et"])))
            self._wait(stop, BOT_RACE_RETURN_HOLD_S, sim, hold=True)
            self.log("RIVALS host race #%d joiner %s catch-up display done" % (seq, name))
        except Exception as exc:
            self.log("RIVALS host race #%d joiner %s error:" % (seq, name), repr(exc))
        finally:
            with self.lock:
                entry["rw_sent"] = True
            self._close_join_window_if_results_done(session)


def _dial_attr(value: Any) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = 0.0
    return _short_num(v, 3) if v > 0 else "-1"


def team_rivals_challenge_xml(race: dict[str, Any], sc1: int = 0, sc2: int = 0) -> str:
    """Team Rivals challenge/match card XML (TRRA / TRYRA `d`; also kept in chatObj.challengeXML)."""
    t1 = race.get("team1") or {}
    t2 = race.get("team2") or {}
    heads_up = 1 if str(race.get("mode") or "heads_up") != "bracket" else 0
    parts = [
        f'<m id="{int(race.get("id", 0) or 0)}" h="{heads_up}" r="0" b="0" '
        f'ti1="{int(t1.get("id", 0) or 0)}" ti2="{int(t2.get("id", 0) or 0)}" '
        f'sc1="{int(sc1)}" sc2="{int(sc2)}" t="30" td="0">'
    ]
    for mt in race.get("matches") or []:
        if not isinstance(mt, dict):
            continue
        a = mt.get("a") or {}
        b = mt.get("b") or {}
        parts.append(
            f'<r ai1="{int(a.get("id", 0) or 0)}" ai2="{int(b.get("id", 0) or 0)}" '
            f'aci1="{int(a.get("car_id", 0) or 0)}" aci2="{int(b.get("car_id", 0) or 0)}" '
            f'bt1="0" bt2="0" commited1="0" commited2="0"/>'
        )
    parts.append("</m>")
    return "".join(parts)


def team_rivals_tra_xml(race: dict[str, Any], match: dict[str, Any], td: int = 0) -> str:
    """One match's TRA "your match is next" XML: the two racers and their cars for racePlay."""
    a = match.get("a") or {}
    b = match.get("b") or {}
    bracket = str(race.get("mode") or "heads_up") == "bracket"
    b1 = _dial_attr(a.get("dial_in")) if bracket else "-1"
    b2 = _dial_attr(b.get("dial_in")) if bracket else "-1"
    return (
        f'<race r1id="{int(a.get("id", 0) or 0)}" r2id="{int(b.get("id", 0) or 0)}" '
        f'r1cid="{int(a.get("car_id", 0) or 0)}" r2cid="{int(b.get("car_id", 0) or 0)}" '
        f'b1="{b1}" b2="{b2}" sc1="{int(a.get("sc", 0) or 0)}" sc2="{int(b.get("sc", 0) or 0)}" '
        f't="30" td="{int(td)}"/>'
    )


def team_rivals_rw_xml(match: dict[str, Any], tt1: int, tt2: int, td: int) -> str:
    """Match result RW for the team room's onRaceResults (finish overlay on the stock race view)."""
    a = match.get("a") or {}
    b = match.get("b") or {}
    winner_side = str(match.get("winner_side") or "a")
    wid = int((a if winner_side == "a" else b).get("id", 0) or 0)
    return (
        f'<result wid="{wid}" r1id="{int(a.get("id", 0) or 0)}" r2id="{int(b.get("id", 0) or 0)}" '
        f'r1cid="{int(a.get("car_id", 0) or 0)}" r2cid="{int(b.get("car_id", 0) or 0)}" '
        f'rt1="{float(a.get("rt", 0.0) or 0.0):.3f}" rt2="{float(b.get("rt", 0.0) or 0.0):.3f}" '
        f'et1="{float(a.get("et", 0.0) or 0.0):.3f}" et2="{float(b.get("et", 0.0) or 0.0):.3f}" '
        f'ts1="{float(a.get("ts", 0.0) or 0.0):.2f}" ts2="{float(b.get("ts", 0.0) or 0.0):.2f}" '
        f'tt1="{int(tt1)}" tt2="{int(tt2)}" c1="0" c2="0" m1="0" m2="0" h1="0" h2="0" td="{int(td)}"/>'
    )


def team_rivals_trf_xml(race: dict[str, Any], win_gap: int) -> str:
    """Team result XML (TRF) shown in the stock teamRivWin screen after the last match."""
    t1 = race.get("team1") or {}
    t2 = race.get("team2") or {}
    bracket = str(race.get("mode") or "heads_up") == "bracket"
    parts = [
        f'<m id="{int(race.get("id", 0) or 0)}" wid="{int(race.get("winner_id", 0) or 0)}" '
        f'ti1="{int(t1.get("id", 0) or 0)}" ti2="{int(t2.get("id", 0) or 0)}" td="{int(win_gap)}" '
        f'm1="0" m2="0" c1="0" c2="0">'
    ]
    for mt in race.get("matches") or []:
        if not isinstance(mt, dict):
            continue
        a = mt.get("a") or {}
        b = mt.get("b") or {}
        bt1 = _short_num(float(a.get("dial_in", 0) or 0), 3) if bracket else "0"
        bt2 = _short_num(float(b.get("dial_in", 0) or 0), 3) if bracket else "0"
        parts.append(
            f'<r ai1="{int(a.get("id", 0) or 0)}" ai2="{int(b.get("id", 0) or 0)}" '
            f'aci1="{int(a.get("car_id", 0) or 0)}" aci2="{int(b.get("car_id", 0) or 0)}" '
            f'rt1="{float(a.get("rt", 0.0) or 0.0):.3f}" rt2="{float(b.get("rt", 0.0) or 0.0):.3f}" '
            f'et1="{float(a.get("et", 0.0) or 0.0):.3f}" et2="{float(b.get("et", 0.0) or 0.0):.3f}" '
            f'ts1="{float(a.get("ts", 0.0) or 0.0):.2f}" ts2="{float(b.get("ts", 0.0) or 0.0):.2f}" '
            f'bt1="{bt1}" bt2="{bt2}"/>'
        )
    parts.append("</m>")
    return "".join(parts)


class TeamRivalsDirector:
    """Host Team Rivals races in the stock client's Team Rivals Strip room (room 2, area 8).

    The player-simulation server records Team Rivals races (automatic once per economy
    cycle, or manual from the dashboard). This director polls ``GET /teams/play`` for
    new race ids and plays each one through the stock Team Rivals room protocol:

    * ``TRRA`` (challenge card with both rosters/cars) starts the room's roster announce;
    * per match: ``TRA`` (the two racers/cars) -> the client's own 9 s + match card ->
      ``I`` traces for both lanes -> ``R4T`` lights -> ``RW`` match result overlay;
    * ``TRF`` at the end -> the stock teamRivWin screen with the team result.

    A client entering the empty room gets the latest race replayed. A client entering
    while a session is live joins at the next match boundary. The Teams column lists
    only the racers fielded in the race currently playing (sent as full stock LRCU
    snapshots; cleared after the WINNING TEAM hold), never every simulated player. Races that
    end while no player is in the room are not replayed automatically; the next entry
    replays the latest one. All race data is mock simulator state.
    """

    def __init__(self, service: RivalsService, sim_getter: Callable[[], Any] | None,
                 log_fn: Callable[..., None] | None = None,
                 timings: dict[str, float] | None = None) -> None:
        self.service = service
        self._sim_getter = sim_getter
        self.log = log_fn or (lambda *parts: None)
        self.lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._host_thread: threading.Thread | None = None
        self.last_race_id: int | None = None
        self.latest_race: dict[str, Any] | None = None
        self.pending: deque[dict[str, Any]] = deque()
        self.current: dict[str, Any] | None = None
        self.hosted = 0
        self.replays = 0
        self._last_served_ids: set[int] = set()
        # Racers in the match currently playing in room 2. The stock Teams column
        # is kept to just these match racers plus any humans in the room; everyone
        # else stays out of the Team Rivals Strip room while they do another activity.
        self.active_racers: dict[int, dict[str, Any]] = {}
        self.t: dict[str, float] = dict(TEAM_RIVALS_TIMINGS)
        if timings:
            self.t.update({str(k): float(v) for k, v in timings.items()})

    # --- lifecycle ----------------------------------------------------------
    def is_running(self) -> bool:
        th = self._thread
        return bool(th is not None and th.is_alive() and not self._stop.is_set())

    def start(self) -> None:
        if self.is_running():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="team-rivals-director", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        th, hth = self._thread, self._host_thread
        self._thread = None
        self._host_thread = None
        self.pending.clear()
        if th is not None and th is not threading.current_thread():
            th.join(timeout=3.0)
        if hth is not None and hth is not threading.current_thread():
            hth.join(timeout=3.0)

    def summary(self) -> dict[str, Any]:
        with self.lock:
            return {"running": self.is_running(), "last_race_id": self.last_race_id,
                    "latest_race_id": int((self.latest_race or {}).get("id", 0) or 0),
                    "pending": len(self.pending), "current": copy.deepcopy(self.current),
                    "hosted": self.hosted, "replays": self.replays,
                    "races_logged": len(self.service.team_races_log),
                    "active_racer_ids": sorted(int(x) for x in self.active_racers)}

    def active_racers_snapshot(self) -> list[dict[str, Any]]:
        """Racers in the Team Rivals match currently playing in room 2."""
        with self.lock:
            return [copy.deepcopy(self.active_racers[k]) for k in sorted(self.active_racers)]

    @staticmethod
    def race_participants(race: dict[str, Any]) -> list[dict[str, Any]]:
        """Every racer fielded in a Team Rivals race, deduplicated in match order."""
        out: dict[int, dict[str, Any]] = {}
        for mt in (race.get("matches") or []):
            if not isinstance(mt, dict):
                continue
            for side in ("a", "b"):
                r = mt.get(side)
                if not isinstance(r, dict) or r.get("id") is None:
                    continue
                try:
                    rid = int(r["id"])
                except (TypeError, ValueError):
                    continue
                if rid <= 0 or rid in out:
                    continue
                out[rid] = {"id": rid, "name": str(r.get("name") or ""),
                            "team_id": int(r.get("team_id", 0) or 0),
                            "car_id": int(r.get("car_id", 0) or 0),
                            "model": int(r.get("model", 0) or 0),
                            "model_name": str(r.get("model_name") or ""),
                            "color": str(r.get("color") or ""), "member": True}
        return list(out.values())

    def _sync_roster(self, clients: list["RivalsClient"], entries: list[dict[str, Any]]) -> None:
        """Make room 2's Teams column show only the active match racers on these clients."""
        for c in clients:
            fn = getattr(c, "sync_team_roster", None)
            if not callable(fn):
                continue
            try:
                fn(entries)
            except Exception as exc:
                try:
                    self.log("TEAM RIVALS roster sync failed:", repr(exc))
                except Exception:
                    pass

    def _sim(self) -> Any:
        return self._sim_getter() if callable(self._sim_getter) else None

    # --- polling the simulator ---------------------------------------------
    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception as exc:
                self.log("TEAM RIVALS poll error:", repr(exc))
            self._stop.wait(max(0.05, float(self.t["poll"])))

    def poll_once(self) -> list[dict[str, Any]]:
        """Check the simulator for Team Rivals races newer than the last seen id."""
        sim = self._sim()
        if sim is None:
            return []
        try:
            tp = sim.team_play() or {}
        except Exception:
            return []
        races = [r for r in (tp.get("rivals") or []) if isinstance(r, dict) and int(r.get("id", 0) or 0) > 0]
        races.sort(key=lambda r: int(r["id"]))
        if not races:
            return []
        newest = int(races[-1]["id"])
        if self.last_race_id is None:
            # Baseline: races recorded before the mock started are not replayed on a loop;
            # the latest is kept so a player entering the room can watch it.
            self.last_race_id = newest
            self.latest_race = copy.deepcopy(races[-1])
            return []
        new = [r for r in races if int(r["id"]) > int(self.last_race_id)]
        self.last_race_id = max(int(self.last_race_id), newest)
        if not new:
            return []
        self.latest_race = copy.deepcopy(new[-1])
        with self.lock:
            self.pending.append({"race": copy.deepcopy(new[-1]), "only": None})
        self.log("TEAM RIVALS director saw new simulator race(s):", [int(r["id"]) for r in new],
                 "latest", newest)
        self._ensure_host()
        return new

    def request_replay_for(self, client: "RivalsClient") -> None:
        """A client entered the Team Rivals Strip: replay the latest race if the room is idle."""
        if self._stop.is_set() or client is None or client.closed or client.room_id != TEAM_RIVALS_ROOM_ID:
            return
        with self.lock:
            if self._host_thread is not None and self._host_thread.is_alive():
                return  # the running session picks this client up at its next match boundary
            race = self.latest_race
            if not race:
                return
            self.pending.append({"race": copy.deepcopy(race), "only": client})
        self._ensure_host()

    # --- hosting ------------------------------------------------------------
    def _client_ok(self, c: Any) -> bool:
        return bool(c is not None and not getattr(c, "closed", False)
                    and getattr(c, "room_id", None) == TEAM_RIVALS_ROOM_ID
                    and getattr(c, "state", None) is not None
                    and getattr(c, "team_room_ready", False))

    def _ready_clients(self) -> list["RivalsClient"]:
        with self.service.lock:
            room = self.service.rooms.get(TEAM_RIVALS_ROOM_ID)
            clients = list(room["clients"]) if room else []
        return [c for c in clients if self._client_ok(c)]

    def _ensure_host(self) -> None:
        with self.lock:
            th = self._host_thread
            if th is not None and th.is_alive():
                return
            th = threading.Thread(target=self._host_loop, name="team-rivals-host", daemon=True)
            self._host_thread = th
            th.start()

    def _host_loop(self) -> None:
        try:
            while not self._stop.is_set():
                with self.lock:
                    job = self.pending.popleft() if self.pending else None
                    if job is None:
                        if self._host_thread is threading.current_thread():
                            self._host_thread = None
                        return
                try:
                    self._run_job(job)
                except Exception as exc:
                    self.log("TEAM RIVALS host error:", repr(exc))
                    with self.lock:
                        self.current = None
                # A player who walked in after the last match boundary got no race:
                # queue the latest replay for them once the room is idle again.
                with self.lock:
                    if self.pending or self._stop.is_set() or self.latest_race is None:
                        continue
                    waiting = [c for c in self._ready_clients() if id(c) not in self._last_served_ids]
                    if waiting:
                        self.pending.append({"race": copy.deepcopy(self.latest_race), "only": waiting[0]})
        finally:
            with self.lock:
                if self._host_thread is threading.current_thread():
                    self._host_thread = None

    def _run_job(self, job: dict[str, Any]) -> None:
        race = job["race"]
        rid = int(race.get("id", 0) or 0)
        only = job.get("only")
        if only is not None:
            if not self._client_ok(only):
                return
            initial = [only]
        else:
            initial = self._ready_clients()
        if not initial:
            self.log("TEAM RIVALS race #%d: nobody in the Team Rivals Strip right now; "
                     "it stays available as the latest replay" % rid)
            return
        self._run_session(race, initial, replay=only is not None)

    def _team_sc(self, race: dict[str, Any]) -> tuple[int, int]:
        t1 = int((race.get("team1") or {}).get("id", 0) or 0)
        t2 = int((race.get("team2") or {}).get("id", 0) or 0)
        sc = {t1: 0, t2: 0}
        sim = self._sim()
        try:
            for tv in (sim.teams() if sim is not None else []):
                tid = int(tv.get("id", 0) or 0)
                if tid in sc:
                    sc[tid] = int(tv.get("sc", 0) or 0)
        except Exception:
            pass
        return sc.get(t1, 0), sc.get(t2, 0)

    def _run_session(self, race: dict[str, Any], initial: list["RivalsClient"], replay: bool = False) -> None:
        rid = int(race.get("id", 0) or 0)
        matches = [m for m in (race.get("matches") or []) if isinstance(m, dict)]
        participants = self.race_participants(race)
        if not matches or not participants:
            return
        stop = self._stop
        t = self.t
        started = time.time()
        state: dict[str, Any] = {"viewers": set(initial), "served": set(initial), "played": 0,
                                 "roster_set": True}
        with self.lock:
            self._last_served_ids = {id(c) for c in initial}
            self.active_racers = {int(p["id"]): p for p in participants}
            self.current = {"id": rid, "summary": str(race.get("summary") or ""), "status": "playing",
                            "match": 0, "matches": len(matches), "viewers": len(state["viewers"]),
                            "replay": bool(replay), "started_at": started,
                            "racer_ids": [int(p["id"]) for p in participants]}
        t1 = race.get("team1") or {}
        t2 = race.get("team2") or {}
        sc1, sc2 = self._team_sc(race)
        chal = team_rivals_challenge_xml(race, sc1, sc2)

        def live() -> list["RivalsClient"]:
            return [c for c in state["viewers"] if self._client_ok(c)]

        def send(fields: list[tuple[str, Any]]) -> None:
            for c in live():
                try:
                    c.send(fields)
                except Exception:
                    pass

        def wait(seconds: float) -> bool:
            end = time.monotonic() + max(0.0, float(seconds))
            while True:
                if stop.is_set() or not live():
                    return False
                rem = end - time.monotonic()
                if rem <= 0:
                    return True
                if stop.wait(min(0.1, rem)):
                    return False

        completed = False
        try:
            # Only the racers fielded in this Team Rivals race enter the Teams column
            # of the Team Rivals Strip room; everyone else stays out of the room.
            self._sync_roster(live(), participants)
            send([("ac", "TRRA"), ("d", chal), ("t", 30)])
            self.log("TEAM RIVALS race #%d%s -> TRRA %s vs %s (%d matches, %s) to %d viewer(s), %d match racer(s)"
                     % (rid, " (replay)" if replay else "", t1.get("name", "?"), t2.get("name", "?"),
                        len(matches), race.get("mode", "heads_up"), len(live()), len(participants)))
            if not wait(float(t["roster"])):
                return
            wins1 = wins2 = 0
            for i, mt in enumerate(matches):
                # New players in the room join at the next match boundary: roster card first.
                newcomers = [c for c in self._ready_clients() if c not in state["served"]]
                if newcomers:
                    for c in newcomers:
                        state["served"].add(c)
                        state["viewers"].add(c)
                    with self.lock:
                        self._last_served_ids |= {id(c) for c in newcomers}
                    # Their LRCU already includes active match racers when the session is
                    # live; sync is a no-op then and fills the list if they entered earlier.
                    self._sync_roster(newcomers, participants)
                    for c in newcomers:
                        try:
                            c.send([("ac", "TRRA"), ("d", chal), ("t", 30)])
                        except Exception:
                            pass
                    self.log("TEAM RIVALS race #%d -> %d newcomer(s) joined at match %d"
                             % (rid, len(newcomers), i + 1))
                    if not wait(float(t["attach_grace"])):
                        return
                a = mt.get("a") or {}
                b = mt.get("b") or {}
                td = wins2 - wins1
                send([("ac", "TRA"), ("d", team_rivals_tra_xml(race, mt, td))])
                with self.lock:
                    if self.current is not None and self.current.get("id") == rid:
                        self.current["match"] = i + 1
                self.log("TEAM RIVALS race #%d match %d/%d -> TRA %s vs %s"
                         % (rid, i + 1, len(matches), a.get("name", "?"), b.get("name", "?")))
                if not wait(float(t["preroll"])):
                    return
                traces = economy.race_traces(
                    {"rt": float(a.get("rt", 0.0) or 0.0), "et": max(0.01, float(a.get("et", 0.0) or 0.0))},
                    {"rt": float(b.get("rt", 0.0) or 0.0), "et": max(0.01, float(b.get("et", 0.0) or 0.0))})
                for lane, key in ((1, "r1"), (2, "r2")):
                    arr = traces.get(key) or []
                    if not arr:
                        continue
                    d_attr = ",".join(_short_num(v, 2) for v in arr)
                    send([("ac", "I"), ("d", f'<i r="{lane}" t="0" d="{d_attr}"/>')])
                self.log("TEAM RIVALS race #%d match %d -> I traces r1 %d, r2 %d samples (t=0)"
                         % (rid, i + 1, len(traces.get("r1") or []), len(traces.get("r2") or [])))
                if not wait(float(t["lights_after_traces"])):
                    return
                send([("ac", "R4T"), ("td", 0)])
                self.log("TEAM RIVALS race #%d match %d -> R4T lights td=0" % (rid, i + 1))
                duration_s = float(traces.get("duration_ms", 0) or 0) / 1000.0
                post_lights = (max(0.0, float(t["play_lead"]) - float(t["lights_after_traces"]))
                               + duration_s + float(t["margin"]))
                if not wait(post_lights):
                    return
                total_a = float(a.get("rt", 0.0) or 0.0) + float(a.get("et", 0.0) or 0.0)
                total_b = float(b.get("rt", 0.0) or 0.0) + float(b.get("et", 0.0) or 0.0)
                gap_ms = int(round(abs(total_a - total_b) * 1000.0))
                if str(mt.get("winner_side") or "a") == "a":
                    wins1 += 1
                    td_rw, tt1, tt2 = -gap_ms, gap_ms, 0
                else:
                    wins2 += 1
                    td_rw, tt1, tt2 = gap_ms, 0, gap_ms
                send([("ac", "RW"), ("d", team_rivals_rw_xml(mt, tt1, tt2, td_rw))])
                state["played"] = i + 1
                self.log("TEAM RIVALS race #%d match %d -> RW %s beat %s (%.3f vs %.3f, +%d ms)"
                         % (rid, i + 1, str((a if str(mt.get("winner_side") or "a") == "a" else b).get("name", "?")),
                            str((b if str(mt.get("winner_side") or "a") == "a" else a).get("name", "?")),
                            total_a, total_b, gap_ms))
                if not wait(float(t["match_hold"])):
                    return
            completed = True
            try:
                gap_total = int(round(abs(float(t1.get("total_time", 0.0) or 0.0)
                                          - float(t2.get("total_time", 0.0) or 0.0)) * 1000.0))
            except (TypeError, ValueError):
                gap_total = 0
            send([("ac", "TRF"), ("d", team_rivals_trf_xml(race, gap_total))])
            line = str(race.get("summary") or "Team Rivals race finished.")
            for c in live():
                try:
                    c.send_gc("Team Rivals", line, role="admin")
                except Exception:
                    pass
            self.log("TEAM RIVALS race #%d -> TRF %s (%d-%d, %d matches played)"
                     % (rid, line, wins1, wins2, state["played"]))
            wait(float(t["final_hold"]))
        finally:
            # After the WINNING TEAM hold, the match racers leave the room list so
            # only humans remain; their Team chat stays available in the chat window.
            if state.get("roster_set"):
                self._sync_roster(live(), [])
                with self.lock:
                    self.active_racers = {}
                    state["roster_set"] = False
            if state["played"] > 0:
                rec = {"race_id": rid, "summary": str(race.get("summary") or ""),
                       "started_at": started, "finished_at": time.time(),
                       "viewers": len(live()), "matches_played": int(state["played"]),
                       "completed": bool(completed), "replay": bool(replay),
                       "racer_ids": [int(p["id"]) for p in participants]}
                line = str(race.get("summary") or "Team Rivals race finished.")
                self.service.record_team_race(rec, line)
                with self.lock:
                    self.hosted += 1
                    if replay:
                        self.replays += 1
            with self.lock:
                if self.current is not None and self.current.get("id") == rid:
                    self.current = None


class RivalsClient:
    """Per-socket Rivals Strip state and message handling."""

    HANDLED = frozenset({
        "LRCR2", "CRC", "JRC", "LRC", "LRCU", "SRC", "GR", "RRQ", "RRS",
        "RO", "RR", "RIVRT", "RD", "RL", "RLVE", "S", "I",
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
        # Post-race result screen grace window (monotonic deadline). Until it passes the
        # stock finish/victory screen owns the room: no lobby RRA may replace it, and the
        # director/client watcher keeps the sim's bot-race clock on hold.
        self.human_result_until = 0.0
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
        # Team Rivals Strip room (room 2, area 8): the stock TEAMR room's chat window
        # carries the player's simulator team chat room and election notices/commands.
        self.team_room_ready = False
        # Simulated match racers currently listed in this client's room-2 user list;
        # sync_team_roster replaces the list with a full LRCU snapshot only when it changes.
        self.team_roster_ids: set[int] = set()
        self.team_chat_tid = 0
        self.team_chat_name = ""
        self._team_stop: threading.Event | None = None
        self._team_thread: threading.Thread | None = None
        self._team_last_msg_id = 0
        self._team_primed = False
        self._team_election_sig: dict[int, tuple] = {}
        self._team_election_hist_seen: set[int] = set()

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
        self.human_result_until = 0.0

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
        """True while the human owns the room: an active race or its result screen."""
        p = self.pending
        if p is not None and not p.get("finished"):
            return True
        return time.monotonic() < float(self.human_result_until or 0.0)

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
        sent_idents = [(n["key"], int(n["seq"])) for n in sent]
        desired_idents = [(n["key"], int(n["seq"])) for n in desired]
        if sent_idents == desired_idents:
            return
        sent_idset = set(sent_idents)
        desired_idset = set(desired_idents)
        # If the surviving nodes keep their order and new nodes only join at the tail,
        # remove dropped identities and append the new ones (no need to rebuild).
        # Identity includes the race sequence: the client drops a row locally when
        # its RRA starts, so the same pair queued again with a new seq must be
        # re-announced (RLFT + RN) instead of being treated as already shown.
        kept_sent = [n for n in sent if (n["key"], int(n["seq"])) in desired_idset]
        kept_idents = [(n["key"], int(n["seq"])) for n in kept_sent]
        if desired_idents[:len(kept_idents)] == kept_idents:
            for node in sent:
                if (node["key"], int(node["seq"])) not in desired_idset:
                    self._send_queue_remove(node)
            for node in desired:
                if (node["key"], int(node["seq"])) not in sent_idset:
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
        return (not stop.is_set() and not self.closed and self.room_id == 1
                and self.state is not None and not self._human_race_pending())

    def _run_bot_race_display(self, event: dict[str, Any], stop: threading.Event) -> None:
        """Display one bot-vs-bot race in this human's client using the spectator pathway."""
        seq = int(event.get("seq", 0) or 0)
        try:
            r1 = event["r1"]
            r2 = event["r2"]
            bet = int(round(float(event.get("bet", event.get("stake", 0)) or 0)))
            mode = str(event.get("mode") or "heads_up")
            if not self._bot_display_ok(stop):
                return
            d_rra = RivalsRaceDirector._rra_xml(r1, r2, bet, mode)
            if not self.send_bot_race([("ac", "RRA"), ("d", d_rra)]):
                return
            self.log("RIVALS bot race #%d -> RRA %s vs %s %s sc %d/%d"
                     % (seq, r1["name"], r2["name"], RivalsRaceDirector._race_mode_text(mode, r1, r2, bet),
                        int(r1.get("sc_before", 0)), int(r2.get("sc_before", 0))))
            if stop.wait(BOT_RACE_RRA_DELAY_S) or not self._bot_display_ok(stop):
                return
            # RO makes the client's Rivals room play the race-announce intro and then
            # attach racePlay; neither bot matches the human, so racePlay enters its
            # built-in two-car spectator mode. The observed t is not used while watching.
            ro_t = int(RO_COUNTDOWN_T + round(max(0.0, float(self.ro_load_estimate))))
            if not self.send_bot_race([("ac", "RO"), ("t", ro_t)]):
                return
            self.log("RIVALS bot race #%d -> RO t=%d (intro wait %.1f s)"
                     % (seq, ro_t, BOT_RACE_INTRO_WAIT_S))
            if stop.wait(BOT_RACE_INTRO_WAIT_S) or not self._bot_display_ok(stop):
                return
            trace = event.get("trace") or {}
            playback = bot_race_playback_traces(event)
            for lane, key in ((1, "r1"), (2, "r2")):
                arr = playback.get(lane) or trace.get(key) or []
                if not arr:
                    continue
                d_attr = ",".join(_short_num(v, 2) for v in arr)
                if not self.send_bot_race([("ac", "I"), ("d", f'<i r="{lane}" t="0" d="{d_attr}"/>')]):
                    return
            self.log("RIVALS bot race #%d -> I traces r1 %d samples, r2 %d samples (t=0)"
                     % (seq, len(trace.get("r1") or []), len(trace.get("r2") or [])))
            t0 = time.monotonic()
            duration_s = float(event.get("duration_ms", 0) or 0) / 1000.0
            rw_at = t0 + BOT_RACE_PLAYBACK_LEAD_S + duration_s + BOT_RACE_RESULT_MARGIN_S
            # R4T starts the client RaceEngine's "sT" two-lane tree sequence
            # (amber 1 -> amber 2 -> amber 3 -> green at 0.5 s steps) without
            # raceStartTimeCB, so spectator mode never raises the racing progress
            # gauge. bot_race_hud_cues adds the green cheer/boo hide, per-lane launch
            # RT and per-lane line ET + trap speed at their playback times.
            cues: list[tuple[float, int, str, list[tuple[str, Any]], dict[str, Any]]] = [
                (float(BOT_RACE_LIGHTS_DELAY_S), 0, "lights", [("ac", "R4T"), ("td", 0)], {}),
            ]
            for order, cue in enumerate(bot_race_hud_cues(event)):
                cues.append((float(cue["at"]), 1 + order, str(cue["kind"]), list(cue["fields"]), cue))
            cues.sort(key=lambda item: (item[0], item[1]))
            for at, _order, kind, fields, cue in cues:
                deadline = t0 + max(0.0, at)
                if deadline >= rw_at:
                    continue
                if not self._bot_display_ok(stop):
                    return
                remaining = deadline - time.monotonic()
                if remaining > 0 and stop.wait(remaining):
                    return
                if not self._bot_display_ok(stop) or not self.send_bot_race(fields):
                    return
                if kind == "lights":
                    self.log("RIVALS bot race #%d -> R4T lights td=0 (%.2f s after I)" % (seq, at))
                elif kind == "green":
                    self.log("RIVALS bot race #%d -> RR green: hide spectator cheer/boo buttons (%.2f s after I)" % (seq, at))
                elif kind == "rt":
                    self.log("RIVALS bot race #%d -> HTRT lane %d rt %s at launch (%.2f s after I)"
                             % (seq, int(cue.get("lane", 0)), cue.get("rt", "?"), at))
                elif kind == "finish":
                    self.log("RIVALS bot race #%d -> RDONE lane %d %s at the line (%.2f s after I)"
                             % (seq, int(cue.get("lane", 0)), dict(fields).get("d", ""), at))
            remaining = rw_at - time.monotonic()
            if remaining > 0 and stop.wait(remaining):
                return
            if not self._bot_display_ok(stop):
                return
            wid = int(event.get("winner_id", 0) or 0)
            d_rw = RivalsRaceDirector._rw_xml(event, r1, r2)
            if not self.send_bot_race([("ac", "RW"), ("d", d_rw)]):
                return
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
        self.team_room_ready = False
        self._stop_team_room()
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

    def send_bot_race(self, fields: list[tuple[str, Any]]) -> bool:
        """Send a bot-race spectator message unless the human has taken the room for a race.

        The check and the send happen under the per-client send lock; on_rrq claims
        the client (sets pending) under the same lock, so no stale bot-race message
        can slip in after the human challenge is accepted.
        """
        if self.closed:
            return False
        with self.send_lock:
            if self.closed or self._human_race_pending():
                return False
            try:
                self._send_props(fields)
                return True
            except Exception as exc:
                self.log("RIVALS send failed:", repr(exc))
                return False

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
        self._stop_team_room()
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

    # --- Team Rivals Strip room: team chat + elections in the stock chat window ---
    def _stop_team_room(self) -> None:
        ev = self._team_stop
        self._team_stop = None
        if ev is not None:
            ev.set()
        self._team_thread = None

    def _sync_team_membership(self) -> int:
        st = self.state
        if st is None:
            return 0
        try:
            st.reconcile_team()
        except Exception:
            pass
        tid = int(getattr(st, "team_id", 0) or 0)
        self.team_chat_tid = tid if tid > 0 else 0
        self.team_chat_name = str(getattr(st, "team_name", "") or "") if tid > 0 else ""
        return self.team_chat_tid

    def _team_action(self, sim: Any, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            res = sim.team_action(action, payload)
            return res if isinstance(res, dict) else {"ok": False, "code": 0}
        except Exception as exc:
            self.log("RIVALS team action failed:", action, repr(exc))
            return {"ok": False, "code": 0}

    def _begin_team_room(self) -> None:
        self._stop_team_room()
        self._sync_team_membership()
        self._team_primed = False
        self._team_last_msg_id = 0
        self._team_election_sig = {}
        self._team_election_hist_seen = set()
        ev = threading.Event()
        self._team_stop = ev
        th = threading.Thread(target=self._team_room_loop, args=(ev,), name="team-room-chat", daemon=True)
        self._team_thread = th
        th.start()

    def _team_room_loop(self, ev: threading.Event) -> None:
        # Let the client finish checkForData (users -> teamInfo -> chat window) first.
        if ev.wait(1.1):
            return
        while not ev.is_set() and not self.closed:
            if self.room_id != TEAM_RIVALS_ROOM_ID:
                break
            sim = getattr(self.state, "sim", None) if self.state is not None else None
            tp = None
            if sim is not None:
                try:
                    tp = sim.team_play()
                except Exception:
                    tp = None
            if isinstance(tp, dict):
                try:
                    self._team_room_tick(tp, first=not self._team_primed)
                    self._team_primed = True
                except Exception as exc:
                    self.log("RIVALS team room tick failed:", repr(exc))
            ev.wait(TEAM_CHAT_POLL_S)

    def _send_team_chat_line(self, m: dict[str, Any]) -> None:
        name = str(m.get("name") or "?")
        text = str(m.get("text") or "")
        if not text:
            return
        self.send_gc(name, text, role="member")

    def _team_room_tick(self, tp: dict[str, Any], first: bool = False) -> None:
        tid = self.team_chat_tid
        if tid <= 0:
            tid = self._sync_team_membership()
        if tid <= 0:
            if first:
                self.send_gc("Team Rivals", "You are not on a team yet. Join or create one from Team HQ; this chat window then carries your team's room chat and elections.",
                             role="admin")
            return
        room = next((r for r in (tp.get("chat_rooms") or [])
                     if int(r.get("team_id", 0) or 0) == tid), None)
        name = self.team_chat_name or str((room or {}).get("team_name") or "your team")
        msgs = [m for m in ((room or {}).get("messages") or []) if isinstance(m, dict)]
        if first:
            self.send_gc("Team Rivals", "Team chat: %s. Type here to talk to your team. Commands: 'vote <name>' votes in an open team election, 'call election' opens one, 'election' shows candidates and tally." % name,
                         role="admin")
            for m in msgs[-TEAM_CHAT_HISTORY_LINES:]:
                self._send_team_chat_line(m)
            self._team_last_msg_id = max([int(m.get("id", 0) or 0) for m in msgs] + [0])
            for h in ((tp.get("elections") or {}).get("history") or []):
                if int(h.get("team_id", 0) or 0) == tid:
                    self._team_election_hist_seen.add(int(h.get("id", 0) or 0))
        else:
            new_msgs = [m for m in msgs if int(m.get("id", 0) or 0) > self._team_last_msg_id]
            new_msgs.sort(key=lambda m: int(m.get("id", 0) or 0))
            for m in new_msgs:
                self._send_team_chat_line(m)
            if new_msgs:
                self._team_last_msg_id = max(self._team_last_msg_id,
                                             max(int(m.get("id", 0) or 0) for m in new_msgs))
        self._team_room_elections(tp, tid, name, first)

    def _team_room_elections(self, tp: dict[str, Any], tid: int, name: str, first: bool) -> None:
        elections = tp.get("elections") or {}
        active_list = [e for e in (elections.get("active") or []) if int(e.get("team_id", 0) or 0) == tid]
        active = active_list[0] if active_list else None
        if active is not None:
            eid = int(active.get("id", 0) or 0)
            counts = tuple((str(c.get("aid")), int(c.get("votes", 0) or 0)) for c in (active.get("candidates") or []))
            sig = (int(active.get("votes_cast", 0) or 0), counts)
            prev = self._team_election_sig.get(eid)
            if prev is None:
                cands = ", ".join(str(c.get("name") or "?") for c in (active.get("candidates") or []))
                self.send_gc("Team election", "Election #%d is open for %s. Candidates: %s. Closes in %d s." % (
                    eid, name, cands, int(active.get("closes_in", 0) or 0)), role="admin")
                self.send_gc("Team election", "Type 'vote <name>' in this chat to cast or change your vote. Type 'election' for the live tally.",
                             role="admin")
                self._team_election_sig[eid] = sig
            elif prev != sig:
                tally = ", ".join("%s %d" % (c.get("name"), int(c.get("votes", 0) or 0))
                                  for c in (active.get("candidates") or []))
                self.send_gc("Team election", "Election #%d tally: %s (%d/%d voted, %d s left)." % (
                    eid, tally, int(active.get("votes_cast", 0) or 0), int(active.get("eligible", 0) or 0),
                    int(active.get("closes_in", 0) or 0)), role="admin")
                self._team_election_sig[eid] = sig
        for h in (elections.get("history") or []):
            if int(h.get("team_id", 0) or 0) != tid:
                continue
            hid = int(h.get("id", 0) or 0)
            if hid in self._team_election_hist_seen:
                continue
            self._team_election_hist_seen.add(hid)
            self._team_election_sig.pop(hid, None)
            winner = str(h.get("winner_name") or "?")
            votes_cast = int(h.get("votes_cast", 0) or 0)
            if bool(h.get("leader_changed")) and h.get("previous_leader_name"):
                self.send_gc("Team election", "Election #%d result: %s is the new leader of %s, replacing %s (%d votes cast)." % (
                    hid, winner, name, h.get("previous_leader_name"), votes_cast), role="admin")
            else:
                self.send_gc("Team election", "Election #%d result: %s stays leader of %s (%d votes cast)." % (
                    hid, winner, name, votes_cast), role="admin")

    def _team_election_help(self) -> None:
        self.send_gc("Team Rivals", "Team chat commands: type a message to talk to your team; 'vote <candidate>' votes in the open team election; 'call election' opens one; 'election' shows candidates and the tally.",
                     role="admin")

    def _team_vote_command(self, sim: Any, tid: int, aid: str, target: str) -> None:
        try:
            tp = sim.team_play()
        except Exception:
            tp = {}
        active = next((e for e in ((tp.get("elections") or {}).get("active") or [])
                       if int(e.get("team_id", 0) or 0) == tid), None)
        if active is None:
            self.send_gc("Team election", "No team election is open. Type 'call election' to open one.", role="admin")
            return
        cands = active.get("candidates") or []
        want = target.strip().lower()
        match = next((c for c in cands if str(c.get("aid")) == target.strip()), None)
        if match is None and want:
            exact = [c for c in cands if str(c.get("name", "")).lower() == want]
            prefix = [c for c in cands if str(c.get("name", "")).lower().startswith(want)]
            match = exact[0] if len(exact) == 1 else (prefix[0] if len(prefix) == 1 else None)
        if match is None:
            self.send_gc("Team election", "Candidates: " + ", ".join(str(c.get("name")) for c in cands) + ". Type 'vote <name>'.",
                         role="admin")
            return
        res = self._team_action(sim, "election_vote", {"tid": tid, "actor": aid, "candidate": match.get("aid")})
        code = int(res.get("code", 0) or 0)
        if code == 1:
            self.send_gc("Team election", "Vote recorded for %s in election #%d. Type 'vote <name>' again to change it until the election closes." % (
                match.get("name"), int(active.get("id", 0) or 0)), role="admin")
        elif code == -2:
            self.send_gc("Team election", "That election just closed.", role="admin")
        else:
            self.send_gc("Team election", "Vote not accepted (you must be a team member and the candidate must be on your team).",
                         role="admin")

    def _team_room_src(self, msg: str) -> None:
        text = " ".join(str(msg or "").split())
        if not text:
            return
        tid = self.team_chat_tid or self._sync_team_membership()
        if tid <= 0:
            self.send_gc("Team Rivals", "You are not on a team yet. Only team members can use team chat and vote in team elections.",
                         role="admin")
            return
        aid = self.aid_value()
        uname = str(getattr(self.state, "username", "Tester") or "Tester")
        sim = getattr(self.state, "sim", None) if self.state is not None else None
        if sim is None:
            return
        low = text.lower()
        if low in ("call election", "start election", "call team election"):
            res = self._team_action(sim, "election_start", {"tid": tid, "actor": aid, "name": uname})
            code = int(res.get("code", 0) or 0)
            if code == 1:
                e = res.get("election") or {}
                self.send_gc("Team election", "Election #%d opened for %s. Type 'vote <name>' to vote." % (
                    int(e.get("id", 0) or 0), self.team_chat_name or "your team"), role="admin")
            elif code == -1:
                self.send_gc("Team election", "An election is already open for your team. Type 'election' for candidates and the tally.",
                             role="admin")
            else:
                self.send_gc("Team election", "Could not open an election (you must be a team member and the team needs at least two members).",
                             role="admin")
            return
        if low in ("election", "election status", "tally"):
            try:
                tp = sim.team_play()
            except Exception:
                tp = {}
            active = next((e for e in ((tp.get("elections") or {}).get("active") or [])
                           if int(e.get("team_id", 0) or 0) == tid), None)
            if active is None:
                self.send_gc("Team election", "No team election is open. Type 'call election' to open one.", role="admin")
                return
            tally = ", ".join("%s (%d)" % (c.get("name"), int(c.get("votes", 0) or 0))
                              for c in (active.get("candidates") or []))
            self.send_gc("Team election", "Election #%d: %s. %d/%d voted, %d s left. Type 'vote <name>'." % (
                int(active.get("id", 0) or 0), tally, int(active.get("votes_cast", 0) or 0),
                int(active.get("eligible", 0) or 0), int(active.get("closes_in", 0) or 0)), role="admin")
            return
        if low.startswith("vote "):
            self._team_vote_command(sim, tid, aid, text[5:].strip())
            return
        if low in ("help", "?", "team help"):
            self._team_election_help()
            return
        res = self._team_action(sim, "chat", {"tid": tid, "aid": aid, "name": uname, "text": text})
        code = int(res.get("code", 1) or 0) if isinstance(res, dict) else 1
        if code != 1:
            reasons = {0: "team not found", -1: "you are not a member of that team", -2: "empty message"}
            self.send_gc("Team Rivals", "Team chat error: " + reasons.get(code, "could not post"), role="admin")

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
        active_team = 0
        team_director = self.service.team_director
        if team_director is not None and hasattr(team_director, "active_racers_snapshot"):
            active_team = len(team_director.active_racers_snapshot())
        all_rooms = self.service.rooms_snapshot()
        rooms = [r for r in all_rooms
                 if want_type is not None and int(r.get("rt", 5)) == want_type]
        nodes = []
        for r in rooms:
            human = len(self.service.room_clients(r))
            if int(r.get("rt", 5)) == 8:
                # Team Rivals Strip only holds humans plus the racers in the match
                # currently playing; nobody is listed in the room between matches.
                rc = human + active_team if int(r["id"]) == TEAM_RIVALS_ROOM_ID else human
            else:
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
        self._stop_team_room()
        self.team_room_ready = False
        self.team_roster_ids = set()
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
        if int(room.get("rt", 5) or 5) == 8:
            # The stock TEAMR room controller asks GTR (team-rivals queue) once its
            # room frame is up; the users list is pushed from on_gtr then.
            return
        if self.room_id == 1:
            self._ensure_bot_watch()

    def on_lrc(self, fields: list[str]) -> None:
        self._stop_bot_activity()
        self._stop_staging(self.pending)
        self._stop_team_room()
        self.team_room_ready = False
        self.team_roster_ids = set()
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

    @staticmethod
    def _user_xml(attrs: dict[str, Any], ul: int | None = None) -> str:
        extra = f' ul="{int(ul)}"' if ul is not None else ""
        return (f'<u i="{attrs["i"]}" un="{_attr(attrs["un"])}" ti="{int(attrs["ti"])}" '
                f'ms="{attrs["ms"]}" iv="0" tf="0" tid="{int(attrs["tid"])}"{extra}/>')

    def _sim_user_attrs(self, p: dict[str, Any]) -> dict[str, Any]:
        b_ti = int(p.get("team_id", 0) or 0)
        return {"i": str(int(p["id"])), "un": str(p.get("name") or ""), "ti": b_ti,
                "ms": MEMBER_STATUS_BY_ROLE[player_chat_role(p)], "tid": b_ti}

    def _sim_roster_source(self, room: dict[str, Any]) -> list[dict[str, Any]]:
        """Simulated players the stock user list shows for this room.

        Rivals Strip (room 1) lists only bots whose single activity this cycle is
        rivals (the lobby set). Team Rivals Strip (room 2) lists only the racers
        fielded in the Team Rivals race currently playing; the room is empty
        between matches. No room lists every simulated racer or tournament bots.
        """
        try:
            if int(room["id"]) == 1:
                return self.sim_players()
            if int(room["id"]) == TEAM_RIVALS_ROOM_ID:
                director = self.service.team_director
                if director is not None and hasattr(director, "active_racers_snapshot"):
                    return [dict(p) for p in director.active_racers_snapshot()]
        except Exception:
            return []
        return []

    def _room_user_parts(self, room: dict[str, Any],
                         sim_entries: list[dict[str, Any]] | None = None) -> tuple[list[str], list[dict[str, Any]]]:
        entries: list[str] = []
        sim_seen: list[dict[str, Any]] = []
        seen: set[str] = set()
        for c in self.service.room_clients(room):
            if c.state is None:
                continue
            uid = c.aid_value()
            if uid in seen:
                continue
            seen.add(uid)
            # Milestone 31: real in-game teams fill the room's Teams column; ti="0"
            # puts a racer under Individuals.
            h_ti = int(getattr(c.state, "team_id", 0) or 0)
            entries.append(self._user_xml({
                "i": uid, "un": str(getattr(c.state, "username", "Tester")),
                "ti": h_ti, "ms": MEMBER_STATUS_BY_ROLE[state_chat_role(c.state)], "tid": h_ti,
            }))
        source = self._sim_roster_source(room) if sim_entries is None else sim_entries
        for p in source:
            try:
                uid = str(int(p["id"]))
            except (KeyError, TypeError, ValueError):
                continue
            if uid in seen:
                continue
            seen.add(uid)
            entries.append(self._user_xml(self._sim_user_attrs(p)))
            sim_seen.append(p)
        return entries, sim_seen

    def users_xml(self, room: dict[str, Any]) -> str:
        entries, _ = self._room_user_parts(room)
        return "<users>" + "".join(entries) + "</users>"

    def send_users(self, room: dict[str, Any]) -> None:
        entries, sim_entries = self._room_user_parts(room)
        self.send([("ac", "LRCU"), ("d", "<users>" + "".join(entries) + "</users>")])
        if int(room.get("id", 0) or 0) == TEAM_RIVALS_ROOM_ID:
            self.team_roster_ids = {int(p["id"]) for p in sim_entries}

    def sync_team_roster(self, entries: list[dict[str, Any]]) -> None:
        """Replace this room's stock user list with a full LRCU snapshot (room 2).

        The stock client's UCU handler moves nodes out of a temporary XML tree while
        iterating its live childNodes list, so a multi-user UCU message silently skips
        every second user (and one-at-a-time UCU calls can leave its team lookup XML
        empty). A fresh LRCU replaces userListXML in one piece and lets the room's own
        CB_listUsers/teamInfo path rebuild the Teams column cleanly. Only sends when
        the desired set differs from what this client already lists, so a client that
        entered mid-race with the active roster in its LRCU gets no duplicate update.
        """
        if self.closed or self.room_id != TEAM_RIVALS_ROOM_ID:
            return
        sims: list[dict[str, Any]] = []
        for p in (entries or []):
            try:
                rid = int(p["id"])
            except (KeyError, TypeError, ValueError):
                continue
            if rid > 0:
                sims.append(p)
        desired = {int(p["id"]) for p in sims}
        if desired == self.team_roster_ids:
            return
        room = self.service.room(TEAM_RIVALS_ROOM_ID)
        if room is None:
            return
        parts, sim_used = self._room_user_parts(room, sim_entries=sims)
        self.send([("ac", "LRCU"), ("d", "<users>" + "".join(parts) + "</users>")])
        self.team_roster_ids = {int(p["id"]) for p in sim_used}
        if self.team_roster_ids:
            self.log("RIVALS room 2 roster -> LRCU active match racers", sorted(self.team_roster_ids))
        else:
            self.log("RIVALS room 2 roster -> LRCU only humans (match racers cleared)")

    def on_lrcu(self, fields: list[str]) -> None:
        room = self.service.room(self.room_id or 1) or self.service.default_room()
        self.service.add_client(room, self)
        self.room_id = int(room["id"])
        self.send_users(room)
        if int(room.get("rt", 5)) == 8:
            self.room_ready = True
            return
        if self.room_id == 1:
            self._ensure_bot_watch()

    def on_gr(self, fields: list[str]) -> None:
        """GETRIVALS: the Rivals room has finished opening and asks who is queued."""
        if self.room_id is None:
            room = self.service.default_room()
            self.room_id = int(room["id"])
            self.service.add_client(room, self)
        room = self.service.room(self.room_id) or self.service.default_room()
        rt = int(room.get("rt", 5) or 5)
        # Users first so the client has Lookup names ready when the queue arrives.
        self.send_users(room)
        if rt == 8:
            # Team Rivals Strip room: the TEAMR client controller waits for LRCU (users
            # -> teaminfo) and the GTR reply (team-rivals queue), not the Rivals LR.
            self.room_ready = True
            self.log("RIVALS GR (Team Rivals room", room["id"], ") -> sent", len(self.service.room_clients(room)), "human(s)")
            return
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
        if int(room.get("rt", 5) or 5) == 8:
            # Team Rivals Strip room chat window = the player's team chat room, plus
            # team election commands, all applied to the simulator.
            self._team_room_src(msg)
            return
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
        players = self.sim_players()
        bot = next((p for p in players if int(p["id"]) == opp_uid), None)
        if bot is None:
            reject(-3, f"sim player {opp_uid} not in room")
            return
        # Milestone 49 queue rule (user-confirmed): a simulated player is booked into
        # exactly one pending race (heads-up or bracket), and cannot accept a new
        # challenge while it is already queued or racing. Only an idle spectator
        # (not queued, not racing) accepts; after racing the human it joins the race
        # queue (rivals_queue_after in /match) and the oldest free queued bot steps
        # back out to spectate. Rejected challenges are not "in line" for the client.
        if bot.get("racing"):
            reject(-1, f"opponent {bot['name']} is racing (race #{bot.get('racing_seq', '?')})")
            return
        if bot.get("in_queue") or not bot.get("spectating", False):
            reject(-1, f"opponent {bot['name']} is already queued for a race")
            return
        was_watching = self.bot_race_busy()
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
        elif bet != 0:
            reject(-6, "invalid bet")
            return
        # Milestone 52 (server owner rule): pink slips and money bets over $999 need
        # 5,000 Street Credit on BOTH sides. Simulated players are held to the same
        # rule as the human. The codes are the stock client's chatRIVRequestCB texts:
        # -18/-20 challenger/opponent on pink slips, -22/-24 on a bet over $999.
        human_sc = max(0, int(getattr(self.state, "sc", 0) or 0))
        bot_sc = max(0, int(bot.get("sc", 0) or 0))
        gate = streetcred.stake_gate(bet, human_sc, bot_sc)
        if gate:
            reject(gate, f"{streetcred.STAKE_GATE_TEXT[gate]} (challenger SC {human_sc}, opponent SC {bot_sc})")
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
        # Stop any legacy per-client bot-race display and claim the client for the
        # human race under the send lock, so the race director's send_bot_race (and
        # the joiner thread) stop immediately instead of sending leftover bot-race
        # messages (R4T/RW) over the human challenge.
        self._stop_bot_display()
        with self.send_lock:
            self.pending = race
            self.human_result_until = 0.0
        # Success is silent on the client (s=0 hits the default no-op); errors use negative codes.
        self.send([("ac", "RRQ"), ("s", 0)])
        status = "spectating" if bot.get("spectating") else "queued"
        if was_watching:
            self.log("RIVALS RRQ -> challenge", bot["name"], "(" + status + ")",
                     "car", my_car, "vs", bot["car_id"], "mode", race["mode"], "bet", bet,
                     "dial-ins", human_dial, bot_dial, "- interrupting bot race view")
        else:
            self.log("RIVALS RRQ -> challenge", bot["name"], "(" + status + ")",
                     "car", my_car, "vs", bot["car_id"], "mode", race["mode"], "bet", bet,
                     "dial-ins", human_dial, bot_dial)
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
        # RD^et^ts^pD^vD^rD^hD^eD^oD^fD^cD^... : the stock RaceEngine's own damage telemetry
        # (piston, valve, rod, head gasket, block, oil, oil filter, coolant percentages).
        wear: dict[str, float] = {}
        for idx, key in enumerate(("pd", "vd", "rd", "hd", "bd", "od", "fd", "cd")):
            try:
                val = float(fields[3 + idx]) if len(fields) > 3 + idx else 0.0
            except (TypeError, ValueError):
                val = 0.0
            if val > 0 and val == val:      # skip NaN
                wear[key] = val
        race["human_wear"] = wear
        # RD^et^ts^pD..cD^nR^rG^... : fields[11] is nitrous remaining (nR) from RaceEngine.
        try:
            nr_val = float(fields[11]) if len(fields) > 11 else None
        except (TypeError, ValueError):
            nr_val = None
        if nr_val is not None and nr_val == nr_val and nr_val >= 0:
            race["human_nitrous"] = nr_val
        self.log("RIVALS RD(human) -> et", et, "ts", ts, "rt", race.get("human_rt"), "reported wear", wear,
                 "nitrous left", race.get("human_nitrous"))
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
            pink_car = next((c for c in state.cars if int(c.i) == int(race["human_car"])), None)
        bot_sc_before = max(0, int(bot.get("sc", 0)))
        payload: dict[str, Any] = {
            "opponent_id": int(bot["id"]), "player_rt": float(human_rt), "player_et": et, "mode": mode,
            # Street Credit uses the same symmetric rule for both racers; player-sim
            # scores the match, updates the opponent's stored SC, and returns both deltas.
            # rivals_queue_after adds a spectating lobby bot to the race queue afterwards.
            "street_cred": True, "player_sc": human_sc_before, "bet": bet, "crowd": watchers,
            "rivals_queue_after": True,
        }
        if mode == "bracket":
            payload["player_bt"] = float(race["human_dial"])
        if bet == -1 and pink_car is not None:
            # Pink slips: if the bot wins the human's car, the sim adds this actual
            # model/colour to the bot's garage list (not just the cars_owned count).
            payload["player_car"] = {
                "model": int(pink_car.model), "name": str(pink_car.name or ""),
                "color": str(pink_car.color or ""),
            }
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
        bot_et_shown = float(outcome.get("opponent_et", bot.get("et", 0.0)) or 0.0)
        bot_ts_shown = float(outcome.get("opponent_ts", bot.get("ts", 0.0)) or 0.0)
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
            # Persist this race's wear on the car the player drove (if it is still in the garage).
            wear_car = next((c for c in state.cars if int(c.i) == human_car_id), None)
            if wear_car is not None:
                nitrous_used = state.apply_reported_nitrous(wear_car, race.get("human_nitrous"))
                added_wear = state.apply_race_wear(wear_car, race.get("human_wear"), nitrous_used=nitrous_used)
                n_after = state.car_nitrous_state(wear_car)
                self.log("RIVALS wear car", human_car_id, "added", added_wear, "now", state.car_wear_values(wear_car),
                         "nitrous used", nitrous_used, "left", round(float(n_after["remaining"]), 2))
        m1 = -m2
        wid = human_uid_i if win else bot_uid
        d = (
            f'<result wid="{wid}" r1id="{bot_uid}" r2id="{human_uid_i}" '
            f'r1cid="{int(bot["car_id"])}" r2cid="{human_car_id}" '
            f'rt1="{float(bot["rt"]):.3f}" rt2="{float(human_rt):.3f}" '
            f'et1="{bot_et_shown:.3f}" et2="{float(et):.3f}" '
            f'ts1="{bot_ts_shown:.2f}" ts2="{float(ts):.2f}" '
            f'c1="{int(bot_sc_delta)}" c2="{int(human_sc_delta)}" m1="{int(m1)}" m2="{int(m2)}" h1="0" h2="0"/>'
        )
        # Keep the stock human finish/victory screen on the client before any lobby bot
        # race may be announced. The director and the client watcher both treat
        # _human_race_pending() as room-busy, so this holds the next RRA and the sim's
        # bot-race clock for the same post-result window as a spectated bot race.
        result_hold_s = max(0.0, float(BOT_RACE_RETURN_HOLD_S))
        self.human_result_until = time.monotonic() + result_hold_s
        self.send([("ac", "RW"), ("d", d)])
        self.log("RIVALS result hold -> human finish screen kept for %.1f s before next bot race" % result_hold_s)
        bot_wallet_note = ""
        if "opponent_wallet_after" in outcome:
            bot_wallet_note = (f"bot wallet {outcome.get('opponent_wallet_before')} -> "
                               f"{outcome.get('opponent_wallet_after')} (b_delta {outcome.get('opponent_wallet_delta', 0)})")
        if "opponent_cars_after" in outcome:
            bot_wallet_note += (f" | bot cars {outcome.get('opponent_cars_before')} -> "
                                f"{outcome.get('opponent_cars_after')} (b_delta {outcome.get('opponent_cars_delta', 0)})")
        if "opponent_nitrous_used" in outcome:
            bot_wallet_note += (f" | bot nitrous used {outcome.get('opponent_nitrous_used')} lb "
                                f"(left {outcome.get('opponent_nitrous_left')})")
        if isinstance(outcome.get("rivals_queue_ids"), list):
            queued_after = [int(x) for x in outcome.get("rivals_queue_ids") or []]
            self.log("RIVALS queue after human race ->", bot["name"],
                     "now in the race queue" if outcome.get("rivals_in_queue") else "is spectating",
                     queued_after)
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
        self.human_result_until = 0.0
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
        room = self.service.room(self.room_id or 1)
        if room is not None and int(room.get("rt", 5) or 5) == 8:
            # Team Rivals Strip room ready: GTR asks for the team-rivals queue (empty
            # here; races are pushed by the team rivals director). Start the room chat
            # (team chat + election notices) and replay the latest race if the room is idle.
            self.send([("ac", "GTR"), ("d", "<queue></queue>")])
            self.room_ready = True
            self.team_room_ready = True
            # Push the users list now that the TEAMR room frame exists: chatListUsersCB ->
            # CB_listUsers -> teamInfo -> checkForData builds the Teams/Individuals list,
            # the chat window and the waiting container.
            self.timer(0.15, self.send_users, room)
            self._begin_team_room()
            self.log("RIVALS GTR (Team Rivals room", room["id"], ") -> queue; team chat tid",
                     self.team_chat_tid, "team", self.team_chat_name or "-")
            director = self.service.team_director
            if director is not None and self.service.team_director_active():
                self.timer(2.4, director.request_replay_for, self)
            return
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
        # ("Team Racing: Coming Soon"). Team Rivals races now play in the Team
        # Rivals Strip room's own race view, so point the wizard there.
        msg = ("Team Rivals races play in the Team Rivals Strip room (Race Track, then Team Rivals Strip). "
               "Join the room's Team Rivals match; start a manual race from the Team play dashboard.")
        self.send([("ac", "TRRQ"), ("s", 0), ("d", "<e>" + _attr(msg) + "</e>")])
        self.log("RIVALS TRRQ -> guided to the Team Rivals Strip room")

    # --- dispatch -----------------------------------------------------------
    def on_command(self, cmd: str, fields: list[str]) -> None:
        handler = {
            "LRCR2": self.on_lrcr2, "CRC": self.on_crc, "JRC": self.on_jrc,
            "LRC": self.on_lrc, "LRCU": self.on_lrcu, "SRC": self.on_src,
            "GR": self.on_gr, "RRQ": self.on_rrq, "RRS": self.on_rrs,
            "RO": self.on_ro, "RR": self.on_rr, "RIVRT": self.on_rivrt,
            "RD": self.on_rd, "RL": self.on_rl, "RLVE": self.on_rl,
            "TRGT": self.on_trgt, "GTR": self.on_gtr, "TRPRQ": self.on_trprq,
            "TRRQ": self.on_trrq,
            "S": self.on_engine_sample, "I": self.on_engine_sample,
        }.get(cmd)
        if handler is not None:
            handler(fields)
