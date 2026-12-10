from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import document


@dataclass(frozen=True)
class TargetConnection:
    name: str
    host: str
    database: str
    type: str
    access: str
    port: str
    # The block is copied into the output byte for byte, credentials included;
    # keeping it out of repr() is what stops a log line from leaking them.
    block: bytes = field(repr=False)


@dataclass
class TargetDictionary:
    path: Path
    kind: str
    connections: dict[str, TargetConnection] = field(default_factory=dict)
    referenced: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    # The parsed export, kept for the Inputs provenance card. repr=False mirrors
    # flow.Inputs.source: the document carries every raw credential block.
    source_document: document.SourceDocument | None = field(default=None, repr=False)

    def names(self) -> list[str]:
        return list(self.connections)

    def hosts(self) -> tuple[str, ...]:
        return tuple(sorted({c.host for c in self.connections.values() if c.host}))


def _mode(path: Path) -> str:
    # The root element decides the mode; load_source then rejects anything that
    # turns out not to be a PDI document with its own clearer message.
    try:
        with open(path, "rb") as fh:
            head = fh.read(65536)
    except OSError:
        return "single"
    return "repository" if document.detect_kind(head) == "repository" else "single"


def load_target(path: Path) -> TargetDictionary:
    path = Path(path)
    source = document.load_source(path, _mode(path))
    connections: dict[str, TargetConnection] = {}
    conflicts: list[str] = []
    for d in source.definitions():
        if not d.name:
            continue
        known = connections.get(d.name)
        if known is None:
            connections[d.name] = TargetConnection(
                d.name, d.host, d.database, d.type, d.access, d.port, d.block)
        elif known.block != d.block and d.name not in conflicts:
            conflicts.append(d.name)
    if not connections:
        raise document.InputError(
            "%s contains no named <connection> definitions; load a Target artifact or "
            "repository export that defines the connections to use." % path.name)
    return TargetDictionary(path, source.kind, connections,
                            tuple(dict.fromkeys(r.name for r in source.references())),
                            tuple(conflicts), source)
