import unittest
from datetime import date
from pathlib import Path
import tempfile
import digest
import business

class BusinessTests(unittest.TestCase):
    def setUp(self):
        self.rows=digest.load_csv(digest.ROOT/"data/sales.csv")
    def test_sku_thresholds_override_default(self):
        limits={"MUG-02":business.Thresholds(stock_days=2)}
        report=digest.analyze(self.rows, thresholds=limits)
        self.assertNotIn("MUG-02",[a["sku"] for a in report["alerts"]])
        self.assertIn("TOWEL-03",[a["sku"] for a in report["alerts"]])
    def test_invalid_thresholds_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"thresholds.csv"
            p.write_text("sku,ad_share_limit,stock_days_limit,drop_percent,min_base_orders\nX,nan,7,30,5\n")
            with self.assertRaises(ValueError):business.load_thresholds(p)
    def test_margin_with_known_costs(self):
        costs={(date(2026,12,27),"CANDLE-06"):business.Costs(3600,720,600,100)}
        report=digest.analyze(self.rows,economics=costs)
        a=next(a for a in report["alerts"] if a["sku"]=="CANDLE-06")
        self.assertEqual(a["contribution"],-520)
        self.assertIn("negative_contribution",a["signals"])
        self.assertIsNone(report["total_contribution"])
        self.assertEqual(report["economics_covered"],1)
    def test_missing_costs_are_unknown(self):
        report=digest.analyze(self.rows)
        self.assertIsNone(report["total_contribution"])
        self.assertEqual(report["economics_covered"],0)
        self.assertNotIn("negative_contribution",{s for a in report["alerts"] for s in a["signals"]})
    def test_signal_history(self):
        result=digest.history(self.rows)
        self.assertTrue(result["available"])
        all_current={(a["sku"],s) for a in digest.analyze(self.rows)["alerts"] for s in a["signals"]}
        now={(a["sku"],a["signal"]) for a in result["new"]+result["ongoing"]}
        self.assertEqual(now,all_current)
        self.assertIn(("CANDLE-06","ad_high"),{(a["sku"],a["signal"]) for a in result["new"]})
    def test_demo_has_cleared_ad_signal(self):
        names=digest.load_product_names(digest.ROOT/"data/products.csv")
        limits=business.load_thresholds(digest.ROOT/"data/thresholds.csv")
        h=digest.history(self.rows,names,thresholds=limits)
        self.assertIn({"sku":"LAMP-01","signal":"ad_high","name":"Настольная лампа"},h["cleared"])
    def test_missing_current_economics_does_not_clear_risk(self):
        costs={(date(2026,12,26),"CANDLE-06"):business.Costs(6000,720,600,100)}
        h=digest.history(self.rows,economics=costs)
        expected={"sku":"CANDLE-06","signal":"negative_contribution"}
        self.assertNotIn(expected,h["cleared"])
        self.assertIn(expected,h["not_comparable"])
    def test_two_days_no_false_history(self):
        result=digest.history([r for r in self.rows if r.date>date(2026,12,25)])
        self.assertFalse(result["available"])
    def test_freshness_and_missing_catalog(self):
        q=business.data_quality(self.rows,as_of=date(2026,12,29),expected_skus={"UNKNOWN","MUG-02"})
        self.assertTrue(q["stale"])
        self.assertIn("UNKNOWN",q["missing_skus"])
        self.assertEqual(q["age_days"],2)
    def test_incomplete_today_rejected(self):
        with self.assertRaisesRegex(ValueError,"заверш"):
            business.data_quality(self.rows,as_of=date(2026,12,27))
    def test_default_demo_costs_all_covered(self):
        costs=business.load_economics(digest.ROOT/"data/economics.csv")
        self.assertEqual(len(costs),36)
        report=digest.analyze(self.rows,economics=costs)
        self.assertEqual(report["economics_covered"],12)
        self.assertIsInstance(report["total_contribution"],int)
        self.assertIn("Маржинальный результат",digest.render(report,report["alerts"]))
if __name__=="__main__":unittest.main()