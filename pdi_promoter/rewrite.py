from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree
from xml.parsers import expat

from . import xmlscan
from .model import Finding
from .targetdict import TargetDictionary

# Products are verified by re-reading the file, so the write buffer exists only
# to keep a 67 MB document from being copied whole into one bytes object.
_BUFFER = 1024 * 1024

# All eight, and a schedule is adopted only when both entries carry all eight.
_TIMER_FIELDS = ("repeat", "schedulerType", "intervalSeconds", "intervalMinutes",
                 "hour", "minutes", "weekDay", "DayOfMonth")

# The scanner's field whitelist is a published 14-key contract, so the timer
# fields it omits are located inside the entry span instead of widening it.
# PDI writes these eight as flat children of the Start entry.
_TIMER_TAG = re.compile(
    rb"<(" + b"|".join(name.encode("ascii") for name in _TIMER_FIELDS) + rb")>"
    rb"([^<]*)</\1>")

# XML allows "</connection >", so the close tag is located by its real start
# instead of assuming a fixed length; a fixed length corrupts the output.
_CLOSE_CONNECTION = re.compile(rb"</connection\s*>")

# A Start entry is the one whose <start> flag is Y; a Dummy SPECIAL entry has
# <dummy>Y</dummy> instead and must never receive the schedule.
_START_FLAG = re.compile(rb"<start>\s*Y\s*</start>")


@dataclass(frozen=True)
class Splice:
    start: int
    end: int
    # A definition replacement holds the Target block, credentials included;
    # keeping it out of repr() is what stops a log line from leaking them.
    replacement: bytes = field(repr=False)
    kind: str  # "definition" | "reference" | "start_timer"


@dataclass
class RewritePlan:
    splices: list[Splice] = field(default_factory=list)
    mapping: dict[str, str] = field(default_factory=dict)

    def render(self, data: bytes) -> bytes:
        ordered = self._ordered(len(data))
        parts = []
        pos = 0
        for s in ordered:
            parts.append(data[pos:s.start])
            parts.append(s.replacement)
            pos = s.end
        parts.append(data[pos:])
        return b"".join(parts)

    def write_stream(self, data: bytes, out) -> None:
        pos = 0
        for s in self._ordered(len(data)):
            _write_bounded(out, data, pos, s.start)
            if s.replacement:
                out.write(s.replacement)
            pos = s.end
        _write_bounded(out, data, pos, len(data))

    def render_fragment(self, data: bytes, start: int, end: int) -> bytes:
        parts = []
        pos = start
        for s in self._ordered(len(data)):
            if s.end <= start or s.start >= end:
                continue
            if s.start < start or s.end > end:
                raise ValueError("splice at byte %d crosses the fragment %d..%d"
                                 % (s.start, start, end))
            parts.append(data[pos:s.start])
            parts.append(s.replacement)
            pos = s.end
        parts.append(data[pos:end])
        return b"".join(parts)

    def _ordered(self, data_len: int) -> list[Splice]:
        return _ordered_splices(self.splices, data_len)


def _ordered_splices(splices: list[Splice], data_len: int) -> list[Splice]:
    ordered = sorted(splices, key=lambda s: s.start)
    pos = 0
    for s in ordered:
        if s.start < pos:
            raise ValueError("overlapping splices at byte %d" % s.start)
        if s.end > data_len or s.end < s.start:
            raise ValueError("splice at byte %d..%d is outside the data" % (s.start, s.end))
        pos = s.end
    return ordered


def _write_bounded(out, data: bytes, start: int, end: int) -> None:
    while start < end:
        stop = min(start + _BUFFER, end)
        out.write(data[start:stop])
        start = stop


def _escape_text(text: str) -> bytes:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .encode("utf-8"))


def _reference_text_span(data: bytes, span) -> tuple[int, int]:
    """Text offsets inside a <connection> leaf, derived from the real close tag."""
    start = xmlscan.tag_end(data, span.start)
    end = data.rfind(b"<", start, span.end)
    if end < start or not _CLOSE_CONNECTION.fullmatch(data, end, span.end):
        raise ValueError("the <connection> at byte %d has no recognizable close tag"
                         % span.start)
    try:
        element = ElementTree.fromstring(data[span.start:span.end])
    except ElementTree.ParseError:
        element = None
    if element is None or (element.text or "") != span.text:
        raise ValueError("the <connection> at byte %d does not reconstruct cleanly"
                         % span.start)
    return start, end


def _definition_pairs(source) -> list[tuple]:
    # definitions() walks the scan in order, so the nth definition belongs to
    # the nth definition span. A length mismatch would splice the wrong block.
    spans = [c for c in source.scan.connections if c.is_definition]
    defs = source.definitions()
    if len(spans) != len(defs):
        raise ValueError("definition spans and blocks disagree (%d vs %d)"
                         % (len(spans), len(defs)))
    return list(zip(defs, spans))


