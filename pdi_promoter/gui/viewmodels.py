from __future__ import annotations

from typing import Sequence

from .. import repository
from ..diff import ArtifactDiff, DiffModel
from ..introspection import Inventory
from ..matching import MappingModel
from ..model import Finding

_SEVERITY_RANK = {"error": 0, "warning": 1}
_DIFF_ORDER = {"changed": 0, "unchanged": 1, "errored": 2}


def validation_lines(findings: Sequence[Finding]) -> list[str]:
    """One line per (severity, code); a repeated code collapses to a count.

    A real repository run emits 184 identical start_timer_not_adopted warnings,
    one per job; rendering them would bury the 17 blocking errors.
    """
    groups: dict[tuple[str, str], list[Finding]] = {}
    order: list[tuple[str, str]] = []
    for finding in findings:
        key = (finding.severity, finding.code)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(finding)
    order.sort(key=lambda key: _SEVERITY_RANK.get(key[0], len(_SEVERITY_RANK)))
    lines = []
    for severity, code in order:
        group = groups[(severity, code)]
        detail = group[0].connection or group[0].artifact
        suffix = " (%s)" % detail if detail else ""
        count = " ×%d" % len(group) if len(group) > 1 else ""
        lines.append("[%s] %s%s: %s%s"
                     % (severity.upper(), code, count, group[0].message, suffix))
    return lines


def mapping_values(model: MappingModel,
                   usage: dict[str, int]) -> list[tuple[str, str, str, str, str]]:
    """Treeview-ready rows: source, target, status, reason, usage."""
    return [(row.source, row.target or "", row.status, row.reason, str(row.usage))
            for row in model.rows(usage)]


def artifact_rows(model: DiffModel) -> list[tuple[str, str, str, str]]:
    """(label, status, "2 defs / 3 refs", connections), changed group first."""
    rows = [(artifact.key.label(), artifact.status,
             "%d defs / %d refs" % (artifact.definitions, artifact.references),
             ", ".join(artifact.connections))
            for artifact in model.artifacts]
    return sorted(rows, key=lambda row: _DIFF_ORDER.get(row[1], len(_DIFF_ORDER)))


def inventory_rows(inventory: Inventory) -> list[tuple[str, str, str, str, str, str]]:
    """The six FR-7 columns; multi-table cells are newline-separated."""
    return [(row.termination_name, row.key.kind, row.schedule_name,
             "\n".join(row.inputs), "\n".join(row.outputs), row.directory)
            for row in inventory.rows]


def changes_rows(changes: Sequence[ArtifactDiff],
                 by: str = "artifact") -> list[tuple[str, str, str, str, str]]:
    """(group, artifact, connections, definitions, references)."""
    rows = []
    for group, artifacts in repository.group_changes(changes, by):
        for artifact in artifacts:
            rows.append((group, artifact.key.label(),
                         ", ".join(artifact.connections),
                         str(artifact.definitions), str(artifact.references)))
    return rows
