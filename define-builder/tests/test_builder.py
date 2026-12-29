import copy
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import define_builder as builder


HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parent
LIVE_SPEC = REPO / "pilot5-submission/pilot5-input/adamdata/adam-pilot-5.xlsx"
SPEC = HERE / "reference/adam-spec.xlsx"
REFERENCE = HERE / "reference/adam-define.xml"
TIMESTAMP = "2025-08-26T08:47:57+02:00"
NAMESPACES = {"o": builder.ODM, "d": builder.DEF}
LANG = "{http://www.w3.org/XML/1998/namespace}lang"


def normalized(element):
    attrs = tuple(sorted((k, v) for k, v in element.attrib.items() if k != LANG))
    text = re.sub(r"\s+", " ", element.text or "").strip()
    return (element.tag, attrs, text,
            tuple(normalized(child) for child in element))


class BuilderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = builder.read_workbook(SPEC)
        cls.generated = builder.build(copy.deepcopy(cls.spec), TIMESTAMP)
        cls.reference = ET.parse(REFERENCE).getroot()

    def test_reference_metadata(self):
        for tag in ("o:ItemGroupDef", "o:CodeList", "o:MethodDef", "d:CommentDef",
                    "d:WhereClauseDef", "d:ValueListDef"):
            with self.subTest(tag=tag):
                expected = {e.get("OID"): normalized(e) for e in self.reference.findall(".//" + tag, NAMESPACES)}
                actual = {e.get("OID"): normalized(e) for e in self.generated.findall(".//" + tag, NAMESPACES)}
                self.assertEqual(expected, actual)

    def test_reference_study_and_supplemental_documents(self):
        for path in (".//o:Study", ".//o:MetaDataVersion"):
            expected = self.reference.find(path, NAMESPACES)
            actual = self.generated.find(path, NAMESPACES)
            self.assertEqual(expected.attrib, actual.attrib)
        for path in (".//o:GlobalVariables", ".//d:SupplementalDoc", ".//o:MetaDataVersion/d:leaf"):
            self.assertEqual(normalized(self.reference.find(path, NAMESPACES)),
                             normalized(self.generated.find(path, NAMESPACES)))

    def test_item_metadata_preserves_workbook_differences(self):
        expected = {e.get("OID"): copy.deepcopy(e) for e in self.reference.findall(".//o:ItemDef", NAMESPACES)}
        actual = {e.get("OID"): e for e in self.generated.findall(".//o:ItemDef", NAMESPACES)}
        self.assertEqual(set(expected), set(actual))
        differing = set()
        for oid in expected:
            if normalized(expected[oid]) != normalized(actual[oid]):
                differing.add(oid)
                if oid in {"IT.ADADAS.BASE", "IT.ADADAS.CHG", "IT.ADADAS.PCHG"}:
                    self.assertEqual(expected[oid].get("DataType"), "integer")
                    self.assertEqual(actual[oid].get("DataType"), "float")
                    expected[oid].set("DataType", "float")
                elif oid == "IT.ADADAS.AVAL" or oid.startswith("IT.ADADAS.AVAL.ADADAS.PARAMCD.EQ."):
                    self.assertEqual(expected[oid].get("Length"), "16")
                    self.assertEqual(expected[oid].get("SignificantDigits"), "13")
                    self.assertEqual(actual[oid].get("Length"), "8")
                    self.assertIsNone(actual[oid].get("SignificantDigits"))
                    expected[oid].set("Length", "8")
                    del expected[oid].attrib["SignificantDigits"]
                self.assertEqual(normalized(expected[oid]), normalized(actual[oid]), oid)
        self.assertEqual(len(differing), 19)
        self.assertEqual(len(expected), 231)

    def test_output_references_resolve(self):
        root = self.generated
        definitions = {
            "ItemOID": {e.get("OID") for e in root.findall(".//o:ItemDef", NAMESPACES)},
            "MethodOID": {e.get("OID") for e in root.findall(".//o:MethodDef", NAMESPACES)},
            "CodeListOID": {e.get("OID") for e in root.findall(".//o:CodeList", NAMESPACES)},
            "ValueListOID": {e.get("OID") for e in root.findall(".//d:ValueListDef", NAMESPACES)},
            "WhereClauseOID": {e.get("OID") for e in root.findall(".//d:WhereClauseDef", NAMESPACES)},
            "CommentOID": {e.get("OID") for e in root.findall(".//d:CommentDef", NAMESPACES)},
            "leafID": {e.get("ID") for e in root.findall(".//d:leaf", NAMESPACES)},
            "ArchiveLocationID": {e.get("ID") for e in root.findall(".//d:leaf", NAMESPACES)},
        }
        for element in root.iter():
            for name, value in element.attrib.items():
                local = name.split("}")[-1]
                if local in definitions:
                    self.assertIn(value, definitions[local], (element.tag, name))

    def test_copied_sdtm_reference_is_define_1(self):
        root = ET.parse(HERE / "reference/sdtm-define.xml").getroot()
        self.assertEqual(root.get("ODMVersion"), "1.2")
        self.assertEqual(len(root.findall(".//{http://www.cdisc.org/ns/odm/v1.2}ItemGroupDef")), 22)

    def test_invalid_references_and_duplicate_orders_fail(self):
        for mutation, message in (
            (lambda s: s["Variables"][0].update(Codelist="MISSING"), "unknown Codelist"),
            (lambda s: s["Variables"][0].update(Method="MISSING"), "unknown Method"),
            (lambda s: s["Variables"][0].update(Comment="MISSING"), "unknown Comment"),
            (lambda s: s["Variables"][0].update(Order=s["Variables"][1]["Order"]), "duplicate variable order"),
            (lambda s: s["ValueLevel"][0].update({"Where Clause": "PARAMCD GT 4"}), "where clauses"),
            (lambda s: s["Datasets"][0].update({"Key Variables": "NOTHERE"}), "key variable"),
        ):
            with self.subTest(message=message):
                spec = copy.deepcopy(self.spec)
                mutation(spec)
                with self.assertRaisesRegex(builder.SpecError, message):
                    builder.build(spec, TIMESTAMP)

    def test_creation_datetime_requires_full_timestamp_and_timezone(self):
        for timestamp in ("2025-08-26", "2025-08-26T08:47:57", "2025-02-30T08:47:57Z"):
            with self.subTest(timestamp=timestamp), self.assertRaises(builder.SpecError):
                builder.build(copy.deepcopy(self.spec), timestamp)

    def test_current_workbook_builds(self):
        root = builder.build(builder.read_workbook(LIVE_SPEC), TIMESTAMP)
        self.assertTrue(root.findall(".//o:ItemGroupDef", NAMESPACES))

    def test_html_includes_value_level_definitions(self):
        html_output = builder.render_html(self.generated)
        self.assertIn("Value-level definitions", html_output)
        self.assertIn("AVAL", html_output)
        self.assertIn("ACITM01", html_output)

    def test_output_pair_is_restored_if_replacement_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            xml_output = directory / "define.xml"
            html_output = directory / "define.html"
            xml_output.write_text("old XML", encoding="utf-8")
            html_output.write_text("old HTML", encoding="utf-8")
            replace = builder.os.replace
            calls = 0

            def fail_second_replace(source, target):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise OSError("simulated replacement failure")
                replace(source, target)

            with patch.object(builder.os, "replace", fail_second_replace):
                with self.assertRaisesRegex(OSError, "simulated"):
                    builder.write_outputs(((xml_output, b"new XML"),
                                           (html_output, b"new HTML")))
            self.assertEqual(xml_output.read_text(encoding="utf-8"), "old XML")
            self.assertEqual(html_output.read_text(encoding="utf-8"), "old HTML")

    def test_rejects_unsupported_and_formula_cells(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.xlsx"
            for column, value, message in (("S", "some notes", "Developer Notes"),
                                           ("D", '="formula"', "formulas")):
                workbook = load_workbook(SPEC)
                workbook["Variables"][column + "2"] = value
                workbook.save(path)
                workbook.close()
                with self.subTest(message=message), self.assertRaisesRegex(builder.SpecError, message):
                    builder.read_workbook(path)

    def test_cli_with_updated_workbook_and_reproducible_output(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            workbook_path = directory / "spec.xlsx"
            out = directory / "define.xml"
            workbook = load_workbook(SPEC)
            datasets = workbook["Datasets"]
            datasets.append(["NEWDS", "New & updated dataset", "ADAM OTHER", "one record per subject", "NEWVAR", "No", "No"])
            variables = workbook["Variables"]
            variables.append([1, "NEWDS", "NEWVAR", "New variable", "text", 8, None, None, "No", None, "NEWCT", None, "Assigned"])
            terms = workbook["Codelists"]
            terms.append(["NEWCT", "New controlled terms", None, "text", 1, "A&B", None, "A & B"])
            workbook.save(workbook_path)
            workbook.close()
            command = [sys.executable, str(HERE / "define_builder.py"), "--spec", str(workbook_path),
                       "--output", str(out), "--creation-datetime", TIMESTAMP]
            subprocess.run(command, check=True, capture_output=True, text=True)
            first = out.read_bytes()
            html_out = directory / "define.html"
            first_html = html_out.read_bytes()
            subprocess.run(command, check=True, capture_output=True, text=True)
            self.assertEqual(first, out.read_bytes())
            self.assertEqual(first_html, html_out.read_bytes())
            root = ET.fromstring(first)
            group = root.find(".//o:ItemGroupDef[@Name='NEWDS']", NAMESPACES)
            self.assertEqual(group.find("o:Description/o:TranslatedText", NAMESPACES).text, "New & updated dataset")
            self.assertIsNotNone(root.find(".//o:ItemDef[@OID='IT.NEWDS.NEWVAR']/o:CodeListRef[@CodeListOID='CL.NEWCT']", NAMESPACES))
            self.assertIsNotNone(root.find(".//o:CodeList[@OID='CL.NEWCT']/o:CodeListItem[@CodedValue='A&B']", NAMESPACES))
            html_output = first_html.decode("utf-8")
            self.assertIn("NEWVAR", html_output)
            self.assertIn("New &amp; updated dataset", html_output)
            self.assertIn("A&amp;B", html_output)
            if os.environ.get("DEFINE_XML_SCHEMA"):
                from lxml import etree
                schema = etree.XMLSchema(etree.parse(os.environ["DEFINE_XML_SCHEMA"]))
                schema.assertValid(etree.parse(str(out)))

    def test_cli_failure_does_not_replace_output(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            workbook_path = directory / "bad.xlsx"
            out = directory / "define.xml"
            workbook = load_workbook(SPEC)
            workbook["Variables"]["K2"] = "MISSING"
            workbook.save(workbook_path)
            workbook.close()
            out.write_text("unchanged", encoding="utf-8")
            html_out = directory / "define.html"
            html_out.write_text("unchanged HTML", encoding="utf-8")
            result = subprocess.run([sys.executable, str(HERE / "define_builder.py"), "--spec", str(workbook_path),
                                     "--output", str(out)], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unknown Codelist", result.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), "unchanged")
            self.assertEqual(html_out.read_text(encoding="utf-8"), "unchanged HTML")

    @unittest.skipUnless(os.environ.get("DEFINE_XML_SCHEMA"), "set DEFINE_XML_SCHEMA to run CDISC XSD validation")
    def test_schema(self):
        from lxml import etree
        schema = etree.XMLSchema(etree.parse(os.environ["DEFINE_XML_SCHEMA"]))
        current = builder.build(builder.read_workbook(LIVE_SPEC), TIMESTAMP)
        for root in (self.generated, self.reference, current):
            schema.assertValid(etree.fromstring(ET.tostring(root)))


if __name__ == "__main__":
    unittest.main()
