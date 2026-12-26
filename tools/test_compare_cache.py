"""Offline checks for tools/compare_cache.py and tools/extract_cache_zip.py.

Uses only small made-up fixtures under work/research/ (removed afterwards).
Run:  python tools/test_compare_cache.py
"""

from __future__ import annotations

import csv
import hashlib
import io
import lzma
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
RESEARCH = ROOT / "work" / "research"
sys.path.insert(0, str(TOOLS))

import compare_cache as cc  # noqa: E402
import extract_cache_zip as ez  # noqa: E402

LFS_POINTER = (
    b"version https://git-lfs.github.com/spec/v1\n"
    b"oid sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n"
    b"size 12345\n"
)


def make_fws(payload: bytes, version: int = 9) -> bytes:
    return b"FWS" + bytes([version]) + struct.pack("<I", 8 + len(payload)) + payload


def make_cws(payload: bytes, version: int = 9, level: int = 6) -> bytes:
    return b"CWS" + bytes([version]) + struct.pack("<I", 8 + len(payload)) + zlib.compress(payload, level)


def make_zws(payload: bytes, version: int = 9) -> bytes:
    dict_size = 1 << 16
    lc, lp, pb = 3, 0, 2
    props = lc + 9 * (lp + 5 * pb)
    compressed = lzma.compress(
        payload,
        format=lzma.FORMAT_RAW,
        filters=[{"id": lzma.FILTER_LZMA1, "dict_size": dict_size, "lc": lc, "lp": lp, "pb": pb}],
    )
    header = (
        b"ZWS"
        + bytes([version])
        + struct.pack("<I", 8 + len(payload))
        + struct.pack("<I", len(compressed))
        + bytes([props])
        + struct.pack("<I", dict_size)
    )
    return header + compressed


