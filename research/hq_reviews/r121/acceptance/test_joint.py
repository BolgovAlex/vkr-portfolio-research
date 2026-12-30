import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import portfolio as app


class Program(unittest.TestCase):
    def test_prefix(self):
        for model in "HBM":
            for mode in ("documented", "recorded"):
                path = app.history(model, "2020-12-30", mode)
                for day in ("2020-10-30", "2020-11-30"):
                    with (
                        self.subTest(model=model, mode=mode, day=day),
                        tempfile.TemporaryDirectory() as tmp,
                    ):
                        root = Path(tmp)
                        # Физически удаляем исходы за границей, другие книги и все контрольные таблицы
                        files = {
                            "marks": "date",
                            "calendar": "date",
                            "submitted": "signal",
                            "outcomes": "execution",
                        }
                        if mode == "recorded":
                            files.update(entries="date")
                        else:
                            files.update(accruals="origin", settlements="date")
                            (root / "patches.csv").write_bytes((app.SHARED / "patches.csv").read_bytes())
                        for f, col in files.items():
                            with (
                                (app.SHARED / (f + ".csv")).open() as src,
                                (root / (f + ".csv")).open("w") as out,
                            ):
                                reader = csv.DictReader(src)
                                writer = csv.DictWriter(out, fieldnames=reader.fieldnames)
                                writer.writeheader()
                                writer.writerows(r for r in reader if r["model"] == model and r[col] <= day)
                        app.byte_index(root, [f.stem for f in root.glob("*.csv")], root / "offsets.csv")
                        cropped = app.history(model, day, mode, root)
                        self.assertEqual(cropped, [s for s in path if s["date"] <= day])
                        self.assertTrue(cropped[-1]["orders"])
                        for r in cropped[-1]["orders"]:
                            self.assertGreater(r["execution"], day)
                            self.assertTrue(
                                set(r).isdisjoint(("filled", "close_cents", "fee_micro", "release"))
                            )

    def test_poison_future(self):
        day = "2020-11-30"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in (*app.CLOCK, "patches"):
                (root / (name + ".csv")).write_bytes((app.SHARED / (name + ".csv")).read_bytes())
            source = Path(app.__file__).parent / "offsets.csv"
            (root / "offsets.csv").write_bytes(source.read_bytes())
            for row in app.read(source):
                if row["day"] > day or row["model"] not in ("*", "B"):
                    with (root / (row["table"] + ".csv")).open("r+b") as f:
                        f.seek(int(row["start"]))
                        f.write(b"\xff" * int(row["length"]))
            for mode in ("documented", "recorded"):
                self.assertEqual(app.history("B", day, mode, root), app.history("B", day, mode))

            # Обычный вход CLI с теми же файлами, где испорчены все будущие строки
            direct = Path.open

            def swap(path, *args, **kwargs):
                if path.parent == app.SHARED:
                    path = root / path.name
                return direct(path, *args, **kwargs)

            with (
                patch.object(Path, "open", swap),
                patch.object(sys, "argv", ["portfolio.py", "B", day, "--json"]),
                redirect_stdout(io.StringIO()) as stream,
            ):
                app.main()
            self.assertEqual(json.loads(stream.getvalue())["packet"]["known_margin_micro"], 208538992)

    def test_no_later_payment(self):
        a, b = [app.history("B", "2020-11-30", mode)[-1] for mode in ("documented", "recorded")]
        self.assertEqual(a["packet"]["known_margin_micro"], 208538992)
        self.assertEqual(b["packet"]["known_margin_micro"], 316698992)
        self.assertEqual(a["packet"]["coverage"], "COVERED")
        self.assertEqual(a["positions"], b["positions"])
        self.assertTrue(all(v is None for v in a["basis"]["weights"].values()))
        self.assertEqual(b["nav_micro"], 118926516222)
        self.assertEqual(sum(r["unverified_payment"] for r in a["open_rights"]), 1)
        self.assertIsNone(a["nav_micro"])

    def test_refused_purchase(self):
        book = app.history("H", "2020-03-02")
        self.assertEqual(next(r for r in book[-2]["orders"] if r["issue"] == "3")["sent"], "224")
        self.assertNotIn("3", book[-1]["positions"])
        self.assertEqual(book[-1]["prior_positions"]["157"], 175)

    def test_cash_timing(self):
        rows = {r["date"]: r for r in app.history("B", "2020-12-04")}
        self.assertEqual(rows["2020-12-01"]["pending_by_date"], {"2020-12-04": 66693296007})
        self.assertEqual(rows["2020-12-04"]["released_micro"], 66693296007)
        self.assertFalse(rows["2020-12-04"]["pending_by_date"])

    def test_calendar(self):
        with self.assertRaises(ValueError):
            app.history("B", "2020-11-29")

    def test_console(self):
        for option in ([], ["--json"]):
            result = subprocess.check_output(
                [sys.executable, "-I", "-B", app.__file__, "B", "2020-11-30", *option], text=True
            )
            if option:
                self.assertIsNone(json.loads(result)["nav_micro"])
            else:
                self.assertIn("208.538992", result)
                self.assertIn("UNKNOWN", result)
