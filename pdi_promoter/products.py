from __future__ import annotations

import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence


class ConflictCancelled(Exception):
    """The operator refused to overwrite an existing product."""


def keep_both_name(name: str, when: datetime) -> str:
    """The PRD's Keep both suffix: stem_YYYYMMDD-HHMM.ext."""
    path = Path(name)
    return "%s_%s%s" % (path.stem, when.strftime("%Y%m%d-%H%M"), path.suffix)


def _checked(name: str) -> str:
    # The report advertises its product_dir and the names under it; a name with
    # a separator is not a product this folder contains.
    text = str(name)
    if not text or text in (".", "..") or "/" in text or "\\" in text:
        raise ValueError("product name %r is not a plain filename" % (name,))
    return text


class ProductWriter:
    """Stage every product beside its destination, then publish in one phase.

    stage() never touches a final name, so a run that fails between stage and
    commit leaves the folder as it was. commit() replaces in the order given;
    the caller stages promotion_report.json last.
    """

    def __init__(self, folder: Path, on_conflict: Callable[[str], str] | None = None,
                 clock: Callable[[], datetime] = datetime.now):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.on_conflict = on_conflict
        self.clock = clock
        self._staged: list[tuple[Path, Path]] = []

    def resolve(self, names: Sequence[str]) -> list[tuple[Path, str]]:
        """Final path and action for each name, before anything is written."""
        resolved = []
        for name in names:
            name = _checked(name)
            final = self.folder / name
            if not final.exists():
                resolved.append((final, "overwrite"))
                continue
            action = self._decide(name)
            if action == "cancel":
                raise ConflictCancelled(
                    "%s already exists in %s; the write was cancelled."
                    % (name, self.folder))
            if action == "keep":
                final = self._keep_path(name)
            resolved.append((final, action))
        return resolved

    def stage(self, name: str, data: bytes) -> Path:
        """Write data to a hidden temp file; the final name is still untouched."""
        final, _action = self.resolve([name])[0]
        handle, temp_name = tempfile.mkstemp(
            prefix="." + final.name + ".", suffix=".tmp", dir=str(self.folder))
        temp = Path(temp_name)
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            try:
                temp.unlink()
            except OSError:
                pass
            raise
        self._staged.append((final, temp))
        return temp

    def commit(self) -> list[Path]:
        """Publish every staged file, in the order it was staged."""
        staged, self._staged = self._staged, []
        written = []
        try:
            for final, temp in staged:
                os.replace(temp, final)
                written.append(final)
        except BaseException:
            for _final, temp in staged[len(written):]:
                try:
                    temp.unlink()
                except OSError:
                    pass
            raise
        return written

    def abort(self) -> None:
        staged, self._staged = self._staged, []
        for _final, temp in staged:
            try:
                temp.unlink()
            except FileNotFoundError:
                pass

    def _decide(self, name: str) -> str:
        # No handler means no permission to clobber; cancel is the safe default.
        action = "cancel" if self.on_conflict is None else self.on_conflict(name)
        if action not in ("overwrite", "keep", "cancel"):
            raise ValueError(
                "on_conflict(%r) returned %r; answer overwrite, keep or cancel."
                % (name, action))
        return action

    def _keep_path(self, name: str) -> Path:
        base = Path(keep_both_name(name, self.clock()))
        final = self.folder / base
        counter = 2
        while final.exists():
            final = self.folder / ("%s-%d%s" % (base.stem, counter, base.suffix))
            counter += 1
        return final