def plan_document(source, target: TargetDictionary, mapping: dict[str, str]) -> RewritePlan:
    # Hand-edited padding is normalized on both sides, so a definition can
    # never be swapped while its reference keeps a name the file no longer
    # defines (or the reverse). Real PDI names are never padded.
    wanted = {name.strip(): target.connections[value] for name, value in mapping.items()}
    data = source.data
    splices = []

    for definition, span in _definition_pairs(source):
        chosen = wanted.get(definition.name.strip())
        if chosen is not None:
            # Wholesale, even for an identity mapping: the Target block carries
            # the Target credentials and options, not just the host.
            splices.append(Splice(span.start, span.end, chosen.block, "definition"))

    for span in source.scan.connections:
        # Mirrors SourceDocument.references(): self-closing and blank leaves
        # are no-ops, and an unchanged name needs no splice.
        if span.is_definition or not span.text.strip():
            continue
        name = span.text.strip()
        chosen = wanted.get(name)
        if chosen is None or name == chosen.name.strip():
            continue
        start, end = _reference_text_span(data, span)
        splices.append(Splice(start, end, _escape_text(chosen.name.strip()), "reference"))

    splices.sort(key=lambda s: s.start)
    return RewritePlan(splices, dict(mapping))


def _timer_values(data: bytes, span) -> dict[str, tuple[int, int]]:
    """Inner text ranges of the eight timing fields, keyed by field name."""
    found = {}
    for match in _TIMER_TAG.finditer(data, span.start, span.end):
        found.setdefault(match.group(1).decode("ascii"), (match.start(2), match.end(2)))
    return found


def _start_entry(document, artifact: int):
    for span in document.scan.steps:
        if span.artifact != artifact or span.fields.get("type") != "SPECIAL":
            continue
        if _START_FLAG.search(document.data, span.start, span.end):
            return span
    return None


def plan_start_timer(source, target_job, target_artifact: int) -> list[Splice]:
    if target_job is None or not 0 <= target_artifact < len(target_job.scan.artifacts):
        return []
    key = target_job.artifact_key(target_artifact)
    if key.kind != "job":
        return []
    # Both sides must agree on (name, directory), so a mismatched index can
    # never copy one job's schedule onto another.
    match = next((i for i in range(len(source.scan.artifacts))
                  if source.artifact_key(i) == key), None)
    if match is None:
        return []
    source_entry = _start_entry(source, match)
    target_entry = _start_entry(target_job, target_artifact)
    if source_entry is None or target_entry is None:
        return []

    target_values = _timer_values(target_job.data, target_entry)
    source_values = _timer_values(source.data, source_entry)
    # All-or-nothing: adopting only the fields a partial Target entry carries
    # would leave a hybrid schedule that matches neither environment.
    if any(name not in source_values or name not in target_values for name in _TIMER_FIELDS):
        return []
    splices = []
    for name in _TIMER_FIELDS:
        start, end = source_values[name]
        wanted = target_values[name]
        replacement = target_job.data[wanted[0]:wanted[1]]
        if source.data[start:end] == replacement:
            continue
        splices.append(Splice(start, end, replacement, "start_timer"))
    return sorted(splices, key=lambda s: s.start)


def _owner(source: bytes, offset: int) -> str | None:
    try:
        scanned = xmlscan.scan(source, True)
    except (expat.ExpatError, ValueError):
        return None
    for span in scanned.artifacts:
        if span.start <= offset < span.end:
            return "%s:%s/%s" % (span.kind, span.meta.get("directory", ""),
                                 span.meta.get("name", ""))
    return None


def _finding(source: bytes, offset: int) -> Finding:
    owner = _owner(source, offset)
    where = owner or "the source document"
    return Finding(
        code="unexpected_change",
        severity="error",
        message="the written file differs from the source at byte %d in %s, outside the "
                "planned changes; re-run the promotion before importing." % (offset, where),
        artifact=owner,
    )


def verify_spans(source: bytes, output_path: Path, splices: list[Splice]) -> list[Finding]:
    """Prove the written file is the source plus exactly the planned splices."""
    output = Path(output_path).read_bytes()
    ordered = _ordered_splices(splices, len(source))
    src_pos = 0
    out_pos = 0
    for s in ordered:
        length = s.start - src_pos
        if output[out_pos:out_pos + length] != source[src_pos:s.start]:
            return [_finding(source, src_pos)]
        # The brief's algorithm stops at the untouched runs; comparing the
        # replacement too also catches corruption inside a swapped block.
        if output[out_pos + length:out_pos + length + len(s.replacement)] != s.replacement:
            return [_finding(source, s.start)]
        src_pos = s.end
        out_pos += length + len(s.replacement)
    tail = source[src_pos:]
    if output[out_pos:out_pos + len(tail)] != tail:
        return [_finding(source, src_pos)]
    out_pos += len(tail)
    if out_pos != len(output):
        return [_finding(source, src_pos)]
    return []
