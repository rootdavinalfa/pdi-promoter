from __future__ import annotations

from dataclasses import dataclass, field
from xml.parsers import expat

# PDI documents never use namespaces or comments inside the elements we index;
# the scanner records byte offsets only, so nothing is ever re-serialized.

_ARTIFACT_TAGS = ("job", "transformation")

_META_TAGS = frozenset((
    "name", "directory", "created_user", "created_date", "modified_user", "modified_date",
))

_FIELD_TAGS = frozenset((
    "name", "type", "table", "sql", "custom_sql", "is_custom_sql", "tablename",
    "schemaname", "filename", "transname", "repeat", "intervalSeconds",
    "intervalMinutes", "schedulerType",
))


def tag_end(data: bytes, i: int) -> int:
    """Index just past the '>' that closes the tag starting at i."""
    quote = 0
    for j in range(i, len(data)):
        byte = data[j]
        if quote:
            if byte == quote:
                quote = 0
        elif byte == 0x22 or byte == 0x27:  # " or '
            quote = byte
        elif byte == 0x3E:  # >
            return j + 1
    raise ValueError("unterminated tag at byte %d" % i)


@dataclass
class ArtifactSpan:
    kind: str
    start: int
    end: int
    depth: int
    meta: dict[str, str] = field(default_factory=dict)
    step_indices: list[int] = field(default_factory=list)
    definition_indices: list[int] = field(default_factory=list)


@dataclass
class ConnectionSpan:
    start: int
    end: int
    depth: int
    artifact: int
    owner_step: int | None
    is_definition: bool
    text: str = ""


@dataclass
class StepSpan:
    kind: str
    start: int
    end: int
    artifact: int
    fields: dict[str, str] = field(default_factory=dict)


@dataclass
class ScanResult:
    root_kind: str
    artifacts: list[ArtifactSpan] = field(default_factory=list)
    connections: list[ConnectionSpan] = field(default_factory=list)
    steps: list[StepSpan] = field(default_factory=list)


def _reject_doctype(*args):
    raise ValueError("DTD not allowed")


class _Scanner:
    """Expat callbacks; allocates only for the whitelisted elements."""

    def __init__(self, data: bytes):
        self.data = data
        self.parser = None
        self.depth = 0
        self.root_kind = ""
        self.artifact_depth = 1
        self.artifact_tag = ""
        self.parents = []
        self.artifacts = []
        self.connections = []
        self.steps = []
        self.artifact = -1
        self.step = None
        self.step_tag = ""
        self.step_depth = 0
        # (tag, depth, span, self_closing) for open recorded elements
        self.records = []
        # (tag, depth, kind, target, parts) for the innermost text holder
        self.texts = []

    # -- handlers ---------------------------------------------------------

    def start_element(self, name, attrs):
        self.depth += 1
        depth = self.depth
        parent = self.parents[-1] if self.parents else ""
        self.parents.append(name)

        if depth == 1:
            self.root_kind = name
            if name in _ARTIFACT_TAGS:
                self._open_artifact(name)
            return
        if (self.root_kind == "repository" and depth == 3
                and name in _ARTIFACT_TAGS
                and parent in ("transformations", "jobs")):
            self._open_artifact(name)
            return
        if self.artifact < 0:
            return

        pos = self.parser.CurrentByteIndex
        if name == "connection":
            span = ConnectionSpan(pos, 0, depth, self.artifact, self.step,
                                  depth == self.artifact_depth + 1)
            index = len(self.connections)
            self.connections.append(span)
            if span.is_definition:
                self.artifacts[self.artifact].definition_indices.append(index)
            self._record(name, depth, span)
            if not span.is_definition:
                self.texts.append((name, depth, "connection", span, []))
            return

        if name == "step" or name == "entry":
            if name == "step":
                if parent != "transformation" or depth != self.artifact_depth + 1:
                    return
            elif parent != "entries" or depth != self.artifact_depth + 2:
                return
            span = StepSpan(name, pos, 0, self.artifact)
            self.steps.append(span)
            self.artifacts[self.artifact].step_indices.append(len(self.steps) - 1)
            self.step = len(self.steps) - 1
            self.step_tag = name
            self.step_depth = depth
            self._record(name, depth, span)
            return

        if name in _META_TAGS:
            if parent == "info" and depth == self.artifact_depth + 2:
                self.texts.append((name, depth, "meta",
                                   (self.artifact, name), []))
                return
            if (self.artifact_tag == "job" and parent == "job"
                    and depth == self.artifact_depth + 1):
                self.texts.append((name, depth, "meta",
                                   (self.artifact, name), []))
                return

        if (self.step is not None and name in _FIELD_TAGS
                and parent == self.step_tag and depth == self.step_depth + 1):
            self.texts.append((name, depth, "field",
                               (self.step, name), []))

    def end_element(self, name):
        depth = self.depth

        if self.texts:
            tag, tag_depth, kind, target, parts = self.texts[-1]
            if tag == name and tag_depth == depth:
                self.texts.pop()
                self._store_text(kind, target, "".join(parts))

        if self.records:
            tag, tag_depth, span, closed = self.records[-1]
            if tag == name and tag_depth == depth:
                self.records.pop()
                if not closed:
                    span.end = self._end_index(self.parser.CurrentByteIndex, span.start)
                if tag in _ARTIFACT_TAGS:
                    self.artifact = -1
                elif tag == "step" or tag == "entry":
                    self.step = None

        self.parents.pop()
        self.depth -= 1

    def char_data(self, data):
        if self.texts:
            self.texts[-1][4].append(data)

    # -- internals --------------------------------------------------------

    def _open_artifact(self, name):
        self.artifact_depth = self.depth
        self.artifact_tag = name
        span = ArtifactSpan(name, self.parser.CurrentByteIndex, 0, self.depth)
        self.artifact = len(self.artifacts)
        self.artifacts.append(span)
        self._record(name, self.depth, span)

    def _record(self, name, depth, span):
        te = tag_end(self.data, span.start)
        closed = self.data[te - 2:te] == b"/>"
        if closed:
            span.end = te
        self.records.append((name, depth, span, closed))

    def _end_index(self, pos, start):
        # Expat points at the '<' of the closing tag. A self-closing tag (whose
        # end handler may report pos == start) is already closed by _record.
        if self.data[pos:pos + 2] == b"</":
            return tag_end(self.data, pos)
        # Never hand back a wrong span: the splice verifier trusts these.
        raise ValueError("unexpected end position %d for tag at %d" % (pos, start))

    def _store_text(self, kind, target, text):
        if kind == "connection":
            target.text = text
        elif kind == "meta":
            self.artifacts[target[0]].meta[target[1]] = text
        else:
            self.steps[target[0]].fields[target[1]] = text


def scan(data: bytes, repository: bool) -> ScanResult:
    """Record byte spans for artifacts, connections, steps and their fields.

    `repository` is accepted for the published signature; the actual root
    element decides the artifact depth, so a mislabelled file still scans
    correctly and Task 3 can reject it on kind alone.
    """
    parser = expat.ParserCreate()
    parser.buffer_text = True
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    scanner = _Scanner(data)
    scanner.parser = parser
    parser.StartElementHandler = scanner.start_element
    parser.EndElementHandler = scanner.end_element
    parser.CharacterDataHandler = scanner.char_data
    parser.StartDoctypeDeclHandler = _reject_doctype
    parser.Parse(data, True)
    return ScanResult(scanner.root_kind, scanner.artifacts,
                      scanner.connections, scanner.steps)
