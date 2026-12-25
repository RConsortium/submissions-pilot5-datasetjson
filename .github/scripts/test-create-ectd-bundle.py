import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().with_name("create-ectd-bundle.sh")
SDTM_SOURCE = Path("pilot5-submission/pilot5-input/sdtmdata/datasetjson")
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
            (SDTM_SOURCE, ("define.xml", "define-v1-updated-html.xsl", "dm.json")),
            (ADAM_SOURCE, ("define.xml", "define2-0-0.xsl", "adsl.json")),
        ):
            (self.root / directory).mkdir(parents=True)
            for name in files:
                (self.root / directory / name).write_text(f"{directory}/{name}")

    def run_bundle(self):
        return subprocess.run(
            ["bash", str(SCRIPT)], cwd=self.root, capture_output=True, text=True
        )

    def test_copies_define_xml_stylesheets_and_datasets(self):
        result = self.run_bundle()
        self.assertEqual(result.returncode, 0, result.stderr)
        for source, destination, files in (
            (SDTM_SOURCE, SDTM_DEST, ("define.xml", "define-v1-updated-html.xsl", "dm.json")),
            (ADAM_SOURCE, ADAM_DEST, ("define.xml", "define2-0-0.xsl", "adsl.json")),
        ):
            for name in files:
                with self.subTest(file=name, source=source):
                    self.assertEqual(
                        (self.root / source / name).read_bytes(),
                        (self.root / destination / name).read_bytes(),
                    )

    def test_missing_define_file_fails(self):
        (self.root / ADAM_SOURCE / "define.xml").unlink()
        result = self.run_bundle()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("define.xml", result.stderr)


if __name__ == "__main__":
    unittest.main()
