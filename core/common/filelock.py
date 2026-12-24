"""Cross-process + cross-thread advisory file locking (fcntl.flock).

Concurrent campaign workers are independent OS processes, so a threading.Lock
cannot protect shared append-only files (applications.csv, queues). Every
writer opens its own file descriptor and takes an exclusive advisory lock on
``<path>.lock`` for the duration of a read-modify-append critical section.
"""

from __future__ import annotations

import fcntl
import os
import threading
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.Lock] = defaultdict(threading.Lock)


def _thread_lock_for(key: str) -> threading.Lock:
    with _GUARD:
        return _THREAD_LOCKS[key]


@contextmanager
def locked_path(path: str | os.PathLike[str]) -> Iterator[None]:
    """Hold an exclusive cross-process lock tied to ``path`` (lock file ``<path>.lock``)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_file = target.with_name(target.name + ".lock")
    key = str(lock_file)
    with _thread_lock_for(key):
        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


@contextmanager
def try_locked_path(path: str | os.PathLike[str]) -> Iterator[bool]:
    """Non-blocking variant: yields True when the lock was acquired."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_file = target.with_name(target.name + ".lock")
    key = str(lock_file)
    with _thread_lock_for(key):
        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o600)
        acquired = False
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
            except OSError:
                acquired = False
            yield acquired
        finally:
            if acquired:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(fd)
