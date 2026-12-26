# Cache comparison

A read-only tool that compares the fresh 1.003 client cache with other caches and reports which files differ. It points to art and screens that could fill known gaps; it does not copy, patch, import or run any game file. Importing anything is a separate, manual step.

## Run it

```powershell
python tools/compare_cache.py BASELINE_CACHE OTHER_CACHE --out work/research/cache_diff
```

- `tools/compare_cache.py` uses only the Python standard library.
- It reads the two cache folders, writes `diff.csv` and `summary.md` into `--out`, and creates the output folder if needed. It writes nowhere else.
- It never runs an EXE or SWF and never modifies either cache. Keep `--out` outside both cache folders.

`tools/extract_cache_zip.py` is the companion for getting a fresh baseline (or another build) out of `1320LegendsALLVERSIONS.zip`:

```powershell
python tools/extract_cache_zip.py path/to/1320LegendsALLVERSIONS.zip --build 1320Legends01003.zip --dest work/research/cache_sources/baseline_01003
```

It extracts one nested build ZIP into a new or empty folder. It checks every entry before writing anything and rejects absolute paths, drive letters, UNC paths, `..` segments, symlinks, letter-case duplicates and file/folder name conflicts, so an archive cannot write outside `--dest`. The source archive is never modified.

## Inputs used for this run (2026-12-24)

| Role | Source | Location |
| --- | --- | --- |
| Baseline | Fresh extraction of `1320Legends01003.zip` from `1320LegendsALLVERSIONS.zip` (4,886 cache files) | `work/research/cache_sources/baseline_01003/cache` |
| First comparison | `Nev-l/nitto-legends-cache` at commit `4e5ca5bf457753508e9b121a815c9756552f5b37` (9,507 cache files; revival-server cache, mixed origin) | `work/research/cache_sources/nev-l/cache` |
| Later comparisons | The other cache-bearing builds in the all-versions ZIP (see below) | `work/research/cache_sources/builds/<build>/cache` |
| Optional check | `devclient/cache` (imported art, team avatars, patched badge) | `devclient/cache` |

`devclient/cache` is not the baseline. The baseline comes from a fresh extraction of the original ZIP into its own empty folder.

## Comparison rules

- Files are matched by path relative to each `cache` folder, ignoring letter case. Forward slashes are used in reports.
- Raw bytes are compared by SHA-256.
- For SWF files that differ, the tool also decompresses the body: `CWS` with zlib, `ZWS` with LZMA, `FWS` is already raw. It compares the SWF version byte and the decompressed body.
- A `.swf` name whose content is a JPEG, PNG, GIF, BMP or WebP image is treated as an image upload, not a corrupt SWF (Nev-l stores player decal uploads this way). A file starting like an SWF that fails to decompress, or any other unrecognised `.swf`, is an `error`.
- A Git LFS pointer or an unreadable file is an `error` on any path.

| Status | Meaning |
| --- | --- |
| `same` | Identical bytes |
| `repacked` | Different bytes, but same SWF version and same decompressed body (recompressed, or compressed with a different SWF method) |
| `changed` | Content differs (different bytes, SWF version or decompressed body) |
| `new` | Only in the other cache |
| `baseline_only` | Only in the baseline |
| `error` | Unreadable, corrupt SWF or a Git LFS pointer |

### Groups

Groups follow top-level folders: `(root)`, `avatars`, `badges`, `brands`, `car`, `misc`, `partCategories`, `parts`, `sounds`, `teamAvatars`, `tournaments`. `car/decals` and `car/userDecals` are split out from `car` because they hold player or community uploads.

### Reports

`diff.csv` has one row per path, sorted case-insensitively: `path`, `status`, `baseline_size`, `other_size`, `baseline_sha256`, `other_sha256`, `group`, `baseline_path`, `other_path`, `note`. `path` uses the baseline spelling when the file exists in both caches; `baseline_path` and `other_path` record both actual spellings when they differ only by case. Missing sides have blank size and hash.

`summary.md` contains counts by group and status, then the priority findings in this order:

1. `misc/*.swf`, with `misc/newuserform.swf` first and an explicit "Baseline has it" answer.
2. `badges/badges.swf` (Diamond Point rosette).
3. Logos for cars 78, 140, 148 and 163 (reported as `absent` when in neither cache).
4. New car bodies (`car/packages/.../body.swf`, including nested package folders) and new wheel files (`car/wheel/*`) marked `new`.

Two runs on the same inputs produce byte-identical reports (there are no timestamps in them).

## Nev-l comparison (main report)

Report: `work/research/cache_diff/summary.md` and `diff.csv`.

