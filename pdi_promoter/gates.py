from __future__ import annotations

import fnmatch
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from . import matching
from .document import SourceDocument
from .model import Finding
from .profiles import Profile
from .targetdict import TargetDictionary

# A schema name hardcoded in SQL survives a connection swap; it is a silent
# route to the source environment even after every host has been rewritten.
_SQL_SCHEMA = re.compile(r"\b\w+_(dev|uat|prod|test)\.\w+", re.IGNORECASE)

_HASH_BLOCK = 1024 * 1024


@dataclass(frozen=True)
class AuditRow:
    connection: str
    status: str  # "identical" | "renamed" | "unmapped"
    source_usage: int
    target_present: bool
    note: str


def _file_sha256(path: Path) -> str | None:
    """None when the file cannot be read; the gate then stays silent."""
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(_HASH_BLOCK), b""):
                digest.update(block)
    except OSError:
        return None
    return digest.hexdigest()


def _normalized(mapping) -> dict:
    return {name.strip(): value for name, value in (mapping or {}).items()}


def _rules(profile: Profile) -> set:
    return {name.strip() for name in profile.connection_map}


def _host_matches(host: str, pattern: str) -> bool:
    if "*" in pattern:
        return fnmatch.fnmatchcase(host, pattern)
    return host.startswith(pattern)


def _hosts_text(hosts: Iterable[str]) -> str:
    listed = sorted(hosts)
    return ", ".join(listed) if listed else "none"


def _under(directory: str, root: str) -> bool:
    """True when directory is root itself or a descendant of it."""
    directory = directory.rstrip("/") or "/"
    root = root.rstrip("/") or "/"
    return root == "/" or directory == root or directory.startswith(root + "/")


def _suggestions(source_names: Sequence[str], target_names: Sequence[str]) -> dict:
    return matching.rank_suggestions(list(source_names), list(target_names))


def _suggestion_note(suggestion) -> str:
    if suggestion is None or suggestion.target is None:
        if suggestion is not None and suggestion.reason == "ambiguous":
            return "ambiguous; candidates: %s" % ", ".join(suggestion.candidates)
        return "no similar name in the target"
    return "suggested %r (%s), but no rule is set" % (suggestion.target, suggestion.reason)


def _unmapped_message(raw: str, twin: str | None) -> str:
    if twin is not None and twin != raw:
        # The dictionary has this name, just spelled with different padding, and
        # the rewriter indexes raw names, so only an explicit rule can reach it.
        return ("the source connection %r has no rule, and the target defines %r with "
                "different padding, so the rewrite cannot match it; add an explicit rule "
                "or fix the spelling in Spoon." % (raw, twin))
    return ("the source connection %r has no rule and no connection of that name in the "
            "target; map it to a target connection before importing." % raw)


def check_inputs(source: SourceDocument, target: TargetDictionary) -> list[Finding]:
    found = []
    target_sha = _file_sha256(Path(target.path))
    if target_sha is not None and target_sha == source.sha256:
        found.append(Finding(
            code="same_file",
            severity="error",
            message="the source and the target are the same file (%s); pick the Target "
                    "artifact exported from the other environment."
                    % Path(target.path).name,
        ))
    source_hosts = set(source.hosts())
    target_hosts = set(target.hosts())
    # Two empty sets are not evidence of a shared environment, they are evidence
    # of two artifacts that define no host at all.
    if source_hosts and source_hosts == target_hosts:
        found.append(Finding(
            code="same_environment",
            severity="error",
            message="the source and the target define the same hosts (%s), so the promotion "
                    "would point the target at itself; pick the other environment's target."
                    % _hosts_text(source_hosts),
        ))
    return found


