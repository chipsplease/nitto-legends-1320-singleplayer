"""Launch the extracted 1.003 client fully detached from the caller's console.

    python tools/launch_game.py
    python tools/launch_game.py --exe "C:/path/NittoLegendsBeta.exe"
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_EXE = HERE.parent / "devclient" / "NittoLegendsBeta.exe"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default=str(DEFAULT_EXE))
    args = ap.parse_args()
    exe = Path(args.exe)
    if not exe.exists():
        raise SystemExit(f"missing exe: {exe}")
    DETACHED_PROCESS = 0x00000008
    CREATE_NEW_PROCESS_GROUP = 0x00000200
    CREATE_BREAKAWAY_FROM_JOB = 0x01000000
    # Try to break away from the caller's job so the game survives the tool
    # command that launched it; fall back when the job does not allow it.
    flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB
    kwargs = dict(
        cwd=str(exe.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=flags,
    )
    try:
        p = subprocess.Popen([str(exe)], **kwargs)
    except OSError:
        kwargs["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        p = subprocess.Popen([str(exe)], **kwargs)
    print(p.pid)
    (HERE.parent / "mock" / "game.pid").write_text(str(p.pid), encoding="ascii")


if __name__ == "__main__":
    main()
