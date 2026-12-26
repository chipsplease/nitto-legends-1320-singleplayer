#!/usr/bin/env python3
"""Read-only comparison of two Nitto 1320 Legends ``cache`` folders.

Usage::

    python tools/compare_cache.py BASELINE_CACHE OTHER_CACHE --out work/research/cache_diff

The tool only reads the two cache folders and writes ``diff.csv`` and
``summary.md`` into the ``--out`` folder. It never copies, patches, runs or
unpacks game files, and it uses only the Python standard library.

Statuses for each relative path (matched ignoring letter case):

``same``           identical bytes
``repacked``       different bytes, but same SWF version and same decompressed body
``changed``        content differs
``new``            only in the other (comparison) cache
``baseline_only``  only in the baseline cache
``error``          unreadable, corrupt SWF, or a Git LFS pointer

SWF files are decompressed with zlib (``CWS``) or LZMA (``ZWS``) only when
their bytes differ. Player-upload images saved under a ``.swf`` name (a JPEG
or PNG in ``car/userDecals``, for example) are treated as image payloads
rather than corrupt SWFs.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import lzma
import os
import re
import struct
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path

STATUSES = ("same", "repacked", "changed", "new", "baseline_only", "error")

CSV_COLUMNS = (
    "path",
    "status",
    "baseline_size",
    "other_size",
    "baseline_sha256",
    "other_sha256",
    "group",
    "baseline_path",
    "other_path",
    "note",
)

# Canonical group names for the folders that exist in the stock/revival caches.
_TOP_GROUPS = {
    "avatars": "avatars",
    "badges": "badges",
    "brands": "brands",
    "car": "car",
    "misc": "misc",
    "partcategories": "partCategories",
    "parts": "parts",
    "sounds": "sounds",
    "teamavatars": "teamAvatars",
    "tournaments": "tournaments",
}

_BODY_RE = re.compile(r"^car/packages/.+/body\.swf$", re.IGNORECASE)
_LFS_VERSION_PREFIXES = (
    b"version https://git-lfs.github.com/spec/",
    b"version https://hawser.github.com/spec/",
)


class CacheError(Exception):
    """The cache folder itself cannot be read."""


class SwfError(Exception):
    """An SWF file is malformed."""


@dataclass
class SwfInfo:
    signature: bytes
    version: int
    payload: bytes

    @property
    def kind(self) -> str:
        return self.signature.decode("ascii")


@dataclass
class Side:
    rel: str
    size: int | None
    sha256: str | None
    data: bytes | None
    error: str | None


# --------------------------------------------------------------------------
# Reading and hashing
# --------------------------------------------------------------------------


def scan_cache(root: Path) -> dict[str, list[str]]:
    """Return ``casefolded relative path -> sorted actual relative paths``."""
    if not root.exists():
        raise CacheError(f"cache folder does not exist: {root}")
    if not root.is_dir():
        raise CacheError(f"not a folder: {root}")

    def onerror(err: OSError) -> None:
        raise CacheError(f"cannot read cache folder {root}: {err}")

    index: dict[str, list[str]] = {}
    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        dirnames.sort()
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            if not os.path.isfile(full):
                continue
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            index.setdefault(rel.casefold(), []).append(rel)
    for paths in index.values():
        paths.sort()
    return index


def _os_error_text(exc: OSError) -> str:
    text = exc.strerror or str(exc)
    return f"{type(exc).__name__}: {text}"


def read_side(root: Path, rel: str) -> Side:
    path = root / rel
    try:
        size = path.stat().st_size
    except OSError as exc:
        return Side(rel, None, None, None, "unreadable (" + _os_error_text(exc) + ")")
    try:
        data = path.read_bytes()
    except OSError as exc:
        return Side(rel, size, None, None, "unreadable (" + _os_error_text(exc) + ")")
    return Side(rel, len(data), hashlib.sha256(data).hexdigest(), data, None)


def is_lfs_pointer(data: bytes) -> bool:
    head = data[:1024]
    return any(head.startswith(prefix) for prefix in _LFS_VERSION_PREFIXES)


def image_kind(data: bytes) -> str | None:
    """Return a format name for image uploads that use a .swf file name."""
    if data.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "GIF"
    if len(data) >= 14 and data[:2] == b"BM":
        return "BMP"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WebP"
    return None


# --------------------------------------------------------------------------
# SWF parsing
# --------------------------------------------------------------------------


def _decompress_zws(data: bytes, declared_length: int) -> bytes:
    if len(data) < 17:
        raise SwfError("truncated ZWS header")
    compressed_length = struct.unpack_from("<I", data, 8)[0]
    props = data[12]
    dict_size = struct.unpack_from("<I", data, 13)[0]
    if props >= 225:
        raise SwfError(f"invalid LZMA properties byte {props}")
    lc = props % 9
    rest = props // 9
    lp = rest % 5
    pb = rest // 5
    if dict_size < 4096:
        dict_size = 4096
    available = len(data) - 17
    if compressed_length > available:
        raise SwfError(
            f"truncated LZMA stream ({compressed_length} bytes declared, {available} present)"
        )
    compressed = data[17 : 17 + compressed_length]
    if not compressed:
        raise SwfError("empty LZMA stream")
    expected = declared_length - 8
    filters = [
        {
            "id": lzma.FILTER_LZMA1,
            "dict_size": dict_size,
            "lc": lc,
            "lp": lp,
            "pb": pb,
        }
    ]
    try:
        decompressor = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filters)
        payload = decompressor.decompress(compressed, max_length=expected)
    except (lzma.LZMAError, ValueError, MemoryError) as exc:
        raise SwfError(f"LZMA: {exc}") from exc
    if len(payload) != expected:
        raise SwfError(
            f"LZMA body length {len(payload)} does not match declared length {expected}"
        )
    return payload


def parse_swf(data: bytes) -> SwfInfo:
    """Parse and fully decompress an SWF, validating its declared length."""
    if len(data) < 8:
        raise SwfError(f"truncated header ({len(data)} bytes)")
    signature = data[:3]
    if signature not in (b"FWS", b"CWS", b"ZWS"):
        raise SwfError(f"not an SWF signature ({data[:3]!r})")
    version = data[3]
    declared_length = struct.unpack_from("<I", data, 4)[0]
    if declared_length < 8:
        raise SwfError(f"declared length {declared_length} is smaller than the header")
    if signature == b"FWS":
        payload = data[8:]
    elif signature == b"CWS":
        try:
            payload = zlib.decompress(data[8:])
        except zlib.error as exc:
            raise SwfError(f"zlib: {exc}") from exc
    else:
        payload = _decompress_zws(data, declared_length)
    if len(payload) != declared_length - 8:
        raise SwfError(
            f"body is {len(payload) + 8} bytes, header declares {declared_length}"
        )
    return SwfInfo(signature, version, payload)


def classify_swf_file(data: bytes) -> tuple[str, object]:
    """Return ``("swf", SwfInfo)``, ``("image", format)`` or ``("error", reason)``."""
    if data[:3] in (b"FWS", b"CWS", b"ZWS"):
        try:
            return "swf", parse_swf(data)
        except SwfError as exc:
            return "error", str(exc)
    kind = image_kind(data)
    if kind:
        return "image", kind
    head = data[:8].hex(" ") if data else "empty file"
    return "error", f"not an SWF signature or image ({head})"


# --------------------------------------------------------------------------
# Comparing
# --------------------------------------------------------------------------


def group_for(rel_path: str) -> str:
    parts = rel_path.split("/")
    if len(parts) == 1:
        return "(root)"
    top = parts[0].casefold()
    if top == "car" and len(parts) >= 3:
        second = parts[1].casefold()
        if second == "decals":
            return "car/decals"
        if second == "userdecals":
            return "car/userDecals"
    return _TOP_GROUPS.get(top, parts[0])


def _row(
    path: str,
    group: str,
    baseline: Side | None,
    other: Side | None,
    status: str,
    note: str,
) -> dict[str, object]:
    return {
        "path": path,
        "status": status,
        "baseline_size": "" if baseline is None or baseline.size is None else baseline.size,
        "other_size": "" if other is None or other.size is None else other.size,
        "baseline_sha256": "" if baseline is None or baseline.sha256 is None else baseline.sha256,
        "other_sha256": "" if other is None or other.sha256 is None else other.sha256,
        "group": group,
        "baseline_path": "" if baseline is None else baseline.rel,
        "other_path": "" if other is None else other.rel,
        "note": note,
    }


def evaluate_pair(
    baseline_root: Path,
    other_root: Path,
    baseline_rel: str | None,
    other_rel: str | None,
    duplicate: bool = False,
) -> dict[str, object]:
    baseline = read_side(baseline_root, baseline_rel) if baseline_rel is not None else None
    other = read_side(other_root, other_rel) if other_rel is not None else None
    display = baseline.rel if baseline is not None else other.rel  # type: ignore[union-attr]
    group = group_for(display)

    errors: list[str] = []
    if baseline is not None and baseline.error:
        errors.append("baseline " + baseline.error)
    if other is not None and other.error:
        errors.append("other " + other.error)
    if baseline is not None and baseline.data is not None and is_lfs_pointer(baseline.data):
        errors.append("baseline is a Git LFS pointer")
    if other is not None and other.data is not None and is_lfs_pointer(other.data):
        errors.append("other is a Git LFS pointer")
    if errors:
        return _row(display, group, baseline, other, "error", "; ".join(errors))
    if duplicate:
        return _row(
            display,
            group,
            baseline,
            other,
            "error",
            "duplicate paths differing only by letter case in the same cache",
        )

    is_swf_path = display.casefold().endswith(".swf")

    if baseline is not None and other is not None:
        if baseline.sha256 == other.sha256:
            return _row(display, group, baseline, other, "same", "")
        if not is_swf_path:
            return _row(display, group, baseline, other, "changed", "file bytes differ")
        baseline_kind, baseline_value = classify_swf_file(baseline.data or b"")
        other_kind, other_value = classify_swf_file(other.data or b"")
        if baseline_kind == "error" or other_kind == "error":
            parts = []
            if baseline_kind == "error":
                parts.append(f"baseline SWF corrupt: {baseline_value}")
            if other_kind == "error":
                parts.append(f"other SWF corrupt: {other_value}")
            return _row(display, group, baseline, other, "error", "; ".join(parts))
        if baseline_kind == "swf" and other_kind == "swf":
            b_swf: SwfInfo = baseline_value  # type: ignore[assignment]
            o_swf: SwfInfo = other_value  # type: ignore[assignment]
            if b_swf.version != o_swf.version:
                extra = (
                    "; decompressed body differs too"
                    if b_swf.payload != o_swf.payload
                    else "; decompressed body is the same"
                )
                note = f"SWF version {b_swf.version} vs {o_swf.version}{extra}"
                return _row(display, group, baseline, other, "changed", note)
            if b_swf.payload != o_swf.payload:
                note = f"decompressed SWF body differs (both version {b_swf.version})"
                return _row(display, group, baseline, other, "changed", note)
            note = (
                f"{b_swf.kind} vs {o_swf.kind}; same SWF version {b_swf.version} "
                "and same decompressed body"
            )
            return _row(display, group, baseline, other, "repacked", note)
        # At least one side is an image upload saved under a .swf name.
        b_label = "SWF" if baseline_kind == "swf" else f"{baseline_value} image (.swf name)"
        o_label = "SWF" if other_kind == "swf" else f"{other_value} image (.swf name)"
        note = f"bytes differ: baseline is {b_label}, other is {o_label}"
        return _row(display, group, baseline, other, "changed", note)

    # Present on only one side.
    side = baseline if baseline is not None else other
    assert side is not None
    status = "baseline_only" if baseline is not None else "new"
    note = ""
    if is_swf_path:
        kind, value = classify_swf_file(side.data or b"")
        if kind == "error":
            which = "baseline" if baseline is not None else "other"
            return _row(display, group, baseline, other, "error", f"{which} SWF corrupt: {value}")
        if kind == "image":
            note = f"{value} image data saved with a .swf name; not an SWF"
        else:
            swf_value: SwfInfo = value  # type: ignore[assignment]
            note = f"valid {swf_value.kind}{swf_value.version} SWF"
    else:
        note = "only in baseline cache" if baseline is not None else "only in other cache"
    return _row(display, group, baseline, other, status, note)


def compare_caches(baseline_root: Path, other_root: Path) -> list[dict[str, object]]:
    baseline_index = scan_cache(baseline_root)
    other_index = scan_cache(other_root)
    rows: list[dict[str, object]] = []
    for key in sorted(set(baseline_index) | set(other_index)):
        baseline_paths = baseline_index.get(key, [])
        other_paths = other_index.get(key, [])
        duplicate = len(baseline_paths) > 1 or len(other_paths) > 1
        for position in range(max(len(baseline_paths), len(other_paths))):
            baseline_rel = baseline_paths[position] if position < len(baseline_paths) else None
            other_rel = other_paths[position] if position < len(other_paths) else None
            rows.append(
                evaluate_pair(baseline_root, other_root, baseline_rel, other_rel, duplicate)
            )
    rows.sort(key=lambda row: (str(row["path"]).casefold(), str(row["path"])))
    return rows


# --------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------


def _fmt_size(value: object) -> str:
    return f"{int(value):,}" if isinstance(value, int) else "n/a"


def _has_baseline(row: dict[str, object]) -> str:
    return "yes" if row["baseline_path"] else "no"


def _has_other(row: dict[str, object]) -> str:
    return "yes" if row["other_path"] else "no"


def _md_code(text: object) -> str:
    value = str(text)
    if "`" in value:
        return "``" + value + "``"
    return "`" + value + "`"


def _finding_table(rows: list[dict[str, object]]) -> list[str]:
    lines = [
        "| Path | Status | Baseline has it | Other has it | Baseline bytes | Other bytes | Note |",
        "| --- | --- | --- | --- | ---: | ---: | --- |",
    ]
    for row in rows:
        note = str(row["note"]).replace("|", "\\|")
        lines.append(
            "| {path} | {status} | {bhas} | {ohas} | {bsize} | {osize} | {note} |".format(
                path=_md_code(row["path"]),
                status=_md_code(row["status"]),
                bhas=_has_baseline(row),
                ohas=_has_other(row),
                bsize=_fmt_size(row["baseline_size"]),
                osize=_fmt_size(row["other_size"]),
                note=note,
            )
        )
    return lines


def _is_misc_swf(row: dict[str, object]) -> bool:
    parts = str(row["path"]).split("/")
    return len(parts) == 2 and parts[0].casefold() == "misc" and parts[1].casefold().endswith(".swf")


def _logo_id(row: dict[str, object]) -> int | None:
    path = str(row["path"])
    match = re.fullmatch(r"car/logo_(\d+)\.swf", path, re.IGNORECASE)
    return int(match.group(1)) if match else None


def _is_new_car_body_or_wheel(row: dict[str, object]) -> bool:
    if row["status"] != "new":
        return False
    path = str(row["path"])
    return bool(_BODY_RE.fullmatch(path)) or path.casefold().startswith("car/wheel/")


def build_summary(
    rows: list[dict[str, object]],
    baseline_label: str,
    other_label: str,
) -> str:
    lines: list[str] = []
    lines.append("# Cache comparison report")
    lines.append("")
    lines.append(f"- Baseline cache: `{baseline_label}`")
    lines.append(f"- Other cache: `{other_label}`")
    lines.append(f"- Paths listed: {len(rows)}")
    differing = sum(1 for row in rows if row["status"] != "same")
    lines.append(f"- Paths with differences: {differing}")
    lines.append("")
    lines.append(
        "Status guide: `same` means identical bytes; `repacked` means the bytes differ but the "
        "SWF version and decompressed body match; `changed` means content differs; `new` means "
        "only in the other cache; `baseline_only` means only in the baseline; `error` means "
        "unreadable, a corrupt SWF, or a Git LFS pointer."
    )
    lines.append("")

    # ---- counts by group and status -------------------------------------
    groups = sorted({str(row["group"]) for row in rows}, key=lambda name: (name.casefold(), name))
    counts: dict[str, dict[str, int]] = {group: {status: 0 for status in STATUSES} for group in groups}
    for row in rows:
        counts[str(row["group"])][str(row["status"])] += 1

    lines.append("## Counts by group and status")
    lines.append("")
    header = "| Group | " + " | ".join(STATUSES) + " | Total |"
    divider = "| --- | " + " | ".join("---:" for _ in STATUSES) + " | ---: |"
    lines.append(header)
    lines.append(divider)
    totals = {status: 0 for status in STATUSES}
    for group in groups:
        group_counts = counts[group]
        for status in STATUSES:
            totals[status] += group_counts[status]
        lines.append(
            f"| {group} | "
            + " | ".join(str(group_counts[status]) for status in STATUSES)
            + f" | {sum(group_counts.values())} |"
        )
    lines.append(
        "| **Total** | "
        + " | ".join(f"**{totals[status]}**" for status in STATUSES)
        + f" | **{sum(totals.values())}** |"
    )
    lines.append("")

    # ---- priority findings ----------------------------------------------
    lines.append("## Priority findings")
    lines.append("")

    # 1. misc/*.swf
    lines.append("### misc/*.swf (screens and shared popups)")
    lines.append("")
    misc_rows = sorted(
        (row for row in rows if _is_misc_swf(row)),
        key=lambda row: (
            0 if str(row["path"]).casefold() == "misc/newuserform.swf" else 1,
            str(row["path"]).casefold(),
            str(row["path"]),
        ),
    )
    if misc_rows:
        lines.extend(_finding_table(misc_rows))
        lines.append("")
        newuserform = next(
            (row for row in misc_rows if str(row["path"]).casefold() == "misc/newuserform.swf"),
            None,
        )
        if newuserform is None:
            lines.append(
                "- `misc/newuserform.swf`: not present in either cache. "
                "Baseline has it: **no**; other has it: **no**."
            )
        else:
            lines.append(
                "- `misc/newuserform.swf`: status `{status}`. Baseline has it: **{bhas}**; "
                "other has it: **{ohas}**.".format(
                    status=newuserform["status"],
                    bhas=_has_baseline(newuserform),
                    ohas=_has_other(newuserform),
                )
            )
    else:
        lines.append(
            "- `misc/newuserform.swf`: not present in either cache. Baseline has it: **no**; "
            "other has it: **no**. No `misc/*.swf` files were found in either cache."
        )
    lines.append("")

    # 2. badges/badges.swf
    lines.append("### badges/badges.swf (Diamond Point rosette)")
    lines.append("")
    badge_rows = [row for row in rows if str(row["path"]).casefold() == "badges/badges.swf"]
    if badge_rows:
        lines.extend(_finding_table(badge_rows))
    else:
        lines.append("- `badges/badges.swf`: not present in either cache.")
    lines.append("")

    # 3. logos for cars 78, 140, 148, 163
    lines.append("### Logos for cars 78, 140, 148 and 163")
    lines.append("")
    logo_rows_by_id: dict[int, dict[str, object]] = {}
    for row in rows:
        logo_id = _logo_id(row)
        if logo_id in (78, 140, 148, 163):
            logo_rows_by_id[logo_id] = row
    lines.append("| Path | Status | Baseline has it | Other has it | Baseline bytes | Other bytes | Note |")
    lines.append("| --- | --- | --- | --- | ---: | ---: | --- |")
    for logo_id in (78, 140, 148, 163):
        path = f"car/logo_{logo_id}.swf"
        row = logo_rows_by_id.get(logo_id)
        if row is None:
            lines.append(
                f"| `{path}` | `absent` | no | no | n/a | n/a | in neither cache; the logo gap remains open |"
            )
        else:
            note = str(row["note"]).replace("|", "\\|")
            lines.append(
                "| {path} | {status} | {bhas} | {ohas} | {bsize} | {osize} | {note} |".format(
                    path=_md_code(path),
                    status=_md_code(row["status"]),
                    bhas=_has_baseline(row),
                    ohas=_has_other(row),
                    bsize=_fmt_size(row["baseline_size"]),
                    osize=_fmt_size(row["other_size"]),
                    note=note,
                )
            )
    lines.append("")

    # 4. new car bodies and wheels
    lines.append("### New car bodies and wheels")
    lines.append("")
    new_vehicle_rows = [row for row in rows if _is_new_car_body_or_wheel(row)]
    new_bodies = [row for row in new_vehicle_rows if _BODY_RE.fullmatch(str(row["path"]))]
    new_wheels = [row for row in new_vehicle_rows if str(row["path"]).casefold().startswith("car/wheel/")]
    lines.append(
        f"- New car bodies (`car/packages/.../body.swf`, status `new`): **{len(new_bodies)}**"
    )
    lines.append(f"- New wheel files (`car/wheel/*`, status `new`): **{len(new_wheels)}**")
    lines.append("")
    if new_vehicle_rows:
        lines.extend(_finding_table(new_vehicle_rows))
        lines.append("")

    lines.append(
        "Every path from both caches, including the `same` ones, is listed once in `diff.csv`."
    )
    return "\n".join(lines).rstrip() + "\n"


def write_reports(
    rows: list[dict[str, object]],
    out_dir: Path,
    baseline_label: str,
    other_label: str,
) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "diff.csv"
    summary_path = out_dir / "summary.md"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=list(CSV_COLUMNS),
            lineterminator="\n",
            extrasaction="ignore",
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    summary = build_summary(rows, baseline_label, other_label)
    with summary_path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(summary)
    return csv_path, summary_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only comparison of two Nitto 1320 Legends cache folders. "
            "Writes diff.csv and summary.md into --out; never changes either cache."
        )
    )
    parser.add_argument("baseline_cache", help="path to the baseline cache folder (for example a fresh 1.003 cache)")
    parser.add_argument("other_cache", help="path to the cache folder to compare against the baseline")
    parser.add_argument("--out", required=True, help="folder for diff.csv and summary.md (created if needed)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    baseline_root = Path(args.baseline_cache).resolve()
    other_root = Path(args.other_cache).resolve()
    out_dir = Path(args.out).resolve()
    try:
        if out_dir == baseline_root or out_dir == other_root:
            raise CacheError("--out must not be the same folder as a cache being compared")
        rows = compare_caches(baseline_root, other_root)
        csv_path, summary_path = write_reports(
            rows, out_dir, args.baseline_cache.replace("\\", "/"), args.other_cache.replace("\\", "/")
        )
    except CacheError as exc:
        print(f"compare_cache: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"compare_cache: {exc}", file=sys.stderr)
        return 2
    counts = {status: 0 for status in STATUSES}
    for row in rows:
        counts[str(row["status"])] += 1
    print(
        "compared {} paths: ".format(len(rows))
        + ", ".join(f"{status} {counts[status]}" for status in STATUSES)
    )
    print(f"wrote {csv_path}")
    print(f"wrote {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
