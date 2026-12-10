from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from xml.etree import ElementTree

from .document import SourceDocument
from .model import ArtifactKey

# Extraction is textual on purpose: identifiers are reported verbatim and
# variables are never resolved.
_SQL_TABLE = re.compile(r"\b(?:FROM|JOIN)\s+([^\s,;()]+)", re.IGNORECASE)
_SQL_UPDATE_TARGET = re.compile(r"\bUPDATE\s+([^\s,;()]+)", re.IGNORECASE)
_SQL_OUTPUT_TARGET = re.compile(
    r"\b(?:INSERT\s+INTO|TRUNCATE(?:\s+TABLE)?)\s+([^\s,;()]+)", re.IGNORECASE)
# shortcut: strips comment markers inside string literals too; upgrade to a
# quote-aware lexer if a literal ever contains "--" or "/*".
_SQL_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)

_INPUT_VERBS = frozenset(("DELETE", "UPDATE", "SELECT"))
_OUTPUT_VERBS = frozenset(("TRUNCATE", "INSERT"))
_OUTPUT_STEP_TYPES = frozenset(("TableOutput", "InsertUpdate", "Update", "Delete"))
_CURRENT_DIRECTORY = "${Internal.Entry.Current.Directory}"


@dataclass(frozen=True)
class InventoryRow:
    key: ArtifactKey
    termination_name: str
    schedule_name: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    directory: str
    dynamic: int
    steps: int


@dataclass
class Inventory:
    rows: list[InventoryRow]
    steps_scanned: int
    distinct_tables: int
    distinct_inputs: int
    distinct_outputs: int
    dynamic_count: int
    scanned_at: str


def _clean(token: str) -> str:
    return token.strip().replace("`", "").replace('"', "").rstrip(";,")


def _collect(tokens) -> tuple[list[str], set]:
    """Deduped identifiers in encounter order, plus the distinct dynamic ones."""
    tables = []
    dynamic = set()
    for token in tokens:
        table = _clean(token)
        if not table or table.startswith("("):
            continue
        if table not in tables:
            tables.append(table)
        if "${" in table or "?" in table:
            dynamic.add(table)
    return tables, dynamic


def _without_comments(sql: str) -> str:
    return _SQL_COMMENT.sub("", sql or "")


def _sql_tables(sql: str) -> tuple[list[str], set]:
    return _collect(m.group(1) for m in _SQL_TABLE.finditer(_without_comments(sql)))


def tables_from_sql(sql: str) -> tuple[list[str], int]:
    tables, dynamic = _sql_tables(sql)
    return tables, len(dynamic)


def _verb(sql: str) -> str:
    parts = _without_comments(sql).split(None, 1)
    return parts[0].upper() if parts else ""


def execsql_direction(sql: str) -> str:
    verb = _verb(sql)
    if verb in _INPUT_VERBS:
        return "input"
    if verb in _OUTPUT_VERBS:
        return "output"
    # An unknown verb has no direction; the caller records no table for it.
    return "unknown"


def _execsql_tables(sql: str) -> tuple[list[str], set]:
    body = _without_comments(sql)
    matches = [(m.start(), m.group(1)) for m in _SQL_TABLE.finditer(body)]
    verb = _verb(sql)
    if verb == "UPDATE":
        head = _SQL_UPDATE_TARGET.search(body)
    elif verb in _OUTPUT_VERBS:
        head = _SQL_OUTPUT_TARGET.search(body)
    else:
        head = None
    if head:
        matches.append((head.start(), head.group(1)))
    matches.sort()
    return _collect(token for _, token in matches)


