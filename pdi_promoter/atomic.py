from __future__ import annotations

import os
import stat
import uuid
from pathlib import Path
from typing import Iterable

# Products are written beside their destination and renamed into place, so a
# failure can never leave a half-written artifact where the operator looks.

_OWNER_ONLY = 0o600


def atomic_write_chunks(path: Path, chunks: Iterable[bytes]) -> None:
    path = Path(path)
    # The product carries credentials, so never widen the mode the operator
    # chose; a brand-new product is owner-only.
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        mode = _OWNER_ONLY
    temp = path.parent / (".%s.tmp-%d-%s" % (path.name, os.getpid(), uuid.uuid4().hex[:12]))
    # Outside the cleanup scope: only a temp this call created may be unlinked.
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            for chunk in chunks:
                fh.write(chunk)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(temp, mode)  # the umask may have narrowed the create
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def atomic_write(path: Path, data: bytes) -> None:
    atomic_write_chunks(path, (data,))
