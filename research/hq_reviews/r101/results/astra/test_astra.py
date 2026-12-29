"""Проверки на проекциях R101, без обращения к рынку"""

from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from training import TrainingIndex, MASKS, block, decision, key, utc
from periods import runs
import run


def index(tables):
    return TrainingIndex(tables["cohorts"], tables["signals"], tables["feedback"])


class TestTraining(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = run.load(ROOT)
        cls.idx = index(cls.data)
        cls.result = run.analyze(cls.data)
        cls.panel = {r["month"]: r for r in cls.result["months"]}
        cls.info = run.summary(cls.data, cls.result)

    def test_duplicates(self):
        for name in ("signals", "cohorts", "feedback"):
            source = self.data[name][:1]
            with self.assertRaisesRegex(ValueError, "Дубликат"):
                index({**self.data, name: source+source})
        rows = list(self.data["timeline"])
        rows[1] = rows[0]
        with self.assertRaises(ValueError):
            run.calendar(rows)

    def test_cutoff_equality_with_timezone_and_reverse_call(self):
        # Метки октября доступны в 22 UTC, текущие признаки ноября приходят в 23 UTC
        for mask, size in zip(MASKS, (420, 417, 390), strict=True):
            edge = datetime.fromisoformat("2021-11-30T17:00:00-05:00")
            actual = self.idx.select(self.idx.time("2021-11"), mask)
            after = self.idx.select(edge+timedelta(microseconds=1), mask)
            equal = self.idx.select(edge, mask)
            before = self.idx.select(edge-timedelta(microseconds=1), mask)
            self.assertEqual(len(after.keys)-len(equal.keys), size)
            self.assertEqual(before.sha256, equal.sha256)
            self.assertEqual(actual.keys, after.keys)
            self.assertIsNone(equal.current)
            assert actual.current is not None
            self.assertEqual(len(actual.current), self.panel["2021-11"][mask+"_current"])
            self.assertFalse(any(d.startswith("2021-10") for d, _ in equal.keys))
        with self.assertRaises(ValueError):
            utc("2021-11-30T23:00:00")

    def test_delete_future_and_alter_own_labels(self):
        for month in ("2006-11", "2020-03", "2021-11"):
            at = self.idx.time(month)
            assert at is not None
            date = self.idx.cohorts[month]["signal_date"]
            before = [r for r in self.data["feedback"] if r["signal_date"] < date
                      and (not r["available_at_utc"] or utc(r["available_at_utc"]) < at)]
            small = TrainingIndex([r for r in self.data["cohorts"] if r["signal_date"] <= date],
                                  [r for r in self.data["signals"] if r["signal_date"] <= date], before)
            # Измененные метки этого и будущих сигналов не должны добавить ключ
            changed = TrainingIndex(self.data["cohorts"],
                [dict(r, price7="0", price2="0", bars2="0", cfo="0") if r["signal_date"] > date
                 else r for r in self.data["signals"]],
                [dict(r, status="observed_archive_proxy", available_at_utc=at.isoformat(),
                      label_end_date=date) if r["signal_date"] >= date else r
                 for r in self.data["feedback"]])
            for mask in MASKS:
                expected = self.idx.select(at, mask)
                for other in (small, changed):
                    found = other.select(at, mask)
                    self.assertEqual(expected.current, found.current)
                    self.assertEqual(expected.keys, found.keys)
                    self.assertEqual(expected.sha256, found.sha256)
                    self.assertEqual(decision(expected), decision(found))

    def test_boundary_deletion(self):
        edge = "2007-04-30T22:00:00+00:00"
        old = self.idx.select(edge, "full5")
        cut = [r for r in self.data["feedback"] if not r["available_at_utc"]
               or utc(r["available_at_utc"]) < utc(edge)]
        after = index({**self.data, "feedback": cut}).select(edge, "full5")
        self.assertEqual(old.keys, after.keys)
        self.assertEqual(old.incomplete, after.incomplete)
        self.assertEqual(decision(old), decision(after))

    def test_independent_stream_all_cutoffs(self):
        # Вторая реализация на архиве. Сначала подтверждаем, что публикация
        # каждой пригодной группы попадает ровно на следующий сигнал до отсечки
        signals = {key(r): r for r in self.data["signals"]}
        ordered = sorted(signals)
        cohorts = self.data["cohorts"]
        clocks = {a["signal_date"]: b for a, b in zip(cohorts, cohorts[1:])}
        admitted = set()
        for row in self.data["feedback"]:
            if row["status"] in ("observed_archive_proxy", "observed_saved_snapshot_proxy"):
                target = clocks[row["signal_date"]]
                self.assertEqual(row["label_end_date"], target["signal_date"])
                self.assertLess(datetime.fromisoformat(row["available_at_utc"]),
                                datetime.fromisoformat(target["signal_at_utc"]))
                admitted.add(key(row))
        for mask in MASKS:
            digest, n, ids, dates = sha256(), 0, set(), set()
            grouped = {}
            for k in ordered:
                r = signals[k]
                ok = r["price7"] == "1" if mask == "price7" else (
                    r["price2"] == r["bars2"] == "1" and (mask == "market4" or r["cfo"] == "1"))
                if ok:
                    grouped.setdefault(k[0], []).append(k)
            for c in cohorts[:-1]:
                d = c["signal_date"]
                p = self.panel[d[:7]]
                self.assertEqual(p[mask+"_train_sha256"], digest.hexdigest())
                self.assertEqual(p[mask+"_examples"], n)
                self.assertEqual(p[mask+"_dates"], len(dates))
                self.assertEqual(p[mask+"_issues"], len(ids))
                current = sha256()
                for k in grouped.get(d, []):
                    item = ("%s\t%s\n" % k).encode("utf-8")
                    current.update(item)
                    if k in admitted:
                        digest.update(item)
                        n += 1
                        ids.add(k[1])
                        dates.add(d)
                self.assertEqual(p[mask+"_current_sha256"], current.hexdigest())

    def test_gap_and_absent_flag(self):
        self.assertIsNone(self.panel["1996-12"]["price7_current"])
        self.assertEqual(self.panel["1996-12"]["price7_status"], "UNKNOWN")
        self.assertEqual(self.panel["2000-01"]["full5_current"], 0)
        rows = [dict(r) for r in self.data["signals"] if r["signal_date"].startswith("2002-02")]
        t = next(r for r in rows if r["bars2"] == r["cfo"] == "1")
        t["cfo"] = ""
        idx = TrainingIndex(self.data["cohorts"], rows, [])
        self.assertIsNone(idx.select(idx.time("2002-02"), "full5").current)
        market = idx.select(idx.time("2002-02"), "market4").current
        assert market is not None
        self.assertEqual(len(market), 60)
        idx = TrainingIndex(self.data["cohorts"], rows[:-1], [])
        self.assertEqual(idx.select(idx.time("2002-02"), "price7").reason, "MISSING_KEYS")

    def test_blank_release_and_unconfirmed_cohort(self):
        month = "2002-02"
        date = self.idx.cohorts[month]["signal_date"]
        rows = [r for r in self.data["signals"] if r["signal_date"] == date]
        active = [r for r in self.data["feedback"] if r["signal_date"] == date]
        missing = dict(self.idx.cohorts[month], original_admitted="")
        raw = TrainingIndex([missing], rows, active)
        self.assertEqual(raw.select(raw.time(month), "price7").reason, "MISSING_COUNT")
        original = TrainingIndex([self.idx.cohorts[month]], rows, active)
        at = self.idx.time("2002-03")
        before = original.select(at, "price7")
        first = before.keys[0]
        changed = [dict(r, available_at_utc="") if key(r) == first else r for r in active]
        after = TrainingIndex([self.idx.cohorts[month]], rows, changed).select(at, "price7")
        self.assertEqual(after.incomplete, (month,))
        self.assertEqual(before.keys[1:], after.keys)

    def test_quarantine_and_missing_status(self):
        mature = self.idx.select(self.idx.time("2021-11"), "price7")
        excluded = {key(r) for r in self.data["feedback"] if r["status"] in
                    ("quarantine_issue_boundary", "right_censored_development_boundary")}
        self.assertFalse(excluded.intersection(mature.keys))
        history = [r for r in self.data["feedback"] if key(r) != mature.keys[0]]
        changed = index({**self.data, "feedback": history}).select(mature.cutoff, "price7")
        self.assertEqual(changed.current, mature.current)
        self.assertEqual(len(changed.keys), len(mature.keys)-1)
        self.assertIn("2000-01", changed.incomplete)
        self.assertEqual(decision(changed)["status"], "PASS")

    def test_contiguous_not_arbitrary(self):
        r = self.panel["2006-11"]
        self.assertEqual((r["full5_good_dates"], r["full5_any60"], r["full5_status"]), (60, "PASS", "FAIL"))
        self.assertEqual((r["full5_thin_dates"], r["full5_first_gap_examples"]), ("2002-02", 15))
        self.assertEqual(self.panel["2002-02"]["full5_current"], 16)
        self.assertEqual(self.panel["2007-04"]["full5_common"], 2)
        self.assertEqual(self.panel["2007-04"]["full5_status"], "PASS")
        self.assertEqual(block("2007-04")[0], "2002-03")
        self.assertEqual(block("2007-04")[-1], "2007-02")

    def test_window_counts_and_managed_years(self):
        self.assertEqual(len(self.panel), 600)
        self.assertEqual(len(self.result["years"]), 150)
        for w, n, first in zip(self.result["windows"], (25,35,40,50),
                               ("1996-12","1986-12","1981-12","1971-12"), strict=True):
            self.assertEqual((w["years"], w["required"], w["first_month"]), (n,12*n,first))
            self.assertEqual(w["market_status"], "UNKNOWN")
            self.assertEqual(w["key_months"], 263)
            for mask, count, years in zip(("price","market","full"), (201,182,176),(16,15,14), strict=True):
                self.assertEqual(w[mask+"_ready"],count)
                self.assertEqual(w[mask+"_longest_years"],years)
        self.assertEqual(runs(["a","b","c","d","e"], [1,1,0,1,1]),(2,2,"a","b"))
        self.assertEqual(self.result["warmup"][0]["first_training"],"1991-11")
        self.assertEqual(self.result["warmup"][0]["last_training"],"1996-10")
        self.assertEqual(self.result["crises"][5]["ready"],32)

    def test_missing_months_counted_once(self):
        for r in self.result["supply"]:
            self.assertEqual(r["origins"], 12*r["years"]+59)
            dates = r["unknown_dates"].split("|")
            self.assertEqual(len(set(dates)), 12*r["years"]+61-263)
            self.assertEqual((dates[0], dates[-1]), (f"{1966+50-r['years']}-11", "1999-12"))
            self.assertEqual(r["missing_examples_known"], {"price7":12, "market4":217, "full5":292}[r["mask"]])
            if r["mask"] == "full5":
                self.assertIn("2002-02=1", r["needed_by_date"].split("|"))

    def test_retrospective_counts(self):
        self.assertEqual(self.info["signal_keys"],63968)
        self.assertEqual(self.info["price7_not_price2"]+self.info["price2_not_price7"],0)
        for mask, keys in zip(MASKS,(63447,57329,42842),strict=True):
            r = self.info["masks"][mask]
            self.assertEqual(r["past_immature"],0)
            self.assertEqual(r["own_immature"],keys)
            self.assertEqual(r["own_immature"]+r["own_unobserved"],r["keys"])
        counts = {r["label_status"]: r["count"] for r in self.result["labels"] if r["mask"] == "price7"}
        self.assertEqual(counts["right_censored_development_boundary"],418)
        self.assertEqual(counts["quarantine_issue_boundary"],16)
