#!/usr/bin/env python3
"""Build mock/newuserform.swf: the original Create an Account Step 2 form, adapted for 1.003.

Source: ``work/research/cache_sources/nev-l/cache/misc/newuserform.swf`` from
``Nev-l/nitto-legends-cache`` at commit ``4e5ca5b`` (the only cache in the archive comparison
that contains ``misc/newuserform.swf``). The original file is CWS SWF 8, 427x300, 30 fps,
23 frames, with the old signup artwork and fields.

What this builder changes (and nothing else):

* Replaces the four root timeline scripts with the ActionScript files under
  ``tools/newuserform_src`` (compiled through FFDec, JPEXS Free Flash Decompiler):
    - frame 1: validation for Racer Name / New Password / Confirm only, ``createAccountCB``
      mapped to the mock's ``createaccount`` statuses, and submit through
      ``lingo: executeCall "createaccount"`` (the hook the 1.003 client and mock use).
    - frame 2: the form setup, minus references to old fields that are not on this timeline
      and minus the old ``getCode`` call. Extra original fields (Email, Zip/Postal Code,
      Birth Year, Male/Female, Color Code, Code) stay visible and optional/ignored.
    - frame 10: error screen reads the form's error text and goes back to ``form``.
    - frame 17: sending state calls the new submit function instead of the old
      ``registerswf`` / ``__nittoQueue`` path.
* Strips the tampered ``Hacked By Mr.TwEaK`` text object and its placement.
* Strips the added car-photo background shape and its placement, leaving the plain original
  grey form panel on the SWF background.
* Raises the Racer Name field's max length from 16 to 20 to match ``mock/newplayer.json``.

The original file is treated as untrusted input. This script never executes an EXE or SWF:
FFDec is used only to decompile/recompile ActionScript text, and the final SWF is opened as
bytes and written to ``mock/newuserform.swf``.

Requires Java + FFDec (not tracked in this repo): set ``FFDEC_JAR`` or use the standard
location ``../nitto1320/tools/ffdec/ffdec.jar``. The original SWF can be overridden with
``--source`` or ``NITTO_NEWUSERFORM_SRC``.
"""
from __future__ import annotations

import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "mock" / "newuserform.swf"
DEFAULT_SOURCE = (
    ROOT / "work" / "research" / "cache_sources" / "nev-l" / "cache" / "misc" / "newuserform.swf"
)
SCRIPTS_DIR = ROOT / "tools" / "newuserform_src"
REPLACED_SCRIPTS = (
    "frame_1/DoAction.as",
    "frame_2/DoAction.as",
    "frame_10/DoAction.as",
    "frame_17/DoAction.as",
)
TARGET_NAME_MAX = 20
REMOVE_SCRIPT_CHAR_ID = 34       # DefineEditText HackTxt3 ("Hacked By Mr.TwEaK")
REMOVE_BACKGROUND_SHAPE_ID = 76  # DefineShape 76, the added car-photo background
NAME_FIELD_CHAR_ID = 92          # DefineEditText fldU / txtU


class BuildError(RuntimeError):
    """The adapted SWF cannot be built from the given inputs."""


# ---------------------------------------------------------------------------
# SWF tag helpers (standard library only)
# ---------------------------------------------------------------------------


def decompress_swf(data: bytes) -> tuple[str, int, bytes]:
    """Return ``(signature, version, uncompressed_body)`` for FWS/CWS SWFs."""
    if len(data) < 8:
        raise BuildError("SWF is shorter than its header")
    signature = data[:3].decode("latin-1")
    version = data[3]
    declared = struct.unpack_from("<I", data, 4)[0]
    if signature == "FWS":
        body = data[8:]
    elif signature == "CWS":
        try:
            body = zlib.decompress(data[8:])
        except zlib.error as exc:
            raise BuildError(f"bad CWS zlib stream: {exc}") from exc
    else:
        raise BuildError(f"unsupported SWF signature {data[:3]!r}")
    if len(body) + 8 != declared:
        raise BuildError(f"SWF length mismatch: declared {declared}, got {len(body) + 8}")
    return signature, version, body


def parse_tags(data: bytes) -> list[tuple[int, bytes]]:
    tags: list[tuple[int, bytes]] = []
    pos = 0
    while pos < len(data):
        if pos + 2 > len(data):
            raise BuildError("truncated SWF tag header")
        code_and_length = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        code = code_and_length >> 6
        length = code_and_length & 0x3F
        if length == 0x3F:
            if pos + 4 > len(data):
                raise BuildError("truncated long SWF tag length")
            length = struct.unpack_from("<I", data, pos)[0]
            pos += 4
        if pos + length > len(data):
            raise BuildError(f"truncated SWF tag body (code {code})")
        body = data[pos : pos + length]
        pos += length
        tags.append((code, body))
    return tags


