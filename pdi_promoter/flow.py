from __future__ import annotations

import hashlib
import os
import tempfile
from bisect import bisect_left
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from . import (gates, introspection, matching, paths, products, profiles, report,
               repository, rewrite, targetdict, xlsx)
from .diff import ArtifactDiff, DiffModel
from .document import InputError, SourceDocument, load_source
from .introspection import Inventory
from .model import Finding
from .profiles import Profile
from .targetdict import TargetDictionary, load_target

# Mirrors document.load_source's own validation, but by stat() first: that
# call buffers the whole file, so an oversized export must be refused before
# it is ever read into memory.
_MB = 1024 * 1024
_HASH_CHUNK = 1024 * 1024

_REPOSITORY_OUTPUT = "ready_for_target_repository.xml"
_INVENTORY_NAME = "artifact_inventory.xlsx"
_CHANGES_NAME = "changes.xlsx"
_REPORT_NAME = "promotion_report.json"

_EXTENSIONS = (".kjb", ".ktr")


@dataclass
class Inputs:
    mode: str
    profile: Profile
    # The document carries every credential in the export; keeping it out of
    # repr() is what stops a log line from printing it.
    source: SourceDocument = field(repr=False)
    target: TargetDictionary
    findings: list[Finding]
    mapping: matching.MappingModel
    # Exact stat values from load time; SourceDocument.mtime is a lossy float
    # and the write-time stale guard needs whole nanoseconds.
    source_mtime_ns: int = 0
    target_sha256: str = ""
    target_mtime_ns: int = 0
    # Kept so prepare_run can re-run check_mapping with the same cross-profile
    # warnings after the GUI edits the mapping inline.
    other_profiles: tuple[Profile, ...] = ()


@dataclass
class PreparedRun:
    inputs: Inputs
    effective: dict[str, str]
    plan: rewrite.RewritePlan
    diff: DiffModel
    inventory: Inventory | None
    findings: list[Finding]
    started_at: str = ""


@dataclass
class SourceInventory:
    """A repository export scanned on its own; no target, no mapping."""

    # The document carries every credential in the export, so it stays out of repr().
    source: SourceDocument = field(repr=False)
    inventory: Inventory


class _HashingSink:
    """A file-like sink that hashes and counts everything written through it."""

    def __init__(self, stream):
        self.stream = stream
        self.digest = hashlib.sha256()
        self.size = 0

    def write(self, data: bytes) -> None:
        self.digest.update(data)
        self.size += len(data)
        self.stream.write(data)


