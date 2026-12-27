import copy
import unittest

from adapter import process

SIGNAL = "2020-12-24"
DATE = "2020-12-28"
UNIVERSE = [
    {"signal": SIGNAL, "security_id": "A", "active": "1"},
    {"signal": SIGNAL, "security_id": "B", "active": "0"},
]


def mark(issue, price, known=True):
    return {
        "signal": SIGNAL, "security_id": issue, "active": "1" if issue == "A" else "0",
        "nominal_mark_admitted": "1" if known else "0",
        "mark_status": "conditional_nominal_close" if known else "insufficient_published_nominal_anchors",
        "admission": "CONDITIONAL" if known else "UNKNOWN", "mark_usd": price,
    }


def close(issue, price):
    return {
        "signal": SIGNAL, "date": DATE, "security_id": issue,
        "source_rows": "1", "source_status": "conditional_nominal_vendor_close", "source_close_usd": price,
        "share_factor_from_anchor": "1.0", "cash_failure": "false", "basis_failure": "false", "unit": "USD",
        "unit_evidence": "nominal_close_candidate_usd", "admissible": "OK",
        "admissible_close_usd": price, "reason": "",
    }


def mark_request(path="zero"):
    return {
        "op": "marks", "path": path, "signal": SIGNAL, "date": SIGNAL, "universe": copy.deepcopy(UNIVERSE),
        "marks": [mark("B", "", False), mark("A", "15.5")],
    }


def price_request(path="zero"):
    return {
        "op": "prices", "path": path, "signal": SIGNAL, "date": DATE, "universe": copy.deepcopy(UNIVERSE),
        "closes": [close("A", "15.7"), close("B", "41.0")],
        "execution": [close("A", "15.7"), close("B", "41.0")],
        "settlement": [{
            "sale_date": DATE, "settlement_t_plus_2": "2020-12-30", "first_open_on_or_after": "2020-12-30",
            "first_open_strictly_after": "UNKNOWN", "actual_cash_available": "UNKNOWN",
        }],
    }


class PriceAdapterTest(unittest.TestCase):
    def test_zero_from_raw_without_nominal_and_preserves_unknown_mark(self):
        request = mark_request()
        saved = copy.deepcopy(request)
        zero = process(request)
        self.assertEqual(zero["status"], "OK")
        self.assertEqual(zero["marks"][0]["mark_usd"], "15.50")
        self.assertEqual(zero["marks"][1], saved["marks"][0])
        self.assertEqual(zero["diagnostics"][0]["key"], f"marks/{SIGNAL}/B")
        self.assertEqual(request, saved)
        nominal = process(mark_request("nominal"))
        self.assertEqual(nominal["marks"][0]["mark_usd"], "15.5")

    def test_mark_rejects_later_slice_and_future_price_field(self):
        future = mark_request()
        future["date"] = DATE
        self.assertEqual(process(future)["status"], "STOP")
        future = mark_request()
        future["closes"] = [close("A", "15.7")]
        self.assertEqual(process(future)["status"], "STOP")
        future = mark_request()
        future["marks"][0]["next_close_usd"] = "15.7"
        self.assertEqual(process(future)["status"], "STOP")

    def test_separate_price_sources_and_right_censoring(self):
        request = price_request()
        saved = copy.deepcopy(request)
        response = process(request)
        self.assertEqual(set(response["prices"]), {"closes", "execution", "settlement"})
        self.assertEqual(response["status"], "OK")
        self.assertEqual(response["prices"]["closes"][0]["admissible_close_usd"], "15.70")
        self.assertEqual(response["prices"]["execution"][0]["source_close_usd"], "15.70")
        self.assertEqual(response["prices"]["settlement"], saved["settlement"])
        self.assertEqual(response["diagnostics"][0]["key"], f"settlement/{DATE}/first_open_strictly_after")
        self.assertEqual(request, saved)

    def test_unknown_execution_does_not_inherit_valuation_or_basis(self):
        request = price_request()
        disputed = dict(request["execution"][1], admissible="UNKNOWN", admissible_close_usd="",
                        basis_failure="true", reason="BASIS_FAILURE")
        request["execution"][1] = disputed
        response = process(request)
        self.assertEqual(response["status"], "OK")
        self.assertEqual(response["prices"]["execution"][1], disputed)
        self.assertEqual(response["prices"]["closes"][1]["admissible_close_usd"], "41.00")
        self.assertIn({"status": "UNKNOWN", "key": f"execution/{SIGNAL}/{DATE}/B", "reason": "BASIS_FAILURE"},
                      response["diagnostics"])

    def test_cross_source_conflict_and_duplicate_are_stop(self):
        request = price_request()
        request["execution"][0] = close("A", "17.10")
        self.assertEqual(process(request)["issues"][0]["reason"], "EXECUTION_CLOSE_CONFLICT")
        request["execution"] = [close("A", "15.7"), close("A", "15.7")]
        self.assertEqual(process(request)["issues"][0]["reason"], "DUPLICATE_KEY")

    def test_missing_grid_row_is_unknown_and_later_execution_can_be_empty(self):
        request = price_request()
        request["execution"] = []
        self.assertEqual(process(request)["prices"]["execution"], [])
        request["closes"].pop()
        self.assertEqual(process(request), {
            "status": "UNKNOWN", "issues": [{
                "key": f"closes/{SIGNAL}/{DATE}/B", "reason": "MISSING_REQUIRED_GRID_ROW",
            }],
        })

    def test_unknown_valuation_does_not_inherit_execution(self):
        request = price_request()
        missing = dict(request["closes"][0], admissible="UNKNOWN", admissible_close_usd="",
                       source_rows="0", source_close_usd="", reason="SOURCE_MISSING")
        request["closes"][0] = missing
        response = process(request)
        self.assertEqual(response["prices"]["closes"][0], missing)
        self.assertEqual(response["prices"]["execution"][0]["admissible_close_usd"], "15.70")
        self.assertIn({"status": "UNKNOWN", "key": f"closes/{SIGNAL}/{DATE}/A", "reason": "SOURCE_MISSING"},
                      response["diagnostics"])


if __name__ == "__main__":
    unittest.main()