def serialize_tags(tags: list[tuple[int, bytes]]) -> bytes:
    out = bytearray()
    for code, body in tags:
        length = len(body)
        if length < 0x3F:
            out += struct.pack("<H", (code << 6) | length)
        else:
            out += struct.pack("<HI", (code << 6) | 0x3F, length)
        out += body
    return bytes(out)


def _placed_character_id(body: bytes) -> int | None:
    if len(body) < 3:
        return None
    flags = body[0]
    if flags & 0x02 and len(body) >= 5:
        return struct.unpack_from("<H", body, 3)[0]
    return None


def _edit_text_id(body: bytes) -> int | None:
    if len(body) < 2:
        return None
    return struct.unpack_from("<H", body, 0)[0]


def _set_edit_text_max_length(body: bytes, new_max: int) -> bytes:
    """Update maxLength in a DefineEditText tag body."""
    data = bytearray(body)
    if len(data) < 6:
        raise BuildError("DefineEditText tag too short")
    # Bounds RECT begins after characterID (UI16), at byte 2.
    nbits = data[2] >> 3
    rect_bytes = (5 + 4 * nbits + 7) // 8
    pos = 2 + rect_bytes
    if pos + 2 > len(data):
        raise BuildError("DefineEditText flags outside tag")
    flags1 = data[pos]
    pos += 2  # flags1 + flags2
    if flags1 & 0x01:  # HasFont
        pos += 4
    if flags1 & 0x04:  # HasTextColor
        pos += 4
    if not (flags1 & 0x02):  # HasMaxLength
        raise BuildError("Racer Name field has no maxLength flag")
    if pos + 2 > len(data):
        raise BuildError("DefineEditText maxLength outside tag")
    struct.pack_into("<H", data, pos, new_max)
    return bytes(data)


def _rewrite_tags(
    tags: list[tuple[int, bytes]], stats: dict[str, int]
) -> list[tuple[int, bytes]]:
    out: list[tuple[int, bytes]] = []
    for code, body in tags:
        if code == 37 and _edit_text_id(body) == REMOVE_SCRIPT_CHAR_ID:
            if b"Hacked By Mr.TwEaK" not in body:
                raise BuildError("expected the tampered HackTxt3 text in character 34")
            stats["removed_hack_text"] += 1
            continue
        if code in (2, 22, 32, 83) and len(body) >= 2 and struct.unpack_from("<H", body, 0)[0] == REMOVE_BACKGROUND_SHAPE_ID:
            stats["removed_car_shape"] += 1
            continue
        if code == 26:
            char_id = _placed_character_id(body)
            if char_id == REMOVE_SCRIPT_CHAR_ID:
                stats["removed_hack_placement"] += 1
                continue
            if char_id == REMOVE_BACKGROUND_SHAPE_ID:
                stats["removed_car_placement"] += 1
                continue
        if code == 39 and len(body) >= 4:  # DefineSprite: recurse into its sub-tags
            prefix = body[:4]
            sub_tags = parse_tags(body[4:])
            new_sub = _rewrite_tags(sub_tags, stats)
            body = prefix + serialize_tags(new_sub)
        out.append((code, body))
    return out


def patch_original_swf(raw_bytes: bytes) -> bytes:
    """Apply the artwork/field patches to the FFDec-recompiled SWF bytes."""
    _signature, version, body = decompress_swf(raw_bytes)
    if version != 8:
        raise BuildError(f"expected SWF version 8, got {version}")
    stage_bits = body[0] >> 3
    header_len = (5 + 4 * stage_bits + 7) // 8 + 4
    header = body[:header_len]
    tags = parse_tags(body[header_len:])

    stats = {
        "removed_hack_text": 0,
        "removed_hack_placement": 0,
        "removed_car_shape": 0,
        "removed_car_placement": 0,
        "patched_name_max": 0,
    }
    updated: list[tuple[int, bytes]] = []
    for code, tb in tags:
        if code == 37 and _edit_text_id(tb) == NAME_FIELD_CHAR_ID:
            updated.append((code, _set_edit_text_max_length(tb, TARGET_NAME_MAX)))
            stats["patched_name_max"] += 1
            continue
        updated.append((code, tb))
    updated = _rewrite_tags(updated, stats)

    expected = {
        "removed_hack_text": 1,
        "removed_hack_placement": 1,
        "removed_car_shape": 1,
        "removed_car_placement": 1,
        "patched_name_max": 1,
    }
    if stats != expected:
        raise BuildError(f"unexpected source layout: {stats}, expected {expected}")

    new_body = header + serialize_tags(updated)
    markers = (b"Hacked By Mr.TwEaK", b"HackTxt3", b"HackLbl3", b"Mr.TwEaK")
    for marker in markers:
        if marker in new_body:
            raise BuildError(f"tamper marker survived patch: {marker!r}")
    declared = 8 + len(new_body)
    return b"CWS" + bytes([version]) + struct.pack("<I", declared) + zlib.compress(new_body, 9)


