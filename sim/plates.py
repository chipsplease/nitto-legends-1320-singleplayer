"""Plate rules shared by the simulated players and the mock game server.

Style ids, names and regions come from the client's plates.swf artwork (Milestone 40);
the town assignment of each style and every generated number are mock placeholders.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

PLATES_PATH = Path(__file__).resolve().parent.parent / "mock" / "plates.json"

# Which plate style a new car / new simulated player gets from their home town (mock rule).
LOCATION_PLATE_STYLE = {100: 1, 200: 2, 300: 3, 400: 4, 500: 11}

PLATE_FORMATS = {
    "usa": "01ABC23",
    "japan": "01_AB_23",
    "euro8": "01_AB_C23",
    "euro9": "01_ABC_23",
    "euro10": "01A_BC_23",
}

# Fallback catalogue matching mock/plates.json when the file is missing or unreadable.
DEFAULT_PLATE_STYLES: list[dict[str, Any]] = [
    {"i": 1, "c": "usa", "d": "Toreno", "fmt": "usa"},
    {"i": 2, "c": "usa", "d": "Newburge", "fmt": "usa"},
    {"i": 3, "c": "usa", "d": "Creekside", "fmt": "usa"},
    {"i": 4, "c": "usa", "d": "Vista Heights", "fmt": "usa"},
    {"i": 5, "c": "japan", "d": "Yokohama", "fmt": "japan"},
    {"i": 6, "c": "japan", "d": "Tama", "fmt": "japan"},
    {"i": 7, "c": "japan", "d": "Himeji", "fmt": "japan"},
    {"i": 8, "c": "euro", "d": "Germany", "fmt": "euro8"},
    {"i": 9, "c": "euro", "d": "France", "fmt": "euro9"},
    {"i": 10, "c": "euro", "d": "Netherlands", "fmt": "euro10"},
    {"i": 11, "c": "usa", "d": "Diamond Point", "fmt": "usa"},
    {"i": 12, "c": "usa", "d": "1320 Legends", "fmt": "usa"},
]

DIGITS = "0123456789"
LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"


def plate_pattern(fmt: str) -> str:
    return PLATE_FORMATS.get(str(fmt), PLATE_FORMATS["usa"])


def format_plate_number(fmt: str, value: int) -> str:
    """Build a plate number from an index using the style's own layout (mock generator)."""
    pattern = plate_pattern(fmt)
    out: list[str] = []
    v = int(value)
    for ch in pattern:
        if ch == "_":
            out.append("_")
        elif ch.isdigit():
            out.append(DIGITS[v % 10])
            v //= 10
        else:
            out.append(LETTERS[v % len(LETTERS)])
            v //= len(LETTERS)
    return "".join(out)


def number_space(fmt: str) -> int:
    space = 1
    for ch in plate_pattern(fmt):
        if ch == "_":
            continue
        space *= 10 if ch.isdigit() else len(LETTERS)
    return space


def number_value(fmt: str, key: str) -> int:
    """Deterministic mock plate index for a stable key (e.g. a racer id)."""
    space = number_space(fmt)
    digest = hashlib.sha256(str(key).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % space


def stock_number(fmt: str, key: str) -> str:
    return format_plate_number(fmt, number_value(fmt, key))


def valid_number(fmt: str, number: str) -> bool:
    """True when number matches the style layout (chunks separated by underscores)."""
    if not isinstance(number, str) or not number:
        return False
    chunks = number.split("_")
    masks = ["".join("D" if ch.isdigit() else "L" for ch in chunk)
             for chunk in plate_pattern(fmt).split("_")]
    if len(chunks) != len(masks):
        return False
    for chunk, mask in zip(chunks, masks):
        if len(chunk) != len(mask):
            return False
        for ch, kind in zip(chunk, mask):
            if kind == "D" and ch not in DIGITS:
                return False
            if kind == "L" and ch not in LETTERS:
                return False
    return True


def _style_fmt(style: dict[str, Any], sid: int) -> str:
    fmt = str(style.get("fmt") or "").strip()
    if fmt in PLATE_FORMATS:
        return fmt
    region = str(style.get("c") or "usa")
    if region == "japan":
        return "japan"
    if region == "euro":
        return {8: "euro8", 9: "euro9", 10: "euro10"}.get(sid, "euro8")
    return "usa"


def load_plate_styles(path: Path | str | None = None) -> dict[int, dict[str, Any]]:
    """Load the plate style catalogue keyed by style id, with built-in defaults as fallback."""
    source = Path(path) if path is not None else PLATES_PATH
    raw_styles: list[dict[str, Any]] = list(DEFAULT_PLATE_STYLES)
    if source.exists():
        try:
            with source.open("r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data.get("styles"), list) and data["styles"]:
                raw_styles = data["styles"]
        except (OSError, ValueError):
            raw_styles = list(DEFAULT_PLATE_STYLES)
    styles: dict[int, dict[str, Any]] = {}
    for s in raw_styles:
        try:
            sid = int(s["i"])
        except (KeyError, TypeError, ValueError):
            continue
        styles[sid] = {
            "i": sid,
            "c": str(s.get("c", "usa")),
            "d": str(s.get("d", f"Plate {sid}")),
            "fmt": _style_fmt(s, sid),
        }
    if not styles:
        for s in DEFAULT_PLATE_STYLES:
            sid = int(s["i"])
            styles[sid] = dict(s)
    return styles


def style_for_location(location_id: int, styles: dict[int, dict[str, Any]]) -> int:
    """Home-town stock plate style, falling back to the lowest available style."""
    try:
        lid = int(location_id or 0)
    except (TypeError, ValueError):
        lid = 0
    sid = LOCATION_PLATE_STYLE.get(lid)
    if sid in styles:
        return sid
    for step in sorted(LOCATION_PLATE_STYLE, reverse=True):
        if lid >= step and LOCATION_PLATE_STYLE[step] in styles:
            return LOCATION_PLATE_STYLE[step]
    return min(styles) if styles else 1


def racer_plate_key(racer_id: int) -> str:
    return f"nitto-racer-{int(racer_id)}"


def racer_plate(racer: dict[str, Any], styles: dict[int, dict[str, Any]]) -> tuple[int, str]:
    """Plate for a simulated racer: keep a stored valid plate, else derive its stock one.

    Simulated racers are mock players, so their plates are deterministic mock values:
    the home-town style and a number hashed from the racer id. The same values are
    stored in the player-sim save by sim/playersim.py so a racer's plate stays fixed
    even if the bot later moves to another neighborhood.
    """
    try:
        pid = int(racer.get("plate_id", 0) or 0)
    except (TypeError, ValueError):
        pid = 0
    style = styles.get(pid)
    num = str(racer.get("plate_num", "") or "").strip().upper()
    if style is not None and valid_number(style["fmt"], num):
        return pid, num
    try:
        rid = int(racer.get("id", 0) or 0)
    except (TypeError, ValueError):
        rid = 0
    if not rid:
        try:
            rid = int(racer.get("car_id", 0) or 0)
        except (TypeError, ValueError):
            rid = 0
    try:
        lid = int(racer.get("location_id", 0) or 0)
    except (TypeError, ValueError):
        lid = 0
    pid = style_for_location(lid, styles)
    fmt = str(styles[pid].get("fmt", "usa"))
    return pid, stock_number(fmt, racer_plate_key(rid))
