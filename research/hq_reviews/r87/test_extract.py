"""Искусственные носители и поддельный сетевой ответ, без обращения к сети."""

import gzip
import importlib.util
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq

spec = importlib.util.spec_from_file_location("r87_source", Path(__file__).with_name("extract.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

DAY = "2021-02-01"
NAME = "CTA.Summary.EODSUM.20210201.csv"
TITLE = "Finance Summary Feb 01 2021\n"
OLD = (
    TITLE + "MsgCat,MsgType,Network,PartId,Suffix,Symbol,OutputTime,SeqNum,LastPrice,TotVolume,PrClsDate\n"
)
MOD = (
    TITLE
    + "instrumentType,Msg Cat/Type,partiId,primaryListingMarketPartiId,Symbol,TransTime,SeqNum,lastClosePrice,totalVolume,prevClosePriceDate\n"
)
LEG = "Equity,Con_EOD,A,Q,XD,XYZ,16:40:00,123,18.92,133,__\n"
PIL = "Equity,ParticipantEODSummary,N,__,XYZ,16:40:00,127,18.92,100,__\n"
ITEM = dict(year="2021", signal="2021-01-29", date=DAY, security_id="CUSIP.X", focus="1")
LINK = dict(ITEM, v1_security_id="V1", symbol="XYZ", status="SIGNAL_ONLY")


def parquet(lines):
    target = pa.BufferOutputStream()
    pq.write_table(pa.Table.from_pylist(lines), target)
    return target.getvalue().to_pybytes()


def anchor():
    return dict(
        signal_date=datetime(2021, 1, 29),
        security_id="CUSIP.X",
        source_symbol="XYZ",
        v1_security_id="V1",
        provider_to_nominal_scale=2.0,
        nominal_mark_admitted=True,
        signal_at_utc=datetime.fromisoformat("2021-01-29T23:00:00+00:00"),
        latest_anchor_published_at_utc=datetime.fromisoformat("2021-01-09T09:00:00+00:00"),
        outside="hidden",
    )


class Tests(unittest.TestCase):
    def test_window(self):
        m.within_window(datetime.fromisoformat("2026-12-29T06:32:00+00:00"))
        for t in ("2026-12-29T17:55:00+00:00", "2026-12-28T07:00:00+00:00"):
            with self.assertRaises(m.ReleaseClosed):
                m.within_window(datetime.fromisoformat(t))
        with (
            patch.object(m, "within_window", side_effect=m.ReleaseClosed),
            patch.object(m, "read_sources") as load,
        ):
            with self.assertRaises(m.ReleaseClosed):
                m.main()
            load.assert_not_called()

        def out(_):
            raise m.ReleaseClosed()

        receipts, lines = m.fetch(DAY, (NAME, 8), {"XYZ"}, out)
        self.assertEqual((len(receipts), receipts[0]["status"], lines), (1, "STOP_TIME", []))

    def test_hidden_collision(self):
        a = anchor()
        b = dict(a, security_id="CUSIP.Y", nominal_mark_admitted=False)
        r = m.mapping([ITEM, dict(ITEM, security_id="CUSIP.Y")], parquet([a, b]))
        self.assertEqual([(x["status"], x["symbol"]) for x in r], [("AMBIGUOUS", ""), ("UNKNOWN", "")])

    def test_calendar_stamp(self):
        with self.assertRaises(ValueError):
            m.retain((MOD + PIL).replace("Feb 01 2021", "Feb 01 2020 revision 2021").encode(), DAY, {"XYZ"})
        self.assertEqual(
            len(
                m.retain(
                    (MOD + PIL).replace("Feb 01 2021", "Feb 1 18:07:45 EST 2021").encode(), DAY, {"XYZ"}
                )
            ),
            1,
        )

    def test_interruption(self):
        rows = []

        def stop(_):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            m.fetch(DAY, (NAME, 8), {"XYZ"}, reader=stop, record=rows.append)
        self.assertEqual([x["status"] for x in rows], ["START", "STOP"])

    def test_exact_key(self):
        a = anchor()
        result = m.mapping(
            [ITEM], parquet([a, dict(a, security_id="other"), dict(a, signal_date=datetime(2022, 1, 14))])
        )
        self.assertEqual(result[0]["status"], "SIGNAL_ONLY")
        self.assertNotIn("outside", result[0])

    def test_duplicate_late(self):
        a = anchor()
        for f in [
            [a, a],
            [dict(a, nominal_mark_admitted=False)],
            [dict(a, latest_anchor_published_at_utc=datetime.fromisoformat("2021-01-29T23:01:00+00:00"))],
        ]:
            self.assertEqual(m.mapping([ITEM], parquet(f))[0]["status"], "UNKNOWN")
        b = dict(a, security_id="CUSIP.Y")
        self.assertEqual(
            [x["status"] for x in m.mapping([ITEM, dict(ITEM, security_id="CUSIP.Y")], parquet([a, b]))],
            ["AMBIGUOUS"] * 2,
        )

    def test_terms(self):
        header = "event_date,source_symbol,security_id,event_type,provider_amount,cash_amount_independent,cash_currency_independent,cash_source_tier,cash_source_sha256,payment_date\n"
        r = DAY + ",XYZ,V1,dividends,1.3,2.6,USD,primary," + "a" * 64 + ",2022-01-03\n"
        terms = (
            "event_date,symbol,event_type,amount_or_ratio,pay_date\n"
            + DAY
            + ",XYZ,dividends,2.6,2022-02-11\n"
        )
        rows = (
            r
            + r.replace("V1", "V2")
            + r.replace(DAY, "2022-01-03")
            + r.replace("XYZ", "XYZX")
            + r.replace("dividends", "splits")
        )

        def read(data):
            return m.event_rows([ITEM], [LINK], gzip.compress((header + data).encode()), terms.encode())[0]

        out = read(rows)
        self.assertEqual(
            (out["event_n"], out["terms_n"], out["provider_pay"], out["primary_pay"]),
            (1, 1, "OUTSIDE", "OUTSIDE"),
        )
        self.assertNotIn("2022", str(out))
        self.assertEqual(read(r + r)["provider_amount"], "")
        self.assertEqual(read("")["event_n"], 0)

    def test_links(self):
        header = "session,published_filename,file_size_bytes\n"
        r = DAY + "," + NAME + ",321\n"

        def get(body):
            return m.archive_index((header + body).encode(), {DAY})

        self.assertEqual(get(r + "2022-01-07,other,1\n"), {DAY: (NAME, 321)})
        for bad in (
            r + r,
            r.replace("20210201", "20210101"),
            r.replace("321", "0"),
            r.replace("CTA.", "../CTA."),
        ):
            with self.assertRaises(ValueError):
                get(bad)

    def test_old(self):
        data = OLD + LEG + LEG.replace("XD", "ZZ") + LEG.replace("XYZ", "XYZ1") + LEG.replace(",A,", ",B,")
        records = m.retain(data.encode(), DAY, {"XYZ"})
        self.assertEqual(len(records), 1)
        self.assertEqual((records[0]["line"], records[0]["suffix"], records[0]["prior"]), (3, "XD", ""))

    def test_new(self):
        data = (
            MOD
            + PIL
            + PIL.replace("ParticipantEODSummary", "PartEOD").replace("100,__", "100,20200101")
            + PIL.replace(",N,", ",Q,")
        )
        records = m.retain(data.encode(), DAY, {"XYZ"})
        self.assertEqual(len(records), 2)
        self.assertEqual([r["prior"] for r in records], ["", "SET"])

    def test_bad_banner(self):
        for r in (MOD.replace("2021", "2020"), MOD.replace("Symbol", "XXX"), MOD.replace("Feb", "Aug")):
            with self.assertRaises(ValueError):
                m.retain((r + PIL).encode(), DAY, {"XYZ"})

    def test_budget(self):
        body = (OLD + LEG).encode()
        with patch.object(m.time, "sleep"):
            calls = []

            def mock(url):
                calls.append(url)
                return b"" if len(calls) == 1 else body

            entries, records = m.fetch(DAY, (NAME, len(body)), {"XYZ"}, mock)
            self.assertEqual([a["status"] for a in entries], ["SIZE", "PASS"])
            self.assertEqual(len(records), 1)
            self.assertEqual(calls, [m.URL + NAME, m.URL + NAME + "?session=20210201"])
            self.assertFalse(m.fetch(DAY, None, {"XYZ"}, mock)[1])
            self.assertEqual(len(calls), 2)

    def test_fingerprint(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "carrier"
            p.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                m.verified(p, m.sha(b"expected"))


if __name__ == "__main__":
    unittest.main()
