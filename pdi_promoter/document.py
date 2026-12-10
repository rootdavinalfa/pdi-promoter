from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree
from xml.parsers import expat

from . import xmlscan
from .model import MODES, ArtifactKey

# The scanner works on bytes and reports the root element's real name; every
# mode decision below is made from that name, never from the caller's flag.
_ARTIFACT_KINDS = ("job", "transformation")
_ROOT_KINDS = ("job", "transformation", "repository")
_REPOSITORY_SECTIONS = ("transformations", "jobs")
_SECTION_TAGS = frozenset(_REPOSITORY_SECTIONS)
_ROOT_TAG = re.compile(rb"<([A-Za-z_][A-Za-z0-9_.:-]*)")


class InputError(Exception):
    """A load failure whose message tells the operator what to do next."""


@dataclass(frozen=True)
class ConnDef:
    name: str
    host: str
    database: str
    type: str
    access: str
    port: str
    # The block carries the encrypted password; repr() must never print it.
    block: bytes = field(repr=False)
    artifact: int


@dataclass(frozen=True)
class ConnRef:
    name: str
    artifact: int
    step: int | None


def detect_kind(data: bytes) -> str:
    """The root element's name when it is a PDI document, else "unknown"."""
    text = data[3:] if data.startswith(b"\xef\xbb\xbf") else data
    i = 0
    while True:
        while i < len(text) and text[i] in b" \t\r\n":
            i += 1
        if text.startswith(b"<?", i):
            close = text.find(b"?>", i + 2)
            if close < 0:
                return "unknown"
            i = close + 2
        elif text.startswith(b"<!--", i):
            close = text.find(b"-->", i + 4)
            if close < 0:
                return "unknown"
            i = close + 3
        else:
            break
    match = _ROOT_TAG.match(text, i)
    if not match:
        return "unknown"
    name = match.group(1).decode("ascii", "replace")
    return name if name in _ROOT_KINDS else "unknown"


@dataclass
class SourceDocument:
    path: Path
    data: bytes
    sha256: str
    size: int
    mtime: float
    kind: str
    scan: xmlscan.ScanResult

    def __repr__(self) -> str:
        # The default dataclass repr would print every raw credential block.
        return ("SourceDocument(path=%r, kind=%r, size=%r, sha256=%r)"
                % (self.path, self.kind, self.size, self.sha256))

    def artifact_key(self, i: int) -> ArtifactKey:
        span = self.scan.artifacts[i]
        return ArtifactKey(span.kind, span.meta.get("directory", ""),
                           span.meta.get("name", ""))

    def meta(self, i: int) -> dict[str, str]:
        return self.scan.artifacts[i].meta

    def definitions(self) -> list[ConnDef]:
        found = []
        for span in self.scan.connections:
            if not span.is_definition:
                continue
            # ElementTree decodes the entities; the raw slice below is what
            # Task 4 splices into the output, byte for byte. A block slice of a
            # well-formed document always parses on its own.
            block = self.data[span.start:span.end]
            element = ElementTree.fromstring(block)
            found.append(ConnDef(
                name=element.findtext("name") or "",
                host=element.findtext("server") or "",
                database=element.findtext("database") or "",
                type=element.findtext("type") or "",
                access=element.findtext("access") or "",
                port=element.findtext("port") or "",
                block=block,
                artifact=span.artifact,
            ))
        return found

    def references(self) -> list[ConnRef]:
        # Empty and self-closing leaves are no-ops for rewriting, so they are
        # skipped rather than reported with an empty name.
        return [ConnRef(span.text, span.artifact, span.owner_step)
                for span in self.scan.connections
                if not span.is_definition and span.text.strip()]

    def names_defined(self) -> list[str]:
        return list(dict.fromkeys(d.name for d in self.definitions()))

    def names_referenced(self) -> list[str]:
        return list(dict.fromkeys(r.name for r in self.references()))

    def hosts(self) -> tuple[str, ...]:
        return tuple(sorted({d.host for d in self.definitions() if d.host}))

    def counts(self) -> dict[str, int]:
        kinds = [a.kind for a in self.scan.artifacts]
        step_kinds = [s.kind for s in self.scan.steps]
        return {
            "jobs": kinds.count("job"),
            "transformations": kinds.count("transformation"),
            "steps": step_kinds.count("step"),
            "entries": step_kinds.count("entry"),
            "connections": sum(1 for c in self.scan.connections if c.is_definition),
        }

    def directory_set(self) -> list[str]:
        return sorted({a.meta["directory"] for a in self.scan.artifacts
                       if a.meta.get("directory")})