def check_profile_direction(source: SourceDocument, target: TargetDictionary,
                            profile: Profile) -> list[Finding]:
    source_hosts = list(source.hosts())
    target_hosts = list(target.hosts())
    source_patterns = list(profile.expected_source_hosts)
    target_patterns = list(profile.expected_target_hosts)
    found = []
    for pattern in source_patterns:
        if not any(_host_matches(host, pattern) for host in source_hosts):
            found.append(Finding(
                code="profile_direction", severity="error",
                message="the profile %r expects source hosts matching %r, but the source "
                        "hosts are %s; check the selected profile and source file."
                        % (profile.name, pattern, _hosts_text(source_hosts)),
            ))
    for pattern in target_patterns:
        if not any(_host_matches(host, pattern) for host in target_hosts):
            found.append(Finding(
                code="profile_direction", severity="error",
                message="the profile %r expects target hosts matching %r, but the target "
                        "hosts are %s; check the selected target file."
                        % (profile.name, pattern, _hosts_text(target_hosts)),
            ))
    for pattern in target_patterns:
        matched = [host for host in source_hosts if _host_matches(host, pattern)]
        if matched:
            found.append(Finding(
                code="profile_direction", severity="error",
                message="the source hosts %s match the profile's TARGET pattern %r, so the "
                        "source and target look swapped; expected source hosts %s, actual "
                        "target hosts %s."
                        % (_hosts_text(matched), pattern,
                           _hosts_text(source_patterns), _hosts_text(target_hosts)),
            ))
            break
    if target_patterns:  # no target requirement declared: no target-side swap
        for pattern in source_patterns:
            matched = [host for host in target_hosts if _host_matches(host, pattern)]
            if matched:
                found.append(Finding(
                    code="profile_direction", severity="error",
                    message="the target hosts %s match the profile's SOURCE pattern %r, so "
                            "the source and target look swapped; expected target hosts %s, "
                            "actual source hosts %s."
                            % (_hosts_text(matched), pattern,
                               _hosts_text(target_patterns), _hosts_text(source_hosts)),
                ))
                break
    return found


def check_mapping(source: SourceDocument, target: TargetDictionary,
                  effective: dict[str, str], profile: Profile,
                  other_profiles: Sequence[Profile] = ()) -> list[Finding]:
    found = []
    rules = _normalized(effective)
    profile_rules = _rules(profile)
    target_raw = set(target.names())
    target_by_stripped = {}
    for name in target.names():
        target_by_stripped.setdefault(name.strip(), name)

    # plan_document indexes target.connections[value] for every rule, so every
    # mapping value that is not an exact target key would surface as a traceback.
    # Raw items are checked, not the normalized lookup, so a padding duplicate
    # cannot hide a value the rewriter will still index.
    seen_pairs = set()
    for raw, chosen in (effective or {}).items():
        if chosen in target.connections:
            continue
        pair = (raw.strip(), chosen)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        found.append(Finding(
            code="missing_target", severity="error",
            message="the mapping sends connection %r to %r, which the target does not "
                    "define; add that connection in Target Spoon or pick an existing "
                    "target name." % pair,
            connection=pair[0],
        ))

    suggestions = None
    for raw in source.names_defined():
        name = raw.strip()
        # Identity is real only when the raw name is a key of the dictionary:
        # MappingModel.effective() and plan_document key on raw names, so a
        # stripped match here would bless a definition the rewriter leaves alone.
        chosen = rules.get(name)
        if chosen is None and raw in target_raw:
            chosen = raw
        if chosen is None:
            found.append(Finding(
                code="unmapped", severity="error",
                message=_unmapped_message(raw, target_by_stripped.get(name)),
                connection=raw,
            ))
        elif chosen == raw and name not in profile_rules:
            # MappingModel.effective() adds this identity mapping silently. It is
            # safe, but an ambiguous row was left unselected in the UI, so the
            # operator gets told what will be written.
            if suggestions is None:
                suggestions = _suggestions(source.names_defined(), target.names())
            suggestion = suggestions.get(raw)
            if suggestion is not None and suggestion.reason == "ambiguous":
                found.append(Finding(
                    code="ambiguous_identity", severity="warning",
                    message="the source connection %r has no explicit rule and is ambiguous "
                            "in the target (%s); it will be promoted as the same name. "
                            "Choose a target explicitly if that is not intended."
                            % (name, ", ".join(suggestion.candidates)),
                    connection=name,
                ))
        if name in profile_rules:
            continue
        other = next((other for other in other_profiles
                      if name in _rules(other)), None)
        if other is not None:
            found.append(Finding(
                code="cross_profile", severity="warning",
                message="the connection %r has no rule in profile %r but one in %r; check "
                        "that the right promotion route is selected."
                        % (name, profile.name, other.name),
                connection=name,
            ))

    defined = {name.strip() for name in source.names_defined()}
    reference_artifact = {}
    for reference in source.references():
        reference_artifact.setdefault(reference.name.strip(),
                                      source.artifact_key(reference.artifact).label())
    for name, artifact in reference_artifact.items():
        if name and name not in defined:
            found.append(Finding(
                code="source_orphan", severity="error",
                message="the source references the connection %r in %s but never defines "
                        "it; add the definition in Spoon or remove the reference before "
                        "importing." % (name, artifact),
                artifact=artifact, connection=name,
            ))

    target_defined = {name.strip() for name in target.names()}
    seen = set()
    for raw in target.referenced:
        name = raw.strip()
        if name and name not in target_defined and name not in seen:
            seen.add(name)
            found.append(Finding(
                code="target_orphan", severity="error",
                message="the target export references the connection %r but does not define "
                        "it; export the Target repository that defines it, or add it in "
                        "Target Spoon." % name,
                connection=name,
            ))
    return found


