import csv
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r58.results.sol_1.adapter import Refusal, check_markowitz_face, process


DATE = "2020-03-31"
NEXT = "2020-04-01"
ACTIVE = tuple(f"A{i:02}" for i in range(16))
EXIT = "X"
OUT = HERE / "output"


def example_request(cash=0, stock=None, book="M") -> dict[str, Any]:
    stock = {} if stock is None else stock
    prices = {**dict.fromkeys(ACTIVE, 1_000), "A00": 2_001, "A01": 3_333, EXIT: 2_123}
    universe = [dict(signal=DATE, security_id=sid, active="1" if sid in ACTIVE else "0",
                     ordinal=str(ACTIVE.index(sid) + 1) if sid in ACTIVE else "") for sid in prices]
    marks = [dict(**row, signal_at_utc=DATE + "T23:00:00+00:00", next_session=NEXT, source_next_session=NEXT,
                  admission="CONDITIONAL", nominal_mark_admitted="1", mark_status="conditional_nominal_close",
                  mark_usd=f"{prices[row['security_id']] // 100}.{prices[row['security_id']] % 100:02}") for row in universe]
    account = dict(model=book, date=DATE, cash_micro=cash, unsettled=[], rights=[], stock=stock,
                   marks_cents={sid: prices[sid] for sid in stock}, nav_micro=cash + sum(
                       shares * prices[sid] * 10_000 for sid, shares in stock.items()))
    return dict(model=book, op="prepare", date=DATE, account=account, universe=universe, marks=marks)


def as_packet(request, buys=None):
    targets: dict[str, dict[str, Any]] = {
        sid: dict(shares=request["account"]["stock"].get(sid, 0), rule="CELL") for sid in ACTIVE
    }
    if EXIT in request["account"]["stock"]:
        targets[EXIT] = dict(shares=0, rule="CELL")
    for sid, goal in (buys or {}).items():
        targets[sid] = dict(shares=goal, rule="CELL")
    return {**request, "op": "packet", "targets": targets}


class PrepareTests(unittest.TestCase):
    def test_decision_is_pure_and_order_independent(self):
        req = example_request(1_000_000, {"A01": 8, EXIT: 5}, book="H")
        snapshot = deepcopy(req)
        with patch("builtins.open", side_effect=AssertionError("чтение в адаптере")):
            baseline = process(req)
        self.assertEqual(req, snapshot)
        self.assertEqual(baseline["status"], "OK")
        self.assertEqual(process({**req, "marks": req["marks"][::-1], "universe": req["universe"][::-1]}), baseline)
        self.assertEqual(len(baseline["holdings"]), 17)
        self.assertEqual(baseline["quotes"][-1]["active"], "0")
        self.assertEqual(baseline["quotes"][-1]["next_session"], NEXT)

    def test_missing_quote_flat_held_and_active(self):
        flat = example_request(1_000_000)
        held = example_request(1_000_000, {EXIT: 1})
        for req in (flat, held):
            req["marks"] = [row for row in req["marks"] if row["security_id"] != EXIT]
        result = process(flat)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["diagnostics"][0]["key"], f"M/{DATE}/{EXIT}")
        result = process(held)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["issues"][0]["key"], f"M/{DATE}/{EXIT}")
        flat["marks"] = flat["marks"][1:]
        result = process(flat)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["issues"][0]["key"], f"M/{DATE}/A00")

    def test_bad_price_or_key_stops(self):
        for field, wrong in (("signal", NEXT), ("mark_usd", "20.011"), ("mark_usd", "20.02"), ("ordinal", "9")):
            with self.subTest(field=field, wrong=wrong):
                req = example_request(100, {"A00": 1})
                req["marks"][0][field] = wrong
                self.assertEqual(process(req)["status"], "STOP")
        req = example_request(100)
        req["marks"].append(req["marks"][0].copy())
        self.assertEqual(process(req)["status"], "STOP")

    def test_fundamental_account_inconsistencies_stop(self):
        for field, wrong in (("date", NEXT), ("cash_micro", True), ("nav_micro", 3), ("marks_cents", {})):
            with self.subTest(field=field):
                req = example_request(100, {"A00": 2})
                req["account"][field] = wrong
                self.assertEqual(process(req)["status"], "STOP")

    def test_geometric_face_checks_fee_caps_and_direction(self):
        active = ("A",)
        current = {"A": Fraction(0), "X": Fraction(1, 3)}
        weight = (1 - Fraction(3, 10_000) * current["X"]) / (10 + Fraction(3, 10_000))
        target = {"A": weight, "X": Fraction(0)}
        capital = check_markowitz_face(active, current, target, {"A": "top_buy"}, False)
        self.assertEqual(capital / 10, weight)
        for label, risky in (("buy", False), ("top_sell", False), ("top_buy", True)):
            with self.assertRaises(Refusal):
                check_markowitz_face(active, current, target, {"A": label}, risky)