def _step_tables(fields: dict) -> tuple[list[str], list[str], set]:
    """(inputs, outputs, dynamic identifiers) for one step or job entry."""
    step_type = fields.get("type", "")
    if step_type == "TableInput":
        inputs, dynamic = _sql_tables(fields.get("sql", ""))
        if not inputs and fields.get("table"):
            inputs, dynamic = _collect([fields["table"]])
        return inputs, [], dynamic
    if step_type in _OUTPUT_STEP_TYPES:
        outputs, dynamic = _collect([fields.get("table", "")])
        return [], outputs, dynamic
    if step_type in ("ExecSQL", "SQL"):
        sql = fields.get("sql", "")
        tables, dynamic = _execsql_tables(sql)
        direction = execsql_direction(sql)
        if direction == "input":
            return tables, [], dynamic
        if direction == "output":
            return [], tables, dynamic
        return [], [], set()
    if step_type == "EVAL_TABLE_CONTENT":
        if fields.get("is_custom_sql") == "Y":
            tables, dynamic = _sql_tables(fields.get("custom_sql", ""))
        else:
            tables, dynamic = _collect([fields.get("tablename", "")])
        return tables, [], dynamic
    return [], [], set()


def _span_text(data: bytes, span, path: str) -> str:
    # Step fields only hold direct children; the TRANS directory and the
    # InsertUpdate/Update/Delete <lookup><table> live one level deeper.
    return ElementTree.fromstring(data[span.start:span.end]).findtext(path) or ""


def build_inventory(document: SourceDocument) -> Inventory:
    scan = document.scan
    transformation_dirs = {}
    for artifact in scan.artifacts:
        if artifact.kind != "transformation":
            continue
        name = artifact.meta.get("name", "")
        directory = artifact.meta.get("directory", "")
        if directory not in transformation_dirs.setdefault(name, []):
            transformation_dirs[name].append(directory)

    invocations = []
    for artifact in scan.artifacts:
        if artifact.kind != "job":
            continue
        job_name = artifact.meta.get("name", "")
        job_directory = artifact.meta.get("directory", "")
        for index in artifact.step_indices:
            step = scan.steps[index]
            if step.fields.get("type") != "TRANS":
                continue
            transname = step.fields.get("transname", "")
            if not transname:
                continue
            directory = _span_text(document.data, step, "directory")
            if directory == _CURRENT_DIRECTORY:
                directory = job_directory
            invocations.append((transname, directory, job_name))

    # An invocation links to the artifact in its directory; when none exists
    # there, it can only mean the one transformation with that name, if any.
    callers_by_artifact = {}
    for transname, directory, job_name in invocations:
        directories = transformation_dirs.get(transname, ())
        if directory not in directories:
            if len(directories) != 1:
                continue
            directory = directories[0]
        callers_by_artifact.setdefault((transname, directory), []).append(job_name)

    rows = []
    all_inputs = set()
    all_outputs = set()
    all_dynamic = set()
    for i, artifact in enumerate(scan.artifacts):
        key = document.artifact_key(i)
        inputs = []
        outputs = []
        dynamic = set()
        for index in artifact.step_indices:
            step = scan.steps[index]
            step_inputs, step_outputs, step_dynamic = _step_tables(step.fields)
            if step.fields.get("type") in _OUTPUT_STEP_TYPES and not step_outputs:
                table = _span_text(document.data, step, "lookup/table")
                if table:
                    step_outputs, step_dynamic = _collect([table])
            for table in step_inputs:
                if table not in inputs:
                    inputs.append(table)
            for table in step_outputs:
                if table not in outputs:
                    outputs.append(table)
            dynamic |= step_dynamic
        schedule = key.name
        if artifact.kind == "transformation":
            callers = sorted(set(callers_by_artifact.get((key.name, key.directory), ())))
            if callers:
                schedule = ", ".join(callers)
        rows.append(InventoryRow(
            key=key,
            termination_name=key.name,
            schedule_name=schedule,
            inputs=tuple(inputs),
            outputs=tuple(outputs),
            directory=key.directory,
            dynamic=len(dynamic),
            steps=len(artifact.step_indices),
        ))
        all_inputs.update(inputs)
        all_outputs.update(outputs)
        all_dynamic |= dynamic
    return Inventory(
        rows=rows,
        steps_scanned=len(scan.steps),
        distinct_tables=len(all_inputs | all_outputs),
        distinct_inputs=len(all_inputs),
        distinct_outputs=len(all_outputs),
        dynamic_count=len(all_dynamic),
        scanned_at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    )
