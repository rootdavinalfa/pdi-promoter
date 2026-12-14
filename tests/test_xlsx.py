from __future__ import annotations

import unittest
import zipfile
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

from pdi_promoter import document, introspection, xlsx
from pdi_promoter.introspection import Inventory, InventoryRow
from pdi_promoter.model import ArtifactKey
from tests.helpers import TempDirTest

SAMPLES = Path(__file__).resolve().parents[1] / "work" / "source"


def _sheet(path, number=1):
    with zipfile.ZipFile(path) as bundle:
        return bundle.read("xl/worksheets/sheet%d.xml" % number).decode("utf-8")


def _inventory():
    return Inventory(
        rows=[
            InventoryRow(
                key=ArtifactKey("job", "/jobs", "J1"),
                termination_name="J1", schedule_name="J1",
                inputs=("in_a", "${TABLENAME}"), outputs=("out_a",),
                directory="/jobs", dynamic=1, steps=3,
            ),
            InventoryRow(
                key=ArtifactKey("transformation", "/trans", "T1"),
                termination_name="T1", schedule_name="J1",
                inputs=(), outputs=("out_b", "out_c"),
                directory="/trans", dynamic=0, steps=2,
            ),
        ],
        steps_scanned=5,
        distinct_tables=4,
        distinct_inputs=2,
        distinct_outputs=3,
        dynamic_count=1,
        scanned_at="2026-12-08T10:00:00+00:00",
    )


