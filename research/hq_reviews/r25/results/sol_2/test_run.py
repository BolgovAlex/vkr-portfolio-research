"""Авторские проверки граничных случаев Sol 2"""

from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import DAILY_SOURCE, SIGNAL_SOURCE, digest, verified_sources
from pilot_check import nav_check, remaining_rights
from windows import Quote, Window, close, evaluate, link, mark, read_prices


W = Window("2020-10-30", "2020-11-02", "2020-11-30", ("2020-11-02", "2020-11-30"), {"A": 0})
DEC = Window("2020-11-30", "2020-12-01", "2020-12-30", ("2020-12-01", "2020-12-30"), {"A": 0, "B": 1})


def m(w, value=100, **kw):
    return dict({
        "close_nominal_candidate_usd": value, "provider_to_nominal_scale": 1,
        "v1_security_id": "id:A", "nominal_mark_admitted": True, "mark_status": "conditional_nominal_close",
        "signal_at_utc": datetime.fromisoformat(w.signal).replace(hour=23, tzinfo=timezone.utc),
        "next_scheduled_session": datetime.fromisoformat(w.execution),
    }, **kw)


def c(value=100, **kw):
    return dict({
        "nominal_close_candidate_usd": value, "share_factor_from_anchor": 1, "basis_failure": False,
        "cash_failure": False, "quote_status": "conditional_nominal_vendor_close",
    }, **kw)


class Boundaries(unittest.TestCase):
    def test_exact_prices_and_equal_prices(self):
        old = mark([m(W)], W)
        self.assertEqual(link(old, close([c("100.01")]), mark([m(DEC, "100.0100")], DEC)), ("PASS", "", 0))
        got = link(old, close([c("100.01")]), mark([m(DEC, "100.01000000000001")], DEC))
        self.assertEqual(got, ("STOP", "price_mismatch", Fraction(1, 10**14)))

    def test_distinct_issuer_or_split_has_no_difference(self):
        old = mark([m(W)], W)
        new = mark([m(DEC, v1_security_id="id:other")], DEC)
        self.assertEqual(link(old, close([c()]), new), ("UNKNOWN", "different_v1_security_id", None))
        self.assertEqual(link(old, close([c(50, share_factor_from_anchor=2)]), mark([m(DEC)], DEC)),
                         ("UNKNOWN", "old_close:close_basis_or_cash", None))

    def test_bad_close_and_nonpositive_price(self):
        for row in (c(basis_failure=True), c(cash_failure=None), c(0), c(float("inf"))):
            self.assertEqual(close([row]).status, "UNKNOWN")

    def test_signal_date_and_duplicate_cannot_be_substituted(self):
        self.assertEqual(mark([m(W)], DEC).status, "STOP")
        self.assertEqual(mark([m(W), m(W)], W).status, "STOP")
        self.assertEqual(close([c(), c()]).status, "STOP")
        self.assertEqual(link(Quote("UNKNOWN", "missing_mark"), close([c()]), Quote("STOP", "duplicate_mark")),
                         ("STOP", "new_mark:duplicate_mark", None))

    def test_inactive_key_and_last_window_close_without_new_signal(self):
        marks = {(w.signal, sid): [m(w)] for w in (W, DEC) for sid in w.keys}
        quotes = {(w.signal, sid, d): [c()] for w in (W, DEC) for sid in w.keys for d in w.days}
        del quotes[DEC.signal, "B", DEC.end]
        issues = []
        links, coverage, _, _ = evaluate([W, DEC], marks, quotes, issues)
        self.assertEqual([(r["security_id"], r["status"]) for r in links], [("A", "PASS")])
        self.assertEqual([r["link_status"] for r in coverage if r["signal"] == DEC.signal], ["END_OF_WINDOW"] * 2)
        self.assertEqual(coverage[-1]["end_close_status"], "UNKNOWN")
        self.assertEqual(len(issues), 1)
        self.assertEqual((issues[0]["date"], issues[0]["security_id"]), (DEC.end, "B"))

    def test_nav_uses_all_four_cash_and_stock_components_exactly(self):
        row = dict(zip(("archive_settled_usd", "archive_unsettled_usd", "archive_rights_usd",
                        "archive_equity_usd", "archive_nav_usd"),
                       ("1.03", "2.02", "0.001", "4", "7.051")))
        self.assertEqual(nav_check(row), 0)
        self.assertEqual(nav_check(dict(row, archive_rights_usd="0")), Fraction(-1, 1000))

    def test_open_zero_right_survives_cut_and_can_be_paid_later(self):
        base = dict(model="H", security_id="A", origin="2020-01-30", amount_usd="0")
        accrual = dict(base, type="dividend_entitlement", date="2020-01-30")
        payment = dict(base, type="dividend_payment", date="2020-02-03")
        schedule = {("A", "2020-01-30"): "2020-02-03"}
        self.assertEqual(remaining_rights([accrual, payment], schedule, "2020-01-31"),
                         {("H", "A", "2020-01-30"): ("2020-02-03", 0)})
        self.assertEqual(remaining_rights([accrual, payment], schedule, "2020-02-03"), {})
        with self.assertRaisesRegex(ValueError, "payment_unmatched"):
            remaining_rights([accrual, dict(payment, amount_usd="1")], schedule, "2020-02-03")

    def test_hash_failure_localizes_to_changed_source(self):
        with tempfile.TemporaryDirectory() as work:
            folder, issue = Path(work), []
            for name in ("bad", "good"):
                (folder / name).write_bytes(b"fixed\n")
            specs = [{"path": name, "sha256": digest(folder / name)} for name in ("bad", "good")]
            (folder / "bad").write_bytes(b"changed")
            self.assertEqual(verified_sources(folder, specs, issue), {Path("good")})
            self.assertEqual([(r["source"], r["status"]) for r in issue], [("bad", "STOP")])

    def test_parquet_projection_and_exact_grid_membership(self):
        import pyarrow as pa
        import pyarrow.parquet as pq

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for path in (SIGNAL_SOURCE, DAILY_SOURCE):
                (root / path).parent.mkdir(parents=True)
            dec = datetime.fromisoformat(DEC.signal)
            old = datetime.fromisoformat(W.signal)
            all_marks = [
                dict(m(DEC), signal_date=dec, security_id="A"),
                dict(m(W), signal_date=old, security_id="A"),
                dict(m(W), signal_date=old, security_id="B"),
            ]
            all_closes = [
                dict(c(), signal_date=dec, date=datetime.fromisoformat(day), security_id=sid)
                for day, sid in ((DEC.end, "A"), ("2020-12-31", "A"), ("2020-12-15", "A"), (DEC.end, "C"))
            ]
            for path, records in ((SIGNAL_SOURCE, all_marks), (DAILY_SOURCE, all_closes)):
                table = pa.Table.from_pylist(records)
                schema = pa.schema(
                    [field.with_type(pa.timestamp("ns", field.type.tz)) if pa.types.is_timestamp(field.type) else field
                     for field in table.schema]
                )
                pq.write_table(table.cast(schema), root / path)
            self.assertEqual(set(read_prices(root, [W, DEC], SIGNAL_SOURCE)), {(W.signal, "A"), (DEC.signal, "A")})
            self.assertEqual(set(read_prices(root, [W, DEC], DAILY_SOURCE)), {(DEC.signal, "A", DEC.end)})


if __name__ == "__main__":
    unittest.main()
