import csv
import json
import tempfile
import subprocess
import sys
import os
import unittest
from pathlib import Path
from unittest.mock import patch
import digest

DATA = Path(__file__).resolve().parents[1] / "data" / "sales.csv"

class DigestTests(unittest.TestCase):
    def setUp(self):
        self.rows = digest.load_csv(DATA)
        self.report = digest.analyze(self.rows)
        self.by_sku = {a["sku"]:a for a in self.report["alerts"]}

    def test_dataset(self):
        self.assertEqual(len(self.rows),36)
        self.assertEqual(self.report["total_skus"],12)

    def test_stock(self):
        a=self.by_sku["MUG-02"]
        self.assertIn("stock",a["signals"])
        self.assertAlmostEqual(a["days_left"],2.5)
        self.assertEqual(a["severity"],1)

    def test_zero_stock(self):
        self.assertEqual(self.by_sku["TOWEL-03"]["severity"],0)
        self.assertEqual(self.by_sku["TOWEL-03"]["days_left"],0)

    def test_sales_drop(self):
        a=self.by_sku["BOX-04"]
        self.assertIn("sales_drop",a["signals"])
        self.assertAlmostEqual(a["orders_delta_pct"],-60)

    def test_ad_spend_without_revenue(self):
        a=self.by_sku["VASE-05"]
        self.assertIn("ad_no_sales",a["signals"])
        self.assertIsNone(a["ad_share_pct"])

    def test_high_ads(self):
        a=self.by_sku["CANDLE-06"]
        self.assertIn("ad_high",a["signals"])
        self.assertAlmostEqual(a["ad_share_pct"],25)

    def test_healthy_sku(self):
        self.assertNotIn("LAMP-01",self.by_sku)

    def test_low_volume_noise(self):
        self.assertNotIn("HOOK-12",self.by_sku)

    def test_no_current_data_is_not_zero(self):
        with self.assertRaisesRegex(ValueError,"неполные"):
            digest.analyze([r for r in self.rows if not (r.sku=="LAMP-01" and r.date.isoformat()=="2026-12-27")])

    def test_duplicate_row(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"duplicate.csv"
            content=DATA.read_text()
            p.write_text(content + content.splitlines()[1]+"\n")
            with self.assertRaisesRegex(ValueError,"дубликат"):digest.load_csv(p)

    def test_negative_number(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"negative.csv"
            p.write_text("date,sku,orders,revenue,ad_spend,stock\n2026-12-25,A,-1,50,5,4\n")
            with self.assertRaises(ValueError):digest.load_csv(p)

    def test_model_cannot_invent_missing_or_duplicate_sku(self):
        order=[a["sku"] for a in self.report["alerts"]]
        for invalid in [order[:-1],order+[order[0]],order[:-1]+["FAKE"]]:
            with self.assertRaises(ValueError):digest.validate_order({"order":invalid}, self.report["alerts"])

    def test_model_cannot_demote_critical(self):
        order=[a["sku"] for a in self.report["alerts"]]
        with self.assertRaises(ValueError):digest.validate_order({"order":list(reversed(order))},self.report["alerts"])

    def test_model_cannot_inject_text(self):
        order=[a["sku"] for a in self.report["alerts"]]
        with self.assertRaises(ValueError):digest.validate_order({"order":order,"message":"invented sales"},self.report["alerts"])

    def test_model_valid_order(self):
        order=[a["sku"] for a in self.report["alerts"]]
        self.assertEqual(digest.validate_order({"order":order},self.report["alerts"]),order)

    def test_model_failure_keeps_all_alerts(self):
        with patch("digest.post_json", side_effect=TimeoutError):
            ordered,mode=digest.rank(self.report["alerts"],"local-model")
        self.assertEqual(ordered,self.report["alerts"])
        self.assertEqual(mode,"fallback")

    def test_model_valid_response_enters_ai_mode(self):
        order=[a["sku"] for a in self.report["alerts"]]
        order[-2],order[-1]=order[-1],order[-2]
        with patch("digest.post_json", return_value={"response":json.dumps({"order":order})}):
            ordered,mode=digest.rank(self.report["alerts"],"local-model")
        self.assertEqual(mode,"ai")
        self.assertEqual([a["sku"] for a in ordered],order)
        self.assertEqual(self.by_sku["CANDLE-06"]["ad_share_pct"],25)

    def test_model_bad_response_fallback(self):
        with patch("digest.post_json", return_value={"response":'{"order":["UNKNOWN"]}'}):
            ordered,mode=digest.rank(self.report["alerts"],"local-model")
        self.assertEqual(mode,"fallback")
        self.assertEqual(ordered,self.report["alerts"])

    def test_cli_preview_writes_both_files(self):
        with tempfile.TemporaryDirectory() as d:
            result=subprocess.run([sys.executable,str(DATA.parents[1]/"digest.py"),"--output",d],capture_output=True,text=True,encoding="utf-8")
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn("Предпросмотр",result.stdout)
            self.assertEqual(json.loads((Path(d)/"report.json").read_text(encoding="utf-8"))["total_orders"],147)
            self.assertIn("TOWEL-03",(Path(d)/"digest.txt").read_text(encoding="utf-8"))

    def test_cli_explicit_send_without_credentials_fails(self):
        env={k:v for k,v in os.environ.items() if k not in ("TELEGRAM_BOT_TOKEN","TELEGRAM_CHAT_ID")}
        with tempfile.TemporaryDirectory() as d:
            result=subprocess.run([sys.executable,str(DATA.parents[1]/"digest.py"),"--output",d,"--send"],env=env,capture_output=True,text=True,encoding="utf-8")
            self.assertEqual(result.returncode,1)
            self.assertIn("Ошибка",result.stderr)
            self.assertNotIn("Telegram подтвердил",result.stdout)

    def test_telegram_payload(self):
        msg=digest.render(self.report,self.report["alerts"])
        self.assertLessEqual(len(msg),4096)
        self.assertIn("TOWEL-03",msg)
        self.assertIn("марж",msg)
        with patch("digest.post_json",return_value={"ok":True,"result":{"message_id":123}}) as req:
            self.assertEqual(digest.send_telegram("123:abc","456",msg),123)
            args=req.call_args.args
            self.assertTrue(args[0].endswith("/sendMessage"))
            self.assertEqual(args[1]["text"],msg)
            self.assertEqual(args[1]["chat_id"],"456")

    def test_telegram_api_rejection(self):
        with patch("digest.post_json",return_value={"ok":False}):
            with self.assertRaises(RuntimeError):digest.send_telegram("123:abc","456","test")

if __name__=="__main__":unittest.main()