| Group | same | repacked | changed | new | baseline_only | error | Total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| (root) | 0 | 0 | 1 | 0 | 0 | 0 | 1 |
| avatars | 0 | 0 | 0 | 36 | 43 | 0 | 79 |
| badges | 0 | 0 | 1 | 0 | 0 | 0 | 1 |
| brands | 16 | 0 | 0 | 2 | 0 | 0 | 18 |
| car | 3255 | 0 | 413 | 1479 | 1 | 0 | 5148 |
| car/decals | 859 | 0 | 0 | 425 | 0 | 0 | 1284 |
| car/userDecals | 0 | 0 | 0 | 2683 | 0 | 0 | 2683 |
| misc | 6 | 0 | 2 | 2 | 0 | 0 | 10 |
| partCategories | 81 | 0 | 0 | 2 | 0 | 0 | 83 |
| parts | 106 | 0 | 0 | 9 | 0 | 0 | 115 |
| sounds | 14 | 0 | 0 | 0 | 0 | 0 | 14 |
| teamAvatars | 0 | 0 | 0 | 3 | 0 | 0 | 3 |
| tournaments | 88 | 0 | 0 | 24 | 0 | 0 | 112 |
| **Total** | **4425** | **0** | **417** | **4665** | **44** | **0** | **9551** |

There were no `repacked` files and no `error` files in this run.

### Priority findings