class _SectionsFound(Exception):
    pass


def _sections(data: bytes) -> set:
    """Names of the root's direct children, stopping once both are known."""
    found = set()
    parser = expat.ParserCreate()
    depth = [0]

    def start_element(name, attrs):
        depth[0] += 1
        if depth[0] == 2:
            found.add(name)
            if _SECTION_TAGS <= found:
                raise _SectionsFound

    def end_element(name):
        depth[0] -= 1

    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    try:
        parser.Parse(data, True)
    except _SectionsFound:
        pass
    return found


def load_source(path: Path, mode: str) -> SourceDocument:
    path = Path(path)
    name = path.name
    if mode not in MODES:
        raise InputError("%s was loaded with the unknown mode %r; choose single or repository."
                         % (name, mode))
    try:
        stat = path.stat()
    except FileNotFoundError:
        raise InputError("%s does not exist; check the path and try again." % name)
    except OSError as exc:
        raise InputError("%s could not be read (%s); check its permissions and try again."
                         % (name, exc.strerror or exc))
    if stat.st_size == 0:
        raise InputError("%s is empty; re-export it from Spoon and try again." % name)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise InputError("%s could not be read (%s); check its permissions and try again."
                         % (name, exc.strerror or exc))
    if not data:
        raise InputError("%s is empty; re-export it from Spoon and try again." % name)
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as exc:
        line = data.count(b"\n", 0, exc.start) + 1
        column = exc.start - data.rfind(b"\n", 0, exc.start)
        raise InputError(
            "%s is not UTF-8 (line %d, column %d); PDI exports are UTF-8, "
            "so re-export it from Spoon and try again." % (name, line, column))
    try:
        scanned = xmlscan.scan(data, mode == "repository")
    except expat.ExpatError as exc:
        raise InputError("%s is not valid XML (line %d, column %d); re-export it from Spoon "
                         "and try again." % (name, exc.lineno, exc.offset + 1))
    except ValueError:
        # The scanner refuses a DTD, and refuses encodings whose byte offsets
        # do not match the bytes it reads (a UTF-16 body decodes as UTF-8 NULs).
        raise InputError("%s could not be parsed safely (a DTD or an unsupported encoding); "
                         "re-export it from Spoon as UTF-8 and try again." % name)
    root = scanned.root_kind
    if root not in _ROOT_KINDS:
        raise InputError("%s has an unrecognized root element <%s>; load a job, transformation, "
                         "or repository export." % (name, root))
    if mode == "single" and root == "repository":
        raise InputError("%s is a repository export, not a single artifact; switch to "
                         "Repository mode and try again." % name)
    if mode == "repository" and root in _ARTIFACT_KINDS:
        raise InputError("%s is not a repository export; this is a single artifact, "
                         "use Single-file mode." % name)
    if root == "repository":
        # A repository that yielded an artifact of a kind proves that section
        # exists. Only when one side is empty does an extra pass have to tell
        # an empty section from a missing one.
        have_job = any(a.kind == "job" for a in scanned.artifacts)
        have_trans = any(a.kind == "transformation" for a in scanned.artifacts)
        if not (have_job and have_trans):
            sections = _sections(data)
            if have_trans:
                sections.add("transformations")
            if have_job:
                sections.add("jobs")
            missing = ["<%s>" % tag for tag in _REPOSITORY_SECTIONS if tag not in sections]
            if missing:
                raise InputError("%s has a <repository> root but is missing its %s section%s; "
                                 "re-export the repository from Spoon and try again."
                                 % (name, " and ".join(missing), "" if len(missing) == 1 else "s"))
    return SourceDocument(
        path=path,
        data=data,
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        mtime=stat.st_mtime,
        kind=root,
        scan=scanned,
    )
