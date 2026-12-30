import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from fractions import Fraction
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import portfolio as p


class Account(unittest.TestCase):
    def test_calendar_boundary(self):
        day = "2019-12-31"
        first = p.history(p.inputs("2020", "H", day))[-1]
        last = p.history(p.inputs("2019", "H", day))[-1]
        self.assertEqual((first["positions"], first["nav"]), ({}, 100000))
        self.assertTrue(last["positions"])
        self.assertEqual(last["nav"], Fraction("119347.619602"))
        with self.assertRaises(ValueError):
            p.inputs("2020", "H", "2020-01-04")

    def test_cut(self):
        """Срез с физически отсутствующей будущей строкой должен работать сам"""
        day = "2019-01-31"
        cut = p.inputs("2019", "H", day)
        self.assertTrue(all(r["date"] <= day for rows in cut.values() for r in rows))
        self.assertFalse({"controls", "positions", "fixture", "signals"} & cut.keys())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in p.SOURCES:
                rows = p.read(p.SHARED / (name + ".csv"))
                with (root / (name + ".csv")).open(
                    "w", encoding="utf-8", newline=""
                ) as out:
                    writer = p.csv.DictWriter(
                        out, fieldnames=rows[0], lineterminator="\n"
                    )
                    writer.writeheader()
                    writer.writerows(r for r in rows if r["date"] <= day)
            p.byte_index(root, root / "index")
            truncated = p.history(p.inputs("2019", "H", day, root, root / "index"))
        self.assertEqual(truncated, p.history(cut))
        longer = p.history(p.inputs("2019", "H", "2019-02-01"))
        self.assertEqual(truncated, longer[:-1])
        a, b = (
            next(r for r in s["orders"] if r["issue"] == "407") for s in longer[-2:]
        )
        self.assertEqual(
            (a["status"], a["execution"], b["status"], b["qty"]),
            ("PENDING", None, "NO_RECORD", None),
        )

    def test_physical_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for table in p.SOURCES:
                src = p.SHARED / (table + ".csv")
                if table != "fills":
                    (root / src.name).symlink_to(src)
                else:
                    (root / src.name).write_bytes(
                        src.read_bytes().split(b"2019,H,2019-02-01,")[0]
                    )
            self.assertEqual(
                p.inputs("2019", "H", "2019-01-31", root),
                p.inputs("2019", "H", "2019-01-31"),
            )
            with self.assertRaisesRegex(ValueError, "fills"):
                p.inputs("2019", "H", "2019-02-01", root)

    def test_missing_quote(self):
        data = p.inputs("2019", "H", "2019-01-04")
        old = p.history(data)
        data["marks"] = [
            r for r in data["marks"] if (r["date"], r["issue"]) != ("2019-01-03", "81")
        ]
        now = p.history(data)
        self.assertIsNone(now[-2]["nav"])
        self.assertEqual(now[-2]["cash"], old[-2]["cash"])
        self.assertEqual(now[-1]["nav"], old[-1]["nav"])
        self.assertIsNone(now[-1]["gain"])
        self.assertEqual(now[-2]["values"]["127"], old[-2]["values"]["127"])

    def test_missing_unit(self):
        data = p.inputs("2019", "H", "2019-01-04")
        data["actions"] = [
            r
            for r in data["actions"]
            if (r["date"], r["issue"]) != ("2019-01-03", "81")
        ]
        now = p.history(data)
        self.assertIsNone(now[-2]["earned"])
        self.assertIsNone(now[-1]["positions"]["81"])
        self.assertEqual(now[-1]["positions"]["127"], 115)
        self.assertIsNone(now[-1]["stocks"])

    def test_amount_is_not_the_money_residual(self):
        state = p.history(p.inputs("2019", "H", "2019-05-31"))[-1]
        self.assertEqual(state["claims"], {"274": None})
        self.assertIsNone(state["earned"])
        self.assertEqual(state["other"], Fraction("18.75"))
        self.assertIsNotNone(state["nav"])

    def test_intermediate(self):
        y, m, d = "2020", "H", "2020-11-02"
        s = p.history(p.inputs(y, m, d))[-1]
        self.assertEqual((s["prior"]["3"], s["positions"]["3"]), (166, 417))
        self.assertEqual(s["values"]["3"], Fraction("11400.78"))
        self.assertEqual(s["nav"], Fraction("113598.107607"))
        self.assertEqual(s["costs"], Fraction("17.01258"))
        self.assertEqual(s["residual"], 0)
        self.assertEqual(s, p.history(p.inputs(y, m, "2020-11-03"))[-2])

    def test_no_double_count(self):
        s = p.history(p.inputs("2019", "B", "2019-02-13"))[-1]
        self.assertEqual(s["claims"]["137"], Fraction("105.56"))
        self.assertEqual(
            s["nav"], sum(s[k] for k in ("cash", "rights", "pending", "stocks"))
        )

    def test_invalid_fills(self):
        data = p.inputs("2021", "H", "2021-01-04")
        data["fills"][0]["fee"] = "0"
        with self.assertRaisesRegex(ValueError, "fee"):
            p.history(data)

    def test_execution_price_and_close(self):
        data = p.inputs("2019", "H", "2019-01-02")
        mark = next(
            r for r in data["marks"] if r["date"] == "2019-01-02" and r["issue"] == "81"
        )
        for quote, label, expected in [
            ("27.99", "цена исполнения расходится", Fraction("9628.56")),
            ("UNKNOWN", "отметка закрытия неизвестна", None),
        ]:
            mark["main"] = quote
            s = p.history(data)[-1]
            self.assertEqual(s["positions"]["81"], 344)
            self.assertEqual(s["values"]["81"], expected)
            with redirect_stdout(StringIO()) as out:
                p.describe(s)
            self.assertIn("исполнено 344 по 28.000000, " + label, out.getvalue())
