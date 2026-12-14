from __future__ import annotations

import csv
import os
import re
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .introspection import Inventory

MAX_DATA_ROWS = 1_048_575   # Excel's 1 048 576 rows minus the header
MAX_CELL_UNITS = 32_767     # UTF-16 code units; 32 768 makes Excel repair the file

# XML-illegal control characters; escape() does not remove them.
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
# Excel rejects these in sheet names; control characters included.
_SHEET_NAME_FORBIDDEN = re.compile(r"[\[\]:*?/\\\x00-\x1f]")
# Excel decodes _xHHHH_ in text, so a literal one must be escaped as _x005F_xHHHH_.
_EXCEL_ESCAPE = re.compile(r"_(x[0-9A-Fa-f]{4}_)")

_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"

_ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="%s">'
    '<Relationship Id="rId1" Type="%s/officeDocument" Target="xl/workbook.xml"/>'
    "</Relationships>" % (_PKG_REL, _REL)
)

_STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<styleSheet xmlns="%s">'
    '<fonts count="2">'
    '<font><sz val="11"/><name val="Calibri"/><family val="2"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/><family val="2"/></font>'
    "</fonts>"
    '<fills count="2"><fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill></fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="3">'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1">'
    '<alignment vertical="top" wrapText="1"/></xf>'
    "</cellXfs>"
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
    "</styleSheet>" % _MAIN
)


@dataclass
class Sheet:
    name: str
    header: list[str]
    rows: list[list[str]]
    widths: list[int]
    freeze: bool = True
    autofilter: bool = False


def _escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def _clean(value, sheet_name: str) -> str:
    """A value Excel can store as one inline string, or ValueError."""
    text = _CONTROL_CHARS.sub("", str(value))
    text = _EXCEL_ESCAPE.sub(r"_x005F_\1", text)
    if len(text.encode("utf-16-le", "surrogatepass")) // 2 > MAX_CELL_UNITS:
        raise ValueError(
            "sheet %r: a cell exceeds %d UTF-16 code units" % (sheet_name, MAX_CELL_UNITS))
    return text


def _column(index: int) -> str:
    letters = ""
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _width(value) -> str:
    return "%g" % value


def _sheet_names(sheets: list[Sheet]) -> None:
    seen = {}
    for sheet in sheets:
        name = sheet.name
        if not name:
            raise ValueError("a sheet name cannot be empty")
        if len(name) > 31:
            raise ValueError(
                "sheet name %r is %d characters; Excel allows 31" % (name, len(name)))
        match = _SHEET_NAME_FORBIDDEN.search(name)
        if match:
            raise ValueError(
                "sheet name %r contains %r, which Excel rejects"
                % (name, match.group()))
        key = name.casefold()   # Excel treats A and a as the same sheet name
        if key in seen:
            raise ValueError(
                "sheet name %r duplicates %r (Excel ignores case)" % (name, seen[key]))
        seen[key] = name


def _validate(sheets: list[Sheet]) -> None:
    if not sheets:
        raise ValueError("a workbook needs at least one sheet")
    _sheet_names(sheets)
    for sheet in sheets:
        if len(sheet.rows) > MAX_DATA_ROWS:
            raise ValueError(
                "sheet %r has %d data rows; Excel allows %d"
                % (sheet.name, len(sheet.rows), MAX_DATA_ROWS))
        for value in sheet.header:
            _clean(value, sheet.name)
        for row in sheet.rows:
            for value in row:
                _clean(value, sheet.name)


def _row_xml(values: list[str], index: int, style: int, sheet_name: str) -> str:
    cells = []
    for column, value in enumerate(values, 1):
        text = _clean(value, sheet_name)
        ref = "%s%d" % (_column(column), index)
        if not text:
            cells.append('<c r="%s" s="%d"/>' % (ref, style))
        else:
            cells.append(
                '<c r="%s" s="%d" t="inlineStr"><is>'
                '<t xml:space="preserve">%s</t></is></c>'
                % (ref, style, _escape(text)))
    return '<row r="%d">%s</row>' % (index, "".join(cells))


def _sheet_xml(sheet: Sheet, selected: bool) -> str:
    columns = max([len(sheet.header)] + [len(row) for row in sheet.rows] + [1])
    last_row = 1 + len(sheet.rows)
    tab = ' tabSelected="1"' if selected else ""
    if sheet.freeze:
        views = (
            '<sheetViews><sheetView workbookViewId="0"%s>'
            '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
            '<selection pane="bottomLeft" activeCell="A2" sqref="A2"/>'
            "</sheetView></sheetViews>" % tab)
    else:
        views = '<sheetViews><sheetView workbookViewId="0"%s/></sheetViews>' % tab

    cols = []
    for index in range(1, columns + 1):
        width = sheet.widths[index - 1] if index <= len(sheet.widths) else 12
        cols.append('<col min="%d" max="%d" width="%s" customWidth="1"/>'
                    % (index, index, _width(width)))

    rows = [_row_xml(sheet.header, 1, 1, sheet.name)]
    for index, values in enumerate(sheet.rows, 2):
        rows.append(_row_xml(values, index, 2, sheet.name))

    last = "%s%d" % (_column(columns), last_row)
    autofilter = ('<autoFilter ref="A1:%s"/>' % last
                  if sheet.autofilter and sheet.header else "")
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="%s">'
        '<dimension ref="A1:%s"/>'
        "%s"
        "<cols>%s</cols>"
        "<sheetData>%s</sheetData>"
        "%s"
        "</worksheet>"
        % (_MAIN, last, views, "".join(cols), "".join(rows), autofilter))