# ---------------------------------------------------------------------------
# FFDec compilation
# ---------------------------------------------------------------------------


def _find_ffdec(explicit: str | Path | None = None) -> Path:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_jar = os.environ.get("FFDEC_JAR")
    if env_jar:
        candidates.append(Path(env_jar))
    candidates.extend(
        [
            ROOT / "tools" / "ffdec" / "ffdec.jar",
            ROOT.parent / "nitto1320" / "tools" / "ffdec" / "ffdec.jar",
            ROOT.parent / "tools" / "ffdec" / "ffdec.jar",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise BuildError(
        "FFDec jar not found; set FFDEC_JAR or pass --ffdec (expected ../nitto1320/tools/ffdec/ffdec.jar)"
    )


def _resolve_source(source: str | Path | None = None) -> Path:
    if source:
        path = Path(source)
    elif os.environ.get("NITTO_NEWUSERFORM_SRC"):
        path = Path(os.environ["NITTO_NEWUSERFORM_SRC"])
    else:
        path = DEFAULT_SOURCE
    if not path.is_file():
        raise BuildError(
            f"original newuserform.swf not found at {path}; extract Nev-l/nitto-legends-cache "
            "or pass --source / NITTO_NEWUSERFORM_SRC"
        )
    return path


def _run_ffdec(jar: Path, args: list[str]) -> None:
    java = shutil.which("java")
    if not java:
        raise BuildError("Java was not found on PATH (needed to run FFDec)")
    proc = subprocess.run(
        [java, "-jar", str(jar), *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        tail = "\n".join((proc.stdout + "\n" + proc.stderr).splitlines()[-20:])
        raise BuildError(f"FFDec failed ({' '.join(args[:2])}):\n{tail}")


def build(source: str | Path | None = None, ffdec: str | Path | None = None) -> bytes:
    """Return the adapted newuserform.swf bytes (does not write any project file)."""
    source_path = _resolve_source(source)
    jar = _find_ffdec(ffdec)
    if not SCRIPTS_DIR.is_dir():
        raise BuildError(f"adapted script sources missing: {SCRIPTS_DIR}")
    for rel in REPLACED_SCRIPTS:
        if not (SCRIPTS_DIR / rel).is_file():
            raise BuildError(f"adapted script source missing: {SCRIPTS_DIR / rel}")

    research = ROOT / "work" / "research"
    research.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="newuserform_build_", dir=str(research)) as temp_name:
        temp = Path(temp_name)
        export_dir = temp / "export"
        _run_ffdec(jar, ["-export", "script", str(export_dir), str(source_path)])
        scripts_root = export_dir / "scripts"
        if not scripts_root.is_dir():
            raise BuildError(f"FFDec export produced no scripts folder under {export_dir}")
        for rel in REPLACED_SCRIPTS:
            dest = scripts_root / rel
            if not dest.is_file():
                raise BuildError(f"source SWF has no script {rel}")
            shutil.copyfile(SCRIPTS_DIR / rel, dest)
        raw_swf = temp / "adapted_raw.swf"
        _run_ffdec(jar, ["-importScript", str(source_path), str(raw_swf), str(scripts_root)])
        if not raw_swf.is_file():
            raise BuildError("FFDec importScript produced no SWF")
        raw_bytes = raw_swf.read_bytes()
    return patch_original_swf(raw_bytes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", help="original Nev-l newuserform.swf")
    parser.add_argument("--out", default=str(OUT), help="output SWF path (default mock/newuserform.swf)")
    parser.add_argument("--ffdec", help="path to ffdec.jar")
    args = parser.parse_args(argv)
    try:
        data = build(args.source, args.ffdec)
    except (BuildError, OSError) as exc:
        print(f"build_newuserform: {exc}", file=sys.stderr)
        return 2
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(data)
    try:
        shown = out_path.relative_to(ROOT)
    except ValueError:
        shown = out_path
    print(f"wrote {shown} ({len(data)} bytes, CWS SWF 8, original form adapted for 1.003)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
