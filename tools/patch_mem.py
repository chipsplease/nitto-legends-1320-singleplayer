"""Rewrite dead Nitto hostnames in a running 32-bit game process.

No admin rights are needed: the game runs as the same user, so we open its
process and overwrite writable copies of the URL host strings in memory.

    python patch_mem.py                 # find NittoLegendsBeta.exe automatically
    python patch_mem.py --pid 1234

Replacement hosts are same-length nip.io names that resolve to 127.0.0.1, so
the game talks to the local mock server instead of 85.208.158.148.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import sys
import time
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent

PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_VM_OPERATION = 0x0008
PROCESS_QUERY_INFORMATION = 0x0400

MEM_COMMIT = 0x1000
WRITABLE = {0x04, 0x08, 0x40, 0x80}  # RW, WRITECOPY, EXEC_RW, EXEC_WRITECOPY

REPLACEMENTS = {
    "game.nittolegends.com": "xxxx.127.0.0.1.nip.io",
    "live.nittolegends.com": "xxxx.127.0.0.1.nip.io",
    "download.nittolegends.com": "xxxxxxxx.127.0.0.1.nip.io",
    "ugg.nittolegends.com": "xxx.127.0.0.1.nip.io",
    "www.nittolegends.com": "xxx.127.0.0.1.nip.io",
}
for a, b in REPLACEMENTS.items():
    assert len(a) == len(b), (a, len(a), b, len(b))

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.OpenProcess.restype = wintypes.HANDLE
k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
k32.CloseHandle.argtypes = [wintypes.HANDLE]
k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.ReadProcessMemory.restype = wintypes.BOOL
k32.WriteProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.WriteProcessMemory.restype = wintypes.BOOL
k32.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
k32.VirtualQueryEx.restype = ctypes.c_size_t


class MBI(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_ulonglong),
        ("AllocationBase", ctypes.c_ulonglong),
        ("AllocationProtect", wintypes.DWORD),
        ("PartitionId", wintypes.WORD),
        ("RegionSize", ctypes.c_ulonglong),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
    ]


def find_pid(name: str = "NittoLegendsBeta.exe") -> int | None:
    import subprocess
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
            text=True, errors="replace",
        )
    except Exception:
        return None
    for line in out.splitlines():
        cols = [c.strip('"') for c in line.split('","')]
        if len(cols) >= 2 and cols[0].lower() == name.lower():
            try:
                return int(cols[1])
            except ValueError:
                pass
    return None


def read_mem(h, addr: int, size: int) -> bytes | None:
    buf = ctypes.create_string_buffer(size)
    got = ctypes.c_size_t()
    if not k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size, ctypes.byref(got)):
        return None
    return buf.raw[:got.value]


def write_mem(h, addr: int, data: bytes) -> bool:
    got = ctypes.c_size_t()
    buf = ctypes.create_string_buffer(data, len(data))
    return bool(k32.WriteProcessMemory(h, ctypes.c_void_p(addr), buf, len(data), ctypes.byref(got)))


def patch_process(pid: int) -> dict[str, int]:
    h = k32.OpenProcess(PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_VM_OPERATION | PROCESS_QUERY_INFORMATION, False, pid)
    if not h:
        raise OSError(ctypes.get_last_error(), "OpenProcess failed")
    counts: dict[str, int] = {k: 0 for k in REPLACEMENTS}
    addr = 0
    limit = 0x80000000
    try:
        while addr < limit:
            mbi = MBI()
            r = k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
            if not r:
                break
            base = int(mbi.BaseAddress)
            size = int(mbi.RegionSize)
            if size <= 0:
                break
            nxt = base + size
            if mbi.State == MEM_COMMIT and mbi.Protect in WRITABLE and size <= 64 * 1024 * 1024:
                data = read_mem(h, base, size)
                if data:
                    # Search ASCII and UTF-16LE forms.
                    mods: list[tuple[int, bytes]] = []
                    for old, new in REPLACEMENTS.items():
                        for enc in ("ascii", "utf-16le"):
                            ob = old.encode(enc)
                            nb = new.encode(enc)
                            start = 0
                            while True:
                                idx = data.find(ob, start)
                                if idx < 0:
                                    break
                                mods.append((base + idx, nb))
                                counts[old] += 1
                                start = idx + len(ob)
                    for a, nb in mods:
                        if not write_mem(h, a, nb):
                            print(f"write failed at {a:#x}: {ctypes.get_last_error()}")
            addr = nxt
    finally:
        k32.CloseHandle(h)
    return counts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, default=None)
    ap.add_argument("--name", default="NittoLegendsBeta.exe")
    ap.add_argument("--wait", type=float, default=0.0, help="wait up to N seconds for the process")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--interval", type=float, default=1.0)
    args = ap.parse_args()
    pid = args.pid
    if pid is None:
        deadline = time.time() + args.wait
        while True:
            pid = find_pid(args.name)
            if pid:
                break
            if time.time() >= deadline:
                raise SystemExit(f"process {args.name} not found")
            time.sleep(0.5)
    total: dict[str, int] = {k: 0 for k in REPLACEMENTS}
    for i in range(args.repeat):
        c = patch_process(pid)
        for k, v in c.items():
            total[k] += v
        print(f"pass {i + 1} pid {pid}: {c}")
        if i + 1 < args.repeat:
            time.sleep(args.interval)
    out = HERE / "patch_counts.json"
    out.write_text(json.dumps({"pid": pid, "counts": total}, indent=2), encoding="utf-8")
    print("total", total)


if __name__ == "__main__":
    main()