def _size_text(size: int) -> str:
    return "%d MB" % (size // _MB) if size >= _MB else "%d bytes" % size


def _refuse_oversized(path: Path) -> None:
    try:
        size = path.stat().st_size
    except OSError:
        # load_source/load_target reports the missing/unreadable file itself.
        return
    # The message is repository's, word for word, so both guards read alike.
    if size > repository.MAX_INPUT_BYTES:
        raise InputError("export is %s; the safe limit is %s"
                         % (_size_text(size), _size_text(repository.MAX_INPUT_BYTES)))


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(_HASH_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError as exc:
        raise InputError("%s could not be read (%s); check its permissions and try again."
                         % (path.name, exc)) from exc


def _load_target_dictionary(source: SourceDocument, target_path: Path) -> TargetDictionary:
    try:
        return load_target(target_path)
    except InputError as exc:
        if "no named <connection> definitions" not in str(exc):
            raise
        # A job-to-job promotion can still adopt the target's Start schedule
        # with no connections to map; everything else keeps the zero-connection
        # guard (PRD: fail fast on the Inputs screen).
        target_doc = load_source(target_path, targetdict._mode(target_path))
        key = source.artifact_key(0) if len(source.scan.artifacts) == 1 else None
        adopts = (source.kind == "job" and target_doc.kind == "job" and key is not None
                  and any(target_doc.artifact_key(i) == key
                          for i in range(len(target_doc.scan.artifacts))))
        if not adopts:
            raise
        return TargetDictionary(target_path, target_doc.kind, source_document=target_doc)

def load_inputs(mode: str, source_path: Path, target_path: Path, profile: Profile,
                other_profiles: Sequence[Profile] = ()) -> Inputs:
    source_path = Path(source_path)
    target_path = Path(target_path)
    _refuse_oversized(source_path)
    _refuse_oversized(target_path)
    source = load_source(source_path, mode)
    target = _load_target_dictionary(source, target_path)
    mapping = matching.MappingModel(
        source.names_defined(), target.names(), profile.connection_map)
    effective = mapping.effective()
    findings = gates.check_inputs(source, target)
    findings += gates.check_profile_direction(source, target, profile)
    findings += gates.check_mapping(source, target, effective, profile, other_profiles)
    return Inputs(
        mode=mode,
        profile=profile,
        source=source,
        target=target,
        findings=findings,
        mapping=mapping,
        source_mtime_ns=_mtime_ns(source_path),
        target_sha256=_digest(target_path),
        target_mtime_ns=_mtime_ns(target_path),
        other_profiles=tuple(other_profiles),
    )


def _merge_splices(plan: rewrite.RewritePlan, extra: Sequence[rewrite.Splice]) -> None:
    if not extra:
        return
    merged = list(plan.splices) + list(extra)
    merged.sort(key=lambda splice: splice.start)
    previous = 0
    for splice in merged:
        if splice.start < previous:
            raise ValueError("overlapping start-timer splice at byte %d" % splice.start)
        previous = splice.end
    plan.splices = merged


def _adopt_start_timer(inputs: Inputs):
    """(splices, warning) for a single job; the plan is otherwise unchanged."""
    if inputs.source.kind != "job":
        return [], None
    key = inputs.source.artifact_key(0)
    mode = "repository" if inputs.target.kind == "repository" else "single"
    _refuse_oversized(inputs.target.path)
    target = load_source(inputs.target.path, mode)
    index = next((i for i in range(len(target.scan.artifacts))
                  if target.artifact_key(i) == key), None)
    if index is None:
        return [], Finding(
            code="start_timer_not_adopted",
            severity="warning",
            message="no target job with the same name and directory was found in %s, so "
                    "the Start schedule was kept from the source; confirm it in Spoon."
                    % inputs.target.path.name,
            artifact=key.label(),
        )
    return rewrite.plan_start_timer(inputs.source, target, index), None


def _timer_warnings(source: SourceDocument) -> list[Finding]:
    # Repository mode never adopts schedules: matching 184 jobs across a second
    # full export would guess more than it proves. One warning per job.
    return [
        Finding(
            code="start_timer_not_adopted",
            severity="warning",
            message="repository mode keeps the job's own Start schedule; confirm %s's "
                    "schedule in Spoon before importing." % source.artifact_key(i).label(),
            artifact=source.artifact_key(i).label(),
        )
        for i in range(len(source.scan.artifacts))
        if source.artifact_key(i).kind == "job"
    ]


def _connection_fragments(source: SourceDocument,
                          plan: rewrite.RewritePlan) -> list[tuple[str, bytes]]:
    """Only connection-bearing slices: definitions and reference leaves.

    Scanning whole artifacts would flag every <slaveserver> host that a job
    legitimately keeps (787 of them on the real export), none of which is a
    connection this promotion rewrites.
    """
    starts = [splice.start for splice in plan.splices]
    fragments = []
    for span in source.scan.connections:
        if not span.is_definition and not span.text.strip():
            continue
        label = source.artifact_key(span.artifact).label()
        index = bisect_left(starts, span.start)
        changed = index < len(starts) and plan.splices[index].end <= span.end
        rendered = (plan.render_fragment(source.data, span.start, span.end)
                    if changed else source.data[span.start:span.end])
        fragments.append((label, rendered))
    return fragments


def _verify_plan(source: SourceDocument, plan: rewrite.RewritePlan) -> list[Finding]:
    handle, name = tempfile.mkstemp(prefix="pdi-promoter-verify-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            plan.write_stream(source.data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        return rewrite.verify_spans(source.data, Path(name), plan.splices)
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass


_MAPPING_CODES = ("unmapped", "missing_target", "source_orphan", "target_orphan",
                  "ambiguous_identity", "cross_profile")


def load_inventory(path: Path) -> SourceInventory:
    """Scan one repository export for the Introspection inventory, target-free."""
    path = Path(path)
    _refuse_oversized(path)
    source = load_source(path, "repository")
    return SourceInventory(source, introspection.build_inventory(source))


def write_inventory(scan: SourceInventory, folder: Path) -> Path:
    """The same four-sheet workbook a repository run writes, minus the target."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "artifact_inventory_repository.xlsx"
    xlsx.write_workbook(path, xlsx.inventory_sheets(
        scan.inventory, [], {"source_sha256": scan.source.sha256}))
    return path


def prepare_run(inputs: Inputs, progress: Callable[[int, int, str], None] | None = None,
                cancel: Callable[[], bool] | None = None) -> PreparedRun:
    started_at = report.now_iso()
    effective = inputs.mapping.effective()
    # The mapping may have inline edits since load_inputs: re-run its gates so
    # a fixed rule stops blocking and a broken one cannot reach plan_document.
    findings = [finding for finding in inputs.findings
                if finding.code not in _MAPPING_CODES]
    mapping_findings = gates.check_mapping(
        inputs.source, inputs.target, effective, inputs.profile, inputs.other_profiles)
    missing = [finding for finding in mapping_findings
               if finding.code == "missing_target"]
    if missing:
        raise InputError("\n".join(finding.message for finding in missing))
    findings += mapping_findings
    if inputs.mode == "repository":
        prepared = repository.prepare_repository(
            inputs.source, inputs.target, effective, progress=progress, cancel=cancel)
        plan, model, inventory = prepared.plan, prepared.diff, prepared.inventory
        findings += _timer_warnings(inputs.source)
    else:
        plan = rewrite.plan_document(inputs.source, inputs.target, effective)
        timer, warning = _adopt_start_timer(inputs)
        _merge_splices(plan, timer)
        if warning is not None:
            findings.append(warning)
        model = DiffModel.build(inputs.source, plan)
        inventory = None

    findings += gates.check_leaks(
        _connection_fragments(inputs.source, plan), profiles.patterns_for(inputs.profile))
    findings += gates.check_artifacts(
        inputs.source, inputs.profile.extra.get("repository_root"))
    findings += gates.check_schedule_paths(inputs.source, inputs.profile)
    findings += gates.check_sql_schemas(inputs.source)
    findings += _verify_plan(inputs.source, plan)
    return PreparedRun(inputs, effective, plan, model, inventory, findings, started_at)


def promote_blockers(subject, confirmed: bool, diff_viewed: bool) -> list[str]:
    findings = getattr(subject, "findings", ()) or ()
    mode = getattr(subject, "mode", None)
    if mode is None:
        mode = getattr(getattr(subject, "inputs", None), "mode", "single")
    blockers = []
    seen = set()
    for finding in findings:
        if finding.severity != "error":
            continue
        text = "%s: %s" % (finding.code, finding.message)
        if text in seen:
            continue
        seen.add(text)
        blockers.append(text)
    if not confirmed:
        blockers.append("confirm the inputs")
    if mode == "repository" and not diff_viewed:
        blockers.append("open the Diff tab before promoting")
    return blockers


def _same_path(left: Path, right: Path) -> bool:
    try:
        # Resolve first: a symlinked or differently spelled product folder must
        # not be able to replace an input. samefile also catches case aliases.
        if left.resolve() == right.resolve():
            return True
        return left.exists() and right.exists() and os.path.samefile(left, right)
    except OSError:
        return False


def _check_unchanged(path: Path, sha256: str, mtime_ns: int, what: str) -> None:
    try:
        current = path.stat().st_mtime_ns
    except OSError:
        current = None
    if current != mtime_ns or _digest(path) != sha256:
        raise InputError("%s changed on disk since it was loaded; reload it before "
                         "promoting" % what)


def _connection_rows(source: SourceDocument, target: TargetDictionary,
                     effective: dict[str, str]) -> list[list[str]]:
    referenced = {}
    for reference in source.references():
        referenced.setdefault(reference.artifact, set()).add(reference.name.strip())
    rows = []
    seen = set()
    for definition in source.definitions():
        key = source.artifact_key(definition.artifact)
        name = definition.name.strip()
        used = ("both" if name in referenced.get(definition.artifact, ())
                else "definition")
        rows.append([key.label(), key.directory, definition.name, definition.host,
                     definition.database, definition.type, used])
        seen.add((definition.artifact, name))
    for reference in source.references():
        name = reference.name.strip()
        if not name:
            continue
        key = source.artifact_key(reference.artifact)
        if (reference.artifact, name) in seen:
            continue
        chosen = effective.get(name)
        connection = target.connections.get(chosen) if chosen is not None else None
        rows.append([key.label(), key.directory, reference.name,
                     connection.host if connection else "",
                     connection.database if connection else "",
                     connection.type if connection else "",
                     "reference"])
        seen.add((reference.artifact, name))
    return rows


def _inventory_summary(inventory: Inventory | None) -> dict | None:
    if inventory is None:
        return None
    return {
        "artifacts": len(inventory.rows),
        "steps_scanned": inventory.steps_scanned,
        "distinct_tables": inventory.distinct_tables,
        "distinct_inputs": inventory.distinct_inputs,
        "distinct_outputs": inventory.distinct_outputs,
        "dynamic_count": inventory.dynamic_count,
    }


def _per_connection(changed: Sequence[ArtifactDiff]) -> dict[str, int]:
    counts = {}
    for artifact in changed:
        for connection in artifact.connections:
            counts[connection] = counts.get(connection, 0) + 1
    return counts


def _stage_artifact(writer: products.ProductWriter, run: PreparedRun,
                    final_name: str) -> tuple[str, int]:
    temp = writer.stage(final_name, b"")
    with open(temp, "wb") as stream:
        sink = _HashingSink(stream)
        run.plan.write_stream(run.inputs.source.data, sink)
        stream.flush()
        os.fsync(stream.fileno())
    findings = rewrite.verify_spans(run.inputs.source.data, temp, run.plan.splices)
    if findings:
        raise InputError(findings[0].message)
    return sink.digest.hexdigest(), sink.size


def _stage_inventory(writer: products.ProductWriter, run: PreparedRun,
                     final_name: str) -> None:
    temp = writer.stage(final_name, b"")
    xlsx.write_workbook(temp, xlsx.inventory_sheets(
        run.inventory,
        _connection_rows(run.inputs.source, run.inputs.target, run.effective),
        {"source_sha256": run.inputs.source.sha256}))


def _stage_changes(writer: products.ProductWriter, run: PreparedRun,
                   final_name: str) -> None:
    rows = [[artifact.key.label(), ", ".join(artifact.connections),
             str(artifact.definitions), str(artifact.references),
             artifact.key.directory]
            for artifact in run.diff.changed()]
    temp = writer.stage(final_name, b"")
    xlsx.write_workbook(temp, xlsx.changes_sheets(rows))


def _resolve_products(writer: products.ProductWriter,
                      names: Sequence[str]) -> list[str]:
    """Final names for this run, conflict actions included.

    ProductWriter.stage() resolves afresh, so the recorded actions are replayed
    without asking the operator twice, and each stage uses the final name; a
    keep-both suffix then lands in the report instead of the previous file's
    name.
    """
    resolved = writer.resolve(names)
    actions = {final.name: action for final, action in resolved}
    writer.on_conflict = lambda name: actions.get(str(name), "cancel")
    return [final.name for final, _action in resolved]


def write_products(run: PreparedRun, product_dir: Path, output_name: str, operator: str,
                   on_conflict=None) -> list[Path]:
    inputs = run.inputs
    folder = Path(product_dir)
    # work/source and work/target are inputs; FR-6 and FR-10 both say no output
    # may ever land in them. resolve() catches ".." and symlinks; casefold also
    # catches a typed case variant (macOS resolve() preserves the typed case).
    resolved = folder.resolve()
    chain = [resolved, *resolved.parents]
    for input_dir in (paths.work_source_dir(), paths.work_target_dir()):
        root = input_dir.resolve()
        if any(str(node).casefold() == str(root).casefold() for node in chain):
            raise InputError("the product folder is an input area; choose another folder")
    output_name = str(output_name)
    product_names = [output_name]
    if inputs.mode == "repository":
        product_names += [_INVENTORY_NAME, _CHANGES_NAME]
    product_names.append(_REPORT_NAME)
    # The Write screen lets the operator type any name, and a colliding name
    # would publish the artifact and the report to one path (the report last),
    # destroying the artifact and making output.sha256 describe absent bytes.
    # Casefold: macOS and Windows treat a case variant as the same file.
    seen = {}
    for name in product_names:
        key = name.casefold()
        if key in seen:
            raise InputError("the output name %r is also written by the promotion "
                             "itself; choose a different name" % seen[key])
        seen[key] = name
    intended = folder / output_name
    if _same_path(intended, inputs.source.path) or _same_path(intended, inputs.target.path):
        raise InputError("the product folder would overwrite the input file; "
                         "choose another folder")
    _check_unchanged(inputs.source.path, inputs.source.sha256,
                     inputs.source_mtime_ns, "source")
    _check_unchanged(inputs.target.path, inputs.target_sha256,
                     inputs.target_mtime_ns, "target")

    writer = products.ProductWriter(folder, on_conflict)
    try:
        # Resolve every final name first: the report must name the files this
        # run writes, including a keep-both timestamp suffix.
        finals = _resolve_products(writer, product_names)
        output_sha256, output_size = _stage_artifact(writer, run, finals[0])
        if inputs.mode == "repository":
            _stage_inventory(writer, run, finals[1])
            _stage_changes(writer, run, finals[2])
        manifest = report.build_report(
            mode=inputs.mode,
            profile=inputs.profile,
            operator=operator,
            source=inputs.source,
            target=inputs.target,
            output_name=finals[0],
            output_sha256=output_sha256,
            output_size=output_size,
            # The effective map, never profile.connection_map: the GUI's inline
            # edits are not saved to the profile when it writes products.
            mapping=run.effective,
            definitions_swapped=sum(a.definitions for a in run.diff.artifacts),
            references_rewritten=sum(a.references for a in run.diff.artifacts),
            per_connection_artifacts=_per_connection(run.diff.changed()),
            changed=run.diff.changed(),
            findings=run.findings,
            products=finals,
            product_dir=folder,
            started_at=run.started_at or report.now_iso(),
            finished_at=report.now_iso(),
            inventory_summary=_inventory_summary(run.inventory),
        )
        report.write_report(writer.stage(finals[-1], b""), manifest)
        return writer.commit()
    except BaseException:
        writer.abort()
        raise


def default_output_name(mode: str, source: SourceDocument) -> str:
    if mode == "repository":
        return _REPOSITORY_OUTPUT
    suffix = Path(source.path).suffix.lower()
    if suffix not in _EXTENSIONS:
        suffix = ".kjb" if source.kind == "job" else ".ktr"
    return "ready_for_target" + suffix