def check_leaks(fragments: Iterable[tuple[str, bytes]],
                patterns: Sequence[str]) -> list[Finding]:
    found = []
    wanted = [(pattern.lower(), pattern) for pattern in dict.fromkeys(patterns) if pattern]
    for label, rendered in fragments:
        haystack = rendered.lower()
        for needle, shown in wanted:
            if needle.encode("utf-8") in haystack:
                # Never the surrounding bytes: they are a connection block.
                found.append(Finding(
                    code="dev_leak", severity="error",
                    message="the rendered artifact %r still contains the forbidden pattern "
                            "%r; remove or remap every use of it before importing."
                            % (label, shown),
                    artifact=label,
                ))
    return found


def check_sql_schemas(document: SourceDocument) -> list[Finding]:
    tokens = {}
    for step in document.scan.steps:
        for key in ("sql", "custom_sql"):
            text = step.fields.get(key)
            if not text:
                continue
            for match in _SQL_SCHEMA.finditer(text):
                token = match.group(0)
                named = tokens.setdefault(step.artifact, [])
                if token not in named:
                    named.append(token)
    found = []
    for index, named in tokens.items():
        label = document.artifact_key(index).label()
        found.append(Finding(
            code="sql_schema", severity="warning",
            message="the artifact %s hardcodes source-environment schema names in SQL: %s; "
                    "make them parameters or target schemas before importing."
                    % (label, ", ".join(named)),
            artifact=label,
        ))
    return found


def check_schedule_paths(document: SourceDocument, profile: Profile) -> list[Finding]:
    scheduled = profile.extra.get("scheduled_paths")
    if not isinstance(scheduled, (list, tuple)) or not scheduled:
        return []
    entries = [str(entry) for entry in scheduled if str(entry).strip()]
    if not entries:
        return []
    found = []
    for index, span in enumerate(document.scan.artifacts):
        directory = span.meta.get("directory", "")
        if directory in ("", "/"):  # reported by check_artifacts as missing_directory
            continue
        if any(_under(directory, entry) for entry in entries):
            continue
        found.append(Finding(
            code="schedule_path", severity="warning",
            message="the artifact %s is in %r, which matches none of the profile's "
                    "scheduled paths (%s); if its schedule moved with it, confirm that "
                    "in Spoon." % (document.artifact_key(index).label(), directory,
                                    ", ".join(entries)),
            artifact=document.artifact_key(index).label(),
        ))
    return found


