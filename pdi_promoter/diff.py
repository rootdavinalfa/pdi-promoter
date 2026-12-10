from __future__ import annotations

import difflib
import re
from bisect import bisect_right
from dataclasses import dataclass

from .document import SourceDocument
from .model import ArtifactKey
from .rewrite import RewritePlan

# A copied or saved hunk is evidence, so only the secret value is destroyed:
# every line, prefix and indentation stays exactly as displayed.
_PASSWORD = re.compile(r"(<password>).*?(</password>)", re.DOTALL | re.IGNORECASE)
_ENCRYPTED = re.compile(r"Encrypted\s+\S+", re.IGNORECASE)


def redact(text: str) -> str:
    """Destroy password values in a diff sunk to the clipboard or a file."""
    text = _PASSWORD.sub(r"\g<1>***\g<2>", text)
    return _ENCRYPTED.sub("Encrypted ***", text)


@dataclass
class ArtifactDiff:
    key: ArtifactKey
    status: str  # "changed" | "unchanged" | "errored"
    definitions: int
    references: int
    connections: tuple[str, ...]
    start: int
    end: int
    error: str | None = None

    def unified(self, data: bytes, plan: RewritePlan, changes_only: bool = False,
                context: int = 3) -> str:
        """The artifact's own hunk: the plan is never run over the whole document."""
        old = data[self.start:self.end]
        try:
            new = plan.render_fragment(data, self.start, self.end)
        except Exception as exc:
            label = self.key.label()
            return "--- %s\n+++ %s:target\n@@ rendering failed @@\n%s\n" % (label, label, exc)
        label = self.key.label()
        lines = difflib.unified_diff(
            old.decode("utf-8", "replace").splitlines(),
            new.decode("utf-8", "replace").splitlines(),
            fromfile=label, tofile=label + ":target",
            lineterm="", n=0 if changes_only else context)
        return "\n".join(lines)


@dataclass
class DiffModel:
    artifacts: list[ArtifactDiff]

    @classmethod
    def build(cls, document: SourceDocument, plan: RewritePlan) -> DiffModel:
        spans = document.scan.artifacts
        data = document.data
        buckets: list[list] = [[] for _ in spans]
        starts = [span.start for span in spans]
        for splice in plan.splices:
            index = bisect_right(starts, splice.start) - 1
            # A splice outside every artifact would put a change in no row at
            # all, so the operator's evidence would silently omit it.
            assert index >= 0 and splice.end <= spans[index].end, (
                "the splice at byte %d..%d is outside every artifact"
                % (splice.start, splice.end))
            buckets[index].append(splice)

        definitions, references, reference_starts = _source_names(document)
        artifacts = []
        for index, span in enumerate(spans):
            splices = buckets[index]
            status, error = "unchanged", None
            if splices:
                try:
                    rendered = plan.render_fragment(data, span.start, span.end)
                except Exception as exc:
                    status, error = "errored", str(exc)
                else:
                    if rendered != data[span.start:span.end]:
                        status = "changed"
            names = sorted({name for name in (
                _source_name(s, definitions, references, reference_starts)
                for s in splices) if name})
            artifacts.append(ArtifactDiff(
                key=document.artifact_key(index),
                status=status,
                # A start_timer splice counts in neither column, yet it can be
                # the only reason its job is "changed".
                definitions=sum(1 for s in splices if s.kind == "definition"),
                references=sum(1 for s in splices if s.kind == "reference"),
                connections=tuple(names),
                start=span.start,
                end=span.end,
                error=error,
            ))
        return cls(artifacts)

    def counts(self) -> dict[str, int]:
        statuses = [artifact.status for artifact in self.artifacts]
        return {
            "total": len(statuses),
            "changed": statuses.count("changed"),
            "unchanged": statuses.count("unchanged"),
            "errored": statuses.count("errored"),
        }

    def changed(self) -> list[ArtifactDiff]:
        return [artifact for artifact in self.artifacts if artifact.status == "changed"]

    def filter_connection(self, name: str) -> list[ArtifactDiff]:
        return [artifact for artifact in self.artifacts if name in artifact.connections]

    def combined_report(self, data: bytes, plan: RewritePlan) -> str:
        # Only changed artifacts are rendered, each from its own fragment, so a
        # 67 MB document is never line-diffed as one piece.
        sections = []
        for artifact in self.changed():
            text = artifact.unified(data, plan)
            if text:
                sections.append("=== %s ===\n%s" % (artifact.key.label(), redact(text)))
        return "\n\n".join(sections)


def _source_names(document: SourceDocument):
    """Locate each definition's and each reference's source name by offset."""
    definition_spans = [c for c in document.scan.connections if c.is_definition]
    blocks = document.definitions()
    if len(blocks) != len(definition_spans):
        raise ValueError("definition blocks and spans disagree (%d vs %d)"
                         % (len(blocks), len(definition_spans)))
    # definitions() walks the scan in order, so the nth block belongs to the
    # nth definition span; block offsets are the span starts by construction.
    definitions = {span.start: definition.name.strip() for definition, span in
                   zip(blocks, definition_spans)}
    references = [c for c in document.scan.connections if not c.is_definition]
    return definitions, references, [span.start for span in references]


def _source_name(splice, definitions, references, reference_starts) -> str:
    name = definitions.get(splice.start)
    if name is not None:
        return name
    index = bisect_right(reference_starts, splice.start) - 1
    if index >= 0:
        span = references[index]
        if span.start <= splice.start and splice.end <= span.end:
            return span.text.strip()
    return ""
