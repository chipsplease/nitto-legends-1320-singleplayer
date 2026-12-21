"""Tiny OutputDebugString listener (DBWIN_BUFFER) used to read Director traces.

Run in the background before starting the game:
    python tools/dbgview.py --out nitto1320/mock/dbgview.log
"""

from __future__ import annotations

import argparse
import ctypes
import struct
import sys
import time
from ctypes import wintypes
from pathlib import Path

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateEventA.restype = wintypes.HANDLE
k32.CreateEventA.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, ctypes.c_char_p]
k32.CreateFileMappingA.restype = wintypes.HANDLE
k32.CreateFileMappingA.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.DWORD, ctypes.c_char_p]
k32.MapViewOfFile.restype = ctypes.c_void_p
k32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
k32.OpenEventA.restype = wintypes.HANDLE
k32.OpenEventA.argtypes = [wintypes.DWORD, wintypes.BOOL, ctypes.c_char_p]
k32.SetEvent.argtypes = [wintypes.HANDLE]
k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
k32.WaitForSingleObject.restype = wintypes.DWORD
k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
k32.CloseHandle.argtypes = [wintypes.HANDLE]

EVENT_ALL_ACCESS = 0x0001F000
PAGE_READWRITE = 0x04
INFINITE = 0xFFFFFFFF


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="dbgview.log")
    ap.add_argument("--pid", type=int, default=0, help="only log messages from this PID (0 = all)")
    ap.add_argument("--exclude", default="RiftDML,HMDManager", help="comma-separated substrings to skip")
    args = ap.parse_args()
    excludes = [s for s in args.exclude.split(",") if s]
    out = Path(args.out)
    # Clear previous file.
    out.write_text("", encoding="utf-8")
    buffer_ready = k32.CreateEventA(None, False, False, b"DBWIN_BUFFER_READY")
    data_ready = k32.CreateEventA(None, True, False, b"DBWIN_DATA_READY")
    mapping = k32.CreateFileMappingA(wintypes.HANDLE(-1), None, PAGE_READWRITE, 0, 4096, b"DBWIN_BUFFER")
    if not buffer_ready or not data_ready or not mapping:
        raise SystemExit(f"setup failed: {ctypes.get_last_error()}")
    view = k32.MapViewOfFile(mapping, 0x0004, 0, 0, 4096)
    if not view:
        raise SystemExit(f"map failed: {ctypes.get_last_error()}")
    print("DBWIN listener ready", flush=True)
    k32.SetEvent(buffer_ready)
    with out.open("a", encoding="utf-8", buffering=1) as f:
        try:
            while True:
                rc = k32.WaitForSingleObject(data_ready, INFINITE)
                if rc != 0:
                    continue
                raw = ctypes.string_at(view, 4096)
                pid = struct.unpack_from("<I", raw, 0)[0]
                text = raw[4:].split(b"\0", 1)[0]
                try:
                    s = text.decode("mbcs", "replace")
                except Exception:
                    s = text.decode("latin-1", "replace")
                if args.pid and pid != args.pid:
                    k32.SetEvent(buffer_ready)
                    continue
                if any(x.lower() in s.lower() for x in excludes):
                    k32.SetEvent(buffer_ready)
                    continue
                f.write(f"{time.strftime('%H:%M:%S')} [{pid}] {s}\n")
                k32.SetEvent(buffer_ready)
        except KeyboardInterrupt:
            pass
        finally:
            k32.UnmapViewOfFile(view)


if __name__ == "__main__":
    main()
