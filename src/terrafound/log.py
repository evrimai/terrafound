from __future__ import annotations

import sys
import time

VERBOSE = False


def info(msg: str) -> None:
    print(f"terrafound [{time.strftime('%H:%M:%S')}]: {msg}", file=sys.stderr, flush=True)


def warn(msg: str) -> None:
    print(f"terrafound: warning: {msg}", file=sys.stderr, flush=True)


def debug(msg: str) -> None:
    if VERBOSE:
        print(f"terrafound [{time.strftime('%H:%M:%S')}]: {msg}", file=sys.stderr, flush=True)
