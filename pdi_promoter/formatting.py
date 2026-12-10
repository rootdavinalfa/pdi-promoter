from __future__ import annotations

import fnmatch
import time
from pathlib import Path
from typing import Sequence

from .document import SourceDocument
from .profiles import Profile
from .targetdict import TargetDictionary

_KB = 1024.0
_UNITS = ("KB", "MB", "GB", "TB")
_NOT_TRACKED = "(not tracked)"


def human_size(n: int) -> str:
    if n < 1024:
        return "%d bytes" % n
    value = float(n)
    for unit in _UNITS:
        value /= _KB
        if value < _KB or unit == _UNITS[-1]:
            return "%.1f %s" % (value, unit)
    return "%.1f %s" % (value, _UNITS[-1])  # unreachable; keeps type checkers quiet


def short_hash(sha: str) -> str:
    return (sha or "")[:12]


def _host_matches(host: str, pattern: str) -> bool:
    pattern = pattern.strip()
    if not pattern:
        return False
    if "*" in pattern:
        return fnmatch.fnmatchcase(host, pattern)
    return host.startswith(pattern)


def _route_name(profile: Profile, source: bool) -> str:
    declared = profile.source_env if source else profile.target_env
    if declared:
        return declared
    # The convention is dev2uat / uat2prod, so the name still says which side
    # is which when a hand-written profile omits the declared environment.
    head, separator, tail = profile.name.partition("2")
    if separator:
        return head if source else tail
    return profile.name


def env_label(hosts: Sequence[str], profile: Profile | None) -> str:
    if profile is None:
        return "unknown"
    for patterns, source in ((profile.expected_source_hosts, True),
                             (profile.expected_target_hosts, False)):
        for host in hosts:
            if not host:
                continue
            if any(_host_matches(host, pattern) for pattern in patterns):
                route = _route_name(profile, source)
                return "%s (%s)" % (route, host) if route else "unknown"
    return "unknown"


def _time_text(epoch: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(epoch))


def _meta(doc: SourceDocument, key: str) -> str:
    for index in range(len(doc.scan.artifacts)):
        value = (doc.meta(index).get(key) or "").strip()
        if value:
            return value
    return "(none)"


def _directory_text(doc: SourceDocument) -> str:
    directories = doc.directory_set()
    if not directories:
        return "(none)"
    if len(directories) == 1:
        return directories[0]
    return "%s (+%d more)" % (directories[0], len(directories) - 1)


def _names_text(names: Sequence[str]) -> str:
    listed = [name for name in names if name]
    return "%d: %s" % (len(listed), ", ".join(listed)) if listed else "0"


def card_rows(doc: SourceDocument | None) -> list[tuple[str, str]]:
    """The FR-11 provenance fields, in display order. Never a credential."""
    if doc is None:
        return []
    counts = doc.counts()
    return [
        ("Full path", str(doc.path)),
        ("Size", human_size(doc.size)),
        ("Modified", _time_text(doc.mtime)),
        ("SHA-256", doc.sha256),
        ("Kind", doc.kind),
        ("Directory", _directory_text(doc)),
        ("Created by", _meta(doc, "created_user")),
        ("Created date", _meta(doc, "created_date")),
        ("Modified by", _meta(doc, "modified_user")),
        ("Modified date", _meta(doc, "modified_date")),
        ("Jobs", str(counts["jobs"])),
        ("Transformations", str(counts["transformations"])),
        ("Steps/Entries", "%d / %d" % (counts["steps"], counts["entries"])),
        ("Connections", _names_text(doc.names_defined())),
        ("Hosts", ", ".join(doc.hosts()) or "(none)"),
    ]


def target_card_rows(target: TargetDictionary | None, sha256: str = "",
                      mtime_ns: int | None = None) -> list[tuple[str, str]]:
    """Fallback fields for a TargetDictionary that carries no source document.

    `load_target` now keeps the parsed SourceDocument, so Inputs renders the full
    `card_rows`; only flow's zero-connection job-to-job fallback has no document.
    """
    if target is None:
        return []
    modified = _time_text(mtime_ns / 1e9) if mtime_ns else _NOT_TRACKED
    return [
        ("Full path", str(Path(target.path))),
        ("Size", _NOT_TRACKED),
        ("Modified", modified),
        ("SHA-256", sha256 or _NOT_TRACKED),
        ("Kind", target.kind),
        ("Directory", _NOT_TRACKED),
        ("Created by", _NOT_TRACKED),
        ("Created date", _NOT_TRACKED),
        ("Modified by", _NOT_TRACKED),
        ("Modified date", _NOT_TRACKED),
        ("Jobs", _NOT_TRACKED),
        ("Transformations", _NOT_TRACKED),
        ("Steps/Entries", _NOT_TRACKED),
        ("Connections", _names_text(target.names())),
        ("Hosts", ", ".join(target.hosts()) or "(none)"),
    ]