def _content_types(sheet_count: int) -> str:
    sheets = "".join(
        '<Override PartName="/xl/worksheets/sheet%d.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        % index
        for index in range(1, sheet_count + 1))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        "%s</Types>" % sheets)


def _workbook_xml(sheets: list[Sheet]) -> str:
    entries = "".join(
        '<sheet name="%s" sheetId="%d" r:id="rId%d"/>'
        % (_escape(sheet.name), index, index)
        for index, sheet in enumerate(sheets, 1))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="%s" xmlns:r="%s">'
        '<bookViews><workbookView activeTab="0"/></bookViews>'
        "<sheets>%s</sheets>"
        '<calcPr calcId="191029"/>'
        "</workbook>" % (_MAIN, _REL, entries))


def _workbook_rels(sheet_count: int) -> str:
    sheets = "".join(
        '<Relationship Id="rId%d" Type="%s/worksheet" Target="worksheets/sheet%d.xml"/>'
        % (index, _REL, index)
        for index in range(1, sheet_count + 1))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="%s">%s'
        '<Relationship Id="rId%d" Type="%s/styles" Target="styles.xml"/>'
        "</Relationships>" % (_PKG_REL, sheets, sheet_count + 1, _REL))


def write_workbook(path: Path, sheets: list[Sheet]) -> None:
    _validate(sheets)
    path = Path(path)
    handle, temp_name = tempfile.mkstemp(
        prefix="." + path.name + ".", suffix=".tmp", dir=str(path.parent))
    os.close(handle)
    temp = Path(temp_name)
    try:
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("[Content_Types].xml", _content_types(len(sheets)))
            bundle.writestr("_rels/.rels", _ROOT_RELS)
            bundle.writestr("xl/workbook.xml", _workbook_xml(sheets))
            bundle.writestr("xl/_rels/workbook.xml.rels", _workbook_rels(len(sheets)))
            bundle.writestr("xl/styles.xml", _STYLES)
            for index, sheet in enumerate(sheets, 1):
                bundle.writestr(
                    "xl/worksheets/sheet%d.xml" % index,
                    _sheet_xml(sheet, index == 1))
        os.replace(temp, path)
    except BaseException:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


_INVENTORY_HEADER = [
    "Termination Name", "Kind", "Job / Schedule Name", "Table Input",
    "Table Output", "Path"]
_TABLES_HEADER = ["Artifact", "Directory", "Direction", "Table", "Dynamic"]
_CONNECTIONS_HEADER = [
    "Artifact", "Directory", "Connection", "Server", "Database", "Type", "Used As"]
_CONNECTION_USED_AS = frozenset(("definition", "reference", "both"))
_SUMMARY_HEADER = ["Field", "Value"]
_CHANGES_HEADER = [
    "Artifact", "Connections", "Definitions Replaced", "References Rewritten", "Directory"]


def inventory_sheets(inventory: Inventory, connections: list[list[str]],
                     summary: dict[str, str]) -> list[Sheet]:
    rows = [[row.termination_name, row.key.kind, row.schedule_name,
             "\n".join(row.inputs), "\n".join(row.outputs), row.directory]
            for row in inventory.rows]
    tables = []
    for row in inventory.rows:
        for direction, names in (("input", row.inputs), ("output", row.outputs)):
            for table in names:
                dynamic = "Y" if ("${" in table or "?" in table) else "N"
                tables.append(
                    [row.termination_name, row.directory, direction, table, dynamic])

    summary_rows = [["Scanned at", str(summary.get("scanned_at", inventory.scanned_at))]]
    if "source_sha256" in summary:
        summary_rows.append(["Source SHA-256", str(summary["source_sha256"])])
    summary_rows += [
        ["Artifacts scanned", str(len(inventory.rows))],
        ["Steps scanned", str(inventory.steps_scanned)],
        ["Distinct tables", str(inventory.distinct_tables)],
        ["Distinct input tables", str(inventory.distinct_inputs)],
        ["Distinct output tables", str(inventory.distinct_outputs)],
        ["Dynamic names", str(inventory.dynamic_count)],
    ]
    for key, value in summary.items():
        if key not in ("scanned_at", "source_sha256"):
            summary_rows.append([key, str(value)])

    connection_rows = []
    for row in connections:
        if len(row) != len(_CONNECTIONS_HEADER):
            raise ValueError(
                "sheet 'Connections': a row must have %d cells, got %d"
                % (len(_CONNECTIONS_HEADER), len(row)))
        if str(row[6]) not in _CONNECTION_USED_AS:
            raise ValueError(
                "sheet 'Connections': Used As %r must be definition, reference or both"
                % (row[6],))
        connection_rows.append([str(cell) for cell in row])

    return [
        Sheet("Inventory", _INVENTORY_HEADER, rows, [40, 16, 40, 50, 50, 60],
              freeze=True, autofilter=True),
        Sheet("Tables", _TABLES_HEADER, tables, [40, 40, 10, 50, 8]),
        Sheet("Connections", _CONNECTIONS_HEADER, connection_rows,
              [40, 40, 30, 20, 20, 12, 12]),
        Sheet("Summary", _SUMMARY_HEADER, summary_rows, [30, 70]),
    ]


def changes_sheets(rows: list[list[str]]) -> list[Sheet]:
    return [Sheet("Changes", _CHANGES_HEADER, rows, [40, 40, 20, 20, 40])]


def write_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