class XlsxTest(TempDirTest):
    def test_structure_and_inline_strings(self):
        path = self.tmp / "b.xlsx"
        xlsx.write_workbook(path, [xlsx.Sheet(
            "Inventory", ["A", "B"],
            [["=cmd|calc", "t1\nt2"], ["&<>\"'", "00123"]],
            [20, 30], freeze=True, autofilter=True)])
        with zipfile.ZipFile(path) as bundle:
            names = set(bundle.namelist())
            self.assertEqual(names, {
                "[Content_Types].xml", "_rels/.rels", "xl/workbook.xml",
                "xl/_rels/workbook.xml.rels", "xl/styles.xml",
                "xl/worksheets/sheet1.xml",
            })
            sheet = bundle.read("xl/worksheets/sheet1.xml").decode("utf-8")
            self.assertIn('t="inlineStr"', sheet)
            self.assertNotIn("<f>", sheet)
            self.assertIn('xml:space="preserve"', sheet)
            self.assertIn('state="frozen"', sheet)
            self.assertIn('ySplit="1"', sheet)
            self.assertIn('activePane="bottomLeft"', sheet)
            self.assertIn('topLeftCell="A2"', sheet)
            self.assertIn('workbookViewId="0"', sheet)
            self.assertIn('<autoFilter ref="A1:B3"/>', sheet)
            self.assertLess(sheet.index("<sheetViews"), sheet.index("<cols"))
            self.assertLess(sheet.index("<cols"), sheet.index("<sheetData"))
            self.assertLess(sheet.index("<sheetData"), sheet.index("<autoFilter"))
            self.assertIn("=cmd|calc", sheet)
            self.assertIn("t1\nt2", sheet)
            for name in names:
                if name.endswith(".xml"):
                    ElementTree.fromstring(bundle.read(name))
            workbook = bundle.read("xl/workbook.xml").decode("utf-8")
            ElementTree.fromstring(workbook)
            self.assertEqual(sheet.count('tabSelected="1"'), 1)
            rels = ElementTree.fromstring(bundle.read("xl/_rels/workbook.xml.rels"))
            targets = {relationship.get("Target") for relationship in rels}
            self.assertEqual(targets, {"worksheets/sheet1.xml", "styles.xml"})

    def test_control_chars_and_cell_cap(self):
        path = self.tmp / "c.xlsx"
        xlsx.write_workbook(
            path, [xlsx.Sheet("S", ["A"], [["bad\x00\x0btext"], ["_x000A_"]], [10])])
        sheet = _sheet(path)
        self.assertNotIn("\x00", sheet)
        self.assertNotIn("\x0b", sheet)
        self.assertIn("badtext", sheet)
        self.assertIn("_x005F_x000A_", sheet)
        with self.assertRaises(ValueError):
            xlsx.write_workbook(
                self.tmp / "d.xlsx", [xlsx.Sheet("S", ["A"], [["x" * 40_000]], [10])])

    def test_cell_cap_counts_utf16_units(self):
        # 20_000 astral characters are 40_000 UTF-16 units even though Python
        # len() reports 20_000.
        with self.assertRaises(ValueError):
            xlsx.write_workbook(
                self.tmp / "e.xlsx", [xlsx.Sheet("S", ["A"], [["\U0001f600" * 20_000]], [10])])
        path = self.tmp / "ok.xlsx"
        xlsx.write_workbook(path, [xlsx.Sheet("S", ["A"], [["x" * xlsx.MAX_CELL_UNITS]], [10])])
        self.assertTrue(path.exists())

    def test_row_ceiling_raises(self):
        with self.assertRaises(ValueError) as caught:
            xlsx.write_workbook(
                self.tmp / "big.xlsx",
                [xlsx.Sheet("Tables", ["A"], [["x"]] * (xlsx.MAX_DATA_ROWS + 1), [10])])
        self.assertIn("Tables", str(caught.exception))
        self.assertEqual(xlsx.MAX_DATA_ROWS, 1_048_575)

    def test_sheet_name_with_quote_escaped(self):
        xlsx.write_workbook(
            self.tmp / "q.xlsx", [xlsx.Sheet('A "B" <C>\'D', ["H"], [["v"]], [10])])
        workbook = zipfile.ZipFile(self.tmp / "q.xlsx").read("xl/workbook.xml").decode("utf-8")
        self.assertIn("&quot;", workbook)
        self.assertIn("&#39;", workbook)
        sheets = ElementTree.fromstring(workbook).find("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}sheets")
        self.assertEqual(sheets[0].get("name"), 'A "B" <C>\'D')

    def test_sheet_name_validation(self):
        with self.assertRaises(ValueError) as caught:
            xlsx.write_workbook(self.tmp / "dup.xlsx", [
                xlsx.Sheet("Data", ["A"], [], [10]),
                xlsx.Sheet("data", ["A"], [], [10])])
        self.assertIn("data", str(caught.exception))
        self.assertFalse((self.tmp / "dup.xlsx").exists())

        with self.assertRaises(ValueError) as caught:
            xlsx.write_workbook(
                self.tmp / "long.xlsx", [xlsx.Sheet("x" * 32, ["A"], [], [10])])
        self.assertIn("x" * 32, str(caught.exception))

        for char in "[]:*?/\\":
            name = "A%sB" % char
            with self.assertRaises(ValueError) as caught:
                xlsx.write_workbook(
                    self.tmp / "bad.xlsx", [xlsx.Sheet(name, ["A"], [], [10])])
            message = str(caught.exception)
            self.assertTrue(name in message or repr(name) in message)
        with self.assertRaises(ValueError):
            xlsx.write_workbook(
                self.tmp / "ctrl.xlsx", [xlsx.Sheet("A\x07B", ["A"], [], [10])])
        with self.assertRaises(ValueError):
            xlsx.write_workbook(
                self.tmp / "empty.xlsx", [xlsx.Sheet("", ["A"], [], [10])])

    def test_failed_write_leaves_existing_destination_intact(self):
        path = self.tmp / "keep.xlsx"
        path.write_bytes(b"original")
        original = zipfile.ZipFile.writestr

        def broken(bundle, name, data):
            if name == "xl/worksheets/sheet2.xml":
                raise OSError("disk full")
            return original(bundle, name, data)

        with mock.patch.object(zipfile.ZipFile, "writestr", broken):
            with self.assertRaises(OSError):
                xlsx.write_workbook(path, [
                    xlsx.Sheet("One", ["A"], [["1"]], [10]),
                    xlsx.Sheet("Two", ["A"], [["2"]], [10])])
        self.assertEqual(path.read_bytes(), b"original")
        self.assertEqual([entry.name for entry in self.tmp.iterdir()], ["keep.xlsx"])

    def test_inventory_sheets_have_four_named_sheets(self):
        sheets = xlsx.inventory_sheets(_inventory(), [], {"scanned": "now"})
        self.assertEqual(
            [s.name for s in sheets], ["Inventory", "Tables", "Connections", "Summary"])

    def test_inventory_sheet_columns_and_multitable_cells(self):
        inventory = xlsx.inventory_sheets(
            _inventory(), [], {"scanned": "now"})[0]
        self.assertEqual(inventory.header, [
            "Termination Name", "Kind", "Job / Schedule Name",
            "Table Input", "Table Output", "Path"])
        self.assertEqual(inventory.rows[0],
                         ["J1", "job", "J1", "in_a\n${TABLENAME}", "out_a", "/jobs"])
        self.assertEqual(inventory.rows[1],
                         ["T1", "transformation", "J1", "", "out_b\nout_c", "/trans"])
        self.assertTrue(inventory.freeze)
        self.assertTrue(inventory.autofilter)

    def test_tables_sheet_expands_per_direction(self):
        tables = xlsx.inventory_sheets(_inventory(), [], {})[1]
        self.assertEqual(tables.header, [
            "Artifact", "Directory", "Direction", "Table", "Dynamic"])
        self.assertEqual(tables.rows, [
            ["J1", "/jobs", "input", "in_a", "N"],
            ["J1", "/jobs", "input", "${TABLENAME}", "Y"],
            ["J1", "/jobs", "output", "out_a", "N"],
            ["T1", "/trans", "output", "out_b", "N"],
            ["T1", "/trans", "output", "out_c", "N"],
        ])

    def test_connections_sheet_passes_caller_rows_through(self):
        connections = xlsx.inventory_sheets(_inventory(), [
            ["J1", "/jobs", "DB_Cinnamon", "10.23.30.74", "CINNAMON", "MSSQL", "definition"],
            ["T1", "/trans", "DB_UAT", "10.23.20.230", "UAT", "MSSQL", "reference"],
        ], {})[2]
        self.assertEqual(connections.header, [
            "Artifact", "Directory", "Connection",
            "Server", "Database", "Type", "Used As"])
        self.assertEqual(connections.rows, [
            ["J1", "/jobs", "DB_Cinnamon", "10.23.30.74", "CINNAMON", "MSSQL", "definition"],
            ["T1", "/trans", "DB_UAT", "10.23.20.230", "UAT", "MSSQL", "reference"],
        ])

    def test_connections_rows_must_match_the_seven_column_contract(self):
        with self.assertRaises(ValueError) as caught:
            xlsx.inventory_sheets(
                _inventory(), [["J1", "/jobs", "DB_Cinnamon", "definition"]], {})
        self.assertIn("Connections", str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            xlsx.inventory_sheets(_inventory(), [
                ["J1", "/jobs", "DB_Cinnamon", "host", "db", "type", "unknown"]], {})
        self.assertIn("Connections", str(caught.exception))

    def test_summary_sheet_counts_and_passthrough(self):
        summary = dict(xlsx.inventory_sheets(_inventory(), [], {
            "scanned": "now",
            "source_sha256": "a" * 64,
        })[3].rows)
        self.assertEqual(summary["Scanned at"], "2026-12-08T10:00:00+00:00")
        self.assertEqual(summary["Source SHA-256"], "a" * 64)
        self.assertEqual(summary["Artifacts scanned"], "2")
        self.assertEqual(summary["Steps scanned"], "5")
        self.assertEqual(summary["Distinct tables"], "4")
        self.assertEqual(summary["Distinct input tables"], "2")
        self.assertEqual(summary["Distinct output tables"], "3")
        self.assertEqual(summary["Dynamic names"], "1")
        self.assertEqual(summary["scanned"], "now")

    def test_changes_sheet_header_and_rows(self):
        row = ["J1", "DB_Cinnamon", "1", "2", "/jobs"]
        changes = xlsx.changes_sheets([row])
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0].name, "Changes")
        self.assertEqual(changes[0].header, [
            "Artifact", "Connections", "Definitions Replaced",
            "References Rewritten", "Directory"])
        self.assertEqual(changes[0].rows, [row])
        empty = xlsx.changes_sheets([])[0]
        xlsx.write_workbook(self.tmp / "changes.xlsx", [empty])
        self.assertIn("<sheetData>", _sheet(self.tmp / "changes.xlsx"))

    def test_csv_fallback_quotes_and_keeps_newlines(self):
        path = self.tmp / "i.csv"
        xlsx.write_csv(path, ["A", "B"], [["t1\nt2", 'say "hi", ok']])
        text = path.read_text(encoding="utf-8-sig")
        self.assertIn('"t1\nt2"', text)
        self.assertIn('"say ""hi"", ok"', text)
        self.assertTrue(path.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_empty_rows_still_valid_workbook(self):
        path = self.tmp / "empty.xlsx"
        xlsx.write_workbook(path, [xlsx.Sheet("S", ["A", "B"], [], [10, 10])])
        sheet = _sheet(path)
        self.assertIn('<dimension ref="A1:B1"/>', sheet)
        self.assertIn('<row r="1">', sheet)
        self.assertNotIn('<row r="2">', sheet)
        ElementTree.fromstring(sheet)


@unittest.skipUnless((SAMPLES / "dev_export_repository.xml").exists(),
                     "sample export not present")
class RealExportTest(TempDirTest):
    def test_real_volume_workbook(self):
        source = document.load_source(SAMPLES / "dev_export_repository.xml", "repository")
        inventory = introspection.build_inventory(source)
        self.assertEqual(len(inventory.rows), 787)
        self.assertEqual(inventory.dynamic_count, 2)

        path = self.tmp / "artifact_inventory.xlsx"
        sheets = xlsx.inventory_sheets(
            inventory, [], {"source_sha256": source.sha256, "scanned_at": inventory.scanned_at})
        xlsx.write_workbook(path, sheets)

        self.assertEqual([s.name for s in sheets], ["Inventory", "Tables", "Connections", "Summary"])
        self.assertEqual(len(sheets[0].rows), 787)
        expected_tables = sum(len(row.inputs) + len(row.outputs) for row in inventory.rows)
        self.assertEqual(len(sheets[1].rows), expected_tables)
        with zipfile.ZipFile(path) as bundle:
            self.assertEqual(len(bundle.namelist()), 9)  # 5 parts + 4 worksheets
            for name in bundle.namelist():
                if name.endswith(".xml"):
                    ElementTree.fromstring(bundle.read(name))
        self.assertEqual(
            sum(_sheet(path, number).count('tabSelected="1"') for number in range(1, 5)), 1)
        self.assertIn('<dimension ref="A1:F788"/>', _sheet(path, 1))
        self.assertIn('<dimension ref="A1:E2158"/>', _sheet(path, 2))
        self.assertGreater(path.stat().st_size, 50_000)


if __name__ == "__main__":
    unittest.main()
