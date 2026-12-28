import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import digest

class RussianProductNamesTests(unittest.TestCase):
    def test_default_report_uses_russian_names_and_keeps_sku_in_json(self):
        with tempfile.TemporaryDirectory() as d:
            result = subprocess.run([sys.executable, "-B", str(digest.ROOT/"digest.py"), "--output", d], capture_output=True, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stderr)
            text=(Path(d)/"digest.txt").read_text(encoding="utf-8")
            self.assertIn("Утренняя сводка", text)
            self.assertIn("Полотенце", text)
            self.assertIn("Декоративная ваза", text)
            self.assertIn("Полотенце (TOWEL-03)", text)
            report=json.loads((Path(d)/"report.json").read_text(encoding="utf-8"))
            self.assertIn("TOWEL-03", [item["sku"] for item in report["alerts"]])
            self.assertIn("Полотенце", [item["name"] for item in report["alerts"]])

    def test_names_are_validated(self):
        names=digest.load_product_names(digest.ROOT/"data/products.csv")
        self.assertEqual(len(names),12)
        self.assertEqual(names["MUG-02"],"Кружка")
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"names.csv"
            p.write_text("sku,name\nMUG-02,Кружка\nMUG-02,Дубль\n",encoding="utf-8")
            with self.assertRaises(ValueError):digest.load_product_names(p)

    def test_custom_source_without_catalog_keeps_source_id(self):
        rows=digest.load_csv(digest.ROOT/"data/sales.csv")
        report=digest.analyze(rows)
        text=digest.render(report,report["alerts"])
        self.assertIn("TOWEL-03",text)
        self.assertNotIn("Полотенце",text)

if __name__=="__main__":unittest.main()