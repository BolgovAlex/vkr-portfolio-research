"""Авторские проверки этапов отчета и парного разбора TEST"""

from copy import deepcopy
from fractions import Fraction as Q
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r200 import feed
from r200.results.astra import api


class PanelTest(unittest.TestCase):
    def test_plan_and_sales_without_future(self):
        reader = feed.previous._doc

        def early(key):
            self.assertIn(key, ("plan", "sales"))
            return reader(key)

        with patch.object(feed.previous, "_doc", early), patch.object(
            feed, "read", side_effect=AssertionError("поздний вход")
        ):
            s = feed.sample("B", None, "plan")
            view: dict = feed.frame(s)
            original = deepcopy((s, view))
            plan = api.panel(s, view)
            self.assertEqual((s, view), original)
            f = plan["facts"]
            self.assertNotIn("protected", f)
            self.assertNotIn("confirmed", f)
            self.assertEqual(f["negative"], ["TEST_F", "TEST_G"])
            self.assertEqual(f["negative_value"], 173_500_000)
            self.assertEqual(f["boundary"]["first_out"], "TEST_D")
            self.assertEqual(Q(f["boundary"]["gap_bp"]),
                             Q(f["score_bp"]["TEST_G"]) - Q(f["score_bp"]["TEST_D"]))
            self.assertEqual([row[0] for row in plan["rows"][:8]], f["selected"])
            self.assertEqual(len(plan["rows"]), len(view["selection"]["methods"]["B"]["rows"]))
            s = feed.sample("B", "full", "sales")
            assert s is not None
            view = feed.frame(s)
            s["decision_id"] = "TEST"
            p = api.panel(s, view)
            self.assertNotIn("confirmed", p["facts"])
            self.assertNotIn("Куплено, шт.", p["columns"])
            self.assertEqual(p["facts"]["removed"], dict.fromkeys(
                ("TEST_C", "TEST_E", "TEST_G", "TEST_H"), 1
            ))

    def test_no_protected_ticket(self):
        s = feed.sample("H", "half", "sales")
        view = feed.frame(s)
        p = api.panel(s, view)
        self.assertEqual(p["status"], "PASS")
        self.assertEqual(p["facts"]["protection"], "STOP")
        self.assertIsNone(p["facts"]["protected"])
        self.assertIsNone(p["facts"]["removed"])
        self.assertIn("Лимиты нарушены", p["note"])
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            api.panel(s, dict(view, protection=None))
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.panel(s, dict(view, phase="plan"))

    def test_zero_target_and_no_ninth(self):
        # Только проверка отображения крайних значений, без расчета нового решения
        s = feed.sample("M", None, "plan")
        view: dict = feed.frame(s)
        f = api.panel(s, view)["facts"]
        self.assertEqual(f["ranking"], "H")
        f["zero_target"] = [f["selected"][-1]]
        self.assertIn(f["selected"][-1], api._explain(f)[1])
        self.assertNotEqual(api._number("-1/10000000", True), "0")
        edge = view["selection"]["methods"]["M"]["boundary"]
        edge.update(first_out=None, gap_bp=None)
        metrics = dict(api.panel(s, view)["metrics"])
        self.assertEqual(metrics["Разрыв оценок, б.п."], "Нет пары")

    def test_confirmation_is_distinct(self):
        s = feed.sample("B", "full", "buys")
        assert s is not None
        v = feed.frame(s)
        p = api.panel(s, v)
        row = next(row for row in p["rows"] if row[0] == "TEST_C")
        self.assertEqual(row[-3:], ["33", "32", "33"])
        self.assertNotIn("closing", json.dumps(p))
        del s["buys"]["buys"]["TEST_C"]
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            api.panel(s, v)

    def test_pairs_by_score(self):
        report = api.study()
        self.assertEqual(len(report["cases"]), 36)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        pairs = report["comparison"]
        for m in ("B", "H"):
            total = pairs[m]["total"]
            self.assertEqual(total["removed_mark"], 69 * feed.USD)
            self.assertEqual(total["price_delta"], 1_650_000)
            self.assertEqual(total["net_delta"], 1_720_715)
            self.assertEqual(pairs[m]["unchanged"]["net_delta"], 0)
            self.assertEqual(pairs[m]["rows"]["TEST_C"]["net_delta"], -49_100)
        self.assertEqual(pairs["B"]["by_sign"]["positive"]["net_delta"], 865_778)
        self.assertEqual(pairs["B"]["by_sign"]["negative"]["net_delta"], 854_937)
        self.assertEqual(pairs["H"]["by_sign"]["negative"]["count"], 0)
        self.assertEqual(pairs["M"]["changed"]["count"], 0)
        self.assertEqual(pairs["M"]["total"]["net_delta"], 0)


if __name__ == "__main__":
    unittest.main()
