import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree


SCRIPT = Path(__file__).resolve().with_name("create-ectd-bundle.sh")
SDTM_SOURCE = Path("pilot5-submission/pilot5-input/sdtmdata/datasetjson")
ORIGINAL_SDTM_SOURCE = Path("original-sdtmdata")
ADAM_SOURCE = Path("pilot5-submission/pilot5-output/pilot5-datasetjson")
BUNDLE = Path("submissions-pilot5-datasetjson-to-fda/m5/datasets/rconsortiumpilot5")
SDTM_DEST = BUNDLE / "tabulations/sdtm"
ADAM_DEST = BUNDLE / "analysis/adam/datasets"


class BundleTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        for directory, files in (
            (SDTM_SOURCE, ("define.xml", "define-v1-updated-html.xsl", "dm.json", "ts.json")),
            (ORIGINAL_SDTM_SOURCE, ("blankcrf.pdf",)),
            (ADAM_SOURCE, ("define.xml", "define2-0-0.xsl", "adsl.json")),
        ):
            (self.root / directory).mkdir(parents=True)
            for name in files:
                (self.root / directory / name).write_text(f"{directory}/{name}")
        for name in ("define.xml", "ts.json"):
            (self.root / SDTM_SOURCE / name).write_bytes(
                (SCRIPT.parents[2] / SDTM_SOURCE / name).read_bytes()
            )

    def run_bundle(self):
        return subprocess.run(
            ["bash", str(SCRIPT)], cwd=self.root, capture_output=True, text=True
        )

    def test_copies_define_xml_stylesheets_and_datasets(self):
        result = self.run_bundle()
        self.assertEqual(result.returncode, 0, result.stderr)
        for source, destination, files in (
            (SDTM_SOURCE, SDTM_DEST, ("define.xml", "define-v1-updated-html.xsl", "dm.json", "ts.json")),
            (ORIGINAL_SDTM_SOURCE, SDTM_DEST, ("blankcrf.pdf",)),
            (ADAM_SOURCE, ADAM_DEST, ("define.xml", "define2-0-0.xsl", "adsl.json")),
        ):
            for name in files:
                with self.subTest(file=name, source=source):
                    self.assertEqual(
                        (self.root / source / name).read_bytes(),
                        (self.root / destination / name).read_bytes(),
                    )

    def test_sdtm_define_linked_files_exist(self):
        result = self.run_bundle()
        self.assertEqual(result.returncode, 0, result.stderr)
        root = ElementTree.parse(self.root / SDTM_DEST / "define.xml").getroot()
        href = "{http://www.w3.org/1999/xlink}href"
        leaves = {
            leaf.get("ID"): leaf.get(href)
            for leaf in root.iter("{http://www.cdisc.org/ns/def/v1.0}leaf")
            if leaf.get("ID") in ("blankcrf", "Location.TS")
        }
        self.assertEqual(leaves, {"blankcrf": "blankcrf.pdf", "Location.TS": "ts.json"})
        for target in leaves.values():
            with self.subTest(target=target):
                self.assertTrue((self.root / SDTM_DEST / target).is_file())

    def test_missing_sdtm_linked_file_fails(self):
        for directory, name in ((ORIGINAL_SDTM_SOURCE, "blankcrf.pdf"), (SDTM_SOURCE, "ts.json")):
            with self.subTest(file=name):
                source = self.root / directory / name
                contents = source.read_bytes()
                source.unlink()
                result = self.run_bundle()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(name, result.stderr)
                source.write_bytes(contents)

    def test_trial_summary_json_replaces_old_xpt(self):
        destination = self.root / SDTM_DEST
        destination.mkdir(parents=True)
        (destination / "ts.xpt").write_text("old dataset")
        result = self.run_bundle()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((destination / "ts.xpt").exists())
        dataset = json.loads((destination / "ts.json").read_text(encoding="utf-8"))
        self.assertEqual(dataset["itemGroupOID"], "TS")
        self.assertEqual(dataset["records"], 33)
        self.assertEqual(len(dataset["rows"]), dataset["records"])
        self.assertEqual(
            [column["name"] for column in dataset["columns"]],
            ["STUDYID", "DOMAIN", "TSSEQ", "TSPARMCD", "TSPARM", "TSVAL"],
        )
        self.assertIn("Alzheimer’s", dataset["rows"][8][5])

    def test_missing_define_file_fails(self):
        (self.root / ADAM_SOURCE / "define.xml").unlink()
        result = self.run_bundle()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("define.xml", result.stderr)


if __name__ == "__main__":
    unittest.main()