- **Follow-up (Milestone 46):** the Nev-l `misc/newuserform.swf` was later adapted into `mock/newuserform.swf` after decompiling it. It proved to be a modified older signup form: it contained a tampered "Hacked By Mr.TwEaK" text object and an added car-photo background, and used old `registerswf`/`__nittoQueue`/`getcode` hooks. `tools/build_newuserform.py` now builds the adapted form from this source (hack text and car background stripped, scripts wired to the mock's `createaccount`). See `MILESTONES.md` Milestone 46; the comparison report itself is unchanged.
- **`misc/newuserform.swf`: `new` (94,326 bytes, valid CWS8 SWF). The baseline does not have it.** The baseline has 8 `misc` files; Nev-l has those plus `newuserform.swf` and `rc.swf`.
- **Other `misc` screen differences:** `misc/rc.swf` is `new` (398,985 bytes, valid CWS8 SWF, not in the baseline). `misc/lb.swf` is `changed` (205,836 to 207,356 bytes; both version 8, decompressed body differs). `misc/news.swf` is `changed` (259,103 to 46,140 bytes; version 8 to 11, decompressed body differs). `dt.swf`, `events.swf`, `imp.swf`, `intro.swf`, `promos.swf` and `spPractice.swf` are `same`.
- **`badges/badges.swf`: `changed`** for the Diamond Point rosette. Baseline 3,017,549 bytes, other 4,411,747 bytes; both SWF version 8, decompressed body differs. This is a revival-server cache, so its origin is mixed and the file should be inspected before any manual import.
- **Logos for cars 78, 140, 148 and 163: absent from both caches.** `car/logo_78.swf`, `car/logo_140.swf`, `car/logo_148.swf` and `car/logo_163.swf` are in neither baseline nor Nev-l, so this comparison does not fill those logo gaps.
- **New car art:** 96 `body.swf` files marked `new` (92 directly under `car/packages/<package>/` plus 4 nested under `car/packages/120b/135b`, `120b/135f`, `161b/161b` and `161b/161f`) and 213 new files under `car/wheel/`. All are listed in the priority section of `summary.md`; full details are in `diff.csv`.
- **Other additions worth knowing:** 2 brands (`133.swf`, `136.swf`), 2 part categories (`161.swf`, `200.swf`), 9 parts (`14_131.swf` to `14_137.swf`, `14_148.swf`, `14_150.swf`), 24 tournament logos (`elg_91.swf` to `elg_115.swf`, some numbers skipped), 3 team avatars (`2.jpg`, `4.jpg`, `9.jpg`), 425 new `car/decals` files and 2,683 new `car/userDecals` files.
- **Player uploads in `car/userDecals`:** 44 of the 2,683 new `.swf` files are actually JPEG or PNG image data saved with a `.swf` name. They are reported as `new` with an explanatory note, not as corrupt SWFs.
- **Avatars are disjoint sets:** the baseline's 43 `avatars/*.jpg` files are all `baseline_only`, and Nev-l adds 36 differently named ones. The one baseline SWF missing from Nev-l is `car/packages/3f/lights.swf` (`baseline_only`).
- **Changed car art:** 413 `car` files changed (407 under `car/packages`, 5 under `car/wheel`, 1 top-level). `cd.txt` also changed (16 to 20 bytes).

## Other builds in the all-versions ZIP

All nested builds were extracted into their own empty folders with `tools/extract_cache_zip.py`. Three builds contain only a single executable and no `cache` folder, so they were not compared: `1320Legends01001.zip`, `1320Legends01002.zip` and `1320Legends09972.zip`. The other seven were compared against the same fresh 1.003 baseline; reports are under `work/research/cache_diff/builds/<build>/`.

| Build | Cache files | same | repacked | changed | new | baseline_only | error |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `1320Legends041` | 197 | 111 | 0 | 5 | 81 | 4770 | 0 |
| `1320Legends0421` | 251 | 111 | 0 | 5 | 135 | 4770 | 0 |
| `1320Legends0431` | 149 | 78 | 0 | 5 | 66 | 4803 | 0 |
| `1320Legends0942` | 384 | 340 | 0 | 23 | 21 | 4523 | 0 |
| `1320Legends0995` | 476 | 403 | 0 | 30 | 43 | 4453 | 0 |
| `1320Legends0996` | 1148 | 423 | 0 | 23 | 702 | 4440 | 0 |
| `1320Legends09973` | 577 | 530 | 0 | 19 | 28 | 4337 | 0 |

What these older builds show for the priority gaps:

- **No older build contains `misc/newuserform.swf`, `misc/rc.swf` or any other new `misc/*.swf`.** `041`, `0421` and `0431` have no `misc` folder at all; `0942`, `0995`, `0996` and `09973` have older copies of the baseline `misc` files (`baseline_only` against 1.003; `09973` also shares `misc/spPractice.swf` unchanged).
- **`car/logo_78.swf`, `car/logo_140.swf`, `car/logo_148.swf` and `car/logo_163.swf` are absent from every build.**
- **No older build has a `badges.swf` matching 1.003:** `041`, `0421` and `0431` have no `badges` folder; `0942` has a 29,330-byte `badges.swf`; `0995`, `0996` and `09973` have a 33,497-byte `badges.swf`; `0942`, `0996` and `09973` also add `badges/imb.swf` (1,822 bytes). These are older/different originals, not the baseline badge.
- **Their useful extras are older uploads and event art:** avatars (54, 106, 56, 486 new in `041`, `0421`, `0431`, `0996`), team avatars (18, 20, 1 and 24 new), 9 parts in each of `041`, `0421` and `0431`, and tournament art (`17` new in `0995`, `162` in `0996`). `041`, `0421` and `0431` use the older flat `car` layout (car sheets directly in the cache), so most 1.003 `car/packages` art is `baseline_only` there.

## Optional check: `devclient/cache`

Report: `work/research/cache_diff/devclient/`.

- 6,330 paths: 4,885 `same`, 1 `changed`, 1,444 `new`, 0 `baseline_only`, 0 `error`.
- The only changed file is `badges/badges.swf` (3,017,549 to 3,017,198 bytes; decompressed body differs), the patched dev badge.
- All 1,444 additions are imported art and uploads: 1,388 under `car` (including 96 body files and 200 wheel files), 41 avatars, 15 team avatars. `misc` is unchanged and still has no `newuserform.swf`.

## Open questions from the spec

- **Which other builds should be compared first?** All cache-bearing builds in the ZIP are now compared. Nev-l is the only cache that adds `misc/newuserform.swf`, `misc/rc.swf` and the large imported car and upload collections; the older builds add no missing screens or logos for final 1.003. Persist the table above as the baseline set for future caches.
- **Should the tool compare text and images inside changed SWFs?** Not in this version. It reports `changed`, the SWF versions and whether the decompressed body differs, but does not inspect individual shapes, scripts or images inside a SWF. That remains a manual follow-up (or a future, separate tool).

## Checks

- [x] Comparing a folder with itself reports every file as `same` (fresh 1.003 cache: 4,886/4,886 `same`; also covered by `tools/test_compare_cache.py`).
- [x] Small made-up fixtures produce all six statuses (`same`, `repacked`, `changed`, `new`, `baseline_only`, `error`), including FWS/CWS/ZWS repacks, version-only changes, Git LFS pointers and corrupt SWFs.
- [x] Every path from both caches appears exactly once in `diff.csv` (`path` is the baseline spelling when present; `baseline_path` and `other_path` hold the exact paths; checked against the file sets in the tests and the Nev-l report).
- [x] Two runs on the same inputs give byte-identical `diff.csv` and `summary.md`.
- [x] The Nev-l run lists `misc/newuserform.swf` and states that the baseline does not have it.
- [x] `tools/test_compare_cache.py` passes, covering the tool, its reports, the six statuses, grouping, priority findings, determinism and safe ZIP extraction (path traversal, absolute/drive/UNC paths, symlinks, case collisions and file/folder conflicts are rejected before anything is written).

Run the checks with:

```powershell
python tools/test_compare_cache.py
```
