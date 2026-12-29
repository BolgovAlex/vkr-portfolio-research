"""Искусственные контроли, без рыночных источников."""

import importlib.util
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow as pa
import pyarrow.parquet as pq

spec = importlib.util.spec_from_file_location("extract_r86", Path(__file__).with_name("recover.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def parquet(rows):
    sink = pa.BufferOutputStream()
    pq.write_table(pa.Table.from_pylist(rows), sink)
    return sink.getvalue().to_pybytes()


def item(kind="CLOSE"):
    return dict(
        year="2021",
        signal="2021-01-29",
        date="2021-01-29" if kind == "MARK" else "2021-02-01",
        security_id="X",
        kind=kind,
        focus="1",
        reason="BASIS" if kind in ("CLOSE", "MARK") else "EVENT",
    )


def raw(kind, **updates):
    r = item(kind)
    line = dict(signal_date=datetime.fromisoformat(r["signal"]), security_id="X", unrelated="hidden")
    if kind == "MARK":
        return dict(line, mark_status="bad", nominal_mark_admitted=False)
    line.update(date=datetime.fromisoformat(r["date"]), cash_failure=True, basis_failure=False)
    if kind == "CLOSE":
        line.update(
            quote_status="conditional_nominal_vendor_close",
            nominal_close_candidate_usd=11.42,
            share_factor_from_anchor=1.0,
        )
    else:
        line.update(
            event_type=kind, event_status="unresolved_cash_amount_or_payment", cash_usd=0.0, payable_on=None
        )
    return dict(line, **updates)


def key(kind):
    return tuple(item(kind)[k] for k in m.KEY)


def close(c=None, e=None):
    return m.row(
        item(), {key("CLOSE"): raw("CLOSE", **(c or {})), key("dividends"): raw("dividends", **(e or {}))}
    )


class Tests(unittest.TestCase):
    def test_present(self):
        row = close(e={"event_status": "payment_outside_development", "cash_usd": 0.41})
        self.assertEqual(row["conditional_cents"], 1142)
        self.assertEqual(row["result"], "CASH_ONLY")

    def test_scale_unresolved(self):
        for rate in [0.0, 0.25, 0.50]:
            row = close(e={"event_status": "unresolved_cash_amount_or_payment", "cash_usd": rate})
            self.assertEqual(
                (row["result"], row["candidate_cents"], row["conditional_cents"]), ("UNKNOWN", 1142, "")
            )
        for rate in [0.0, None]:
            self.assertEqual(
                close(e={"event_status": "payment_outside_development", "cash_usd": rate})["result"],
                "UNKNOWN",
            )

    def test_basis(self):
        for field in [
            dict(share_factor_from_anchor=2),
            dict(quote_status="unresolved_price_basis"),
            dict(basis_failure=True),
        ]:
            self.assertEqual(close(field)["result"], "UNKNOWN")

    def test_empty_invalid(self):
        for value in (None, 0, -1, 0.012):
            self.assertEqual(close(dict(nominal_close_candidate_usd=value))["conditional_cents"], "")
        for field in (
            dict(cash_failure=1),
            dict(basis_failure=None),
            dict(nominal_close_candidate_usd=float("nan")),
            dict(cash_failure=False),
        ):
            with self.assertRaises(ValueError):
                close(field)

    def test_event(self):
        for field in (dict(event_status="any"), dict(cash_failure=False), dict(basis_failure=True)):
            self.assertEqual(close(e=field)["result"], "UNKNOWN")
        f = {key("CLOSE"): raw("CLOSE")}
        self.assertEqual(m.row(item(), f)["result"], "UNKNOWN")
        f.update({key(k): raw(k) for k in ("dividends", "splits")})
        self.assertEqual(m.row(item(), f)["result"], "UNKNOWN")

    def test_no_zero_or_future(self):
        def event(**kw):
            return m.row(item("dividends"), {key("dividends"): raw("dividends", **kw)})

        self.assertEqual(event()["rate_usd"], "")
        r = event(
            event_status="payment_outside_development", cash_usd=0.24, payable_on=datetime(2022, 1, 7)
        )
        self.assertEqual((r["rate_usd"], r["scheduled"]), ("0.24", ""))

    def test_filter(self):
        sources = {}
        for kind, domain in m.KINDS.items():
            a = raw(kind)
            rows = [a, dict(a, security_id="Y"), dict(a, signal_date=datetime(2022, 1, 1))]
            if domain != "marks":
                rows.append(dict(a, date=datetime(2022, 1, 1)))
            if domain == "events":
                rows.append(dict(a, event_type="other"))
            data = parquet(rows)
            out = m.project(data, domain, [key(kind)])
            self.assertEqual(set(out), {key(kind)})
            self.assertNotIn("unrelated", out[key(kind)])
            if kind != "splits":
                sources[domain] = data
        output = m.derive(
            [item(), item("dividends"), item("MARK"), dict(item(), security_id="Y", reason="ABSENT")],
            sources,
        )
        self.assertEqual([r["result"] for r in output], ["UNKNOWN"] * 4)
        self.assertNotIn(b"hidden", m.render(output))

    def test_multiple(self):
        a = raw("CLOSE")
        for rows in ([a, a], [dict(a, security_id="Y")]):
            with self.assertRaises(ValueError):
                m.project(parquet(rows), "paths", [key("CLOSE")])

    def test_sha(self):
        with TemporaryDirectory() as d:
            f = Path(d) / "data"
            f.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                m.verified(f, m.sha(b"expected"))


if __name__ == "__main__":
    unittest.main()
