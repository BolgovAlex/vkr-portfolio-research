import csv
import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import FIELDS, UNKNOWN, enrich
from run import CYCLE, LAST_SIGNAL, SIGNAL, _load_tape, run

ROOT = Path(__file__).resolve().parents[5]
DAY = "2021-01-29"
OTHER_DAY = "2021-02-26"
MOM, VOL, PARKINSON, ATR = FIELDS[0], *FIELDS[-3:]


def values(fields=None):
    return dict.fromkeys(FIELDS) | (fields or {})


def base(ticker="AAPL", day=DAY, observed=True, fields=None):
    return {"day": day, "ticker": ticker, "observed": observed, "values": values(fields)}


def extra(source, ticker="AAPL", day=DAY, ident="same", ok64=None, ok253=None, fields=None):
    return {
        "day": day, "ticker": ticker, "source": source, "id": ident,
        "ok64": ok64, "ok253": ok253, "values": values(fields),
    }


class EnrichmentTests(unittest.TestCase):
    def test_exact_key_order_zero_and_inputs_remain_unchanged(self):
        baseline = [base("aapl", observed=False), base("AAPL", fields={MOM: 0})]
        extra_rows = [
            extra("verified", ok253=True, fields={MOM: 5, VOL: 0}),
            extra("early", "aapl", fields={VOL: Fraction(2, 7)}),
        ]
        before = deepcopy((baseline, extra_rows))
        large, small = enrich(baseline, extra_rows)
        self.assertEqual((large["ticker"], small["ticker"], small["observed"]), ("AAPL", "aapl", False))
        self.assertEqual(tuple(large["values"]), FIELDS)
        self.assertEqual(tuple(large["sources"]), FIELDS)
        self.assertEqual((large["values"][MOM], large["sources"][MOM]), (0, "base"))
        self.assertEqual((large["values"][VOL], large["sources"][VOL]), (0, "verified"))
        self.assertEqual((small["values"][VOL], small["sources"][VOL]), (Fraction(2, 7), "early"))
        self.assertEqual((small["values"][ATR], small["sources"][ATR]), (None, UNKNOWN))
        self.assertEqual(set(large), {"day", "ticker", "observed", "values", "sources"})
        self.assertEqual((baseline, extra_rows), before)
        large["values"][MOM] = -1
        self.assertEqual(baseline[1]["values"][MOM], 0)

    def test_priority_and_two_independent_validation_windows(self):
        rows = [
            extra("yahoo", ok64=True, ok253=True, fields={MOM: 30, VOL: 3, PARKINSON: 12, ATR: 34}),
            extra("early", fields={MOM: 10, VOL: 1}),
            extra("verified", ok64=False, ok253=True, fields={MOM: 20, VOL: 2, PARKINSON: 21, ATR: 24}),
        ]
        result, = enrich([base()], rows)
        self.assertEqual((result["values"][MOM], result["sources"][MOM]), (20, "verified"))
        self.assertEqual((result["values"][VOL], result["sources"][VOL]), (1, "early"))
        self.assertEqual((result["values"][PARKINSON], result["sources"][PARKINSON]), (21, "verified"))
        self.assertEqual((result["values"][ATR], result["sources"][ATR]), (34, "yahoo"))

    def test_ungated_candles_and_fail_closed_when_253_unknown(self):
        result, = enrich([base()], [
            extra("verified", ok64=True, ok253=None, fields={MOM: 20, VOL: 2, ATR: 14}),
            extra("yahoo", ok64=False, ok253=True, fields={MOM: 30, VOL: 3, PARKINSON: 4, ATR: 24}),
        ])
        self.assertEqual(result["values"][MOM], 30)
        self.assertEqual(result["sources"][MOM], "yahoo")
        self.assertEqual(result["values"][VOL], 2)
        self.assertEqual(result["values"][PARKINSON], 4)
        self.assertEqual(result["values"][ATR], 14)

    def test_conflicting_known_id_blocks_every_supplement_of_that_key(self):
        baseline = [base(fields={VOL: 0}), base("XYZ")]
        rows = [
            extra("early", ident="one", fields={ATR: 1}),
            extra("yahoo", ident="two", ok64=False, ok253=False),
            extra("early", "XYZ", ident="two", fields={ATR: 2}),
        ]
        blocked, independent = enrich(baseline, rows)
        self.assertEqual((blocked["values"][VOL], blocked["sources"][VOL]), (0, "base"))
        self.assertEqual((blocked["values"][ATR], blocked["sources"][ATR]), (None, UNKNOWN))
        self.assertEqual((independent["values"][ATR], independent["sources"][ATR]), (2, "early"))
        new_day, = enrich([base(day=OTHER_DAY)], [extra("early", day=OTHER_DAY, ident="two", fields={ATR: 3})])
        self.assertEqual(new_day["values"][ATR], 3)

    def test_invalid_key_duplicates_and_structure(self):
        broken_values = base()
        del broken_values["values"][MOM]
        invalid = (
            ([base(), base()], [], "base: повтор ключа"),
            ([base(), base("XYZ", day=OTHER_DAY)], [], "несколько дат"),
            ([base()], [extra("early"), extra("early")], "повтор источника"),
            ([base()], [extra("early", day=OTHER_DAY)], "чужой ключ"),
            ([base()], [extra("early", ticker="AAPL-2019")], "чужой ключ"),
            ([base()], [extra("other")], "неизвестная поставка"),
            ([base()], [extra("verified", ok253=1)], "некорректный признак"),
            ([broken_values], [], "неверный набор values"),
            ([base(day="20210129")], [], "некорректная ISO-дата"),
            ([base() | {"observed": 0}], [], "логическим observed"),
            ([base(fields={MOM: float("inf")})], [], "некорректное число"),
            ([base()], [extra("early", fields={ATR: False})], "некорректное число"),
            (enrich([base()], []), [], "исходная строка"),
        )
        for baseline, rows, message in invalid:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                enrich(baseline, rows)
        self.assertEqual(enrich([], []), [])

    def test_import_by_path_with_arbitrary_module_name(self):
        spec = spec_from_file_location("role_r124_synthetic_alias", Path(__file__).with_name("api.py"))
        if spec is None or spec.loader is None:
            self.fail("Не найден файл api.py")
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.enrich([base()], []), enrich([base()], []))


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.out = Path(cls.temp.name) / "result"
        cls.summary = run(ROOT, cls.out)

    def _read_output(self, name):
        with (self.out / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))

    def test_all_months_and_per_month_denominators(self):
        summary = self.summary
        overall = summary["all_months"]
        self.assertEqual((overall["months"], overall["rows"], overall["before_full"], overall["after_full"]),
                         (384, 192406, 109206, 120596))
        self.assertEqual((overall["restored_fields"], overall["early_fields"], overall["verified_fields"], overall["yahoo_fields"]),
                         (48704, 40952, 5696, 2056))
        self.assertEqual(summary["phases"]["DECISIONS"]["months"], 300)
        self.assertEqual(summary["phases"]["AFTER_DECISIONS"]["months"], 1)
        self.assertEqual(summary["decision_dates"], [SIGNAL, LAST_SIGNAL])
        by_day = {row["day"]: int(row["rows"]) for row in self._read_output("monthly")}
        fields = self._read_output("monthly_fields")
        self.assertEqual(len(fields), 384 * len(FIELDS))
        self.assertTrue(all(
            sum(int(row[name]) for name in ("base", "early", "verified", "yahoo", UNKNOWN)) == by_day[row["day"]]
            for row in fields
        ))

    def test_first_window_and_all_first_decision_changes(self):
        window, first = (self.summary[key] for key in ("first_window", "first_decision"))
        self.assertEqual((window["rows"], window["before_full"], window["after_full"], window["restored_fields"]),
                         (30_000, 1660, 9526, 31821))
        self.assertEqual((first["rows"], first["before_full"], first["after_full"], first["rows_with_updates"]),
                         (500, 173, 173, 74))
        changes = self._read_output("first_decision_changes")
        self.assertEqual(len(changes), 79)
        self.assertEqual({row["day"] for row in changes}, {SIGNAL})
        self.assertTrue(all(row["before"] == UNKNOWN and row["source"] == "early" and
                            int(row["unknown_fields_after"]) > 0 for row in changes))

    def test_exact_archive_traces_for_aapl_aamrq_and_each_source(self):
        keyed = {(r["day"], r["ticker"], r["field"]): r for r in self._read_output("trace_fields")}
        for field, number in (
            (VOL, "0.17511563154382492"), (PARKINSON, "0.371359497736997"), (ATR, "0.03580317593921951"),
        ):
            row = keyed["1991-11-29", "AAPL", field]
            self.assertEqual((row["before"], row["after"], row["source"]), (UNKNOWN, number, "early"))
        p = keyed[SIGNAL, "AAMRQ-201312", PARKINSON]
        self.assertEqual((p["before"], p["after"], p["source"]), (UNKNOWN, "0.2595090984582372", "early"))
        for field in (VOL, ATR):
            self.assertEqual(keyed[SIGNAL, "AAMRQ-201312", field]["after"], UNKNOWN)
        labels = self.summary["example_keys"]
        for name, pair, alone in (
            ("early", ["1990-01-31", "ABT"], ["1990-01-31", "ABT"]),
            ("verified", ["1990-02-28", "PHM"], ["1995-01-31", "ASH"]),
            ("yahoo", ["1990-01-31", "DDS"], ["1990-01-31", "RTX"]),
        ):
            self.assertEqual(labels[f"FIRST_COMPLETE_WITH_{name}"], pair)
            self.assertEqual(labels[f"FIRST_COMPLETE_ONLY_{name}"], alone)
            day, ticker = pair
            self.assertTrue(all(keyed[day, ticker, field]["after"] != UNKNOWN for field in FIELDS))
            self.assertIn(name, [keyed[day, ticker, field]["source"] for field in FIELDS])

    def test_signal_reads_identically_from_physically_cut_tape(self):
        tape = _load_tape(ROOT)
        shared = ROOT / CYCLE / "shared"
        truncated = Path(self.temp.name) / "truncated"
        truncated.mkdir()
        manifest = [r for r in tape.read(shared / "market.csv") if r["day"] <= SIGNAL]
        self.assertEqual(manifest[-1]["day"], SIGNAL)
        ending = int(manifest[-1]["start"]) + int(manifest[-1]["size"])
        with (shared / "market.gz").open("rb") as stream:
            (truncated / "market.gz").write_bytes(stream.read(ending))
        with (truncated / "market.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(manifest[0]))
            writer.writeheader()
            writer.writerows(manifest)
        for day in ("1991-11-29", SIGNAL):
            with self.subTest(day=day):
                _, full_base, full_extra = next(tape.months([day]))
                _, cut_base, cut_extra = next(tape.months([day], root=truncated))
                self.assertEqual(enrich(full_base, full_extra), enrich(cut_base, cut_extra))


if __name__ == "__main__":
    unittest.main()
