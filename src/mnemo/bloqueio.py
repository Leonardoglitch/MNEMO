"""Bloqueio exclusivo entre processos (Windows e Unix)."""

from __future__ import annotations

import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


@contextmanager
def bloqueio_de_ficheiro(caminho: Path) -> Iterator[None]:
    """Espera até ser o único processo com o bloqueio; o SO liberta-o se o processo morrer."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with open(caminho, "a+b") as f:
        if sys.platform == "win32":
            import msvcrt

            f.seek(0)
            while True:
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.2)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)
