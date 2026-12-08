from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Iterable

# Products are written beside their destination and renamed into place, so a
# failure can never leave a half-written artifact where the operator looks.


def atomic_write_chunks(path: Path, chunks: Iterable[bytes]) -> None:
    path = Path(path)
    temp = path.parent / (".%s.tmp-%d-%s" % (path.name, os.getpid(), uuid.uuid4().hex[:12]))
    try:
        with open(temp, "wb") as fh:
            for chunk in chunks:
                fh.write(chunk)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def atomic_write(path: Path, data: bytes) -> None:
    atomic_write_chunks(path, (data,))
