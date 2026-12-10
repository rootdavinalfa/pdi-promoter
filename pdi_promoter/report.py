from __future__ import annotations

import datetime
import getpass
import hashlib
import json
from pathlib import Path
from typing import Sequence

from . import atomic
from .diff import ArtifactDiff
from .document import SourceDocument
from .model import Finding
from .profiles import Profile
from .targetdict import TargetDictionary

SCHEMA_VERSION = 1
_HASH_CHUNK = 1024 * 1024


def now_iso() -> str:
    """The only timestamp source: UTC, whole seconds, offset explicit."""
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(_HASH_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _input_summary(path: Path, sha256: str, size: int, mtime: float, kind: str,
                   hosts, counts: dict) -> dict:
    return {
        "path": str(path),
        "filename": Path(path).name,
        "size": int(size),
        "mtime": float(mtime),
        "sha256": sha256,
        "kind": kind,
        "hosts": [str(host) for host in hosts],
        "counts": dict(counts),
    }


def _source_summary(source: SourceDocument) -> dict:
    return _input_summary(source.path, source.sha256, source.size, source.mtime,
                          source.kind, source.hosts(), source.counts())


def _target_summary(target: TargetDictionary) -> dict:
    # The dictionary carries connection metadata, never the blocks; the file is
    # re-read only to hash it, which is how the report pins the exact input.
    path = Path(target.path)
    stat = path.stat()
    counts = {
        "connections": len(target.connections),
        "references": len(target.referenced),
        "conflicts": len(target.conflicts),
    }
    return _input_summary(path, _digest(path), stat.st_size, stat.st_mtime,
                          target.kind, target.hosts(), counts)


def build_report(*, mode: str, profile: Profile, operator: str | None,
                 source: SourceDocument, target: TargetDictionary,
                 output_name: str, output_sha256: str, output_size: int,
                 mapping: dict[str, str], definitions_swapped: int,
                 references_rewritten: int, per_connection_artifacts: dict[str, int],
                 changed: Sequence[ArtifactDiff], findings: Sequence[Finding],
                 products: Sequence[str], product_dir: Path,
                 started_at: str, finished_at: str,
                 inventory_summary: dict | None = None) -> dict:
    """The manifest a promotion is reproduced from; no credential can enter it.

    timestamp is the finish time: the moment the record became true.
    """
    if operator is None:
        try:
            operator = getpass.getuser()
        except (KeyError, OSError):
            operator = "unknown"
    report = {
        "schema_version": SCHEMA_VERSION,
        "timestamp": finished_at,
        "operator": operator,
        "mode": mode,
        "profile": {
            "name": profile.name,
            "source_env": profile.source_env,
            "target_env": profile.target_env,
        },
        "inputs": {
            "source": _source_summary(source),
            "target": _target_summary(target),
        },
        "output": {
            "filename": output_name,
            "sha256": output_sha256,
            "size": int(output_size),
        },
        "mapping": {
            # The profile holds the explicit rules; mapping is what was applied,
            # including the identity fallbacks the operator accepted.
            "rules": dict(profile.connection_map),
            "effective": dict(mapping),
        },
        "connections_swapped": int(definitions_swapped),
        "reference_rewrites": int(references_rewritten),
        "per_connection_artifacts": {
            str(name): int(count) for name, count in per_connection_artifacts.items()},
        "changed_artifacts": [
            {
                "artifact": artifact.key.label(),
                "kind": artifact.key.kind,
                "directory": artifact.key.directory,
                "connections": list(artifact.connections),
                "definitions": int(artifact.definitions),
                "references": int(artifact.references),
            }
            for artifact in changed
        ],
        "warnings": [
            {
                "code": finding.code,
                "message": finding.message,
                "artifact": finding.artifact,
                "connection": finding.connection,
            }
            for finding in findings
        ],
        "products": [str(product) for product in products],
        "product_dir": str(product_dir),
    }
    if inventory_summary is not None:
        report["inventory_summary"] = dict(inventory_summary)
    return report


def write_report(path: Path, report: dict) -> None:
    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    atomic.atomic_write(Path(path), text.encode("utf-8"))