class PacketTests(unittest.TestCase):
    def test_nil_packet_and_active_sales(self):
        req = as_packet(example_request(stock={"A00": 4}))
        req["targets"]["A00"]["rule"] = "HOLD"
        result = process(req)
        self.assertEqual((result["status"], result["orders"], result["reserve_micro"]), ("OK", [], 0))
        req["targets"]["A00"] = {"shares": 1, "rule": "CELL"}
        orders = process(req)["orders"]
        self.assertEqual(orders, [dict(security_id="A00", held=4, change=-3, limit_cents=1901, required_exit=False)])

    def test_no_netting_cash_cutoff_and_exact_limit_rounding(self):
        total = (5 * 2101 + 4 * 3499) * 10_003
        edge = (total + 1) // 2
        for cash, second in ((0, 0), (edge - 1, 1), (edge, 2), (total, 4)):
            with self.subTest(cash=cash):
                req = example_request(cash, {EXIT: 100})
                a = req["account"]
                a["rights"] = [dict(security_id="Y", origin="2020-03-10", planned=NEXT, amount_micro=333_000_000)]
                a["unsettled"] = [dict(security_id="Z", origin="2020-03-27", release=NEXT, amount_micro=444_000_000)]
                a["nav_micro"] += 777_000_000
                result = process(as_packet(req, {"A00": 5, "A01": 4}))
                self.assertEqual(result["status"], "OK")
                orders = {r["security_id"]: r for r in result["orders"]}
                first = 5 if cash == total else 2 if cash else 0
                self.assertEqual(orders[EXIT], dict(security_id=EXIT, held=100, change=-100,
                                                    limit_cents=2017, required_exit=True))
                for sid, sent, limit in (("A00", first, 2101), ("A01", second, 3499)):
                    if sent:
                        self.assertEqual((orders[sid]["change"], orders[sid]["limit_cents"]), (sent, limit))
                    else:
                        self.assertNotIn(sid, orders)
                self.assertEqual(result["reserve_micro"], (first * 2101 + second * 3499) * 10_003)

    def test_absence_unknown_and_contradictory_targets(self):
        baseline = as_packet(example_request(900, {EXIT: 2}))
        for field, value, status in (
            ("A01", None, "UNKNOWN"), ("A00", {"rule": "UNKNOWN"}, "UNKNOWN"),
            ("A01", {"shares": 0, "rule": "HOLD"}, "STOP"),
            (EXIT, {"shares": 1, "rule": "CELL"}, "STOP"), ("EXTRA", {"shares": 0, "rule": "CELL"}, "STOP"),
        ):
            with self.subTest(field=field, value=value):
                request = deepcopy(baseline)
                if value is None:
                    del request["targets"][field]
                else:
                    request["targets"][field] = value
                response = process(request)
                self.assertEqual(response["status"], status)
                self.assertNotIn("orders", response)


class ReleaseTests(unittest.TestCase):
    def test_example_march_and_r22_account_loader(self):
        document = json.loads((OUT / "example.json").read_bytes())
        self.assertEqual(process(document["request"]), document["response"])
        self.assertEqual(document["response"]["state"]["nav_usd"], "94904.030425")
        self.assertEqual(len(document["response"]["holdings"]), 20)
        self.assertNotIn("next_session", document["response"]["quotes"][0])
        code = """
import json
from fractions import Fraction
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from research.hq_reviews.r21.results.sol_1 import run as r21
folder = Path(sys.argv[2])
record = json.loads((folder / "example.json").read_bytes())["response"]["markowitz"]
account = r21.load_account(folder / "prepare/M")
exact = r21.exact_current(account)
assert tuple(record["active_ids"]) == account.active
assert exact == {k: Fraction(v) for k,v in record["representations"]["exact"]["current_weights"].items()}
assert {k: Fraction(float(v)) for k,v in exact.items()} == {
    k: Fraction(v) for k,v in record["representations"]["binary64"]["current_weights"].items()}
"""
        subprocess.run([sys.executable, "-I", "-B", "-c", code, str(ROOT), str(OUT)], check=True)

    def test_applied_thresholds_and_stops(self):
        def table(name):
            with (OUT / name).open(encoding="utf-8", newline="") as stream:
                return list(csv.DictReader(stream))

        thresholds = table("annual_thresholds.csv")
        price = {r["signal"]: int(r["one_lot_reserve_micro"]) for r in thresholds}
        self.assertEqual(len(price), 12)
        self.assertTrue(all(r["flat_prepare"] == "OK" for r in thresholds))
        self.assertEqual(max(price, key=price.__getitem__), "2020-04-30")
        self.assertEqual(min(price.values()), 1_574_622_245)
        self.assertEqual(max(price.values()), 4_185_525_281)
        self.assertEqual(price[DATE], 3_404_571_065)
        admission = table("admission.csv")
        self.assertEqual(len(admission), 490)
        [pfe] = [r for r in admission if r["observed_cents"] == ""]
        self.assertEqual((pfe["signal"], pfe["symbol"], pfe["flat_status"], pfe["held_status"]),
                         ("2020-11-30", "PFE", "DIAGNOSTIC_UNKNOWN", "UNKNOWN"))
        self.assertEqual([(r["model"], r["mandatory_exits"], r["remaining_after_one_lot_micro"])
                          for r in table("march_accounts.csv")],
                         [("H", "5", "54749596103"), ("B", "2", "62020067777"), ("M", "4", "57429419360")])
        control = table("short_control.csv")
        self.assertEqual(len(control), 6)
        self.assertEqual(sum(int(r["orders"]) for r in control), 64)
        self.assertTrue(all(r["status"] == "OK" for r in control))
        receipt = json.loads((OUT / "receipt.json").read_bytes())
        self.assertEqual((receipt["annual_authorization"], receipt["submission"], receipt["year_end_nav"]),
                         ("NOT_GRANTED", "STOP", "UNKNOWN"))

    def test_repeat_reproduces_release_bytes(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "repeat"
            subprocess.run([sys.executable, "-I", "-B", str(HERE / "run.py"), str(ROOT), str(target)], check=True)
            expected = sorted(f.relative_to(OUT) for f in OUT.rglob("*") if f.is_file())
            actual = sorted(f.relative_to(target) for f in target.rglob("*") if f.is_file())
            self.assertEqual(actual, expected)
            for path in expected:
                with self.subTest(file=path):
                    self.assertEqual((target / path).read_bytes(), (OUT / path).read_bytes())


if __name__ == "__main__":
    unittest.main()