def check_artifacts(document: SourceDocument, repository_root: str | None = None) -> list[Finding]:
    keys = [document.artifact_key(i) for i in range(len(document.scan.artifacts))]
    found = []
    if repository_root:
        for key in keys:
            if key.directory in ("", "/"):
                continue
            if not _under(key.directory, str(repository_root)):
                found.append(Finding(
                    code="outside_root", severity="warning",
                    message="the artifact %s is in %r, outside the repository root %r; "
                            "check that the right repository export is selected."
                            % (key.label(), key.directory, repository_root),
                    artifact=key.label(),
                ))
    kinds = {}
    for key in keys:
        kinds.setdefault((key.directory, key.name), set()).add(key.kind)
    for directory, name in sorted(kinds):
        present = kinds[(directory, name)]
        if "job" in present and "transformation" in present:
            found.append(Finding(
                code="duplicate_name", severity="warning",
                message="the name %r in %r exists as both a job and a transformation; both "
                        "are promoted, so confirm that the two entries are meant to stay "
                        "separate." % (name, directory),
            ))
    for key in keys:
        if key.directory in ("", "/"):
            found.append(Finding(
                code="missing_directory", severity="warning",
                message="the artifact %s has no directory (%r); it will import at the "
                        "repository root. Set a directory in Spoon so the promotion can be "
                        "reviewed per folder." % (key.label(), key.directory),
                artifact=key.label(),
            ))
    return found


def audit(source: SourceDocument, target: TargetDictionary,
          profile: Profile) -> list[AuditRow]:
    usage = {}
    raw_definitions = {}
    names = []
    seen = set()

    def add(name, raw_definition):
        if name and name not in seen:
            seen.add(name)
            names.append(name)
        if raw_definition is not None:
            raw_definitions.setdefault(name, set()).add(raw_definition)

    # Rows aggregate by the stripped spelling (a padded reference belongs to the
    # same connection), but identity is decided from the raw definition names.
    for definition in source.definitions():
        name = definition.name.strip()
        if name:
            add(name, definition.name)
            usage.setdefault(name, set()).add(definition.artifact)
    for reference in source.references():
        name = reference.name.strip()
        if name:
            add(name, None)
            usage.setdefault(name, set()).add(reference.artifact)

    rules = _normalized(profile.connection_map)
    target_raw = set(target.names())
    target_by_stripped = {}
    for target_name in target.names():
        target_by_stripped.setdefault(target_name.strip(), target_name)
    suggestions = _suggestions(names, [name.strip() for name in target.names()])

    rows = []
    for name in names:
        own_usage = len(usage.get(name, ()))
        definitions = raw_definitions.get(name, set())
        rule = rules.get(name)
        missing = sorted(raw for raw in definitions if raw not in target_raw)
        if rule is not None:
            present = rule in target.connections
            if not present:
                status = "unmapped"
                note = ("the profile rule sends it to %r, which the target does not define; %s"
                        % (rule, _suggestion_note(suggestions.get(name))))
            elif rule == name:
                status = "identical"
                note = "the profile rule keeps the same name"
            else:
                status = "renamed"
                note = "the profile rule maps it to %r" % rule
        elif definitions:
            present = not missing
            if present:
                status = "identical"
                suggestion = suggestions.get(name)
                if suggestion is not None and suggestion.reason == "ambiguous":
                    note = ("no rule; it is promoted as the same name although the target's "
                            "suggestion is ambiguous (also has %s)"
                            % ", ".join(suggestion.candidates))
                elif suggestion is not None:
                    note = ("no rule; the target defines the same name (%s suggestion)"
                            % suggestion.reason)
                else:
                    note = "no rule; the target defines the same name"
            else:
                status = "unmapped"
                twin = target_by_stripped.get(name)
                note = (_unmapped_message(missing[0], twin) if twin is not None
                        else _suggestion_note(suggestions.get(name)))
        else:
            # A reference with no definition; the dictionary either has the name
            # or it does not, and only a rule rewrites the reference.
            present = name in target_by_stripped
            if present:
                status = "identical"
                note = "no rule; the target defines the same name"
            else:
                status = "unmapped"
                note = _suggestion_note(suggestions.get(name))
        # The displayed spelling is the definition's raw name: that is the name
        # the rewriter must match, and padding is what makes it miss.
        connection = next(iter(definitions)) if len(definitions) == 1 else name
        rows.append(AuditRow(connection, status, own_usage, present, note))
    return rows
