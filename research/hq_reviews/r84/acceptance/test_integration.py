"""Две найденные при приемке границы сборки R84"""

import csv
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import joint
from balance import funded


class JointTests(unittest.TestCase):
    def test_interrupted_account(self):
        original = joint.inputs

        def without_price(year):
            case, grid = original(year)
            if year == "2019":
                del case["sessions"]["2019-01-03"]["prices_cents"]["CUSIP.ZZ0000001"]
            return case, grid

        with tempfile.TemporaryDirectory() as work, patch.object(joint, "inputs", without_price):
            out = Path(work) / "results"
            joint.assemble(out)
            reports = {
                key: json.loads((out / "2019" / (key + ".json")).read_bytes())
                for key in ("H", "B", "M", "comparison")
            }
            for name in "HM":
                p = reports[name]
                self.assertEqual(
                    (p["status"], p["stop_date"], p["stop_op"], len(p["days"])),
                    ("UNKNOWN", "2019-01-03", "close", 1),
                )
                self.assertIn("CUSIP.ZZ0000001", str(p["issues"]))
            self.assertEqual((reports["B"]["status"], len(reports["B"]["days"])), ("OK", 252))
            result = reports["comparison"]
            self.assertEqual(
                (result["status"], result["last_date"], result["transitions"]), ("OK", "2019-01-02", 1)
            )
            self.assertEqual(len(result["pairs"]), 3)
            with (out / "books.csv").open() as f:
                self.assertEqual(
                    [(r["year"], r["model"]) for r in csv.DictReader(f)], [("2021", m) for m in "HBM"]
                )

    def test_no_trade_with_payment_at_signal(self):
        case, grid = joint.inputs("2019")
        base = joint.driver.drive(dict(case, through="2019-02-01"), grid, "H", joint.dispatch)
        self.assertEqual(base["status"], "OK")
        for diff in (0, 1):
            # Проверка интерфейса на границе резерва, не реконструкция истории возникновения права
            path = deepcopy(base)
            prev, last = path["days"][-2:]
            account = prev["day"]["account"]
            reserve = last["reserve_micro"]
            cash = account["cash_micro"]
            posted = cash - reserve + diff
            self.assertEqual((cash, reserve), (60_028_012_000, 21_111_331_500))
            account["paid_at_close"] = [
                {
                    "security_id": "CUSIP.ZZ0000001",
                    "origin": "2019-01-30",
                    "planned": "2019-01-31",
                    "amount_micro": posted,
                }
            ]
            qty = {r["security_id"]: r["change"] for r in last["orders"]}
            sent, required = funded(qty, cash, posted)
            self.assertEqual((sent, required) == (qty, reserve), diff == 0)
            outcome = joint.dispatch(
                {
                    "op": "day",
                    "synthetic": True,
                    "year": "2019",
                    "model": "H",
                    "signal": last["signal"],
                    "date": last["date"],
                    "calendar": grid,
                    "account": account,
                    "orders": last["orders"],
                    "reserve_micro": reserve,
                    "actions": last["actions"],
                    "close": last["close"],
                }
            )
            expected = "STOP" if diff else "OK"
            self.assertEqual(outcome["status"], expected, str(outcome.get("issues")))
            check = joint.execution.summarize(path)
            self.assertEqual(check["status"], expected, str(check.get("issues")))
