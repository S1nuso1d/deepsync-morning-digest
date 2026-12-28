import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import digest

class VisualDigestTests(unittest.TestCase):
    def setUp(self):
        self.report=digest.analyze(digest.load_csv(digest.ROOT/"data/sales.csv"))

    def test_previous_day_totals(self):
        self.assertEqual(self.report["previous_day"],{"date":"2026-12-26","revenue":138890,"orders":169,"ads":8180})

    def test_visual_report_has_clear_priorities_and_trends(self):
        msg=digest.render(self.report,self.report["alerts"])
        self.assertIn("118 980 ₽",msg)
        self.assertIn("−14,3%",msg)
        self.assertIn("1 критично",msg)
        self.assertIn("2 срочно",msg)
        self.assertIn("2 проверить",msg)
        self.assertIn("0 шт.",msg)
        self.assertIn("Что сделать:",msg)
        self.assertLess(msg.index("TOWEL-03"),msg.index("CANDLE-06"))

    def test_html_report_is_escaped_and_bold(self):
        report=dict(self.report)
        alert=dict(report["alerts"][0],sku="<a>&")
        msg=digest.render(report,[alert],html=True)
        self.assertIn("<b>",msg)
        self.assertIn("&lt;a&gt;&amp;",msg)
        self.assertNotIn("<a>",msg)
        self.assertNotIn("<br>",msg) # unsupported by Telegram

    def test_html_transport_is_explicit(self):
        msg=digest.render(self.report,self.report["alerts"],html=True)
        with patch("digest.post_json",return_value={"ok":True,"result":{"message_id":123}}) as req:
            self.assertEqual(digest.send_telegram("123:abc","456",msg,html=True),123)
            self.assertEqual(req.call_args.args[1]["parse_mode"],"HTML")

    def test_html_file_written(self):
        with tempfile.TemporaryDirectory() as d:
            p=subprocess.run([sys.executable,str(digest.ROOT/"digest.py"),"--output",d],capture_output=True,encoding="utf-8")
            self.assertEqual(p.returncode,0,p.stderr)
            html=(Path(d)/"digest.html").read_text(encoding="utf-8")
            self.assertIn("<b>Утренняя сводка</b>",html)
            self.assertNotIn("<b>",(Path(d)/"digest.txt").read_text(encoding="utf-8"))

    def test_no_sales_baseline_no_invented_delta(self):
        report=dict(self.report)
        report["previous_day"]={"date":"2026-12-26","revenue":0,"orders":0,"ads":0}
        msg=digest.render(report,[])
        self.assertIn("нет базы",msg)
        self.assertIn("проблем нет",msg)
        self.assertNotIn("inf",msg)
        self.assertNotIn("nan",msg)

if __name__=="__main__":
    unittest.main()
