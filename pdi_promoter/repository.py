from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Sequence

from . import diff, introspection, rewrite
from .diff import ArtifactDiff
from .document import InputError, SourceDocument
from .model import Cancelled
from .targetdict import TargetDictionary

# A repository export that needs more than this is refused before the plan
# walks every step record; the operator can still promote it in sections.
MAX_INPUT_BYTES = 512 * 1024 * 1024

_MB = 1024 * 1024
_PROGRESS_EVERY = 10
_NO_CONNECTION = "(no connection)"
_GROUP_BY = ("artifact", "connection", "directory")


@dataclass
class RepositoryRun:
    # The document holds the whole export, credentials included; keeping it out
    # of repr() is what stops a log line from printing 67 MB or a password.
    document: SourceDocument = field(repr=False)
    plan: rewrite.RewritePlan
    diff: diff.DiffModel
    inventory: introspection.Inventory
    jobs: int
    transformations: int

    @property
    def changes(self) -> list[ArtifactDiff]:
        return [artifact for artifact in self.diff.artifacts
                if artifact.status == "changed"]

    def reconcile(self) -> tuple[int, int, int]:
        counts = self.diff.counts()
        return counts["total"], counts["changed"], counts["unchanged"]


def _size_text(size: int) -> str:
    return "%d MB" % (size // _MB) if size >= _MB else "%d bytes" % size


def prepare_repository(document: SourceDocument, target: TargetDictionary,
                       mapping: dict[str, str],
                       progress: Callable[[int, int, str], None] | None = None,
                       cancel: Callable[[], bool] | None = None) -> RepositoryRun:
    """Plan, diff and inventory a repository export in a single pass."""
    # The size guard comes before the plan, so an oversized export is refused
    # before any of the per-step work starts.
    if document.size > MAX_INPUT_BYTES:
        raise InputError("export is %s; the safe limit is %s"
                         % (_size_text(document.size), _size_text(MAX_INPUT_BYTES)))
    # A cancel requested before the call must be noticed before the expensive
    # work, and a zero-artifact repository must still honour it.
    if cancel is not None and cancel():
        raise Cancelled("cancelled by the operator")
    plan = rewrite.plan_document(document, target, mapping)
    model = diff.DiffModel.build(document, plan)
    inventory = introspection.build_inventory(document)

    total = len(model.artifacts)
    for index, artifact in enumerate(model.artifacts):
        if cancel is not None and cancel():
            raise Cancelled("cancelled by the operator")
        if progress is not None and index % _PROGRESS_EVERY == 0:
            progress(index, total, artifact.key.name)
    if progress is not None:
        # The bar must always land on 100%, even when the total is not a
        # multiple of the throttle stride (or is zero).
        progress(total, total, model.artifacts[-1].key.name if total else "")

    counts = document.counts()
    return RepositoryRun(document, plan, model, inventory,
                         counts["jobs"], counts["transformations"])


def group_changes(changes: Sequence[ArtifactDiff],
                  by: str) -> list[tuple[str, list[ArtifactDiff]]]:
    """Bucket changes for the Changes tab; every artifact is kept at least once."""
    if by not in _GROUP_BY:
        raise ValueError("unknown grouping %r; choose artifact, connection, or directory"
                         % by)
    buckets: dict[str, list[ArtifactDiff]] = {}
    for artifact in changes:
        if by == "artifact":
            keys = (artifact.key.label(),)
        elif by == "directory":
            keys = (artifact.key.directory,)
        else:
            # An artifact that touches two connections is reported under both,
            # so this axis answers "who is affected if this mapping is wrong".
            keys = artifact.connections or (_NO_CONNECTION,)
        for key in keys:
            buckets.setdefault(key, []).append(artifact)
    return sorted(buckets.items())
