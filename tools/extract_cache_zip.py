#!/usr/bin/env python3
"""Safely extract one build folder from the all-versions client archive.

Usage::

    python tools/extract_cache_zip.py ALL_VERSIONS.zip --build 1320Legends01003.zip --dest work/research/cache_sources/baseline_01003

The all-versions ZIP holds one nested ZIP per build (for example
``1320Legends01003.zip``). This helper reads that nested ZIP in memory and
extracts it into a new or empty folder. It never runs any extracted file.

Every entry is checked before anything is written. Entries with absolute
paths, drive letters, UNC paths, ``..`` segments, symlinks, duplicates that
differ only by letter case, or file/folder name conflicts are rejected, so a
malicious archive cannot write outside ``--dest``. Uses only the standard
library.
"""

from __future__ import annotations

import argparse
import io
import re
import shutil
import stat
import sys
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class ArchiveError(Exception):
    """The archive or destination cannot be used safely."""


def normalized_parts(name: str) -> tuple[str, ...]:
    """Split a ZIP entry name into safe relative parts or raise ArchiveError."""
    if not name or "\x00" in name:
        raise ArchiveError(f"invalid empty or NUL entry name: {name!r}")
    normalized = name.replace("\\", "/")
    windows = PureWindowsPath(name)
    if normalized.startswith("/") or windows.root or windows.drive or _DRIVE_RE.match(normalized):
        raise ArchiveError(f"absolute or drive-qualified entry rejected: {name!r}")
    parts = [part for part in PurePosixPath(normalized).parts if part not in ("", ".")]
    if not parts:
        raise ArchiveError(f"entry has no usable path: {name!r}")
    if any(part == ".." for part in parts):
        raise ArchiveError(f"parent-directory traversal rejected: {name!r}")
    if any(":" in part for part in parts):
        raise ArchiveError(f"colon in entry name rejected: {name!r}")
    return tuple(parts)


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0xFFFF
    return stat.S_ISLNK(mode)


def _safe_target(destination: Path, parts: tuple[str, ...]) -> Path:
    candidate = destination.joinpath(*parts)
    resolved = candidate.resolve()
    if resolved != destination and destination not in resolved.parents:
        raise ArchiveError(f"entry escapes destination: {'/'.join(parts)!r}")
    return candidate


def _match_outer_entry(outer: zipfile.ZipFile, build: str) -> zipfile.ZipInfo:
    entries = [info for info in outer.infolist() if not info.is_dir()]
    build_name = PurePosixPath(build.replace("\\", "/")).name
    exact = [info for info in entries if info.filename == build.replace("\\", "/")]
    if not exact:
        exact = [
            info
            for info in entries
            if PurePosixPath(info.filename.replace("\\", "/")).name == build_name
        ]
    if not exact:
        names = [PurePosixPath(info.filename.replace("\\", "/")).name for info in entries]
        shown = ", ".join(names[:8]) + (f", ... ({len(names) - 8} more)" if len(names) > 8 else "")
        raise ArchiveError(f"build {build_name!r} not found in archive. Available: {shown}")
    if len(exact) > 1:
        raise ArchiveError(f"build {build_name!r} matches more than one archive entry")
    return exact[0]


def plan_entries(inner: zipfile.ZipFile, destination: Path) -> tuple[list[tuple[zipfile.ZipInfo, tuple[str, ...], str]], Path]:
    destination = destination.resolve()
    if destination.exists():
        if not destination.is_dir():
            raise ArchiveError(f"destination exists and is not a folder: {destination}")
        if any(destination.iterdir()):
            raise ArchiveError(f"destination folder is not empty: {destination}")

    plans: list[tuple[zipfile.ZipInfo, tuple[str, ...], str]] = []
    seen: dict[str, str] = {}
    file_keys: set[str] = set()
    directory_keys: set[str] = set()
    for info in inner.infolist():
        parts = normalized_parts(info.filename)
        if _is_symlink(info):
            raise ArchiveError(f"symlink entry rejected: {info.filename!r}")
        key = "/".join(parts).casefold()
        if key in seen:
            raise ArchiveError(
                f"duplicate or letter-case-colliding entries rejected: "
                f"{seen[key]!r} and {info.filename!r}"
            )
        seen[key] = info.filename
        kind = "dir" if info.is_dir() else "file"
        _safe_target(destination, parts)
        if kind == "dir":
            directory_keys.add(key)
        else:
            file_keys.add(key)
        plans.append((info, parts, kind))

    for key in file_keys:
        parent = key
        while "/" in parent:
            parent = parent.rsplit("/", 1)[0]
            if parent in file_keys:
                raise ArchiveError(
                    f"entry {seen[key]!r} is nested under file {seen[parent]!r}"
                )
    return plans, destination


def extract_build(archive: Path, build: str, destination: Path) -> tuple[int, int]:
    """Extract ``build`` from ``archive`` into ``destination`` safely.

    Returns ``(file_count, directory_count)``. Raises ArchiveError or
    zipfile.BadZipFile on invalid input; nothing is written before all entries
    have been validated.
    """
    archive = Path(archive)
    if not archive.is_file():
        raise ArchiveError(f"archive not found: {archive}")
    try:
        with zipfile.ZipFile(archive) as outer:
            outer_entry = _match_outer_entry(outer, build)
            inner_bytes = outer.read(outer_entry)
        with zipfile.ZipFile(io.BytesIO(inner_bytes)) as inner:
            plans, destination = plan_entries(inner, Path(destination))
            destination.mkdir(parents=True, exist_ok=True)
            files = 0
            dirs = 0
            for info, parts, kind in plans:
                target = _safe_target(destination, parts)
                if kind == "dir":
                    target.mkdir(parents=True, exist_ok=True)
                    dirs += 1
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with inner.open(info) as source, open(target, "xb") as sink:
                    shutil.copyfileobj(source, sink, 1024 * 1024)
                files += 1
    except zipfile.BadZipFile as exc:
        raise ArchiveError(f"not a valid ZIP archive: {exc}") from exc
    return files, dirs


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Safely extract one nested build ZIP from the all-versions client archive."
    )
    parser.add_argument("archive", help="path to 1320LegendsALLVERSIONS.zip")
    parser.add_argument("--build", required=True, help="nested build ZIP name, e.g. 1320Legends01003.zip")
    parser.add_argument("--dest", required=True, help="new or empty folder to extract into")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        files, dirs = extract_build(Path(args.archive), args.build, Path(args.dest))
    except (ArchiveError, OSError) as exc:
        print(f"extract_cache_zip: {exc}", file=sys.stderr)
        return 2
    print(f"extracted {files} files and {dirs} folder entries into {Path(args.dest)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
