from __future__ import annotations

import unittest
from xml.etree import ElementTree

from pdi_promoter import document, rewrite, targetdict
from tests import fixtures, helpers


class PlanDocumentTest(helpers.TempDirTest):
    def setUp(self):
        super().setUp()
        self.src = fixtures.trans_xml(
            connections=(("DB_Cinnamon_Dev", "10.23.30.74"),),
            steps=(("Read", "TableInput", "DB_Cinnamon_Dev"),))
        self.tgt = fixtures.trans_xml(connections=(("DB_Cinnamon", "10.23.20.230"),))
        self.doc = document.load_source(fixtures.write(self.tmp, "t.ktr", self.src), "single")
        self.target = targetdict.load_target(fixtures.write(self.tmp, "tgt.ktr", self.tgt))

    def test_definition_swapped_and_references_rewritten(self):
        plan = rewrite.plan_document(self.doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        out = plan.render(self.doc.data)
        self.assertNotIn(b"10.23.30.74", out)
        self.assertNotIn(b"DB_Cinnamon_Dev", out)
        self.assertIn(b"<server>10.23.20.230</server>", out)
        self.assertEqual([s.kind for s in plan.splices], ["definition", "reference"])
        self.assertEqual(rewrite.verify_spans(self.doc.data, fixtures.write(self.tmp, "o.ktr", out),
                                              plan.splices), [])

    def test_only_the_definition_and_reference_change(self):
        plan = rewrite.plan_document(self.doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        out = plan.render(self.doc.data)
        block = self.target.connections["DB_Cinnamon"].block
        info = self.doc.data[:self.doc.scan.connections[0].start]
        tail = self.doc.data[self.doc.scan.connections[0].end:]
        restored = b"".join([
            info,
            self.doc.definitions()[0].block,
            tail.replace(b"<connection>DB_Cinnamon</connection>",
                         b"<connection>DB_Cinnamon_Dev</connection>"),
        ])
        self.assertEqual(restored, self.doc.data)
        self.assertIn(block, out)

    def test_cdata_and_crlf_survive(self):
        doc = document.load_source(fixtures.write(self.tmp, "c.ktr", fixtures.trans_xml(
            connections=(("DB_Cinnamon_Dev", "10.23.30.74"),), cdata=True, crlf=True)), "single")
        plan = rewrite.plan_document(doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        out = plan.render(doc.data)
        self.assertIn(b"<![CDATA[SELECT 1", out)
        self.assertIn(b"\r\n", out)
        self.assertEqual(out.count(b"<![CDATA[SELECT 1 FROM t]]>"), 1)
        # Exactly the swapped block may change line endings; every other byte
        # keeps the source's CRLF.
        source_block = doc.definitions()[0].block
        target_block = self.target.connections["DB_Cinnamon"].block
        self.assertEqual(
            out.count(b"\r\n"),
            doc.data.count(b"\r\n") - source_block.count(b"\r\n") + target_block.count(b"\r\n"))
        self.assertIn(b"<notepads>\r\n  </notepads>\r\n", out)

    def test_identity_mapping_still_swaps_the_block(self):
        doc = document.load_source(fixtures.write(self.tmp, "i.ktr", fixtures.trans_xml(
            connections=(("DB_Cinnamon", "10.23.30.74"),),
            steps=(("Read", "TableInput", "DB_Cinnamon"),))), "single")
        plan = rewrite.plan_document(doc, self.target, {"DB_Cinnamon": "DB_Cinnamon"})
        out = plan.render(doc.data)
        self.assertIn(b"10.23.20.230", out)
        self.assertEqual([s.kind for s in plan.splices], ["definition"])

    def test_duplicate_definition_name_replaced_once_per_block(self):
        src = fixtures.trans_xml(connections=(("DB_Cinnamon_Dev", "10.23.30.74"),
                                             ("DB_Cinnamon_Dev", "10.23.30.74")))
        doc = document.load_source(fixtures.write(self.tmp, "d.ktr", src), "single")
        self.assertEqual(len([d for d in doc.definitions() if d.name == "DB_Cinnamon_Dev"]), 2)
        plan = rewrite.plan_document(doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        out = plan.render(doc.data)
        self.assertNotIn(b"10.23.30.74", out)
        self.assertEqual(out.count(b"10.23.20.230"), 2)

    def test_escaped_connection_name_is_re_escaped(self):
        src = fixtures.trans_xml(connections=(("A &amp; B", "10.23.30.74"),),
                                 steps=(("S", "Dummy", "A &amp; B"),))
        doc = document.load_source(fixtures.write(self.tmp, "e.ktr", src), "single")
        tgt = targetdict.load_target(fixtures.write(
            self.tmp, "et.ktr",
            fixtures.trans_xml(connections=(("C &lt; D", "10.23.20.230"),))))
        plan = rewrite.plan_document(doc, tgt, {"A & B": "C < D"})
        out = plan.render(doc.data)
        self.assertIn(b"<connection>C &lt; D</connection>", out)
        self.assertNotIn(b"<connection>C < D</connection>", out)
        self.assertNotIn(b"A &amp; B", out)
        self.assertEqual(rewrite.verify_spans(doc.data, fixtures.write(self.tmp, "eo.ktr", out),
                                              plan.splices), [])

    def test_ampersand_and_gt_are_escaped_too(self):
        src = (b"<transformation><info><name>T</name><directory>/d</directory></info>"
               b"<step><name>S</name><connection>OLD</connection></step></transformation>")
        doc = document.load_source(fixtures.write(self.tmp, "amp.ktr", src), "single")
        tgt = targetdict.load_target(fixtures.write(
            self.tmp, "amp_t.ktr",
            fixtures.trans_xml(connections=(("X &amp; Y &gt; Z", "10.23.20.230"),))))
        out = rewrite.plan_document(doc, tgt, {"OLD": "X & Y > Z"}).render(doc.data)
        self.assertIn(b"<connection>X &amp; Y &gt; Z</connection>", out)

    def test_self_closing_reference_untouched(self):
        src = (b'<transformation><info><name>T</name></info><connection><name>DB</name>'
               b'<server>10.23.30.74</server></connection><step><name>S</name>'
               b'<connection/></step></transformation>')
        doc = document.load_source(fixtures.write(self.tmp, "s.ktr", src), "single")
        out = rewrite.plan_document(doc, self.target, {"DB": "DB_Cinnamon"}).render(doc.data)
        self.assertIn(b"<connection/>", out)

    def test_reference_with_a_spaced_close_tag_stays_well_formed(self):
        # XML permits "</connection >"; a fixed-length close-tag assumption
        # would splice the reference into "<connection>PROD/connection >".
        src = (b"<transformation><info><name>T</name><directory>/d</directory></info>"
               b"<step><name>S</name><connection>DB_Cinnamon_Dev</connection ></step>"
               b"</transformation>")
        doc = document.load_source(fixtures.write(self.tmp, "sp.ktr", src), "single")
        plan = rewrite.plan_document(doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        out = plan.render(doc.data)
        ElementTree.fromstring(out)
        self.assertIn(b"<connection>DB_Cinnamon</connection >", out)
        self.assertEqual(rewrite.verify_spans(doc.data, fixtures.write(self.tmp, "spo.ktr", out),
                                              plan.splices), [])

    def test_padded_reference_is_rewritten_to_the_canonical_name(self):
        # A hand-edited leaf may carry padding; the lookup must use the name,
        # or the block is swapped and the reference keeps a name that no
        # longer exists in the file.
        src = (b"<transformation><info><name>T</name><directory>/d</directory></info>"
               b"<step><name>S</name><connection> DB_Cinnamon_Dev </connection></step>"
               b"</transformation>")
        doc = document.load_source(fixtures.write(self.tmp, "pr.ktr", src), "single")
        self.assertEqual([r.name for r in doc.references()], [" DB_Cinnamon_Dev "])
        plan = rewrite.plan_document(doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        out = plan.render(doc.data)
        ElementTree.fromstring(out)
        self.assertIn(b"<connection>DB_Cinnamon</connection>", out)
        self.assertNotIn(b"DB_Cinnamon_Dev", out)
        self.assertEqual(rewrite.verify_spans(doc.data, fixtures.write(self.tmp, "pro.ktr", out),
                                              plan.splices), [])

    def test_padded_names_are_normalized_on_both_sides(self):
        # Hand-edited padding must never produce a PROD reference without a
        # PROD definition (or the reverse). Both sides normalize, or neither.
        cases = ((" DEV ", " DEV ", " DEV "),
                 (" DEV ", " DEV ", "DEV"),
                 ("DEV", " DEV ", "DEV"),
                 ("DEV", "DEV", "DEV"))
        for definition, reference, key in cases:
            with self.subTest(definition=definition, reference=reference, key=key):
                src = fixtures.trans_xml(
                    connections=((definition, "10.23.30.74"),),
                    steps=(("S", "TableInput", reference),))
                doc = document.load_source(fixtures.write(self.tmp, "pn.ktr", src), "single")
                plan = rewrite.plan_document(doc, self.target, {key: "DB_Cinnamon"})
                out = plan.render(doc.data)
                ElementTree.fromstring(out)
                defined, referenced = _connection_names(out)
                self.assertEqual(len(referenced), 1)
                self.assertIn(referenced[0].strip(), defined)
                self.assertEqual("DB_Cinnamon" in defined, referenced[0].strip() == "DB_Cinnamon")
                self.assertEqual(rewrite.verify_spans(
                    doc.data, fixtures.write(self.tmp, "pno.ktr", out), plan.splices), [])

    def test_unmapped_definition_and_reference_stay_byte_identical(self):
        src = fixtures.trans_xml(
            connections=(("DB_KEEP", "10.0.0.9"), ("DB_Cinnamon_Dev", "10.23.30.74")),
            steps=(("A", "TableInput", "DB_Cinnamon_Dev"), ("B", "TableInput", "DB_KEEP")))
        doc = document.load_source(fixtures.write(self.tmp, "u.ktr", src), "single")
        plan = rewrite.plan_document(doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        out = plan.render(doc.data)
        self.assertIn(b"<connection>DB_KEEP</connection>", out)
        self.assertIn(b"<server>10.0.0.9</server>", out)
        self.assertNotIn(b"DB_Cinnamon_Dev", out)

    def test_repr_never_shows_a_credential(self):
        plan = rewrite.plan_document(self.doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        self.assertEqual([s.kind for s in plan.splices], ["definition", "reference"])
        self.assertNotIn("Encrypted", repr(plan))
        self.assertNotIn("Encrypted", repr(plan.splices[0]))
        self.assertNotIn("2be98afc", repr(plan.splices[0]))

    def test_empty_mapping_renders_the_input_unchanged(self):
        plan = rewrite.plan_document(self.doc, self.target, {})
        self.assertEqual(plan.splices, [])
        self.assertEqual(plan.render(self.doc.data), self.doc.data)

    def test_mapping_value_missing_from_dictionary_is_a_programming_error(self):
        with self.assertRaises(KeyError):
            rewrite.plan_document(self.doc, self.target, {"DB_Cinnamon_Dev": "NOT_THERE"})

    def test_whitespace_only_reference_is_skipped(self):
        src = (b"<transformation><info><name>T</name><directory>/d</directory></info>"
               b"<step><name>S</name><connection>  </connection></step></transformation>")
        doc = document.load_source(fixtures.write(self.tmp, "w.ktr", src), "single")
        plan = rewrite.plan_document(doc, self.target, {"  ": "DB_Cinnamon"})
        self.assertEqual(plan.splices, [])

    def test_splices_are_sorted_and_do_not_overlap(self):
        plan = rewrite.plan_document(self.doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        starts = [s.start for s in plan.splices]
        self.assertEqual(starts, sorted(starts))
        for prev, cur in zip(plan.splices, plan.splices[1:]):
            self.assertLessEqual(prev.end, cur.start)

    def test_render_sorts_even_when_the_list_is_shuffled(self):
        plan = rewrite.plan_document(self.doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        expected = plan.render(self.doc.data)
        plan.splices.reverse()
        self.assertEqual(plan.render(self.doc.data), expected)

    def test_overlapping_splices_refuse_to_render(self):
        plan = rewrite.RewritePlan([rewrite.Splice(10, 30, b"a", "definition"),
                                    rewrite.Splice(20, 40, b"b", "definition")], {})
        with self.assertRaises(ValueError):
            plan.render(b"x" * 100)
        with self.assertRaises(ValueError):
            plan.write_stream(b"x" * 100, _Collector())

    def test_mapping_is_copied_not_aliased(self):
        mapping = {"DB_Cinnamon_Dev": "DB_Cinnamon"}
        plan = rewrite.plan_document(self.doc, self.target, mapping)
        mapping["DB_Cinnamon_Dev"] = "OTHER"
        self.assertEqual(plan.mapping, {"DB_Cinnamon_Dev": "DB_Cinnamon"})


class RenderTest(helpers.TempDirTest):
    def setUp(self):
        super().setUp()
        self.doc = helpers.make_doc(self.tmp, steps=(("Read", "TableInput", "DB_Cinnamon_Dev"),))
        self.target = helpers.make_target(self.tmp)
        self.plan = rewrite.plan_document(self.doc, self.target,
                                         {"DB_Cinnamon_Dev": "DB_Cinnamon"})

    def test_write_stream_matches_render(self):
        expected = self.plan.render(self.doc.data)
        out = _Collector()
        self.plan.write_stream(self.doc.data, out)
        self.assertEqual(out.data, expected)

    def test_write_stream_writes_in_bounded_chunks(self):
        plan = rewrite.RewritePlan([], {})
        out = _Collector()
        plan.write_stream(b"a" * (2 * 1024 * 1024 + 7), out)
        self.assertEqual(out.data, b"a" * (2 * 1024 * 1024 + 7))
        self.assertEqual(len(out.sizes), 3)
        self.assertTrue(all(size <= 1024 * 1024 for size in out.sizes))

    def test_render_fragment_replaces_only_inside_the_range(self):
        doc = document.load_source(fixtures.write(self.tmp, "r.xml", fixtures.repo_xml(
            transformations=[
                fixtures.trans_xml(name="T1", directory="/a",
                                   connections=(("DB_Cinnamon_Dev", "10.23.30.74"),)),
                fixtures.trans_xml(name="T2", directory="/b",
                                   connections=(("DB_OTHER", "10.0.0.7"),)),
            ])), "repository")
        plan = rewrite.plan_document(doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        first, second = doc.scan.artifacts
        self.assertIn(b"10.23.20.230", plan.render_fragment(doc.data, first.start, first.end))
        self.assertNotIn(b"10.23.20.230", plan.render_fragment(doc.data, second.start, second.end))
        self.assertEqual(plan.render_fragment(doc.data, 0, len(doc.data)),
                         plan.render(doc.data))
        self.assertEqual(plan.render_fragment(doc.data, second.start, second.end),
                         doc.data[second.start:second.end])

    def test_render_fragment_refuses_a_crossing_splice(self):
        span = self.doc.scan.artifacts[0]
        plan = rewrite.RewritePlan(
            [rewrite.Splice(span.end - 2, span.end + 2, b"x", "definition")], {})
        with self.assertRaises(ValueError):
            plan.render_fragment(self.doc.data, span.start, span.end)


class VerifySpansTest(helpers.TempDirTest):
    def setUp(self):
        super().setUp()
        self.doc = helpers.make_doc(self.tmp, steps=(("Read", "TableInput", "DB_Cinnamon_Dev"),))
        self.target = helpers.make_target(self.tmp)
        self.plan = rewrite.plan_document(self.doc, self.target,
                                         {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        self.good = self.plan.render(self.doc.data)

    def verify(self, output):
        return rewrite.verify_spans(self.doc.data,
                                    fixtures.write(self.tmp, "v.ktr", output), self.plan.splices)

    def test_clean_output_has_no_findings(self):
        self.assertEqual(self.verify(self.good), [])

    def test_tampering_outside_a_splice_blocks(self):
        start = self.doc.scan.steps[0].start
        tampered = self.doc.data.replace(
            self.doc.data[start:start + 40], b"<step><name>Read</name><type>TableInpX", 1)
        findings = self.verify(tampered)
        self.assertEqual([f.code for f in findings], ["unexpected_change"])
        self.assertEqual(findings[0].severity, "error")
        self.assertIn("transformation:/d/T1", findings[0].message)
        self.assertNotIn("Encrypted", findings[0].message)

    def test_tampering_between_two_splices_blocks(self):
        # The tamper sits after the definition and before the reference, so a
        # one-cursor comparison would stay aligned while the bytes differ.
        src = fixtures.trans_xml(
            connections=(("DB_Cinnamon_Dev", "10.23.30.74"),),
            steps=(("Read", "TableInput", "DB_Cinnamon_Dev"),))
        doc = document.load_source(fixtures.write(self.tmp, "b.ktr", src), "single")
        plan = rewrite.plan_document(doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        good = plan.render(doc.data)
        tampered = good.replace(b"<distribute>Y</distribute>", b"<distribute>N</distribute>", 1)
        findings = rewrite.verify_spans(
            doc.data, fixtures.write(self.tmp, "t.ktr", tampered), plan.splices)
        self.assertEqual([f.code for f in findings], ["unexpected_change"])

    def test_truncated_tail_blocks(self):
        findings = self.verify(self.good[:-10])
        self.assertEqual([f.code for f in findings], ["unexpected_change"])

    def test_corruption_inside_a_swapped_block_blocks(self):
        corrupted = self.good.replace(b"<server>10.23.20.230</server>",
                                      b"<server>10.23.20.999</server>", 1)
        self.assertEqual([f.code for f in self.verify(corrupted)], ["unexpected_change"])

    def test_extra_tail_bytes_block(self):
        findings = self.verify(self.good + b"<!-- x -->")
        self.assertEqual([f.code for f in findings], ["unexpected_change"])

    def test_unmapped_document_is_compared_whole(self):
        plan = rewrite.plan_document(self.doc, self.target, {})
        self.assertEqual(rewrite.verify_spans(
            self.doc.data, fixtures.write(self.tmp, "same.ktr", self.doc.data), plan.splices), [])
        self.assertEqual([f.code for f in rewrite.verify_spans(
            self.doc.data, fixtures.write(self.tmp, "diff.ktr", self.doc.data + b" "), plan.splices)],
            ["unexpected_change"])

    def test_a_bad_splice_is_refused_before_the_comparison(self):
        # A negative-length range would compare b"" with b"" and pass.
        out = fixtures.write(self.tmp, "o.ktr", self.doc.data)
        with self.assertRaises(ValueError):
            rewrite.verify_spans(self.doc.data, out, [rewrite.Splice(50, 40, b"", "definition")])
        with self.assertRaises(ValueError):
            rewrite.verify_spans(self.doc.data, out, [rewrite.Splice(10, 30, b"a", "definition"),
                                                      rewrite.Splice(20, 40, b"b", "definition")])


class StartTimerTest(helpers.TempDirTest):
    def load(self, data, name):
        return document.load_source(fixtures.write(self.tmp, name, data), "single")

    def test_start_timer_copied_from_matching_target_job(self):
        src = fixtures.job_xml(name="J1", directory="/d")
        tgt = fixtures.job_xml(name="J1", directory="/d")
        src = src.replace(b"<intervalSeconds>60</intervalSeconds>", b"<intervalSeconds>15</intervalSeconds>")
        doc = self.load(src, "sj.kjb")
        tj = self.load(tgt, "tj.kjb")
        splices = rewrite.plan_start_timer(doc, tj, 0)
        out = doc.data
        for sp in sorted(splices, key=lambda x: -x.start):
            out = out[:sp.start] + sp.replacement + out[sp.end:]
        self.assertIn(b"<intervalSeconds>60</intervalSeconds>", out)
        self.assertIn(b"15</intervalSeconds>", doc.data)
        self.assertEqual([s.kind for s in splices], ["start_timer"])

    def test_only_the_differing_field_is_spliced(self):
        # Task 13 pins one splice here: seven fields already match, the eighth
        # is the only byte that must change, so a no-op splice would double it.
        src = fixtures.job_xml(name="J1").replace(b"<intervalSeconds>60<", b"<intervalSeconds>15<")
        doc = self.load(src, "sj.kjb")
        tj = self.load(fixtures.job_xml(name="J1"), "tj.kjb")
        splices = rewrite.plan_start_timer(doc, tj, 0)
        self.assertEqual(len(splices), 1)
        self.assertEqual(splices[0].replacement, b"60")

    def test_all_eight_timer_fields_are_reachable(self):
        src = fixtures.job_xml(name="J1", directory="/d")
        tgt = fixtures.job_xml(name="J1", directory="/d")
        swaps = ((b"<repeat>N</repeat>", b"<repeat>Y</repeat>"),
                 (b"<schedulerType>0</schedulerType>", b"<schedulerType>1</schedulerType>"),
                 (b"<intervalSeconds>60</intervalSeconds>", b"<intervalSeconds>30</intervalSeconds>"),
                 (b"<intervalMinutes>0</intervalMinutes>", b"<intervalMinutes>5</intervalMinutes>"),
                 (b"<hour>12</hour>", b"<hour>5</hour>"),
                 (b"<minutes>0</minutes>", b"<minutes>30</minutes>"),
                 (b"<weekDay>1</weekDay>", b"<weekDay>3</weekDay>"),
                 (b"<DayOfMonth>1</DayOfMonth>", b"<DayOfMonth>15</DayOfMonth>"))
        for old, new in swaps:
            tgt = tgt.replace(old, new, 1)
        doc = self.load(src, "sj.kjb")
        tj = self.load(tgt, "tj.kjb")
        splices = rewrite.plan_start_timer(doc, tj, 0)
        self.assertEqual(len(splices), 8)
        out = doc.data
        for sp in sorted(splices, key=lambda x: -x.start):
            out = out[:sp.start] + sp.replacement + out[sp.end:]
        for _, new in swaps:
            self.assertIn(new, out)
        self.assertEqual(out.count(b"<repeat>"), 1)

    def test_start_timer_absent_when_the_target_entry_is_missing_a_field(self):
        # All-or-nothing: splicing the seven fields the target has would leave a
        # schedule that matches neither environment.
        src = fixtures.job_xml(name="J1").replace(b"<intervalSeconds>60<", b"<intervalSeconds>15<")
        tgt = fixtures.job_xml(name="J1").replace(b"<hour>12</hour>", b"")
        doc = self.load(src, "sj.kjb")
        tj = self.load(tgt, "tj.kjb")
        self.assertEqual(rewrite.plan_start_timer(doc, tj, 0), [])

    def test_start_timer_absent_when_the_source_entry_is_missing_a_field(self):
        src = fixtures.job_xml(name="J1").replace(b"<hour>12</hour>", b"")
        tgt = fixtures.job_xml(name="J1").replace(b"<intervalSeconds>60<", b"<intervalSeconds>15<")
        doc = self.load(src, "sj.kjb")
        tj = self.load(tgt, "tj.kjb")
        self.assertEqual(rewrite.plan_start_timer(doc, tj, 0), [])

    def test_start_timer_absent_when_no_matching_target_job(self):
        doc = self.load(fixtures.job_xml(name="J1"), "sj.kjb")
        self.assertEqual(rewrite.plan_start_timer(doc, None, 0), [])

    def test_start_timer_absent_when_the_name_differs(self):
        doc = self.load(fixtures.job_xml(name="J1"), "sj.kjb")
        tj = self.load(fixtures.job_xml(name="J2"), "tj.kjb")
        self.assertEqual(rewrite.plan_start_timer(doc, tj, 0), [])

    def test_start_timer_absent_when_the_directory_differs(self):
        # The values must differ, or a name-only match would pass vacuously.
        doc = self.load(fixtures.job_xml(name="J1", directory="/d"), "sj.kjb")
        tgt = fixtures.job_xml(name="J1", directory="/other").replace(
            b"<intervalSeconds>60</intervalSeconds>", b"<intervalSeconds>99</intervalSeconds>")
        tj = self.load(tgt, "tj.kjb")
        self.assertEqual(rewrite.plan_start_timer(doc, tj, 0), [])

    def test_start_timer_absent_for_a_transformation_target(self):
        doc = self.load(fixtures.job_xml(name="J1"), "sj.kjb")
        tj = self.load(fixtures.trans_xml(name="J1"), "tj.ktr")
        self.assertEqual(rewrite.plan_start_timer(doc, tj, 0), [])

    def test_start_timer_absent_for_an_out_of_range_index(self):
        doc = self.load(fixtures.job_xml(name="J1"), "sj.kjb")
        tj = self.load(fixtures.job_xml(name="J1"), "tj.kjb")
        self.assertEqual(rewrite.plan_start_timer(doc, tj, 7), [])

    def test_start_timer_ignores_a_dummy_special_entry(self):
        # The only SPECIAL entry is a Dummy (start=N, dummy=Y): there is no
        # Start schedule to adopt, even though every timer differs.
        src = fixtures.job_xml(name="J1").replace(
            b"<start>Y</start>", b"<start>N</start>").replace(
            b"<dummy>N</dummy>", b"<dummy>Y</dummy>")
        tgt = fixtures.job_xml(name="J1").replace(
            b"<start>Y</start>", b"<start>N</start>").replace(
            b"<dummy>N</dummy>", b"<dummy>Y</dummy>").replace(
            b"<intervalSeconds>60</intervalSeconds>", b"<intervalSeconds>99</intervalSeconds>")
        doc = self.load(src, "sj.kjb")
        tj = self.load(tgt, "tj.kjb")
        self.assertEqual(rewrite.plan_start_timer(doc, tj, 0), [])

    def test_start_timer_in_a_source_repository_patches_the_matching_job_only(self):
        src = fixtures.repo_xml(
            jobs=[fixtures.job_xml(name="J1", directory="/d"),
                  fixtures.job_xml(name="J2", directory="/d")])
        src = src.replace(b"<intervalSeconds>60</intervalSeconds>",
                          b"<intervalSeconds>15</intervalSeconds>", 1)
        doc = document.load_source(fixtures.write(self.tmp, "sr.xml", src), "repository")
        tj = self.load(fixtures.job_xml(name="J1", directory="/d"), "tj.kjb")
        splices = rewrite.plan_start_timer(doc, tj, 0)
        self.assertEqual(len(splices), 1)
        self.assertTrue(doc.scan.artifacts[0].start < splices[0].start < doc.scan.artifacts[0].end)
        rendered = rewrite.RewritePlan(splices, {}).render(doc.data)
        self.assertEqual(rendered.count(b"<intervalSeconds>60</intervalSeconds>"), 2)

    def test_start_timer_matches_the_target_artifact_index(self):
        # Two jobs, two different schedules: the index decides which target job
        # supplies the timer. Index 0 must never copy job 1's schedule.
        def job(name, seconds):
            return fixtures.job_xml(name=name, directory="/d").replace(
                b"<intervalSeconds>60</intervalSeconds>",
                b"<intervalSeconds>%d</intervalSeconds>" % seconds)

        src = fixtures.repo_xml(jobs=[job("J1", 15), job("J2", 20)])
        tgt = fixtures.repo_xml(jobs=[job("J1", 60), job("J2", 70)])
        doc = document.load_source(fixtures.write(self.tmp, "sr.xml", src), "repository")
        tj = document.load_source(fixtures.write(self.tmp, "tr.xml", tgt), "repository")
        first, second = doc.scan.artifacts
        zero = rewrite.plan_start_timer(doc, tj, 0)
        one = rewrite.plan_start_timer(doc, tj, 1)
        self.assertEqual([s.replacement for s in zero], [b"60"])
        self.assertEqual([s.replacement for s in one], [b"70"])
        self.assertTrue(first.start < zero[0].start < first.end)
        self.assertTrue(second.start < one[0].start < second.end)

    def test_start_timer_survives_the_span_verifier(self):
        src = fixtures.job_xml(name="J1").replace(b"<intervalSeconds>60<", b"<intervalSeconds>15<")
        doc = self.load(src, "sj.kjb")
        tj = self.load(fixtures.job_xml(name="J1"), "tj.kjb")
        plan = rewrite.RewritePlan(rewrite.plan_start_timer(doc, tj, 0), {})
        out = fixtures.write(self.tmp, "o.kjb", plan.render(doc.data))
        self.assertEqual(rewrite.verify_spans(doc.data, out, plan.splices), [])


class _Collector:
    """Records every write and the size of each, like a buffered file."""

    def __init__(self):
        self.parts = []
        self.sizes = []

    def write(self, block):
        self.parts.append(block)
        self.sizes.append(len(block))

    @property
    def data(self):
        return b"".join(self.parts)


def _connection_names(data):
    """Names a PDI document defines and the leaf references it carries."""
    root = ElementTree.fromstring(data)
    defined = {c.findtext("name") or "" for c in root.findall("connection")}
    referenced = []
    for step in root.findall("step"):
        leaf = step.find("connection")
        if leaf is not None and (leaf.text or "").strip():
            referenced.append(leaf.text)
    return defined, referenced


if __name__ == "__main__":
    unittest.main()