def write_file(root: Path, rel: str, data: bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def snapshot(root: Path) -> dict[str, str]:
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            result[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def run_compare(baseline: Path, other: Path, out: Path, *, expect_ok: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        [sys.executable, str(TOOLS / "compare_cache.py"), str(baseline), str(other), "--out", str(out)],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    if expect_ok:
        assert proc.returncode == 0, proc.stderr + proc.stdout
    return proc


def read_csv(out: Path) -> list[dict[str, str]]:
    with (out / "diff.csv").open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_self_compare_and_all_same(tmp: Path) -> None:
    cache = tmp / "self_cache"
    write_file(cache, "misc/screen.swf", make_fws(b"screen body", 8))
    write_file(cache, "car/packages/1b/body.swf", make_cws(b"body body", 10, 9))
    write_file(cache, "car/logo_1.swf", make_zws(b"logo body", 9))
    write_file(cache, "avatars/1.jpg", b"\xff\xd8\xff\xe0jpeg-bytes")
    write_file(cache, "cd.txt", b"hello")
    write_file(cache, "empty.bin", b"")
    before = snapshot(cache)

    out = tmp / "self_out"
    run_compare(cache, cache, out)
    assert sorted(p.name for p in out.iterdir()) == ["diff.csv", "summary.md"]
    rows = read_csv(out)
    assert len(rows) == len(before) == 6
    assert list(rows[0].keys()) == list(cc.CSV_COLUMNS)
    assert {row["status"] for row in rows} == {"same"}
    assert {row["path"] for row in rows} == set(before)
    for row in rows:
        assert row["baseline_sha256"] == row["other_sha256"] == before[row["path"]]
        assert row["baseline_size"] == row["other_size"] == str(len((cache / row["path"]).read_bytes()))
        assert row["baseline_path"] == row["other_path"] == row["path"]

    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "| **Total** | **6** | **0** | **0** | **0** | **0** | **0** | **6** |" in summary
    assert "- Paths with differences: 0" in summary
    # A self-compare must not touch either input cache.
    assert snapshot(cache) == before


def test_statuses_groups_priorities_and_determinism(tmp: Path) -> None:
    base = tmp / "base_cache"
    other = tmp / "other_cache"

    payload_a = b"same payload A" * 20
    payload_b = b"other payload B" * 20
    payload_z = b"zws payload" * 30
    payload_r = b"repacked same content" * 40
    payload_v = b"version test payload" * 10
    jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"fake jpeg bytes"
    png = b"\x89PNG\r\n\x1a\n" + b"fake png bytes"

    baseline_files: dict[str, bytes] = {
        "same.txt": b"identical text",
        "repacked.swf": make_fws(payload_r, 9),
        "zws_repacked.swf": make_zws(payload_z, 10),
        "relevel.swf": make_cws(payload_r, 11, 1),
        "changed.txt": b"baseline text",
        "changed_swf.swf": make_fws(payload_a, 8),
        "version_changed.swf": make_fws(payload_v, 8),
        "base_only.txt": b"baseline only",
        "lfs.swf": LFS_POINTER,
        "corrupt.swf": make_fws(b"good baseline swf", 9),
        "case/Upper.txt": b"case same",
        "misc/old.swf": make_fws(b"old screen", 8),
        "misc/changed.swf": make_fws(b"baseline screen", 8),
        "badges/badges.swf": make_fws(b"baseline badge art", 8),
        "car/logo_78.swf": make_fws(b"logo 78 from baseline only", 8),
        "car/packages/100b/body.swf": make_fws(b"body 100b", 8),
        "car/packages/100b/roof.swf": make_fws(b"roof 100b", 8),
        "car/wheel/tire1.swf": make_fws(b"tire 1", 8),
        "car/decals/d1.jpg": jpeg,
        "car/userDecals/u1.jpg": jpeg + b"u1",
        "avatars/a.jpg": jpeg + b"a",
        "teamAvatars/t.jpg": jpeg + b"t",
        "parts/1.swf": make_fws(b"part 1", 8),
        "tournaments/e.swf": make_fws(b"event 1", 8),
        "brands/b.swf": make_fws(b"brand b", 8),
        "partCategories/p.swf": make_fws(b"category p", 8),
        "sounds/s.mp3": b"ID3fake mp3",
        "cd.txt": b"base cd",
    }

    other_files: dict[str, bytes] = {
        "same.txt": b"identical text",
        "repacked.swf": make_cws(payload_r, 9),
        "zws_repacked.swf": make_fws(payload_z, 10),
        "relevel.swf": make_cws(payload_r, 11, 9),
        "changed.txt": b"other text",
        "changed_swf.swf": make_cws(payload_b, 8),
        "version_changed.swf": make_fws(payload_v, 9),
        "new.txt": b"other only",
        "lfs.swf": LFS_POINTER,
        "corrupt.swf": b"FWS\x09" + struct.pack("<I", 200) + b"Truncated garbage",
        "case/upper.txt": b"case same",
        "misc/old.swf": make_fws(b"old screen", 8),
        "misc/changed.swf": make_cws(b"other screen body", 8),
        "misc/newuserform.swf": make_cws(b"new user form body", 8),
        "badges/badges.swf": make_cws(b"other badge art", 8),
        "car/logo_140.swf": make_cws(b"logo 140 from other only", 8),
        "car/packages/100b/body.swf": make_fws(b"body 100b", 8),
        "car/packages/100b/roof.swf": make_fws(b"roof 100b", 8),
        "car/packages/200b/body.swf": make_fws(b"new body 200b", 8),
        "car/packages/200b/nested/body.swf": make_fws(b"new nested body", 8),
        "car/packages/200b/shadow.swf": make_fws(b"new shadow 200b", 8),
        "car/wheel/tire1.swf": make_fws(b"tire 1", 8),
        "car/wheel/new_rim.swf": make_fws(b"new rim", 8),
        "car/decals/d1.jpg": jpeg,
        "car/userDecals/u1.jpg": jpeg + b"u1",
        "car/userDecals/upload_1.swf": jpeg + b"upload",
        "avatars/a.jpg": jpeg + b"a",
        "teamAvatars/t.jpg": jpeg + b"t",
        "parts/1.swf": make_fws(b"part 1", 8),
        "tournaments/e.swf": make_fws(b"event 1", 8),
        "brands/b.swf": make_fws(b"brand b", 8),
        "partCategories/p.swf": make_fws(b"category p", 8),
        "sounds/s.mp3": b"ID3fake mp3",
        "cd.txt": b"other cd",
    }

    for rel, data in baseline_files.items():
        write_file(base, rel, data)
    for rel, data in other_files.items():
        write_file(other, rel, data)

    base_before = snapshot(base)
    other_before = snapshot(other)
    out_a = tmp / "report_a"
    out_b = tmp / "report_b"
    run_compare(base, other, out_a)
    run_compare(base, other, out_b)

    # Determinism: identical bytes on two runs, and only the two report files are written.
    assert sorted(p.name for p in out_a.iterdir()) == ["diff.csv", "summary.md"]
    for name in ("diff.csv", "summary.md"):
        assert (out_a / name).read_bytes() == (out_b / name).read_bytes(), name
    assert snapshot(base) == base_before
    assert snapshot(other) == other_before

    rows = read_csv(out_a)
    by_path = {row["path"]: row for row in rows}
    assert len(by_path) == len(rows), "each path must appear exactly once"
    assert {row["status"] for row in rows} == set(cc.STATUSES), {row["status"] for row in rows}

    # Every file from both caches appears exactly once (path is the baseline spelling when present).
    all_rel = set(base_before) | set(other_before)
    assert {row["path"].casefold() for row in rows} == {rel.casefold() for rel in all_rel}
    assert sorted(row["baseline_path"] for row in rows if row["baseline_path"]) == sorted(base_before)
    assert sorted(row["other_path"] for row in rows if row["other_path"]) == sorted(other_before)
    for row in rows:
        for key in ("baseline_size", "other_size"):
            if row[key]:
                int(row[key])
        for key in ("baseline_sha256", "other_sha256"):
            if row[key]:
                assert len(row[key]) == 64 and row[key] == row[key].lower()

    expected_status = {
        "same.txt": "same",
        "repacked.swf": "repacked",
        "zws_repacked.swf": "repacked",
        "relevel.swf": "repacked",
        "changed.txt": "changed",
        "changed_swf.swf": "changed",
        "version_changed.swf": "changed",
        "new.txt": "new",
        "base_only.txt": "baseline_only",
        "lfs.swf": "error",
        "corrupt.swf": "error",
        "case/Upper.txt": "same",
        "misc/old.swf": "same",
        "misc/changed.swf": "changed",
        "misc/newuserform.swf": "new",
        "badges/badges.swf": "changed",
        "car/logo_78.swf": "baseline_only",
        "car/logo_140.swf": "new",
        "car/packages/100b/body.swf": "same",
        "car/packages/200b/body.swf": "new",
        "car/packages/200b/nested/body.swf": "new",
        "car/packages/200b/shadow.swf": "new",
        "car/wheel/new_rim.swf": "new",
        "car/userDecals/upload_1.swf": "new",
        "cd.txt": "changed",
    }
    for path, status in expected_status.items():
        assert by_path[path]["status"] == status, (path, by_path[path])

    # Case-only path difference is matched, and both spellings are recorded.
    case_row = by_path["case/Upper.txt"]
    assert case_row["baseline_path"] == "case/Upper.txt"
    assert case_row["other_path"] == "case/upper.txt"

    # Detail checks on each special comparison rule.
    assert "same SWF version 9" in by_path["repacked.swf"]["note"]
    assert "ZWS vs FWS" in by_path["zws_repacked.swf"]["note"]
    assert "CWS vs CWS" in by_path["relevel.swf"]["note"]
    assert "SWF version 8 vs 9" in by_path["version_changed.swf"]["note"]
    assert "decompressed body is the same" in by_path["version_changed.swf"]["note"]
    assert "decompressed SWF body differs" in by_path["changed_swf.swf"]["note"]
    assert "Git LFS pointer" in by_path["lfs.swf"]["note"]
    assert "corrupt" in by_path["corrupt.swf"]["note"]
    assert "JPEG image data saved with a .swf name" in by_path["car/userDecals/upload_1.swf"]["note"]
    assert by_path["changed.txt"]["baseline_sha256"] != by_path["changed.txt"]["other_sha256"]
    assert by_path["changed.txt"]["baseline_size"] == str(len(b"baseline text"))
    assert by_path["changed.txt"]["other_size"] == str(len(b"other text"))
    assert by_path["new.txt"]["baseline_size"] == "" and by_path["new.txt"]["baseline_sha256"] == ""
    assert by_path["new.txt"]["other_size"] == str(len(b"other only"))
    assert by_path["base_only.txt"]["other_size"] == "" and by_path["base_only.txt"]["other_sha256"] == ""

    # Groups follow folders, with upload-prone folders counted separately.
    expected_groups = {
        "avatars/a.jpg": "avatars",
        "teamAvatars/t.jpg": "teamAvatars",
        "badges/badges.swf": "badges",
        "misc/old.swf": "misc",
        "parts/1.swf": "parts",
        "partCategories/p.swf": "partCategories",
        "brands/b.swf": "brands",
        "sounds/s.mp3": "sounds",
        "tournaments/e.swf": "tournaments",
        "car/packages/100b/body.swf": "car",
        "car/logo_140.swf": "car",
        "car/decals/d1.jpg": "car/decals",
        "car/userDecals/u1.jpg": "car/userDecals",
        "car/userDecals/upload_1.swf": "car/userDecals",
        "cd.txt": "(root)",
    }
    for path, group in expected_groups.items():
        assert by_path[path]["group"] == group, (path, by_path[path])

    summary = (out_a / "summary.md").read_text(encoding="utf-8")
    # Counts come first, then priority findings in the documented order.
    order = [
        "## Counts by group and status",
        "| car/decals | ",
        "| car/userDecals | ",
        "## Priority findings",
        "### misc/*.swf",
        "### badges/badges.swf",
        "### Logos for cars 78, 140, 148 and 163",
        "### New car bodies and wheels",
    ]
    positions = [summary.index(marker) for marker in order]
    assert positions == sorted(positions), positions

    # misc/newuserform.swf is listed and the summary says whether the baseline has it.
    assert (
        "- `misc/newuserform.swf`: status `new`. Baseline has it: **no**; other has it: **yes**."
        in summary
    )
    assert "| `misc/newuserform.swf` | `new` | no | yes | n/a |" in summary
    assert "| `misc/changed.swf` | `changed` | yes | yes |" in summary

    # badges/badges.swf is present under its own priority heading.
    badge_section = summary.split("### badges/badges.swf", 1)[1].split("### Logos", 1)[0]
    assert "`badges/badges.swf`" in badge_section and "`changed`" in badge_section

    # Logos for 78, 140, 148, 163 are all accounted for.
    logo_section = summary.split("### Logos for cars 78, 140, 148 and 163", 1)[1].split(
        "### New car bodies and wheels", 1
    )[0]
    assert "| `car/logo_78.swf` | `baseline_only` | yes | no |" in logo_section
    assert "| `car/logo_140.swf` | `new` | no | yes |" in logo_section
    assert "| `car/logo_148.swf` | `absent` | no | no |" in logo_section
    assert "| `car/logo_163.swf` | `absent` | no | no |" in logo_section

    # New bodies and wheels are listed; other new package files stay out of the priority table.
    vehicle_section = summary.split("### New car bodies and wheels", 1)[1]
    assert "New car bodies (`car/packages/.../body.swf`, status `new`): **2**" in vehicle_section
    assert "New wheel files (`car/wheel/*`, status `new`): **1**" in vehicle_section
    assert "| `car/packages/200b/body.swf` | `new` | no | yes |" in vehicle_section
    assert "| `car/packages/200b/nested/body.swf` | `new` | no | yes |" in vehicle_section
    assert "| `car/wheel/new_rim.swf` | `new` | no | yes |" in vehicle_section
    assert "shadow.swf" not in summary

    # Group and status counts table contains the exact-status totals.
    total_line = next(line for line in summary.splitlines() if line.startswith("| **Total** |"))
    expected_totals = []
    for status in cc.STATUSES:
        count = sum(1 for row in rows if row["status"] == status)
        expected_totals.append(f"**{count}**")
    assert total_line == "| **Total** | " + " | ".join(expected_totals) + f" | **{len(rows)}** |", total_line


def test_bad_inputs(tmp: Path) -> None:
    missing = tmp / "does_not_exist"
    out = tmp / "bad_out"
    proc = run_compare(missing, missing, out, expect_ok=False)
    assert proc.returncode == 2 and "does not exist" in proc.stderr
    assert not out.exists()

    cache = tmp / "only_cache"
    write_file(cache, "a.txt", b"a")
    proc = run_compare(cache, cache, cache, expect_ok=False)
    assert proc.returncode == 2 and "--out must not be the same folder" in proc.stderr

    # A single unreadable-looking failure path: corrupt only-file is reported as error, not new.
    other = tmp / "corrupt_only"
    write_file(other, "misc/broken.swf", b"FWS\x09" + struct.pack("<I", 20) + b"short")
    out2 = tmp / "corrupt_out"
    run_compare(cache, other, out2)
    row = next(r for r in read_csv(out2) if r["path"] == "misc/broken.swf")
    assert row["status"] == "error" and "corrupt" in row["note"]


# ---------------------------------------------------------------------------
# Safe archive extraction checks
# ---------------------------------------------------------------------------


def _inner_zip_bytes(entries: list[tuple[str, bytes]], attrs: dict[str, int] | None = None) -> bytes:
    buffer = io.BytesIO()
    attrs = attrs or {}
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries:
            info = zipfile.ZipInfo(name)
            if name in attrs:
                info.external_attr = attrs[name]
            archive.writestr(info, data)
    return buffer.getvalue()


def _outer_zip(path: Path, builds: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
        for name, data in builds.items():
            archive.writestr(name, data)


def test_safe_extract(tmp: Path) -> None:
    good_inner = _inner_zip_bytes(
        [
            ("cache/", b""),
            ("cache/a.txt", b"hello"),
            ("cache/sub/b.bin", b"\x00\x01\x02"),
            ("NittoLegendsBeta.exe", b"MZ fake exe, never run"),
            ("cd.txt", b"cd"),
        ]
    )
    outer = tmp / "allversions_test.zip"
    _outer_zip(outer, {"1320Legends01003.zip": good_inner, "1320Legends0995.zip": b"not needed"})
    dest = tmp / "fresh_dest"
    assert not dest.exists()
    files, dirs = ez.extract_build(outer, "1320Legends01003.zip", dest)
    assert files == 4 and dirs == 1
    assert (dest / "cache" / "a.txt").read_bytes() == b"hello"
    assert (dest / "cache" / "sub" / "b.bin").read_bytes() == b"\x00\x01\x02"
    assert (dest / "NittoLegendsBeta.exe").read_bytes().startswith(b"MZ")
    # Only extracted, never executed; the fake exe marker stays inert bytes.
    # A non-empty destination is refused (each build gets its own empty folder).
    try:
        ez.extract_build(outer, "1320Legends01003.zip", dest)
        raise AssertionError("expected a non-empty destination to be refused")
    except ez.ArchiveError as exc:
        assert "not empty" in str(exc)

    # Nested archive with traversal or other unsafe names must be rejected before any write.
    symlink_attr = (stat.S_IFLNK | 0o777) << 16
    unsafe_cases: list[tuple[str, list[tuple[str, bytes]], dict[str, int] | None]] = [
        ("dotdot", [("cache/ok.txt", b"ok"), ("../escape.txt", b"bad")], None),
        ("deep_dotdot", [("cache/../../escape.txt", b"bad")], None),
        ("backslash_dotdot", [("cache\\..\\..\\escape.txt", b"bad")], None),
        ("absolute_posix", [("/absolute.txt", b"bad")], None),
        ("absolute_windows", [("C:/win_escape.txt", b"bad")], None),
        ("unc", [("\\\\server\\share\\escape.txt", b"bad")], None),
        ("symlink", [("cache/link", b"target")], {"cache/link": symlink_attr}),
        ("case_collision", [("cache/a.txt", b"1"), ("cache/A.txt", b"2")], None),
        ("file_folder_conflict", [("cache/a", b"file"), ("cache/a/b.txt", b"nested")], None),
    ]
    for label, entries, attrs in unsafe_cases:
        inner = _inner_zip_bytes(entries, attrs)
        archive_path = tmp / f"evil_{label}.zip"
        _outer_zip(archive_path, {"1320Legends01003.zip": inner})
        target = tmp / f"evil_dest_{label}"
        try:
            ez.extract_build(archive_path, "1320Legends01003.zip", target)
            raise AssertionError(f"{label}: malicious archive was not rejected")
        except ez.ArchiveError:
            pass
        assert not target.exists(), f"{label}: destination was created despite rejection"
        assert not (tmp / "escape.txt").exists()
        assert not (tmp / "win_escape.txt").exists()

    # CLI: a safe build extracts with exit code 0; a missing build fails cleanly.
    cli_dest = tmp / "cli_dest"
    proc = subprocess.run(
        [sys.executable, str(TOOLS / "extract_cache_zip.py"), str(outer), "--build", "1320Legends01003.zip", "--dest", str(cli_dest)],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    assert proc.returncode == 0, proc.stderr
    assert (cli_dest / "cache" / "a.txt").read_bytes() == b"hello"
    proc = subprocess.run(
        [sys.executable, str(TOOLS / "extract_cache_zip.py"), str(outer), "--build", "nope.zip", "--dest", str(tmp / "nope_dest")],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    assert proc.returncode == 2 and "not found" in proc.stderr
    assert not (tmp / "nope_dest").exists()


def main() -> None:
    RESEARCH.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="test_compare_cache_", dir=str(RESEARCH)) as temp_name:
        tmp = Path(temp_name)
        test_self_compare_and_all_same(tmp)
        test_statuses_groups_priorities_and_determinism(tmp)
        test_bad_inputs(tmp)
        test_safe_extract(tmp)
    print("COMPARE_CACHE OK")


if __name__ == "__main__":
    main()
